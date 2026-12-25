#pragma once

#include "verideck/core/small_vector.hpp"
#include "verideck/rng.hpp"
#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace verideck {

constexpr std::size_t MAX_DECK_SIZE  = 40;
constexpr std::size_t MAX_HAND_SIZE  = 10;
constexpr std::size_t MAX_BOARD_SIZE = 7;
constexpr std::size_t MAX_SECRETS    = 3;
constexpr uint16_t TOKEN_CARD_ID     = 0xFFFF;

constexpr uint8_t TARGET_NONE        = 0xFF;
constexpr uint8_t TARGET_ENEMY_HERO  = 0xFE;

struct MinionInstance {
    uint16_t card_id = TOKEN_CARD_ID;
    int16_t atk = 0;
    int16_t hp = 0;
    int16_t max_hp = 0;
    uint8_t keywords = 0;
    bool can_attack = false;
    bool summoned_this_turn = true;
    bool frozen = false;
    bool pending_destroy = false;
};

struct PlayerState {
    int16_t hero_hp = 20;
    int16_t max_hero_hp = 20;
    int16_t armor = 0;
    uint8_t mana = 0;
    uint8_t max_mana = 0;
    uint8_t spell_mana = 0;
    uint8_t fatigue_counter = 0;
    uint8_t evolve_points = 0;
    uint8_t discards_this_turn = 0;
    uint8_t last_turn_unspent_mana = 0;
    bool has_bonus_mana_coin = false;
    bool evolved_this_turn = false;
    bool hero_power_used = false;

    std::array<uint16_t, MAX_DECK_SIZE> deck{};
    uint8_t deck_size = 0;

    std::array<uint16_t, MAX_HAND_SIZE> hand{};
    uint8_t hand_size = 0;

    std::array<MinionInstance, MAX_BOARD_SIZE> board{};
    uint8_t board_size = 0;

    std::array<uint16_t, MAX_SECRETS> secrets{};
    uint8_t secret_size = 0;

    uint16_t graveyard_count = 0;
};

struct GameState {
    std::array<PlayerState, 2> players{};
    uint8_t current_player = 0;
    uint16_t turn_number = 1;
    bool game_over = false;
    int8_t winner = -1;
    bool infinite_loop_detected = false;
    uint8_t trigger_depth = 0;
    std::array<bool, 2> round_passed{false, false};
    uint8_t next_round_first_player = 0;
    bool first_pass_claimed = false;
    uint64_t match_uid = 0;
    uint32_t action_seq = 0;
    uint32_t stochastic_epoch = 0;
    Rng rng;
};

enum class ActionType : uint8_t {
    EndTurn = 0,
    PlayCard = 1,
    AttackMinion = 2,
    AttackHero = 3,
    UseBonusMana = 4,
    DiscardForMana = 5,
    EvolveMinion = 6,
    UseHeroPower = 7
};

struct Action {
    ActionType type = ActionType::EndTurn;
    uint8_t src_idx = 0;
    uint8_t dst_idx = TARGET_NONE;
    uint16_t card_id = TOKEN_CARD_ID;

    bool operator==(const Action& o) const {
        if (type != o.type) return false;
        if (type == ActionType::PlayCard) return card_id == o.card_id && dst_idx == o.dst_idx;
        if (type == ActionType::DiscardForMana) return card_id == o.card_id;
        return src_idx == o.src_idx && dst_idx == o.dst_idx;
    }
};

using ActionList = SmallVector<Action, 48>;

struct MatchTelemetry {
    uint64_t seed = 0;
    int8_t winner = -1;
    uint16_t total_turns = 0;
    bool infinite_loop = false;
    std::array<std::vector<uint16_t>, 2> drawn_cards;
    std::array<std::vector<uint16_t>, 2> played_cards;
    std::vector<std::string> replay_log;
    bool record_replay = false;
};

} // namespace verideck
