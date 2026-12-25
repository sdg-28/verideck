#pragma once

#include "verideck/rng.hpp"
#include <concepts>
#include <cstdint>
#include <vector>

namespace verideck::core {

// 零虚函数开销的 C++20 通用双人博弈引擎接口概念（覆盖卡牌、棋类、战棋等）
template <typename Engine>
concept TwoPlayerGame = requires(const Engine& eng,
                                 typename Engine::State& st,
                                 const typename Engine::State& cst,
                                 const typename Engine::Action& act,
                                 std::vector<typename Engine::Action>& acts,
                                 uint8_t player,
                                 Rng& rng) {
    typename Engine::State;
    typename Engine::Action;

    { eng.init_state(rng) } -> std::same_as<typename Engine::State>;
    { eng.current_player(cst) } -> std::convertible_to<uint8_t>;
    { eng.is_terminal(cst) } -> std::convertible_to<bool>;
    { eng.winner(cst) } -> std::convertible_to<int8_t>;       // 0=P0, 1=P1, -1=平局
    { eng.turn_count(cst) } -> std::convertible_to<uint32_t>;
    { eng.legal_actions(cst, acts) } -> std::same_as<void>;
    { eng.apply_action(st, act, rng) } -> std::same_as<void>;
    { eng.determinize(cst, player, rng) } -> std::same_as<typename Engine::State>;
    { eng.evaluate(cst, player) } -> std::convertible_to<double>; // [0.0, 1.0]
};

// 检测引擎是否显式声明为完美信息博弈（仅完美信息博弈允许直探 root_state 做确定性必胜短路）
template <typename Engine>
constexpr bool is_perfect_information_v = []() constexpr {
    if constexpr (requires { { Engine::is_perfect_information } -> std::convertible_to<bool>; }) {
        return static_cast<bool>(Engine::is_perfect_information);
    } else {
        return false;
    }
}();

// v2.2 可选战术 Rollout 策略概念：满足此概念的引擎可为通用 IS-MCTS 提供零拷贝轻量化战术模拟步
template <typename Engine>
concept HasRolloutPolicy = TwoPlayerGame<Engine> &&
    requires(const Engine& eng,
             const typename Engine::State& cst,
             const std::vector<typename Engine::Action>& legal,
             Rng& rng) {
        { eng.select_rollout_action(cst, legal, rng) } -> std::same_as<typename Engine::Action>;
    };

} // namespace verideck::core
