#pragma once

#include "verideck/core/game_concept.hpp"
#include "verideck/engine.hpp"
#include <vector>

namespace verideck::engines {

// 薄适配器：将 CCG GameEngine 桥接到 verideck::core::TwoPlayerGame 通用底座（零拷贝、零虚函数）
class CcgMatchAdapter {
public:
    static constexpr bool is_perfect_information = false;
    using State = GameState;
    using Action = verideck::Action;

    CcgMatchAdapter(const GameEngine& engine,
                    std::vector<uint16_t> deck0,
                    std::vector<uint16_t> deck1)
        : engine_(engine), deck0_(std::move(deck0)), deck1_(std::move(deck1)) {}

    State init_state(Rng& rng) const {
        return engine_.init_match(deck0_, deck1_, rng.next_u64());
    }
    uint8_t current_player(const State& st) const { return st.current_player; }
    bool is_terminal(const State& st) const { return st.game_over; }
    int8_t winner(const State& st) const { return st.winner; }
    uint32_t turn_count(const State& st) const { return st.turn_number; }
    void legal_actions(const State& st, std::vector<Action>& out) const {
        engine_.get_legal_actions(st, out);
    }
    void apply_action(State& st, const Action& act, Rng& /*rng*/) const {
        engine_.apply_action(st, act);
    }
    State determinize(const State& st, uint8_t observer, Rng& rng) const {
        return engine_.determinize_belief(st, observer, rng);
    }
    Action select_rollout_action(const State& st, const std::vector<Action>& legal, Rng& rng) const {
        return engine_.select_rollout_action(st, legal, rng);
    }
    double evaluate(const State& st, uint8_t player) const {
        return engine_.evaluate_heuristic(st, player);
    }

private:
    const GameEngine& engine_;
    std::vector<uint16_t> deck0_;
    std::vector<uint16_t> deck1_;
};

static_assert(verideck::core::TwoPlayerGame<CcgMatchAdapter>,
              "CcgMatchAdapter must satisfy verideck::core::TwoPlayerGame");
static_assert(verideck::core::HasRolloutPolicy<CcgMatchAdapter>,
              "CcgMatchAdapter must satisfy verideck::core::HasRolloutPolicy");
static_assert(!verideck::core::is_perfect_information_v<CcgMatchAdapter>,
              "CcgMatchAdapter must be imperfect-information");

} // namespace verideck::engines
