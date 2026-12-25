#include "verideck/evolution.hpp"
#include "verideck/core/stats_and_solvers.hpp"
#include <algorithm>
#include <atomic>
#include <cmath>
#include <numeric>
#include <set>
#include <stdexcept>
#include <thread>
#include <utility>

namespace verideck {

namespace {

uint32_t clamp_deck_size(const CardDatabase& db, uint32_t deck_size, uint32_t max_copies) {
    uint32_t max_possible = static_cast<uint32_t>(db.size()) * std::max<uint32_t>(1, max_copies);
    return std::min<uint32_t>(deck_size, max_possible);
}

inline double compute_paired_se(const std::vector<double>& diffs, double mean) {
    return verideck::core::compute_paired_se(diffs, mean);
}

inline std::pair<double, double> wilson_ci_95(double wins, uint32_t total) {
    return verideck::core::wilson_interval(wins, total);
}

inline std::vector<uint32_t> allocate_largest_remainder(const std::vector<double>& weights, uint32_t total_budget) {
    return verideck::core::allocate_largest_remainder(weights, total_budget);
}

std::vector<bool> pick_allowed_factions(const CardDatabase& db,
                                        Rng& rng,
                                        uint32_t target_size,
                                        uint32_t copies,
                                        int exclude_cid = -1,
                                        uint8_t required_faction = 0,
                                        int max_factions_override = -1) {
    std::size_t nf = db.faction_names.size();
    std::vector<bool> allowed(nf, true);
    uint8_t limit = (max_factions_override >= 0)
        ? static_cast<uint8_t>(max_factions_override)
        : db.rules.max_factions;
    if (limit == 0 || nf <= 1) return allowed;

    std::vector<uint32_t> avail_by_faction(nf, 0);
    for (uint16_t cid = 0; cid < db.size(); ++cid) {
        if (static_cast<int>(cid) == exclude_cid && db.size() > 1) continue;
        uint8_t fid = db.get(cid).faction_id;
        if (fid < nf) avail_by_faction[fid] += copies;
    }

    std::vector<uint8_t> non_neutral;
    for (std::size_t f = 1; f < nf; ++f) {
        if (avail_by_faction[f] > 0) non_neutral.push_back(static_cast<uint8_t>(f));
    }
    if (non_neutral.size() <= limit) return allowed;

    auto build_attempt = [&](const std::vector<uint8_t>& order, std::vector<bool>& cand) -> uint32_t {
        cand.assign(nf, false);
        cand[0] = true;
        uint32_t pool_total = avail_by_faction[0];
        uint32_t picked = 0;
        if (required_faction != 0 && required_faction < nf && avail_by_faction[required_faction] > 0) {
            cand[required_faction] = true;
            pool_total += avail_by_faction[required_faction];
            picked++;
        }
        for (uint8_t f : order) {
            if (picked >= limit) break;
            if (!cand[f]) {
                cand[f] = true;
                pool_total += avail_by_faction[f];
                picked++;
            }
        }
        return pool_total;
    };

    std::vector<bool> best_allowed(nf, false);
    uint32_t best_total = 0;
    for (int attempt = 0; attempt < 24; ++attempt) {
        std::vector<uint8_t> order = non_neutral;
        rng.shuffle(order.data(), order.size());
        std::vector<bool> cand;
        uint32_t total = build_attempt(order, cand);
        if (total >= target_size) return cand;
        if (total > best_total) {
            best_total = total;
            best_allowed = std::move(cand);
        }
    }

    std::vector<uint8_t> sorted_factions = non_neutral;
    std::sort(sorted_factions.begin(), sorted_factions.end(), [&](uint8_t a, uint8_t b) {
        return avail_by_faction[a] > avail_by_faction[b];
    });
    std::vector<bool> greedy_cand;
    uint32_t greedy_total = build_attempt(sorted_factions, greedy_cand);
    return (greedy_total >= best_total) ? greedy_cand : best_allowed;
}

std::vector<uint16_t> make_valid_deck(const CardDatabase& db,
                                      uint32_t deck_size,
                                      uint32_t max_copies,
                                      Rng& rng,
                                      int exclude_cid = -1,
                                      uint8_t required_faction = 0,
                                      int max_factions_override = -1) {
    uint32_t copies = std::max<uint32_t>(1, max_copies);
    uint32_t target_size = clamp_deck_size(db, deck_size, copies);
    std::vector<bool> allowed_factions = pick_allowed_factions(
        db, rng, target_size, copies, exclude_cid, required_faction, max_factions_override);

    std::vector<uint16_t> pool;
    pool.reserve(db.size() * copies);
    for (uint16_t cid = 0; cid < db.size(); ++cid) {
        if (static_cast<int>(cid) == exclude_cid && db.size() > 1) continue;
        uint8_t fid = db.get(cid).faction_id;
        if (fid < allowed_factions.size() && !allowed_factions[fid]) continue;
        for (uint32_t k = 0; k < copies; ++k) pool.push_back(cid);
    }
    if (pool.empty()) {
        for (uint16_t cid = 0; cid < db.size(); ++cid) {
            if (static_cast<int>(cid) == exclude_cid && db.size() > 1) continue;
            for (uint32_t k = 0; k < copies; ++k) pool.push_back(cid);
        }
    }
    rng.shuffle(pool.data(), pool.size());
    if (pool.size() > target_size) pool.resize(target_size);
    std::sort(pool.begin(), pool.end());
    return pool;
}

std::vector<uint16_t> mutate_deck(const std::vector<uint16_t>& parent,
                                  const CardDatabase& db,
                                  uint32_t max_copies,
                                  Rng& rng) {
    if (parent.empty() || db.size() <= 1) return parent;
    uint32_t copies = std::max<uint32_t>(1, max_copies);
    uint8_t max_factions = db.rules.max_factions;
    std::vector<uint16_t> child = parent;
    std::vector<uint32_t> counts(db.size(), 0);
    std::vector<uint32_t> faction_counts(db.faction_names.size(), 0);
    uint32_t distinct_factions = 0;

    for (uint16_t cid : child) {
        counts[cid]++;
        uint8_t fid = db.get(cid).faction_id;
        if (fid != 0) {
            if (faction_counts[fid] == 0) distinct_factions++;
            faction_counts[fid]++;
        }
    }

    uint32_t mutations = 1 + rng.next_uint(3);
    for (uint32_t m = 0; m < mutations; ++m) {
        std::size_t idx = rng.next_uint(static_cast<uint32_t>(child.size()));
        uint16_t old_cid = child[idx];
        uint8_t old_fid = db.get(old_cid).faction_id;

        for (int tries = 0; tries < 24; ++tries) {
            uint16_t new_cid = static_cast<uint16_t>(rng.next_uint(db.size()));
            if (new_cid == old_cid || counts[new_cid] >= copies) continue;
            uint8_t new_fid = db.get(new_cid).faction_id;

            if (max_factions > 0 && new_fid != 0 && new_fid != old_fid) {
                uint32_t next_distinct = distinct_factions;
                if (old_fid != 0 && faction_counts[old_fid] == 1) next_distinct--;
                if (faction_counts[new_fid] == 0) next_distinct++;
                if (next_distinct > max_factions) continue;
            }

            counts[old_cid]--;
            counts[new_cid]++;
            if (old_fid != 0) {
                faction_counts[old_fid]--;
                if (faction_counts[old_fid] == 0) distinct_factions--;
            }
            if (new_fid != 0) {
                if (faction_counts[new_fid] == 0) distinct_factions++;
                faction_counts[new_fid]++;
            }
            child[idx] = new_cid;
            break;
        }
    }
    std::sort(child.begin(), child.end());
    return child;
}

std::vector<uint16_t> crossover_decks(const std::vector<uint16_t>& a,
                                      const std::vector<uint16_t>& b,
                                      const CardDatabase& db,
                                      uint32_t deck_size,
                                      uint32_t max_copies,
                                      Rng& rng) {
    uint32_t copies = std::max<uint32_t>(1, max_copies);
    uint8_t max_factions = db.rules.max_factions;
    uint32_t target_size = clamp_deck_size(db, deck_size, copies);
    std::vector<uint16_t> merged;
    merged.reserve(a.size() + b.size());
    merged.insert(merged.end(), a.begin(), a.end());
    merged.insert(merged.end(), b.begin(), b.end());
    rng.shuffle(merged.data(), merged.size());

    std::vector<uint16_t> child;
    child.reserve(target_size);
    std::vector<uint32_t> counts(db.size(), 0);
    std::vector<bool> used_factions(db.faction_names.size(), false);
    uint32_t used_faction_count = 0;

    auto can_add = [&](uint16_t cid) -> bool {
        if (counts[cid] >= copies) return false;
        uint8_t fid = db.get(cid).faction_id;
        if (max_factions > 0 && fid != 0 && !used_factions[fid] && used_faction_count >= max_factions) {
            return false;
        }
        return true;
    };
    auto add_card = [&](uint16_t cid) {
        counts[cid]++;
        uint8_t fid = db.get(cid).faction_id;
        if (fid != 0 && !used_factions[fid]) {
            used_factions[fid] = true;
            used_faction_count++;
        }
        child.push_back(cid);
    };

    for (uint16_t cid : merged) {
        if (child.size() >= target_size) break;
        if (can_add(cid)) add_card(cid);
    }
    if (child.size() < target_size) {
        std::vector<uint16_t> remaining;
        remaining.reserve(db.size() * copies);
        for (uint16_t cid = 0; cid < db.size(); ++cid) {
            for (uint32_t k = counts[cid]; k < copies; ++k) remaining.push_back(cid);
        }
        rng.shuffle(remaining.data(), remaining.size());
        for (uint16_t cid : remaining) {
            if (child.size() >= target_size) break;
            if (can_add(cid)) add_card(cid);
        }
    }
    if (child.size() < target_size) {
        return make_valid_deck(db, target_size, copies, rng);
    }
    std::sort(child.begin(), child.end());
    return child;
}

int8_t play_fast_match(const GameEngine& engine,
                       const std::vector<uint16_t>& d0,
                       const std::vector<uint16_t>& d1,
                       Agent& a0,
                       Agent& a1,
                       uint64_t seed,
                       uint16_t* out_turns = nullptr,
                       bool* out_loop = nullptr) {
    GameState st = engine.init_match(d0, d1, seed);
    Rng ai_rng(seed ^ 0x55AA55AA55AA55AAULL);
    while (!st.game_over) {
        Agent& ag = (st.current_player == 0) ? a0 : a1;
        Action act = ag.choose_action(engine, st, ai_rng);
        engine.apply_action(st, act);
    }
    if (out_turns) *out_turns = st.turn_number;
    if (out_loop) *out_loop = st.infinite_loop_detected;
    return st.winner;
}

double match_score_for(int8_t winner, uint8_t side) {
    if (winner == static_cast<int8_t>(side)) return 1.0;
    if (winner == -1) return 0.5;
    return 0.0;
}

AblationResult eval_single_card_ablation_detailed(const GameEngine& engine,
                                                  uint16_t cid,
                                                  uint32_t deck_size,
                                                  uint32_t pairs,
                                                  uint32_t ismcts_iters,
                                                  uint64_t seed) {
    AblationResult out;
    out.pairs = pairs;
    const auto& db = engine.db();
    if (db.size() == 0 || pairs == 0) return out;
    Rng rng(seed);
    ISMCTSAgent a0({ismcts_iters, 1.414, 24});
    ISMCTSAgent a1({ismcts_iters, 1.414, 24});
    constexpr uint32_t max_copies = 2;
    uint8_t target_faction = db.get(cid).faction_id;

    bool has_other_in_faction = false;
    if (target_faction != 0) {
        for (uint16_t other = 0; other < db.size(); ++other) {
            if (other != cid && db.get(other).faction_id == target_faction) {
                has_other_in_faction = true;
                break;
            }
        }
    }
    uint8_t base_req_faction = has_other_in_faction ? target_faction : 0;
    int base_max_factions = -1;
    if (target_faction != 0 && !has_other_in_faction && db.rules.max_factions > 0) {
        base_max_factions = (db.rules.max_factions > 1)
            ? static_cast<int>(db.rules.max_factions - 1)
            : 0;
    }

    std::vector<double> pair_diffs;
    pair_diffs.reserve(pairs);
    double sum_diff = 0.0;

    for (uint32_t p = 0; p < pairs; ++p) {
        std::vector<uint16_t> base;
        if (base_max_factions == 0) {
            uint32_t target_sz = clamp_deck_size(db, deck_size, max_copies);
            std::vector<uint16_t> neutral_pool;
            for (uint16_t k = 0; k < db.size(); ++k) {
                if (k != cid && db.get(k).faction_id == 0) {
                    for (uint32_t c = 0; c < max_copies; ++c) neutral_pool.push_back(k);
                }
            }
            if (neutral_pool.size() >= target_sz) {
                rng.shuffle(neutral_pool.data(), neutral_pool.size());
                neutral_pool.resize(target_sz);
                std::sort(neutral_pool.begin(), neutral_pool.end());
                base = std::move(neutral_pool);
            } else {
                base = make_valid_deck(db, deck_size, max_copies, rng, static_cast<int>(cid), 0, -1);
            }
        } else {
            base = make_valid_deck(
                db, deck_size, max_copies, rng, static_cast<int>(cid), base_req_faction, base_max_factions);
        }
        if (base.empty()) base.push_back(cid);

        std::vector<uint16_t> test_deck = base;
        std::size_t idx0 = rng.next_uint(static_cast<uint32_t>(test_deck.size()));
        test_deck[idx0] = cid;
        if (test_deck.size() > 1) {
            std::size_t idx1 = (idx0 + 1 + rng.next_uint(static_cast<uint32_t>(test_deck.size() - 1))) % test_deck.size();
            test_deck[idx1] = cid;
        }

        uint64_t s0 = rng.next_u64();
        int8_t w0 = play_fast_match(engine, test_deck, base, a0, a1, s0);
        double pts0 = match_score_for(w0, 0);

        uint64_t s1 = rng.next_u64();
        int8_t w1 = play_fast_match(engine, base, test_deck, a0, a1, s1);
        double pts1 = match_score_for(w1, 1);

        // 对称净胜分 d_p in {-0.5, -0.25, 0, +0.25, +0.5}
        double dp = 0.5 * (pts0 + pts1) - 0.5;
        pair_diffs.push_back(dp);
        sum_diff += dp;

        // Sequential Racing（顺序早停，含 O'Brien-Fleming 风格的 alpha-spending 收紧：16 对处 3.00σ，32 对处 2.58σ）
        uint32_t done = p + 1;
        if (pairs > 16 && (done == 16 || done == 32) && done < pairs) {
            double cur_mean = sum_diff / static_cast<double>(done);
            double cur_se = std::max(compute_paired_se(pair_diffs, cur_mean), 0.025);
            double abs_m = std::abs(cur_mean);
            double z_crit = (done == 16) ? 3.00 : 2.58;
            if ((abs_m - z_crit * cur_se > 0.08) || (abs_m + z_crit * cur_se < 0.04)) {
                break;
            }
        }
    }

    out.pairs = static_cast<uint32_t>(pair_diffs.size());
    out.delta = (out.pairs > 0) ? (sum_diff / static_cast<double>(out.pairs)) : 0.0;
    out.paired_se = compute_paired_se(pair_diffs, out.delta);
    return out;
}


void apply_global_rule_param(GameRules& rules, const std::string& param_name, int val, int& orig_out) {
    auto require_range = [&](int lo, int hi) {
        if (val < lo || val > hi) {
            throw std::runtime_error("Rule parameter '" + param_name + "' value out of range [" +
                                     std::to_string(lo) + ", " + std::to_string(hi) + "]: " + std::to_string(val));
        }
    };
    if (param_name == "hero_hp") {
        orig_out = rules.hero_hp;
        require_range(1, 200);
        rules.hero_hp = static_cast<int16_t>(val);
    } else if (param_name == "max_mana") {
        orig_out = rules.max_mana;
        require_range(1, 30);
        rules.max_mana = static_cast<uint8_t>(val);
    } else if (param_name == "starting_hand") {
        orig_out = rules.starting_hand;
        require_range(0, static_cast<int>(MAX_HAND_SIZE));
        rules.starting_hand = static_cast<uint8_t>(val);
    } else if (param_name == "second_player_extra_draw") {
        orig_out = rules.second_player_extra_draw;
        require_range(0, 5);
        rules.second_player_extra_draw = static_cast<uint8_t>(val);
    } else if (param_name == "second_player_bonus_mana") {
        orig_out = rules.second_player_bonus_mana;
        require_range(0, 5);
        rules.second_player_bonus_mana = static_cast<uint8_t>(val);
    } else if (param_name == "max_discards_per_turn") {
        orig_out = rules.max_discards_per_turn;
        require_range(0, 10);
        rules.max_discards_per_turn = static_cast<uint8_t>(val);
    } else if (param_name == "max_spell_mana") {
        orig_out = rules.max_spell_mana;
        require_range(0, 10);
        rules.max_spell_mana = static_cast<uint8_t>(val);
    } else if (param_name == "evolve_points") {
        orig_out = rules.evolve_points;
        require_range(0, 10);
        rules.evolve_points = static_cast<uint8_t>(val);
    } else if (param_name == "evolve_unlock_turn") {
        orig_out = rules.evolve_unlock_turn;
        require_range(1, 30);
        rules.evolve_unlock_turn = static_cast<uint8_t>(val);
    } else if (param_name == "second_player_extra_evolve") {
        orig_out = rules.second_player_extra_evolve;
        require_range(0, 5);
        rules.second_player_extra_evolve = static_cast<uint8_t>(val);
    } else if (param_name == "hero_power_cost") {
        orig_out = rules.hero_power_cost;
        require_range(0, 15);
        rules.hero_power_cost = static_cast<uint8_t>(val);
    } else if (param_name == "max_turns") {
        orig_out = rules.max_turns;
        require_range(1, 200);
        rules.max_turns = static_cast<uint16_t>(val);
    } else {
        throw std::runtime_error("Unsupported --sweep-rule parameter: " + param_name);
    }
}

} // namespace

std::vector<uint16_t> build_legal_random_deck(const CardDatabase& db,
                                              uint32_t deck_size,
                                              uint32_t max_copies,
                                              Rng& rng) {
    return make_valid_deck(db, deck_size, max_copies, rng);
}

std::vector<std::pair<uint32_t, uint32_t>> build_circulant_pairings(uint32_t n, uint32_t target_deg) {
    return verideck::core::build_circulant_pairings(n, target_deg);
}

std::vector<double> solve_bradley_terry_mm(const std::vector<double>& heur_wr,
                                           const std::vector<double>& wins,
                                           const std::vector<std::vector<uint32_t>>& games_matrix,
                                           double k0,
                                           uint32_t iterations) {
    return verideck::core::solve_bradley_terry_mm(heur_wr, wins, games_matrix, k0, iterations);
}

bool build_substituted_deck(const CardDatabase& db,
                            const std::vector<uint16_t>& host_deck,
                            uint16_t cid,
                            uint32_t max_copies,
                            Rng& rng,
                            std::vector<uint16_t>& out_sub,
                            uint32_t& out_replaced) {
    out_sub = host_deck;
    std::vector<std::size_t> cid_indices;
    std::vector<uint32_t> counts(db.size(), 0);
    std::vector<bool> used_factions(db.faction_names.size(), false);
    uint32_t used_faction_count = 0;
    out_replaced = 0;

    for (std::size_t idx = 0; idx < host_deck.size(); ++idx) {
        uint16_t k = host_deck[idx];
        if (k == cid) {
            cid_indices.push_back(idx);
            out_replaced++;
            continue;
        }
        counts[k]++;
        uint8_t fid = db.get(k).faction_id;
        if (fid != 0 && fid < used_factions.size() && !used_factions[fid]) {
            used_factions[fid] = true;
            used_faction_count++;
        }
    }
    if (cid_indices.empty()) return true;

    struct SubCand {
        uint16_t id;
        int cost_dist;
        uint64_t tie;
    };
    int target_cost = static_cast<int>(db.get(cid).cost);
    uint8_t max_factions = db.rules.max_factions;
    std::vector<SubCand> same_faction_pool;
    std::vector<SubCand> fallback_pool;
    for (uint16_t k = 0; k < db.size(); ++k) {
        if (k == cid || counts[k] >= max_copies) continue;
        uint8_t fid = db.get(k).faction_id;
        bool in_existing = (fid == 0) || (fid < used_factions.size() && used_factions[fid]);
        int dist = std::abs(static_cast<int>(db.get(k).cost) - target_cost);
        for (uint32_t c = counts[k]; c < max_copies; ++c) {
            SubCand sc{k, dist, rng.next_u64()};
            if (in_existing) same_faction_pool.push_back(sc);
            else fallback_pool.push_back(sc);
        }
    }
    auto cmp_cand = [](const SubCand& a, const SubCand& b) {
        if (a.cost_dist != b.cost_dist) return a.cost_dist < b.cost_dist;
        return a.tie < b.tie;
    };
    std::sort(same_faction_pool.begin(), same_faction_pool.end(), cmp_cand);

    std::size_t filled = 0;
    for (const auto& sc : same_faction_pool) {
        if (filled >= cid_indices.size()) break;
        if (counts[sc.id] < max_copies) {
            out_sub[cid_indices[filled++]] = sc.id;
            counts[sc.id]++;
        }
    }
    if (filled < cid_indices.size()) {
        std::sort(fallback_pool.begin(), fallback_pool.end(), cmp_cand);
        for (const auto& sc : fallback_pool) {
            if (filled >= cid_indices.size()) break;
            if (counts[sc.id] >= max_copies) continue;
            uint8_t fid = db.get(sc.id).faction_id;
            if (max_factions > 0 && fid != 0 && !used_factions[fid] && used_faction_count >= max_factions) {
                continue;
            }
            out_sub[cid_indices[filled++]] = sc.id;
            counts[sc.id]++;
            if (fid != 0 && !used_factions[fid]) {
                used_factions[fid] = true;
                used_faction_count++;
            }
        }
    }
    // 不调用 std::sort(out_sub)：保持非 cid 槽位原序以实现 CRN 同种子洗牌精确对齐
    return filled == cid_indices.size();
}

std::vector<double> solve_mwu_nash(const std::vector<std::vector<double>>& payoff_matrix,
                                   uint32_t iterations) {
    return verideck::core::solve_mwu_nash(payoff_matrix, iterations);
}

EvolutionResult run_deck_evolution(const GameEngine& engine,
                                   const EvolutionConfig& cfg,
                                   uint64_t seed) {
    const auto& db = engine.db();
    Rng rng(seed);
    uint32_t threads = std::max<uint32_t>(1, cfg.num_threads);
    uint32_t pop_size = std::max<uint32_t>(2, cfg.population_size);
    uint32_t max_copies = std::max<uint32_t>(1, cfg.max_copies);
    uint32_t deck_size = clamp_deck_size(db, cfg.deck_size, max_copies);

    std::vector<EvolvedDeckInfo> pop(pop_size);
    for (auto& d : pop) {
        d.cards = make_valid_deck(db, deck_size, max_copies, rng);
    }

    // v2.3.1: 规则自适应 2D MAP-Elites 生态档案库（轴 0: 主阵营或法术占比 3 桶；轴 1: 合法卡组均费样本四分位 4 档）
    MapElitesArchive map_elites;
    const bool use_faction_axis = (db.rules.max_factions > 0 && db.faction_names.size() > 2);
    if (use_faction_axis) {
        map_elites.axis0_name = "Primary Faction";
        for (std::size_t fid = 1; fid < db.faction_names.size(); ++fid) {
            map_elites.axis0_labels.push_back(db.faction_names[fid]);
        }
    } else {
        map_elites.axis0_name = "Spell Ratio";
        map_elites.axis0_labels = {"Board (<20%)", "Balanced (20-45%)", "Spell (>=45%)"};
    }
    // 按合法构筑卡组均费分布（而非单卡费用）切四分位，避免平均方差压缩导致两侧列结构性死空
    std::vector<double> sample_deck_avgs;
    sample_deck_avgs.reserve(128);
    Rng bin_rng(seed ^ 0x517CC1B727220A95ULL);
    for (int s = 0; s < 128; ++s) {
        auto sd = make_valid_deck(db, deck_size, max_copies, bin_rng);
        if (sd.empty()) continue;
        double sc = 0.0;
        for (uint16_t cid : sd) sc += static_cast<double>(db.get(cid).cost);
        sample_deck_avgs.push_back(sc / static_cast<double>(sd.size()));
    }
    std::sort(sample_deck_avgs.begin(), sample_deck_avgs.end());
    auto pct = [&](double q) -> double {
        if (sample_deck_avgs.empty()) return 2.5;
        std::size_t idx = static_cast<std::size_t>(q * static_cast<double>(sample_deck_avgs.size() - 1));
        return sample_deck_avgs[std::min(idx, sample_deck_avgs.size() - 1)];
    };
    const double q25 = pct(0.25), q50 = pct(0.50), q75 = pct(0.75);
    map_elites.axis1_labels = {"Aggro (<=Q25)", "Tempo (Q25-Q50)", "Midrange (Q50-Q75)", "Control (>Q75)"};
    const uint32_t me_rows = static_cast<uint32_t>(map_elites.axis0_labels.size());
    const uint32_t me_cols = 4;
    map_elites.cells.resize(me_rows * me_cols);
    for (uint32_t r = 0; r < me_rows; ++r) {
        for (uint32_t c = 0; c < me_cols; ++c) {
            map_elites.cells[r * me_cols + c].row = r;
            map_elites.cells[r * me_cols + c].col = c;
        }
    }
    HeuristicAgent me_h0, me_h1;
    auto update_map_elites = [&](const std::vector<uint16_t>& cards, double fitness, uint32_t gen_idx) {
        if (cards.empty() || me_rows == 0) return;
        double sum_cost = 0.0;
        uint32_t spells = 0;
        std::vector<uint32_t> f_cnt(db.faction_names.size(), 0);
        for (uint16_t cid : cards) {
            const auto& cd = db.get(cid);
            sum_cost += static_cast<double>(cd.cost);
            if (cd.type == CardType::Spell) spells++;
            if (cd.faction_id < f_cnt.size()) f_cnt[cd.faction_id]++;
        }
        double avg_cost = sum_cost / static_cast<double>(cards.size());
        double sp_ratio = static_cast<double>(spells) / static_cast<double>(cards.size());
        uint32_t r = 0;
        if (use_faction_axis) {
            uint32_t best_cnt = 0;
            for (std::size_t fid = 1; fid < f_cnt.size(); ++fid) {
                if (f_cnt[fid] > best_cnt) { best_cnt = f_cnt[fid]; r = static_cast<uint32_t>(fid - 1); }
            }
        } else {
            r = (sp_ratio < 0.20) ? 0u : (sp_ratio < 0.45 ? 1u : 2u);
        }
        uint32_t c = (avg_cost <= q25) ? 0u : (avg_cost <= q50 ? 1u : (avg_cost <= q75 ? 2u : 3u));
        auto& cell = map_elites.cells[r * me_cols + c];
        bool replace = false;
        if (!cell.occupied) {
            replace = true;
        } else if (cell.cards == cards) {
            if (gen_idx >= cell.generation) {
                cell.fitness = fitness;
                cell.generation = gen_idx;
            }
            return;
        } else if (gen_idx == cell.generation) {
            replace = (fitness > cell.fitness);
        } else {
            // 跨代竞争禁止直接比较不可比胜率：用 4 局镜像直接对抗（<0.1ms）杜绝第 1 代弱卡组永久占坑
            double h2h_w = 0.0;
            for (int g = 0; g < 2; ++g) {
                uint64_t s0 = rng.next_u64();
                uint64_t s1 = rng.next_u64();
                h2h_w += match_score_for(play_fast_match(engine, cards, cell.cards, me_h0, me_h1, s0), 0);
                h2h_w += match_score_for(play_fast_match(engine, cell.cards, cards, me_h0, me_h1, s1), 1);
            }
            replace = (h2h_w > 2.0) || (h2h_w == 2.0 && gen_idx > cell.generation);
        }
        if (replace) {
            cell.occupied = true;
            cell.generation = gen_idx;
            cell.fitness = fitness;
            cell.avg_cost = avg_cost;
            cell.spell_ratio = sp_ratio;
            cell.cards = cards;
        }
    };

    for (uint32_t gen = 0; gen < cfg.generations; ++gen) {
        // 1. 普通代全循环 HeuristicAgent 评估（高速低方差先验）
        std::vector<double> wins(pop_size, 0.0);
        std::vector<uint32_t> games(pop_size, 0);

        struct PairJob { uint32_t i, j; uint64_t s0, s1; };
        std::vector<PairJob> jobs;
        for (uint32_t i = 0; i < pop_size; ++i) {
            for (uint32_t j = i + 1; j < pop_size; ++j) {
                jobs.push_back({i, j, rng.next_u64(), rng.next_u64()});
            }
        }

        std::vector<std::vector<double>> t_wins(threads, std::vector<double>(pop_size, 0.0));
        std::vector<std::vector<uint32_t>> t_games(threads, std::vector<uint32_t>(pop_size, 0));
        std::atomic<std::size_t> next_job{0};

        auto worker = [&](uint32_t tid) {
            HeuristicAgent ha0, ha1;
            while (true) {
                std::size_t idx = next_job.fetch_add(1);
                if (idx >= jobs.size()) break;
                const auto& jb = jobs[idx];
                int8_t w0 = play_fast_match(engine, pop[jb.i].cards, pop[jb.j].cards, ha0, ha1, jb.s0);
                t_wins[tid][jb.i] += match_score_for(w0, 0);
                t_wins[tid][jb.j] += match_score_for(w0, 1);
                t_games[tid][jb.i]++; t_games[tid][jb.j]++;

                int8_t w1 = play_fast_match(engine, pop[jb.j].cards, pop[jb.i].cards, ha0, ha1, jb.s1);
                t_wins[tid][jb.j] += match_score_for(w1, 0);
                t_wins[tid][jb.i] += match_score_for(w1, 1);
                t_games[tid][jb.i]++; t_games[tid][jb.j]++;
            }
        };

        std::vector<std::thread> pool;
        for (uint32_t t = 0; t < threads; ++t) pool.emplace_back(worker, t);
        for (auto& th : pool) th.join();

        for (uint32_t t = 0; t < threads; ++t) {
            for (uint32_t i = 0; i < pop_size; ++i) {
                wins[i] += t_wins[t][i];
                games[i] += t_games[t][i];
            }
        }
        for (uint32_t i = 0; i < pop_size; ++i) {
            pop[i].fitness = (games[i] > 0) ? (wins[i] / games[i]) : 0.5;
        }
        std::sort(pop.begin(), pop.end(), [](const auto& a, const auto& b) {
            return a.fitness > b.fitness;
        });

        // 2. 周期互质步长循环扩展图 IS-MCTS + Home-Advantage Bradley-Terry (MM) 排位（第 5/10/15 代）
        bool run_swiss_mcts = (cfg.mcts_eval_interval > 0) && (((gen + 1) % cfg.mcts_eval_interval) == 0);
        if (run_swiss_mcts && cfg.mcts_swiss_iters > 0 && cfg.mcts_swiss_opponents > 0) {
            uint32_t target_opp = std::min<uint32_t>(pop_size - 1, cfg.mcts_swiss_opponents);
            auto pairings = build_circulant_pairings(pop_size, target_opp);
            std::vector<PairJob> swiss_jobs;
            swiss_jobs.reserve(pairings.size());
            std::vector<std::vector<uint32_t>> p0_games(pop_size, std::vector<uint32_t>(pop_size, 0));
            for (const auto& [u, v] : pairings) {
                swiss_jobs.push_back({u, v, rng.next_u64(), rng.next_u64()});
                p0_games[u][v] += 1;
                p0_games[v][u] += 1;
            }

            std::vector<double> job_w0(swiss_jobs.size(), 0.5);
            std::vector<double> job_w1(swiss_jobs.size(), 0.5);
            std::atomic<std::size_t> next_sjob{0};

            auto sworker = [&]() {
                ISMCTSAgent ai0({cfg.mcts_swiss_iters, 1.414, 24});
                ISMCTSAgent ai1({cfg.mcts_swiss_iters, 1.414, 24});
                while (true) {
                    std::size_t idx = next_sjob.fetch_add(1);
                    if (idx >= swiss_jobs.size()) break;
                    const auto& jb = swiss_jobs[idx];
                    int8_t w0 = play_fast_match(engine, pop[jb.i].cards, pop[jb.j].cards, ai0, ai1, jb.s0);
                    job_w0[idx] = match_score_for(w0, 0);
                    int8_t w1 = play_fast_match(engine, pop[jb.j].cards, pop[jb.i].cards, ai0, ai1, jb.s1);
                    job_w1[idx] = match_score_for(w1, 0);
                }
            };

            std::vector<std::thread> spool;
            for (uint32_t t = 0; t < threads; ++t) spool.emplace_back(sworker);
            for (auto& th : spool) th.join();

            std::vector<std::vector<double>> p0_wins(pop_size, std::vector<double>(pop_size, 0.0));
            for (std::size_t idx = 0; idx < swiss_jobs.size(); ++idx) {
                const auto& jb = swiss_jobs[idx];
                p0_wins[jb.i][jb.j] += job_w0[idx];
                p0_wins[jb.j][jb.i] += job_w1[idx];
            }
            std::vector<double> heur_wrs(pop_size, 0.5);
            for (uint32_t i = 0; i < pop_size; ++i) heur_wrs[i] = pop[i].fitness;
            auto hab = verideck::core::solve_home_advantage_bt_mm(heur_wrs, p0_wins, p0_games, 2.0, 2.0, 40);
            for (uint32_t i = 0; i < pop_size; ++i) pop[i].fitness = hab.rating[i];
            std::sort(pop.begin(), pop.end(), [](const auto& a, const auto& b) {
                return a.fitness > b.fitness;
            });
        }

        for (uint32_t i = 0; i < pop_size; ++i) {
            update_map_elites(pop[i].cards, pop[i].fitness, gen);
        }

        // 3. 多样性保底 Hall of Fame（单阵营覆盖按各阵营最优适应度降序截断 / 无阵营则按均费曲线分层）
        if (gen + 1 < cfg.generations) {
            uint32_t elite = std::min<uint32_t>(pop_size, std::max<uint32_t>(2, pop_size / 2));
            uint32_t reserve_cap = std::max<uint32_t>(1, elite / 2);
            std::vector<bool> picked(pop_size, false);
            std::vector<EvolvedDeckInfo> elites;
            elites.reserve(elite);

            if (db.rules.max_factions > 0 && db.faction_names.size() > 1) {
                std::vector<std::pair<double, uint32_t>> faction_champs;
                for (std::size_t fid = 1; fid < db.faction_names.size(); ++fid) {
                    for (uint32_t i = 0; i < pop_size; ++i) {
                        bool has_f = false;
                        for (uint16_t cid : pop[i].cards) {
                            if (db.get(cid).faction_id == fid) { has_f = true; break; }
                        }
                        if (has_f) {
                            faction_champs.push_back({pop[i].fitness, i});
                            break;
                        }
                    }
                }
                std::sort(faction_champs.begin(), faction_champs.end(), [](const auto& a, const auto& b) {
                    if (a.first != b.first) return a.first > b.first;
                    return a.second < b.second;
                });
                for (const auto& fc : faction_champs) {
                    if (elites.size() >= reserve_cap) break;
                    if (!picked[fc.second]) {
                        picked[fc.second] = true;
                        elites.push_back(pop[fc.second]);
                    }
                }
            } else {
                int bucket_best[3] = {-1, -1, -1};
                for (uint32_t i = 0; i < pop_size; ++i) {
                    double avg_cost = 0.0;
                    for (uint16_t cid : pop[i].cards) avg_cost += db.get(cid).cost;
                    if (!pop[i].cards.empty()) avg_cost /= static_cast<double>(pop[i].cards.size());
                    int b = (avg_cost <= 2.5) ? 0 : (avg_cost >= 3.5 ? 2 : 1);
                    if (bucket_best[b] == -1) bucket_best[b] = static_cast<int>(i);
                }
                std::vector<std::pair<double, uint32_t>> curve_champs;
                for (int b = 0; b < 3; ++b) {
                    if (bucket_best[b] >= 0) {
                        uint32_t idx = static_cast<uint32_t>(bucket_best[b]);
                        curve_champs.push_back({pop[idx].fitness, idx});
                    }
                }
                std::sort(curve_champs.begin(), curve_champs.end(), [](const auto& a, const auto& b) {
                    return a.first > b.first;
                });
                for (const auto& cc : curve_champs) {
                    if (elites.size() >= reserve_cap) break;
                    if (!picked[cc.second]) {
                        picked[cc.second] = true;
                        elites.push_back(pop[cc.second]);
                    }
                }
            }

            for (uint32_t i = 0; i < pop_size && elites.size() < elite; ++i) {
                if (!picked[i]) {
                    picked[i] = true;
                    elites.push_back(pop[i]);
                }
            }
            std::sort(elites.begin(), elites.end(), [](const auto& a, const auto& b) {
                return a.fitness > b.fitness;
            });
            for (uint32_t i = 0; i < elite; ++i) pop[i] = elites[i];
            std::vector<const std::vector<uint16_t>*> archive_parents;
            for (const auto& cell : map_elites.cells) {
                if (cell.occupied && !cell.cards.empty()) archive_parents.push_back(&cell.cards);
            }
            for (uint32_t i = elite; i < pop_size; ++i) {
                // v2.3.1 真 QD 探索：30% 子代父母从 MAP-Elites 已占格中抽取，防止生态坍缩到单一快攻
                const auto& par1 = (!archive_parents.empty() && rng.next_uint(10) < 3)
                    ? *archive_parents[rng.next_uint(static_cast<uint32_t>(archive_parents.size()))]
                    : pop[rng.next_uint(elite)].cards;
                const auto& par2 = (!archive_parents.empty() && rng.next_uint(10) < 3)
                    ? *archive_parents[rng.next_uint(static_cast<uint32_t>(archive_parents.size()))]
                    : pop[rng.next_uint(elite)].cards;
                auto child = crossover_decks(par1, par2, db, deck_size, max_copies, rng);
                pop[i].cards = mutate_deck(child, db, max_copies, rng);
            }
        }
    }

    EvolutionResult res;
    res.card_inclusion_rate.assign(db.size(), 0.0);
    uint32_t elite_n = std::min<uint32_t>(pop_size, std::max<uint32_t>(2, pop_size / 2));
    for (uint32_t i = 0; i < elite_n; ++i) {
        for (uint16_t cid : pop[i].cards) {
            res.card_inclusion_rate[cid] += 1.0 / (elite_n * max_copies);
        }
    }

    std::set<std::vector<uint16_t>> seen_decks;
    for (const auto& d : pop) {
        if (res.top_decks.size() >= cfg.top_decks_for_matrix) break;
        if (seen_decks.insert(d.cards).second) {
            res.top_decks.push_back(d);
        }
    }
    uint32_t n_top = static_cast<uint32_t>(res.top_decks.size());
    res.payoff_matrix.assign(n_top, std::vector<double>(n_top, 0.5));

    struct MatrixJob { uint32_t i, j; };
    std::vector<MatrixJob> mjobs;
    for (uint32_t i = 0; i < n_top; ++i) {
        for (uint32_t j = i + 1; j < n_top; ++j) mjobs.push_back({i, j});
    }

    std::atomic<std::size_t> next_mjob{0};
    uint32_t games_per_pair = std::max<uint32_t>(1, cfg.matrix_games_per_pair);
    auto mworker = [&]() {
        ISMCTSAgent ai0({cfg.matrix_ismcts_iters, 1.414, 25});
        ISMCTSAgent ai1({cfg.matrix_ismcts_iters, 1.414, 25});
        while (true) {
            std::size_t idx = next_mjob.fetch_add(1);
            if (idx >= mjobs.size()) break;
            uint32_t i = mjobs[idx].i, j = mjobs[idx].j;
            double i_wins = 0.0;
            for (uint32_t g = 0; g < games_per_pair; ++g) {
                bool i_first = (g % 2 == 0);
                uint64_t s = seed + 900000ULL + idx * 1000ULL + g;
                int8_t w = i_first
                    ? play_fast_match(engine, res.top_decks[i].cards, res.top_decks[j].cards, ai0, ai1, s)
                    : play_fast_match(engine, res.top_decks[j].cards, res.top_decks[i].cards, ai0, ai1, s);
                i_wins += match_score_for(w, i_first ? 0 : 1);
            }
            double wr = i_wins / games_per_pair;
            res.payoff_matrix[i][j] = wr;
            res.payoff_matrix[j][i] = 1.0 - wr;
        }
    };

    std::vector<std::thread> mpool;
    for (uint32_t t = 0; t < threads; ++t) mpool.emplace_back(mworker);
    for (auto& th : mpool) th.join();

    uint32_t occupied_cnt = 0;
    double qd_sum = 0.0;
    for (const auto& cell : map_elites.cells) {
        if (cell.occupied) {
            occupied_cnt++;
            qd_sum += cell.fitness;
        }
    }
    map_elites.coverage = map_elites.cells.empty() ? 0.0
        : static_cast<double>(occupied_cnt) / static_cast<double>(map_elites.cells.size());
    map_elites.qd_score = qd_sum;
    res.map_elites = std::move(map_elites);
    res.nash_weights = solve_mwu_nash(res.payoff_matrix, 1000);
    return res;
}

std::vector<AblationResult> run_card_ablation_detailed(const GameEngine& engine,
                                                       uint32_t deck_size,
                                                       uint32_t pairs_per_card,
                                                       uint32_t ismcts_iters,
                                                       uint32_t num_threads,
                                                       uint64_t seed) {
    const auto& db = engine.db();
    uint32_t threads = std::max<uint32_t>(1, num_threads);
    std::vector<AblationResult> results(db.size());
    std::atomic<uint16_t> next_cid{0};

    auto worker = [&]() {
        while (true) {
            uint16_t cid = next_cid.fetch_add(1);
            if (cid >= db.size()) break;
            results[cid] = eval_single_card_ablation_detailed(
                engine, cid, deck_size, pairs_per_card, ismcts_iters, seed + cid * 7919ULL);
        }
    };

    std::vector<std::thread> pool;
    for (uint32_t t = 0; t < threads; ++t) pool.emplace_back(worker);
    for (auto& th : pool) th.join();

    return results;
}

std::vector<double> run_card_ablation(const GameEngine& engine,
                                      uint32_t deck_size,
                                      uint32_t pairs_per_card,
                                      uint32_t ismcts_iters,
                                      uint32_t num_threads,
                                      uint64_t seed) {
    auto detailed = run_card_ablation_detailed(engine, deck_size, pairs_per_card, ismcts_iters, num_threads, seed);
    std::vector<double> deltas(detailed.size(), 0.0);
    for (std::size_t i = 0; i < detailed.size(); ++i) deltas[i] = detailed[i].delta;
    return deltas;
}

std::vector<MetaAblationEntry> run_meta_deck_ablation(const GameEngine& engine,
                                                      const EvolutionResult& evo,
                                                      uint32_t pairs_per_card,
                                                      uint32_t ismcts_iters,
                                                      uint32_t num_threads,
                                                      uint64_t seed) {
    const auto& db = engine.db();
    std::vector<MetaAblationEntry> results(db.size());
    std::size_t n_top = evo.top_decks.size();
    if (db.size() == 0 || n_top == 0 || pairs_per_card == 0) return results;

    std::vector<double> nash = evo.nash_weights.size() == n_top
        ? evo.nash_weights
        : solve_mwu_nash(evo.payoff_matrix, 1000);

    uint32_t threads = std::max<uint32_t>(1, num_threads);
    std::atomic<uint16_t> next_cid{0};
    constexpr uint32_t max_copies = 2;

    auto worker = [&]() {
        ISMCTSAgent a0({ismcts_iters, 1.414, 24});
        ISMCTSAgent a1({ismcts_iters, 1.414, 24});
        while (true) {
            uint16_t cid = next_cid.fetch_add(1);
            if (cid >= db.size()) break;

            std::vector<std::size_t> hosts;
            for (std::size_t d = 0; d < n_top; ++d) {
                bool found = false;
                for (uint16_t k : evo.top_decks[d].cards) {
                    if (k == cid) { found = true; break; }
                }
                if (found) hosts.push_back(d);
            }
            if (hosts.empty()) {
                results[cid].evaluated = false;
                results[cid].status = "not_in_top_n";
                continue;
            }

            std::vector<std::pair<std::size_t, std::size_t>> matchups;
            std::vector<double> m_weights;
            matchups.reserve(hosts.size() * n_top);
            m_weights.reserve(hosts.size() * n_top);
            double host_nash_sum = 0.0;
            for (std::size_t h : hosts) host_nash_sum += nash[h];
            for (std::size_t h : hosts) {
                double hw = (host_nash_sum > 1e-9) ? (nash[h] / host_nash_sum) : (1.0 / static_cast<double>(hosts.size()));
                for (std::size_t opp = 0; opp < n_top; ++opp) {
                    matchups.push_back({h, opp});
                    m_weights.push_back(hw * nash[opp]);
                }
            }
            std::vector<uint32_t> alloc = allocate_largest_remainder(m_weights, pairs_per_card);

            Rng rng(seed + cid * 104729ULL);
            std::vector<double> diffs;
            diffs.reserve(pairs_per_card);
            double sum_diff = 0.0;
            uint32_t max_replaced = 0;
            bool had_no_sub = false;

            for (std::size_t m = 0; m < matchups.size(); ++m) {
                if (alloc[m] == 0) continue;
                const auto& host_deck = evo.top_decks[matchups[m].first].cards;
                const auto& opp_deck = evo.top_decks[matchups[m].second].cards;
                for (uint32_t p = 0; p < alloc[m]; ++p) {
                    uint32_t replaced = 0;
                    std::vector<uint16_t> sub_deck;
                    if (!build_substituted_deck(db, host_deck, cid, max_copies, rng, sub_deck, replaced)) {
                        had_no_sub = true;
                        continue;
                    }
                    if (replaced > max_replaced) max_replaced = replaced;

                    uint64_t s0 = rng.next_u64();
                    uint64_t s1 = rng.next_u64();
                    double orig_p0 = match_score_for(play_fast_match(engine, host_deck, opp_deck, a0, a1, s0), 0);
                    double orig_p1 = match_score_for(play_fast_match(engine, opp_deck, host_deck, a0, a1, s1), 1);
                    double sub_p0 = match_score_for(play_fast_match(engine, sub_deck, opp_deck, a0, a1, s0), 0);
                    double sub_p1 = match_score_for(play_fast_match(engine, opp_deck, sub_deck, a0, a1, s1), 1);

                    double dp = 0.5 * (orig_p0 + orig_p1) - 0.5 * (sub_p0 + sub_p1);
                    diffs.push_back(dp);
                    sum_diff += dp;
                }
            }

            MetaAblationEntry entry;
            entry.evaluated = !diffs.empty();
            entry.status = entry.evaluated ? "evaluated" : (had_no_sub ? "no_legal_substitute" : "not_in_top_n");
            entry.pairs_evaluated = static_cast<uint32_t>(diffs.size());
            entry.copies_replaced = max_replaced;
            if (!diffs.empty()) {
                entry.delta = sum_diff / static_cast<double>(diffs.size());
                entry.paired_se = compute_paired_se(diffs, entry.delta);
            }
            results[cid] = std::move(entry);
        }
    };

    std::vector<std::thread> pool;
    for (uint32_t t = 0; t < threads; ++t) pool.emplace_back(worker);
    for (auto& th : pool) th.join();

    return results;
}

CostSweepResult run_card_axis_sweep(const CardDatabase& base_db,
                                    uint16_t target_card_id,
                                    SweepAxis axis,
                                    uint32_t deck_size,
                                    uint32_t pairs_per_level,
                                    uint32_t ismcts_iters,
                                    uint32_t num_threads,
                                    uint64_t seed,
                                    HeuristicWeights weights) {
    const CardDef& target = base_db.get(target_card_id);
    if ((axis == SweepAxis::Atk || axis == SweepAxis::Hp) && target.type != CardType::Minion) {
        throw std::runtime_error("Cannot sweep atk/hp axis on spell card: " + target.name);
    }

    CostSweepResult result;
    result.card_id = target_card_id;
    result.card_name = target.name;
    result.axis = axis;
    result.original_cost = target.cost;

    std::vector<int> values;
    if (axis == SweepAxis::Cost) {
        result.axis_name = "cost";
        result.original_value = target.cost;
        int min_v = std::max(0, static_cast<int>(target.cost) - 1);
        int upper_cap = std::max<int>(base_db.rules.max_mana, target.cost);
        int max_v = std::min(static_cast<int>(target.cost) + 2, upper_cap);
        for (int v = min_v; v <= max_v; ++v) values.push_back(v);
    } else if (axis == SweepAxis::Atk) {
        result.axis_name = "atk";
        result.original_value = target.atk;
        int min_v = std::max(0, static_cast<int>(target.atk) - 1);
        int max_v = static_cast<int>(target.atk) + 2;
        for (int v = min_v; v <= max_v; ++v) values.push_back(v);
    } else {
        result.axis_name = "hp";
        result.original_value = target.hp;
        int min_v = std::max(1, static_cast<int>(target.hp) - 1);
        int max_v = static_cast<int>(target.hp) + 2;
        for (int v = min_v; v <= max_v; ++v) values.push_back(v);
    }

    result.points.resize(values.size());
    std::atomic<std::size_t> next_idx{0};
    uint32_t threads = std::max<uint32_t>(1, std::min<uint32_t>(num_threads, static_cast<uint32_t>(values.size())));
    uint64_t crn_seed = seed + target_card_id * 7919ULL;

    auto worker = [&]() {
        while (true) {
            std::size_t idx = next_idx.fetch_add(1);
            if (idx >= values.size()) break;
            CardDatabase mod_db = base_db;
            if (axis == SweepAxis::Cost) mod_db.cards[target_card_id].cost = static_cast<uint8_t>(values[idx]);
            else if (axis == SweepAxis::Atk) mod_db.cards[target_card_id].atk = static_cast<int16_t>(values[idx]);
            else mod_db.cards[target_card_id].hp = static_cast<int16_t>(values[idx]);

            GameEngine mod_engine(mod_db, weights);
            AblationResult ab = eval_single_card_ablation_detailed(
                mod_engine, target_card_id, deck_size, pairs_per_level, ismcts_iters, crn_seed);
            CostSweepPoint pt;
            pt.value = values[idx];
            pt.cost = (axis == SweepAxis::Cost) ? static_cast<uint8_t>(values[idx]) : target.cost;
            pt.ablation_delta = ab.delta;
            pt.paired_se = ab.paired_se;
            result.points[idx] = pt;
        }
    };

    std::vector<std::thread> pool;
    for (uint32_t t = 0; t < threads; ++t) pool.emplace_back(worker);
    for (auto& th : pool) th.join();

    return result;
}

CostSweepResult run_cost_sweep(const CardDatabase& base_db,
                               uint16_t target_card_id,
                               uint32_t deck_size,
                               uint32_t pairs_per_cost,
                               uint32_t ismcts_iters,
                               uint32_t num_threads,
                               uint64_t seed,
                               HeuristicWeights weights) {
    return run_card_axis_sweep(
        base_db, target_card_id, SweepAxis::Cost, deck_size, pairs_per_cost, ismcts_iters, num_threads, seed, weights);
}

RuleSweepResult run_global_rule_sweep(const CardDatabase& base_db,
                                      const std::string& param_name,
                                      const std::vector<int>& values,
                                      uint32_t deck_size,
                                      uint32_t games_per_value,
                                      uint32_t skill_games_per_value,
                                      uint32_t ismcts_iters,
                                      uint32_t num_threads,
                                      uint64_t seed,
                                      HeuristicWeights weights) {
    if (values.empty()) throw std::runtime_error("--sweep-rule requires at least one numeric value");
    RuleSweepResult res;
    res.param_name = param_name;
    res.games_per_value = games_per_value;
    res.skill_games_per_value = skill_games_per_value;
    res.points.resize(values.size());

    for (int v : values) {
        GameRules tmp = base_db.rules;
        apply_global_rule_param(tmp, param_name, v, res.original_value);
    }

    uint32_t threads = std::max<uint32_t>(1, num_threads);
    for (std::size_t idx = 0; idx < values.size(); ++idx) {
        CardDatabase mod_db = base_db;
        int dummy_orig = 0;
        apply_global_rule_param(mod_db.rules, param_name, values[idx], dummy_orig);
        GameEngine mod_engine(mod_db, weights);

        std::atomic<uint32_t> next_g{0};
        std::atomic<uint64_t> p0_half_pts{0};
        std::atomic<uint64_t> total_turns{0};
        std::atomic<uint32_t> draws{0};
        std::atomic<uint32_t> loops{0};

        std::vector<std::thread> gpool;
        for (uint32_t t = 0; t < threads; ++t) {
            gpool.emplace_back([&]() {
                ISMCTSAgent ai0({ismcts_iters, 1.414, 30});
                ISMCTSAgent ai1({ismcts_iters, 1.414, 30});
                while (true) {
                    uint32_t g = next_g.fetch_add(1);
                    if (g >= games_per_value) break;
                    Rng local_rng(seed + g * 131ULL);
                    auto d0 = build_legal_random_deck(mod_db, deck_size, 2, local_rng);
                    auto d1 = build_legal_random_deck(mod_db, deck_size, 2, local_rng);
                    uint16_t turns = 0;
                    bool loop = false;
                    int8_t w = play_fast_match(mod_engine, d0, d1, ai0, ai1, seed + 50000ULL + g, &turns, &loop);
                    if (w == 0) p0_half_pts.fetch_add(2);
                    else if (w == -1) {
                        p0_half_pts.fetch_add(1);
                        draws.fetch_add(1);
                    }
                    total_turns.fetch_add(turns);
                    if (loop) loops.fetch_add(1);
                }
            });
        }
        for (auto& th : gpool) th.join();

        std::atomic<uint32_t> next_sg{0};
        std::atomic<uint64_t> skill_half_pts{0};
        std::vector<std::thread> spool;
        for (uint32_t t = 0; t < threads; ++t) {
            spool.emplace_back([&]() {
                ISMCTSAgent strong_ai({ismcts_iters, 1.414, 30});
                RandomAgent rnd;
                while (true) {
                    uint32_t g = next_sg.fetch_add(1);
                    if (g >= skill_games_per_value) break;
                    Rng local_rng(seed + 900000ULL + g * 31ULL);
                    auto d0 = build_legal_random_deck(mod_db, deck_size, 2, local_rng);
                    auto d1 = build_legal_random_deck(mod_db, deck_size, 2, local_rng);
                    bool strong_first = (g % 2 == 0);
                    int8_t w = strong_first
                        ? play_fast_match(mod_engine, d0, d1, strong_ai, rnd, seed + 20000ULL + g)
                        : play_fast_match(mod_engine, d0, d1, rnd, strong_ai, seed + 20000ULL + g);
                    if ((strong_first && w == 0) || (!strong_first && w == 1)) skill_half_pts.fetch_add(2);
                    else if (w == -1) skill_half_pts.fetch_add(1);
                }
            });
        }
        for (auto& th : spool) th.join();

        double p0_wins = 0.5 * static_cast<double>(p0_half_pts.load());
        auto [ci_lo, ci_hi] = wilson_ci_95(p0_wins, games_per_value);

        RuleSweepPoint pt;
        pt.value = values[idx];
        pt.first_player_wr = (games_per_value > 0) ? (p0_wins / games_per_value) : 0.5;
        pt.ci_low = ci_lo;
        pt.ci_high = ci_hi;
        pt.avg_turns = (games_per_value > 0) ? (static_cast<double>(total_turns.load()) / games_per_value) : 0.0;
        pt.draw_rate = (games_per_value > 0) ? (static_cast<double>(draws.load()) / games_per_value) : 0.0;
        pt.infinite_loops = loops.load();
        pt.skill_wr = (skill_games_per_value > 0)
            ? (0.5 * static_cast<double>(skill_half_pts.load()) / skill_games_per_value)
            : 0.5;
        res.points[idx] = pt;
    }

    return res;
}

RedTeamPsroResult run_red_team_psro(const GameEngine& engine,
                                    const EvolutionResult& base_evo,
                                    const RedTeamConfig& cfg,
                                    uint64_t seed) {
    RedTeamPsroResult out;
    out.meta_solver = cfg.use_alpha_rank_meta ? "alpha_rank" : "mwu_nash";
    out.final_meta_decks = base_evo.top_decks;
    out.final_payoff_matrix = base_evo.payoff_matrix;
    if (out.final_meta_decks.empty()) return out;

    const auto& db = engine.db();
    const uint32_t threads = std::max<uint32_t>(1, cfg.num_threads);
    const uint32_t deck_size = cfg.deck_size;
    const uint32_t max_copies = cfg.max_copies;
    const uint32_t red_pop_size = std::max<uint32_t>(4, cfg.red_pop_size);
    const uint32_t psro_rounds = std::max<uint32_t>(1, cfg.psro_rounds);
    Rng rng(seed ^ 0xD1B54A32D192ED03ULL);

    auto solve_meta = [&](const std::vector<std::vector<double>>& mat) -> std::vector<double> {
        if (cfg.use_alpha_rank_meta) {
            return verideck::core::solve_alpha_rank(mat, 10.0, 50, 500);
        }
        return solve_mwu_nash(mat, 1000);
    };
    auto calc_norm_entropy = [](const std::vector<double>& w) -> double {
        if (w.size() <= 1) return 0.0;
        double h = 0.0;
        for (double p : w) {
            if (p > 1e-12) h -= p * std::log(p);
        }
        return h / std::log(static_cast<double>(w.size()));
    };
    auto deck_in_meta = [&](const std::vector<uint16_t>& d) -> bool {
        for (const auto& md : out.final_meta_decks) {
            if (md.cards == d) return true;
        }
        return false;
    };

    bool any_expanded = false;
    for (uint32_t r = 0; r < psro_rounds; ++r) {
        std::vector<double> meta_w = solve_meta(out.final_payoff_matrix);
        double meta_ent = calc_norm_entropy(meta_w);
        uint32_t n_meta = static_cast<uint32_t>(out.final_meta_decks.size());

        // Stage 1: 红队搜索（融合 MAP-Elites 生态种子 + 变异进化，对抗当前元博弈分布 p*）
        std::vector<EvolvedDeckInfo> red_pop;
        red_pop.reserve(red_pop_size);
        for (const auto& cell : base_evo.map_elites.cells) {
            if (red_pop.size() >= red_pop_size / 2) break;
            if (cell.occupied && !cell.cards.empty()) {
                red_pop.push_back({mutate_deck(cell.cards, db, max_copies, rng), 0.5});
            }
        }
        while (red_pop.size() < red_pop_size) {
            if (red_pop.size() % 2 == 0 && n_meta > 0) {
                const auto& base_d = out.final_meta_decks[rng.next_uint(n_meta)].cards;
                red_pop.push_back({mutate_deck(mutate_deck(base_d, db, max_copies, rng), db, max_copies, rng), 0.5});
            } else {
                red_pop.push_back({make_valid_deck(db, deck_size, max_copies, rng), 0.5});
            }
        }

        uint32_t search_pairs = std::max<uint32_t>(2, cfg.search_games_per_deck / 2);
        auto search_alloc = allocate_largest_remainder(meta_w, search_pairs);

        for (uint32_t gen = 0; gen < cfg.red_generations; ++gen) {
            std::atomic<uint32_t> next_idx{0};
            uint64_t gen_seed = seed ^ (0xA0761D6478BD642FULL * (r * 31ULL + gen + 1ULL));
            auto search_worker = [&]() {
                HeuristicAgent ha0, ha1;
                while (true) {
                    uint32_t i = next_idx.fetch_add(1);
                    if (i >= red_pop_size) break;
                    double w_sum = 0.0;
                    uint32_t g_cnt = 0;
                    Rng lrng(gen_seed ^ (i * 10007ULL));
                    for (uint32_t m = 0; m < n_meta; ++m) {
                        for (uint32_t p = 0; p < search_alloc[m]; ++p) {
                            uint64_t s0 = lrng.next_u64();
                            w_sum += match_score_for(
                                play_fast_match(engine, red_pop[i].cards, out.final_meta_decks[m].cards, ha0, ha1, s0), 0);
                            uint64_t s1 = lrng.next_u64();
                            w_sum += match_score_for(
                                play_fast_match(engine, out.final_meta_decks[m].cards, red_pop[i].cards, ha0, ha1, s1), 1);
                            g_cnt += 2;
                        }
                    }
                    red_pop[i].fitness = (g_cnt > 0) ? (w_sum / static_cast<double>(g_cnt)) : 0.5;
                }
            };
            std::vector<std::thread> spool;
            for (uint32_t t = 0; t < threads; ++t) spool.emplace_back(search_worker);
            for (auto& th : spool) th.join();

            std::sort(red_pop.begin(), red_pop.end(), [](const auto& a, const auto& b) {
                return a.fitness > b.fitness;
            });
            if (gen + 1 < cfg.red_generations) {
                uint32_t elite = std::max<uint32_t>(2, red_pop_size / 3);
                for (uint32_t i = elite; i < red_pop_size; ++i) {
                    uint32_t p1 = rng.next_uint(elite);
                    uint32_t p2 = rng.next_uint(elite);
                    auto child = crossover_decks(red_pop[p1].cards, red_pop[p2].cards, db, deck_size, max_copies, rng);
                    red_pop[i].cards = mutate_deck(child, db, max_copies, rng);
                }
            }
        }

        // Stage 1 末代轻量 IS-MCTS 精排：融合前 4 名启发式精英 + 最多 2 套 MAP-Elites 异构代表（防漏掉慢热 Combo/控制）
        std::vector<EvolvedDeckInfo> shortlist;
        std::set<std::vector<uint16_t>> seen_short;
        for (const auto& rd : red_pop) {
            if (shortlist.size() >= 4) break;
            if (!deck_in_meta(rd.cards) && seen_short.insert(rd.cards).second) {
                shortlist.push_back(rd);
            }
        }
        // 从 MAP-Elites 已占格中按法术占比/均费优先补充异构代表
        std::vector<const MapElitesCell*> me_occupied;
        for (const auto& cell : base_evo.map_elites.cells) {
            if (cell.occupied && !cell.cards.empty()) me_occupied.push_back(&cell);
        }
        std::sort(me_occupied.begin(), me_occupied.end(), [](const MapElitesCell* a, const MapElitesCell* b) {
            return (a->spell_ratio + 0.1 * a->avg_cost) > (b->spell_ratio + 0.1 * b->avg_cost);
        });
        for (const MapElitesCell* mc : me_occupied) {
            if (shortlist.size() >= 6) break;
            if (!deck_in_meta(mc->cards) && seen_short.insert(mc->cards).second) {
                shortlist.push_back({mc->cards, mc->fitness});
            }
        }
        if (shortlist.empty()) shortlist.push_back(red_pop.front());

        struct MatchTask { uint32_t meta_idx; uint64_t s0; uint64_t s1; };
        auto eval_deck_on_tasks = [&](const std::vector<uint16_t>& deck, const std::vector<MatchTask>& tasks, uint32_t iters) -> double {
            std::atomic<std::size_t> next_t{0};
            std::vector<double> t_wins(threads, 0.0);
            auto worker = [&](uint32_t tid) {
                ISMCTSAgent a0({iters, 1.414, 25});
                ISMCTSAgent a1({iters, 1.414, 25});
                while (true) {
                    std::size_t idx = next_t.fetch_add(1);
                    if (idx >= tasks.size()) break;
                    const auto& tk = tasks[idx];
                    t_wins[tid] += match_score_for(
                        play_fast_match(engine, deck, out.final_meta_decks[tk.meta_idx].cards, a0, a1, tk.s0), 0);
                    t_wins[tid] += match_score_for(
                        play_fast_match(engine, out.final_meta_decks[tk.meta_idx].cards, deck, a0, a1, tk.s1), 1);
                }
            };
            std::vector<std::thread> pool;
            for (uint32_t t = 0; t < threads; ++t) pool.emplace_back(worker, t);
            for (auto& th : pool) th.join();
            double w_tot = 0.0;
            for (double x : t_wins) w_tot += x;
            return w_tot;
        };

        if (cfg.stage1_mcts_rerank_iters > 0 && shortlist.size() > 1) {
            uint32_t rr_pairs = 4;
            auto rr_alloc = allocate_largest_remainder(meta_w, rr_pairs);
            std::vector<MatchTask> rtasks;
            Rng rrng(seed ^ 0x3C6EF372FE94F82BULL ^ (static_cast<uint64_t>(r + 1) * 99991ULL));
            for (uint32_t m = 0; m < n_meta; ++m) {
                for (uint32_t p = 0; p < rr_alloc[m]; ++p) {
                    rtasks.push_back({m, rrng.next_u64(), rrng.next_u64()});
                }
            }
            double rr_games = static_cast<double>(rtasks.size() * 2);
            for (auto& sc : shortlist) {
                double w_tot = eval_deck_on_tasks(sc.cards, rtasks, cfg.stage1_mcts_rerank_iters);
                sc.fitness = (rr_games > 0.0) ? (w_tot / rr_games) : sc.fitness;
            }
            std::sort(shortlist.begin(), shortlist.end(), [](const auto& a, const auto& b) {
                return a.fitness > b.fitness;
            });
        }

        std::size_t top_k = std::min<std::size_t>(shortlist.size(), std::max<uint32_t>(1, cfg.top_candidates_to_verify));
        std::vector<EvolvedDeckInfo> cands(shortlist.begin(), shortlist.begin() + static_cast<std::ptrdiff_t>(top_k));

        // Stage 2a (选冠验证集): 独立验证种子池从 Top-K 选出唯一冠军（消除 Max-of-K 选择偏置）
        EvolvedDeckInfo best_cand = cands.front();
        if (cands.size() > 1) {
            uint32_t val_pairs = std::max<uint32_t>(4, cfg.stage2a_val_pairs);
            auto val_alloc = allocate_largest_remainder(meta_w, val_pairs);
            std::vector<MatchTask> vtasks;
            vtasks.reserve(val_pairs);
            Rng vrng(seed ^ 0x6A09E667F3BCC908ULL ^ (static_cast<uint64_t>(r + 1) * 500009ULL));
            for (uint32_t m = 0; m < n_meta; ++m) {
                for (uint32_t p = 0; p < val_alloc[m]; ++p) {
                    vtasks.push_back({m, vrng.next_u64(), vrng.next_u64()});
                }
            }
            double best_val_w = -1.0;
            for (const auto& cand : cands) {
                double w_tot = eval_deck_on_tasks(cand.cards, vtasks, cfg.holdout_ismcts_iters);
                if (w_tot > best_val_w) {
                    best_val_w = w_tot;
                    best_cand = cand;
                }
            }
        }

        // Stage 2b (无偏 Final Hold-out): 仅对唯一冠军用全新不重叠随机种子空间跑 CRN 镜像复验并报 CI
        uint32_t holdout_pairs = std::max<uint32_t>(4, cfg.holdout_pairs);
        auto holdout_alloc = allocate_largest_remainder(meta_w, holdout_pairs);
        std::vector<MatchTask> htasks;
        htasks.reserve(holdout_pairs);
        Rng hrng(seed ^ 0x9E3779B97F4A7C15ULL ^ (static_cast<uint64_t>(r + 1) * 1000003ULL));
        for (uint32_t m = 0; m < n_meta; ++m) {
            for (uint32_t p = 0; p < holdout_alloc[m]; ++p) {
                htasks.push_back({m, hrng.next_u64(), hrng.next_u64()});
            }
        }
        uint32_t best_ho_games = static_cast<uint32_t>(htasks.size() * 2);
        std::vector<int8_t> ho_p0_win(htasks.size(), 0);
        std::vector<int8_t> ho_p1_win(htasks.size(), 0);
        double best_ho_wins = 0.0;
        {
            std::atomic<std::size_t> next_h{0};
            std::vector<double> t_wins(threads, 0.0);
            auto hworker = [&](uint32_t tid) {
                ISMCTSAgent a0({cfg.holdout_ismcts_iters, 1.414, 25});
                ISMCTSAgent a1({cfg.holdout_ismcts_iters, 1.414, 25});
                while (true) {
                    std::size_t idx = next_h.fetch_add(1);
                    if (idx >= htasks.size()) break;
                    const auto& tk = htasks[idx];
                    int8_t w0 = play_fast_match(engine, best_cand.cards, out.final_meta_decks[tk.meta_idx].cards, a0, a1, tk.s0);
                    int8_t w1 = play_fast_match(engine, out.final_meta_decks[tk.meta_idx].cards, best_cand.cards, a0, a1, tk.s1);
                    ho_p0_win[idx] = (w0 == 0) ? 1 : 0;
                    ho_p1_win[idx] = (w1 == 1) ? 1 : 0;
                    t_wins[tid] += match_score_for(w0, 0) + match_score_for(w1, 1);
                }
            };
            std::vector<std::thread> hpool;
            for (uint32_t t = 0; t < threads; ++t) hpool.emplace_back(hworker, t);
            for (auto& th : hpool) th.join();
            for (double x : t_wins) best_ho_wins += x;
        }
        double best_ho_wr = (best_ho_games > 0) ? (best_ho_wins / static_cast<double>(best_ho_games)) : 0.5;

        auto [ci_lo, ci_hi] = wilson_ci_95(best_ho_wins, best_ho_games);
        PsroRoundResult rr;
        rr.round_idx = r;
        rr.meta_size = n_meta;
        rr.meta_entropy = meta_ent;
        rr.br_deck = best_cand.cards;
        rr.br_search_wr = best_cand.fitness;
        rr.br_holdout_wr = best_ho_wr;
        rr.br_ci_low = ci_lo;
        rr.br_ci_high = ci_hi;
        rr.exploitability = std::max(0.0, best_ho_wr - 0.5);
        rr.holdout_games = best_ho_games;
        rr.red_pop_size = red_pop_size;
        rr.red_generations = cfg.red_generations;
        rr.holdout_ismcts_iters = cfg.holdout_ismcts_iters;
        rr.added_to_meta = false;

        // v3.1: 录制 1 局可复现反例见证（优先选取 BR 获胜的确定性 Hold-out 种子；若全败则取第 0 局）
        if (!htasks.empty()) {
            std::size_t w_idx = 0;
            bool w_br_first = true;
            bool found_win = false;
            for (std::size_t i = 0; i < htasks.size(); ++i) {
                if (ho_p0_win[i]) { w_idx = i; w_br_first = true; found_win = true; break; }
                if (ho_p1_win[i]) { w_idx = i; w_br_first = false; found_win = true; break; }
            }
            (void)found_win;
            const auto& wtk = htasks[w_idx];
            uint64_t w_seed = w_br_first ? wtk.s0 : wtk.s1;
            const auto& meta_d = out.final_meta_decks[wtk.meta_idx].cards;
            MatchTelemetry wtel;
            wtel.record_replay = true;
            GameState wst = w_br_first
                ? engine.init_match(best_cand.cards, meta_d, w_seed, &wtel)
                : engine.init_match(meta_d, best_cand.cards, w_seed, &wtel);
            ISMCTSAgent wa0({cfg.holdout_ismcts_iters, 1.414, 25});
            ISMCTSAgent wa1({cfg.holdout_ismcts_iters, 1.414, 25});
            Rng wrng(w_seed ^ 0x55AA55AA55AA55AAULL);
            uint32_t wsteps = 0;
            while (!wst.game_over && wsteps < 300) {
                Action wa = (wst.current_player == 0)
                    ? wa0.choose_action(engine, wst, wrng)
                    : wa1.choose_action(engine, wst, wrng);
                engine.apply_action(wst, wa, &wtel);
                wsteps++;
            }
            rr.witness_seed = w_seed;
            rr.witness_meta_idx = wtk.meta_idx;
            rr.witness_br_first = w_br_first;
            rr.witness_turns = wst.turn_number;
            rr.witness_meta_deck = meta_d;
            rr.witness_replay_log = std::move(wtel.replay_log);
        }

        bool should_expand = (ci_lo > cfg.exploit_ci_threshold) && !deck_in_meta(best_cand.cards) && (r + 1 < psro_rounds);
        if (should_expand) {
            rr.added_to_meta = true;
            any_expanded = true;
            out.rounds.push_back(std::move(rr));

            // 仅补算新增红队卡组对现有 Meta 的 1 行 1 列对局胜率（与基础矩阵同棋力同局数）
            uint32_t new_idx = n_meta;
            out.final_meta_decks.push_back({best_cand.cards, best_ho_wr});
            for (auto& row : out.final_payoff_matrix) row.push_back(0.5);
            out.final_payoff_matrix.emplace_back(new_idx + 1, 0.5);

            uint32_t g_pair = std::max<uint32_t>(4, cfg.matrix_games_per_pair);
            uint32_t mat_iters = std::max<uint32_t>(10, cfg.matrix_ismcts_iters);
            std::atomic<uint32_t> next_m{0};
            auto exp_worker = [&]() {
                ISMCTSAgent a0({mat_iters, 1.414, 25});
                ISMCTSAgent a1({mat_iters, 1.414, 25});
                while (true) {
                    uint32_t m = next_m.fetch_add(1);
                    if (m >= new_idx) break;
                    double w_new = 0.0;
                    for (uint32_t g = 0; g < g_pair; ++g) {
                        bool new_first = (g % 2 == 0);
                        uint64_t s = seed ^ 0x517CC1B727220A95ULL ^ (r * 100003ULL + m * 997ULL + g);
                        int8_t w = new_first
                            ? play_fast_match(engine, best_cand.cards, out.final_meta_decks[m].cards, a0, a1, s)
                            : play_fast_match(engine, out.final_meta_decks[m].cards, best_cand.cards, a0, a1, s);
                        w_new += match_score_for(w, new_first ? 0 : 1);
                    }
                    double wr = w_new / static_cast<double>(g_pair);
                    out.final_payoff_matrix[new_idx][m] = wr;
                    out.final_payoff_matrix[m][new_idx] = 1.0 - wr;
                }
            };
            std::vector<std::thread> epool;
            for (uint32_t t = 0; t < threads; ++t) epool.emplace_back(exp_worker);
            for (auto& th : epool) th.join();
        } else {
            out.rounds.push_back(std::move(rr));
            break;
        }
    }

    out.final_meta_weights = solve_meta(out.final_payoff_matrix);
    if (!out.rounds.empty() && out.rounds.back().br_ci_low > cfg.exploit_ci_threshold) {
        // 若仅配置了 1 轮（未允许 PSRO 扩充吸收），准确标记 EXPLOIT_FOUND_UNEXPANDED 而非无解威胁
        out.status = (psro_rounds <= 1 && !any_expanded) ? "EXPLOIT_FOUND_UNEXPANDED" : "UNCOUNTERED_THREAT";
    } else if (any_expanded) {
        out.status = "ABSORBED_BY_META";
    } else {
        out.status = "ROBUST_META";
    }
    return out;
}

} // namespace verideck
