#include "verideck/patch.hpp"
#include "verideck/core/mini_json.hpp"
#include "verideck/core/stats_and_solvers.hpp"
#include "verideck/engine.hpp"
#include "verideck/ismcts.hpp"
#include <algorithm>
#include <atomic>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <tuple>
#include <unordered_set>

namespace verideck {

namespace {

using verideck::core::JsonVal;
using verideck::core::MiniJsonParser;
using verideck::core::json_escape_str;

// v5.1.0 Direction E hard cap for the Sequential Power-Aware Top-up target pair count.
// Mirrors Python external_sim_bridge.MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS and bounds the
// extra Hold-out work even if PatchThresholds is populated programmatically (not via JSON).
constexpr uint32_t kMaxTopupTargetPairs = 1024u;

constexpr const char* kSnapshotCacheFormatVersion = "4.1.0";  // serialization format unchanged since 4.1.0
constexpr const char* kSnapshotEngineVersion = "6.2.0";

std::string weights_fingerprint(const HeuristicWeights& w) {
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(6) << w.scale;
    for (double v : w.w) oss << "," << v;
    return oss.str();
}

void fnv1a_mix_bytes(uint64_t& h, const void* data, std::size_t len) {
    const auto* p = static_cast<const uint8_t*>(data);
    for (std::size_t i = 0; i < len; ++i) {
        h ^= static_cast<uint64_t>(p[i]);
        h *= 1099511628211ULL;
    }
}

template <typename T>
void fnv1a_mix_val(uint64_t& h, T v) {
    fnv1a_mix_bytes(h, &v, sizeof(T));
}

void fnv1a_mix_str(uint64_t& h, const std::string& s) {
    uint64_t n = static_cast<uint64_t>(s.size());
    fnv1a_mix_val(h, n);
    if (!s.empty()) fnv1a_mix_bytes(h, s.data(), s.size());
}

void fnv1a_mix_prog(uint64_t& h, const BytecodeProgram& prog) {
    uint64_t n = static_cast<uint64_t>(prog.size());
    fnv1a_mix_val(h, n);
    for (const auto& inst : prog) {
        fnv1a_mix_val(h, static_cast<uint8_t>(inst.op));
        fnv1a_mix_val(h, inst.arg0);
        fnv1a_mix_val(h, inst.arg1);
        fnv1a_mix_val(h, inst.arg2);
    }
}

void apply_rule_patch_param(GameRules& rules, const std::string& param_name, int val) {
    auto require_range = [&](int lo, int hi) {
        if (val < lo || val > hi) {
            throw std::runtime_error("Patch rule '" + param_name + "' value " + std::to_string(val) +
                                     " out of range [" + std::to_string(lo) + ", " + std::to_string(hi) + "]");
        }
    };
    if (param_name == "hero_hp") { require_range(1, 200); rules.hero_hp = static_cast<int16_t>(val); }
    else if (param_name == "max_mana") { require_range(1, 20); rules.max_mana = static_cast<uint8_t>(val); }
    else if (param_name == "starting_hand") { require_range(0, static_cast<int>(MAX_HAND_SIZE)); rules.starting_hand = static_cast<uint8_t>(val); }
    else if (param_name == "second_player_extra_draw") { require_range(0, 5); rules.second_player_extra_draw = static_cast<uint8_t>(val); }
    else if (param_name == "second_player_bonus_mana") { require_range(0, 5); rules.second_player_bonus_mana = static_cast<uint8_t>(val); }
    else if (param_name == "max_discards_per_turn") { require_range(0, 10); rules.max_discards_per_turn = static_cast<uint8_t>(val); }
    else if (param_name == "max_spell_mana") { require_range(0, 10); rules.max_spell_mana = static_cast<uint8_t>(val); }
    else if (param_name == "evolve_points") { require_range(0, 10); rules.evolve_points = static_cast<uint8_t>(val); }
    else if (param_name == "evolve_unlock_turn") { require_range(1, 30); rules.evolve_unlock_turn = static_cast<uint8_t>(val); }
    else if (param_name == "second_player_extra_evolve") { require_range(0, 5); rules.second_player_extra_evolve = static_cast<uint8_t>(val); }
    else if (param_name == "hero_power_cost") { require_range(0, 15); rules.hero_power_cost = static_cast<uint8_t>(val); }
    else if (param_name == "max_turns") { require_range(1, 200); rules.max_turns = static_cast<uint16_t>(val); }
    else {
        throw std::runtime_error("Unsupported patch rule parameter: " + param_name);
    }
}

double calc_norm_entropy(const std::vector<double>& w) {
    if (w.size() <= 1) return 0.0;
    double h = 0.0;
    for (double p : w) {
        if (p > 1e-12) h -= p * std::log(p);
    }
    return h / std::log(static_cast<double>(w.size()));
}

MatchTelemetry run_single_match(const GameEngine& engine,
                                const std::vector<uint16_t>& d0,
                                const std::vector<uint16_t>& d1,
                                Agent& a0,
                                Agent& a1,
                                uint64_t seed,
                                bool record_replay = false) {
    MatchTelemetry tel;
    tel.record_replay = record_replay;
    GameState st = engine.init_match(d0, d1, seed, &tel);
    Rng rng(seed ^ 0x9E3779B97F4A7C15ULL);
    std::vector<Action> legal;
    while (!st.game_over) {
        engine.get_legal_actions(st, legal);
        if (legal.empty()) break;
        Action act = (st.current_player == 0)
            ? a0.choose_action(engine, st, rng)
            : a1.choose_action(engine, st, rng);
        engine.apply_action(st, act, &tel);
    }
    tel.winner = st.winner;
    tel.total_turns = st.turn_number;
    return tel;
}

} // namespace

SnapshotMetrics evaluate_snapshot(const CardDatabase& db,
                                  const PatchVerifyConfig& cfg,
                                  uint64_t seed) {
    GameEngine engine(db, cfg.weights);
    SnapshotMetrics out;
    const uint32_t threads = std::max<uint32_t>(1, cfg.num_threads);
    const uint32_t n_games = std::max<uint32_t>(4, cfg.games);
    const uint32_t n_skill = std::max<uint32_t>(4, cfg.skill_games);

    // 1. 自博弈（CRN 同种子）
    std::atomic<uint32_t> next_g{0};
    std::atomic<uint64_t> p0_half{0};
    std::atomic<uint32_t> draws{0}, fast_otk{0}, loops{0};
    std::atomic<uint64_t> turns_sum{0};
    {
        std::vector<std::thread> pool;
        for (uint32_t t = 0; t < threads; ++t) {
            pool.emplace_back([&]() {
                ISMCTSAgent ai0({cfg.ismcts_iters, 1.414, 28});
                ISMCTSAgent ai1({cfg.ismcts_iters, 1.414, 28});
                while (true) {
                    uint32_t g = next_g.fetch_add(1);
                    if (g >= n_games) break;
                    Rng lrng(seed ^ (g * 131ULL + 9999ULL));
                    auto d0 = build_legal_random_deck(db, cfg.deck_size, 2, lrng);
                    auto d1 = build_legal_random_deck(db, cfg.deck_size, 2, lrng);
                    MatchTelemetry tel = run_single_match(engine, d0, d1, ai0, ai1, seed + 50000ULL + g);
                    if (tel.winner == 0) p0_half.fetch_add(2);
                    else if (tel.winner == -1) { p0_half.fetch_add(1); draws.fetch_add(1); }
                    turns_sum.fetch_add(tel.total_turns);
                    if (tel.total_turns <= 4) fast_otk.fetch_add(1);
                    if (tel.infinite_loop) loops.fetch_add(1);
                }
            });
        }
        for (auto& th : pool) th.join();
    }
    out.first_player_wr = (0.5 * static_cast<double>(p0_half.load())) / static_cast<double>(n_games);
    out.draw_rate = static_cast<double>(draws.load()) / static_cast<double>(n_games);
    out.avg_turns = static_cast<double>(turns_sum.load()) / static_cast<double>(n_games);
    out.fast_otk_rate = static_cast<double>(fast_otk.load()) / static_cast<double>(n_games);
    out.infinite_loops = loops.load();

    // 2. 技巧深度（IS-MCTS vs Random）
    std::atomic<uint32_t> next_sg{0};
    std::atomic<uint64_t> skill_half{0};
    {
        std::vector<std::thread> pool;
        for (uint32_t t = 0; t < threads; ++t) {
            pool.emplace_back([&]() {
                ISMCTSAgent strong({cfg.ismcts_iters, 1.414, 28});
                RandomAgent rnd;
                while (true) {
                    uint32_t g = next_sg.fetch_add(1);
                    if (g >= n_skill) break;
                    Rng lrng(seed ^ (g * 31ULL + 2026ULL));
                    auto d0 = build_legal_random_deck(db, cfg.deck_size, 2, lrng);
                    auto d1 = build_legal_random_deck(db, cfg.deck_size, 2, lrng);
                    bool s_first = (g % 2 == 0);
                    MatchTelemetry tel = s_first
                        ? run_single_match(engine, d0, d1, strong, rnd, seed + 20000ULL + g)
                        : run_single_match(engine, d0, d1, rnd, strong, seed + 20000ULL + g);
                    if ((s_first && tel.winner == 0) || (!s_first && tel.winner == 1)) skill_half.fetch_add(2);
                    else if (tel.winner == -1) skill_half.fetch_add(1);
                }
            });
        }
        for (auto& th : pool) th.join();
    }
    out.skill_wr = (0.5 * static_cast<double>(skill_half.load())) / static_cast<double>(n_skill);

    // 3. 进化 + MAP-Elites + Meta 纳什熵
    EvolutionConfig ecfg;
    ecfg.population_size = 12;
    ecfg.generations = 10;
    ecfg.deck_size = cfg.deck_size;
    ecfg.top_decks_for_matrix = 5;
    ecfg.matrix_games_per_pair = 16;
    ecfg.matrix_ismcts_iters = std::min<uint32_t>(50, std::max<uint32_t>(25, cfg.ismcts_iters));
    ecfg.mcts_eval_interval = 5;
    ecfg.num_threads = threads;
    EvolutionResult evo = run_deck_evolution(engine, ecfg, seed ^ 0x77777ULL);
    out.norm_entropy = calc_norm_entropy(evo.nash_weights);
    out.map_elites_coverage = evo.map_elites.coverage;
    out.map_elites_qd = evo.map_elites.qd_score;
    out.meta_decks.clear();
    out.meta_decks.reserve(evo.top_decks.size());
    for (const auto& td : evo.top_decks) {
        out.meta_decks.push_back(td.cards);
    }
    out.meta_weights = evo.nash_weights;
    if (out.meta_weights.size() != out.meta_decks.size() && !out.meta_decks.empty()) {
        out.meta_weights.assign(out.meta_decks.size(), 1.0 / static_cast<double>(out.meta_decks.size()));
    }

    // 4. 红队 PSRO 独立 Hold-out 可利用度（v2.4.1: 统一对齐终态 residual_exploitability 与 red_team_status）
    if (cfg.run_red_team && !evo.top_decks.empty()) {
        RedTeamConfig rcfg;
        rcfg.psro_rounds = std::clamp<uint32_t>(cfg.psro_rounds, 1, 3);
        rcfg.red_pop_size = 12;
        rcfg.red_generations = 6;
        rcfg.search_games_per_deck = 10;
        rcfg.stage1_mcts_rerank_iters = 14;
        rcfg.top_candidates_to_verify = 3;
        rcfg.stage2a_val_pairs = 8;
        rcfg.holdout_pairs = 24;
        rcfg.holdout_ismcts_iters = std::min<uint32_t>(50, std::max<uint32_t>(25, cfg.ismcts_iters));
        rcfg.matrix_games_per_pair = ecfg.matrix_games_per_pair;
        rcfg.matrix_ismcts_iters = ecfg.matrix_ismcts_iters;
        rcfg.deck_size = cfg.deck_size;
        rcfg.use_alpha_rank_meta = (cfg.meta_solver == "alpha_rank");
        rcfg.num_threads = threads;
        RedTeamPsroResult rt = run_red_team_psro(engine, evo, rcfg, seed ^ 0x202624ULL);
        out.red_team_status = rt.status;
        if (!rt.rounds.empty()) {
            const auto& last_rr = rt.rounds.back();
            out.initial_exploitability = rt.rounds.front().exploitability;
            out.residual_exploitability = last_rr.exploitability;
            out.exploitability = out.residual_exploitability;
            out.br_holdout_wr = last_rr.br_holdout_wr;
            out.br_ci_low = last_rr.br_ci_low;
            out.red_team_holdout_games = last_rr.holdout_games;
            out.red_team_iters = last_rr.holdout_ismcts_iters;
            out.witness_br_deck = last_rr.br_deck;
            out.witness_meta_deck = last_rr.witness_meta_deck;
            out.witness_seed = last_rr.witness_seed;
            out.witness_br_first = last_rr.witness_br_first;
            out.witness_turns = last_rr.witness_turns;
            out.witness_replay_log = last_rr.witness_replay_log;
        }
        if (!rt.final_meta_decks.empty()) {
            out.meta_decks.clear();
            out.meta_decks.reserve(rt.final_meta_decks.size());
            for (const auto& td : rt.final_meta_decks) {
                out.meta_decks.push_back(td.cards);
            }
            if (rt.final_meta_weights.size() == out.meta_decks.size()) {
                out.meta_weights = rt.final_meta_weights;
            } else {
                out.meta_weights.assign(out.meta_decks.size(), 1.0 / static_cast<double>(out.meta_decks.size()));
            }
            // 同步重算 PSRO 终态均衡的归一化香农熵，避免与 out.meta_weights 口径错位
            out.norm_entropy = calc_norm_entropy(out.meta_weights);
        }
    }

    // 5. 全卡池 CRN 单卡消融
    out.card_ablation = run_card_ablation_detailed(
        engine, cfg.deck_size, std::max<uint32_t>(8, cfg.ablation_pairs),
        std::min<uint32_t>(35, cfg.ismcts_iters), threads, seed ^ 0x88888ULL);
    double max_abs = 0.0;
    for (const auto& ab : out.card_ablation) {
        max_abs = std::max(max_abs, std::abs(ab.delta));
    }
    out.max_abs_card_delta = max_abs;
    return out;
}

std::string database_fingerprint(const CardDatabase& db) {
    uint64_t h = 14695981039346656037ULL;
    const auto& r = db.rules;
    fnv1a_mix_val(h, r.hero_hp);
    fnv1a_mix_val(h, r.starting_hand);
    fnv1a_mix_val(h, r.max_hand);
    fnv1a_mix_val(h, r.max_board);
    fnv1a_mix_val(h, r.max_mana);
    fnv1a_mix_val(h, r.second_player_extra_draw);
    fnv1a_mix_val(h, r.second_player_bonus_mana);
    fnv1a_mix_val(h, r.max_turns);
    fnv1a_mix_val(h, r.max_trigger_depth);
    fnv1a_mix_val(h, static_cast<uint8_t>(r.turn_mode));
    fnv1a_mix_val(h, r.discard_for_mana);
    fnv1a_mix_val(h, r.max_discards_per_turn);
    fnv1a_mix_val(h, r.max_factions);
    fnv1a_mix_val(h, r.max_spell_mana);
    fnv1a_mix_val(h, r.evolve_points);
    fnv1a_mix_val(h, r.evolve_unlock_turn);
    fnv1a_mix_val(h, r.second_player_extra_evolve);
    fnv1a_mix_val(h, r.hero_power_cost);
    fnv1a_mix_prog(h, r.hero_power);

    fnv1a_mix_val(h, static_cast<uint64_t>(db.faction_names.size()));
    for (const auto& fn : db.faction_names) fnv1a_mix_str(h, fn);

    fnv1a_mix_val(h, static_cast<uint64_t>(db.cards.size()));
    for (const auto& c : db.cards) {
        fnv1a_mix_val(h, c.id);
        fnv1a_mix_str(h, c.name);
        fnv1a_mix_val(h, static_cast<uint8_t>(c.type));
        fnv1a_mix_val(h, static_cast<uint8_t>(c.target_spec));
        fnv1a_mix_val(h, c.cost);
        fnv1a_mix_val(h, c.atk);
        fnv1a_mix_val(h, c.hp);
        fnv1a_mix_val(h, c.keywords);
        fnv1a_mix_val(h, c.faction_id);
        fnv1a_mix_val(h, c.aura_ally_atk);
        fnv1a_mix_val(h, c.aura_ally_hp);
        fnv1a_mix_val(h, c.aura_spell_cost_delta);
        fnv1a_mix_val(h, static_cast<uint8_t>(c.secret_trigger));
        fnv1a_mix_prog(h, c.secret_effect);
        for (const auto& trig : c.triggers) fnv1a_mix_prog(h, trig);
    }

    std::ostringstream oss;
    oss << "fnv1a64:" << std::hex << std::setfill('0') << std::setw(16) << h;
    return oss.str();
}

void save_snapshot_cache_file(const std::string& filepath,
                              const SnapshotMetrics& snap,
                              const CardDatabase& base_db,
                              uint64_t seed,
                              const PatchVerifyConfig& cfg) {
    std::ofstream ofs(filepath);
    if (!ofs.is_open()) {
        throw std::runtime_error("Cannot open baseline cache file for write: " + filepath);
    }
    ofs << std::setprecision(15);
    ofs << "{\n";
    ofs << "  \"cache_format_version\": \"" << kSnapshotCacheFormatVersion << "\",\n";
    ofs << "  \"engine_version\": \"" << kSnapshotEngineVersion << "\",\n";
    ofs << "  \"ruleset_fp\": \"" << json_escape_str(database_fingerprint(base_db)) << "\",\n";
    ofs << "  \"seed\": " << seed << ",\n";
    ofs << "  \"seed_str\": \"" << seed << "\",\n";
    ofs << "  \"games\": " << cfg.games << ",\n";
    ofs << "  \"skill_games\": " << cfg.skill_games << ",\n";
    ofs << "  \"ismcts_iters\": " << cfg.ismcts_iters << ",\n";
    ofs << "  \"deck_size\": " << cfg.deck_size << ",\n";
    ofs << "  \"ablation_pairs\": " << cfg.ablation_pairs << ",\n";
    ofs << "  \"psro_rounds\": " << cfg.psro_rounds << ",\n";
    ofs << "  \"run_red_team\": " << (cfg.run_red_team ? "true" : "false") << ",\n";
    ofs << "  \"meta_solver\": \"" << json_escape_str(cfg.meta_solver) << "\",\n";
    ofs << "  \"weights_fp\": \"" << json_escape_str(weights_fingerprint(cfg.weights)) << "\",\n";
    ofs << "  \"first_player_wr\": " << snap.first_player_wr << ",\n";
    ofs << "  \"draw_rate\": " << snap.draw_rate << ",\n";
    ofs << "  \"avg_turns\": " << snap.avg_turns << ",\n";
    ofs << "  \"fast_otk_rate\": " << snap.fast_otk_rate << ",\n";
    ofs << "  \"infinite_loops\": " << snap.infinite_loops << ",\n";
    ofs << "  \"skill_wr\": " << snap.skill_wr << ",\n";
    ofs << "  \"norm_entropy\": " << snap.norm_entropy << ",\n";
    ofs << "  \"map_elites_coverage\": " << snap.map_elites_coverage << ",\n";
    ofs << "  \"map_elites_qd\": " << snap.map_elites_qd << ",\n";
    ofs << "  \"initial_exploitability\": " << snap.initial_exploitability << ",\n";
    ofs << "  \"residual_exploitability\": " << snap.residual_exploitability << ",\n";
    ofs << "  \"exploitability\": " << snap.exploitability << ",\n";
    ofs << "  \"br_holdout_wr\": " << snap.br_holdout_wr << ",\n";
    ofs << "  \"br_ci_low\": " << snap.br_ci_low << ",\n";
    ofs << "  \"red_team_holdout_games\": " << snap.red_team_holdout_games << ",\n";
    ofs << "  \"red_team_iters\": " << snap.red_team_iters << ",\n";
    ofs << "  \"red_team_status\": \"" << json_escape_str(snap.red_team_status) << "\",\n";
    ofs << "  \"max_abs_card_delta\": " << snap.max_abs_card_delta << ",\n";
    ofs << "  \"witness_seed\": " << snap.witness_seed << ",\n";
    ofs << "  \"witness_seed_str\": \"" << snap.witness_seed << "\",\n";
    ofs << "  \"witness_br_first\": " << (snap.witness_br_first ? "true" : "false") << ",\n";
    ofs << "  \"witness_turns\": " << snap.witness_turns << ",\n";
    ofs << "  \"witness_br_deck\": [";
    for (std::size_t i = 0; i < snap.witness_br_deck.size(); ++i) {
        ofs << snap.witness_br_deck[i] << (i + 1 < snap.witness_br_deck.size() ? "," : "");
    }
    ofs << "],\n";
    ofs << "  \"witness_meta_deck\": [";
    for (std::size_t i = 0; i < snap.witness_meta_deck.size(); ++i) {
        ofs << snap.witness_meta_deck[i] << (i + 1 < snap.witness_meta_deck.size() ? "," : "");
    }
    ofs << "],\n";
    ofs << "  \"witness_replay_log\": [";
    for (std::size_t i = 0; i < snap.witness_replay_log.size(); ++i) {
        ofs << "\"" << json_escape_str(snap.witness_replay_log[i]) << "\""
            << (i + 1 < snap.witness_replay_log.size() ? "," : "");
    }
    ofs << "],\n";
    ofs << "  \"meta_decks\": [";
    for (std::size_t i = 0; i < snap.meta_decks.size(); ++i) {
        ofs << "[";
        for (std::size_t j = 0; j < snap.meta_decks[i].size(); ++j) {
            ofs << snap.meta_decks[i][j] << (j + 1 < snap.meta_decks[i].size() ? "," : "");
        }
        ofs << "]" << (i + 1 < snap.meta_decks.size() ? "," : "");
    }
    ofs << "],\n";
    ofs << "  \"meta_weights\": [";
    for (std::size_t i = 0; i < snap.meta_weights.size(); ++i) {
        ofs << snap.meta_weights[i] << (i + 1 < snap.meta_weights.size() ? "," : "");
    }
    ofs << "],\n";
    ofs << "  \"card_ablation\": [\n";
    for (std::size_t i = 0; i < snap.card_ablation.size(); ++i) {
        const auto& ab = snap.card_ablation[i];
        ofs << "    {\"delta\": " << ab.delta << ", \"paired_se\": " << ab.paired_se
            << ", \"pairs\": " << ab.pairs << "}" << (i + 1 < snap.card_ablation.size() ? "," : "") << "\n";
    }
    ofs << "  ]\n";
    ofs << "}\n";
}

bool load_snapshot_cache_file(const std::string& filepath,
                              SnapshotMetrics& out,
                              const CardDatabase& expected_db,
                              uint64_t expected_seed,
                              const PatchVerifyConfig& expected_cfg) {
    std::ifstream ifs(filepath);
    if (!ifs.is_open()) return false;
    std::ostringstream oss;
    oss << ifs.rdbuf();
    try {
        MiniJsonParser parser(oss.str());
        JsonVal root = parser.parse();
        if (root.type != JsonVal::Type::Object) return false;
        auto get_num = [&](const std::string& k, double& dst) -> bool {
            auto it = root.obj.find(k);
            if (it == root.obj.end() || it->second.type != JsonVal::Type::Number) return false;
            dst = it->second.num;
            return true;
        };
        auto get_str = [&](const std::string& k, std::string& dst) -> bool {
            auto it = root.obj.find(k);
            if (it == root.obj.end() || it->second.type != JsonVal::Type::String) return false;
            dst = it->second.str;
            return true;
        };
        auto get_bool = [&](const std::string& k, bool& dst) -> bool {
            auto it = root.obj.find(k);
            if (it == root.obj.end() || it->second.type != JsonVal::Type::Bool) return false;
            dst = it->second.b;
            return true;
        };

        std::string cfv, ev, rfp;
        if (!get_str("cache_format_version", cfv) || !get_str("engine_version", ev) || !get_str("ruleset_fp", rfp)) {
            return false;
        }
        if (cfv != kSnapshotCacheFormatVersion || ev != kSnapshotEngineVersion || rfp != database_fingerprint(expected_db)) {
            return false;
        }

        double games_d = 0, sg_d = 0, iters_d = 0, ds_d = 0, ap_d = 0, pr_d = 0;
        bool rrt = false;
        std::string seed_s, ms, wfp;
        if (!get_str("seed_str", seed_s) || !get_num("games", games_d) || !get_num("skill_games", sg_d) ||
            !get_num("ismcts_iters", iters_d) || !get_num("deck_size", ds_d) || !get_num("ablation_pairs", ap_d) ||
            !get_num("psro_rounds", pr_d) || !get_bool("run_red_team", rrt) || !get_str("meta_solver", ms) ||
            !get_str("weights_fp", wfp)) {
            return false;
        }
        const uint64_t parsed_seed = std::stoull(seed_s);
        if (parsed_seed != expected_seed ||
            static_cast<uint32_t>(std::llround(games_d)) != expected_cfg.games ||
            static_cast<uint32_t>(std::llround(sg_d)) != expected_cfg.skill_games ||
            static_cast<uint32_t>(std::llround(iters_d)) != expected_cfg.ismcts_iters ||
            static_cast<uint32_t>(std::llround(ds_d)) != expected_cfg.deck_size ||
            static_cast<uint32_t>(std::llround(ap_d)) != expected_cfg.ablation_pairs ||
            static_cast<uint32_t>(std::llround(pr_d)) != expected_cfg.psro_rounds ||
            rrt != expected_cfg.run_red_team || ms != expected_cfg.meta_solver ||
            wfp != weights_fingerprint(expected_cfg.weights)) {
            return false;
        }

        SnapshotMetrics snap;
        double loops_d = 0, rt_games_d = 0, rt_iters_d = 0, w_seed_d = 0, w_turns_d = 0;
        bool w_first = true;
        if (!get_num("first_player_wr", snap.first_player_wr) ||
            !get_num("draw_rate", snap.draw_rate) ||
            !get_num("avg_turns", snap.avg_turns) ||
            !get_num("fast_otk_rate", snap.fast_otk_rate) ||
            !get_num("infinite_loops", loops_d) ||
            !get_num("skill_wr", snap.skill_wr) ||
            !get_num("norm_entropy", snap.norm_entropy) ||
            !get_num("map_elites_coverage", snap.map_elites_coverage) ||
            !get_num("map_elites_qd", snap.map_elites_qd) ||
            !get_num("initial_exploitability", snap.initial_exploitability) ||
            !get_num("residual_exploitability", snap.residual_exploitability) ||
            !get_num("exploitability", snap.exploitability) ||
            !get_num("br_holdout_wr", snap.br_holdout_wr) ||
            !get_num("br_ci_low", snap.br_ci_low) ||
            !get_str("red_team_status", snap.red_team_status) ||
            !get_num("max_abs_card_delta", snap.max_abs_card_delta)) {
            return false;
        }
        snap.infinite_loops = static_cast<uint32_t>(std::llround(loops_d));
        if (get_num("red_team_holdout_games", rt_games_d)) snap.red_team_holdout_games = static_cast<uint32_t>(std::llround(rt_games_d));
        if (get_num("red_team_iters", rt_iters_d)) snap.red_team_iters = static_cast<uint32_t>(std::llround(rt_iters_d));
        std::string w_seed_s;
        if (get_str("witness_seed_str", w_seed_s)) {
            snap.witness_seed = std::stoull(w_seed_s);
        } else if (get_num("witness_seed", w_seed_d) && w_seed_d >= 0.0) {
            snap.witness_seed = static_cast<uint64_t>(std::llround(w_seed_d));
        }
        if (get_bool("witness_br_first", w_first)) snap.witness_br_first = w_first;
        if (get_num("witness_turns", w_turns_d)) snap.witness_turns = static_cast<uint32_t>(std::llround(w_turns_d));
        const std::size_t n_cards = expected_db.cards.size();
        auto parse_valid_cid = [&](const JsonVal& v, uint16_t& out_cid) -> bool {
            if (v.type != JsonVal::Type::Number || !std::isfinite(v.num)) return false;
            if (std::floor(v.num) != v.num) return false;
            if (v.num < 0.0 || v.num > 65535.0 || v.num >= static_cast<double>(n_cards)) return false;
            long long rounded = std::llround(v.num);
            if (rounded < 0 || rounded > 65535 || static_cast<std::size_t>(rounded) >= n_cards) return false;
            out_cid = static_cast<uint16_t>(rounded);
            return true;
        };
        if (auto it = root.obj.find("witness_br_deck"); it != root.obj.end() && it->second.type == JsonVal::Type::Array) {
            for (const auto& v : it->second.arr) {
                uint16_t cid = 0;
                if (!parse_valid_cid(v, cid)) return false;
                snap.witness_br_deck.push_back(cid);
            }
        }
        if (auto it = root.obj.find("witness_meta_deck"); it != root.obj.end() && it->second.type == JsonVal::Type::Array) {
            for (const auto& v : it->second.arr) {
                uint16_t cid = 0;
                if (!parse_valid_cid(v, cid)) return false;
                snap.witness_meta_deck.push_back(cid);
            }
        }
        if (auto it = root.obj.find("witness_replay_log"); it != root.obj.end() && it->second.type == JsonVal::Type::Array) {
            for (const auto& v : it->second.arr) {
                if (v.type == JsonVal::Type::String) snap.witness_replay_log.push_back(v.str);
            }
        }
        if (auto it = root.obj.find("meta_decks"); it != root.obj.end() && it->second.type == JsonVal::Type::Array) {
            for (const auto& dval : it->second.arr) {
                if (dval.type != JsonVal::Type::Array || dval.arr.empty()) return false;
                std::vector<uint16_t> deck;
                for (const auto& cid_v : dval.arr) {
                    uint16_t cid = 0;
                    if (!parse_valid_cid(cid_v, cid)) return false;
                    deck.push_back(cid);
                }
                snap.meta_decks.push_back(std::move(deck));
            }
        }
        if (auto it = root.obj.find("meta_weights"); it != root.obj.end() && it->second.type == JsonVal::Type::Array) {
            for (const auto& wv : it->second.arr) {
                if (wv.type != JsonVal::Type::Number || !std::isfinite(wv.num) || wv.num < 0.0) return false;
                snap.meta_weights.push_back(wv.num);
            }
        }
        if (snap.meta_weights.size() != snap.meta_decks.size() && !snap.meta_decks.empty()) {
            snap.meta_weights.assign(snap.meta_decks.size(), 1.0 / static_cast<double>(snap.meta_decks.size()));
        }

        auto it_ab = root.obj.find("card_ablation");
        if (it_ab == root.obj.end() || it_ab->second.type != JsonVal::Type::Array) return false;
        if (it_ab->second.arr.size() != expected_db.cards.size()) return false;
        for (const auto& item : it_ab->second.arr) {
            if (item.type != JsonVal::Type::Object) return false;
            AblationResult ab;
            auto d_it = item.obj.find("delta");
            auto s_it = item.obj.find("paired_se");
            auto p_it = item.obj.find("pairs");
            if (d_it == item.obj.end() || s_it == item.obj.end() || p_it == item.obj.end()) return false;
            if (d_it->second.type != JsonVal::Type::Number || !std::isfinite(d_it->second.num)) return false;
            if (s_it->second.type != JsonVal::Type::Number || !std::isfinite(s_it->second.num)) return false;
            if (p_it->second.type != JsonVal::Type::Number || !std::isfinite(p_it->second.num) || p_it->second.num < 0.0 || p_it->second.num > 1e9) return false;
            ab.delta = d_it->second.num;
            ab.paired_se = s_it->second.num;
            ab.pairs = static_cast<uint32_t>(std::llround(p_it->second.num));
            snap.card_ablation.push_back(ab);
        }
        out = std::move(snap);
        return true;
    } catch (...) {
        return false;
    }
}

PatchSpec parse_patch_json_string(const std::string& json_text) {
    MiniJsonParser parser(json_text);
    JsonVal root = parser.parse();
    if (root.type != JsonVal::Type::Object) {
        throw std::runtime_error("Patch JSON root must be an object");
    }

    // 严格顶层白名单校验：防止拼错键名（如 "card" / "rule"）静默变 No-op 放行 PASS
    static const std::unordered_set<std::string> kAllowedRootKeys = {"cards", "rules", "thresholds", "loss_weights", "meta"};
    for (const auto& [k, _] : root.obj) {
        if (kAllowedRootKeys.find(k) == kAllowedRootKeys.end()) {
            throw std::runtime_error("Unknown top-level key in patch JSON: '" + k + "'");
        }
    }

    PatchSpec spec;

    if (auto it = root.obj.find("cards"); it != root.obj.end()) {
        if (it->second.type != JsonVal::Type::Array) {
            throw std::runtime_error("Patch JSON 'cards' must be an array");
        }
        static const std::unordered_set<std::string> kAllowedCardKeys = {"name", "cost", "atk", "hp"};
        std::unordered_set<std::string> seen_cards;
        for (const auto& item : it->second.arr) {
            if (item.type != JsonVal::Type::Object) {
                throw std::runtime_error("Patch JSON card entry must be an object");
            }
            for (const auto& [ck, _] : item.obj) {
                if (kAllowedCardKeys.find(ck) == kAllowedCardKeys.end()) {
                    throw std::runtime_error("Unknown card patch key in patch JSON: '" + ck + "'");
                }
            }
            auto nit = item.obj.find("name");
            if (nit == item.obj.end() || nit->second.type != JsonVal::Type::String) {
                throw std::runtime_error("Patch JSON card entry missing string 'name'");
            }
            CardPatch cp;
            cp.name = nit->second.str;
            if (!seen_cards.insert(cp.name).second) {
                throw std::runtime_error("Duplicate card entry in patch JSON: " + cp.name);
            }
            if (auto cit = item.obj.find("cost"); cit != item.obj.end()) {
                if (cit->second.type != JsonVal::Type::Number) throw std::runtime_error("Card 'cost' must be numeric");
                cp.cost = static_cast<int>(std::llround(cit->second.num));
            }
            if (auto ait = item.obj.find("atk"); ait != item.obj.end()) {
                if (ait->second.type != JsonVal::Type::Number) throw std::runtime_error("Card 'atk' must be numeric");
                cp.atk = static_cast<int>(std::llround(ait->second.num));
            }
            if (auto hit = item.obj.find("hp"); hit != item.obj.end()) {
                if (hit->second.type != JsonVal::Type::Number) throw std::runtime_error("Card 'hp' must be numeric");
                cp.hp = static_cast<int>(std::llround(hit->second.num));
            }
            spec.cards.push_back(std::move(cp));
        }
    }

    if (auto it = root.obj.find("rules"); it != root.obj.end()) {
        if (it->second.type != JsonVal::Type::Object) {
            throw std::runtime_error("Patch JSON 'rules' must be an object");
        }
        for (const auto& [k, v] : it->second.obj) {
            if (v.type != JsonVal::Type::Number) {
                throw std::runtime_error("Patch rule '" + k + "' must be numeric");
            }
            spec.rules.emplace_back(k, static_cast<int>(std::llround(v.num)));
        }
        std::sort(spec.rules.begin(), spec.rules.end(), [](const auto& a, const auto& b) {
            return a.first < b.first;
        });
    }

    if (auto it = root.obj.find("thresholds"); it != root.obj.end()) {
        if (it->second.type != JsonVal::Type::Object) {
            throw std::runtime_error("Patch JSON 'thresholds' must be an object");
        }
        static const std::unordered_set<std::string> kAllowedThKeys = {
            "max_first_player_dev", "abs_max_first_player_dev", "max_exploitability",
            "max_exploit_increase", "max_cross_version_exploit", "min_entropy_drop",
            "min_skill_wr", "max_otk_rate", "max_card_abs_delta",
            "cross_version_ci_threshold", "cross_version_topup_ci_floor",
            "cross_version_topup_target_pairs", "enable_cross_version_topup"
        };
        for (const auto& [tk, _] : it->second.obj) {
            if (kAllowedThKeys.find(tk) == kAllowedThKeys.end()) {
                throw std::runtime_error("Unknown threshold key in patch JSON: '" + tk + "'");
            }
        }
        auto read_d = [&](const std::string& k, double& dst) {
            if (auto tit = it->second.obj.find(k); tit != it->second.obj.end()) {
                if (tit->second.type != JsonVal::Type::Number) throw std::runtime_error("Threshold '" + k + "' must be numeric");
                dst = tit->second.num;
            }
        };
        read_d("max_first_player_dev", spec.thresholds.max_first_player_dev);
        read_d("abs_max_first_player_dev", spec.thresholds.abs_max_first_player_dev);
        read_d("max_exploitability", spec.thresholds.max_exploitability);
        read_d("max_exploit_increase", spec.thresholds.max_exploit_increase);
        read_d("max_cross_version_exploit", spec.thresholds.max_cross_version_exploit);
        read_d("cross_version_ci_threshold", spec.thresholds.cross_version_ci_threshold);
        read_d("cross_version_topup_ci_floor", spec.thresholds.cross_version_topup_ci_floor);
        if (auto tit = it->second.obj.find("cross_version_topup_target_pairs"); tit != it->second.obj.end()) {
            if (tit->second.type != JsonVal::Type::Number || !std::isfinite(tit->second.num) ||
                tit->second.num < 1.0 || tit->second.num > static_cast<double>(kMaxTopupTargetPairs) ||
                tit->second.num != std::floor(tit->second.num)) {
                throw std::runtime_error(
                    "Threshold 'cross_version_topup_target_pairs' must be an integer in [1, " +
                    std::to_string(kMaxTopupTargetPairs) + "]");
            }
            spec.thresholds.cross_version_topup_target_pairs = static_cast<uint32_t>(std::llround(tit->second.num));
        }
        if (auto tit = it->second.obj.find("enable_cross_version_topup"); tit != it->second.obj.end()) {
            if (tit->second.type != JsonVal::Type::Bool) {
                throw std::runtime_error("Threshold 'enable_cross_version_topup' must be a boolean");
            }
            spec.thresholds.enable_cross_version_topup = tit->second.b;
        }
        if (!std::isfinite(spec.thresholds.cross_version_ci_threshold) ||
            spec.thresholds.cross_version_ci_threshold <= 0.0 || spec.thresholds.cross_version_ci_threshold > 1.0) {
            throw std::runtime_error("Threshold 'cross_version_ci_threshold' must be a finite number in (0, 1]");
        }
        if (!std::isfinite(spec.thresholds.cross_version_topup_ci_floor) ||
            spec.thresholds.cross_version_topup_ci_floor < 0.0 ||
            spec.thresholds.cross_version_topup_ci_floor > spec.thresholds.cross_version_ci_threshold) {
            throw std::runtime_error(
                "Threshold 'cross_version_topup_ci_floor' must be a finite number in [0, cross_version_ci_threshold]");
        }
        read_d("min_entropy_drop", spec.thresholds.min_entropy_drop);
        read_d("min_skill_wr", spec.thresholds.min_skill_wr);
        read_d("max_otk_rate", spec.thresholds.max_otk_rate);
        read_d("max_card_abs_delta", spec.thresholds.max_card_abs_delta);
    }

    if (auto it = root.obj.find("loss_weights"); it != root.obj.end()) {
        if (it->second.type != JsonVal::Type::Object) {
            throw std::runtime_error("Patch JSON 'loss_weights' must be an object");
        }
        static const std::unordered_set<std::string> kAllowedLwKeys = {
            "first_player_dev", "exploitability", "uncountered_threat_penalty",
            "entropy_deficit", "fast_otk", "skill_gap", "max_card_delta", "target_skill_wr"
        };
        for (const auto& [lk, _] : it->second.obj) {
            if (kAllowedLwKeys.find(lk) == kAllowedLwKeys.end()) {
                throw std::runtime_error("Unknown loss_weights key in patch JSON: '" + lk + "'");
            }
        }
        auto read_nonneg = [&](const std::string& k, double& dst) {
            if (auto lit = it->second.obj.find(k); lit != it->second.obj.end()) {
                if (lit->second.type != JsonVal::Type::Number || lit->second.num < 0.0) {
                    throw std::runtime_error("loss_weights '" + k + "' must be a non-negative number");
                }
                dst = lit->second.num;
            }
        };
        read_nonneg("first_player_dev", spec.loss_weights.first_player_dev);
        read_nonneg("exploitability", spec.loss_weights.exploitability);
        read_nonneg("uncountered_threat_penalty", spec.loss_weights.uncountered_threat_penalty);
        read_nonneg("entropy_deficit", spec.loss_weights.entropy_deficit);
        read_nonneg("fast_otk", spec.loss_weights.fast_otk);
        read_nonneg("skill_gap", spec.loss_weights.skill_gap);
        read_nonneg("max_card_delta", spec.loss_weights.max_card_delta);
        read_nonneg("target_skill_wr", spec.loss_weights.target_skill_wr);
        if (spec.loss_weights.target_skill_wr > 1.0) {
            throw std::runtime_error("loss_weights 'target_skill_wr' must be in [0, 1]");
        }
    }

    return spec;
}

PatchSpec parse_patch_json_file(const std::string& filepath) {
    std::ifstream ifs(filepath);
    if (!ifs.is_open()) {
        throw std::runtime_error("Cannot open patch JSON file: " + filepath);
    }
    std::ostringstream oss;
    oss << ifs.rdbuf();
    return parse_patch_json_string(oss.str());
}

CardDatabase apply_patch(const CardDatabase& base_db, const PatchSpec& patch) {
    CardDatabase out = base_db;
    for (const auto& [param, val] : patch.rules) {
        apply_rule_patch_param(out.rules, param, val);
    }
    for (const auto& cp : patch.cards) {
        bool found = false;
        for (auto& c : out.cards) {
            if (c.name == cp.name) {
                found = true;
                if (cp.cost.has_value()) {
                    if (*cp.cost < 0 || *cp.cost > 20) {
                        throw std::runtime_error("Patched cost out of range [0, 20] for card: " + cp.name);
                    }
                    c.cost = static_cast<uint8_t>(*cp.cost);
                }
                if (cp.atk.has_value()) {
                    if (c.type != CardType::Minion) {
                        throw std::runtime_error("Cannot patch atk on non-minion card: " + cp.name);
                    }
                    if (*cp.atk < 0 || *cp.atk > 30) {
                        throw std::runtime_error("Patched atk out of range [0, 30] for card: " + cp.name);
                    }
                    c.atk = static_cast<int16_t>(*cp.atk);
                }
                if (cp.hp.has_value()) {
                    if (c.type != CardType::Minion) {
                        throw std::runtime_error("Cannot patch hp on non-minion card: " + cp.name);
                    }
                    if (*cp.hp < 1 || *cp.hp > 50) {
                        throw std::runtime_error("Patched hp out of range [1, 50] for card: " + cp.name);
                    }
                    c.hp = static_cast<int16_t>(*cp.hp);
                }
                break;
            }
        }
        if (!found) {
            throw std::runtime_error("Card specified in patch not found: " + cp.name);
        }
    }
    return out;
}

std::tuple<double, double, double, double> summarize_paired_crn(
    const std::vector<double>& pair_pat, const std::vector<double>& pair_diff) {
    const size_t n = pair_pat.size();
    if (n == 0) {
        return {0.5, 0.0, 0.0, 0.0};
    }
    double mean_pat = 0.0, mean_diff = 0.0;
    for (size_t i = 0; i < n; ++i) {
        mean_pat += pair_pat[i];
        mean_diff += pair_diff[i];
    }
    const double inv_n = 1.0 / static_cast<double>(n);
    mean_pat *= inv_n;
    mean_diff *= inv_n;
    double var_pat = 0.0, var_diff = 0.0;
    if (n > 1) {
        for (size_t i = 0; i < n; ++i) {
            const double dp = pair_pat[i] - mean_pat;
            const double dd = pair_diff[i] - mean_diff;
            var_pat += dp * dp;
            var_diff += dd * dd;
        }
        var_pat /= static_cast<double>(n - 1);
        var_diff /= static_cast<double>(n - 1);
    }
    const double se_pat = std::sqrt(var_pat * inv_n);
    const double se_diff = std::sqrt(var_diff * inv_n);
    const double ci_lo = std::clamp(mean_pat - 1.96 * se_pat, 0.0, 1.0);
    const double diff_z = (se_diff > 1e-6)
        ? (mean_diff / se_diff)
        : ((mean_diff > 1e-6) ? 10.0 : 0.0);
    return {mean_pat, ci_lo, mean_diff, diff_z};
}

double compute_balance_loss(const SnapshotMetrics& m, const BalanceLossWeights& weights) {
    // v3.2.0: 置信下界收缩（Confidence-Shrunk）综合失衡损失，抑制小样本采样噪声并保留合成指标精确性
    const double p0_dev = std::abs(m.first_player_wr - 0.5);
    const double skill_gap = std::max(0.0, weights.target_skill_wr - m.skill_wr);
    const double threat_penalty = (m.red_team_status == "UNCOUNTERED_THREAT") ? weights.uncountered_threat_penalty : 0.0;
    const double eff_exploit = (m.red_team_holdout_games > 0)
        ? std::max(0.0, m.br_ci_low - 0.5)
        : m.exploitability;
    double eff_card_delta = m.max_abs_card_delta;
    if (!m.card_ablation.empty()) {
        eff_card_delta = 0.0;
        for (const auto& ab : m.card_ablation) {
            const double shrunk = std::max(0.0, std::abs(ab.delta) - 1.5 * ab.paired_se);
            eff_card_delta = std::max(eff_card_delta, shrunk);
        }
    }
    return weights.first_player_dev * p0_dev
         + weights.exploitability * eff_exploit
         + threat_penalty
         + weights.entropy_deficit * (1.0 - m.norm_entropy)
         + weights.fast_otk * m.fast_otk_rate
         + weights.skill_gap * skill_gap
         + weights.max_card_delta * eff_card_delta;
}

void evaluate_snapshot_gates(PatchVerifyResult& res,
                             const PatchThresholds& th,
                             bool run_red_team) {
    const double base_p0_dev = std::abs(res.baseline.first_player_wr - 0.5);
    const double pat_p0_dev = std::abs(res.patched.first_player_wr - 0.5);

    if (res.patched.infinite_loops > 0) {
        res.gate_passed = false;
        res.gate_reasons.push_back("Infinite loop detected in patched ruleset (" +
                                   std::to_string(res.patched.infinite_loops) + ")");
    }
    if (pat_p0_dev > th.abs_max_first_player_dev && pat_p0_dev > base_p0_dev + 1e-9) {
        res.gate_passed = false;
        res.gate_reasons.push_back("First-player deviation worsened past absolute red-line");
    } else if (pat_p0_dev > th.max_first_player_dev && pat_p0_dev > base_p0_dev + 0.015) {
        res.gate_passed = false;
        res.gate_reasons.push_back("First-player deviation regressed above threshold");
    }
    if (res.patched.skill_wr < th.min_skill_wr) {
        res.gate_passed = false;
        res.gate_reasons.push_back("Skill expression dropped below min_skill_wr");
    }
    if (res.patched.fast_otk_rate > th.max_otk_rate && res.patched.fast_otk_rate > res.baseline.fast_otk_rate + 0.03) {
        res.gate_passed = false;
        res.gate_reasons.push_back("Fast OTK (<=4T) rate regressed above threshold");
    }
    if (run_red_team) {
        if (res.patched.red_team_status == "UNCOUNTERED_THREAT" && res.patched.br_ci_low > 0.52) {
            res.gate_passed = false;
            res.gate_reasons.push_back("Red-Team detected UNCOUNTERED_THREAT after PSRO expansion");
        } else if (res.patched.br_ci_low > 0.52 && res.patched.exploitability > th.max_exploitability &&
                   res.patched.exploitability > res.baseline.exploitability + th.max_exploit_increase) {
            res.gate_passed = false;
            res.gate_reasons.push_back("Red-Team residual Hold-out exploitability regressed significantly");
        }
        if (res.baseline.norm_entropy - res.patched.norm_entropy > th.min_entropy_drop &&
            res.patched.norm_entropy < 0.35) {
            res.gate_passed = false;
            std::ostringstream oss;
            oss << std::fixed << std::setprecision(3)
                << "Meta diversity collapsed significantly (" << res.baseline.norm_entropy
                << " -> " << res.patched.norm_entropy << ")";
            res.gate_reasons.push_back(oss.str());
        }
        if (res.cross_version_games > 0 &&
            res.cross_version_ci_low > th.cross_version_ci_threshold &&
            res.cross_version_exploit > th.max_cross_version_exploit &&
            res.cross_version_causal_delta > 0.08 &&
            res.cross_version_diff_z >= 2.0) {
            res.gate_passed = false;
            std::ostringstream oss;
            oss << std::fixed << std::setprecision(1)
                << "Cross-Version Meta Break detected: patched deck dominates baseline meta ("
                << (res.cross_version_br_wr * 100.0) << "% WR vs " << (res.cross_version_base_wr * 100.0)
                << "% base, +" << (res.cross_version_causal_delta * 100.0) << "% causal, z="
                << std::setprecision(2) << res.cross_version_diff_z
                << std::setprecision(1) << ", 95% CI low " << (res.cross_version_ci_low * 100.0)
                << "%, exploit +" << (res.cross_version_exploit * 100.0) << "%";
            if (res.cross_version_topup_triggered) {
                oss << ", hold-out pairs " << res.cross_version_initial_pairs << "->" << res.cross_version_final_pairs
                    << " (power-aware top-up; initial CI low " << (res.cross_version_initial_ci_low * 100.0) << "%)";
            }
            oss << ")";
            res.gate_reasons.push_back(oss.str());
        }
    }
}

PatchVerifyResult run_patch_verification(const CardDatabase& base_db,
                                         const PatchSpec& patch,
                                         const PatchVerifyConfig& cfg,
                                         uint64_t seed,
                                         const SnapshotMetrics* cached_baseline) {
    CardDatabase patched_db = apply_patch(base_db, patch);
    PatchVerifyResult res;
    res.baseline = cached_baseline ? *cached_baseline : evaluate_snapshot(base_db, cfg, seed);
    res.patched = evaluate_snapshot(patched_db, cfg, seed);
    res.base_loss = compute_balance_loss(res.baseline, patch.loss_weights);
    res.patched_loss = compute_balance_loss(res.patched, patch.loss_weights);

    for (const auto& cp : patch.cards) {
        for (std::size_t i = 0; i < base_db.cards.size(); ++i) {
            if (base_db.cards[i].name == cp.name) {
                ModifiedCardDiff d;
                d.card_id = base_db.cards[i].id;
                d.name = cp.name;
                d.base_cost = base_db.cards[i].cost;
                d.patched_cost = patched_db.cards[i].cost;
                d.base_atk = base_db.cards[i].atk;
                d.patched_atk = patched_db.cards[i].atk;
                d.base_hp = base_db.cards[i].hp;
                d.patched_hp = patched_db.cards[i].hp;
                if (i < res.baseline.card_ablation.size()) {
                    d.base_delta = res.baseline.card_ablation[i].delta;
                    d.base_se = res.baseline.card_ablation[i].paired_se;
                }
                if (i < res.patched.card_ablation.size()) {
                    d.patched_delta = res.patched.card_ablation[i].delta;
                    d.patched_se = res.patched.card_ablation[i].paired_se;
                }
                res.modified_cards.push_back(std::move(d));
                break;
            }
        }
    }

    const auto& th = patch.thresholds;

    // v3.2 / v3.6: 跨版本 Meta 碾压检验（非镜像基线对手条件分布 + CRN 反事实差分 + 双生见证回放）
    if (cfg.run_red_team && !res.baseline.meta_decks.empty() && !res.patched.meta_decks.empty()) {
        std::vector<std::vector<uint16_t>> cands = res.patched.meta_decks;
        if (!res.patched.witness_br_deck.empty()) {
            bool dup = false;
            for (const auto& d : cands) {
                if (d == res.patched.witness_br_deck) { dup = true; break; }
            }
            if (!dup) cands.push_back(res.patched.witness_br_deck);
        }
        std::vector<double> base_w = res.baseline.meta_weights;
        if (base_w.size() != res.baseline.meta_decks.size()) {
            base_w.assign(res.baseline.meta_decks.size(), 1.0 / static_cast<double>(res.baseline.meta_decks.size()));
        }
        double w_sum = 0.0;
        for (double w : base_w) w_sum += std::max(0.0, w);
        if (w_sum <= 1e-12) {
            base_w.assign(res.baseline.meta_decks.size(), 1.0 / static_cast<double>(res.baseline.meta_decks.size()));
        } else {
            for (double& w : base_w) w = std::max(0.0, w) / w_sum;
        }
        auto build_non_mirror_weights = [&](const std::vector<uint16_t>& cand) -> std::vector<double> {
            std::vector<double> nm(base_w.size(), 0.0);
            double nm_sum = 0.0;
            for (std::size_t i = 0; i < res.baseline.meta_decks.size(); ++i) {
                if (res.baseline.meta_decks[i] != cand) {
                    nm[i] = base_w[i];
                    nm_sum += nm[i];
                }
            }
            if (nm_sum > 1e-12) {
                for (double& v : nm) v /= nm_sum;
                return nm;
            }
            return base_w;
        };
        auto sample_from_weights = [&](const std::vector<double>& weights, Rng& r) -> std::size_t {
            double u = r.next_double();
            double acc = 0.0;
            for (std::size_t i = 0; i < weights.size(); ++i) {
                acc += weights[i];
                if (u <= acc || i + 1 == weights.size()) return i;
            }
            return 0;
        };
        GameEngine base_engine(base_db, cfg.weights);
        GameEngine patched_engine(patched_db, cfg.weights);
        const uint32_t cv_threads = std::max<uint32_t>(1, cfg.num_threads);
        struct CvPairRec {
            std::size_t opp_idx = 0;
            uint64_t s0 = 0, s1 = 0;
            int8_t pw0 = -1, bw0 = -1, pw1 = -1, bw1 = -1;
            uint32_t pt0 = 0, bt0 = 0, pt1 = 0, bt1 = 0;
        };
        auto eval_vs_base_meta_crn = [&](const std::vector<uint16_t>& cand, uint32_t n_pairs, uint32_t iters, uint64_t eval_seed,
                                         double& out_pat_wr, double& out_pat_ci_lo, double& out_base_wr,
                                         double& out_diff, double& out_diff_z,
                                         CounterfactualTwinWitness* out_witness = nullptr,
                                         const std::vector<CvPairRec>* prior_recs = nullptr,
                                         std::vector<CvPairRec>* out_pooled_recs = nullptr) {
            const std::vector<double> opp_w = build_non_mirror_weights(cand);
            std::vector<CvPairRec> pair_recs(n_pairs);
            std::atomic<uint32_t> next_p{0};
            std::vector<std::thread> pool;
            for (uint32_t t = 0; t < cv_threads; ++t) {
                pool.emplace_back([&]() {
                    ISMCTSAgent ai0({iters, 1.414, 28});
                    ISMCTSAgent ai1({iters, 1.414, 28});
                    while (true) {
                        uint32_t p = next_p.fetch_add(1);
                        if (p >= n_pairs) break;
                        Rng prng(eval_seed ^ (0x9E3779B97F4A7C15ULL * (p + 1ULL)));
                        const std::size_t opp_idx = sample_from_weights(opp_w, prng);
                        const auto& opp = res.baseline.meta_decks[opp_idx];
                        const uint64_t s0 = eval_seed + p * 2ULL;
                        const uint64_t s1 = eval_seed + p * 2ULL + 1ULL;

                        MatchTelemetry pm0 = run_single_match(patched_engine, cand, opp, ai0, ai1, s0);
                        MatchTelemetry pm1 = run_single_match(patched_engine, opp, cand, ai0, ai1, s1);
                        MatchTelemetry bm0 = run_single_match(base_engine, cand, opp, ai0, ai1, s0);
                        MatchTelemetry bm1 = run_single_match(base_engine, opp, cand, ai0, ai1, s1);

                        pair_recs[p] = {opp_idx, s0, s1, pm0.winner, bm0.winner, pm1.winner, bm1.winner,
                                        pm0.total_turns, bm0.total_turns, pm1.total_turns, bm1.total_turns};
                    }
                });
            }
            for (auto& th_obj : pool) th_obj.join();
            // v5.1.0 (Direction E): 若传入 prior_recs（初始 Hold-out 批次），把新增批次追加到其后合并池化，
            // 统计量与双生见证挑选一律在合并后的有序记录上重算（初始批次在前，保持种子可复现）。
            std::vector<CvPairRec> all_recs;
            if (prior_recs != nullptr) {
                all_recs.reserve(prior_recs->size() + pair_recs.size());
                all_recs.insert(all_recs.end(), prior_recs->begin(), prior_recs->end());
                all_recs.insert(all_recs.end(), pair_recs.begin(), pair_recs.end());
            } else {
                all_recs = std::move(pair_recs);
            }
            if (out_pooled_recs != nullptr) {
                *out_pooled_recs = all_recs;
            }
            const uint32_t n_total = static_cast<uint32_t>(all_recs.size());
            auto pair_scores = [](const CvPairRec& rec, double& pat_pts, double& base_pts) {
                auto game_pts = [](int8_t winner, int8_t seat) -> double {
                    if (winner == seat) return 1.0;
                    if (winner == -1) return 0.5;
                    return 0.0;
                };
                pat_pts = 0.5 * (game_pts(rec.pw0, 0) + game_pts(rec.pw1, 1));
                base_pts = 0.5 * (game_pts(rec.bw0, 0) + game_pts(rec.bw1, 1));
            };
            std::vector<double> pair_pat(n_total, 0.5);
            std::vector<double> pair_base(n_total, 0.5);
            std::vector<double> pair_diff(n_total, 0.0);
            double mean_base = 0.0;
            for (uint32_t p = 0; p < n_total; ++p) {
                pair_scores(all_recs[p], pair_pat[p], pair_base[p]);
                pair_diff[p] = pair_pat[p] - pair_base[p];
                mean_base += pair_base[p];
            }
            const double inv_n = 1.0 / static_cast<double>(n_total);
            mean_base *= inv_n;
            auto [mean_pat, ci_lo, mean_diff, diff_z] = summarize_paired_crn(pair_pat, pair_diff);
            out_pat_wr = mean_pat;
            out_pat_ci_lo = ci_lo;
            out_base_wr = mean_base;
            out_diff = mean_diff;
            out_diff_z = diff_z;

            if (out_witness != nullptr && n_total > 0) {
                // 确定性顺序挑选双生反事实见证：优先选同种子下基线未胜、补丁反杀取胜的因果翻转对局
                bool found_flip = false;
                bool found_win = false;
                uint64_t sel_seed = all_recs[0].s0;
                bool sel_br_first = true;
                std::size_t sel_opp_idx = all_recs[0].opp_idx;
                int best_turn_gain = -9999;

                for (uint32_t p = 0; p < n_total && !found_flip; ++p) {
                    const auto& rec = all_recs[p];
                    struct GameCand { uint64_t s; bool bf; int8_t pw; int8_t bw; uint32_t pt; uint32_t bt; };
                    const GameCand gcs[2] = {
                        {rec.s0, true,  rec.pw0, rec.bw0, rec.pt0, rec.bt0},
                        {rec.s1, false, rec.pw1, rec.bw1, rec.pt1, rec.bt1},
                    };
                    for (const auto& g : gcs) {
                        const int8_t br_seat = g.bf ? 0 : 1;
                        if (g.pw == br_seat && g.bw != br_seat) {
                            sel_seed = g.s;
                            sel_br_first = g.bf;
                            sel_opp_idx = rec.opp_idx;
                            found_flip = true;
                            break;
                        }
                        if (g.pw == br_seat) {
                            int gain = static_cast<int>(g.bt) - static_cast<int>(g.pt);
                            if (!found_win || gain > best_turn_gain) {
                                found_win = true;
                                best_turn_gain = gain;
                                sel_seed = g.s;
                                sel_br_first = g.bf;
                                sel_opp_idx = rec.opp_idx;
                            }
                        }
                    }
                }
                const auto& w_opp = res.baseline.meta_decks[sel_opp_idx];
                ISMCTSAgent b_ai0({iters, 1.414, 28}), b_ai1({iters, 1.414, 28});
                ISMCTSAgent p_ai0({iters, 1.414, 28}), p_ai1({iters, 1.414, 28});
                MatchTelemetry b_tel = sel_br_first
                    ? run_single_match(base_engine, cand, w_opp, b_ai0, b_ai1, sel_seed, true)
                    : run_single_match(base_engine, w_opp, cand, b_ai0, b_ai1, sel_seed, true);
                MatchTelemetry p_tel = sel_br_first
                    ? run_single_match(patched_engine, cand, w_opp, p_ai0, p_ai1, sel_seed, true)
                    : run_single_match(patched_engine, w_opp, cand, p_ai0, p_ai1, sel_seed, true);
                const int8_t br_seat = sel_br_first ? 0 : 1;
                out_witness->seed = sel_seed;
                out_witness->br_first = sel_br_first;
                out_witness->causal_flip = (p_tel.winner == br_seat && b_tel.winner != br_seat);
                out_witness->br_deck = cand;
                out_witness->meta_deck = w_opp;
                out_witness->base_winner = b_tel.winner;
                out_witness->base_turns = b_tel.total_turns;
                out_witness->base_replay_log = std::move(b_tel.replay_log);
                out_witness->patched_winner = p_tel.winner;
                out_witness->patched_turns = p_tel.total_turns;
                out_witness->patched_replay_log = std::move(p_tel.replay_log);
            }
        };

        // Stage 2a: 合取目标 min(wr - 0.5, diff) 筛选既统治基线 Meta 又具备真实因果增益的 Patched 构筑
        std::size_t best_idx = 0;
        double best_sel_score = -2.0;
        double best_sel_wr = -1.0;
        double best_sel_diff = -2.0;
        const uint32_t sel_iters = std::min<uint32_t>(30, std::max<uint32_t>(16, cfg.ismcts_iters));
        for (std::size_t ci = 0; ci < cands.size(); ++ci) {
            double wr = 0.5, ci_lo = 0.0, bwr = 0.5, diff = 0.0, dz = 0.0;
            eval_vs_base_meta_crn(cands[ci], 8, sel_iters, seed ^ (0xC4055A00ULL + ci * 1009ULL),
                                  wr, ci_lo, bwr, diff, dz);
            const double sel_score = std::min(wr - 0.5, diff);
            if (sel_score > best_sel_score + 1e-9 ||
                (std::abs(sel_score - best_sel_score) <= 1e-9 && wr > best_sel_wr + 1e-9) ||
                (std::abs(sel_score - best_sel_score) <= 1e-9 && std::abs(wr - best_sel_wr) <= 1e-9 && diff > best_sel_diff)) {
                best_sel_score = sel_score;
                best_sel_wr = wr;
                best_sel_diff = diff;
                best_idx = ci;
            }
        }
        // Stage 2b: 全新种子 24 配对（48 局）CRN 反事实独立 Hold-out 复测 + 双生见证录制
        const uint32_t ho_pairs = 24;
        const uint32_t ho_iters = std::min<uint32_t>(50, std::max<uint32_t>(25, cfg.ismcts_iters));
        double ho_wr = 0.5, ho_ci_lo = 0.0, ho_base_wr = 0.5, ho_diff = 0.0, ho_diff_z = 0.0;
        std::vector<CvPairRec> ho_recs;
        eval_vs_base_meta_crn(cands[best_idx], ho_pairs, ho_iters, seed ^ 0xC4055B2EULL,
                              ho_wr, ho_ci_lo, ho_base_wr, ho_diff, ho_diff_z, &res.cross_version_witness,
                              nullptr, &ho_recs);
        double cv_exploit = std::max(0.0, ho_wr - 0.5);
        res.cross_version_initial_pairs = ho_pairs;
        res.cross_version_initial_br_wr = ho_wr;
        res.cross_version_initial_base_wr = ho_base_wr;
        res.cross_version_initial_causal_delta = ho_diff;
        res.cross_version_initial_diff_z = ho_diff_z;
        res.cross_version_initial_ci_low = ho_ci_lo;
        res.cross_version_initial_exploit = cv_exploit;
        res.cross_version_initial_games = ho_pairs * 2;
        res.cross_version_topup_added_pairs = 0;
        res.cross_version_topup_triggered = false;
        // v5.1.0 (Direction E): Sequential Power-Aware Top-up.
        // 24-pair paired SE ~7.5% on high-variance engines made ci_low > 0.54 effectively require
        // ~68.7% observed WR and missed 62.5% breaks. If all causal/exploitability conditions hold
        // but ci_low lands in the ambiguous band [floor, threshold], extend ONLY this single champion
        // with an independently derived seed batch up to the target pair count and re-gate on pooled data.
        const uint32_t cv_topup_target = std::min<uint32_t>(
            kMaxTopupTargetPairs, std::max<uint32_t>(ho_pairs, th.cross_version_topup_target_pairs));
        if (th.enable_cross_version_topup && ho_pairs < cv_topup_target &&
            cv_exploit > th.max_cross_version_exploit && ho_diff > 0.08 && ho_diff_z >= 2.0 &&
            !(ho_ci_lo > th.cross_version_ci_threshold) && ho_ci_lo >= th.cross_version_topup_ci_floor) {
            const uint32_t add_pairs = cv_topup_target - ho_pairs;
            std::vector<CvPairRec> pooled_recs;
            eval_vs_base_meta_crn(cands[best_idx], add_pairs, ho_iters, seed ^ 0xC4055C59ULL,
                                  ho_wr, ho_ci_lo, ho_base_wr, ho_diff, ho_diff_z, &res.cross_version_witness,
                                  &ho_recs, &pooled_recs);
            res.cross_version_topup_triggered = true;
            res.cross_version_topup_added_pairs = add_pairs;
            cv_exploit = std::max(0.0, ho_wr - 0.5);
        }
        res.cross_version_final_pairs = ho_pairs + res.cross_version_topup_added_pairs;
        res.cross_version_br_wr = ho_wr;
        res.cross_version_base_wr = ho_base_wr;
        res.cross_version_causal_delta = ho_diff;
        res.cross_version_diff_z = ho_diff_z;
        res.cross_version_ci_low = ho_ci_lo;
        res.cross_version_exploit = cv_exploit;
        res.cross_version_games = res.cross_version_final_pairs * 2;
        res.cross_version_deck = cands[best_idx];
    }
    evaluate_snapshot_gates(res, th, cfg.run_red_team);
    // v3.1.0: 逐卡配对显著性门控（先直检被修改卡避免被无关基线噪声掩蔽，再做多重检验保护的全池溢出检查消除高误报）
    std::unordered_set<uint16_t> flagged_cards;
    for (const auto& mc : res.modified_cards) {
        const double pat_abs = std::abs(mc.patched_delta);
        const double base_abs = std::abs(mc.base_delta);
        const double pat_z = (mc.patched_se > 1e-6) ? (pat_abs / mc.patched_se) : (pat_abs > 1e-6 ? 10.0 : 0.0);
        const double signed_swing = std::abs(mc.patched_delta - mc.base_delta);
        const double diff_se = std::sqrt(mc.base_se * mc.base_se + mc.patched_se * mc.patched_se);
        const double swing_z = (diff_se > 1e-6) ? (signed_swing / diff_se) : ((signed_swing > 1e-6) ? 10.0 : 0.0);
        const bool worsened_abs = (pat_abs > base_abs + 0.05);
        const bool cross_zero_flip = (mc.base_delta * mc.patched_delta < 0.0) && (signed_swing > 0.15);
        if (pat_abs > th.max_card_abs_delta * 0.50 && pat_z >= 2.0 &&
            (worsened_abs || cross_zero_flip) && swing_z >= 1.96) {
            res.gate_passed = false;
            flagged_cards.insert(mc.card_id);
            std::ostringstream oss;
            oss << std::fixed << std::setprecision(1)
                << "Modified card [" << mc.name << "] ablation ΔWR regressed significantly ("
                << (mc.base_delta * 100.0) << "% -> " << (mc.patched_delta * 100.0)
                << "%, z=" << std::setprecision(2) << pat_z << ", swing_z=" << swing_z << ")";
            res.gate_reasons.push_back(oss.str());
        }
    }

    const std::size_t n_ab = std::min(res.baseline.card_ablation.size(), res.patched.card_ablation.size());
    for (std::size_t i = 0; i < n_ab && i < base_db.cards.size(); ++i) {
        if (flagged_cards.count(base_db.cards[i].id) > 0) continue;
        const auto& b_ab = res.baseline.card_ablation[i];
        const auto& p_ab = res.patched.card_ablation[i];
        const double pat_abs = std::abs(p_ab.delta);
        const double base_abs = std::abs(b_ab.delta);
        const double pat_z = (p_ab.paired_se > 1e-6) ? (pat_abs / p_ab.paired_se) : (pat_abs > 1e-6 ? 10.0 : 0.0);
        const double diff_se = std::sqrt(b_ab.paired_se * b_ab.paired_se + p_ab.paired_se * p_ab.paired_se);
        const double diff_z = (diff_se > 1e-6) ? ((pat_abs - base_abs) / diff_se) : ((pat_abs > base_abs + 1e-6) ? 10.0 : 0.0);
        if (pat_abs > th.max_card_abs_delta && pat_z >= 2.8 &&
            pat_abs > base_abs + 0.08 && diff_z >= 2.0) {
            res.gate_passed = false;
            std::ostringstream oss;
            oss << std::fixed << std::setprecision(1)
                << "Card [" << base_db.cards[i].name << "] ablation |delta| regressed above threshold ("
                << (base_abs * 100.0) << "% -> " << (pat_abs * 100.0) << "%, z=" << std::setprecision(2) << pat_z << ")";
            res.gate_reasons.push_back(oss.str());
        }
    }
    return res;
}

} // namespace verideck
