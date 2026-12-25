#pragma once
#include "verideck/engine.hpp"
#include <cstdint>
#include <utility>
#include <vector>

namespace verideck {

class Agent {
public:
    virtual ~Agent() = default;
    virtual Action choose_action(const GameEngine& engine, const GameState& state, Rng& rng) = 0;
};

class RandomAgent final : public Agent {
public:
    Action choose_action(const GameEngine& engine, const GameState& state, Rng& rng) override;
};

class HeuristicAgent final : public Agent {
public:
    Action choose_action(const GameEngine& engine, const GameState& state, Rng& rng) override;
};

struct ISMCTSConfig {
    uint32_t iterations = 200;
    double exploration_c = 1.414;
    uint32_t max_rollout_steps = 40;
    bool use_tactical_rollout = true;
    bool use_rave = true;
    bool use_belief_determinization = true;
    double rave_bias = 0.50;
    uint32_t grave_ref_visits = 16;
    bool reuse_subtree = true;
};

namespace detail {
struct PooledISNode {
    Action incoming_action{};
    uint8_t player_just_moved = 0;
    int32_t parent = -1;
    int32_t first_child = -1;
    int32_t next_sibling = -1;
    uint32_t visits = 0;
    uint32_t avail_count = 0;
    double total_reward = 0.0;
    double prior_q = 0.5;
    uint32_t amaf_visits = 0;
    double amaf_reward = 0.0;
};
} // namespace detail

class ISMCTSAgent final : public Agent {
public:
    explicit ISMCTSAgent(ISMCTSConfig config = {}) : config_(config) {}
    Action choose_action(const GameEngine& engine, const GameState& state, Rng& rng) override;

    void reset_tree();
    uint64_t total_searches() const noexcept { return total_searches_; }
    uint64_t subtree_hits() const noexcept { return subtree_hits_; }
    uint64_t subtree_reused_visits() const noexcept { return subtree_reused_visits_; }

private:
    void compact_subtree(int32_t new_root_idx);

    ISMCTSConfig config_;
    std::vector<detail::PooledISNode> pool_;
    std::vector<detail::PooledISNode> next_pool_;
    std::vector<std::pair<int32_t, int32_t>> compact_stack_;
    const GameEngine* cached_engine_ = nullptr;
    uint64_t cached_match_uid_ = 0;
    uint32_t cached_expected_seq_ = 0;
    uint32_t cached_stochastic_epoch_ = 0;
    uint16_t cached_turn_ = 0;
    uint8_t cached_observer_ = 255;
    bool has_cached_root_ = false;
    uint64_t total_searches_ = 0;
    uint64_t subtree_hits_ = 0;
    uint64_t subtree_reused_visits_ = 0;
};

} // namespace verideck
