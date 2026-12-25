#ifndef VERIDECK_C_API_H
#define VERIDECK_C_API_H

#include <stdint.h>

#if defined(_WIN32) || defined(__CYGWIN__)
  #if defined(VERIDECK_CAPI_EXPORTS)
    #define VERIDECK_API __declspec(dllexport)
  #elif defined(VERIDECK_CAPI_STATIC)
    #define VERIDECK_API
  #else
    #define VERIDECK_API __declspec(dllimport)
  #endif
#else
  #if defined(__GNUC__) && __GNUC__ >= 4
    #define VERIDECK_API __attribute__((visibility("default")))
  #else
    #define VERIDECK_API
  #endif
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef struct vd_engine_s vd_engine_t;
typedef struct vd_state_s vd_state_t;
typedef struct vd_agent_s vd_agent_t;

typedef struct vd_action_s {
    uint8_t type;     /* 0=EndTurn, 1=PlayCard, 2=AttackMinion, 3=AttackHero, 4=UseBonusMana, 5=DiscardForMana, 6=EvolveMinion, 7=UseHeroPower */
    uint8_t src_idx;
    uint8_t dst_idx;
    uint16_t card_id;
} vd_action_t;

typedef struct vd_patch_summary_s {
    int32_t gate_passed; /* 1=PASS, 0=FAIL */
    double base_first_player_wr;
    double patched_first_player_wr;
    double base_skill_wr;
    double patched_skill_wr;
    double base_exploitability;
    double patched_exploitability;
    double base_loss;
    double patched_loss;
    char red_team_status[64];
} vd_patch_summary_t;

/* Version and thread-local last error string (empty string if no error). */
VERIDECK_API const char* vd_version(void);
VERIDECK_API const char* vd_last_error(void);

/* Engine lifecycle */
VERIDECK_API vd_engine_t* vd_engine_create_from_file(const char* rules_path, const char* weights_json_path);
VERIDECK_API vd_engine_t* vd_engine_create_from_dsl(const char* dsl_text);
VERIDECK_API vd_engine_t* vd_engine_create_from_dsl_with_weights(const char* dsl_text, const char* weights_json_path);
VERIDECK_API void vd_engine_destroy(vd_engine_t* engine);

/* Card metadata */
VERIDECK_API uint32_t vd_engine_card_count(const vd_engine_t* engine);
VERIDECK_API const char* vd_engine_card_name(const vd_engine_t* engine, uint16_t card_id);

/* Match state lifecycle and inspection */
VERIDECK_API vd_state_t* vd_engine_init_match(
    const vd_engine_t* engine,
    const uint16_t* deck0, uint32_t len0,
    const uint16_t* deck1, uint32_t len1,
    uint64_t seed);
VERIDECK_API vd_state_t* vd_engine_init_random_match(
    const vd_engine_t* engine,
    uint32_t deck_size,
    uint64_t seed);
VERIDECK_API vd_state_t* vd_state_clone(const vd_state_t* state);
VERIDECK_API void vd_state_destroy(vd_state_t* state);

VERIDECK_API int32_t vd_state_is_over(const vd_state_t* state);
VERIDECK_API int32_t vd_state_winner(const vd_state_t* state);
VERIDECK_API int32_t vd_state_current_player(const vd_state_t* state);
VERIDECK_API uint32_t vd_state_turn(const vd_state_t* state);
VERIDECK_API int32_t vd_state_hero_hp(const vd_state_t* state, int32_t player);
VERIDECK_API int32_t vd_state_mana(const vd_state_t* state, int32_t player);
VERIDECK_API uint32_t vd_state_hand_size(const vd_state_t* state, int32_t player);
VERIDECK_API uint32_t vd_state_board_size(const vd_state_t* state, int32_t player);

/* Stepping and heuristic evaluation */
VERIDECK_API int32_t vd_engine_get_legal_actions(
    const vd_engine_t* engine,
    const vd_state_t* state,
    vd_action_t* out_actions,
    uint32_t max_actions);
VERIDECK_API int32_t vd_engine_apply_action(
    const vd_engine_t* engine,
    vd_state_t* state,
    vd_action_t action);
VERIDECK_API double vd_engine_eval_heuristic(
    const vd_engine_t* engine,
    const vd_state_t* state,
    int32_t perspective);

/* ISMCTS agent */
VERIDECK_API vd_agent_t* vd_agent_create_ismcts(
    uint32_t iterations,
    double exploration_c,
    uint32_t max_rollout_steps,
    int32_t reuse_subtree,
    int32_t use_tactical_rollout,
    int32_t use_rave,
    int32_t use_belief_determinization);
VERIDECK_API void vd_agent_destroy(vd_agent_t* agent);
VERIDECK_API void vd_agent_reset(vd_agent_t* agent);
VERIDECK_API int32_t vd_agent_choose_action(
    vd_agent_t* agent,
    const vd_engine_t* engine,
    const vd_state_t* state,
    uint64_t rng_seed,
    vd_action_t* out_action);
VERIDECK_API void vd_agent_stats(
    const vd_agent_t* agent,
    uint64_t* out_searches,
    uint64_t* out_hits,
    uint64_t* out_reused_visits);

/* CI Patch verification gate (returns 0=PASS, 2=FAIL/REGRESSION, -1=ERROR) */
VERIDECK_API int32_t vd_verify_patch_file(
    const char* rules_path,
    const char* patch_json_path,
    uint32_t games,
    uint32_t iters,
    uint32_t threads,
    uint64_t seed,
    int32_t run_red_team,
    vd_patch_summary_t* out_summary);

#ifdef __cplusplus
}
#endif

#endif /* VERIDECK_C_API_H */
