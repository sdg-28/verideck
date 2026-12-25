#pragma once

#include "verideck/core/game_concept.hpp"
#include "verideck/core/generic_mcts.hpp"
#include "verideck/evolution.hpp"
#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace verideck::engines {

struct GomokuRules {
    uint8_t board_size = 9;           // 棋盘边长 [5..19]
    uint8_t win_length = 5;           // 连子胜出长度 [3..6]
    bool forbid_overline = false;     // Renju 黑棋长连禁手（>= win_length + 1 判禁）
    bool forbid_double_three = false; // Renju 黑棋三三禁手（含连活三与跳活三）
    bool forbid_double_four = false;  // Renju 黑棋四四禁手（同落点形成 >=2 个冲四/活四判禁）
    uint8_t swap_rule = 0;            // 0=无交换, 1=Swap1(一手交换，仅限触发一次), 2=Pro(黑二步禁入中心5x5)
};

struct GomokuAction {
    static constexpr int16_t SWAP_ACTION = -2;
    int16_t cell = -1; // 0..(size*size-1) 或 SWAP_ACTION

    bool operator==(const GomokuAction& o) const = default;
};

struct GomokuState {
    static constexpr uint8_t MAX_DIM = 19;
    std::array<uint8_t, MAX_DIM * MAX_DIM> board{}; // 0=空, 1=黑, 2=白
    uint8_t size = 9;
    uint8_t current_player = 0;                     // 0=Seat 0, 1=Seat 1
    uint8_t player_color[2] = {1, 2};               // 默认 Seat 0 执黑(1), Seat 1 执白(2)；Swap1 后互换
    uint16_t moves_played = 0;
    bool swapped = false;                           // 防止 Swap1 无限互换死循环
    bool game_over = false;
    int8_t winner = -1;                             // 0=Seat 0, 1=Seat 1, -1=平局
};

class GomokuEngine {
public:
    static constexpr bool is_perfect_information = true;
    using State = GomokuState;
    using Action = GomokuAction;

    explicit GomokuEngine(GomokuRules rules = {});

    const GomokuRules& rules() const { return rules_; }

    State init_state(Rng& rng) const;
    uint8_t current_player(const State& st) const { return st.current_player; }
    bool is_terminal(const State& st) const { return st.game_over; }
    int8_t winner(const State& st) const { return st.winner; }
    uint32_t turn_count(const State& st) const { return st.moves_played; }
    void legal_actions(const State& st, std::vector<Action>& out) const;
    void apply_action(State& st, const Action& act, Rng& rng) const;
    State determinize(const State& st, uint8_t /*observer*/, Rng& /*rng*/) const { return st; }
    Action select_rollout_action(const State& st, const std::vector<Action>& legal, Rng& rng) const;
    double evaluate(const State& st, uint8_t player) const;

    // 公开禁手判定供单测直接验证（长连 / 四四 / 连活三 + 跳活三）
    bool is_forbidden_black_move(const State& st, int r, int c) const;

private:
    GomokuRules rules_;
    int count_dir(const State& st, int r, int c, int dr, int dc, uint8_t color) const;
    int count_fours_in_dir(const State& st, int r, int c, int dr, int dc) const;
    bool is_open_three_in_dir(const State& st, int r, int c, int dr, int dc) const;
    double score_color(const State& st, uint8_t color) const;
};

static_assert(verideck::core::TwoPlayerGame<GomokuEngine>,
              "GomokuEngine must satisfy verideck::core::TwoPlayerGame concept");
static_assert(verideck::core::HasRolloutPolicy<GomokuEngine>,
              "GomokuEngine must satisfy verideck::core::HasRolloutPolicy concept");
static_assert(verideck::core::is_perfect_information_v<GomokuEngine>,
              "GomokuEngine must be perfect-information");

RuleSweepResult run_gomoku_rule_sweep(const GomokuRules& base_rules,
                                      const std::string& param_name,
                                      const std::vector<int>& values,
                                      uint32_t games_per_value,
                                      uint32_t skill_games_per_value,
                                      uint32_t mcts_iters,
                                      uint32_t num_threads,
                                      uint64_t seed);

} // namespace verideck::engines
