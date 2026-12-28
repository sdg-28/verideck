#include "verideck/c_api.h"
#include "verideck/dsl_parser.hpp"
#include "verideck/engine.hpp"
#include "verideck/evolution.hpp"
#include "verideck/ismcts.hpp"
#include "verideck/patch.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <exception>
#include <memory>
#include <string>
#include <vector>

struct vd_engine_s {
    verideck::CardDatabase db;
    verideck::HeuristicWeights weights;
    std::unique_ptr<verideck::GameEngine> engine;
};

struct vd_state_s {
    verideck::GameState state;
};

struct vd_agent_s {
    verideck::ISMCTSAgent agent;
    explicit vd_agent_s(const verideck::ISMCTSConfig& cfg) : agent(cfg) {}
};

namespace {

thread_local std::string g_last_error;

void clear_error() {
    g_last_error.clear();
}

void set_error(const std::string& msg) {
    g_last_error = msg;
}

vd_action_t to_c_action(const verideck::Action& a) {
    vd_action_t out{};
    out.type = static_cast<uint8_t>(a.type);
    out.src_idx = a.src_idx;
    out.dst_idx = a.dst_idx;
    out.card_id = a.card_id;
    return out;
}

verideck::Action from_c_action(vd_action_t a) {
    verideck::Action out{};
    out.type = static_cast<verideck::ActionType>(a.type);
    out.src_idx = a.src_idx;
    out.dst_idx = a.dst_idx;
    out.card_id = a.card_id;
    return out;
}

} // namespace

extern "C" {

VERIDECK_API const char* vd_version(void) {
    return "5.0.0";
}

VERIDECK_API const char* vd_last_error(void) {
    return g_last_error.c_str();
}

VERIDECK_API vd_engine_t* vd_engine_create_from_file(const char* rules_path, const char* weights_json_path) {
    clear_error();
    if (!rules_path || rules_path[0] == '\0') {
        set_error("rules_path is null or empty");
        return nullptr;
    }
    try {
        auto h = std::make_unique<vd_engine_s>();
        h->db = verideck::DslParser::parse_file(rules_path);
        if (weights_json_path && weights_json_path[0] != '\0') {
            h->weights = verideck::load_heuristic_weights_file(weights_json_path);
        }
        h->engine = std::make_unique<verideck::GameEngine>(h->db, h->weights);
        return h.release();
    } catch (const std::exception& e) {
        set_error(e.what());
        return nullptr;
    } catch (...) {
        set_error("Unknown exception in vd_engine_create_from_file");
        return nullptr;
    }
}

VERIDECK_API vd_engine_t* vd_engine_create_from_dsl_with_weights(const char* dsl_text, const char* weights_json_path) {
    clear_error();
    if (!dsl_text) {
        set_error("dsl_text is null");
        return nullptr;
    }
    try {
        auto h = std::make_unique<vd_engine_s>();
        h->db = verideck::DslParser::parse_source(dsl_text);
        if (weights_json_path && weights_json_path[0] != '\0') {
            h->weights = verideck::load_heuristic_weights_file(weights_json_path);
        }
        h->engine = std::make_unique<verideck::GameEngine>(h->db, h->weights);
        return h.release();
    } catch (const std::exception& e) {
        set_error(e.what());
        return nullptr;
    } catch (...) {
        set_error("Unknown exception in vd_engine_create_from_dsl_with_weights");
        return nullptr;
    }
}

VERIDECK_API vd_engine_t* vd_engine_create_from_dsl(const char* dsl_text) {
    clear_error();
    if (!dsl_text) {
        set_error("dsl_text is null");
        return nullptr;
    }
    try {
        auto h = std::make_unique<vd_engine_s>();
        h->db = verideck::DslParser::parse_source(dsl_text);
        h->engine = std::make_unique<verideck::GameEngine>(h->db, h->weights);
        return h.release();
    } catch (const std::exception& e) {
        set_error(e.what());
        return nullptr;
    } catch (...) {
        set_error("Unknown exception in vd_engine_create_from_dsl");
        return nullptr;
    }
}

VERIDECK_API void vd_engine_destroy(vd_engine_t* engine) {
    delete engine;
}

VERIDECK_API uint32_t vd_engine_card_count(const vd_engine_t* engine) {
    if (!engine) return 0;
    return static_cast<uint32_t>(engine->db.cards.size());
}

VERIDECK_API const char* vd_engine_card_name(const vd_engine_t* engine, uint16_t card_id) {
    if (!engine || card_id >= engine->db.cards.size()) return "";
    return engine->db.cards[card_id].name.c_str();
}

VERIDECK_API vd_state_t* vd_engine_init_match(
    const vd_engine_t* engine,
    const uint16_t* deck0, uint32_t len0,
    const uint16_t* deck1, uint32_t len1,
    uint64_t seed) {
    clear_error();
    if (!engine || !engine->engine || !deck0 || !deck1 || len0 == 0 || len1 == 0) {
        set_error("Invalid arguments to vd_engine_init_match");
        return nullptr;
    }
    try {
        const size_t n_cards = engine->db.cards.size();
        for (uint32_t i = 0; i < len0; ++i) {
            if (deck0[i] >= n_cards) {
                set_error("deck0 contains out-of-range card_id");
                return nullptr;
            }
        }
        for (uint32_t i = 0; i < len1; ++i) {
            if (deck1[i] >= n_cards) {
                set_error("deck1 contains out-of-range card_id");
                return nullptr;
            }
        }
        std::vector<uint16_t> d0(deck0, deck0 + len0);
        std::vector<uint16_t> d1(deck1, deck1 + len1);
        auto st = std::make_unique<vd_state_s>();
        st->state = engine->engine->init_match(d0, d1, seed);
        return st.release();
    } catch (const std::exception& e) {
        set_error(e.what());
        return nullptr;
    } catch (...) {
        set_error("Unknown exception in vd_engine_init_match");
        return nullptr;
    }
}

VERIDECK_API vd_state_t* vd_engine_init_random_match(
    const vd_engine_t* engine,
    uint32_t deck_size,
    uint64_t seed) {
    clear_error();
    if (!engine || !engine->engine || deck_size == 0) {
        set_error("Invalid arguments to vd_engine_init_random_match");
        return nullptr;
    }
    try {
        verideck::Rng drng(seed ^ 0x517CC1B727220A95ULL);
        auto d0 = verideck::build_legal_random_deck(engine->db, deck_size, 2, drng);
        auto d1 = verideck::build_legal_random_deck(engine->db, deck_size, 2, drng);
        auto st = std::make_unique<vd_state_s>();
        st->state = engine->engine->init_match(d0, d1, seed);
        return st.release();
    } catch (const std::exception& e) {
        set_error(e.what());
        return nullptr;
    } catch (...) {
        set_error("Unknown exception in vd_engine_init_random_match");
        return nullptr;
    }
}

VERIDECK_API vd_state_t* vd_state_clone(const vd_state_t* state) {
    if (!state) return nullptr;
    try {
        auto copy = std::make_unique<vd_state_s>();
        copy->state = state->state;
        return copy.release();
    } catch (...) {
        set_error("Allocation failure in vd_state_clone");
        return nullptr;
    }
}

VERIDECK_API void vd_state_destroy(vd_state_t* state) {
    delete state;
}

VERIDECK_API int32_t vd_state_is_over(const vd_state_t* state) {
    return (state && state->state.game_over) ? 1 : 0;
}

VERIDECK_API int32_t vd_state_winner(const vd_state_t* state) {
    if (!state) return -1;
    return static_cast<int32_t>(state->state.winner);
}

VERIDECK_API int32_t vd_state_current_player(const vd_state_t* state) {
    if (!state) return -1;
    return static_cast<int32_t>(state->state.current_player);
}

VERIDECK_API uint32_t vd_state_turn(const vd_state_t* state) {
    if (!state) return 0;
    return static_cast<uint32_t>(state->state.turn_number);
}

VERIDECK_API int32_t vd_state_hero_hp(const vd_state_t* state, int32_t player) {
    if (!state || player < 0 || player > 1) return 0;
    return static_cast<int32_t>(state->state.players[player].hero_hp);
}

VERIDECK_API int32_t vd_state_mana(const vd_state_t* state, int32_t player) {
    if (!state || player < 0 || player > 1) return 0;
    return static_cast<int32_t>(state->state.players[player].mana);
}

VERIDECK_API uint32_t vd_state_hand_size(const vd_state_t* state, int32_t player) {
    if (!state || player < 0 || player > 1) return 0;
    return static_cast<uint32_t>(state->state.players[player].hand_size);
}

VERIDECK_API uint32_t vd_state_board_size(const vd_state_t* state, int32_t player) {
    if (!state || player < 0 || player > 1) return 0;
    return static_cast<uint32_t>(state->state.players[player].board_size);
}

VERIDECK_API int32_t vd_engine_get_legal_actions(
    const vd_engine_t* engine,
    const vd_state_t* state,
    vd_action_t* out_actions,
    uint32_t max_actions) {
    clear_error();
    if (!engine || !engine->engine || !state) {
        set_error("Null engine or state in vd_engine_get_legal_actions");
        return -1;
    }
    try {
        verideck::ActionList actions;
        engine->engine->get_legal_actions(state->state, actions);
        uint32_t total = static_cast<uint32_t>(actions.size());
        if (out_actions && max_actions > 0) {
            uint32_t n = std::min(total, max_actions);
            for (uint32_t i = 0; i < n; ++i) {
                out_actions[i] = to_c_action(actions[i]);
            }
        }
        return static_cast<int32_t>(total);
    } catch (const std::exception& e) {
        set_error(e.what());
        return -1;
    } catch (...) {
        set_error("Unknown C++ exception in vd_engine_get_legal_actions");
        return -1;
    }
}

VERIDECK_API int32_t vd_engine_apply_action(
    const vd_engine_t* engine,
    vd_state_t* state,
    vd_action_t action) {
    clear_error();
    if (!engine || !engine->engine || !state) {
        set_error("Null engine or state in vd_engine_apply_action");
        return -1;
    }
    if (action.type > static_cast<uint8_t>(verideck::ActionType::UseHeroPower)) {
        set_error("Invalid action.type in vd_engine_apply_action");
        return -1;
    }
    try {
        engine->engine->apply_action(state->state, from_c_action(action));
        return 0;
    } catch (const std::exception& e) {
        set_error(e.what());
        return -1;
    } catch (...) {
        set_error("Unknown C++ exception in vd_engine_apply_action");
        return -1;
    }
}

VERIDECK_API double vd_engine_eval_heuristic(
    const vd_engine_t* engine,
    const vd_state_t* state,
    int32_t perspective) {
    if (!engine || !engine->engine || !state || perspective < 0 || perspective > 1) {
        return 0.5;
    }
    return engine->engine->evaluate_heuristic(state->state, static_cast<uint8_t>(perspective));
}

VERIDECK_API vd_agent_t* vd_agent_create_ismcts(
    uint32_t iterations,
    double exploration_c,
    uint32_t max_rollout_steps,
    int32_t reuse_subtree,
    int32_t use_tactical_rollout,
    int32_t use_rave,
    int32_t use_belief_determinization) {
    clear_error();
    try {
        if (!std::isfinite(exploration_c) || exploration_c < 0.0) {
            set_error("exploration_c must be finite and >= 0");
            return nullptr;
        }
        verideck::ISMCTSConfig cfg;
        cfg.iterations = std::clamp<uint32_t>(iterations, 1u, 10000u);
        cfg.exploration_c = exploration_c;
        cfg.max_rollout_steps = std::clamp<uint32_t>(max_rollout_steps, 1u, 512u);
        cfg.reuse_subtree = (reuse_subtree != 0);
        cfg.use_tactical_rollout = (use_tactical_rollout != 0);
        cfg.use_rave = (use_rave != 0);
        cfg.use_belief_determinization = (use_belief_determinization != 0);
        return new vd_agent_s(cfg);
    } catch (const std::exception& e) {
        set_error(e.what());
        return nullptr;
    } catch (...) {
        set_error("Unknown C++ exception in vd_agent_create_ismcts");
        return nullptr;
    }
}

VERIDECK_API void vd_agent_destroy(vd_agent_t* agent) {
    delete agent;
}

VERIDECK_API void vd_agent_reset(vd_agent_t* agent) {
    if (agent) agent->agent.reset_tree();
}

VERIDECK_API int32_t vd_agent_choose_action(
    vd_agent_t* agent,
    const vd_engine_t* engine,
    const vd_state_t* state,
    uint64_t rng_seed,
    vd_action_t* out_action) {
    clear_error();
    if (!agent || !engine || !engine->engine || !state || !out_action) {
        set_error("Invalid arguments to vd_agent_choose_action");
        return -1;
    }
    try {
        verideck::Rng rng(rng_seed);
        verideck::Action act = agent->agent.choose_action(*engine->engine, state->state, rng);
        *out_action = to_c_action(act);
        return 0;
    } catch (const std::exception& e) {
        set_error(e.what());
        return -1;
    } catch (...) {
        set_error("Unknown C++ exception in vd_agent_choose_action");
        return -1;
    }
}

VERIDECK_API void vd_agent_stats(
    const vd_agent_t* agent,
    uint64_t* out_searches,
    uint64_t* out_hits,
    uint64_t* out_reused_visits) {
    if (!agent) return;
    if (out_searches) *out_searches = agent->agent.total_searches();
    if (out_hits) *out_hits = agent->agent.subtree_hits();
    if (out_reused_visits) *out_reused_visits = agent->agent.subtree_reused_visits();
}

VERIDECK_API int32_t vd_verify_patch_file(
    const char* rules_path,
    const char* patch_json_path,
    uint32_t games,
    uint32_t iters,
    uint32_t threads,
    uint64_t seed,
    int32_t run_red_team,
    vd_patch_summary_t* out_summary) {
    clear_error();
    if (!rules_path || !patch_json_path) {
        set_error("Null path in vd_verify_patch_file");
        return -1;
    }
    try {
        verideck::CardDatabase db = verideck::DslParser::parse_file(rules_path);
        verideck::PatchSpec pspec = verideck::parse_patch_json_file(patch_json_path);
        verideck::PatchVerifyConfig pvcfg;
        pvcfg.games = std::clamp<uint32_t>(games, 20u, 2000u);
        pvcfg.skill_games = std::min<uint32_t>(40, std::max<uint32_t>(16, pvcfg.games / 2));
        pvcfg.ismcts_iters = std::clamp<uint32_t>(iters, 12u, 400u);
        pvcfg.deck_size = 20;
        pvcfg.ablation_pairs = std::min<uint32_t>(24, std::max<uint32_t>(12, pvcfg.games / 3));
        pvcfg.psro_rounds = (run_red_team != 0) ? 2u : 1u;
        pvcfg.num_threads = std::clamp<uint32_t>(threads, 1u, 64u);
        pvcfg.run_red_team = (run_red_team != 0);
        verideck::PatchVerifyResult res = verideck::run_patch_verification(db, pspec, pvcfg, seed);
        if (out_summary) {
            std::memset(out_summary, 0, sizeof(*out_summary));
            out_summary->gate_passed = res.gate_passed ? 1 : 0;
            out_summary->base_first_player_wr = res.baseline.first_player_wr;
            out_summary->patched_first_player_wr = res.patched.first_player_wr;
            out_summary->base_skill_wr = res.baseline.skill_wr;
            out_summary->patched_skill_wr = res.patched.skill_wr;
            out_summary->base_exploitability = res.baseline.residual_exploitability;
            out_summary->patched_exploitability = res.patched.residual_exploitability;
            out_summary->base_loss = res.base_loss;
            out_summary->patched_loss = res.patched_loss;
            std::snprintf(out_summary->red_team_status, sizeof(out_summary->red_team_status), "%s",
                          res.patched.red_team_status.c_str());
        }
        return res.gate_passed ? 0 : 2;
    } catch (const std::exception& e) {
        set_error(e.what());
        return -1;
    } catch (...) {
        set_error("Unknown exception in vd_verify_patch_file");
        return -1;
    }
}

} // extern "C"
