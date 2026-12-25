#pragma once

#include "verideck/core/game_concept.hpp"
#include "verideck/core/stats_and_solvers.hpp"
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <thread>
#include <vector>

namespace verideck::core {

struct GenericMCTSConfig {
    uint32_t iterations = 60;
    double ucb_c = 1.414;
    uint32_t max_rollout_steps = 16;
    bool use_tactical_rollout = true; // v2.2: 若引擎满足 HasRolloutPolicy 则自动启用战术扩展与模拟
    bool use_rave = true;             // v2.2: RAVE/GRAVE AMAF 快速值融合
    double rave_bias = 0.08;
    uint32_t grave_ref_visits = 16;
};

template <TwoPlayerGame Engine>
class GenericRandomAgent {
public:
    using State = typename Engine::State;
    using Action = typename Engine::Action;

    Action choose_action(const Engine& engine, const State& state, Rng& rng) {
        std::vector<Action> actions;
        engine.legal_actions(state, actions);
        return actions[rng.next_uint(static_cast<uint32_t>(actions.size()))];
    }
};

template <TwoPlayerGame Engine>
class GenericHeuristicAgent {
public:
    using State = typename Engine::State;
    using Action = typename Engine::Action;

    Action choose_action(const Engine& engine, const State& state, Rng& rng) {
        std::vector<Action> actions;
        engine.legal_actions(state, actions);
        if (actions.size() <= 1) return actions.front();
        uint8_t me = engine.current_player(state);
        double best_score = -1e18;
        Action best_act = actions.front();
        for (const auto& act : actions) {
            State next = engine.determinize(state, me, rng);
            Rng sim_rng(rng.next_u64());
            engine.apply_action(next, act, sim_rng);
            double sc = engine.evaluate(next, me) +
                        static_cast<double>(rng.next_u64() >> 11) * (1e-4 / 9007199254740992.0);
            if (sc > best_score) {
                best_score = sc;
                best_act = act;
            }
        }
        return best_act;
    }
};

template <TwoPlayerGame Engine>
class GenericISMCTSAgent {
public:
    using State = typename Engine::State;
    using Action = typename Engine::Action;

    explicit GenericISMCTSAgent(GenericMCTSConfig cfg = {}) : cfg_(cfg) {}

    Action choose_action(const Engine& engine, const State& root_state, Rng& rng) {
        std::vector<Action> root_actions;
        engine.legal_actions(root_state, root_actions);
        if (root_actions.size() <= 1) return root_actions.front();

        uint8_t root_player = engine.current_player(root_state);
        // 仅对显式声明为完美信息的引擎启用 1 步必胜短路，杜绝非完美信息博弈泄露隐藏信息
        if constexpr (is_perfect_information_v<Engine>) {
            for (const auto& act : root_actions) {
                State probe = root_state;
                Rng probe_rng(rng.next_u64());
                engine.apply_action(probe, act, probe_rng);
                if (engine.is_terminal(probe) && engine.winner(probe) == static_cast<int8_t>(root_player)) {
                    return act;
                }
            }
        }

        struct Node {
            int parent = -1;
            Action action{};
            uint8_t actor = 0;
            uint32_t visits = 0;
            uint32_t avail = 1; // 初始为 1，避免首次展开后探索项 ln(avail) 归零
            double value_sum = 0.0;
            uint32_t amaf_visits = 0;
            double amaf_sum = 0.0;
            std::vector<int> children;
        };

        std::vector<Node> arena;
        arena.reserve(static_cast<std::size_t>(cfg_.iterations) + 32);
        arena.push_back(Node{});

        std::vector<Action> legal;
        std::vector<Action> untried;
        legal.reserve(64);
        untried.reserve(64);

        struct PlayoutStep {
            uint8_t actor;
            Action action;
        };
        std::vector<PlayoutStep> trace;
        trace.reserve(64);
        std::vector<std::size_t> node_trace_pos;
        node_trace_pos.reserve(32);

        const double b2_4 = 4.0 * cfg_.rave_bias * cfg_.rave_bias;

        for (uint32_t iter = 0; iter < cfg_.iterations; ++iter) {
            State det = engine.determinize(root_state, root_player, rng);
            int cur = 0;
            trace.clear();
            node_trace_pos.clear();
            node_trace_pos.push_back(0);

            while (!engine.is_terminal(det)) {
                legal.clear();
                engine.legal_actions(det, legal);
                if (legal.empty()) break;

                untried.clear();
                for (std::size_t i = 0; i < legal.size(); ++i) {
                    bool found = false;
                    for (int ch : arena[cur].children) {
                        if (arena[ch].action == legal[i]) { found = true; break; }
                    }
                    if (!found) untried.push_back(legal[i]);
                }

                if (!untried.empty()) {
                    Action chosen = untried[0];
                    if constexpr (HasRolloutPolicy<Engine>) {
                        if (cfg_.use_tactical_rollout) {
                            chosen = engine.select_rollout_action(det, untried, rng);
                        } else {
                            chosen = untried[rng.next_uint(static_cast<uint32_t>(untried.size()))];
                        }
                    } else {
                        chosen = untried[rng.next_uint(static_cast<uint32_t>(untried.size()))];
                    }
                    uint8_t actor = engine.current_player(det);
                    if (cfg_.use_rave) trace.push_back({actor, chosen});
                    engine.apply_action(det, chosen, rng);
                    int child_id = static_cast<int>(arena.size());
                    Node child;
                    child.parent = cur;
                    child.action = chosen;
                    child.actor = actor;
                    child.avail = 1;
                    arena.push_back(std::move(child));
                    arena[cur].children.push_back(child_id);
                    cur = child_id;
                    if (cfg_.use_rave) node_trace_pos.push_back(trace.size());
                    break;
                }

                int grave_ref = cur;
                if (cfg_.use_rave) {
                    while (grave_ref > 0 && arena[grave_ref].visits < cfg_.grave_ref_visits) {
                        grave_ref = arena[grave_ref].parent;
                    }
                }

                int best_child = -1;
                double best_ucb = -1e18;
                for (int ch : arena[cur].children) {
                    bool is_legal = false;
                    for (const auto& la : legal) {
                        if (arena[ch].action == la) { is_legal = true; break; }
                    }
                    if (!is_legal) continue;
                    arena[ch].avail++;
                    double n_mc = static_cast<double>(arena[ch].visits);
                    double q_mc = (arena[ch].visits > 0) ? (arena[ch].value_sum / n_mc) : 0.5;
                    double q_val = q_mc;

                    if (cfg_.use_rave) {
                        uint32_t amaf_n = arena[ch].amaf_visits;
                        double amaf_s = arena[ch].amaf_sum;
                        if (grave_ref != cur && amaf_n < 4) {
                            for (int rch : arena[grave_ref].children) {
                                if (arena[rch].actor == arena[ch].actor &&
                                    arena[rch].action == arena[ch].action &&
                                    arena[rch].amaf_visits > amaf_n) {
                                    amaf_n = arena[rch].amaf_visits;
                                    amaf_s = arena[rch].amaf_sum;
                                    break;
                                }
                            }
                        }
                        if (amaf_n > 0) {
                            double na = static_cast<double>(amaf_n);
                            double q_amaf = amaf_s / na;
                            double beta = na / (n_mc + na + b2_4 * n_mc * na);
                            q_val = (1.0 - beta) * q_mc + beta * q_amaf;
                        }
                    }

                    double expl = cfg_.ucb_c * std::sqrt(
                        std::log(static_cast<double>(std::max<uint32_t>(2, arena[ch].avail))) /
                        (n_mc + 1e-6));
                    double score = q_val + expl +
                                   static_cast<double>(rng.next_u64() >> 11) * (1e-6 / 9007199254740992.0);
                    if (score > best_ucb) {
                        best_ucb = score;
                        best_child = ch;
                    }
                }
                if (best_child < 0) break;
                if (cfg_.use_rave) trace.push_back({engine.current_player(det), arena[best_child].action});
                engine.apply_action(det, arena[best_child].action, rng);
                cur = best_child;
                if (cfg_.use_rave) node_trace_pos.push_back(trace.size());
            }

            uint32_t steps = 0;
            while (!engine.is_terminal(det) && steps < cfg_.max_rollout_steps) {
                legal.clear();
                engine.legal_actions(det, legal);
                if (legal.empty()) break;
                Action ra = legal[0];
                if constexpr (HasRolloutPolicy<Engine>) {
                    if (cfg_.use_tactical_rollout) {
                        ra = engine.select_rollout_action(det, legal, rng);
                    } else {
                        ra = legal[rng.next_uint(static_cast<uint32_t>(legal.size()))];
                    }
                } else {
                    ra = legal[rng.next_uint(static_cast<uint32_t>(legal.size()))];
                }
                if (cfg_.use_rave) trace.push_back({engine.current_player(det), ra});
                engine.apply_action(det, ra, rng);
                steps++;
            }

            double val_p0 = engine.evaluate(det, 0);
            int back = cur;
            std::size_t depth_idx = node_trace_pos.size();
            while (back >= 0) {
                arena[back].visits++;
                if (back > 0) {
                    double v = (arena[back].actor == 0) ? val_p0 : (1.0 - val_p0);
                    arena[back].value_sum += v;
                }
                if (cfg_.use_rave && depth_idx > 0) {
                    depth_idx--;
                    std::size_t start_pos = node_trace_pos[depth_idx];
                    for (int ch : arena[back].children) {
                        const Action& ch_act = arena[ch].action;
                        uint8_t ch_actor = arena[ch].actor;
                        for (std::size_t k = start_pos; k < trace.size(); ++k) {
                            if (trace[k].actor == ch_actor && trace[k].action == ch_act) {
                                double va = (ch_actor == 0) ? val_p0 : (1.0 - val_p0);
                                arena[ch].amaf_visits++;
                                arena[ch].amaf_sum += va;
                                break;
                            }
                        }
                    }
                }
                back = arena[back].parent;
            }
        }

        int best_child = -1;
        uint32_t best_visits = 0;
        double best_q = -1.0;
        for (int ch : arena[0].children) {
            double q = (arena[ch].visits > 0)
                ? (arena[ch].value_sum / static_cast<double>(arena[ch].visits))
                : 0.0;
            if (arena[ch].visits > best_visits ||
                (arena[ch].visits == best_visits && q > best_q)) {
                best_visits = arena[ch].visits;
                best_q = q;
                best_child = ch;
            }
        }
        return (best_child >= 0) ? arena[best_child].action : root_actions.front();
    }

private:
    GenericMCTSConfig cfg_;
};

struct GenericEvalSummary {
    double first_player_wr = 0.5;
    double ci_low = 0.0;
    double ci_high = 1.0;
    double avg_turns = 0.0;
    double draw_rate = 0.0;
    double skill_wr = 0.5;
    double steps_per_sec = 0.0;
    uint32_t games = 0;
    uint32_t skill_games = 0;
    uint32_t infinite_loops = 0;
    std::vector<int8_t> match_winners;
    std::vector<uint32_t> match_turns;
};

template <TwoPlayerGame Engine, typename Agent0, typename Agent1>
int8_t play_generic_match(const Engine& engine,
                          Agent0& a0,
                          Agent1& a1,
                          uint64_t seed,
                          uint32_t& out_turns,
                          uint64_t& out_steps,
                          uint32_t max_steps = 4096,
                          bool* out_looped = nullptr) {
    Rng game_rng(seed);
    Rng ai_rng(seed ^ 0xA5A5A5A5A5A5A5A5ULL);
    auto st = engine.init_state(game_rng);
    out_steps = 0;
    if (out_looped) *out_looped = false;
    while (!engine.is_terminal(st)) {
        if (out_steps >= max_steps) {
            if (out_looped) *out_looped = true;
            out_turns = engine.turn_count(st);
            return -1; // 步数超限死循环熔断，判平局
        }
        auto act = (engine.current_player(st) == 0)
            ? a0.choose_action(engine, st, ai_rng)
            : a1.choose_action(engine, st, ai_rng);
        engine.apply_action(st, act, game_rng);
        out_steps++;
    }
    out_turns = engine.turn_count(st);
    return engine.winner(st);
}

template <TwoPlayerGame Engine>
double run_generic_benchmark(const Engine& engine, uint32_t num_matches, uint64_t seed) {
    GenericRandomAgent<Engine> r0, r1;
    uint64_t total_steps = 0;
    auto t0 = std::chrono::steady_clock::now();
    for (uint32_t i = 0; i < num_matches; ++i) {
        uint32_t turns = 0;
        uint64_t steps = 0;
        (void)play_generic_match(engine, r0, r1, seed + i * 1315423911ULL, turns, steps);
        total_steps += steps;
    }
    auto t1 = std::chrono::steady_clock::now();
    double sec = std::max(1e-6, std::chrono::duration<double>(t1 - t0).count());
    return static_cast<double>(total_steps) / sec;
}

template <TwoPlayerGame Engine>
GenericEvalSummary run_generic_eval(const Engine& engine,
                                    uint32_t games,
                                    uint32_t skill_games,
                                    uint32_t mcts_iters,
                                    uint32_t num_threads,
                                    uint64_t seed,
                                    bool run_bench = true) {
    GenericEvalSummary out;
    out.games = games;
    out.skill_games = skill_games;
    out.match_winners.assign(games, -1);
    out.match_turns.assign(games, 0);
    if (run_bench) {
        out.steps_per_sec = run_generic_benchmark(engine, 200, seed ^ 0x11111111ULL);
    }

    uint32_t threads = std::max<uint32_t>(1, num_threads);
    std::atomic<uint32_t> next_g{0};
    std::atomic<uint32_t> loop_cnt{0};
    auto self_worker = [&]() {
        GenericISMCTSAgent<Engine> a0({mcts_iters, 1.414, 16});
        GenericISMCTSAgent<Engine> a1({mcts_iters, 1.414, 16});
        while (true) {
            uint32_t idx = next_g.fetch_add(1);
            if (idx >= games) break;
            uint32_t turns = 0;
            uint64_t steps = 0;
            bool looped = false;
            int8_t w = play_generic_match(engine, a0, a1, seed + idx * 10007ULL, turns, steps, 4096, &looped);
            if (looped) loop_cnt.fetch_add(1);
            out.match_winners[idx] = w;
            out.match_turns[idx] = turns;
        }
    };
    std::vector<std::thread> pool;
    for (uint32_t t = 0; t < threads; ++t) pool.emplace_back(self_worker);
    for (auto& th : pool) th.join();

    out.infinite_loops = loop_cnt.load();
    double p0_wins = 0.0;
    uint32_t draws = 0;
    uint64_t total_turns = 0;
    for (uint32_t i = 0; i < games; ++i) {
        if (out.match_winners[i] == 0) p0_wins += 1.0;
        else if (out.match_winners[i] == -1) { p0_wins += 0.5; draws++; }
        total_turns += out.match_turns[i];
    }
    if (games > 0) {
        out.first_player_wr = p0_wins / static_cast<double>(games);
        auto [lo, hi] = wilson_interval(p0_wins, games);
        out.ci_low = lo;
        out.ci_high = hi;
        out.avg_turns = static_cast<double>(total_turns) / static_cast<double>(games);
        out.draw_rate = static_cast<double>(draws) / static_cast<double>(games);
    }

    if (skill_games > 0) {
        std::atomic<uint32_t> next_s{0};
        std::vector<double> sw_wins(threads, 0.0);
        auto skill_worker = [&](uint32_t tid) {
            GenericISMCTSAgent<Engine> mcts({mcts_iters, 1.414, 16});
            GenericRandomAgent<Engine> rnd;
            while (true) {
                uint32_t idx = next_s.fetch_add(1);
                if (idx >= skill_games) break;
                uint32_t turns = 0;
                uint64_t steps = 0;
                uint64_t sd = seed ^ 0x55555555ULL ^ (idx * 7919ULL);
                if ((idx & 1u) == 0) {
                    int8_t w = play_generic_match(engine, mcts, rnd, sd, turns, steps);
                    sw_wins[tid] += (w == 0 ? 1.0 : (w == -1 ? 0.5 : 0.0));
                } else {
                    int8_t w = play_generic_match(engine, rnd, mcts, sd, turns, steps);
                    sw_wins[tid] += (w == 1 ? 1.0 : (w == -1 ? 0.5 : 0.0));
                }
            }
        };
        std::vector<std::thread> spool;
        for (uint32_t t = 0; t < threads; ++t) spool.emplace_back(skill_worker, t);
        for (auto& th : spool) th.join();
        double sw = 0.0;
        for (double x : sw_wins) sw += x;
        out.skill_wr = sw / static_cast<double>(skill_games);
    }

    return out;
}

} // namespace verideck::core
