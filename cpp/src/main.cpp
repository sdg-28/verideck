#include "verideck/core/generic_mcts.hpp"
#include "verideck/core/stats_and_solvers.hpp"
#include "verideck/dsl_parser.hpp"
#include "verideck/engine.hpp"
#include "verideck/engines/gomoku_engine.hpp"
#include "verideck/evolution.hpp"
#include "verideck/patch.hpp"
#include "verideck/ismcts.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

using namespace verideck;

namespace {

MatchTelemetry run_single_match(const GameEngine& engine,
                                const std::vector<uint16_t>& deck0,
                                const std::vector<uint16_t>& deck1,
                                Agent& agent0,
                                Agent& agent1,
                                uint64_t seed,
                                bool record_replay = false) {
    MatchTelemetry tel;
    tel.record_replay = record_replay;
    GameState state = engine.init_match(deck0, deck1, seed, &tel);
    Rng ai_rng(seed ^ 0xA5A5A5A5A5A5A5A5ULL);
    while (!state.game_over) {
        Agent& current_agent = (state.current_player == 0) ? agent0 : agent1;
        Action act = current_agent.choose_action(engine, state, ai_rng);
        engine.apply_action(state, act, &tel);
    }
    return tel;
}

std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    return out;
}

void write_rule_sweep_json(const std::string& path,
                           const std::string& rules_path,
                           const RuleSweepResult& rs) {
    std::ofstream ofs(path);
    if (!ofs.is_open()) throw std::runtime_error("Cannot open output file: " + path);
    ofs << "{\n";
    ofs << "  \"mode\": \"rule_sweep\",\n";
    ofs << "  \"rules_file\": \"" << json_escape(rules_path) << "\",\n";
    ofs << "  \"param_name\": \"" << json_escape(rs.param_name) << "\",\n";
    ofs << "  \"original_value\": " << rs.original_value << ",\n";
    ofs << "  \"games_per_value\": " << rs.games_per_value << ",\n";
    ofs << "  \"skill_games_per_value\": " << rs.skill_games_per_value << ",\n";
    ofs << "  \"points\": [\n";
    for (std::size_t i = 0; i < rs.points.size(); ++i) {
        const auto& pt = rs.points[i];
        ofs << "    {\"value\": " << pt.value
            << ", \"first_player_wr\": " << pt.first_player_wr
            << ", \"ci_low\": " << pt.ci_low
            << ", \"ci_high\": " << pt.ci_high
            << ", \"avg_turns\": " << pt.avg_turns
            << ", \"draw_rate\": " << pt.draw_rate
            << ", \"infinite_loops\": " << pt.infinite_loops
            << ", \"skill_wr\": " << pt.skill_wr << "}"
            << (i + 1 < rs.points.size() ? "," : "") << "\n";
    }
    ofs << "  ]\n";
    ofs << "}\n";
}

void write_patch_verify_json(const std::string& path,
                             const CardDatabase& db,
                             const std::string& rules_path,
                             const std::string& patch_path,
                             uint64_t seed,
                             const PatchVerifyConfig& pvcfg,
                             const PatchVerifyResult& pv,
                             const PatchThresholds& thresholds,
                             bool baseline_cache_hit) {
    std::ofstream ofs(path);
    if (!ofs.is_open()) throw std::runtime_error("Cannot open output file: " + path);
    auto write_deck_names = [&](const std::vector<uint16_t>& deck) {
        ofs << "[";
        for (std::size_t i = 0; i < deck.size(); ++i) {
            std::string nm = (deck[i] < db.cards.size()) ? db.cards[deck[i]].name : ("#" + std::to_string(deck[i]));
            ofs << "\"" << json_escape(nm) << "\"" << (i + 1 < deck.size() ? "," : "");
        }
        ofs << "]";
    };
    auto write_snap = [&](const SnapshotMetrics& m) {
        ofs << "{\"first_player_wr\": " << m.first_player_wr
            << ", \"draw_rate\": " << m.draw_rate
            << ", \"avg_turns\": " << m.avg_turns
            << ", \"fast_otk_rate\": " << m.fast_otk_rate
            << ", \"infinite_loops\": " << m.infinite_loops
            << ", \"skill_wr\": " << m.skill_wr
            << ", \"norm_entropy\": " << m.norm_entropy
            << ", \"map_elites_coverage\": " << m.map_elites_coverage
            << ", \"map_elites_qd\": " << m.map_elites_qd
            << ", \"initial_exploitability\": " << m.initial_exploitability
            << ", \"residual_exploitability\": " << m.residual_exploitability
            << ", \"empirical_exploitability\": " << m.exploitability
            << ", \"exploitability\": " << m.exploitability
            << ", \"br_holdout_wr\": " << m.br_holdout_wr
            << ", \"br_ci_low\": " << m.br_ci_low
            << ", \"red_team_holdout_games\": " << m.red_team_holdout_games
            << ", \"red_team_iters\": " << m.red_team_iters
            << ", \"red_team_status\": \"" << json_escape(m.red_team_status) << "\""
            << ", \"max_abs_card_delta\": " << m.max_abs_card_delta
            << ", \"witness\": {\"seed\": " << m.witness_seed
            << ", \"seed_str\": \"" << m.witness_seed << "\""
            << ", \"br_first\": " << (m.witness_br_first ? "true" : "false")
            << ", \"turns\": " << m.witness_turns
            << ", \"br_deck\": "; write_deck_names(m.witness_br_deck);
        ofs << ", \"meta_deck\": "; write_deck_names(m.witness_meta_deck);
        ofs << ", \"replay_log\": [";
        for (std::size_t i = 0; i < m.witness_replay_log.size(); ++i) {
            ofs << "\"" << json_escape(m.witness_replay_log[i]) << "\""
                << (i + 1 < m.witness_replay_log.size() ? "," : "");
        }
        ofs << "]}}";
    };
    ofs << "{\n";
    ofs << "  \"mode\": \"patch_verify\",\n";
    ofs << "  \"verideck_version\": \"6.2.0\",\n";
    ofs << "  \"ruleset_fp\": \"" << json_escape(database_fingerprint(db)) << "\",\n";
    ofs << "  \"rules_file\": \"" << json_escape(rules_path) << "\",\n";
    ofs << "  \"patch_file\": \"" << json_escape(patch_path) << "\",\n";
    ofs << "  \"seed\": " << seed << ",\n";
    ofs << "  \"seed_str\": \"" << seed << "\",\n";
    ofs << "  \"baseline_cache_hit\": " << (baseline_cache_hit ? "true" : "false") << ",\n";
    ofs << "  \"search_budget\": {\"games\": " << pvcfg.games
        << ", \"skill_games\": " << pvcfg.skill_games
        << ", \"ismcts_iters\": " << pvcfg.ismcts_iters
        << ", \"ablation_pairs\": " << pvcfg.ablation_pairs
        << ", \"psro_rounds\": " << pvcfg.psro_rounds
        << ", \"red_team_enabled\": " << (pvcfg.run_red_team ? "true" : "false")
        << ", \"red_team_holdout_games\": " << pv.patched.red_team_holdout_games
        << ", \"cross_version_games\": " << pv.cross_version_games
        << ", \"exploitability_semantics\": \"empirical_finite_budget_br_lower_bound\""
        << ", \"note\": \"Empirical exploitability is a lower bound under finite search/MCTS budget; 0% does not prove zero theoretical exploitability.\"},\n";
    // v6.2.0: full 11-field threshold snapshot, mirroring the Python bridge
    // `thresholds_to_dict` (the two C++-extras keys min_skill_wr / max_card_abs_delta
    // are intentionally not emitted here).
    ofs << "  \"thresholds\": {"
        << "\"max_first_player_dev\": " << thresholds.max_first_player_dev
        << ", \"abs_max_first_player_dev\": " << thresholds.abs_max_first_player_dev
        << ", \"max_exploitability\": " << thresholds.max_exploitability
        << ", \"max_exploit_increase\": " << thresholds.max_exploit_increase
        << ", \"max_cross_version_exploit\": " << thresholds.max_cross_version_exploit
        << ", \"cross_version_ci_threshold\": " << thresholds.cross_version_ci_threshold
        << ", \"cross_version_topup_ci_floor\": " << thresholds.cross_version_topup_ci_floor
        << ", \"cross_version_topup_target_pairs\": " << thresholds.cross_version_topup_target_pairs
        << ", \"enable_cross_version_topup\": " << (thresholds.enable_cross_version_topup ? "true" : "false")
        << ", \"max_otk_rate\": " << thresholds.max_otk_rate
        << ", \"min_entropy_drop\": " << thresholds.min_entropy_drop
        << "},\n";
    ofs << "  \"gate_passed\": " << (pv.gate_passed ? "true" : "false") << ",\n";
    ofs << "  \"base_loss\": " << pv.base_loss << ",\n";
    ofs << "  \"patched_loss\": " << pv.patched_loss << ",\n";
    ofs << "  \"loss_delta\": " << (pv.patched_loss - pv.base_loss) << ",\n";
    ofs << "  \"cross_version\": {\"br_wr\": " << pv.cross_version_br_wr
        << ", \"base_wr\": " << pv.cross_version_base_wr
        << ", \"causal_delta\": " << pv.cross_version_causal_delta
        << ", \"diff_z\": " << pv.cross_version_diff_z
        << ", \"ci_low\": " << pv.cross_version_ci_low
        << ", \"exploit\": " << pv.cross_version_exploit
        << ", \"games\": " << pv.cross_version_games
        << ", \"top_up_triggered\": " << (pv.cross_version_topup_triggered ? "true" : "false")
        << ", \"top_up_initial_pairs\": " << pv.cross_version_initial_pairs
        << ", \"top_up_added_pairs\": " << pv.cross_version_topup_added_pairs
        << ", \"top_up_final_pairs\": " << pv.cross_version_final_pairs
        << ", \"initial_br_wr\": " << pv.cross_version_initial_br_wr
        << ", \"initial_base_wr\": " << pv.cross_version_initial_base_wr
        << ", \"initial_causal_delta\": " << pv.cross_version_initial_causal_delta
        << ", \"initial_diff_z\": " << pv.cross_version_initial_diff_z
        << ", \"initial_ci_low\": " << pv.cross_version_initial_ci_low
        << ", \"initial_exploit\": " << pv.cross_version_initial_exploit
        << ", \"initial_games\": " << pv.cross_version_initial_games
        << ", \"deck\": "; write_deck_names(pv.cross_version_deck);
    const auto& cw = pv.cross_version_witness;
    ofs << ", \"witness\": {\"seed\": " << cw.seed
        << ", \"seed_str\": \"" << cw.seed << "\""
        << ", \"br_first\": " << (cw.br_first ? "true" : "false")
        << ", \"causal_flip\": " << (cw.causal_flip ? "true" : "false")
        << ", \"br_deck\": "; write_deck_names(cw.br_deck);
    ofs << ", \"meta_deck\": "; write_deck_names(cw.meta_deck);
    ofs << ", \"base_winner\": " << static_cast<int>(cw.base_winner)
        << ", \"base_turns\": " << cw.base_turns
        << ", \"base_replay_log\": [";
    for (std::size_t i = 0; i < cw.base_replay_log.size(); ++i) {
        ofs << "\"" << json_escape(cw.base_replay_log[i]) << "\""
            << (i + 1 < cw.base_replay_log.size() ? "," : "");
    }
    ofs << "], \"patched_winner\": " << static_cast<int>(cw.patched_winner)
        << ", \"patched_turns\": " << cw.patched_turns
        << ", \"patched_replay_log\": [";
    for (std::size_t i = 0; i < cw.patched_replay_log.size(); ++i) {
        ofs << "\"" << json_escape(cw.patched_replay_log[i]) << "\""
            << (i + 1 < cw.patched_replay_log.size() ? "," : "");
    }
    ofs << "]}},\n";
    ofs << "  \"gate_reasons\": [";
    for (std::size_t i = 0; i < pv.gate_reasons.size(); ++i) {
        ofs << "\"" << json_escape(pv.gate_reasons[i]) << "\"" << (i + 1 < pv.gate_reasons.size() ? "," : "");
    }
    ofs << "],\n";
    ofs << "  \"baseline\": "; write_snap(pv.baseline); ofs << ",\n";
    ofs << "  \"patched\": "; write_snap(pv.patched); ofs << ",\n";
    ofs << "  \"modified_cards\": [\n";
    for (std::size_t i = 0; i < pv.modified_cards.size(); ++i) {
        const auto& c = pv.modified_cards[i];
        ofs << "    {\"name\": \"" << json_escape(c.name) << "\""
            << ", \"base_cost\": " << c.base_cost << ", \"patched_cost\": " << c.patched_cost
            << ", \"base_atk\": " << c.base_atk << ", \"patched_atk\": " << c.patched_atk
            << ", \"base_hp\": " << c.base_hp << ", \"patched_hp\": " << c.patched_hp
            << ", \"base_delta\": " << c.base_delta << ", \"base_se\": " << c.base_se
            << ", \"patched_delta\": " << c.patched_delta << ", \"patched_se\": " << c.patched_se
            << "}" << (i + 1 < pv.modified_cards.size() ? "," : "") << "\n";
    }
    ofs << "  ]\n";
    ofs << "}\n";
}

void write_json_report(const std::string& path,
                       const CardDatabase& db,
                       double bench_steps_per_sec,
                       double skill_winrate,
                       uint32_t ablation_games_per_card,
                       const std::vector<MatchTelemetry>& matches,
                       const EvolutionResult& evo,
                       const std::vector<AblationResult>& ablation_results,
                       const std::vector<MetaAblationEntry>& meta_ablation,
                       const CostSweepResult& sweep,
                       const MatchTelemetry& fastest_replay,
                       const RedTeamPsroResult* red_team = nullptr) {
    std::ofstream ofs(path);
    if (!ofs.is_open()) throw std::runtime_error("Cannot open output file: " + path);

    ofs << "{\n";
    ofs << "  \"benchmark_steps_per_sec\": " << bench_steps_per_sec << ",\n";
    ofs << "  \"skill_expression_ismcts_vs_random\": " << skill_winrate << ",\n";
    ofs << "  \"ablation_games_per_card\": " << ablation_games_per_card << ",\n";
    ofs << "  \"turn_mode\": \"" << (db.rules.turn_mode == TurnMode::Alternating ? "alternating" : "standard") << "\",\n";
    ofs << "  \"discard_for_mana\": " << static_cast<int>(db.rules.discard_for_mana) << ",\n";
    ofs << "  \"max_discards_per_turn\": " << static_cast<int>(db.rules.max_discards_per_turn) << ",\n";
    ofs << "  \"max_factions\": " << static_cast<int>(db.rules.max_factions) << ",\n";
    ofs << "  \"max_spell_mana\": " << static_cast<int>(db.rules.max_spell_mana) << ",\n";
    ofs << "  \"evolve_points\": " << static_cast<int>(db.rules.evolve_points) << ",\n";
    ofs << "  \"evolve_unlock_turn\": " << static_cast<int>(db.rules.evolve_unlock_turn) << ",\n";
    ofs << "  \"hero_hp\": " << static_cast<int>(db.rules.hero_hp) << ",\n";
    ofs << "  \"second_player_extra_draw\": " << static_cast<int>(db.rules.second_player_extra_draw) << ",\n";
    ofs << "  \"second_player_bonus_mana\": " << static_cast<int>(db.rules.second_player_bonus_mana) << ",\n";
    ofs << "  \"has_hero_power\": " << (db.rules.hero_power.empty() ? "false" : "true") << ",\n";

    ofs << "  \"cards\": [\n";
    for (std::size_t i = 0; i < db.cards.size(); ++i) {
        const auto& c = db.cards[i];
        const std::string& fname = (c.faction_id < db.faction_names.size()) ? db.faction_names[c.faction_id] : "neutral";
        const auto& ab = ablation_results[i];
        const auto& ma = meta_ablation[i];
        ofs << "    {\"id\": " << c.id
            << ", \"name\": \"" << json_escape(c.name) << "\""
            << ", \"type\": \"" << (c.type == CardType::Minion ? "minion" : "spell") << "\""
            << ", \"faction\": \"" << json_escape(fname) << "\""
            << ", \"cost\": " << static_cast<int>(c.cost)
            << ", \"atk\": " << c.atk
            << ", \"hp\": " << c.hp
            << ", \"evolution_inclusion\": " << evo.card_inclusion_rate[i]
            << ", \"ablation_delta\": " << ab.delta
            << ", \"ablation_se\": " << ab.paired_se
            << ", \"ablation_pairs\": " << ab.pairs
            << ", \"meta_ablation_status\": \"" << json_escape(ma.status) << "\""
            << ", \"meta_ablation_delta\": " << (ma.evaluated ? std::to_string(ma.delta) : "null")
            << ", \"meta_ablation_se\": " << (ma.evaluated ? std::to_string(ma.paired_se) : "null")
            << ", \"meta_ablation_copies\": " << ma.copies_replaced << "}"
            << (i + 1 < db.cards.size() ? "," : "") << "\n";
    }
    ofs << "  ],\n";

    ofs << "  \"top_decks\": [\n";
    for (std::size_t i = 0; i < evo.top_decks.size(); ++i) {
        ofs << "    {\"fitness\": " << evo.top_decks[i].fitness << ", \"cards\": [";
        for (std::size_t j = 0; j < evo.top_decks[i].cards.size(); ++j) {
            ofs << evo.top_decks[i].cards[j] << (j + 1 < evo.top_decks[i].cards.size() ? "," : "");
        }
        ofs << "]}" << (i + 1 < evo.top_decks.size() ? "," : "") << "\n";
    }
    ofs << "  ],\n";

    ofs << "  \"mwu_nash_weights\": [";
    for (std::size_t i = 0; i < evo.nash_weights.size(); ++i) {
        ofs << evo.nash_weights[i] << (i + 1 < evo.nash_weights.size() ? "," : "");
    }
    ofs << "],\n";

    ofs << "  \"payoff_matrix\": [\n";
    for (std::size_t i = 0; i < evo.payoff_matrix.size(); ++i) {
        ofs << "    [";
        for (std::size_t j = 0; j < evo.payoff_matrix[i].size(); ++j) {
            ofs << evo.payoff_matrix[i][j] << (j + 1 < evo.payoff_matrix[i].size() ? "," : "");
        }
        ofs << "]" << (i + 1 < evo.payoff_matrix.size() ? "," : "") << "\n";
    }
    ofs << "  ],\n";

    // v2.3: 2D MAP-Elites 生态档案库
    ofs << "  \"map_elites\": {\"axis0_name\": \"" << json_escape(evo.map_elites.axis0_name) << "\""
        << ", \"axis1_name\": \"" << json_escape(evo.map_elites.axis1_name) << "\""
        << ", \"coverage\": " << evo.map_elites.coverage
        << ", \"qd_score\": " << evo.map_elites.qd_score
        << ", \"axis0_labels\": [";
    for (std::size_t i = 0; i < evo.map_elites.axis0_labels.size(); ++i) {
        ofs << "\"" << json_escape(evo.map_elites.axis0_labels[i]) << "\""
            << (i + 1 < evo.map_elites.axis0_labels.size() ? "," : "");
    }
    ofs << "], \"axis1_labels\": [";
    for (std::size_t i = 0; i < evo.map_elites.axis1_labels.size(); ++i) {
        ofs << "\"" << json_escape(evo.map_elites.axis1_labels[i]) << "\""
            << (i + 1 < evo.map_elites.axis1_labels.size() ? "," : "");
    }
    ofs << "], \"cells\": [";
    for (std::size_t i = 0; i < evo.map_elites.cells.size(); ++i) {
        const auto& cell = evo.map_elites.cells[i];
        ofs << "{\"row\": " << cell.row << ", \"col\": " << cell.col
            << ", \"occupied\": " << (cell.occupied ? "true" : "false")
            << ", \"fitness\": " << cell.fitness
            << ", \"avg_cost\": " << cell.avg_cost
            << ", \"spell_ratio\": " << cell.spell_ratio << "}"
            << (i + 1 < evo.map_elites.cells.size() ? "," : "");
    }
    ofs << "]},\n";

    if (red_team && !red_team->rounds.empty()) {
        ofs << "  \"red_team_psro\": {\"meta_solver\": \"" << json_escape(red_team->meta_solver) << "\""
            << ", \"status\": \"" << json_escape(red_team->status) << "\""
            << ", \"rounds\": [";
        for (std::size_t i = 0; i < red_team->rounds.size(); ++i) {
            const auto& rr = red_team->rounds[i];
            ofs << "{\"round\": " << rr.round_idx
                << ", \"meta_size\": " << rr.meta_size
                << ", \"meta_entropy\": " << rr.meta_entropy
                << ", \"br_search_wr\": " << rr.br_search_wr
                << ", \"br_holdout_wr\": " << rr.br_holdout_wr
                << ", \"br_ci_low\": " << rr.br_ci_low
                << ", \"br_ci_high\": " << rr.br_ci_high
                << ", \"empirical_exploitability\": " << rr.exploitability
                << ", \"exploitability\": " << rr.exploitability
                << ", \"holdout_games\": " << rr.holdout_games
                << ", \"red_pop_size\": " << rr.red_pop_size
                << ", \"red_generations\": " << rr.red_generations
                << ", \"holdout_ismcts_iters\": " << rr.holdout_ismcts_iters
                << ", \"added_to_meta\": " << (rr.added_to_meta ? "true" : "false")
                << ", \"witness_seed\": " << rr.witness_seed
                << ", \"witness_br_first\": " << (rr.witness_br_first ? "true" : "false")
                << ", \"witness_turns\": " << rr.witness_turns
                << ", \"witness_replay_log\": [";
            for (std::size_t j = 0; j < rr.witness_replay_log.size(); ++j) {
                ofs << "\"" << json_escape(rr.witness_replay_log[j]) << "\""
                    << (j + 1 < rr.witness_replay_log.size() ? "," : "");
            }
            ofs << "], \"br_deck\": [";
            for (std::size_t j = 0; j < rr.br_deck.size(); ++j) {
                ofs << rr.br_deck[j] << (j + 1 < rr.br_deck.size() ? "," : "");
            }
            ofs << "]}" << (i + 1 < red_team->rounds.size() ? "," : "");
        }
        ofs << "], \"final_meta_weights\": [";
        for (std::size_t i = 0; i < red_team->final_meta_weights.size(); ++i) {
            ofs << red_team->final_meta_weights[i] << (i + 1 < red_team->final_meta_weights.size() ? "," : "");
        }
        ofs << "], \"final_payoff_matrix\": [";
        for (std::size_t i = 0; i < red_team->final_payoff_matrix.size(); ++i) {
            ofs << "[";
            for (std::size_t j = 0; j < red_team->final_payoff_matrix[i].size(); ++j) {
                ofs << red_team->final_payoff_matrix[i][j] << (j + 1 < red_team->final_payoff_matrix[i].size() ? "," : "");
            }
            ofs << "]" << (i + 1 < red_team->final_payoff_matrix.size() ? "," : "");
        }
        ofs << "], \"final_meta_decks\": [";
        for (std::size_t i = 0; i < red_team->final_meta_decks.size(); ++i) {
            ofs << "{\"fitness\": " << red_team->final_meta_decks[i].fitness << ", \"cards\": [";
            for (std::size_t j = 0; j < red_team->final_meta_decks[i].cards.size(); ++j) {
                ofs << red_team->final_meta_decks[i].cards[j] << (j + 1 < red_team->final_meta_decks[i].cards.size() ? "," : "");
            }
            ofs << "]}" << (i + 1 < red_team->final_meta_decks.size() ? "," : "");
        }
        ofs << "]},\n";
    }

    ofs << "  \"cost_sweep\": {\"card_id\": " << sweep.card_id
        << ", \"card_name\": \"" << json_escape(sweep.card_name) << "\""
        << ", \"axis\": \"" << json_escape(sweep.axis_name) << "\""
        << ", \"original_value\": " << sweep.original_value
        << ", \"original_cost\": " << static_cast<int>(sweep.original_cost)
        << ", \"points\": [";
    for (std::size_t i = 0; i < sweep.points.size(); ++i) {
        ofs << "{\"value\": " << sweep.points[i].value
            << ", \"cost\": " << static_cast<int>(sweep.points[i].cost)
            << ", \"ablation_delta\": " << sweep.points[i].ablation_delta
            << ", \"se\": " << sweep.points[i].paired_se << "}"
            << (i + 1 < sweep.points.size() ? "," : "");
    }
    ofs << "]},\n";

    ofs << "  \"fastest_replay\": {\"seed\": " << fastest_replay.seed
        << ", \"winner\": " << static_cast<int>(fastest_replay.winner)
        << ", \"turns\": " << fastest_replay.total_turns << ", \"log\": [";
    for (std::size_t i = 0; i < fastest_replay.replay_log.size(); ++i) {
        ofs << "\"" << json_escape(fastest_replay.replay_log[i]) << "\""
            << (i + 1 < fastest_replay.replay_log.size() ? "," : "");
    }
    ofs << "]},\n";

    ofs << "  \"matches\": [\n";
    for (std::size_t i = 0; i < matches.size(); ++i) {
        const auto& m = matches[i];
        ofs << "    {\"seed\": " << m.seed
            << ", \"winner\": " << static_cast<int>(m.winner)
            << ", \"turns\": " << m.total_turns
            << ", \"infinite_loop\": " << (m.infinite_loop ? "true" : "false")
            << ", \"p0_drawn\": [";
        for (std::size_t j = 0; j < m.drawn_cards[0].size(); ++j)
            ofs << m.drawn_cards[0][j] << (j + 1 < m.drawn_cards[0].size() ? "," : "");
        ofs << "], \"p1_drawn\": [";
        for (std::size_t j = 0; j < m.drawn_cards[1].size(); ++j)
            ofs << m.drawn_cards[1][j] << (j + 1 < m.drawn_cards[1].size() ? "," : "");
        ofs << "], \"p0_played\": [";
        for (std::size_t j = 0; j < m.played_cards[0].size(); ++j)
            ofs << m.played_cards[0][j] << (j + 1 < m.played_cards[0].size() ? "," : "");
        ofs << "], \"p1_played\": [";
        for (std::size_t j = 0; j < m.played_cards[1].size(); ++j)
            ofs << m.played_cards[1][j] << (j + 1 < m.played_cards[1].size() ? "," : "");
        ofs << "]}" << (i + 1 < matches.size() ? "," : "") << "\n";
    }
    ofs << "  ]\n";
    ofs << "}\n";
}

void parse_rule_sweep_spec(const std::string& spec, std::string& param_name, std::vector<int>& values) {
    auto colon = spec.find(':');
    if (colon == std::string::npos || colon == 0 || colon + 1 >= spec.size()) {
        throw std::runtime_error("Invalid --sweep-rule format (expected param:v1,v2,...): " + spec);
    }
    param_name = spec.substr(0, colon);
    std::string vals_str = spec.substr(colon + 1);
    std::stringstream ss(vals_str);
    std::string tok;
    values.clear();
    while (std::getline(ss, tok, ',')) {
        if (tok.empty()) continue;
        values.push_back(std::stoi(tok));
    }
    if (values.empty()) {
        throw std::runtime_error("No values provided in --sweep-rule: " + spec);
    }
}

} // namespace

int main(int argc, char** argv) {
    std::string engine_type = "ccg";
    std::string rules_path = "rules/core_duel.card";
    std::string out_path = "report_data.json";
    std::string sweep_card_name;
    std::string sweep_axis_str = "cost";
    std::string sweep_rule_spec;
    uint32_t num_games = 600;
    uint32_t ismcts_iters = 80;
    uint32_t deck_size = 20;
    uint32_t num_threads = std::max<uint32_t>(1, std::thread::hardware_concurrency());
    uint32_t board_size = 9;
    bool gomoku_renju = false;
    uint32_t gomoku_swap = 0;
    bool run_red_team = false;
    bool disable_red_team_patch = false;
    uint32_t psro_rounds = 2;
    std::string meta_solver = "mwu";
    std::string verify_patch_path;
    std::string baseline_cache_path;
    std::string weights_path;
    std::string export_heuristic_csv_path;
    std::string compare_weights_path;
    bool benchmark_mcts = false;
    bool ablate_mcts = false;
    uint64_t cli_seed = 202624ULL;
    bool has_cli_seed = false;

    try {
        for (int i = 1; i < argc; ++i) {
            std::string arg = argv[i];
            auto require_val = [&](const std::string& flag) -> std::string {
                if (i + 1 >= argc) throw std::runtime_error("Missing value for argument: " + flag);
                return argv[++i];
            };
            if (arg == "--engine") engine_type = require_val(arg);
            else if (arg == "--rules") rules_path = require_val(arg);
            else if (arg == "--out") out_path = require_val(arg);
            else if (arg == "--games") num_games = static_cast<uint32_t>(std::stoul(require_val(arg)));
            else if (arg == "--iterations") ismcts_iters = static_cast<uint32_t>(std::stoul(require_val(arg)));
            else if (arg == "--deck-size") deck_size = static_cast<uint32_t>(std::stoul(require_val(arg)));
            else if (arg == "--threads") num_threads = static_cast<uint32_t>(std::stoul(require_val(arg)));
            else if (arg == "--board-size") board_size = static_cast<uint32_t>(std::stoul(require_val(arg)));
            else if (arg == "--gomoku-renju") gomoku_renju = true;
            else if (arg == "--gomoku-swap") gomoku_swap = static_cast<uint32_t>(std::stoul(require_val(arg)));
            else if (arg == "--sweep-card") sweep_card_name = require_val(arg);
            else if (arg == "--sweep-axis") sweep_axis_str = require_val(arg);
            else if (arg == "--sweep-rule") sweep_rule_spec = require_val(arg);
            else if (arg == "--red-team") run_red_team = true;
            else if (arg == "--no-red-team") disable_red_team_patch = true;
            else if (arg == "--psro-rounds") { run_red_team = true; psro_rounds = static_cast<uint32_t>(std::stoul(require_val(arg))); }
            else if (arg == "--meta-solver") meta_solver = require_val(arg);
            else if (arg == "--verify-patch") verify_patch_path = require_val(arg);
            else if (arg == "--baseline-cache") baseline_cache_path = require_val(arg);
            else if (arg == "--weights") weights_path = require_val(arg);
            else if (arg == "--export-heuristic-data") export_heuristic_csv_path = require_val(arg);
            else if (arg == "--compare-weights") compare_weights_path = require_val(arg);
            else if (arg == "--benchmark-mcts") benchmark_mcts = true;
            else if (arg == "--ablate-mcts") ablate_mcts = true;
            else if (arg == "--seed") { cli_seed = std::stoull(require_val(arg)); has_cli_seed = true; }
            else throw std::runtime_error("Unknown CLI argument: " + arg);
        }

        if (num_games == 0) throw std::runtime_error("--games must be >= 1");
        if (ismcts_iters == 0) throw std::runtime_error("--iterations must be >= 1");
        if (deck_size == 0) throw std::runtime_error("--deck-size must be >= 1");
        num_threads = std::max<uint32_t>(1, num_threads);

        // 双引擎路由：原生五子棋 2D 棋盘引擎（验证通用 TwoPlayerGame 底座）
        if (engine_type == "gomoku") {
            verideck::engines::GomokuRules gr;
            gr.board_size = static_cast<uint8_t>(std::clamp<uint32_t>(board_size, 5, 19));
            gr.forbid_overline = gomoku_renju;
            gr.forbid_double_three = gomoku_renju;
            gr.forbid_double_four = gomoku_renju;
            gr.swap_rule = static_cast<uint8_t>(std::min<uint32_t>(gomoku_swap, 2));

            if (!sweep_rule_spec.empty()) {
                std::string param_name;
                std::vector<int> values;
                parse_rule_sweep_spec(sweep_rule_spec, param_name, values);
                auto t0 = std::chrono::steady_clock::now();
                uint32_t skill_games = std::min<uint32_t>(40, std::max<uint32_t>(16, num_games / 3));
                RuleSweepResult rs = verideck::engines::run_gomoku_rule_sweep(
                    gr, param_name, values, num_games, skill_games, ismcts_iters, num_threads, 202601ULL);
                auto t1 = std::chrono::steady_clock::now();
                std::cout << "[Gomoku Rule Sweep] Param=" << rs.param_name << " (orig=" << rs.original_value
                          << "), games/level=" << rs.games_per_value << ", done in "
                          << std::fixed << std::setprecision(2)
                          << std::chrono::duration<double>(t1 - t0).count() << "s\n";
                for (const auto& pt : rs.points) {
                    std::cout << "  val=" << pt.value
                              << " | P0_WR=" << std::setprecision(1) << (pt.first_player_wr * 100.0) << "%"
                              << " (95% CI [" << (pt.ci_low * 100.0) << "%, " << (pt.ci_high * 100.0) << "%])"
                              << " | AvgMoves=" << pt.avg_turns
                              << " | Draw=" << (pt.draw_rate * 100.0) << "%"
                              << " | Skill=" << (pt.skill_wr * 100.0) << "%\n";
                }
                write_rule_sweep_json(out_path, "gomoku", rs);
                std::cout << "[Output] Gomoku rule sweep report written to " << out_path << "\n";
                return 0;
            }

            verideck::engines::GomokuEngine geng(gr);
            uint32_t skill_games = std::min<uint32_t>(40, std::max<uint32_t>(16, num_games / 3));
            auto t0 = std::chrono::steady_clock::now();
            auto ev = verideck::core::run_generic_eval(geng, num_games, skill_games, ismcts_iters, num_threads, 202601ULL, true);
            auto t1 = std::chrono::steady_clock::now();
            std::cout << "[Gomoku] Board=" << static_cast<int>(gr.board_size) << "x" << static_cast<int>(gr.board_size)
                      << " renju=" << (gr.forbid_double_three ? "on" : "off")
                      << " swap=" << static_cast<int>(gr.swap_rule)
                      << " | Speed=" << std::fixed << std::setprecision(0) << ev.steps_per_sec << " moves/sec\n";
            std::cout << "[Self-Play] " << num_games << " MCTS matches in " << std::setprecision(2)
                      << std::chrono::duration<double>(t1 - t0).count() << "s | P0_WR=" << std::setprecision(1)
                      << (ev.first_player_wr * 100.0) << "% (95% CI [" << (ev.ci_low * 100.0) << "%, "
                      << (ev.ci_high * 100.0) << "%]) | AvgMoves=" << ev.avg_turns
                      << " | Draw=" << (ev.draw_rate * 100.0) << "% | Skill=" << (ev.skill_wr * 100.0) << "%\n";

            // 以 verideck.telemetry.v1 标准外部遥测格式导出，直接复用 analyze_report.py
            std::ofstream ofs(out_path);
            if (!ofs.is_open()) throw std::runtime_error("Cannot open output file: " + out_path);
            ofs << "{\n";
            ofs << "  \"protocol_version\": \"verideck.telemetry.v1\",\n";
            ofs << "  \"game_meta\": {\"name\": \"Gomoku (" << static_cast<int>(gr.board_size) << "x"
                << static_cast<int>(gr.board_size) << ")\", \"genre\": \"board\", \"analysis_mode\": \"symmetry\", \"players_per_match\": 2, "
                << "\"benchmark_steps_per_sec\": " << ev.steps_per_sec
                << ", \"skill_expression\": " << ev.skill_wr << "},\n";
            ofs << "  \"entities\": [{\"id\": \"seat_0\", \"name\": \"First Player (Seat 0)\", \"role\": \"first\"}, "
                << "{\"id\": \"seat_1\", \"name\": \"Second Player (Seat 1)\", \"role\": \"second\"}],\n";
            ofs << "  \"matches\": [\n";
            for (uint32_t i = 0; i < ev.games; ++i) {
                ofs << "    {\"match_id\": " << i
                    << ", \"p0_entity\": \"seat_0\", \"p1_entity\": \"seat_1\""
                    << ", \"winner\": " << static_cast<int>(ev.match_winners[i])
                    << ", \"duration\": " << ev.match_turns[i] << "}"
                    << (i + 1 < ev.games ? "," : "") << "\n";
            }
            ofs << "  ]\n}\n";
            std::cout << "[Output] Gomoku telemetry written to " << out_path << "\n";
            return 0;
        }
        if (engine_type != "ccg") {
            throw std::runtime_error("Invalid --engine (expected ccg|gomoku): " + engine_type);
        }

        SweepAxis sweep_axis = SweepAxis::Cost;
        if (sweep_axis_str == "cost") sweep_axis = SweepAxis::Cost;
        else if (sweep_axis_str == "atk") sweep_axis = SweepAxis::Atk;
        else if (sweep_axis_str == "hp") sweep_axis = SweepAxis::Hp;
        else throw std::runtime_error("Invalid --sweep-axis (expected cost|atk|hp): " + sweep_axis_str);

        CardDatabase db = DslParser::parse_file(rules_path);
        HeuristicWeights active_weights;
        if (!weights_path.empty()) {
            active_weights = load_heuristic_weights_file(weights_path);
        }

        // v2.5: --export-heuristic-data 离线自博弈 12 维特征采样器（供 distill_heuristic.py 训练跨规则权重）
        if (!export_heuristic_csv_path.empty()) {
            GameEngine sampler_engine(db, active_weights);
            struct SampleRow {
                uint32_t match_id;
                uint16_t turn;
                std::array<double, NUM_HEURISTIC_FEATURES> feat;
                int label;
            };
            std::vector<std::vector<SampleRow>> per_match(num_games);
            std::atomic<uint32_t> next_m{0};
            auto t0 = std::chrono::steady_clock::now();
            std::vector<std::thread> pool;
            for (uint32_t t = 0; t < num_threads; ++t) {
                pool.emplace_back([&]() {
                    ISMCTSAgent ai0({ismcts_iters, 1.414, 30});
                    ISMCTSAgent ai1({ismcts_iters, 1.414, 30});
                    while (true) {
                        uint32_t m = next_m.fetch_add(1);
                        if (m >= num_games) break;
                        Rng deck_rng(cli_seed ^ (0x9E3779B97F4A7C15ULL * (m + 1ULL)));
                        auto d0 = build_legal_random_deck(db, deck_size, 2, deck_rng);
                        auto d1 = build_legal_random_deck(db, deck_size, 2, deck_rng);
                        uint64_t mseed = cli_seed + 100000ULL + m * 17ULL;
                        GameState st = sampler_engine.init_match(d0, d1, mseed);
                        Rng ai_rng(mseed ^ 0xA5A5A5A5A5A5A5A5ULL);
                        struct PendingObs {
                            uint16_t turn;
                            uint8_t player;
                            std::array<double, NUM_HEURISTIC_FEATURES> feat;
                        };
                        std::vector<PendingObs> obs;
                        uint32_t step = 0;
                        while (!st.game_over && step < 400) {
                            if (step % 2 == 0) {
                                obs.push_back({st.turn_number, st.current_player,
                                               sampler_engine.extract_heuristic_features(st, st.current_player)});
                            }
                            Agent& cur = (st.current_player == 0) ? ai0 : ai1;
                            Action act = cur.choose_action(sampler_engine, st, ai_rng);
                            sampler_engine.apply_action(st, act);
                            step++;
                        }
                        if (st.game_over && (st.winner == 0 || st.winner == 1)) {
                            auto& dst = per_match[m];
                            dst.reserve(obs.size());
                            for (const auto& o : obs) {
                                dst.push_back({m, o.turn, o.feat, (st.winner == o.player) ? 1 : 0});
                            }
                        }
                    }
                });
            }
            for (auto& th : pool) th.join();
            std::ofstream ofs(export_heuristic_csv_path);
            if (!ofs.is_open()) throw std::runtime_error("Cannot open heuristic CSV output: " + export_heuristic_csv_path);
            ofs << "match_id,turn,f0,f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,label\n";
            std::size_t total_rows = 0;
            ofs << std::fixed << std::setprecision(5);
            for (uint32_t m = 0; m < num_games; ++m) {
                for (const auto& r : per_match[m]) {
                    ofs << r.match_id << "," << r.turn;
                    for (std::size_t k = 0; k < NUM_HEURISTIC_FEATURES; ++k) ofs << "," << r.feat[k];
                    ofs << "," << r.label << "\n";
                    total_rows++;
                }
            }
            auto t1 = std::chrono::steady_clock::now();
            std::cout << "[Heuristic Export] " << num_games << " matches -> " << total_rows
                      << " samples written to " << export_heuristic_csv_path << " ("
                      << std::fixed << std::setprecision(2)
                      << std::chrono::duration<double>(t1 - t0).count() << "s)\n";
            return 0;
        }

        // v2.5.1: --compare-weights 冻结权重配对 CRN 镜像 A/B 验收（配对净胜差 d_p in {-0.5, 0, +0.5} + Paired SE/z）
        if (!compare_weights_path.empty()) {
            HeuristicWeights cand_w = load_heuristic_weights_file(compare_weights_path);
            GameEngine base_engine(db, active_weights);
            GameEngine cand_engine(db, cand_w);
            uint32_t pairs = std::max<uint32_t>(10, num_games / 2);
            std::atomic<uint32_t> next_pair{0};
            std::vector<double> pair_diffs(pairs, 0.0);
            std::atomic<int> cand_half_pts{0};
            std::atomic<int> cand_wins{0};
            std::atomic<int> base_wins{0};
            std::atomic<int> draws{0};
            auto t0 = std::chrono::steady_clock::now();
            std::vector<std::thread> pool;
            for (uint32_t t = 0; t < num_threads; ++t) {
                pool.emplace_back([&]() {
                    ISMCTSAgent ai_cand({ismcts_iters, 1.414, 30});
                    ISMCTSAgent ai_base({ismcts_iters, 1.414, 30});
                    while (true) {
                        uint32_t pid = next_pair.fetch_add(1);
                        if (pid >= pairs) break;
                        Rng deck_rng(cli_seed ^ (0x517CC1B727220A95ULL * (pid + 1ULL)));
                        auto d0 = build_legal_random_deck(db, deck_size, 2, deck_rng);
                        auto d1 = build_legal_random_deck(db, deck_size, 2, deck_rng);
                        uint64_t mseed = cli_seed + 300000ULL + pid * 31ULL;
                        double pair_cand_pts = 0.0;
                        for (int swap = 0; swap < 2; ++swap) {
                            // swap==0: cand=P0, base=P1; swap==1: base=P0, cand=P1 (CRN 同牌序换位镜像)
                            GameState st = base_engine.init_match(d0, d1, mseed);
                            Rng ai_rng(mseed ^ 0xC3C3C3C3C3C3C3C3ULL);
                            uint32_t step = 0;
                            while (!st.game_over && step < 400) {
                                bool cur_is_cand = (swap == 0) ? (st.current_player == 0) : (st.current_player == 1);
                                Action act = cur_is_cand
                                    ? ai_cand.choose_action(cand_engine, st, ai_rng)
                                    : ai_base.choose_action(base_engine, st, ai_rng);
                                base_engine.apply_action(st, act);
                                step++;
                            }
                            int cand_side = (swap == 0) ? 0 : 1;
                            if (st.winner == cand_side) {
                                cand_half_pts.fetch_add(2);
                                cand_wins.fetch_add(1);
                                pair_cand_pts += 1.0;
                            } else if (st.winner == -1) {
                                cand_half_pts.fetch_add(1);
                                draws.fetch_add(1);
                                pair_cand_pts += 0.5;
                            } else {
                                base_wins.fetch_add(1);
                            }
                        }
                        // 单对镜像的净胜率差 d_p = (pair_cand_pts / 2) - 0.5 in [-0.5, +0.5]
                        pair_diffs[pid] = (pair_cand_pts * 0.5) - 0.5;
                    }
                });
            }
            for (auto& th : pool) th.join();
            auto t1 = std::chrono::steady_clock::now();
            uint32_t total_g = pairs * 2;
            double mean_d = 0.0;
            for (double d : pair_diffs) mean_d += d;
            mean_d /= static_cast<double>(pairs);
            double var_d = 0.0;
            if (pairs > 1) {
                for (double d : pair_diffs) var_d += (d - mean_d) * (d - mean_d);
                var_d /= static_cast<double>(pairs - 1);
            }
            double paired_se = std::sqrt(var_d / static_cast<double>(pairs));
            double paired_z = (paired_se > 1e-12) ? (mean_d / paired_se) : 0.0;
            double wr = 0.5 + mean_d;
            double ci_lo = std::clamp(wr - 1.96 * paired_se, 0.0, 1.0);
            double ci_hi = std::clamp(wr + 1.96 * paired_se, 0.0, 1.0);
            std::string verdict = "TIE_NO_GAIN";
            bool pass = true;
            if (paired_z >= 1.645 && mean_d > 0.0) {
                verdict = "PASS_SIGNIFICANT";
                pass = true;
            } else if (wr < 0.50) {
                verdict = "REGRESSION";
                pass = false;
            }
            std::cout << "[Compare Weights] " << compare_weights_path << " vs baseline ("
                      << total_g << " CRN mirror games / " << pairs << " pairs, iters=" << ismcts_iters << ", "
                      << std::fixed << std::setprecision(2)
                      << std::chrono::duration<double>(t1 - t0).count() << "s)\n";
            std::cout << "  Candidate WR: " << std::setprecision(1) << (wr * 100.0) << "% (Paired 95% CI ["
                      << (ci_lo * 100.0) << "%, " << (ci_hi * 100.0) << "%], SE="
                      << std::setprecision(2) << (paired_se * 100.0) << "%, z=" << paired_z
                      << ") | W/D/L=" << cand_wins.load() << "/" << draws.load() << "/" << base_wins.load() << "\n";
            std::cout << "  A/B GATE    : " << verdict << (pass ? " (exit 0)" : " (exit 2)") << "\n";
            return pass ? 0 : 2;
        }

        // v2.6: --benchmark-mcts 同回合子树复用加速 + 棋力零退化配对 CRN A/B 基准
        if (benchmark_mcts) {
            GameEngine engine(db, active_weights);
            uint32_t bench_games = std::max<uint32_t>(10, num_games);
            auto run_selfplay_bench = [&](bool reuse_flag, uint64_t& out_searches, uint64_t& out_hits, uint64_t& out_reused_visits) -> double {
                std::atomic<uint32_t> next_g{0};
                std::atomic<uint64_t> tot_s{0}, tot_h{0}, tot_rv{0};
                auto t0 = std::chrono::steady_clock::now();
                std::vector<std::thread> pool;
                for (uint32_t t = 0; t < num_threads; ++t) {
                    pool.emplace_back([&]() {
                        ISMCTSConfig cfg;
                        cfg.iterations = ismcts_iters;
                        cfg.exploration_c = 1.414;
                        cfg.max_rollout_steps = 30;
                        cfg.reuse_subtree = reuse_flag;
                        ISMCTSAgent ai0(cfg);
                        ISMCTSAgent ai1(cfg);
                        while (true) {
                            uint32_t gid = next_g.fetch_add(1);
                            if (gid >= bench_games) break;
                            Rng drng(cli_seed ^ (0x517CC1B727220A95ULL * (gid + 1ULL)));
                            auto d0 = build_legal_random_deck(db, deck_size, 2, drng);
                            auto d1 = build_legal_random_deck(db, deck_size, 2, drng);
                            uint64_t mseed = cli_seed + 600000ULL + gid * 17ULL;
                            GameState st = engine.init_match(d0, d1, mseed);
                            Rng ai_rng(mseed ^ 0xA5A5A5A5A5A5A5A5ULL);
                            uint32_t step = 0;
                            while (!st.game_over && step < 400) {
                                Action act = (st.current_player == 0)
                                    ? ai0.choose_action(engine, st, ai_rng)
                                    : ai1.choose_action(engine, st, ai_rng);
                                engine.apply_action(st, act);
                                step++;
                            }
                        }
                        tot_s.fetch_add(ai0.total_searches() + ai1.total_searches());
                        tot_h.fetch_add(ai0.subtree_hits() + ai1.subtree_hits());
                        tot_rv.fetch_add(ai0.subtree_reused_visits() + ai1.subtree_reused_visits());
                    });
                }
                for (auto& th : pool) th.join();
                auto t1 = std::chrono::steady_clock::now();
                out_searches = tot_s.load();
                out_hits = tot_h.load();
                out_reused_visits = tot_rv.load();
                return std::chrono::duration<double>(t1 - t0).count();
            };

            uint64_t off_s = 0, off_h = 0, off_rv = 0;
            uint64_t on_s = 0, on_h = 0, on_rv = 0;
            double off_sec = run_selfplay_bench(false, off_s, off_h, off_rv);
            double on_sec = run_selfplay_bench(true, on_s, on_h, on_rv);
            double speedup = (on_sec > 1e-9) ? (off_sec / on_sec) : 1.0;
            double gps_off = (off_sec > 1e-9) ? (static_cast<double>(bench_games) / off_sec) : 0.0;
            double gps_on = (on_sec > 1e-9) ? (static_cast<double>(bench_games) / on_sec) : 0.0;
            double hit_rate = (on_s > 0) ? (static_cast<double>(on_h) / static_cast<double>(on_s)) : 0.0;
            double avg_rv = (on_h > 0) ? (static_cast<double>(on_rv) / static_cast<double>(on_h)) : 0.0;

            uint32_t pairs = std::max<uint32_t>(10, bench_games / 2);
            std::atomic<uint32_t> next_pair{0};
            std::vector<double> pair_diffs(pairs, 0.0);
            std::atomic<int> on_wins{0}, off_wins{0}, draws{0};
            std::vector<std::thread> ab_pool;
            for (uint32_t t = 0; t < num_threads; ++t) {
                ab_pool.emplace_back([&]() {
                    ISMCTSConfig cfg_on;
                    cfg_on.iterations = ismcts_iters;
                    cfg_on.exploration_c = 1.414;
                    cfg_on.max_rollout_steps = 30;
                    cfg_on.reuse_subtree = true;
                    ISMCTSConfig cfg_off = cfg_on;
                    cfg_off.reuse_subtree = false;
                    ISMCTSAgent ai_on(cfg_on);
                    ISMCTSAgent ai_off(cfg_off);
                    while (true) {
                        uint32_t pid = next_pair.fetch_add(1);
                        if (pid >= pairs) break;
                        Rng drng(cli_seed ^ (0x9E3779B97F4A7C15ULL * (pid + 1ULL)));
                        auto d0 = build_legal_random_deck(db, deck_size, 2, drng);
                        auto d1 = build_legal_random_deck(db, deck_size, 2, drng);
                        uint64_t mseed = cli_seed + 700000ULL + pid * 37ULL;
                        double pair_on_pts = 0.0;
                        for (int swap = 0; swap < 2; ++swap) {
                            GameState st = engine.init_match(d0, d1, mseed);
                            Rng ai_rng(mseed ^ 0x5A5A5A5A5A5A5A5AULL);
                            uint32_t step = 0;
                            while (!st.game_over && step < 400) {
                                bool cur_is_on = (swap == 0) ? (st.current_player == 0) : (st.current_player == 1);
                                Action act = cur_is_on
                                    ? ai_on.choose_action(engine, st, ai_rng)
                                    : ai_off.choose_action(engine, st, ai_rng);
                                engine.apply_action(st, act);
                                step++;
                            }
                            int on_side = (swap == 0) ? 0 : 1;
                            if (st.winner == on_side) { on_wins.fetch_add(1); pair_on_pts += 1.0; }
                            else if (st.winner == -1) { draws.fetch_add(1); pair_on_pts += 0.5; }
                            else { off_wins.fetch_add(1); }
                        }
                        pair_diffs[pid] = (pair_on_pts * 0.5) - 0.5;
                    }
                });
            }
            for (auto& th : ab_pool) th.join();

            double mean_d = 0.0;
            for (double d : pair_diffs) mean_d += d;
            mean_d /= static_cast<double>(pairs);
            double var_d = 0.0;
            if (pairs > 1) {
                for (double d : pair_diffs) var_d += (d - mean_d) * (d - mean_d);
                var_d /= static_cast<double>(pairs - 1);
            }
            double paired_se = std::sqrt(var_d / static_cast<double>(pairs));
            double wr_on = 0.5 + mean_d;
            double ci_lo = std::clamp(wr_on - 1.96 * paired_se, 0.0, 1.0);
            double ci_hi = std::clamp(wr_on + 1.96 * paired_se, 0.0, 1.0);

            std::cout << "[MCTS Benchmark] rules=" << rules_path << " | games=" << bench_games
                      << " | iters=" << ismcts_iters << " | threads=" << num_threads << "\n";
            std::cout << "  Subtree Reuse OFF: " << std::fixed << std::setprecision(3) << off_sec
                      << "s (" << std::setprecision(1) << gps_off << " games/s)\n";
            std::cout << "  Subtree Reuse ON : " << std::setprecision(3) << on_sec
                      << "s (" << std::setprecision(1) << gps_on << " games/s) | Speedup="
                      << std::setprecision(2) << speedup << "x\n";
            std::cout << "  Subtree Stats    : hits=" << on_h << "/" << on_s
                      << " (" << std::setprecision(1) << (hit_rate * 100.0) << "%), avg_reused_visits="
                      << std::setprecision(1) << avg_rv << "\n";
            std::cout << "  Strength A/B (ON vs OFF): WR=" << std::setprecision(1) << (wr_on * 100.0)
                      << "% (Paired 95% CI [" << (ci_lo * 100.0) << "%, " << (ci_hi * 100.0)
                      << "%], SE=" << std::setprecision(2) << (paired_se * 100.0)
                      << "%) | W/D/L=" << on_wins.load() << "/" << draws.load() << "/" << off_wins.load() << "\n";

            if (!out_path.empty()) {
                std::ofstream ofs(out_path);
                if (ofs.is_open()) {
                    ofs << "{\n";
                    ofs << "  \"mode\": \"benchmark_mcts\",\n";
                    ofs << "  \"rules\": \"" << json_escape(rules_path) << "\",\n";
                    ofs << "  \"games\": " << bench_games << ",\n";
                    ofs << "  \"iterations\": " << ismcts_iters << ",\n";
                    ofs << "  \"threads\": " << num_threads << ",\n";
                    ofs << "  \"off_sec\": " << off_sec << ",\n";
                    ofs << "  \"on_sec\": " << on_sec << ",\n";
                    ofs << "  \"games_per_sec_off\": " << gps_off << ",\n";
                    ofs << "  \"games_per_sec_on\": " << gps_on << ",\n";
                    ofs << "  \"speedup\": " << speedup << ",\n";
                    ofs << "  \"total_searches\": " << on_s << ",\n";
                    ofs << "  \"subtree_hits\": " << on_h << ",\n";
                    ofs << "  \"subtree_hit_rate\": " << hit_rate << ",\n";
                    ofs << "  \"avg_reused_visits\": " << avg_rv << ",\n";
                    ofs << "  \"ab_pairs\": " << pairs << ",\n";
                    ofs << "  \"ab_wr_on\": " << wr_on << ",\n";
                    ofs << "  \"ab_ci_low\": " << ci_lo << ",\n";
                    ofs << "  \"ab_ci_high\": " << ci_hi << ",\n";
                    ofs << "  \"ab_paired_se\": " << paired_se << ",\n";
                    ofs << "  \"ab_wins_on\": " << on_wins.load() << ",\n";
                    ofs << "  \"ab_draws\": " << draws.load() << ",\n";
                    ofs << "  \"ab_wins_off\": " << off_wins.load() << "\n";
                    ofs << "}\n";
                }
            }
            return 0;
        }

        // v3.0: --ablate-mcts 论文级 ISMCTS 四大组件配对 CRN 消融实验模式
        if (ablate_mcts) {
            GameEngine engine(db, active_weights);
            uint32_t pairs = std::max<uint32_t>(10, num_games / 2);

            struct AblationVariant {
                std::string name;
                bool use_tactical;
                bool use_rave;
                bool use_belief;
                bool reuse_subtree;
            };
            std::vector<AblationVariant> variants = {
                {"no_tactical_rollout", false, true,  true,  true},
                {"no_rave_grave",       true,  false, true,  true},
                {"no_belief_det",       true,  true,  false, true},
                {"no_subtree_reuse",    true,  true,  true,  false},
                {"vanilla_ismcts",      false, false, false, false}
            };

            struct AblationRow {
                std::string name;
                double full_wr = 0.5;
                double ci_lo = 0.0;
                double ci_hi = 1.0;
                double paired_se = 0.0;
                double z_score = 0.0;
                double cohens_d = 0.0;
                int full_wins = 0, draws = 0, var_wins = 0;
                double full_ms = 0.0, var_ms = 0.0;
            };
            std::vector<AblationRow> rows;

            std::cout << "[MCTS Ablation] rules=" << rules_path << " | pairs=" << pairs
                      << " (" << (pairs * 2) << " games/variant) | iters=" << ismcts_iters
                      << " | threads=" << num_threads << "\n";

            for (size_t vi = 0; vi < variants.size(); ++vi) {
                const auto& v = variants[vi];
                std::atomic<uint32_t> next_pair{0};
                std::vector<double> pair_diffs(pairs, 0.0);
                std::atomic<int> f_wins{0}, v_wins{0}, d_cnt{0};
                std::atomic<uint64_t> f_us{0}, v_us{0};
                std::vector<std::thread> pool;
                for (uint32_t t = 0; t < num_threads; ++t) {
                    pool.emplace_back([&]() {
                        ISMCTSConfig cfg_full;
                        cfg_full.iterations = ismcts_iters;
                        cfg_full.exploration_c = 1.414;
                        cfg_full.max_rollout_steps = 30;
                        cfg_full.use_tactical_rollout = true;
                        cfg_full.use_rave = true;
                        cfg_full.use_belief_determinization = true;
                        cfg_full.reuse_subtree = true;

                        ISMCTSConfig cfg_var = cfg_full;
                        cfg_var.use_tactical_rollout = v.use_tactical;
                        cfg_var.use_rave = v.use_rave;
                        cfg_var.use_belief_determinization = v.use_belief;
                        cfg_var.reuse_subtree = v.reuse_subtree;

                        ISMCTSAgent ai_full(cfg_full);
                        ISMCTSAgent ai_var(cfg_var);
                        uint64_t local_f_us = 0, local_v_us = 0;

                        while (true) {
                            uint32_t pid = next_pair.fetch_add(1);
                            if (pid >= pairs) break;
                            Rng drng(cli_seed ^ (0x9E3779B97F4A7C15ULL * (pid + 1ULL)));
                            auto d0 = build_legal_random_deck(db, deck_size, 2, drng);
                            auto d1 = build_legal_random_deck(db, deck_size, 2, drng);
                            uint64_t mseed = cli_seed + 850000ULL + pid * 41ULL;
                            double pair_full_pts = 0.0;
                            for (int swap = 0; swap < 2; ++swap) {
                                GameState st = engine.init_match(d0, d1, mseed);
                                Rng ai_rng(mseed ^ (0x3C3C3C3C3C3C3C3CULL + vi * 131ULL));
                                uint32_t step = 0;
                                while (!st.game_over && step < 400) {
                                    bool cur_is_full = (swap == 0) ? (st.current_player == 0) : (st.current_player == 1);
                                    auto t0 = std::chrono::steady_clock::now();
                                    Action act = cur_is_full
                                        ? ai_full.choose_action(engine, st, ai_rng)
                                        : ai_var.choose_action(engine, st, ai_rng);
                                    auto t1 = std::chrono::steady_clock::now();
                                    uint64_t dt = static_cast<uint64_t>(
                                        std::chrono::duration_cast<std::chrono::microseconds>(t1 - t0).count());
                                    if (cur_is_full) local_f_us += dt;
                                    else local_v_us += dt;
                                    engine.apply_action(st, act);
                                    step++;
                                }
                                int full_side = (swap == 0) ? 0 : 1;
                                if (st.winner == full_side) { f_wins.fetch_add(1); pair_full_pts += 1.0; }
                                else if (st.winner == -1) { d_cnt.fetch_add(1); pair_full_pts += 0.5; }
                                else { v_wins.fetch_add(1); }
                            }
                            pair_diffs[pid] = (pair_full_pts * 0.5) - 0.5;
                        }
                        f_us.fetch_add(local_f_us);
                        v_us.fetch_add(local_v_us);
                    });
                }
                for (auto& th : pool) th.join();

                double mean_d = 0.0;
                for (double d : pair_diffs) mean_d += d;
                mean_d /= static_cast<double>(pairs);
                double var_d = 0.0;
                if (pairs > 1) {
                    for (double d : pair_diffs) var_d += (d - mean_d) * (d - mean_d);
                    var_d /= static_cast<double>(pairs - 1);
                }
                double sd_d = std::sqrt(var_d);
                double paired_se = std::sqrt(var_d / static_cast<double>(pairs));
                double full_wr = 0.5 + mean_d;
                double ci_lo = std::clamp(full_wr - 1.96 * paired_se, 0.0, 1.0);
                double ci_hi = std::clamp(full_wr + 1.96 * paired_se, 0.0, 1.0);
                double z_score = (paired_se > 1e-9) ? (mean_d / paired_se) : 0.0;
                double cohens_d = (sd_d > 1e-9) ? (mean_d / sd_d) : 0.0;

                AblationRow row;
                row.name = v.name;
                row.full_wr = full_wr;
                row.ci_lo = ci_lo;
                row.ci_hi = ci_hi;
                row.paired_se = paired_se;
                row.z_score = z_score;
                row.cohens_d = cohens_d;
                row.full_wins = f_wins.load();
                row.draws = d_cnt.load();
                row.var_wins = v_wins.load();
                row.full_ms = static_cast<double>(f_us.load()) / 1000.0;
                row.var_ms = static_cast<double>(v_us.load()) / 1000.0;
                rows.push_back(row);

                std::cout << "  Full vs " << std::left << std::setw(20) << row.name << std::right
                          << " | Full WR=" << std::fixed << std::setprecision(1) << (row.full_wr * 100.0)
                          << "% [" << (row.ci_lo * 100.0) << "%, " << (row.ci_hi * 100.0) << "%]"
                          << " | z=" << std::setprecision(2) << row.z_score
                          << " | d=" << row.cohens_d
                          << " | W/D/L=" << row.full_wins << "/" << row.draws << "/" << row.var_wins
                          << " | time_ratio=" << std::setprecision(2)
                          << ((row.full_ms > 1e-6) ? (row.var_ms / row.full_ms) : 1.0) << "x\n";
            }

            if (!out_path.empty()) {
                std::ofstream ofs(out_path);
                if (ofs.is_open()) {
                    ofs << "{\n";
                    ofs << "  \"mode\": \"ablate_mcts\",\n";
                    ofs << "  \"rules\": \"" << json_escape(rules_path) << "\",\n";
                    ofs << "  \"pairs\": " << pairs << ",\n";
                    ofs << "  \"iterations\": " << ismcts_iters << ",\n";
                    ofs << "  \"threads\": " << num_threads << ",\n";
                    ofs << "  \"variants\": [\n";
                    for (size_t i = 0; i < rows.size(); ++i) {
                        const auto& r = rows[i];
                        ofs << "    {\"name\": \"" << r.name << "\""
                            << ", \"full_wr\": " << r.full_wr
                            << ", \"ci_low\": " << r.ci_lo
                            << ", \"ci_high\": " << r.ci_hi
                            << ", \"paired_se\": " << r.paired_se
                            << ", \"z_score\": " << r.z_score
                            << ", \"cohens_d\": " << r.cohens_d
                            << ", \"full_wins\": " << r.full_wins
                            << ", \"draws\": " << r.draws
                            << ", \"var_wins\": " << r.var_wins
                            << ", \"full_ms\": " << r.full_ms
                            << ", \"var_ms\": " << r.var_ms
                            << ", \"time_ratio\": " << ((r.full_ms > 1e-6) ? (r.var_ms / r.full_ms) : 1.0)
                            << "}" << (i + 1 < rows.size() ? "," : "") << "\n";
                    }
                    ofs << "  ]\n}\n";
                }
            }
            return 0;
        }

        // v2.4: --verify-patch CI 数值回归门禁模式（严格 CRN 同种子对比 Baseline vs Patched，退化返回退出码 2）
        if (!verify_patch_path.empty()) {
            PatchSpec pspec = parse_patch_json_file(verify_patch_path);
            PatchVerifyConfig pvcfg;
            pvcfg.games = std::max<uint32_t>(20, std::min<uint32_t>(num_games, 400));
            pvcfg.skill_games = std::min<uint32_t>(60, std::max<uint32_t>(20, pvcfg.games / 2));
            pvcfg.ismcts_iters = std::min<uint32_t>(60, std::max<uint32_t>(20, ismcts_iters));
            pvcfg.deck_size = deck_size;
            pvcfg.ablation_pairs = std::min<uint32_t>(32, std::max<uint32_t>(16, pvcfg.games / 3));
            pvcfg.psro_rounds = std::clamp<uint32_t>(psro_rounds, 1, 3);
            pvcfg.num_threads = num_threads;
            pvcfg.run_red_team = !disable_red_team_patch;
            pvcfg.meta_solver = meta_solver;
            pvcfg.weights = active_weights;

            auto t0 = std::chrono::steady_clock::now();
            SnapshotMetrics cached_base;
            bool cache_hit = false;
            if (!baseline_cache_path.empty()) {
                cache_hit = load_snapshot_cache_file(baseline_cache_path, cached_base, db, cli_seed, pvcfg);
            }
            PatchVerifyResult pv = run_patch_verification(db, pspec, pvcfg, cli_seed, cache_hit ? &cached_base : nullptr);
            if (!baseline_cache_path.empty() && !cache_hit) {
                save_snapshot_cache_file(baseline_cache_path, pv.baseline, db, cli_seed, pvcfg);
            }
            auto t1 = std::chrono::steady_clock::now();
            double elapsed = std::chrono::duration<double>(t1 - t0).count();

            std::cout << "[Verify-Patch] " << verify_patch_path << " vs " << rules_path
                      << " (seed=" << cli_seed << (cache_hit ? ", cache=HIT" : "") << ", "
                      << std::fixed << std::setprecision(2) << elapsed << "s)\n";
            std::cout << "  First-Player WR : " << std::setprecision(1) << (pv.baseline.first_player_wr * 100.0)
                      << "% -> " << (pv.patched.first_player_wr * 100.0) << "%\n";
            std::cout << "  Skill Expression: " << (pv.baseline.skill_wr * 100.0)
                      << "% -> " << (pv.patched.skill_wr * 100.0) << "%\n";
            std::cout << "  Meta Entropy    : " << std::setprecision(3) << pv.baseline.norm_entropy
                      << " -> " << pv.patched.norm_entropy << "\n";
            std::cout << "  Empirical Exploit: " << std::setprecision(1) << (pv.baseline.exploitability * 100.0)
                      << "% -> " << (pv.patched.exploitability * 100.0) << "% [R0: "
                      << (pv.baseline.initial_exploitability * 100.0) << "%->" << (pv.patched.initial_exploitability * 100.0)
                      << "%, finite-budget BR lower bound, " << pv.patched.red_team_holdout_games << "g@"
                      << pv.patched.red_team_iters << "it] (" << pv.patched.red_team_status << ")\n";
            if (pv.cross_version_games > 0) {
                std::cout << "  Cross-Ver Meta  : " << std::setprecision(1) << (pv.cross_version_br_wr * 100.0)
                          << "% WR vs " << (pv.cross_version_base_wr * 100.0) << "% base ("
                          << (pv.cross_version_causal_delta >= 0.0 ? "+" : "")
                          << (pv.cross_version_causal_delta * 100.0) << "% causal, z="
                          << std::setprecision(2) << pv.cross_version_diff_z
                          << std::setprecision(1) << ", 95% CI low " << (pv.cross_version_ci_low * 100.0)
                          << "%, exploit +" << (pv.cross_version_exploit * 100.0)
                          << "%, " << pv.cross_version_games << "g"
                          << (pv.cross_version_topup_triggered
                                  ? (", pairs " + std::to_string(pv.cross_version_initial_pairs) + "->" +
                                     std::to_string(pv.cross_version_final_pairs) + " power-aware top-up")
                                  : std::string())
                          << ")\n";
                if (pv.cross_version_witness.seed != 0 && !pv.cross_version_witness.patched_replay_log.empty()) {
                    const auto& cw = pv.cross_version_witness;
                    auto w_lbl = [](int8_t w) -> const char* {
                        return (w == 0) ? "P0" : ((w == 1) ? "P1" : "Draw");
                    };
                    std::cout << "  Twin Witness    : seed=" << cw.seed
                              << ", flip=" << (cw.causal_flip ? "YES" : "NO")
                              << ", base=" << w_lbl(cw.base_winner) << "(" << cw.base_turns << "T)"
                              << " -> patched=" << w_lbl(cw.patched_winner) << "(" << cw.patched_turns << "T)\n";
                }
            }
            std::cout << "  Max |Card ΔWR|  : " << (pv.baseline.max_abs_card_delta * 100.0)
                      << "% -> " << (pv.patched.max_abs_card_delta * 100.0) << "%\n";
            std::cout << "  Balance Loss    : " << std::setprecision(4) << pv.base_loss
                      << " -> " << pv.patched_loss << " (delta=" << (pv.patched_loss - pv.base_loss) << ")\n";
            for (const auto& mc : pv.modified_cards) {
                std::cout << "  Card [" << mc.name << "]: cost " << mc.base_cost << "->" << mc.patched_cost
                          << ", atk " << mc.base_atk << "->" << mc.patched_atk
                          << ", hp " << mc.base_hp << "->" << mc.patched_hp
                          << " | ΔWR " << std::setprecision(1) << (mc.base_delta * 100.0)
                          << "% -> " << (mc.patched_delta * 100.0) << "%\n";
            }
            if (pv.patched.witness_seed != 0 && !pv.patched.witness_replay_log.empty() &&
                (pv.patched.red_team_status == "UNCOUNTERED_THREAT" || pv.patched.exploitability > 0.05)) {
                std::cout << "  Red-Team Witness: seed=" << pv.patched.witness_seed
                          << ", br_seat=" << (pv.patched.witness_br_first ? "P0" : "P1")
                          << ", turns=" << pv.patched.witness_turns
                          << ", events=" << pv.patched.witness_replay_log.size() << "\n";
            }
            std::cout << "  CI GATE         : " << (pv.gate_passed ? "PASS (exit 0)" : "FAIL (exit 2)") << "\n";
            for (const auto& r : pv.gate_reasons) std::cout << "    - " << r << "\n";
            write_patch_verify_json(out_path, db, rules_path, verify_patch_path, cli_seed, pvcfg, pv, pspec.thresholds, cache_hit);
            std::cout << "[Output] Patch verification report written to " << out_path << "\n";
            return pv.gate_passed ? 0 : 2;
        }

        // 管线 B：独立轻量全局规则参数扫描模式（跳过 15 代进化与全量单卡消融）
        if (!sweep_rule_spec.empty()) {
            std::string param_name;
            std::vector<int> values;
            parse_rule_sweep_spec(sweep_rule_spec, param_name, values);
            auto t0 = std::chrono::steady_clock::now();
            uint32_t skill_games = std::min<uint32_t>(60, std::max<uint32_t>(20, num_games / 4));
            RuleSweepResult rs = run_global_rule_sweep(
                db, param_name, values, deck_size, num_games, skill_games, ismcts_iters, num_threads, 314159ULL, active_weights);
            auto t1 = std::chrono::steady_clock::now();

            std::cout << "[Rule Sweep] Param=" << rs.param_name << " (orig=" << rs.original_value
                      << "), games/level=" << rs.games_per_value << ", done in "
                      << std::fixed << std::setprecision(2)
                      << std::chrono::duration<double>(t1 - t0).count() << "s\n";
            for (const auto& pt : rs.points) {
                std::cout << "  val=" << pt.value
                          << " | P0_WR=" << std::setprecision(1) << (pt.first_player_wr * 100.0) << "%"
                          << " (95% CI [" << (pt.ci_low * 100.0) << "%, " << (pt.ci_high * 100.0) << "%])"
                          << " | AvgTurns=" << pt.avg_turns
                          << " | Draw=" << (pt.draw_rate * 100.0) << "%"
                          << " | Loops=" << pt.infinite_loops
                          << " | Skill=" << (pt.skill_wr * 100.0) << "%\n";
            }
            write_rule_sweep_json(out_path, rules_path, rs);
            std::cout << "[Output] Rule sweep report written to " << out_path << "\n";
            return 0;
        }

        uint16_t sweep_id = 0;
        bool has_explicit_sweep = !sweep_card_name.empty();
        if (has_explicit_sweep) {
            bool found = false;
            for (const auto& c : db.cards) {
                if (c.name == sweep_card_name) { sweep_id = c.id; found = true; break; }
            }
            if (!found) {
                throw std::runtime_error("Card specified by --sweep-card not found: " + sweep_card_name);
            }
            if ((sweep_axis == SweepAxis::Atk || sweep_axis == SweepAxis::Hp) &&
                db.get(sweep_id).type != CardType::Minion) {
                throw std::runtime_error("Cannot sweep atk/hp axis on spell card: " + sweep_card_name);
            }
        }
        GameEngine engine(db, active_weights);
        std::cout << "[VeriDeck] Loaded " << db.size() << " cards from " << rules_path
                  << " (mode=" << (db.rules.turn_mode == TurnMode::Alternating ? "alternating" : "standard")
                  << ", tune=" << static_cast<int>(db.rules.discard_for_mana)
                  << ", max_factions=" << static_cast<int>(db.rules.max_factions)
                  << ", threads=" << num_threads << ")\n";

        // 1. 纯内核吞吐量 Benchmark
        Rng bench_rng(42);
        RandomAgent rand_a;
        uint64_t total_steps = 0;
        auto t0 = std::chrono::steady_clock::now();
        for (int g = 0; g < 1000; ++g) {
            auto d0 = build_legal_random_deck(db, deck_size, 2, bench_rng);
            auto d1 = build_legal_random_deck(db, deck_size, 2, bench_rng);
            GameState st = engine.init_match(d0, d1, 10000 + g);
            while (!st.game_over) {
                Action act = rand_a.choose_action(engine, st, bench_rng);
                engine.apply_action(st, act);
                total_steps++;
            }
        }
        auto t1 = std::chrono::steady_clock::now();
        double secs = std::chrono::duration<double>(t1 - t0).count();
        double steps_per_sec = static_cast<double>(total_steps) / (secs > 0 ? secs : 1e-6);
        std::cout << "[Benchmark] 1000 random matches: " << static_cast<uint64_t>(steps_per_sec)
                  << " actions/sec (" << secs << "s)\n";

        const uint64_t skill_seed_base = has_cli_seed ? (cli_seed ^ 0x1111ULL) : 2026ULL;
        const uint64_t skill_match_base = has_cli_seed ? (cli_seed + 20000ULL) : 20000ULL;
        const uint64_t sp_seed_base = has_cli_seed ? (cli_seed ^ 0x2222ULL) : 9999ULL;
        const uint64_t sp_match_base = has_cli_seed ? (cli_seed + 50000ULL) : 50000ULL;
        const uint64_t evo_seed = has_cli_seed ? (cli_seed ^ 0x77777ULL) : 77777ULL;
        const uint64_t ablation_seed = has_cli_seed ? (cli_seed ^ 0x88888ULL) : 88888ULL;
        const uint64_t meta_ablation_seed = has_cli_seed ? (cli_seed ^ 0x99991ULL) : 99991ULL;
        const uint64_t red_team_seed = has_cli_seed ? (cli_seed ^ 0x202623ULL) : 202623ULL;

        // 2. 技巧深度验证（多线程 IS-MCTS vs Random，平局计 0.5 胜）
        std::atomic<int> strong_half_points{0};
        constexpr int skill_games = 60;
        std::atomic<int> next_sg{0};
        std::vector<std::thread> sg_pool;
        for (uint32_t t = 0; t < num_threads; ++t) {
            sg_pool.emplace_back([&]() {
                ISMCTSAgent strong_ai({ismcts_iters, 1.414, 30});
                RandomAgent rnd;
                while (true) {
                    int g = next_sg.fetch_add(1);
                    if (g >= skill_games) break;
                    Rng local_rng(skill_seed_base + g * 31ULL);
                    auto d0 = build_legal_random_deck(db, deck_size, 2, local_rng);
                    auto d1 = build_legal_random_deck(db, deck_size, 2, local_rng);
                    bool strong_first = (g % 2 == 0);
                    MatchTelemetry tel = strong_first
                        ? run_single_match(engine, d0, d1, strong_ai, rnd, skill_match_base + g)
                        : run_single_match(engine, d0, d1, rnd, strong_ai, skill_match_base + g);
                    if ((strong_first && tel.winner == 0) || (!strong_first && tel.winner == 1)) {
                        strong_half_points.fetch_add(2);
                    } else if (tel.winner == -1) {
                        strong_half_points.fetch_add(1);
                    }
                }
            });
        }
        for (auto& th : sg_pool) th.join();
        double skill_wr = (0.5 * strong_half_points.load()) / skill_games;
        std::cout << "[Skill Check] IS-MCTS (" << ismcts_iters << " iters) vs Random: "
                  << (skill_wr * 100.0) << "%\n";

        // 3. 多线程批量 IS-MCTS 自博弈
        auto t2 = std::chrono::steady_clock::now();
        std::vector<MatchTelemetry> matches(num_games);
        std::atomic<uint32_t> next_game{0};
        std::vector<std::thread> sim_pool;
        for (uint32_t t = 0; t < num_threads; ++t) {
            sim_pool.emplace_back([&]() {
                ISMCTSAgent ai0({ismcts_iters, 1.414, 30});
                ISMCTSAgent ai1({ismcts_iters, 1.414, 30});
                while (true) {
                    uint32_t g = next_game.fetch_add(1);
                    if (g >= num_games) break;
                    Rng local_rng(sp_seed_base + g * 131ULL);
                    auto d0 = build_legal_random_deck(db, deck_size, 2, local_rng);
                    auto d1 = build_legal_random_deck(db, deck_size, 2, local_rng);
                    matches[g] = run_single_match(engine, d0, d1, ai0, ai1, sp_match_base + g);
                }
            });
        }
        for (auto& th : sim_pool) th.join();
        auto t3 = std::chrono::steady_clock::now();

        double p0_points = 0.0;
        uint32_t fastest_idx = 0;
        for (uint32_t g = 0; g < num_games; ++g) {
            if (matches[g].winner == 0) p0_points += 1.0;
            else if (matches[g].winner == -1) p0_points += 0.5;
            if (matches[g].total_turns < matches[fastest_idx].total_turns) fastest_idx = g;
        }
        std::cout << "[Self-Play] " << num_games << " IS-MCTS matches in "
                  << std::chrono::duration<double>(t3 - t2).count()
                  << "s. First-player WR: " << (100.0 * p0_points / num_games) << "%\n";

        MatchTelemetry fastest_replay;
        {
            Rng local_rng(sp_seed_base + fastest_idx * 131ULL);
            auto d0 = build_legal_random_deck(db, deck_size, 2, local_rng);
            auto d1 = build_legal_random_deck(db, deck_size, 2, local_rng);
            ISMCTSAgent ai0({ismcts_iters, 1.414, 30});
            ISMCTSAgent ai1({ismcts_iters, 1.414, 30});
            fastest_replay = run_single_match(engine, d0, d1, ai0, ai1, sp_match_base + fastest_idx, true);
        }

        // 4. 协同进化（多样性保底 + 周期瑞士制 MCTS + MWU 纳什权重）
        auto t4 = std::chrono::steady_clock::now();
        EvolutionConfig ecfg;
        ecfg.deck_size = deck_size;
        ecfg.num_threads = num_threads;
        EvolutionResult evo = run_deck_evolution(engine, ecfg, evo_seed);
        auto t5 = std::chrono::steady_clock::now();
        std::cout << "[Evolution] 15 generations (periodic Swiss MCTS + HoF) + " << evo.top_decks.size()
                  << "x" << evo.top_decks.size() << " payoff matrix done in "
                  << std::chrono::duration<double>(t5 - t4).count() << "s\n";

        // 5. 轨道 1：IS-MCTS 随机卡组单卡消融（带 CRN 配对 SE）
        constexpr uint32_t ablation_pairs = 40;
        constexpr uint32_t ablation_games_per_card = ablation_pairs * 2;
        auto t6 = std::chrono::steady_clock::now();
        std::vector<AblationResult> ablation = run_card_ablation_detailed(
            engine, deck_size, ablation_pairs, 35, num_threads, ablation_seed);
        auto t7 = std::chrono::steady_clock::now();
        std::cout << "[Ablation-Random] " << db.size() << " cards x " << ablation_games_per_card
                  << " IS-MCTS matches done in "
                  << std::chrono::duration<double>(t7 - t6).count() << "s\n";

        // 6. 轨道 2：双轨 Meta-Deck 留一法替换消融（对抗 Top-N 纳什环境，CRN 配对）
        constexpr uint32_t meta_ablation_pairs = 20;
        auto t7a = std::chrono::steady_clock::now();
        std::vector<MetaAblationEntry> meta_ablation = run_meta_deck_ablation(
            engine, evo, meta_ablation_pairs, 35, num_threads, meta_ablation_seed);
        auto t7b = std::chrono::steady_clock::now();
        uint32_t meta_eval_cnt = 0;
        for (const auto& ma : meta_ablation) if (ma.evaluated) meta_eval_cnt++;
        std::cout << "[Ablation-Meta] " << meta_eval_cnt << "/" << db.size()
                  << " in-Meta cards x " << meta_ablation_pairs << " CRN pairs done in "
                  << std::chrono::duration<double>(t7b - t7a).count() << "s\n";

        // 7. 管线 A：单卡 1D 轴灵敏度扫描（CRN 配对 SE）
        if (!has_explicit_sweep) {
            double best_d = -1e9;
            for (std::size_t i = 0; i < ablation.size(); ++i) {
                if ((sweep_axis == SweepAxis::Atk || sweep_axis == SweepAxis::Hp) &&
                    db.get(static_cast<uint16_t>(i)).type != CardType::Minion) continue;
                if (ablation[i].delta > best_d) {
                    best_d = ablation[i].delta;
                    sweep_id = static_cast<uint16_t>(i);
                }
            }
        }
        auto t8 = std::chrono::steady_clock::now();
        CostSweepResult sweep = run_card_axis_sweep(
            db, sweep_id, sweep_axis, deck_size, ablation_pairs, 35, num_threads, ablation_seed, active_weights);
        auto t9 = std::chrono::steady_clock::now();
        std::cout << "[Axis Sweep] Swept [" << sweep.card_name << "] axis=" << sweep.axis_name
                  << " across " << sweep.points.size() << " levels in "
                  << std::chrono::duration<double>(t9 - t8).count() << "s\n";
        std::cout << "[MAP-Elites] Axis0=" << evo.map_elites.axis0_name
                  << " | Coverage=" << std::fixed << std::setprecision(1) << (evo.map_elites.coverage * 100.0)
                  << "% | QD=" << std::setprecision(2) << evo.map_elites.qd_score << "\n";

        RedTeamPsroResult rt_res;
        if (run_red_team) {
            auto t10 = std::chrono::steady_clock::now();
            RedTeamConfig rcfg;
            rcfg.psro_rounds = std::clamp<uint32_t>(psro_rounds, 1, 3);
            rcfg.deck_size = deck_size;
            rcfg.holdout_ismcts_iters = std::min<uint32_t>(60, std::max<uint32_t>(25, ismcts_iters));
            rcfg.matrix_ismcts_iters = ecfg.matrix_ismcts_iters;
            rcfg.matrix_games_per_pair = ecfg.matrix_games_per_pair;
            rcfg.use_alpha_rank_meta = (meta_solver == "alpha_rank");
            rcfg.num_threads = num_threads;
            rt_res = run_red_team_psro(engine, evo, rcfg, red_team_seed);
            auto t11 = std::chrono::steady_clock::now();
            std::cout << "[Red-Team PSRO] Solver=" << rt_res.meta_solver << " | Status=" << rt_res.status
                      << " | Rounds=" << rt_res.rounds.size() << " in "
                      << std::chrono::duration<double>(t11 - t10).count() << "s\n";
            for (const auto& rr : rt_res.rounds) {
                std::cout << "  Round " << rr.round_idx << " (Meta=" << rr.meta_size
                          << "): Holdout WR=" << std::setprecision(1) << (rr.br_holdout_wr * 100.0)
                          << "% [" << (rr.br_ci_low * 100.0) << "%.." << (rr.br_ci_high * 100.0)
                          << "%] | Exploitability=" << (rr.exploitability * 100.0) << "%"
                          << (rr.added_to_meta ? " -> EXPANDED" : " -> STOPPED") << "\n";
            }
        }

        write_json_report(
            out_path, db, steps_per_sec, skill_wr, ablation_games_per_card,
            matches, evo, ablation, meta_ablation, sweep, fastest_replay,
            run_red_team ? &rt_res : nullptr);
        std::cout << "[Output] Full telemetry written to " << out_path << "\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "[Error] " << ex.what() << "\n";
        return 1;
    }
}
