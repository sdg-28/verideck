#pragma once

#include "verideck/card_def.hpp"
#include "verideck/state.hpp"
#include <array>
#include <span>
#include <string>
#include <vector>

namespace verideck {

constexpr std::size_t NUM_HEURISTIC_FEATURES = 12;

struct HeuristicWeights {
    std::array<double, NUM_HEURISTIC_FEATURES> w{
        1.5, 0.9, 1.8, 0.25,
        0.20, 1.4, 1.2, 2.2,
        2.2, 1.6, 1.0, 1.6
    };
    double scale = 0.12;
};

HeuristicWeights load_heuristic_weights_file(const std::string& filepath);

class GameEngine {
public:
    explicit GameEngine(const CardDatabase& db, HeuristicWeights weights = HeuristicWeights{})
        : db_(db), weights_(weights) {}

    const CardDatabase& db() const { return db_; }
    const HeuristicWeights& weights() const { return weights_; }
    void set_weights(const HeuristicWeights& w) { weights_ = w; }

    GameState init_match(const std::vector<uint16_t>& deck0,
                         const std::vector<uint16_t>& deck1,
                         uint64_t seed,
                         MatchTelemetry* telemetry = nullptr) const;

    void get_legal_actions(const GameState& state, ActionList& out) const;
    void get_legal_actions(const GameState& state, std::vector<Action>& out) const;

    void apply_action(GameState& state,
                      const Action& action,
                      MatchTelemetry* telemetry = nullptr) const;

    int16_t effective_minion_atk(const GameState& state, uint8_t side, uint8_t board_idx) const;
    int16_t effective_minion_hp(const GameState& state, uint8_t side, uint8_t board_idx) const;
    bool is_minion_alive(const GameState& state, uint8_t side, uint8_t board_idx) const;
    uint8_t effective_card_cost(const GameState& state, uint8_t side, uint16_t card_id) const;

    GameState determinize(const GameState& state, uint8_t observer, Rng& sampler) const;
    GameState determinize_belief(const GameState& state, uint8_t observer, Rng& sampler) const;
    Action select_rollout_action(const GameState& state, const ActionList& legal, Rng& rng) const;
    Action select_rollout_action(const GameState& state, const std::vector<Action>& legal, Rng& rng) const;

    std::array<double, NUM_HEURISTIC_FEATURES> extract_heuristic_features(const GameState& state, uint8_t player) const;
    double evaluate_heuristic(const GameState& state, uint8_t player) const;

private:
    template <typename OutList>
    void get_legal_actions_impl(const GameState& state, OutList& out) const;
    Action select_rollout_action_span(const GameState& state, std::span<const Action> legal, Rng& rng) const;

    void start_turn(GameState& state, MatchTelemetry* telemetry) const;
    void end_turn(GameState& state, MatchTelemetry* telemetry) const;
    void start_round_alternating(GameState& state, MatchTelemetry* telemetry) const;
    void end_round_alternating(GameState& state, MatchTelemetry* telemetry) const;
    void draw_card(GameState& state, uint8_t player, MatchTelemetry* telemetry) const;
    void resolve_deaths(GameState& state, MatchTelemetry* telemetry) const;
    void check_winner(GameState& state) const;
    bool eval_condition(const GameState& state, uint8_t caster, CondCode cond, int16_t threshold) const;
    bool trigger_enemy_secrets(GameState& state,
                               uint8_t actor_side,
                               SecretTrigger trigger,
                               uint8_t actor_minion_idx,
                               MatchTelemetry* telemetry) const;
    void execute_program(GameState& state,
                         const BytecodeProgram& prog,
                         uint8_t caster,
                         int source_board_idx,
                         uint16_t source_card_id,
                         TargetSpec target_spec,
                         uint8_t target_idx,
                         MatchTelemetry* telemetry,
                         bool* spell_countered = nullptr) const;

    const CardDatabase& db_;
    HeuristicWeights weights_;
};

} // namespace verideck
