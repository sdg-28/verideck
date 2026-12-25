#include "verideck/ismcts.hpp"
#include <algorithm>
#include <cmath>
#include <limits>

namespace verideck {

Action RandomAgent::choose_action(const GameEngine& engine, const GameState& state, Rng& rng) {
    ActionList actions;
    engine.get_legal_actions(state, actions);
    if (actions.empty()) return {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID};
    return actions[rng.next_uint(static_cast<uint32_t>(actions.size()))];
}

Action HeuristicAgent::choose_action(const GameEngine& engine, const GameState& state, Rng& rng) {
    ActionList actions;
    engine.get_legal_actions(state, actions);
    if (actions.size() <= 1) return actions.empty() ? Action{ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID} : actions[0];

    uint8_t me = state.current_player;
    std::size_t base_playable = 0;
    for (const auto& a : actions) {
        if (a.type == ActionType::PlayCard) base_playable++;
    }

    GameState det_base = engine.determinize(state, me, rng);
    double best_score = -1.0;
    Action best = actions.back();
    ActionList next_acts;
    for (const auto& act : actions) {
        GameState next = det_base;
        next.rng.reseed(rng.next_u64());
        engine.apply_action(next, act);
        double score = engine.evaluate_heuristic(next, me);

        if (act.type == ActionType::UseBonusMana || act.type == ActionType::DiscardForMana) {
            engine.get_legal_actions(next, next_acts);
            std::size_t after_playable = 0;
            for (const auto& na : next_acts) {
                if (na.type == ActionType::PlayCard) after_playable++;
            }
            if (after_playable <= base_playable) continue;
            if (!next.game_over && next.current_player == me) {
                for (const auto& na : next_acts) {
                    if (na.type != ActionType::PlayCard) continue;
                    GameState next2 = next;
                    next2.rng.reseed(rng.next_u64());
                    engine.apply_action(next2, na);
                    double s2 = engine.evaluate_heuristic(next2, me);
                    if (s2 > score) score = s2;
                }
            }
        } else if (act.type == ActionType::EvolveMinion && !next.game_over && next.current_player == me) {
            engine.get_legal_actions(next, next_acts);
            for (const auto& na : next_acts) {
                if ((na.type == ActionType::AttackMinion || na.type == ActionType::AttackHero) &&
                    na.src_idx == act.src_idx) {
                    GameState next2 = next;
                    next2.rng.reseed(rng.next_u64());
                    engine.apply_action(next2, na);
                    double s2 = engine.evaluate_heuristic(next2, me);
                    if (s2 > score) score = s2;
                }
            }
        }

        if (score > best_score) { best_score = score; best = act; }
    }
    return best;
}

namespace {

// 仅对索引不变的动作（PlayCard / UseHeroPower）启用 AMAF，避免随从死亡导致棋盘下标漂移污染 RAVE
inline bool is_amaf_invariant(const Action& a) {
    return (a.type == ActionType::PlayCard && (a.dst_idx == TARGET_NONE || a.dst_idx == TARGET_ENEMY_HERO)) ||
           a.type == ActionType::UseHeroPower;
}

} // namespace

void ISMCTSAgent::reset_tree() {
    pool_.clear();
    next_pool_.clear();
    has_cached_root_ = false;
    cached_engine_ = nullptr;
    cached_match_uid_ = 0;
    cached_expected_seq_ = 0;
    cached_stochastic_epoch_ = 0;
    cached_turn_ = 0;
    cached_observer_ = 255;
}

void ISMCTSAgent::compact_subtree(int32_t new_root_idx) {
    next_pool_.clear();
    if (new_root_idx < 0 || static_cast<std::size_t>(new_root_idx) >= pool_.size()) {
        has_cached_root_ = false;
        return;
    }
    detail::PooledISNode root_copy = pool_[static_cast<std::size_t>(new_root_idx)];
    root_copy.parent = -1;
    root_copy.first_child = -1;
    root_copy.next_sibling = -1;
    next_pool_.push_back(root_copy);

    compact_stack_.clear();
    compact_stack_.emplace_back(new_root_idx, 0);
    while (!compact_stack_.empty()) {
        auto [old_idx, new_idx] = compact_stack_.back();
        compact_stack_.pop_back();
        int32_t old_ch = pool_[static_cast<std::size_t>(old_idx)].first_child;
        int32_t prev_new_ch = -1;
        while (old_ch != -1) {
            const auto& src_node = pool_[static_cast<std::size_t>(old_ch)];
            int32_t next_sib = src_node.next_sibling;
            // v3.0.3: 剪枝衰减后会归零的僵尸节点 (old_v < 2)，仅保留稳定主干
            if (src_node.visits >= 2u) {
                int32_t new_ch_idx = static_cast<int32_t>(next_pool_.size());
                detail::PooledISNode ch_copy = src_node;
                ch_copy.parent = new_idx;
                ch_copy.first_child = -1;
                ch_copy.next_sibling = -1;
                next_pool_.push_back(ch_copy);
                if (prev_new_ch == -1) {
                    next_pool_[static_cast<std::size_t>(new_idx)].first_child = new_ch_idx;
                } else {
                    next_pool_[static_cast<std::size_t>(prev_new_ch)].next_sibling = new_ch_idx;
                }
                prev_new_ch = new_ch_idx;
                if (src_node.first_child != -1) {
                    compact_stack_.emplace_back(old_ch, new_ch_idx);
                }
            }
            old_ch = next_sib;
        }
    }
    pool_.swap(next_pool_);
}

Action ISMCTSAgent::choose_action(const GameEngine& engine, const GameState& state, Rng& rng) {
    ActionList root_actions;
    engine.get_legal_actions(state, root_actions);
    if (root_actions.empty()) {
        has_cached_root_ = false;
        return {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID};
    }
    if (root_actions.size() == 1) {
        has_cached_root_ = false;
        return root_actions[0];
    }

    total_searches_++;
    uint8_t observer = state.current_player;
    const bool alt_mode = (engine.db().rules.turn_mode == TurnMode::Alternating);

    // 1. 根节点 1-Ply DSL 感知先验（仅在根节点执行一次，自动理解所有法术/战吼/AOE/亡语效果）
    SmallVector<double, 48> root_priors;
    if (config_.use_tactical_rollout) {
        GameState det_prior = config_.use_belief_determinization
            ? engine.determinize_belief(state, observer, rng)
            : engine.determinize(state, observer, rng);
        root_priors.resize(root_actions.size(), 0.5);
        for (std::size_t i = 0; i < root_actions.size(); ++i) {
            GameState next = det_prior;
            next.rng.reseed(rng.next_u64());
            engine.apply_action(next, root_actions[i]);
            if (root_actions[i].type == ActionType::AttackHero && state.players[1 - observer].secret_size == 0 && next.game_over && next.winner == static_cast<int8_t>(observer)) {
                has_cached_root_ = false;
                return root_actions[i];
            }
            root_priors[i] = engine.evaluate_heuristic(next, observer);
        }
    }

    auto lookup_root_prior = [&](const Action& act) -> double {
        for (std::size_t i = 0; i < root_actions.size(); ++i) {
            if (root_actions[i] == act) return root_priors[i];
        }
        return 0.5;
    };

    // 2. 同回合子树复用检查（>=60 iters 门控 + 六重隔离 + 敌方无暗置奥秘，浅树零开销直走冷启动）
    const bool reuse_enabled = config_.reuse_subtree && (config_.iterations >= 60u);
    uint32_t iters_to_run = config_.iterations;
    const bool can_reuse = reuse_enabled && has_cached_root_ &&
                           state.match_uid != 0 &&
                           state.players[1 - observer].secret_size == 0 &&
                           cached_engine_ == &engine &&
                           cached_match_uid_ == state.match_uid &&
                           cached_expected_seq_ == state.action_seq &&
                           cached_turn_ == state.turn_number &&
                           cached_observer_ == observer &&
                           cached_stochastic_epoch_ == state.stochastic_epoch &&
                           !pool_.empty() &&
                           pool_[0].visits >= 2u;

    if (can_reuse) {
        subtree_hits_++;
        // v3.0.3 保均值比例半衰减 + 收紧 avail_count = new_v（消除陈旧 avail_count 畸变）+ 至多抵扣 25% 预算
        for (auto& node : pool_) {
            uint32_t old_v = node.visits;
            uint32_t new_v = old_v / 2u;
            node.total_reward = (old_v > 0 && new_v > 0)
                ? (node.total_reward * (static_cast<double>(new_v) / static_cast<double>(old_v)))
                : 0.0;
            node.visits = new_v;
            node.avail_count = new_v;

            uint32_t old_av = node.amaf_visits;
            uint32_t new_av = old_av / 2u;
            node.amaf_reward = (old_av > 0 && new_av > 0)
                ? (node.amaf_reward * (static_cast<double>(new_av) / static_cast<double>(old_av)))
                : 0.0;
            node.amaf_visits = new_av;
        }
        uint32_t existing_visits = pool_[0].visits;
        uint32_t max_credit = config_.iterations / 4u;
        uint32_t credit = std::min<uint32_t>(existing_visits, max_credit);
        subtree_reused_visits_ += credit;
        iters_to_run = (config_.iterations > credit) ? (config_.iterations - credit) : 1u;
        // 用当前真实状态下的 1-Ply 先验刷新复用根的直接子节点
        if (config_.use_tactical_rollout && !root_priors.empty()) {
            for (int32_t ch = pool_[0].first_child; ch != -1; ch = pool_[static_cast<std::size_t>(ch)].next_sibling) {
                pool_[static_cast<std::size_t>(ch)].prior_q = lookup_root_prior(pool_[static_cast<std::size_t>(ch)].incoming_action);
            }
        }
    } else {
        pool_.clear();
        if (pool_.capacity() < static_cast<std::size_t>(config_.iterations) + 2) {
            pool_.reserve(static_cast<std::size_t>(config_.iterations) + 2);
        }
        pool_.push_back(detail::PooledISNode{}); // index 0 = root
    }

    uint32_t base_rollout = alt_mode ? (config_.max_rollout_steps * 2) : config_.max_rollout_steps;
    uint32_t effective_rollout_steps = config_.use_tactical_rollout
        ? std::min<uint32_t>(base_rollout, alt_mode ? 20u : 12u)
        : base_rollout;

    auto find_child = [this](int32_t node_idx, const Action& act) -> int32_t {
        int32_t ch = pool_[static_cast<std::size_t>(node_idx)].first_child;
        while (ch != -1) {
            if (pool_[static_cast<std::size_t>(ch)].incoming_action == act) return ch;
            ch = pool_[static_cast<std::size_t>(ch)].next_sibling;
        }
        return -1;
    };

    ActionList legal;
    ActionList untried;

    struct PlayoutStep { uint8_t mover; Action action; };
    SmallVector<PlayoutStep, 64> trace;
    SmallVector<std::size_t, 32> node_trace_pos;

    const double b2_4 = 4.0 * config_.rave_bias * config_.rave_bias;

    for (uint32_t iter = 0; iter < iters_to_run; ++iter) {
        GameState sim = config_.use_belief_determinization
            ? engine.determinize_belief(state, observer, rng)
            : engine.determinize(state, observer, rng);
        int32_t node_idx = 0;
        trace.clear();
        node_trace_pos.clear();
        node_trace_pos.push_back(0);

        while (!sim.game_over) {
            engine.get_legal_actions(sim, legal);
            if (legal.empty()) break;

            untried.clear();
            for (const auto& act : legal) {
                if (find_child(node_idx, act) == -1) untried.push_back(act);
            }
            if (!untried.empty()) break;

            int32_t grave_ref = node_idx;
            if (config_.use_rave) {
                while (grave_ref > 0 && pool_[static_cast<std::size_t>(grave_ref)].visits < config_.grave_ref_visits) {
                    grave_ref = pool_[static_cast<std::size_t>(grave_ref)].parent;
                }
            }

            int32_t best_child = -1;
            double best_ucb = -std::numeric_limits<double>::infinity();
            for (const auto& act : legal) {
                int32_t ch_idx = find_child(node_idx, act);
                auto& ch = pool_[static_cast<std::size_t>(ch_idx)];
                ch.avail_count++;
                double n_mc = static_cast<double>(ch.visits);
                double q_mc = (node_idx == 0 && config_.use_tactical_rollout)
                    ? ((ch.total_reward + 2.0 * ch.prior_q) / (n_mc + 2.0))
                    : (ch.visits > 0 ? (ch.total_reward / n_mc) : 0.5);
                double q_val = q_mc;

                if (config_.use_rave && node_idx > 0 && is_amaf_invariant(act)) {
                    uint32_t amaf_n = ch.amaf_visits;
                    double amaf_r = ch.amaf_reward;
                    if (grave_ref != node_idx && amaf_n < 4) {
                        int32_t ref_ch = find_child(grave_ref, act);
                        if (ref_ch != -1 &&
                            pool_[static_cast<std::size_t>(ref_ch)].player_just_moved == ch.player_just_moved &&
                            pool_[static_cast<std::size_t>(ref_ch)].amaf_visits > amaf_n) {
                            amaf_n = pool_[static_cast<std::size_t>(ref_ch)].amaf_visits;
                            amaf_r = pool_[static_cast<std::size_t>(ref_ch)].amaf_reward;
                        }
                    }
                    if (amaf_n > 0) {
                        double na = static_cast<double>(amaf_n);
                        double q_amaf = amaf_r / na;
                        double beta = na / (n_mc + na + b2_4 * n_mc * na);
                        q_val = (1.0 - beta) * q_mc + beta * q_amaf;
                    }
                }

                double explore = config_.exploration_c *
                                 std::sqrt(std::log(static_cast<double>(std::max<uint32_t>(2, ch.avail_count))) / (n_mc + 1e-6));
                double ucb = q_val + explore;
                if (ucb > best_ucb) { best_ucb = ucb; best_child = ch_idx; }
            }
            if (best_child == -1) break;
            uint8_t mover = sim.current_player;
            const Action chosen_act = pool_[static_cast<std::size_t>(best_child)].incoming_action;
            if (config_.use_rave && is_amaf_invariant(chosen_act)) trace.push_back({mover, chosen_act});
            engine.apply_action(sim, chosen_act);
            node_idx = best_child;
            if (config_.use_rave) node_trace_pos.push_back(trace.size());
        }

        if (!sim.game_over && !untried.empty()) {
            Action chosen = untried[0];
            double chosen_prior = 0.5;
            if (config_.use_tactical_rollout && node_idx == 0 && !root_priors.empty()) {
                double best_p = -1.0;
                for (const auto& ua : untried) {
                    double p = lookup_root_prior(ua);
                    if (p > best_p) { best_p = p; chosen = ua; chosen_prior = p; }
                }
            } else if (config_.use_tactical_rollout) {
                chosen = engine.select_rollout_action(sim, untried, rng);
            } else {
                chosen = untried[rng.next_uint(static_cast<uint32_t>(untried.size()))];
            }

            uint8_t mover = sim.current_player;
            if (config_.use_rave && is_amaf_invariant(chosen)) trace.push_back({mover, chosen});
            engine.apply_action(sim, chosen);

            int32_t new_idx = static_cast<int32_t>(pool_.size());
            detail::PooledISNode child;
            child.incoming_action = chosen;
            child.player_just_moved = mover;
            child.parent = node_idx;
            child.next_sibling = pool_[static_cast<std::size_t>(node_idx)].first_child;
            child.avail_count = 1;
            child.prior_q = chosen_prior;
            pool_[static_cast<std::size_t>(node_idx)].first_child = new_idx;
            pool_.push_back(child);
            node_idx = new_idx;
            if (config_.use_rave) node_trace_pos.push_back(trace.size());
        }

        uint32_t steps = 0;
        while (!sim.game_over && steps < effective_rollout_steps) {
            engine.get_legal_actions(sim, legal);
            if (legal.empty()) break;
            Action act;
            if (config_.use_tactical_rollout) {
                act = engine.select_rollout_action(sim, legal, rng);
            } else {
                act = legal[rng.next_uint(static_cast<uint32_t>(legal.size()))];
                if ((act.type == ActionType::EndTurn || act.type == ActionType::DiscardForMana) &&
                    legal.size() > 1 && rng.next_uint(4) != 0) {
                    act = legal[rng.next_uint(static_cast<uint32_t>(legal.size() - 1))];
                }
            }
            if (config_.use_rave && is_amaf_invariant(act)) trace.push_back({sim.current_player, act});
            engine.apply_action(sim, act);
            steps++;
        }

        double reward_p0 = engine.evaluate_heuristic(sim, 0);
        std::size_t depth_idx = node_trace_pos.size();
        while (node_idx != -1) {
            auto& nd = pool_[static_cast<std::size_t>(node_idx)];
            nd.visits++;
            if (nd.parent != -1) {
                double r = (nd.player_just_moved == 0) ? reward_p0 : (1.0 - reward_p0);
                nd.total_reward += r;
            }
            if (config_.use_rave && depth_idx > 0) {
                depth_idx--;
                std::size_t start_pos = node_trace_pos[depth_idx];
                if (start_pos < trace.size()) {
                    for (int32_t ch = nd.first_child; ch != -1; ch = pool_[static_cast<std::size_t>(ch)].next_sibling) {
                        const Action& ch_act = pool_[static_cast<std::size_t>(ch)].incoming_action;
                        if (!is_amaf_invariant(ch_act)) continue;
                        uint8_t ch_mover = pool_[static_cast<std::size_t>(ch)].player_just_moved;
                        for (std::size_t k = start_pos; k < trace.size(); ++k) {
                            if (trace[k].mover == ch_mover && trace[k].action == ch_act) {
                                double r_amaf = (ch_mover == 0) ? reward_p0 : (1.0 - reward_p0);
                                pool_[static_cast<std::size_t>(ch)].amaf_visits++;
                                pool_[static_cast<std::size_t>(ch)].amaf_reward += r_amaf;
                                break;
                            }
                        }
                    }
                }
            }
            node_idx = nd.parent;
        }
    }

    int32_t best_child = -1;
    double best_score = -1e9;
    // 只从当前合法动作中选最优子节点（复用旧子树时可能带有上一步前生成的历史分支）
    for (int32_t ch = pool_[0].first_child; ch != -1; ch = pool_[static_cast<std::size_t>(ch)].next_sibling) {
        const Action& ch_act = pool_[static_cast<std::size_t>(ch)].incoming_action;
        bool is_legal = false;
        for (const auto& ra : root_actions) {
            if (ra == ch_act) { is_legal = true; break; }
        }
        if (!is_legal) continue;

        double score = 0.0;
        if (config_.use_tactical_rollout) {
            double q_post = (pool_[static_cast<std::size_t>(ch)].total_reward + 2.0 * pool_[static_cast<std::size_t>(ch)].prior_q) /
                            (static_cast<double>(pool_[static_cast<std::size_t>(ch)].visits) + 2.0);
            score = q_post - 0.5 / std::sqrt(static_cast<double>(pool_[static_cast<std::size_t>(ch)].visits) + 1.0);
        } else {
            score = static_cast<double>(pool_[static_cast<std::size_t>(ch)].visits);
        }
        if (score > best_score) {
            best_score = score;
            best_child = ch;
        }
    }

    Action chosen_final = (best_child != -1) ? pool_[static_cast<std::size_t>(best_child)].incoming_action : root_actions[0];

    // 3. 保存同回合子树供下一步动作复用
    bool will_stay_same_turn = (chosen_final.type != ActionType::EndTurn);
    if (alt_mode && (chosen_final.type == ActionType::PlayCard ||
                     chosen_final.type == ActionType::AttackMinion ||
                     chosen_final.type == ActionType::AttackHero ||
                     chosen_final.type == ActionType::UseHeroPower)) {
        will_stay_same_turn = false;
    }

    if (reuse_enabled && state.match_uid != 0 && best_child != -1 &&
        pool_[static_cast<std::size_t>(best_child)].visits >= 2u &&
        will_stay_same_turn && state.players[1 - observer].secret_size == 0) {
        compact_subtree(best_child);
        cached_engine_ = &engine;
        cached_match_uid_ = state.match_uid;
        cached_expected_seq_ = state.action_seq + 1u;
        cached_turn_ = state.turn_number;
        cached_observer_ = observer;
        cached_stochastic_epoch_ = state.stochastic_epoch;
        has_cached_root_ = true;
    } else {
        has_cached_root_ = false;
    }

    return chosen_final;
}

} // namespace verideck
