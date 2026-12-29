#include "verideck/c_api.h"
#include "verideck/core/generic_mcts.hpp"
#include "verideck/core/stats_and_solvers.hpp"
#include "verideck/dsl_parser.hpp"
#include "verideck/engine.hpp"
#include "verideck/engines/ccg_adapter.hpp"
#include "verideck/engines/gomoku_engine.hpp"
#include "verideck/evolution.hpp"
#include "verideck/ismcts.hpp"
#include "verideck/patch.hpp"

#include <cmath>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

using namespace verideck;

#define VERIDECK_CHECK(cond)                                                              \
    do {                                                                                  \
        if (!(cond)) {                                                                    \
            std::cerr << "[FAIL] " << __FILE__ << ":" << __LINE__ << " (" #cond ")\n";    \
            std::exit(1);                                                                 \
        }                                                                                 \
    } while (0)

namespace {

void test_dsl_conditions_and_validation() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "All Conds" {
            type: spell, cost: 1, target: enemy_any
            on_play: {
                if (self_hp <= 20) { damage(target, 1) }
                if (self_hp >= 10) { damage(target, 1) }
                if (enemy_hp <= 20) { damage(target, 1) }
                if (enemy_hp >= 1) { damage(target, 1) }
                if (self_board <= 5) { damage(target, 1) }
                if (enemy_board <= 5) { damage(target, 1) }
                if (hand_count <= 8) { damage(target, 1) }
                if (mana_left <= 10) { damage(target, 1) }
            }
        }
        card "Taunt Wall" {
            type: minion, cost: 1, atk: 1, hp: 4
            keywords: [taunt]
        }
        card "Assassin" {
            type: spell, cost: 1, target: enemy_minion
            on_play: { destroy(target) }
        }
    )";
    CardDatabase db = DslParser::parse_source(src);
    VERIDECK_CHECK(db.size() == 3);
    VERIDECK_CHECK(db.get(0).target_spec == TargetSpec::EnemyAny);
    VERIDECK_CHECK(db.get(1).has_keyword(Keyword::Taunt));
    VERIDECK_CHECK(db.get(2).target_spec == TargetSpec::EnemyMinion);

    auto expect_throw = [](const std::string& bad_src) {
        bool threw = false;
        try {
            (void)DslParser::parse_source(bad_src);
        } catch (const std::runtime_error&) {
            threw = true;
        }
        VERIDECK_CHECK(threw);
    };

    expect_throw("card \"Bad\" { unknown_field: 1 }");
    expect_throw("game { hero_hp: 20 }"); // 0 cards
    expect_throw("card \"NegCost\" { type: spell, cost: -1 }");
    expect_throw("card \"ZeroHp\" { type: minion, cost: 1, atk: 1, hp: 0 }");
    expect_throw("card \"NoTarget\" { type: spell, cost: 1, on_play: { damage(target, 2) } }");
    expect_throw("card \"DeathTarget\" { type: minion, cost: 1, atk: 1, hp: 1, on_death: { damage(target, 2) } }");
    expect_throw("game { max_hand: 11 } card \"X\" { type: spell, cost: 1 }");
    expect_throw("card \"Dup\" { type: spell, cost: 1 } card \"Dup\" { type: spell, cost: 2 }");
    expect_throw("card \"DupTrig\" { type: spell, cost: 1, on_play: { draw(self, 1) }, on_play: { draw(self, 1) } }");
    std::cout << "[PASS] test_dsl_conditions_and_validation\n";
}

void test_targeted_spell_and_condition_branch() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 1, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Cond Bolt" {
            type: spell, cost: 1, target: enemy_any
            on_play: {
                damage(target, 3)
                if (self_hp <= 10) {
                    damage(target, 4)
                }
            }
        }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck(10, 0);
    GameState st = engine.init_match(deck, deck, 123);

    std::vector<Action> acts;
    engine.get_legal_actions(st, acts);
    bool played = false;
    for (const auto& a : acts) {
        if (a.type == ActionType::PlayCard && a.dst_idx == TARGET_ENEMY_HERO) {
            engine.apply_action(st, a);
            played = true;
            break;
        }
    }
    VERIDECK_CHECK(played);
    VERIDECK_CHECK(st.players[1].hero_hp == 17);

    st.players[0].hero_hp = 10;
    st.players[0].mana = 1;
    engine.get_legal_actions(st, acts);
    for (const auto& a : acts) {
        if (a.type == ActionType::PlayCard && a.dst_idx == TARGET_ENEMY_HERO) {
            engine.apply_action(st, a);
            break;
        }
    }
    VERIDECK_CHECK(st.players[1].hero_hp == 10);
    std::cout << "[PASS] test_targeted_spell_and_condition_branch\n";
}

void test_keywords_taunt_rush_charge_lifesteal() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 0, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Taunt" { type: minion, cost: 1, atk: 1, hp: 3, keywords: [taunt] }
        card "RushLS" { type: minion, cost: 1, atk: 2, hp: 3, keywords: [rush, lifesteal] }
        card "DrainSpell" { type: spell, cost: 1, target: enemy_any, keywords: [lifesteal], on_play: { damage(target, 3) } }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> d0 = {1, 2, 1, 2};
    std::vector<uint16_t> d1 = {0, 0, 0, 0};
    GameState st = engine.init_match(d0, d1, 42);

    st.players[0].hero_hp = 12;
    st.players[0].board_size = 1;
    st.players[0].board[0] = {1, 2, 3, 3, Keyword::Rush | Keyword::Lifesteal, true, true};
    st.players[1].board_size = 1;
    st.players[1].board[0] = {0, 1, 3, 3, Keyword::Taunt, false, false};

    std::vector<Action> acts;
    engine.get_legal_actions(st, acts);
    bool has_hero_attack = false;
    bool has_minion_attack = false;
    for (const auto& a : acts) {
        if (a.type == ActionType::AttackHero) has_hero_attack = true;
        if (a.type == ActionType::AttackMinion && a.dst_idx == 0) has_minion_attack = true;
    }
    VERIDECK_CHECK(!has_hero_attack);
    VERIDECK_CHECK(has_minion_attack);

    engine.apply_action(st, {ActionType::AttackMinion, 0, 0, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.players[0].hero_hp == 14);
    VERIDECK_CHECK(st.players[1].board[0].hp == 1);

    st.players[0].hand[0] = 2;
    st.players[0].hand_size = 1;
    st.players[0].mana = 1;
    engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_ENEMY_HERO, 2});
    VERIDECK_CHECK(st.players[0].hero_hp == 17);
    VERIDECK_CHECK(st.players[1].hero_hp == 17);
    std::cout << "[PASS] test_keywords_taunt_rush_charge_lifesteal\n";
}

void test_infinite_loop_guard() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 1, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0, max_trigger_depth: 8 }
        card "Infinite Phoenix" {
            type: minion, cost: 1, atk: 1, hp: 1
            on_death: {
                summon_self()
                damage_all_minions(5)
            }
        }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck(10, 0);
    GameState st = engine.init_match(deck, deck, 7);

    st.players[0].board_size = 1;
    st.players[0].board[0] = {0, 1, 0, 1, 0, false, false};
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.infinite_loop_detected);
    std::cout << "[PASS] test_infinite_loop_guard\n";
}

void test_exclude_self_aoe_and_buff() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 0, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Bahamut" {
            type: minion, cost: 1, atk: 8, hp: 8
            on_play: { damage_other_minions(8) }
        }
        card "Captain" {
            type: minion, cost: 1, atk: 2, hp: 3
            on_play: { buff_other_friendly_minions(1, 1) }
        }
        card "Footman" {
            type: minion, cost: 1, atk: 2, hp: 2
        }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck = {0, 1, 2, 2, 2};
    GameState st = engine.init_match(deck, deck, 11);

    st.players[0].board_size = 1;
    st.players[0].board[0] = {2, 2, 2, 2, 0, false, true};
    st.players[0].hand[0] = 1;
    st.players[0].hand_size = 1;
    st.players[0].mana = 2;
    engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 1});
    VERIDECK_CHECK(st.players[0].board_size == 2);
    VERIDECK_CHECK(st.players[0].board[0].atk == 3 && st.players[0].board[0].hp == 3);
    VERIDECK_CHECK(st.players[0].board[1].atk == 2 && st.players[0].board[1].hp == 3);

    st.players[1].board_size = 1;
    st.players[1].board[0] = {2, 2, 2, 2, 0, false, false};
    st.players[0].hand[0] = 0;
    st.players[0].hand_size = 1;
    st.players[0].mana = 1;
    engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 0});
    VERIDECK_CHECK(st.players[0].board_size == 1);
    VERIDECK_CHECK(st.players[0].board[0].card_id == 0 && st.players[0].board[0].hp == 8);
    VERIDECK_CHECK(st.players[1].board_size == 0);
    std::cout << "[PASS] test_exclude_self_aoe_and_buff\n";
}

void test_mid_program_death_and_max_turns() {
    const std::string src = R"(
        game { hero_hp: 2, starting_hand: 0, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0, max_turns: 3 }
        card "Suicide Heal" {
            type: spell, cost: 1
            on_play: {
                damage(self_hero, 5)
                heal(self_hero, 10)
            }
        }
        card "Filler" { type: minion, cost: 9, atk: 1, hp: 1 }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck(12, 1);
    GameState st = engine.init_match(deck, deck, 5);

    st.players[0].hand[0] = 0;
    st.players[0].hand_size = 1;
    st.players[0].mana = 1;
    engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 0});
    VERIDECK_CHECK(st.game_over);
    VERIDECK_CHECK(st.winner == 1);
    VERIDECK_CHECK(st.players[0].hero_hp <= 0);

    GameState st2 = engine.init_match(deck, deck, 9);
    while (!st2.game_over) {
        engine.apply_action(st2, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    }
    VERIDECK_CHECK(st2.turn_number == 3);
    std::cout << "[PASS] test_mid_program_death_and_max_turns\n";
}

void test_zero_atk_buff_and_negative_buff_clamp() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 0, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Egg" { type: minion, cost: 1, atk: 0, hp: 2 }
        card "Boost" { type: spell, cost: 1, target: friendly_minion, on_play: { buff(target, 2, 0) } }
        card "Curse" { type: spell, cost: 1, target: enemy_minion, on_play: { buff(target, -5, 0) } }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck(10, 0);
    GameState st = engine.init_match(deck, deck, 15);

    st.players[0].board_size = 1;
    st.players[0].board[0] = {0, 0, 2, 2, 0, true, false};
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    st.players[0].hand[0] = 1;
    st.players[0].hand_size = 1;
    st.players[0].mana = 2;
    engine.apply_action(st, {ActionType::PlayCard, 0, 0, 1});
    VERIDECK_CHECK(st.players[0].board[0].atk == 2);
    std::vector<Action> acts;
    engine.get_legal_actions(st, acts);
    bool can_hit_hero = false;
    for (const auto& a : acts) {
        if (a.type == ActionType::AttackHero && a.src_idx == 0) can_hit_hero = true;
    }
    VERIDECK_CHECK(can_hit_hero);

    st.players[1].board_size = 1;
    st.players[1].board[0] = {0, 2, 3, 3, 0, false, false};
    st.players[0].hand[0] = 2;
    st.players[0].hand_size = 1;
    engine.apply_action(st, {ActionType::PlayCard, 0, 0, 2});
    VERIDECK_CHECK(st.players[1].board[0].atk == 0);
    std::cout << "[PASS] test_zero_atk_buff_and_negative_buff_clamp\n";
}

void test_evolution_small_pool_and_crn() {
    const std::string src = R"(
        game { hero_hp: 15, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "A" { type: minion, cost: 1, atk: 2, hp: 2 }
        card "B" { type: minion, cost: 2, atk: 3, hp: 3 }
        card "C" { type: spell, cost: 2, target: enemy_any, on_play: { damage(target, 3) } }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);

    EvolutionConfig cfg;
    cfg.population_size = 1;
    cfg.generations = 3;
    cfg.deck_size = 20;
    cfg.max_copies = 2;
    cfg.matrix_games_per_pair = 2;
    cfg.matrix_ismcts_iters = 5;
    cfg.num_threads = 1;
    EvolutionResult evo = run_deck_evolution(engine, cfg, 42);
    VERIDECK_CHECK(!evo.top_decks.empty());
    VERIDECK_CHECK(evo.top_decks[0].cards.size() == 6);

    auto abl = run_card_ablation(engine, 6, 4, 5, 1, 88888ULL);
    auto sw = run_cost_sweep(db, 1, 6, 4, 5, 1, 88888ULL);
    bool matched = false;
    for (const auto& pt : sw.points) {
        if (pt.cost == db.get(1).cost) {
            VERIDECK_CHECK(std::abs(pt.ablation_delta - abl[1]) < 1e-12);
            matched = true;
        }
    }
    VERIDECK_CHECK(matched);

    CardDatabase db_zero = db;
    db_zero.cards[0].cost = 0;
    auto sw0 = run_cost_sweep(db_zero, 0, 6, 2, 5, 1, 88888ULL);
    VERIDECK_CHECK(!sw0.points.empty() && sw0.points[0].cost == 0);
    std::cout << "[PASS] test_evolution_small_pool_and_crn\n";
}

void test_end_turn_mana_clear_and_coin_discipline() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 1, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 1 }
        card "Expensive" { type: minion, cost: 5, atk: 5, hp: 5 }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck(10, 0);
    GameState st = engine.init_match(deck, deck, 33);

    VERIDECK_CHECK(st.players[0].mana == 1);
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.current_player == 1);
    VERIDECK_CHECK(st.players[0].mana == 0);

    VERIDECK_CHECK(st.players[1].has_bonus_mana_coin);
    HeuristicAgent heur;
    Rng rng(99);
    Action act = heur.choose_action(engine, st, rng);
    VERIDECK_CHECK(act.type == ActionType::EndTurn);
    std::cout << "[PASS] test_end_turn_mana_clear_and_coin_discipline\n";
}

void test_compound_conditions_and_or() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 0, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Compound Spell" {
            type: spell, cost: 1, target: enemy_any
            on_play: {
                if (self_hp <= 10 && enemy_hp >= 15 || self_board >= 2 && mana_left >= 2) {
                    damage(target, 5)
                }
            }
        }
        card "Filler" { type: minion, cost: 1, atk: 1, hp: 1 }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck(10, 1);

    {
        GameState st = engine.init_match(deck, deck, 101);
        st.players[0].hero_hp = 10;
        st.players[0].hand[0] = 0; st.players[0].hand_size = 1; st.players[0].mana = 1;
        engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_ENEMY_HERO, 0});
        VERIDECK_CHECK(st.players[1].hero_hp == 15);
    }
    {
        GameState st = engine.init_match(deck, deck, 102);
        st.players[0].board_size = 1;
        st.players[0].board[0] = {1, 1, 1, 1, 0, false, false};
        st.players[0].hand[0] = 0; st.players[0].hand_size = 1; st.players[0].mana = 1;
        engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_ENEMY_HERO, 0});
        VERIDECK_CHECK(st.players[1].hero_hp == 20);
    }
    {
        GameState st = engine.init_match(deck, deck, 103);
        st.players[0].board_size = 2;
        st.players[0].board[0] = {1, 1, 1, 1, 0, false, false};
        st.players[0].board[1] = {1, 1, 1, 1, 0, false, false};
        st.players[0].hand[0] = 0; st.players[0].hand_size = 1; st.players[0].mana = 3;
        engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_ENEMY_HERO, 0});
        VERIDECK_CHECK(st.players[1].hero_hp == 15);
    }
    std::cout << "[PASS] test_compound_conditions_and_or\n";
}

void test_alternating_turns_and_initiative() {
    const std::string src = R"(
        game {
            hero_hp: 20, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10,
            second_player_extra_draw: 0, second_player_bonus_mana: 0,
            turn_mode: alternating
        }
        card "Spark" { type: spell, cost: 1, target: enemy_any, on_play: { damage(target, 1) } }
    )";
    CardDatabase db = DslParser::parse_source(src);
    VERIDECK_CHECK(db.rules.turn_mode == TurnMode::Alternating);
    GameEngine engine(db);
    std::vector<uint16_t> deck(12, 0);
    GameState st = engine.init_match(deck, deck, 55);

    VERIDECK_CHECK(st.turn_number == 1);
    VERIDECK_CHECK(st.current_player == 0);
    VERIDECK_CHECK(st.players[0].mana == 1 && st.players[1].mana == 1);
    VERIDECK_CHECK(st.players[0].hand_size == 3 && st.players[1].hand_size == 3);

    engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_ENEMY_HERO, 0});
    VERIDECK_CHECK(st.players[1].hero_hp == 19);
    VERIDECK_CHECK(st.current_player == 1);
    VERIDECK_CHECK(st.turn_number == 1);

    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.round_passed[1] && !st.round_passed[0]);
    VERIDECK_CHECK(st.next_round_first_player == 1);
    VERIDECK_CHECK(st.current_player == 0);
    VERIDECK_CHECK(st.turn_number == 1);

    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.turn_number == 2);
    VERIDECK_CHECK(st.current_player == 1);
    VERIDECK_CHECK(st.players[0].mana == 2 && st.players[1].mana == 2);
    std::cout << "[PASS] test_alternating_turns_and_initiative\n";
}

void test_discard_for_mana_and_discard_op() {
    const std::string src = R"(
        game {
            hero_hp: 20, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10,
            second_player_extra_draw: 0, second_player_bonus_mana: 0,
            turn_mode: alternating, discard_for_mana: 1
        }
        card "Mind Rip" { type: spell, cost: 2, on_play: { discard(enemy, 1) } }
        card "Expensive" { type: minion, cost: 6, atk: 5, hp: 5 }
    )";
    CardDatabase db = DslParser::parse_source(src);
    VERIDECK_CHECK(db.rules.discard_for_mana == 1);
    GameEngine engine(db);
    std::vector<uint16_t> d0(10, 0);
    std::vector<uint16_t> d1(10, 1);
    GameState st = engine.init_match(d0, d1, 77);

    VERIDECK_CHECK(st.current_player == 0 && st.players[0].mana == 1 && st.players[0].hand_size == 3);
    engine.apply_action(st, {ActionType::DiscardForMana, 0, TARGET_NONE, 0});
    VERIDECK_CHECK(st.current_player == 0);
    VERIDECK_CHECK(st.players[0].mana == 2 && st.players[0].hand_size == 2);

    uint8_t opp_hand_before = st.players[1].hand_size;
    engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 0});
    VERIDECK_CHECK(st.players[1].hand_size == opp_hand_before - 1);
    VERIDECK_CHECK(st.current_player == 1);

    HeuristicAgent heur;
    Rng rng(123);
    Action act = heur.choose_action(engine, st, rng);
    VERIDECK_CHECK(act.type == ActionType::EndTurn);
    std::cout << "[PASS] test_discard_for_mana_and_discard_op\n";
}

void test_faction_deck_constraints() {
    const std::string src = R"(
        game {
            hero_hp: 15, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10,
            second_player_extra_draw: 0, second_player_bonus_mana: 0,
            max_factions: 2
        }
        card "Pyro 1" { type: minion, faction: "pyro", cost: 1, atk: 2, hp: 2 }
        card "Pyro 2" { type: spell,  faction: "pyro", cost: 2, target: enemy_any, on_play: { damage(target, 3) } }
        card "Hydro 1" { type: minion, faction: "hydro", cost: 2, atk: 2, hp: 3 }
        card "Hydro 2" { type: spell,  faction: "hydro", cost: 2, on_play: { heal(self_hero, 3) } }
        card "Cryo 1" { type: minion, faction: "cryo", cost: 2, atk: 3, hp: 2 }
        card "Cryo 2" { type: spell,  faction: "cryo", cost: 2, target: enemy_any, on_play: { damage(target, 2) } }
        card "Electro 1" { type: minion, faction: "electro", cost: 1, atk: 2, hp: 1, keywords: [charge] }
        card "Neutral 1" { type: minion, cost: 1, atk: 1, hp: 2 }
        card "Neutral 2" { type: spell, cost: 1, on_play: { draw(self, 1) } }
    )";
    CardDatabase db = DslParser::parse_source(src);
    VERIDECK_CHECK(db.rules.max_factions == 2);
    GameEngine engine(db);

    auto count_non_neutral_factions = [&](const std::vector<uint16_t>& deck) -> std::size_t {
        std::set<uint8_t> fs;
        for (uint16_t cid : deck) {
            uint8_t fid = db.get(cid).faction_id;
            if (fid != 0) fs.insert(fid);
        }
        return fs.size();
    };

    Rng rng(2026);
    for (int i = 0; i < 30; ++i) {
        auto d = build_legal_random_deck(db, 10, 2, rng);
        VERIDECK_CHECK(d.size() == 10);
        VERIDECK_CHECK(count_non_neutral_factions(d) <= 2);
    }

    EvolutionConfig cfg;
    cfg.population_size = 8;
    cfg.generations = 4;
    cfg.deck_size = 10;
    cfg.max_copies = 2;
    cfg.top_decks_for_matrix = 4;
    cfg.matrix_games_per_pair = 2;
    cfg.matrix_ismcts_iters = 5;
    cfg.num_threads = 2;
    EvolutionResult evo = run_deck_evolution(engine, cfg, 99);
    VERIDECK_CHECK(!evo.top_decks.empty());
    for (const auto& td : evo.top_decks) {
        VERIDECK_CHECK(count_non_neutral_factions(td.cards) <= 2);
    }
    std::cout << "[PASS] test_faction_deck_constraints\n";
}

void test_alternating_heuristic_2ply_and_pass_mana_clear() {
    const std::string src = R"(
        game {
            hero_hp: 20, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10
            second_player_extra_draw: 0, second_player_bonus_mana: 1, max_turns: 20
            turn_mode: alternating, discard_for_mana: 1, max_discards_per_turn: 1
        }
        card "Two Drop" { type: minion, cost: 2, atk: 3, hp: 3 }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck(10, 0);
    GameState st = engine.init_match(deck, deck, 501);

    // P0 有 1 费与 3 张 2 费手牌，调和 1 张可立刻解锁打出 2 费 3/3 随从，HeuristicAgent 必须选择 DiscardForMana 而非直接 EndTurn
    HeuristicAgent ha;
    Rng rng(777);
    Action a0 = ha.choose_action(engine, st, rng);
    VERIDECK_CHECK(a0.type == ActionType::DiscardForMana);
    engine.apply_action(st, a0);
    VERIDECK_CHECK(st.players[0].discards_this_turn == 1);

    // 已达 max_discards_per_turn=1 上限，不能再次调和
    std::vector<Action> acts;
    engine.get_legal_actions(st, acts);
    bool has_tune = false;
    for (const auto& a : acts) if (a.type == ActionType::DiscardForMana) has_tune = true;
    VERIDECK_CHECK(!has_tune);

    // P0 宣告结束回合后，P0 剩余法力必须立刻清零
    st.players[0].mana = 2;
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.round_passed[0]);
    VERIDECK_CHECK(st.players[0].mana == 0);
    std::cout << "[PASS] test_alternating_heuristic_2ply_and_pass_mana_clear\n";
}

void test_small_faction_equal_length_and_ablation() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 3, max_hand: 8, max_board: 5, max_mana: 8, max_factions: 3 }
        card "N1" { type: minion, cost: 1, atk: 1, hp: 2 }
        card "N2" { type: minion, cost: 2, atk: 2, hp: 2 }
        card "N3" { type: minion, cost: 2, atk: 2, hp: 3 }
        card "N4" { type: minion, cost: 3, atk: 3, hp: 3 }
        card "N5" { type: minion, cost: 3, atk: 3, hp: 4 }
        card "SoloA" { type: minion, faction: "anemo", cost: 2, atk: 2, hp: 3 }
        card "SoloG" { type: minion, faction: "geo", cost: 3, atk: 3, hp: 4 }
        card "E1" { type: minion, faction: "electro", cost: 2, atk: 2, hp: 2 }
        card "E2" { type: minion, faction: "electro", cost: 3, atk: 3, hp: 3 }
        card "P1" { type: minion, faction: "pyro", cost: 1, atk: 2, hp: 1 }
        card "P2" { type: minion, faction: "pyro", cost: 2, atk: 3, hp: 2 }
        card "P3" { type: minion, faction: "pyro", cost: 3, atk: 4, hp: 3 }
        card "P4" { type: minion, faction: "pyro", cost: 4, atk: 5, hp: 4 }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    Rng rng(808);
    // 即使存在单卡小阵营 (anemo/geo)，随机合法建组也必须始终凑满 20 张且 <= 3 阵营
    for (int i = 0; i < 60; ++i) {
        auto d = build_legal_random_deck(db, 20, 2, rng);
        VERIDECK_CHECK(d.size() == 20);
        std::set<uint8_t> fs;
        for (uint16_t cid : d) {
            if (db.get(cid).faction_id != 0) fs.insert(db.get(cid).faction_id);
        }
        VERIDECK_CHECK(fs.size() <= 3);
    }
    // 单卡阵营消融不应崩溃且返回合法区间
    auto deltas = run_card_ablation(engine, 20, 4, 8, 1, 909);
    VERIDECK_CHECK(deltas.size() == db.size());
    for (double d : deltas) VERIDECK_CHECK(d >= -0.5 && d <= 0.5);
    std::cout << "[PASS] test_small_faction_equal_length_and_ablation\n";
}

void test_v13_combat_keywords_and_freeze() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Shield Bearer" { type: minion, cost: 1, atk: 1, hp: 2, keywords: [divine_shield] }
        card "Venom Fang" { type: minion, cost: 1, atk: 1, hp: 5, keywords: [deathtouch, charge] }
        card "Trample Beast" {
            type: minion, cost: 1, atk: 6, hp: 6, keywords: [trample, charge]
            on_attack: { armor(self, 2) }
        }
        card "Frost Bolt" {
            type: spell, cost: 1, target: enemy_minion
            on_play: { freeze(target) }
        }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> d0 = {1, 2, 3, 0, 1, 2};
    std::vector<uint16_t> d1 = {0, 0, 0, 0, 0, 0};
    GameState st = engine.init_match(d0, d1, 616);

    // 构造精确场面：P1 放一个带圣盾的 1/2，P0 放剧毒 1/5
    st.players[1].board_size = 1;
    st.players[1].board[0] = {0, 1, 2, 2, Keyword::DivineShield, false, false, false};
    st.players[0].board_size = 2;
    st.players[0].board[0] = {1, 1, 5, 5, Keyword::Deathtouch | Keyword::Charge, true, false, false};
    st.players[0].board[1] = {2, 6, 6, 6, Keyword::Trample | Keyword::Charge, true, false, false};

    // 剧毒撞圣盾：破盾，不死，不扣血
    engine.apply_action(st, {ActionType::AttackMinion, 0, 0, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.players[1].board_size == 1);
    VERIDECK_CHECK(st.players[1].board[0].hp == 2);
    VERIDECK_CHECK((st.players[1].board[0].keywords & Keyword::DivineShield) == 0);

    // 践踏 6/6 撞 1/2（无圣盾）：触发 on_attack 护甲 +2，溢出 4 点伤害穿透至敌方英雄
    engine.apply_action(st, {ActionType::AttackMinion, 1, 0, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.players[0].armor == 2);
    VERIDECK_CHECK(st.players[1].board_size == 0);
    VERIDECK_CHECK(st.players[1].hero_hp == 16);

    // 护甲先吸收伤害
    st.players[0].hero_hp = 20;
    st.players[0].armor = 2;
    st.players[1].board_size = 1;
    st.players[1].board[0] = {0, 5, 2, 2, Keyword::None, true, false, false};
    st.current_player = 1;
    engine.apply_action(st, {ActionType::AttackHero, 0, TARGET_ENEMY_HERO, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.players[0].armor == 0);
    VERIDECK_CHECK(st.players[0].hero_hp == 17);

    // 冻结目标后下回合无法攻击，回合末解冻
    st.current_player = 0;
    st.players[0].mana = 5;
    st.players[0].hand[0] = 3; // Frost Bolt
    st.players[0].hand_size = 1;
    engine.apply_action(st, {ActionType::PlayCard, 0, 0, 3});
    VERIDECK_CHECK(st.players[1].board[0].frozen);
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.current_player == 1);
    VERIDECK_CHECK(!st.players[1].board[0].can_attack);
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(!st.players[1].board[0].frozen);
    std::cout << "[PASS] test_v13_combat_keywords_and_freeze\n";
}

void test_v13_spell_mana_evolve_and_hero_power() {
    const std::string src = R"(
        game {
            hero_hp: 20, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10
            second_player_extra_draw: 0, second_player_bonus_mana: 0
            max_spell_mana: 3, evolve_points: 2, evolve_unlock_turn: 2, second_player_extra_evolve: 1
            hero_power_cost: 2, hero_power: { damage(enemy_hero, 1) }
        }
        card "Ramp" {
            type: spell, cost: 2
            on_play: {
                gain_max_mana(self, 1)
                if (turn >= 2 && graveyard >= 1) { armor(self, 2) }
            }
        }
        card "Bear" { type: minion, cost: 2, atk: 2, hp: 2 }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    std::vector<uint16_t> deck(10, 0);
    GameState st = engine.init_match(deck, deck, 717);

    // P0 第 1 回合 1 费不花直接结束 -> 储存 1 点法术法力
    VERIDECK_CHECK(st.players[0].evolve_points == 2);
    VERIDECK_CHECK(st.players[1].evolve_points == 3);
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.players[0].spell_mana == 1);
    // P1 第 1 回合可直接进化（evolve_unlock_turn=2 且有额外进化点，提前 1 回合解锁）
    st.players[1].board_size = 1;
    st.players[1].board[0] = {1, 2, 2, 2, Keyword::None, false, true, false};
    engine.apply_action(st, {ActionType::EvolveMinion, 0, TARGET_NONE, 1});
    VERIDECK_CHECK(st.players[1].evolve_points == 2);
    VERIDECK_CHECK(st.players[1].board[0].atk == 4 && st.players[1].board[0].hp == 4);
    VERIDECK_CHECK(st.players[1].board[0].can_attack);

    // 回到 P0 第 2 回合：2 费常规法力 + 1 点法术法力 -> 用 2 费法术先扣法术法力(1)再扣常规法力(1)，余 1 费且 max_mana 变 3，同时触发 turn>=2 && graveyard>=1 加 2 甲
    engine.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.turn_number == 2 && st.current_player == 0);
    st.players[0].hand[0] = 0; // Ramp (cost 2)
    engine.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 0});
    VERIDECK_CHECK(st.players[0].spell_mana == 0);
    VERIDECK_CHECK(st.players[0].mana == 1);
    VERIDECK_CHECK(st.players[0].max_mana == 3);
    VERIDECK_CHECK(st.players[0].armor == 2);

    // 英雄技能测试
    st.players[0].mana = 2;
    engine.apply_action(st, {ActionType::UseHeroPower, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.players[0].hero_power_used);
    VERIDECK_CHECK(st.players[0].mana == 0);
    VERIDECK_CHECK(st.players[1].hero_hp == 19);

    // 校验重复 faction 报错
    bool dup_threw = false;
    try {
        DslParser::parse_source(R"(card "Bad" { type: spell, faction: "a", faction: "b", cost: 1 })");
    } catch (const std::exception&) {
        dup_threw = true;
    }
    VERIDECK_CHECK(dup_threw);
    std::cout << "[PASS] test_v13_spell_mana_evolve_and_hero_power\n";
}

void test_v14_rule_normalized_heuristic_and_phase_exact_ramp() {
    // 1. Standard 模式下 T1 P0 (max_mana=1) vs P1 (max_mana=0)：无跳费时 excess_ramp 必须严格为 0
    const std::string src20 = R"(
        game { hero_hp: 20, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Ramp" { type: spell, cost: 1, on_play: { gain_max_mana(self, 1) } }
    )";
    CardDatabase db20 = DslParser::parse_source(src20);
    GameEngine eng20(db20);
    std::vector<uint16_t> deck(10, 0);
    GameState st = eng20.init_match(deck, deck, 101);
    st.players[0].hand_size = 2;
    st.players[1].hand_size = 2;
    st.players[0].mana = 0;
    st.players[1].mana = 0;
    double eval_sym = eng20.evaluate_heuristic(st, 0);
    VERIDECK_CHECK(std::abs(eval_sym - 0.5) < 1e-9);

    st.players[0].max_mana = 2;
    double eval_ramped = eng20.evaluate_heuristic(st, 0);
    VERIDECK_CHECK(eval_ramped > 0.52);

    // 满费后期 (turn=11, 双方 natural_cap 均为 10)，decay=0 且无 excess_ramp，回到对称 0.5
    st.turn_number = 11;
    st.players[0].max_mana = 10;
    st.players[1].max_mana = 10;
    double eval_late = eng20.evaluate_heuristic(st, 0);
    VERIDECK_CHECK(std::abs(eval_late - 0.5) < 1e-9);

    // 2. 血量归一化基准验证：30 血每点血权重应低于 20 血；极端 hero_hp=2 必须钳制到 2.0
    const std::string src30 = R"(
        game { hero_hp: 30, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Dummy" { type: minion, cost: 1, atk: 1, hp: 1 }
    )";
    const std::string src2 = R"(
        game { hero_hp: 2, starting_hand: 2, max_hand: 8, max_board: 5, max_mana: 10, second_player_extra_draw: 0, second_player_bonus_mana: 0 }
        card "Dummy" { type: minion, cost: 1, atk: 1, hp: 1 }
    )";
    CardDatabase db30 = DslParser::parse_source(src30);
    CardDatabase db2 = DslParser::parse_source(src2);
    GameEngine eng30(db30), eng2(db2);
    GameState s20 = eng20.init_match(deck, deck, 202);
    GameState s30 = eng30.init_match(deck, deck, 202);
    GameState s2 = eng2.init_match(deck, deck, 202);
    for (auto* sp : {&s20, &s30, &s2}) {
        sp->players[0].hand_size = 2; sp->players[1].hand_size = 2;
        sp->players[0].mana = 0; sp->players[1].mana = 0;
        sp->players[1].hero_hp = static_cast<int16_t>(sp->players[0].hero_hp - 1);
    }
    double e20 = eng20.evaluate_heuristic(s20, 0);
    double e30 = eng30.evaluate_heuristic(s30, 0);
    double e2 = eng2.evaluate_heuristic(s2, 0);
    VERIDECK_CHECK(e20 > e30);
    VERIDECK_CHECK(e2 > e20 && e2 < 0.65);
    std::cout << "[PASS] test_v14_rule_normalized_heuristic_and_phase_exact_ramp\n";
}

void test_v14_mwu_nash_and_diversity_periodic_evolution() {
    std::vector<std::vector<double>> rps = {
        {0.5, 1.0, 0.0},
        {0.0, 0.5, 1.0},
        {1.0, 0.0, 0.5}
    };
    auto w = solve_mwu_nash(rps, 1000);
    VERIDECK_CHECK(w.size() == 3);
    double sum_w = 0.0;
    for (double x : w) {
        VERIDECK_CHECK(std::abs(x - 1.0 / 3.0) < 0.015);
        sum_w += x;
    }
    VERIDECK_CHECK(std::abs(sum_w - 1.0) < 1e-9);

    // 验证互质步长循环扩展图在 pop_size=9 与 16 下连通且无 0 度孤立点
    for (uint32_t n_nodes : {9u, 16u}) {
        auto edges = build_circulant_pairings(n_nodes, 3);
        std::vector<std::vector<uint32_t>> adj(n_nodes);
        for (const auto& [u, v] : edges) {
            VERIDECK_CHECK(u < n_nodes && v < n_nodes && u != v);
            adj[u].push_back(v);
            adj[v].push_back(u);
        }
        for (uint32_t i = 0; i < n_nodes; ++i) {
            VERIDECK_CHECK(!adj[i].empty());
        }
        std::vector<bool> vis(n_nodes, false);
        std::vector<uint32_t> stack = {0};
        vis[0] = true;
        uint32_t vis_cnt = 1;
        while (!stack.empty()) {
            uint32_t cur = stack.back(); stack.pop_back();
            for (uint32_t nxt : adj[cur]) {
                if (!vis[nxt]) { vis[nxt] = true; vis_cnt++; stack.push_back(nxt); }
            }
        }
        VERIDECK_CHECK(vis_cnt == n_nodes);
    }

    // 验证锚定 Bradley-Terry MM：赢强敌得分高于赢弱敌，0 对局退化为 clamp(heur_wr, 0.05, 0.95)
    std::vector<double> h_wr = {0.5, 0.5, 0.85, 0.15, 0.62};
    std::vector<double> bt_wins = {2.0, 2.0, 0.0, 0.0, 0.0};
    std::vector<std::vector<uint32_t>> bt_games(5, std::vector<uint32_t>(5, 0));
    bt_games[0][2] = bt_games[2][0] = 2; // 节点 0 击败强敌 2
    bt_games[1][3] = bt_games[3][1] = 2; // 节点 1 击败弱敌 3
    auto bt_scores = solve_bradley_terry_mm(h_wr, bt_wins, bt_games, 2.0, 30);
    VERIDECK_CHECK(bt_scores[0] > bt_scores[1] + 0.05);
    VERIDECK_CHECK(std::abs(bt_scores[4] - 0.62) < 1e-9);

    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 3, max_hand: 8, max_board: 5, max_mana: 8, max_factions: 1 }
        card "N1" { type: minion, cost: 1, atk: 1, hp: 2 }
        card "N2" { type: minion, cost: 2, atk: 2, hp: 3 }
        card "N3" { type: minion, cost: 3, atk: 3, hp: 3 }
        card "N4" { type: minion, cost: 4, atk: 4, hp: 4 }
        card "A1" { type: minion, faction: "alpha", cost: 2, atk: 3, hp: 2 }
        card "A2" { type: spell, faction: "alpha", cost: 2, target: enemy_any, on_play: { damage(target, 3) } }
        card "B1" { type: minion, faction: "beta", cost: 2, atk: 2, hp: 3, keywords: [taunt] }
        card "B2" { type: spell, faction: "beta", cost: 3, on_play: { armor(self, 4), draw(self, 1) } }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    EvolutionConfig cfg;
    cfg.population_size = 2;
    cfg.generations = 2;
    cfg.deck_size = 10;
    cfg.max_copies = 2;
    cfg.top_decks_for_matrix = 2;
    cfg.matrix_games_per_pair = 2;
    cfg.matrix_ismcts_iters = 5;
    cfg.mcts_eval_interval = 2;
    cfg.mcts_swiss_iters = 5;
    cfg.mcts_swiss_opponents = 3;
    cfg.num_threads = 2;
    EvolutionResult evo = run_deck_evolution(engine, cfg, 303);
    VERIDECK_CHECK(!evo.top_decks.empty());
    VERIDECK_CHECK(evo.nash_weights.size() == evo.top_decks.size());
    double nw_sum = 0.0;
    for (double x : evo.nash_weights) {
        VERIDECK_CHECK(x >= 0.0 && x <= 1.0);
        nw_sum += x;
    }
    VERIDECK_CHECK(std::abs(nw_sum - 1.0) < 1e-6);
    std::cout << "[PASS] test_v14_mwu_nash_and_diversity_periodic_evolution\n";
}

void test_v14_dual_track_meta_ablation_and_na() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 3, max_hand: 8, max_board: 5, max_mana: 8 }
        card "InMeta1" { type: minion, cost: 1, atk: 2, hp: 2 }
        card "InMeta2" { type: minion, cost: 2, atk: 3, hp: 3 }
        card "InMeta3" { type: minion, cost: 3, atk: 4, hp: 4 }
        card "OutOfMeta" { type: minion, cost: 5, atk: 1, hp: 1 }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine engine(db);
    EvolutionResult evo;
    evo.top_decks.push_back({{0, 0, 1, 1, 2, 2}, 0.6});
    evo.top_decks.push_back({{0, 0, 1, 1, 2, 2}, 0.5});
    evo.payoff_matrix = {{0.5, 0.5}, {0.5, 0.5}};
    evo.nash_weights = {0.5, 0.5};

    auto meta = run_meta_deck_ablation(engine, evo, 4, 8, 2, 404);
    VERIDECK_CHECK(meta.size() == db.size());
    VERIDECK_CHECK(meta[0].evaluated && meta[0].status == "evaluated");
    VERIDECK_CHECK(meta[0].copies_replaced == 2);
    VERIDECK_CHECK(meta[0].pairs_evaluated == 4);
    VERIDECK_CHECK(meta[0].paired_se >= 0.0);
    VERIDECK_CHECK(!meta[3].evaluated && meta[3].status == "not_in_top_n");

    // 验证原地替换不重排：非 cid 槽位与 host_deck 逐位一致
    Rng sub_rng(777);
    std::vector<uint16_t> unordered_host = {2, 0, 1, 2, 0, 1};
    std::vector<uint16_t> sub_out;
    uint32_t rep = 0;
    bool ok_sub = build_substituted_deck(db, unordered_host, 0, 2, sub_rng, sub_out, rep);
    VERIDECK_CHECK(ok_sub && rep == 2 && sub_out.size() == unordered_host.size());
    for (std::size_t idx = 0; idx < unordered_host.size(); ++idx) {
        if (unordered_host[idx] != 0) VERIDECK_CHECK(sub_out[idx] == unordered_host[idx]);
        else VERIDECK_CHECK(sub_out[idx] != 0);
    }

    // 验证满编无合法替补的小牌池正确返回 no_legal_substitute
    const std::string tight_src = R"(
        game { hero_hp: 20, starting_hand: 3, max_hand: 8, max_board: 5, max_mana: 8 }
        card "OnlyA" { type: minion, cost: 1, atk: 2, hp: 2 }
        card "OnlyB" { type: minion, cost: 2, atk: 3, hp: 3 }
        card "OnlyC" { type: minion, cost: 3, atk: 4, hp: 4 }
    )";
    CardDatabase tight_db = DslParser::parse_source(tight_src);
    GameEngine tight_eng(tight_db);
    EvolutionResult tight_evo;
    tight_evo.top_decks.push_back({{0, 0, 1, 1, 2, 2}, 0.5});
    tight_evo.payoff_matrix = {{0.5}};
    tight_evo.nash_weights = {1.0};
    auto tight_meta = run_meta_deck_ablation(tight_eng, tight_evo, 4, 5, 1, 808);
    VERIDECK_CHECK(!tight_meta[0].evaluated && tight_meta[0].status == "no_legal_substitute");

    std::cout << "[PASS] test_v14_dual_track_meta_ablation_and_na\n";
}

void test_v14_dual_pipeline_sweeps_and_paired_se() {
    const std::string src = R"(
        game { hero_hp: 20, starting_hand: 3, max_hand: 8, max_board: 5, max_mana: 8, evolve_points: 2, evolve_unlock_turn: 4 }
        card "Fighter" { type: minion, cost: 2, atk: 1, hp: 1 }
        card "Bolt" { type: spell, cost: 1, target: enemy_any, on_play: { damage(target, 2) } }
        card "Bear" { type: minion, cost: 2, atk: 2, hp: 2 }
    )";
    CardDatabase db = DslParser::parse_source(src);

    bool spell_atk_threw = false;
    try { run_card_axis_sweep(db, 1, SweepAxis::Atk, 6, 4, 6, 1, 505); }
    catch (const std::exception&) { spell_atk_threw = true; }
    VERIDECK_CHECK(spell_atk_threw);

    bool spell_hp_threw = false;
    try { run_card_axis_sweep(db, 1, SweepAxis::Hp, 6, 4, 6, 1, 505); }
    catch (const std::exception&) { spell_hp_threw = true; }
    VERIDECK_CHECK(spell_hp_threw);

    auto hp_sw = run_card_axis_sweep(db, 0, SweepAxis::Hp, 6, 4, 6, 2, 505);
    VERIDECK_CHECK(hp_sw.axis_name == "hp" && !hp_sw.points.empty());
    VERIDECK_CHECK(hp_sw.points.front().value >= 1);
    for (const auto& pt : hp_sw.points) VERIDECK_CHECK(pt.paired_se >= 0.0);

    auto atk_sw = run_card_axis_sweep(db, 0, SweepAxis::Atk, 6, 4, 6, 2, 505);
    VERIDECK_CHECK(atk_sw.axis_name == "atk" && atk_sw.points.front().value == 0);

    auto rs = run_global_rule_sweep(db, "evolve_unlock_turn", {3, 5}, 6, 8, 4, 6, 2, 606);
    VERIDECK_CHECK(rs.param_name == "evolve_unlock_turn" && rs.original_value == 4);
    VERIDECK_CHECK(rs.points.size() == 2);
    for (const auto& pt : rs.points) {
        VERIDECK_CHECK(pt.ci_low <= pt.first_player_wr && pt.first_player_wr <= pt.ci_high);
        VERIDECK_CHECK(pt.draw_rate >= 0.0 && pt.draw_rate <= 1.0);
    }

    bool bad_rule_threw = false;
    try { run_global_rule_sweep(db, "nonexistent_param", {1}, 6, 4, 2, 4, 1, 606); }
    catch (const std::exception&) { bad_rule_threw = true; }
    VERIDECK_CHECK(bad_rule_threw);
    std::cout << "[PASS] test_v14_dual_pipeline_sweeps_and_paired_se\n";
}

void test_determinism_and_ismcts() {
#ifdef VERIDECK_SOURCE_DIR
    std::string rules_file = std::string(VERIDECK_SOURCE_DIR) + "/rules/core_duel.card";
#else
    std::string rules_file = "rules/core_duel.card";
#endif
    CardDatabase db = DslParser::parse_file(rules_file);
    GameEngine engine(db);
    std::vector<uint16_t> deck;
    for (uint16_t i = 0; i < db.size(); ++i) deck.push_back(i);

    auto run_once = [&](uint64_t seed) -> std::pair<int8_t, uint16_t> {
        GameState st = engine.init_match(deck, deck, seed);
        ISMCTSAgent ai0({30, 1.414, 20}), ai1({30, 1.414, 20});
        Rng r(seed ^ 0x12345678ULL);
        while (!st.game_over) {
            Action a = (st.current_player == 0 ? ai0 : ai1).choose_action(engine, st, r);
            engine.apply_action(st, a);
        }
        return {st.winner, st.turn_number};
    };

    auto r1 = run_once(20261222ULL);
    auto r2 = run_once(20261222ULL);
    VERIDECK_CHECK(r1 == r2);
    std::cout << "[PASS] test_determinism_and_ismcts (winner=P" << static_cast<int>(r1.first)
              << ", turns=" << r1.second << ")\n";
}

void test_v20_core_concept_and_generic_solvers() {
    static_assert(verideck::core::TwoPlayerGame<verideck::engines::GomokuEngine>);
    auto [lo, hi] = verideck::core::wilson_interval(50.0, 100);
    VERIDECK_CHECK(lo > 0.39 && lo < 0.42 && hi > 0.58 && hi < 0.61);
    auto edges = verideck::core::build_circulant_pairings(12, 3);
    VERIDECK_CHECK(edges.size() == 18);
    auto w = verideck::core::solve_mwu_nash({{0.5, 1.0, 0.0}, {0.0, 0.5, 1.0}, {1.0, 0.0, 0.5}}, 1000);
    VERIDECK_CHECK(w.size() == 3 && std::abs(w[0] - 1.0 / 3.0) < 0.015);
    std::cout << "[PASS] test_v20_core_concept_and_generic_solvers\n";
}

void test_v20_gomoku_rules_renju_and_swap() {
    using namespace verideck::engines;
    // 1. Renju 长连禁手 + 三三禁手验证
    GomokuRules r_renju;
    r_renju.board_size = 9;
    r_renju.win_length = 5;
    r_renju.forbid_overline = true;
    r_renju.forbid_double_three = true;
    GomokuEngine eng(r_renju);
    Rng rng(101);
    auto st = eng.init_state(rng);

    // 构造黑棋长连(6连)场景：第 4 行放 0,1,2 与 4,5 位置黑子，落 (4,3) 成 6 连
    st.board[4 * 9 + 0] = 1;
    st.board[4 * 9 + 1] = 1;
    st.board[4 * 9 + 2] = 1;
    st.board[4 * 9 + 4] = 1;
    st.board[4 * 9 + 5] = 1;
    VERIDECK_CHECK(eng.is_forbidden_black_move(st, 4, 3));

    // 构造黑棋三三禁手场景：交点 (4,4)，横向 (4,3),(4,5) 与纵向 (3,4),(5,4) 各形成活三
    auto st33 = eng.init_state(rng);
    st33.board[4 * 9 + 3] = 1;
    st33.board[4 * 9 + 5] = 1;
    st33.board[3 * 9 + 4] = 1;
    st33.board[5 * 9 + 4] = 1;
    VERIDECK_CHECK(eng.is_forbidden_black_move(st33, 4, 4));

    // 2. Swap1 一手交换验证
    GomokuRules r_swap;
    r_swap.board_size = 9;
    r_swap.swap_rule = 1;
    GomokuEngine swap_eng(r_swap);
    auto st_sw = swap_eng.init_state(rng);
    swap_eng.apply_action(st_sw, GomokuAction{4 * 9 + 4}, rng);
    std::vector<GomokuAction> acts;
    swap_eng.legal_actions(st_sw, acts);
    bool has_swap = false;
    for (const auto& a : acts) if (a.cell == GomokuAction::SWAP_ACTION) has_swap = true;
    VERIDECK_CHECK(has_swap);
    swap_eng.apply_action(st_sw, GomokuAction{GomokuAction::SWAP_ACTION}, rng);
    VERIDECK_CHECK(st_sw.player_color[0] == 2 && st_sw.player_color[1] == 1 && st_sw.current_player == 0);

    // 3. 通用 GenericISMCTSAgent 1步必胜短路验证
    GomokuEngine std_eng(GomokuRules{9, 5, false, false, false, 0});
    auto st_win = std_eng.init_state(rng);
    st_win.board[4 * 9 + 2] = 1;
    st_win.board[4 * 9 + 3] = 1;
    st_win.board[4 * 9 + 4] = 1;
    st_win.board[4 * 9 + 5] = 1;
    st_win.moves_played = 8;
    verideck::core::GenericISMCTSAgent<GomokuEngine> ai({20, 1.414, 12});
    auto best = ai.choose_action(std_eng, st_win, rng);
    VERIDECK_CHECK(best.cell == 4 * 9 + 1 || best.cell == 4 * 9 + 6);
    std::cout << "[PASS] test_v20_gomoku_rules_renju_and_swap\n";
}

void test_v20_gomoku_rule_sweep_pipeline() {
    using namespace verideck::engines;
    GomokuRules gr;
    gr.board_size = 7;
    gr.win_length = 4;
    auto rs = run_gomoku_rule_sweep(gr, "swap_rule", {0, 1}, 6, 4, 12, 2, 707);
    VERIDECK_CHECK(rs.param_name == "swap_rule" && rs.points.size() == 2);
    for (const auto& pt : rs.points) {
        VERIDECK_CHECK(pt.ci_low <= pt.first_player_wr && pt.first_player_wr <= pt.ci_high);
        VERIDECK_CHECK(pt.avg_turns > 0.0);
    }
    std::cout << "[PASS] test_v20_gomoku_rule_sweep_pipeline\n";
}

void test_v21_gomoku_swap1_guard_jump3_and_double4() {
    using namespace verideck::engines;
    Rng rng(2101);

    // 1. Swap1 仅可触发一次，交换后不再出现 SWAP_ACTION（防死循环）
    GomokuRules r_swap;
    r_swap.board_size = 9;
    r_swap.swap_rule = 1;
    GomokuEngine swap_eng(r_swap);
    auto st = swap_eng.init_state(rng);
    swap_eng.apply_action(st, GomokuAction{4 * 9 + 4}, rng);
    swap_eng.apply_action(st, GomokuAction{GomokuAction::SWAP_ACTION}, rng);
    VERIDECK_CHECK(st.swapped && st.current_player == 0);
    std::vector<GomokuAction> acts;
    swap_eng.legal_actions(st, acts);
    for (const auto& a : acts) {
        VERIDECK_CHECK(a.cell != GomokuAction::SWAP_ACTION);
    }

    // 2. 跳活三 (_X_XX_) 构成三三禁手
    GomokuRules r_renju;
    r_renju.board_size = 9;
    r_renju.win_length = 5;
    r_renju.forbid_overline = true;
    r_renju.forbid_double_three = true;
    r_renju.forbid_double_four = true;
    GomokuEngine renju_eng(r_renju);
    auto st_j3 = renju_eng.init_state(rng);
    // 横向跳活三：落 (4,4) 与 (4,2),(4,5) 组成 _(4,1) X(4,2) _(4,3) X(4,4) X(4,5) _(4,6)
    st_j3.board[4 * 9 + 2] = 1;
    st_j3.board[4 * 9 + 5] = 1;
    // 纵向连活三：落 (4,4) 与 (3,4),(5,4) 组成活三
    st_j3.board[3 * 9 + 4] = 1;
    st_j3.board[5 * 9 + 4] = 1;
    VERIDECK_CHECK(renju_eng.is_forbidden_black_move(st_j3, 4, 4));

    // 3. 四四禁手：横向和纵向同时形成活四/冲四
    auto st_44 = renju_eng.init_state(rng);
    st_44.board[4 * 9 + 1] = 1;
    st_44.board[4 * 9 + 2] = 1;
    st_44.board[4 * 9 + 3] = 1;
    st_44.board[1 * 9 + 4] = 1;
    st_44.board[2 * 9 + 4] = 1;
    st_44.board[3 * 9 + 4] = 1;
    VERIDECK_CHECK(renju_eng.is_forbidden_black_move(st_44, 4, 4));

    // 4. play_generic_match max_steps 死循环熔断
    GomokuEngine std_eng(GomokuRules{9, 5, false, false, false, 0});
    verideck::core::GenericRandomAgent<GomokuEngine> r0, r1;
    uint32_t g_turns = 0;
    uint64_t g_steps = 0;
    bool g_looped = false;
    int8_t g_win = verideck::core::play_generic_match(std_eng, r0, r1, 2101, g_turns, g_steps, 4, &g_looped);
    VERIDECK_CHECK(g_looped && g_win == -1);
    std::cout << "[PASS] test_v21_gomoku_swap1_guard_jump3_and_double4\n";
}

void test_v21_ccg_adapter_and_perfect_info_gate() {
    using namespace verideck::engines;
    const std::string src = R"(
        game { hero_hp: 15, starting_hand: 3, max_hand: 8, max_board: 5, max_mana: 8 }
        card "Squire" { type: minion, cost: 1, atk: 2, hp: 2 }
        card "Knight" { type: minion, cost: 2, atk: 3, hp: 2 }
        card "Zap" { type: spell, cost: 1, target: enemy_any, on_play: { damage(target, 2) } }
    )";
    CardDatabase db = DslParser::parse_source(src);
    GameEngine ccg_eng(db);
    std::vector<uint16_t> deck = {0, 0, 1, 1, 2, 2, 0, 1, 2, 0};
    CcgMatchAdapter adapter(ccg_eng, deck, deck);
    static_assert(verideck::core::TwoPlayerGame<CcgMatchAdapter>);
    static_assert(!verideck::core::is_perfect_information_v<CcgMatchAdapter>);
    verideck::core::GenericISMCTSAgent<CcgMatchAdapter> ai0({10, 1.414, 10});
    verideck::core::GenericHeuristicAgent<CcgMatchAdapter> ai1;
    uint32_t c_turns = 0;
    uint64_t c_steps = 0;
    bool c_looped = false;
    (void)verideck::core::play_generic_match(adapter, ai0, ai1, 2102, c_turns, c_steps, 512, &c_looped);
    VERIDECK_CHECK(!c_looped && c_turns > 0);
    std::cout << "[PASS] test_v21_ccg_adapter_and_perfect_info_gate\n";
}

void test_v21_home_advantage_bt_eb_shrink_and_alpha_rank() {
    using namespace verideck::core;
    // 4 个实体真实强度 pi = [4.0, 2.0, 1.0, 0.5]，全局先手优势 gamma = 2.5
    // 故意让弱者 2,3 更多打先手，强者 0,1 更多打后手，测试能否去先手偏差还原真实排名
    const std::vector<double> true_pi = {4.0, 2.0, 1.0, 0.5};
    const double true_gamma = 2.5;
    std::vector<std::vector<double>> p0_w(4, std::vector<double>(4, 0.0));
    std::vector<std::vector<uint32_t>> p0_g(4, std::vector<uint32_t>(4, 0));
    for (std::size_t i = 0; i < 4; ++i) {
        for (std::size_t j = 0; j < 4; ++j) {
            if (i == j) continue;
            uint32_t g = (i > j) ? 80 : 10;
            double p = (true_gamma * true_pi[i]) / (true_gamma * true_pi[i] + true_pi[j]);
            p0_g[i][j] = g;
            p0_w[i][j] = p * static_cast<double>(g);
        }
    }
    auto bt = solve_home_advantage_bt_mm({0.5, 0.5, 0.5, 0.5}, p0_w, p0_g, 0.5, 0.5, 60);
    VERIDECK_CHECK(bt.gamma > 1.8 && bt.gamma < 3.2);
    VERIDECK_CHECK(bt.rating[0] > bt.rating[1] && bt.rating[1] > bt.rating[2] && bt.rating[2] > bt.rating[3]);

    // Empirical Bayes 稀疏矩阵收缩：未交手格 (0,3) 应接近 p_BT ≈ 4/(4+0.5) ≈ 0.89 而非 0.50
    std::vector<std::vector<double>> sym_w(4, std::vector<double>(4, 0.0));
    std::vector<std::vector<uint32_t>> sym_g(4, std::vector<uint32_t>(4, 0));
    auto shrunk = shrink_payoff_matrix_eb(sym_w, sym_g, bt.pi, 4.0);
    VERIDECK_CHECK(shrunk[0][3] > 0.78 && shrunk[3][0] < 0.22);

    // alpha-Rank 在剪刀石头布对称循环矩阵上应严格对称 ≈ 1/3
    auto ar = solve_alpha_rank({{0.5, 1.0, 0.0}, {0.0, 0.5, 1.0}, {1.0, 0.0, 0.5}}, 10.0, 50, 500);
    VERIDECK_CHECK(ar.size() == 3);
    for (double v : ar) VERIDECK_CHECK(std::abs(v - 1.0 / 3.0) < 1e-4);
    std::cout << "[PASS] test_v21_home_advantage_bt_eb_shrink_and_alpha_rank\n";
}

void test_v22_belief_determinization_and_tactical_rollout() {
    // 1. 信念加权确定化：严格保持对手隐藏牌池多重集不变，且根据公开未花法力与费用上限调整留手概率
    const std::string dsl = R"(
        card "CheapMinion" { type: minion, cost: 1, atk: 2, hp: 2 }
        card "ExpensiveBoss" { type: minion, cost: 7, atk: 7, hp: 7 }
    )";
    CardDatabase db = DslParser::parse_source(dsl);
    GameEngine engine(db);
    std::vector<uint16_t> deck = {0, 0, 0, 0, 1, 1, 1, 1, 0, 1};
    GameState st = engine.init_match(deck, deck, 2201);
    // 构造 T5 局面：对手 max_mana=5，上回合剩 3 费未花，且手牌+牌库恰好各含 3 张 1 费随从与 3 张 7 费大哥
    st.turn_number = 5;
    st.players[1].max_mana = 5;
    st.players[1].last_turn_unspent_mana = 3;
    st.players[1].board_size = 0;
    st.players[1].hand_size = 2;
    st.players[1].hand[0] = 0;
    st.players[1].hand[1] = 1;
    st.players[1].deck_size = 4;
    st.players[1].deck[0] = 0;
    st.players[1].deck[1] = 0;
    st.players[1].deck[2] = 1;
    st.players[1].deck[3] = 1;

    Rng sampler(2202);
    int boss_in_hand = 0;
    int cheap_in_hand = 0;
    for (int trial = 0; trial < 400; ++trial) {
        GameState det = engine.determinize_belief(st, 0, sampler);
        int c0 = 0, c1 = 0;
        for (uint8_t i = 0; i < det.players[1].hand_size; ++i) {
            if (det.players[1].hand[i] == 0) { c0++; cheap_in_hand++; }
            else if (det.players[1].hand[i] == 1) { c1++; boss_in_hand++; }
        }
        for (uint8_t i = 0; i < det.players[1].deck_size; ++i) {
            if (det.players[1].deck[i] == 0) c0++;
            else if (det.players[1].deck[i] == 1) c1++;
        }
        VERIDECK_CHECK(c0 == 3 && c1 == 3); // 严格守恒
    }
    // 7 费卡超出对手当前法力上限，1 费随从上回合有余费未出 -> 7 费卡留手频次必须显著高于 1 费随从
    VERIDECK_CHECK(boss_in_hand > cheap_in_hand + 120);

    // 2. CCG 战术 Rollout：立即斩杀必须 100% 选中 AttackHero
    GameState lethal_st = engine.init_match(deck, deck, 2203);
    lethal_st.current_player = 0;
    lethal_st.players[1].hero_hp = 3;
    lethal_st.players[1].armor = 0;
    lethal_st.players[1].board_size = 1;
    lethal_st.players[1].board[0] = MinionInstance{0, 2, 2, 2, Keyword::None, false, false, false};
    lethal_st.players[0].board_size = 1;
    lethal_st.players[0].board[0] = MinionInstance{1, 4, 4, 4, Keyword::None, true, false, false};
    std::vector<Action> legal;
    engine.get_legal_actions(lethal_st, legal);
    for (int k = 0; k < 20; ++k) {
        Action a = engine.select_rollout_action(lethal_st, legal, sampler);
        VERIDECK_CHECK(a.type == ActionType::AttackHero);
    }

    // 3. Gomoku 战术 Rollout：立即成五必选，对手冲四必防
    verideck::engines::GomokuEngine gomoku({9, 5, false, false, false, 0});
    auto gst = gomoku.init_state(sampler);
    // 黑棋 (4,1),(4,2),(4,3),(4,4) -> 落 (4,5) 或 (4,0) 立即成五
    gst.board[4 * 9 + 1] = 1;
    gst.board[4 * 9 + 2] = 1;
    gst.board[4 * 9 + 3] = 1;
    gst.board[4 * 9 + 4] = 1;
    gst.board[2 * 9 + 2] = 2;
    gst.moves_played = 5;
    gst.current_player = 0;
    std::vector<verideck::engines::GomokuAction> glegal;
    gomoku.legal_actions(gst, glegal);
    for (int k = 0; k < 10; ++k) {
        auto ga = gomoku.select_rollout_action(gst, glegal, sampler);
        VERIDECK_CHECK(ga.cell == 4 * 9 + 0 || ga.cell == 4 * 9 + 5);
    }

    // 白棋回合，黑棋已有单端冲四 (4,0)=白堵住，仅 (4,5) 可防成五
    gst.board[4 * 9 + 0] = 2;
    gst.current_player = 1;
    gomoku.legal_actions(gst, glegal);
    for (int k = 0; k < 10; ++k) {
        auto ga = gomoku.select_rollout_action(gst, glegal, sampler);
        VERIDECK_CHECK(ga.cell == 4 * 9 + 5);
    }
    std::cout << "[PASS] test_v22_belief_determinization_and_tactical_rollout\n";
}

void test_v22_rave_grave_and_ccg_gomoku_concepts() {
    static_assert(verideck::core::HasRolloutPolicy<verideck::engines::CcgMatchAdapter>);
    static_assert(verideck::core::HasRolloutPolicy<verideck::engines::GomokuEngine>);

    // 确定性复现：v2.2 RAVE/GRAVE + Tactical + Belief 在同种子下必须给出完全一致的结果
#ifdef VERIDECK_SOURCE_DIR
    std::string core_duel_path = std::string(VERIDECK_SOURCE_DIR) + "/rules/core_duel.card";
#else
    std::string core_duel_path = "rules/core_duel.card";
#endif
    CardDatabase db = DslParser::parse_file(core_duel_path);
    GameEngine engine(db);
    std::vector<uint16_t> deck;
    for (uint16_t i = 0; i < 10; ++i) { deck.push_back(i); deck.push_back(i); }

    ISMCTSConfig cfg_v22;
    cfg_v22.iterations = 35;
    cfg_v22.use_tactical_rollout = true;
    cfg_v22.use_rave = true;
    cfg_v22.use_belief_determinization = true;

    ISMCTSAgent a0(cfg_v22), a1(cfg_v22);
    auto run_one = [&](uint64_t sd) -> std::pair<int8_t, uint16_t> {
        GameState st = engine.init_match(deck, deck, sd);
        Rng ai_rng(sd ^ 0xBEEFCAFEULL);
        while (!st.game_over) {
            Action act = (st.current_player == 0)
                ? a0.choose_action(engine, st, ai_rng)
                : a1.choose_action(engine, st, ai_rng);
            engine.apply_action(st, act);
        }
        return {st.winner, st.turn_number};
    };
    auto r1 = run_one(22101);
    auto r2 = run_one(22101);
    VERIDECK_CHECK(r1 == r2);

    // GenericISMCTSAgent 跑 Gomoku v2.2 (RAVE + Tactical) 确定性复现
    verideck::engines::GomokuEngine gomoku({7, 5, false, false, false, 0});
    verideck::core::GenericISMCTSAgent<verideck::engines::GomokuEngine> g0({30, 1.414, 14, true, true, 0.08, 16});
    verideck::core::GenericISMCTSAgent<verideck::engines::GomokuEngine> g1({30, 1.414, 14, true, true, 0.08, 16});
    uint32_t t1 = 0, t2 = 0;
    uint64_t s1 = 0, s2 = 0;
    int8_t w1 = verideck::core::play_generic_match(gomoku, g0, g1, 22202, t1, s1);
    int8_t w2 = verideck::core::play_generic_match(gomoku, g0, g1, 22202, t2, s2);
    VERIDECK_CHECK(w1 == w2 && t1 == t2 && s1 == s2);
    std::cout << "[PASS] test_v22_rave_grave_and_ccg_gomoku_concepts\n";
}

void test_v23_map_elites_and_red_team_psro_hidden_combo() {
    // 构造含“隐藏超模法术组合”的测试卡池：10 张常规随从 + 2 张未进入基线 Meta 的隐藏超模直伤法术
    const std::string dsl = R"(
        game {
            hero_hp: 20
            starting_hand: 3
            max_mana: 10
            max_board: 5
            max_turns: 30
        }
        card "Footman"      { type: minion, cost: 1, atk: 1, hp: 2 }
        card "Squire"       { type: minion, cost: 1, atk: 2, hp: 1 }
        card "Guard"        { type: minion, cost: 2, atk: 2, hp: 3 }
        card "Ranger"       { type: minion, cost: 2, atk: 3, hp: 2 }
        card "Knight"       { type: minion, cost: 3, atk: 3, hp: 4 }
        card "Vanguard"     { type: minion, cost: 3, atk: 4, hp: 3 }
        card "Sentinel"     { type: minion, cost: 4, atk: 4, hp: 5 }
        card "Champion"     { type: minion, cost: 4, atk: 5, hp: 4 }
        card "Golem"        { type: minion, cost: 5, atk: 5, hp: 6 }
        card "Titan"        { type: minion, cost: 6, atk: 6, hp: 7 }
        card "Abyssal Blast" { type: spell, cost: 1, on_play: { damage(enemy_hero, 10) } }
        card "Void Surge"    { type: spell, cost: 1, on_play: { damage(enemy_hero, 9) } }
    )";
    CardDatabase db = DslParser::parse_source(dsl);
    GameEngine engine(db);

    // 1. 验证自适应 2D MAP-Elites（无阵营 -> Spell Ratio × Mana Curve Quartile，3x4=12 格）
    EvolutionConfig ecfg;
    ecfg.population_size = 10;
    ecfg.generations = 4;
    ecfg.deck_size = 12;
    ecfg.max_copies = 2;
    ecfg.top_decks_for_matrix = 3;
    ecfg.matrix_games_per_pair = 6;
    ecfg.matrix_ismcts_iters = 20;
    ecfg.mcts_eval_interval = 0;
    ecfg.num_threads = 2;
    EvolutionResult evo = run_deck_evolution(engine, ecfg, 23001);
    VERIDECK_CHECK(evo.map_elites.axis0_name == "Spell Ratio");
    VERIDECK_CHECK(evo.map_elites.axis0_labels.size() == 3);
    VERIDECK_CHECK(evo.map_elites.axis1_labels.size() == 4);
    VERIDECK_CHECK(evo.map_elites.cells.size() == 12);
    VERIDECK_CHECK(evo.map_elites.coverage > 0.0 && evo.map_elites.coverage <= 1.0);
    VERIDECK_CHECK(evo.map_elites.qd_score > 0.0);
    for (const auto& cell : evo.map_elites.cells) {
        if (cell.occupied) {
            VERIDECK_CHECK(cell.cards.size() == ecfg.deck_size);
        }
    }

    // 2. 构造不含隐藏 OP 法术的基线 Meta（仅使用前 10 张常规随从，ID 0..9）
    uint16_t op1 = 10; // Abyssal Blast
    uint16_t op2 = 11; // Void Surge
    EvolutionResult base_meta;
    base_meta.top_decks = {
        {{0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5}, 0.50},
        {{2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7}, 0.50},
        {{0, 0, 2, 2, 4, 4, 6, 6, 8, 8, 9, 9}, 0.50}
    };
    base_meta.payoff_matrix = {
        {0.50, 0.52, 0.48},
        {0.48, 0.50, 0.52},
        {0.52, 0.48, 0.50}
    };
    base_meta.nash_weights = {1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0};
    base_meta.map_elites = evo.map_elites;

    RedTeamConfig rcfg;
    rcfg.psro_rounds = 2;
    rcfg.red_pop_size = 12;
    rcfg.red_generations = 6;
    rcfg.search_games_per_deck = 8;
    rcfg.top_candidates_to_verify = 3;
    rcfg.holdout_pairs = 25;         // 50 局独立 Hold-out CRN 镜像验证
    rcfg.holdout_ismcts_iters = 25;
    rcfg.matrix_games_per_pair = 12;
    rcfg.deck_size = 12;
    rcfg.max_copies = 2;
    rcfg.exploit_ci_threshold = 0.52;
    rcfg.use_alpha_rank_meta = false;
    rcfg.num_threads = 2;

    RedTeamPsroResult res = run_red_team_psro(engine, base_meta, rcfg, 23009);
    VERIDECK_CHECK(res.meta_solver == "mwu_nash");
    VERIDECK_CHECK(res.rounds.size() == 2);

    // 验收硬门槛：Round 0 必须挖出隐藏 OP 法术、独立 Hold-out 胜率 > 65%、95% CI 下界 > 52%，并扩充进 Meta
    const auto& r0 = res.rounds[0];
    bool found_op = false;
    for (uint16_t cid : r0.br_deck) {
        if (cid == op1 || cid == op2) { found_op = true; break; }
    }
    VERIDECK_CHECK(found_op);
    VERIDECK_CHECK(r0.br_holdout_wr > 0.65);
    VERIDECK_CHECK(r0.br_ci_low > 0.52);
    VERIDECK_CHECK(r0.added_to_meta);
    VERIDECK_CHECK(res.final_meta_decks.size() >= base_meta.top_decks.size() + 1);
    // PSRO Round 1 的可利用度必须严格低于 Round 0（毒瘤已被吸纳进 Meta）
    VERIDECK_CHECK(res.rounds[1].exploitability < r0.exploitability);

    // 3. 验证 alpha-Rank 求解器分支可正常运行
    rcfg.psro_rounds = 1;
    rcfg.use_alpha_rank_meta = true;
    rcfg.holdout_pairs = 12;
    RedTeamPsroResult res_ar = run_red_team_psro(engine, base_meta, rcfg, 23019);
    VERIDECK_CHECK(res_ar.meta_solver == "alpha_rank");
    VERIDECK_CHECK(!res_ar.rounds.empty());
    VERIDECK_CHECK(res_ar.rounds[0].br_holdout_wr > 0.65);

    std::cout << "[PASS] test_v23_map_elites_and_red_team_psro_hidden_combo"
              << " (R0 holdout=" << (r0.br_holdout_wr * 100.0) << "% -> R1 exploit="
              << (res.rounds[1].exploitability * 100.0) << "%)\n";
}

void test_v231_qd_feedback_stage2_split_and_psro_semantics() {
    // 1. 验证 psro_rounds == 1 发现漏洞时返回 EXPLOIT_FOUND_UNEXPANDED（而非 UNCOUNTERED_THREAT）
    const std::string dsl = R"(
        game {
            hero_hp: 20
            starting_hand: 3
            max_mana: 10
            max_board: 5
            max_turns: 30
        }
        card "Footman"       { type: minion, cost: 1, atk: 1, hp: 2 }
        card "Guard"         { type: minion, cost: 2, atk: 2, hp: 3 }
        card "Knight"        { type: minion, cost: 3, atk: 3, hp: 4 }
        card "Sentinel"      { type: minion, cost: 4, atk: 4, hp: 5 }
        card "Golem"         { type: minion, cost: 5, atk: 5, hp: 6 }
        card "Titan"         { type: minion, cost: 6, atk: 6, hp: 7 }
        card "Abyssal Blast" { type: spell, cost: 1, on_play: { damage(enemy_hero, 10) } }
    )";
    CardDatabase db = DslParser::parse_source(dsl);
    GameEngine engine(db);

    EvolutionConfig ecfg;
    ecfg.population_size = 10;
    ecfg.generations = 5;
    ecfg.deck_size = 10;
    ecfg.max_copies = 2;
    ecfg.top_decks_for_matrix = 2;
    ecfg.matrix_games_per_pair = 6;
    ecfg.matrix_ismcts_iters = 20;
    ecfg.mcts_eval_interval = 0;
    ecfg.num_threads = 2;
    EvolutionResult evo = run_deck_evolution(engine, ecfg, 23101);
    // 合法卡组均费分箱应覆盖至少 2 个不同费用列
    std::set<uint32_t> occ_cols;
    for (const auto& cell : evo.map_elites.cells) {
        if (cell.occupied) occ_cols.insert(cell.col);
    }
    VERIDECK_CHECK(occ_cols.size() >= 2);

    EvolutionResult base_meta;
    base_meta.top_decks = {
        {{0, 0, 1, 1, 2, 2, 3, 3, 4, 4}, 0.50},
        {{1, 1, 2, 2, 3, 3, 4, 4, 5, 5}, 0.50}
    };
    base_meta.payoff_matrix = {{0.5, 0.5}, {0.5, 0.5}};
    base_meta.nash_weights = {0.5, 0.5};
    base_meta.map_elites = evo.map_elites;

    RedTeamConfig rcfg;
    rcfg.psro_rounds = 1;
    rcfg.red_pop_size = 10;
    rcfg.red_generations = 5;
    rcfg.search_games_per_deck = 6;
    rcfg.stage1_mcts_rerank_iters = 12;
    rcfg.top_candidates_to_verify = 3;
    rcfg.stage2a_val_pairs = 6;
    rcfg.holdout_pairs = 16;
    rcfg.holdout_ismcts_iters = 20;
    rcfg.matrix_games_per_pair = 6;
    rcfg.matrix_ismcts_iters = 20;
    rcfg.deck_size = 10;
    rcfg.max_copies = 2;
    rcfg.num_threads = 2;

    RedTeamPsroResult r1 = run_red_team_psro(engine, base_meta, rcfg, 23109);
    VERIDECK_CHECK(r1.rounds.size() == 1);
    VERIDECK_CHECK(r1.rounds[0].br_holdout_wr > 0.65);
    VERIDECK_CHECK(r1.status == "EXPLOIT_FOUND_UNEXPANDED");

    // 2. 验证 GomokuEngine::evaluate 区分行动方一步必胜冲四
    verideck::engines::GomokuEngine gomoku({9, 5, false, false, false, 0});
    Rng rng(1);
    auto st = gomoku.init_state(rng);
    // 黑棋 (player 0) 在第 4 行连成 4 子 (4,1)..(4,4)，轮到黑棋行动 -> 一步必胜
    st.board[4 * 9 + 1] = 1;
    st.board[4 * 9 + 2] = 1;
    st.board[4 * 9 + 3] = 1;
    st.board[4 * 9 + 4] = 1;
    st.board[2 * 9 + 2] = 2;
    st.board[2 * 9 + 3] = 2;
    st.board[2 * 9 + 4] = 2;
    st.current_player = 0;
    double ev_black_turn = gomoku.evaluate(st, 0);
    st.current_player = 1; // 轮到白棋行动，黑棋仍有双端活四无法单步全堵
    double ev_white_turn = gomoku.evaluate(st, 0);
    VERIDECK_CHECK(ev_black_turn > 0.99);
    VERIDECK_CHECK(ev_white_turn > 0.95);
    std::cout << "[PASS] test_v231_qd_feedback_stage2_split_and_psro_semantics\n";
}

void test_v24_patch_parser_and_apply_validation() {
    const std::string dsl = R"(
        game { hero_hp: 20, max_mana: 10 }
        card "Squire" { type: minion, cost: 1, atk: 2, hp: 2 }
        card "Knight" { type: minion, cost: 3, atk: 3, hp: 4 }
        card "Spark"  { type: spell,  cost: 1, on_play: { damage(enemy_hero, 2) } }
        card "Guard"  { type: minion, cost: 2, atk: 2, hp: 3, keywords: [taunt] }
    )";
    CardDatabase base_db = DslParser::parse_source(dsl);

    const std::string valid_json = R"({
        "cards": [
            { "name": "Squire", "cost": 2, "atk": 3 },
            { "name": "Spark",  "cost": 2 }
        ],
        "rules": {
            "hero_hp": 24,
            "second_player_extra_draw": 1
        },
        "thresholds": {
            "max_first_player_dev": 0.09,
            "min_skill_wr": 0.75
        }
    })";
    PatchSpec spec = parse_patch_json_string(valid_json);
    VERIDECK_CHECK(spec.cards.size() == 2);
    VERIDECK_CHECK(spec.rules.size() == 2);
    VERIDECK_CHECK(std::abs(spec.thresholds.max_first_player_dev - 0.09) < 1e-9);
    VERIDECK_CHECK(std::abs(spec.thresholds.min_skill_wr - 0.75) < 1e-9);

    CardDatabase patched = apply_patch(base_db, spec);
    VERIDECK_CHECK(patched.rules.hero_hp == 24);
    VERIDECK_CHECK(patched.rules.second_player_extra_draw == 1);
    const CardDef* p_squire = nullptr;
    const CardDef* p_spark = nullptr;
    for (const auto& c : patched.cards) {
        if (c.name == "Squire") p_squire = &c;
        if (c.name == "Spark") p_spark = &c;
    }
    VERIDECK_CHECK(p_squire != nullptr && p_squire->cost == 2 && p_squire->atk == 3 && p_squire->hp == 2);
    VERIDECK_CHECK(p_spark != nullptr && p_spark->cost == 2);
    // Base DB must remain untouched
    VERIDECK_CHECK(base_db.rules.hero_hp == 20);
    VERIDECK_CHECK(base_db.cards[0].cost == 1);

    // Modifying atk/hp on a spell must throw
    bool threw_spell = false;
    try {
        PatchSpec bad_spell = parse_patch_json_string(R"({ "cards": [ { "name": "Spark", "atk": 5 } ] })");
        (void)apply_patch(base_db, bad_spell);
    } catch (const std::exception&) {
        threw_spell = true;
    }
    VERIDECK_CHECK(threw_spell);

    // Unknown card must throw
    bool threw_unknown = false;
    try {
        PatchSpec bad_card = parse_patch_json_string(R"({ "cards": [ { "name": "GhostCard", "cost": 1 } ] })");
        (void)apply_patch(base_db, bad_card);
    } catch (const std::exception&) {
        threw_unknown = true;
    }
    VERIDECK_CHECK(threw_unknown);

    std::cout << "[PASS] test_v24_patch_parser_and_apply_validation\n";
}

void test_v24_verify_patch_crn_regression_gate() {
    const std::string dsl = R"(
        game { hero_hp: 15, max_mana: 8, max_turns: 30 }
        card "Footman"   { type: minion, cost: 1, atk: 1, hp: 2 }
        card "Archer"    { type: minion, cost: 2, atk: 2, hp: 2 }
        card "Shieldman" { type: minion, cost: 2, atk: 1, hp: 4, keywords: [taunt] }
        card "Vanguard"  { type: minion, cost: 3, atk: 3, hp: 3 }
        card "Bruiser"   { type: minion, cost: 4, atk: 4, hp: 4 }
        card "Bolt"      { type: spell,  cost: 2, on_play: { damage(enemy_hero, 3) } }
        card "Smite"     { type: spell,  cost: 1, on_play: { damage(enemy_hero, 2) } }
    )";
    CardDatabase db = DslParser::parse_source(dsl);

    PatchVerifyConfig cfg;
    cfg.games = 24;
    cfg.skill_games = 16;
    cfg.ismcts_iters = 15;
    cfg.deck_size = 10;
    cfg.ablation_pairs = 12;
    cfg.psro_rounds = 1;
    cfg.num_threads = 2;
    cfg.run_red_team = false;

    // 1. No-op patch under strict CRN must produce identical Baseline vs Patched metrics and PASS
    PatchSpec noop = parse_patch_json_string(R"({ "cards": [], "rules": {}, "thresholds": { "min_skill_wr": 0.50 } })");
    PatchVerifyResult r_noop = run_patch_verification(db, noop, cfg, 424242ULL);
    VERIDECK_CHECK(std::abs(r_noop.baseline.first_player_wr - r_noop.patched.first_player_wr) < 1e-9);
    VERIDECK_CHECK(std::abs(r_noop.base_loss - r_noop.patched_loss) < 1e-9);
    VERIDECK_CHECK(r_noop.gate_passed);

    // 2. Intentionally broken regression patch: Footman 1-cost 12/12 -> must trigger CI gate FAIL
    PatchSpec broken = parse_patch_json_string(R"({
        "cards": [ { "name": "Footman", "cost": 1, "atk": 12, "hp": 12 } ],
        "thresholds": { "max_card_abs_delta": 0.25, "max_otk_rate": 0.25, "min_skill_wr": 0.50 }
    })");
    PatchVerifyResult r_broken = run_patch_verification(db, broken, cfg, 424242ULL);
    VERIDECK_CHECK(r_broken.modified_cards.size() == 1);
    VERIDECK_CHECK(r_broken.modified_cards[0].name == "Footman");
    VERIDECK_CHECK(!r_broken.gate_passed);
    VERIDECK_CHECK(!r_broken.gate_reasons.empty());
    VERIDECK_CHECK(r_broken.patched_loss > r_broken.base_loss);

    std::cout << "[PASS] test_v24_verify_patch_crn_regression_gate\n";
}

void test_v241_patch_strict_validation_unicode_and_cache() {
    // 1. Unknown top-level key ("card" typo) must throw instead of silently becoming No-op PASS
    bool threw_root = false;
    try {
        (void)parse_patch_json_string(R"({ "card": [ { "name": "Footman", "cost": 2 } ] })");
    } catch (const std::exception&) {
        threw_root = true;
    }
    VERIDECK_CHECK(threw_root);

    // 2. Unknown card attribute key ("mana" typo) must throw
    bool threw_card_key = false;
    try {
        (void)parse_patch_json_string(R"({ "cards": [ { "name": "Footman", "mana": 2 } ] })");
    } catch (const std::exception&) {
        threw_card_key = true;
    }
    VERIDECK_CHECK(threw_card_key);

    // 3. Duplicate card entry must throw
    bool threw_dup = false;
    try {
        (void)parse_patch_json_string(R"({
            "cards": [
                { "name": "Footman", "cost": 2 },
                { "name": "Footman", "atk": 3 }
            ]
        })");
    } catch (const std::exception&) {
        threw_dup = true;
    }
    VERIDECK_CHECK(threw_dup);

    // 4. \uXXXX UTF-8 decoding (e.g. "\u706b\u7403" == "火球")
    PatchSpec u_spec = parse_patch_json_string(R"({ "cards": [ { "name": "\u706b\u7403", "cost": 5 } ], "meta": { "note": "ok" } })");
    VERIDECK_CHECK(u_spec.cards.size() == 1);
    VERIDECK_CHECK(u_spec.cards[0].name == "\xE7\x81\xAB\xE7\x90\x83");
    VERIDECK_CHECK(u_spec.cards[0].cost.value() == 5);

    // 5. Baseline snapshot cache save/load round-trip produces identical PatchVerifyResult
    const std::string dsl = R"(
        game { hero_hp: 20, max_mana: 10, starting_hand: 3, second_player_extra_draw: 1 }
        card "Footman"   { type: minion, cost: 1, atk: 2, hp: 2 }
        card "Archer"    { type: minion, cost: 2, atk: 2, hp: 2 }
        card "Shieldman" { type: minion, cost: 2, atk: 1, hp: 4, keywords: [taunt] }
        card "Vanguard"  { type: minion, cost: 3, atk: 3, hp: 3 }
        card "Bruiser"   { type: minion, cost: 4, atk: 4, hp: 4 }
        card "Bolt"      { type: spell,  cost: 2, on_play: { damage(enemy_hero, 3) } }
        card "Smite"     { type: spell,  cost: 1, on_play: { damage(enemy_hero, 2) } }
    )";
    CardDatabase db = DslParser::parse_source(dsl);
    PatchVerifyConfig cfg;
    cfg.games = 16;
    cfg.skill_games = 12;
    cfg.ismcts_iters = 12;
    cfg.deck_size = 10;
    cfg.ablation_pairs = 8;
    cfg.psro_rounds = 1;
    cfg.num_threads = 2;
    cfg.run_red_team = false;

    const uint64_t seed = 918273ULL;
    SnapshotMetrics base = evaluate_snapshot(db, cfg, seed);
    const std::string cache_path = "verideck_test_v241_cache.json";
    save_snapshot_cache_file(cache_path, base, db, seed, cfg);

    SnapshotMetrics loaded;
    VERIDECK_CHECK(load_snapshot_cache_file(cache_path, loaded, db, seed, cfg));
    VERIDECK_CHECK(!load_snapshot_cache_file(cache_path, loaded, db, seed + 1, cfg)); // seed mismatch must miss

    PatchSpec p = parse_patch_json_string(R"({ "cards": [ { "name": "Footman", "cost": 2 } ], "thresholds": { "min_skill_wr": 0.40 } })");
    PatchVerifyResult r_direct = run_patch_verification(db, p, cfg, seed);
    PatchVerifyResult r_cached = run_patch_verification(db, p, cfg, seed, &loaded);
    VERIDECK_CHECK(std::abs(r_direct.base_loss - r_cached.base_loss) < 1e-9);
    VERIDECK_CHECK(std::abs(r_direct.patched_loss - r_cached.patched_loss) < 1e-9);
    VERIDECK_CHECK(r_direct.gate_passed == r_cached.gate_passed);
    std::remove(cache_path.c_str());

    std::cout << "[PASS] test_v241_patch_strict_validation_unicode_and_cache\n";
}

void test_v25_continuous_aura_and_reactive_secrets() {
    // 1. Continuous Aura: ally atk/hp boost, spell cost reduction, and automatic retraction on death
    const std::string aura_dsl = R"(
        game { hero_hp: 20, max_mana: 10, starting_hand: 0, second_player_extra_draw: 0 }
        card "Warlord" {
            type: minion, cost: 3, atk: 2, hp: 3,
            aura_ally_atk: 1, aura_ally_hp: 1
        }
        card "Archmage" {
            type: minion, cost: 2, atk: 1, hp: 3,
            aura_spell_cost_delta: -1
        }
        card "Footman" {
            type: minion, cost: 1, atk: 1, hp: 1
        }
        card "Bolt" {
            type: spell, cost: 2, target: enemy_any,
            on_play: { damage(target, 2) }
        }
        card "Ping" {
            type: spell, cost: 1, target: enemy_minion,
            on_play: { damage(target, 1) }
        }
        card "Execute" {
            type: spell, cost: 1, target: enemy_minion,
            on_play: { destroy(target) }
        }
    )";
    CardDatabase db = DslParser::parse_source(aura_dsl);
    GameEngine eng(db);
    std::vector<uint16_t> empty_deck;
    GameState st = eng.init_match(empty_deck, empty_deck, 42ULL);
    st.players[0].mana = 10;
    st.players[0].max_mana = 10;
    st.players[0].hand[0] = 0; // Warlord
    st.players[0].hand[1] = 2; // Footman
    st.players[0].hand[2] = 1; // Archmage
    st.players[0].hand[3] = 3; // Bolt (cost 2 -> 1 with Archmage)
    st.players[0].hand_size = 4;

    // Play Warlord + Footman
    eng.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 0});
    eng.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 2});
    VERIDECK_CHECK(st.players[0].board_size == 2);
    // Warlord does not buff itself; Footman gets +1/+1
    VERIDECK_CHECK(eng.effective_minion_atk(st, 0, 0) == 2);
    VERIDECK_CHECK(eng.effective_minion_hp(st, 0, 0) == 3);
    VERIDECK_CHECK(eng.effective_minion_atk(st, 0, 1) == 2);
    VERIDECK_CHECK(eng.effective_minion_hp(st, 0, 1) == 2);

    // Play Archmage -> Bolt effective cost drops from 2 to 1
    eng.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 1});
    VERIDECK_CHECK(eng.effective_card_cost(st, 0, 3) == 1);
    st.players[0].mana = 1;
    std::vector<Action> legal;
    eng.get_legal_actions(st, legal);
    bool can_cast_bolt = false;
    for (const auto& a : legal) {
        if (a.type == ActionType::PlayCard && a.card_id == 3 && a.dst_idx == TARGET_ENEMY_HERO) {
            can_cast_bolt = true;
            break;
        }
    }
    VERIDECK_CHECK(can_cast_bolt);

    // End turn -> P1 pings Footman (base hp becomes 0, effective hp = 1 -> survives!)
    eng.apply_action(st, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    st.players[1].mana = 10;
    st.players[1].hand[0] = 4; // Ping
    st.players[1].hand[1] = 5; // Execute
    st.players[1].hand_size = 2;
    eng.apply_action(st, {ActionType::PlayCard, 0, 1, 4}); // Ping Footman (slot 1)
    VERIDECK_CHECK(st.players[0].board_size == 3); // Footman still alive due to Warlord +1 HP aura!
    VERIDECK_CHECK(st.players[0].board[1].hp == 0);
    VERIDECK_CHECK(eng.effective_minion_hp(st, 0, 1) == 1);

    // P1 destroys Warlord (slot 0) -> aura retracts -> Footman's effective HP drops to 0 and dies in fixpoint resolve_deaths!
    eng.apply_action(st, {ActionType::PlayCard, 0, 0, 5});
    VERIDECK_CHECK(st.players[0].board_size == 1); // Only Archmage remains
    VERIDECK_CHECK(st.players[0].board[0].card_id == 1);

    // 2. Reactive Secrets: Counterspell, Snipe Trap (kill attacker), Frost Trap (freeze attacker), Ambush (on_enemy_play_minion)
    const std::string secret_dsl = R"(
        game { hero_hp: 20, max_mana: 10, starting_hand: 0, second_player_extra_draw: 0 }
        card "Counterspell" {
            type: spell, cost: 2,
            secret_trigger: on_enemy_spell,
            secret_effect: { counter_spell() }
        }
        card "SnipeTrap" {
            type: spell, cost: 2,
            secret_trigger: on_enemy_attack,
            secret_effect: { damage(target, 3) }
        }
        card "FrostTrap" {
            type: spell, cost: 2,
            secret_trigger: on_enemy_attack,
            secret_effect: { freeze(target) }
        }
        card "Ambush" {
            type: spell, cost: 2,
            secret_trigger: on_enemy_play_minion,
            secret_effect: { damage(target, 2) }
        }
        card "Fireball" {
            type: spell, cost: 3,
            on_play: { damage(enemy_hero, 6) }
        }
        card "Raider" {
            type: minion, cost: 1, atk: 3, hp: 2, keywords: [charge]
        }
        card "Ogre" {
            type: minion, cost: 4, atk: 4, hp: 5, keywords: [charge]
        }
    )";
    CardDatabase sdb = DslParser::parse_source(secret_dsl);
    GameEngine seng(sdb);
    GameState sst = seng.init_match(empty_deck, empty_deck, 99ULL);
    // P0 arms Counterspell + SnipeTrap + Ambush (3 secrets), verify duplicate Counterspell rejected
    sst.players[0].mana = 10;
    sst.players[0].hand[0] = 0; // Counterspell
    sst.players[0].hand[1] = 0; // Duplicate Counterspell
    sst.players[0].hand[2] = 1; // SnipeTrap
    sst.players[0].hand[3] = 3; // Ambush
    sst.players[0].hand_size = 4;
    seng.apply_action(sst, {ActionType::PlayCard, 0, TARGET_NONE, 0});
    VERIDECK_CHECK(sst.players[0].secret_size == 1);
    seng.get_legal_actions(sst, legal);
    bool can_dup_secret = false;
    for (const auto& a : legal) {
        if (a.type == ActionType::PlayCard && a.card_id == 0) can_dup_secret = true;
    }
    VERIDECK_CHECK(!can_dup_secret);
    seng.apply_action(sst, {ActionType::PlayCard, 1, TARGET_NONE, 1}); // SnipeTrap
    seng.apply_action(sst, {ActionType::PlayCard, 1, TARGET_NONE, 3}); // Ambush
    VERIDECK_CHECK(sst.players[0].secret_size == 3);

    // Pass to P1
    seng.apply_action(sst, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    sst.players[1].mana = 10;
    sst.players[1].hand[0] = 4; // Fireball
    sst.players[1].hand[1] = 5; // Raider (3/2 Charge)
    sst.players[1].hand[2] = 6; // Ogre (4/5 Charge)
    sst.players[1].hand_size = 3;

    // P1 casts Fireball -> Counterspell triggers and negates all 6 damage!
    int16_t hp_before_fb = sst.players[0].hero_hp;
    seng.apply_action(sst, {ActionType::PlayCard, 0, TARGET_NONE, 4});
    VERIDECK_CHECK(sst.players[0].hero_hp == hp_before_fb);
    VERIDECK_CHECK(sst.players[0].secret_size == 2);

    // P1 plays Raider (3/2) -> Ambush triggers and kills Raider immediately!
    seng.apply_action(sst, {ActionType::PlayCard, 0, TARGET_NONE, 5});
    VERIDECK_CHECK(sst.players[1].board_size == 0);
    VERIDECK_CHECK(sst.players[0].secret_size == 1);

    // P1 plays Ogre (4/5), then attacks P0 hero -> SnipeTrap deals 3 to Ogre (survives at 2 HP and completes attack)
    seng.apply_action(sst, {ActionType::PlayCard, 0, TARGET_NONE, 6});
    VERIDECK_CHECK(sst.players[1].board_size == 1);
    seng.apply_action(sst, {ActionType::AttackHero, 0, TARGET_ENEMY_HERO, TOKEN_CARD_ID});
    VERIDECK_CHECK(sst.players[1].board[0].hp == 2);
    VERIDECK_CHECK(sst.players[0].hero_hp == hp_before_fb - 4);
    VERIDECK_CHECK(sst.players[0].secret_size == 0);

    // Verify FrostTrap aborts attack completely without dealing hero damage
    seng.apply_action(sst, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    sst.players[0].mana = 10;
    sst.players[0].hand[0] = 2; // FrostTrap
    sst.players[0].hand_size = 1;
    seng.apply_action(sst, {ActionType::PlayCard, 0, TARGET_NONE, 2});
    seng.apply_action(sst, {ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    int16_t hp_before = sst.players[0].hero_hp;
    seng.apply_action(sst, {ActionType::AttackHero, 0, TARGET_ENEMY_HERO, TOKEN_CARD_ID});
    VERIDECK_CHECK(sst.players[0].hero_hp == hp_before); // Frozen before combat -> 0 damage
    VERIDECK_CHECK(sst.players[1].board[0].frozen);

    // 3. DSL validation rejects aura on spell and counter_spell() on non-spell trigger
    bool threw_bad_aura = false;
    try {
        (void)DslParser::parse_source(R"(card "Bad" { type: spell, cost: 1, aura_ally_atk: 1 })");
    } catch (const std::exception&) { threw_bad_aura = true; }
    VERIDECK_CHECK(threw_bad_aura);

    bool threw_bad_counter = false;
    try {
        (void)DslParser::parse_source(R"(
            card "BadSecret" {
                type: spell, cost: 1,
                secret_trigger: on_enemy_attack,
                secret_effect: { counter_spell() }
            }
        )");
    } catch (const std::exception&) { threw_bad_counter = true; }
    VERIDECK_CHECK(threw_bad_counter);

    std::cout << "[PASS] test_v25_continuous_aura_and_reactive_secrets\n";
}

void test_v25_heuristic_features_and_weights_loader() {
    const std::string dsl = R"(
        game { hero_hp: 20, max_mana: 10, starting_hand: 0, second_player_extra_draw: 0 }
        card "Warlord" { type: minion, cost: 3, atk: 2, hp: 3, aura_ally_atk: 1 }
        card "Trap" { type: spell, cost: 2, secret_trigger: on_enemy_spell, secret_effect: { counter_spell() } }
    )";
    CardDatabase db = DslParser::parse_source(dsl);
    GameEngine eng(db);
    std::vector<uint16_t> empty_deck;
    GameState st = eng.init_match(empty_deck, empty_deck, 123ULL);
    st.players[0].mana = 10;
    st.players[0].hand[0] = 0; // Warlord
    st.players[0].hand[1] = 1; // Trap
    st.players[0].hand_size = 2;
    eng.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 0});
    eng.apply_action(st, {ActionType::PlayCard, 0, TARGET_NONE, 1});

    auto f0 = eng.extract_heuristic_features(st, 0);
    auto f1 = eng.extract_heuristic_features(st, 1);
    for (std::size_t k = 0; k < NUM_HEURISTIC_FEATURES; ++k) {
        VERIDECK_CHECK(std::abs(f0[k] + f1[k]) < 1e-9); // Exact antisymmetry
    }
    VERIDECK_CHECK(std::abs(f0[8] - 2.0) < 1e-9);  // board_atk
    VERIDECK_CHECK(std::abs(f0[9] - 3.0) < 1e-9);  // board_hp
    VERIDECK_CHECK(f0[10] > 1.0);                  // aura value in board_keywords_and_aura
    VERIDECK_CHECK(std::abs(f0[11] - 1.0) < 1e-9); // active_secrets

    // Valid JSON load + custom weights change heuristic output
    const std::string wpath = "verideck_test_v25_weights.json";
    {
        std::ofstream ofs(wpath);
        ofs << R"({"weights": [2.0, 1.0, 2.0, 0.3, 0.2, 1.5, 1.0, 2.0, 3.0, 2.0, 1.2, 2.5], "scale": 0.15})";
    }
    HeuristicWeights lw = load_heuristic_weights_file(wpath);
    VERIDECK_CHECK(std::abs(lw.w[0] - 2.0) < 1e-9);
    VERIDECK_CHECK(std::abs(lw.w[11] - 2.5) < 1e-9);
    VERIDECK_CHECK(std::abs(lw.scale - 0.15) < 1e-9);
    GameEngine eng_custom(db, lw);
    VERIDECK_CHECK(eng_custom.evaluate_heuristic(st, 0) > eng.evaluate_heuristic(st, 0));

    // Negative weight must throw
    {
        std::ofstream ofs(wpath);
        ofs << R"({"weights": [-0.5, 1.0, 1.0, 0.2, 0.2, 1.0, 1.0, 2.0, 2.0, 1.5, 1.0, 1.5]})";
    }
    bool threw_neg = false;
    try { (void)load_heuristic_weights_file(wpath); } catch (const std::exception&) { threw_neg = true; }
    VERIDECK_CHECK(threw_neg);

    // Wrong length (11) must throw
    {
        std::ofstream ofs(wpath);
        ofs << R"({"weights": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]})";
    }
    bool threw_len = false;
    try { (void)load_heuristic_weights_file(wpath); } catch (const std::exception&) { threw_len = true; }
    VERIDECK_CHECK(threw_len);
    std::remove(wpath.c_str());

    std::cout << "[PASS] test_v25_heuristic_features_and_weights_loader\n";
}

void test_v251_aura_destroy_deathtouch_and_secret_determinize() {
    const std::string dsl = R"(
game { hero_hp: 20 starting_hand: 1 max_hand: 8 max_board: 5 max_mana: 10 max_turns: 30 }
card "HP Lord" {
  type: minion, cost: 2, atk: 1, hp: 3
  aura_ally_hp: 2
}
card "Guard" {
  type: minion, cost: 1, atk: 2, hp: 3
}
card "Execute" {
  type: spell, cost: 1, target: enemy_minion
  on_play: { destroy(target) }
}
card "Viper" {
  type: minion, cost: 1, atk: 1, hp: 1
  keywords: [charge, deathtouch]
}
card "Counter A" {
  type: spell, cost: 1
  secret_trigger: on_enemy_spell
  secret_effect: { counter_spell() }
}
card "Counter B" {
  type: spell, cost: 1
  secret_trigger: on_enemy_spell
  secret_effect: { counter_spell() }
}
card "Trap Attack" {
  type: spell, cost: 1
  secret_trigger: on_enemy_attack
  secret_effect: { damage(target, 2) }
}
card "Spark" {
  type: spell, cost: 1
  on_play: { damage(enemy_hero, 3) }
}
)";
    CardDatabase db = DslParser::parse_source(dsl);
    GameEngine eng(db);
    auto find_id = [](const CardDatabase& d, const std::string& n) -> uint16_t {
        for (const auto& c : d.cards) if (c.name == n) return c.id;
        throw std::runtime_error("card not found: " + n);
    };
    const uint16_t id_lord = find_id(db, "HP Lord");
    const uint16_t id_guard = find_id(db, "Guard");
    const uint16_t id_exec = find_id(db, "Execute");
    const uint16_t id_viper = find_id(db, "Viper");
    const uint16_t id_ca = find_id(db, "Counter A");
    const uint16_t id_cb = find_id(db, "Counter B");
    const uint16_t id_trap = find_id(db, "Trap Attack");
    const uint16_t id_spark = find_id(db, "Spark");

    // 1. +HP aura must NOT grant immunity to destroy(target)
    {
        GameState st;
        st.players[0].hero_hp = st.players[0].max_hero_hp = 20;
        st.players[1].hero_hp = st.players[1].max_hero_hp = 20;
        st.players[0].mana = st.players[0].max_mana = 10;
        st.current_player = 0;
        st.players[1].board_size = 2;
        st.players[1].board[0] = MinionInstance{id_lord, 1, 3, 3, 0, true, false, false, false};
        st.players[1].board[1] = MinionInstance{id_guard, 2, 3, 3, 0, true, false, false, false};
        VERIDECK_CHECK(eng.effective_minion_hp(st, 1, 1) == 5);
        st.players[0].hand_size = 1;
        st.players[0].hand[0] = id_exec;
        eng.apply_action(st, Action{ActionType::PlayCard, 0, 1, id_exec});
        VERIDECK_CHECK(st.players[1].board_size == 1);
        VERIDECK_CHECK(st.players[1].board[0].card_id == id_lord);
    }

    // 2. +HP aura must NOT grant immunity to Deathtouch combat damage
    {
        GameState st;
        st.players[0].hero_hp = st.players[0].max_hero_hp = 20;
        st.players[1].hero_hp = st.players[1].max_hero_hp = 20;
        st.players[0].mana = st.players[0].max_mana = 10;
        st.current_player = 0;
        st.players[0].board_size = 1;
        st.players[0].board[0] = MinionInstance{id_viper, 1, 1, 1, Keyword::Charge | Keyword::Deathtouch, true, false, false, false};
        st.players[1].board_size = 2;
        st.players[1].board[0] = MinionInstance{id_lord, 1, 3, 3, 0, true, false, false, false};
        st.players[1].board[1] = MinionInstance{id_guard, 2, 3, 3, 0, true, false, false, false};
        eng.apply_action(st, Action{ActionType::AttackMinion, 0, 1, id_viper});
        VERIDECK_CHECK(st.players[1].board_size == 1);
        VERIDECK_CHECK(st.players[1].board[0].card_id == id_lord);
    }

    // 3. Double on_enemy_spell secrets: first counter_spell() breaks window, second stays active
    {
        GameState st;
        st.players[0].hero_hp = st.players[0].max_hero_hp = 20;
        st.players[1].hero_hp = st.players[1].max_hero_hp = 20;
        st.players[0].mana = st.players[0].max_mana = 10;
        st.current_player = 0;
        st.players[1].secret_size = 2;
        st.players[1].secrets[0] = id_ca;
        st.players[1].secrets[1] = id_cb;
        st.players[0].hand_size = 1;
        st.players[0].hand[0] = id_spark;
        eng.apply_action(st, Action{ActionType::PlayCard, 0, TARGET_NONE, id_spark});
        VERIDECK_CHECK(st.players[1].hero_hp == 20);      // Spark countered
        VERIDECK_CHECK(st.players[1].secret_size == 1);   // Counter B preserved!
        VERIDECK_CHECK(st.players[1].secrets[0] == id_cb);
    }

    // 4. determinize & determinize_belief resample hidden secrets without peeking & conserve multiset
    {
        GameState st;
        st.players[0].hero_hp = st.players[0].max_hero_hp = 20;
        st.players[1].hero_hp = st.players[1].max_hero_hp = 20;
        st.players[1].secret_size = 1;
        st.players[1].secrets[0] = id_ca;
        st.players[1].hand_size = 2;
        st.players[1].hand[0] = id_cb;
        st.players[1].hand[1] = id_guard;
        st.players[1].deck_size = 2;
        st.players[1].deck[0] = id_trap;
        st.players[1].deck[1] = id_spark;

        auto multiset_sig = [](const PlayerState& ps) {
            std::vector<uint16_t> all;
            for (uint8_t i = 0; i < ps.hand_size; ++i) all.push_back(ps.hand[i]);
            for (uint8_t i = 0; i < ps.deck_size; ++i) all.push_back(ps.deck[i]);
            for (uint8_t i = 0; i < ps.secret_size; ++i) all.push_back(ps.secrets[i]);
            std::sort(all.begin(), all.end());
            return all;
        };
        const auto orig_sig = multiset_sig(st.players[1]);
        Rng sampler(2026251ULL);
        bool saw_other_det = false;
        bool saw_other_belief = false;
        for (int k = 0; k < 40; ++k) {
            GameState d1 = eng.determinize(st, 0, sampler);
            VERIDECK_CHECK(d1.players[1].secret_size == 1);
            VERIDECK_CHECK(db.get(d1.players[1].secrets[0]).is_secret());
            VERIDECK_CHECK(multiset_sig(d1.players[1]) == orig_sig);
            if (d1.players[1].secrets[0] != id_ca) saw_other_det = true;

            GameState d2 = eng.determinize_belief(st, 0, sampler);
            VERIDECK_CHECK(d2.players[1].secret_size == 1);
            VERIDECK_CHECK(db.get(d2.players[1].secrets[0]).is_secret());
            VERIDECK_CHECK(multiset_sig(d2.players[1]) == orig_sig);
            if (d2.players[1].secrets[0] != id_ca) saw_other_belief = true;
        }
        VERIDECK_CHECK(saw_other_det);
        VERIDECK_CHECK(saw_other_belief);
    }

    std::cout << "[PASS] test_v251_aura_destroy_deathtouch_and_secret_determinize\n";
}

void test_v251_mini_json_weights_and_pipeline_plumbing() {
    // 1. MiniJsonParser must ignore "weights" inside unrelated string values & enforce strict JSON
    const std::string wpath = "verideck_test_v251_weights.json";
    {
        std::ofstream ofs(wpath);
        ofs << R"({"note": "\"weights\": [9,9,9]", "weights": [1.5, 0.9, 1.8, 0.25, 0.20, 1.4, 1.2, 2.2, 2.2, 1.6, 1.0, 1.6], "scale": 0.14})";
    }
    HeuristicWeights lw = load_heuristic_weights_file(wpath);
    VERIDECK_CHECK(std::abs(lw.w[0] - 1.5) < 1e-9);
    VERIDECK_CHECK(std::abs(lw.scale - 0.14) < 1e-9);
    std::remove(wpath.c_str());

    // 2. PatchVerifyConfig baseline cache must invalidate when weights fingerprint changes
    PatchVerifyConfig cfg1;
    cfg1.games = 20;
    cfg1.skill_games = 10;
    cfg1.ismcts_iters = 10;
    cfg1.weights = HeuristicWeights{};
    SnapshotMetrics snap;
    snap.first_player_wr = 0.51;
    snap.skill_wr = 0.85;
    snap.norm_entropy = 0.9;
    snap.red_team_status = "OK";
    CardDatabase empty_db;
    const std::string cpath = "verideck_test_v251_cache.json";
    save_snapshot_cache_file(cpath, snap, empty_db, 12345ULL, cfg1);

    SnapshotMetrics loaded;
    VERIDECK_CHECK(load_snapshot_cache_file(cpath, loaded, empty_db, 12345ULL, cfg1));
    PatchVerifyConfig cfg2 = cfg1;
    cfg2.weights.w[0] += 0.5;
    VERIDECK_CHECK(!load_snapshot_cache_file(cpath, loaded, empty_db, 12345ULL, cfg2));
    std::remove(cpath.c_str());

    // 3. Upgraded exp_hearthstone.card & exp_mtg.card parse cleanly with v2.5 auras & secrets
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    auto find_id = [](const CardDatabase& d, const std::string& n) -> uint16_t {
        for (const auto& c : d.cards) if (c.name == n) return c.id;
        throw std::runtime_error("card not found: " + n);
    };
    CardDatabase hs_db = DslParser::parse_file(root + "/rules/experiments/exp_hearthstone.card");
    CardDatabase mtg_db = DslParser::parse_file(root + "/rules/experiments/exp_mtg.card");
    VERIDECK_CHECK(hs_db.get(find_id(hs_db, "Stormwind Champion")).aura_ally_hp == 1);
    VERIDECK_CHECK(hs_db.get(find_id(hs_db, "Sorcerer Apprentice")).aura_spell_cost_delta == -1);
    VERIDECK_CHECK(hs_db.get(find_id(hs_db, "Counterspell HS")).is_secret());
    VERIDECK_CHECK(mtg_db.get(find_id(mtg_db, "Benalish Marshal")).aura_ally_atk == 1);
    VERIDECK_CHECK(mtg_db.get(find_id(mtg_db, "Counterspell MTG")).is_secret());

    std::cout << "[PASS] test_v251_mini_json_weights_and_pipeline_plumbing\n";
}

void test_v26_small_vector_and_zero_alloc_actions() {
    SmallVector<int, 4> sv;
    VERIDECK_CHECK(sv.empty());
    VERIDECK_CHECK(!sv.using_heap());
    for (int i = 0; i < 4; ++i) sv.push_back(i * 10);
    VERIDECK_CHECK(sv.size() == 4);
    VERIDECK_CHECK(!sv.using_heap());
    VERIDECK_CHECK(sv.front() == 0 && sv.back() == 30);

    // Spillover beyond inline capacity
    sv.push_back(40);
    sv.push_back(50);
    VERIDECK_CHECK(sv.size() == 6);
    VERIDECK_CHECK(sv.using_heap());
    int sum = 0;
    for (int v : sv) sum += v;
    VERIDECK_CHECK(sum == 150);

    // clear() returns to inline zero-alloc mode
    sv.clear();
    VERIDECK_CHECK(sv.empty());
    VERIDECK_CHECK(!sv.using_heap());
    sv.push_back(99);
    VERIDECK_CHECK(sv.size() == 1 && sv[0] == 99 && !sv.using_heap());

    // ActionList and std::vector<Action> overloads produce identical legal actions
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    CardDatabase db = DslParser::parse_file(root + "/rules/core_duel.card");
    GameEngine eng(db);
    std::vector<uint16_t> deck;
    for (uint16_t i = 0; i < 10 && i < db.cards.size(); ++i) {
        deck.push_back(i);
        deck.push_back(i);
    }
    GameState st = eng.init_match(deck, deck, 26001ULL);
    st.players[0].mana = st.players[0].max_mana = 6;
    ActionList al;
    std::vector<Action> vl;
    eng.get_legal_actions(st, al);
    eng.get_legal_actions(st, vl);
    VERIDECK_CHECK(al.size() == vl.size());
    VERIDECK_CHECK(!al.using_heap());
    for (std::size_t i = 0; i < al.size(); ++i) {
        VERIDECK_CHECK(al[i] == vl[i]);
    }
    std::cout << "[PASS] test_v26_small_vector_and_zero_alloc_actions\n";
}

void test_v26_ismcts_same_turn_subtree_reuse_and_isolation() {
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    CardDatabase db = DslParser::parse_file(root + "/rules/core_duel.card");
    GameEngine eng(db);
    std::vector<uint16_t> deck;
    for (uint16_t i = 0; i < 10 && i < db.cards.size(); ++i) {
        deck.push_back(i);
        deck.push_back(i);
    }

    auto run_once = [&](uint64_t seed) {
        ISMCTSConfig cfg;
        cfg.iterations = 64;
        cfg.exploration_c = 1.414;
        cfg.max_rollout_steps = 20;
        cfg.reuse_subtree = true;
        ISMCTSAgent ai0(cfg), ai1(cfg);
        GameState st = eng.init_match(deck, deck, seed);
        Rng rng(seed ^ 0x123456789ABCDEF0ULL);
        uint32_t steps = 0;
        while (!st.game_over && steps < 200) {
            Action a = (st.current_player == 0)
                ? ai0.choose_action(eng, st, rng)
                : ai1.choose_action(eng, st, rng);
            eng.apply_action(st, a);
            steps++;
        }
        return std::tuple<int8_t, uint16_t, uint64_t, uint64_t>{
            st.winner, st.turn_number,
            ai0.subtree_hits() + ai1.subtree_hits(),
            ai0.subtree_reused_visits() + ai1.subtree_reused_visits()
        };
    };

    auto [w1, t1, h1, rv1] = run_once(260099ULL);
    auto [w2, t2, h2, rv2] = run_once(260099ULL);
    VERIDECK_CHECK(w1 == w2 && t1 == t2 && h1 == h2 && rv1 == rv2);
    VERIDECK_CHECK(h1 > 0);
    VERIDECK_CHECK(rv1 > 0);

    // Cross-match isolation: switching to a different match_uid must NOT produce a false subtree hit
    ISMCTSConfig cfg;
    cfg.iterations = 24;
    cfg.reuse_subtree = true;
    ISMCTSAgent ai(cfg);
    GameState m1 = eng.init_match(deck, deck, 1001ULL);
    m1.players[0].mana = m1.players[0].max_mana = 5;
    Rng rng1(777ULL);
    Action a1 = ai.choose_action(eng, m1, rng1);
    eng.apply_action(m1, a1);
    uint64_t hits_before = ai.subtree_hits();

    GameState m2 = eng.init_match(deck, deck, 2002ULL);
    m2.players[0].mana = m2.players[0].max_mana = 5;
    m2.action_seq = m1.action_seq; // even if action_seq coincides, match_uid differs!
    (void)ai.choose_action(eng, m2, rng1);
    VERIDECK_CHECK(ai.subtree_hits() == hits_before);

    std::cout << "[PASS] test_v26_ismcts_same_turn_subtree_reuse_and_isolation (hits=" << h1 << ", reused_visits=" << rv1 << ")\n";
}

void test_v30_c_api_lifecycle_and_determinism() {
    VERIDECK_CHECK(std::string(vd_version()) == "6.1.0");
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    std::string rules_file = root + "/rules/core_duel.card";
    vd_engine_t* eng = vd_engine_create_from_file(rules_file.c_str(), nullptr);
    VERIDECK_CHECK(eng != nullptr);
    VERIDECK_CHECK(vd_engine_card_count(eng) > 0);
    VERIDECK_CHECK(std::string(vd_engine_card_name(eng, 0)).size() > 0);

    auto run_capi_game = [&](uint64_t seed) {
        vd_state_t* st = vd_engine_init_random_match(eng, 20, seed);
        VERIDECK_CHECK(st != nullptr);
        vd_agent_t* a0 = vd_agent_create_ismcts(16, 1.414, 20, 1, 1, 1, 1);
        vd_agent_t* a1 = vd_agent_create_ismcts(16, 1.414, 20, 1, 1, 1, 1);
        VERIDECK_CHECK(a0 != nullptr && a1 != nullptr);
        uint32_t step = 0;
        while (!vd_state_is_over(st) && step < 200) {
            vd_action_t legal[64];
            int32_t n_legal = vd_engine_get_legal_actions(eng, st, legal, 64);
            VERIDECK_CHECK(n_legal > 0);
            vd_action_t act{};
            vd_agent_t* cur = (vd_state_current_player(st) == 0) ? a0 : a1;
            int32_t rc = vd_agent_choose_action(cur, eng, st, seed + step * 31ULL, &act);
            VERIDECK_CHECK(rc == 0);
            VERIDECK_CHECK(vd_engine_apply_action(eng, st, act) == 0);
            step++;
        }
        int32_t w = vd_state_winner(st);
        uint32_t t = vd_state_turn(st);
        uint64_t s0 = 0, h0 = 0, rv0 = 0;
        vd_agent_stats(a0, &s0, &h0, &rv0);
        VERIDECK_CHECK(s0 > 0);
        vd_agent_destroy(a0);
        vd_agent_destroy(a1);
        vd_state_destroy(st);
        return std::pair<int32_t, uint32_t>{w, t};
    };

    auto r1 = run_capi_game(30001ULL);
    auto r2 = run_capi_game(30001ULL);
    VERIDECK_CHECK(r1 == r2);

    vd_engine_t* bad = vd_engine_create_from_file("nonexistent_file_xyz.card", nullptr);
    VERIDECK_CHECK(bad == nullptr);
    VERIDECK_CHECK(std::string(vd_last_error()).size() > 0);

    vd_engine_destroy(eng);
    std::cout << "[PASS] test_v30_c_api_lifecycle_and_determinism\n";
}

void test_v30_ismcts_ablation_toggles() {
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    CardDatabase db = DslParser::parse_file(root + "/rules/core_duel.card");
    GameEngine eng(db);
    std::vector<uint16_t> deck;
    for (uint16_t i = 0; i < 10 && i < db.cards.size(); ++i) {
        deck.push_back(i);
        deck.push_back(i);
    }
    GameState st = eng.init_match(deck, deck, 30099ULL);
    st.players[0].mana = st.players[0].max_mana = 5;

    for (int mask = 0; mask < 16; ++mask) {
        ISMCTSConfig cfg;
        cfg.iterations = 12;
        cfg.max_rollout_steps = 12;
        cfg.use_tactical_rollout = (mask & 1) != 0;
        cfg.use_rave = (mask & 2) != 0;
        cfg.use_belief_determinization = (mask & 4) != 0;
        cfg.reuse_subtree = (mask & 8) != 0;
        ISMCTSAgent ai(cfg);
        Rng rng(30100ULL + static_cast<uint64_t>(mask));
        Action act = ai.choose_action(eng, st, rng);
        ActionList legal;
        eng.get_legal_actions(st, legal);
        bool found = false;
        for (const auto& la : legal) {
            if (la == act) { found = true; break; }
        }
        VERIDECK_CHECK(found);
    }
    std::cout << "[PASS] test_v30_ismcts_ablation_toggles\n";
}

void test_v301_aura_pending_destroy_in_combat_and_secret_lethal_guard() {
    // 1. P0-3: A minion under +HP aura destroyed by OnEnemyAttack secret MUST NOT deal combat damage!
    const std::string dsl = R"(
game { hero_hp: 20, starting_hand: 1, max_hand: 8, max_board: 5, max_mana: 10, max_turns: 20 }
card "AuraLord" { type: minion, cost: 1, atk: 1, hp: 3, aura_ally_hp: 1 }
card "Attacker" { type: minion, cost: 1, atk: 5, hp: 2, keywords: [charge] }
card "KillTrap" { type: spell, cost: 1, secret_trigger: on_enemy_attack, secret_effect: { destroy(target) } }
)";
    CardDatabase db = DslParser::parse_source(dsl);
    GameEngine eng(db);
    std::vector<uint16_t> deck(10, 0);
    GameState st = eng.init_match(deck, deck, 30101ULL);
    st.players[0].board_size = 2;
    st.players[0].board[0] = MinionInstance{0, 1, 3, 3, 0, false, false, false}; // AuraLord (+1 HP aura)
    st.players[0].board[1] = MinionInstance{1, 5, 2, 2, Keyword::Charge, true, false, false}; // Attacker
    st.players[1].secret_size = 1;
    st.players[1].secrets[0] = 2; // KillTrap
    st.players[1].hero_hp = 5;    // Would die if destroyed Attacker still dealt damage!

    eng.apply_action(st, Action{ActionType::AttackHero, 1, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(!st.game_over);
    VERIDECK_CHECK(st.players[1].hero_hp == 5); // KillTrap destroyed Attacker before damage!
    VERIDECK_CHECK(st.players[0].board_size == 1); // Only AuraLord remains

    // 2. P0-1: stochastic_epoch increments on draw_card and invalidates stale subtree cache
    uint32_t ep0 = st.stochastic_epoch;
    eng.apply_action(st, Action{ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
    VERIDECK_CHECK(st.stochastic_epoch > ep0);

    std::cout << "[PASS] test_v301_aura_pending_destroy_in_combat_and_secret_lethal_guard\n";
}

void test_v301_c_api_bounds_validation_and_new_rulesets() {
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    // 1. C ABI bounds checks: out-of-range card_id & invalid action.type must fail cleanly
    std::string core_file = root + "/rules/core_duel.card";
    vd_engine_t* eng = vd_engine_create_from_file(core_file.c_str(), nullptr);
    VERIDECK_CHECK(eng != nullptr);
    uint16_t bad_deck[2] = {0, 9999};
    uint16_t ok_deck[2] = {0, 0};
    VERIDECK_CHECK(vd_engine_init_match(eng, bad_deck, 2, ok_deck, 2, 42ULL) == nullptr);
    VERIDECK_CHECK(std::string(vd_last_error()).find("out-of-range") != std::string::npos);

    vd_state_t* st = vd_engine_init_random_match(eng, 20, 42ULL);
    VERIDECK_CHECK(st != nullptr);
    vd_action_t bad_act{99, 0, 0, 0};
    VERIDECK_CHECK(vd_engine_apply_action(eng, st, bad_act) == -1);
    VERIDECK_CHECK(std::string(vd_last_error()).find("Invalid action.type") != std::string::npos);
    vd_state_destroy(st);
    vd_engine_destroy(eng);

    // 2. New v3.0.1 cross-game rulesets parse & simulate cleanly to completion
    const std::vector<std::string> new_rules = {
        root + "/rules/experiments/exp_yugioh_speed.card",
        root + "/rules/experiments/exp_pokemon_tcg.card",
        root + "/rules/experiments/exp_marvel_snap.card"
    };
    for (const auto& rf : new_rules) {
        CardDatabase rdb = DslParser::parse_file(rf);
        VERIDECK_CHECK(rdb.cards.size() >= 16);
        GameEngine reng(rdb);
        Rng drng(30177ULL);
        auto d0 = build_legal_random_deck(rdb, 20, 2, drng);
        auto d1 = build_legal_random_deck(rdb, 20, 2, drng);
        GameState rst = reng.init_match(d0, d1, 30177ULL);
        ISMCTSConfig cfg;
        cfg.iterations = 12;
        cfg.max_rollout_steps = 16;
        ISMCTSAgent ai(cfg);
        Rng arng(30188ULL);
        uint32_t steps = 0;
        while (!rst.game_over && steps < 250) {
            Action a = ai.choose_action(reng, rst, arng);
            reng.apply_action(rst, a);
            steps++;
        }
        VERIDECK_CHECK(rst.game_over);
    }
    std::cout << "[PASS] test_v301_c_api_bounds_validation_and_new_rulesets\n";
}

void test_v302_mean_preserving_half_decay_and_reset() {
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    CardDatabase db = DslParser::parse_file(root + "/rules/core_duel.card");
    GameEngine eng(db);
    std::vector<uint16_t> deck;
    for (uint16_t i = 0; i < 10 && i < db.cards.size(); ++i) {
        deck.push_back(i);
        deck.push_back(i);
    }
    // 1. Low-budget (<60 iters) must cleanly bypass subtree caching/reuse (zero overhead cold-start)
    {
        ISMCTSConfig low_cfg;
        low_cfg.iterations = 25;
        low_cfg.max_rollout_steps = 12;
        low_cfg.reuse_subtree = true;
        ISMCTSAgent low_ai(low_cfg);
        GameState st_low = eng.init_match(deck, deck, 30200ULL);
        st_low.players[0].mana = st_low.players[0].max_mana = 6;
        Rng rng_low(30200ULL);
        for (uint32_t s = 0; !st_low.game_over && s < 25; ++s) {
            Action a = low_ai.choose_action(eng, st_low, rng_low);
            eng.apply_action(st_low, a);
        }
        VERIDECK_CHECK(low_ai.total_searches() > 0);
        VERIDECK_CHECK(low_ai.subtree_hits() == 0);
        VERIDECK_CHECK(low_ai.subtree_reused_visits() == 0);
    }

    // 2. High-budget (>=60 iters) activates trunk-pruned (old_v >= 2) mean-preserving half-decay reuse
    ISMCTSConfig cfg;
    cfg.iterations = 64;
    cfg.max_rollout_steps = 12;
    cfg.reuse_subtree = true;
    cfg.use_rave = true;
    ISMCTSAgent ai(cfg);
    GameState st = eng.init_match(deck, deck, 30201ULL);
    st.players[0].mana = st.players[0].max_mana = 6;
    Rng rng(30202ULL);
    uint32_t steps = 0;
    while (!st.game_over && steps < 40) {
        Action a = ai.choose_action(eng, st, rng);
        eng.apply_action(st, a);
        steps++;
    }
    VERIDECK_CHECK(ai.total_searches() > 0);
    VERIDECK_CHECK(ai.subtree_hits() > 0);
    VERIDECK_CHECK(ai.subtree_reused_visits() > 0);
    ai.reset_tree();
    uint64_t hits_after_reset = ai.subtree_hits();
    GameState st2 = eng.init_match(deck, deck, 30203ULL);
    st2.players[0].mana = st2.players[0].max_mana = 5;
    (void)ai.choose_action(eng, st2, rng);
    VERIDECK_CHECK(ai.subtree_hits() == hits_after_reset);
    std::cout << "[PASS] test_v302_mean_preserving_half_decay_and_reset\n";
}

void test_v31_cache_ruleset_fingerprint_isolation() {
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    CardDatabase core_db = DslParser::parse_file(root + "/rules/core_duel.card");
    CardDatabase combo_db = DslParser::parse_file(root + "/rules/spell_combo.card");
    VERIDECK_CHECK(database_fingerprint(core_db) != database_fingerprint(combo_db));

    PatchVerifyConfig cfg;
    cfg.games = 20;
    cfg.skill_games = 12;
    cfg.ismcts_iters = 12;
    cfg.deck_size = 20;
    cfg.ablation_pairs = 8;
    cfg.psro_rounds = 1;
    cfg.run_red_team = false;

    SnapshotMetrics snap;
    snap.first_player_wr = 0.52;
    snap.skill_wr = 0.90;
    snap.norm_entropy = 0.75;
    snap.red_team_status = "SKIPPED";
    snap.card_ablation.resize(core_db.cards.size());

    const std::string cpath = "verideck_test_v31_cache_iso.json";
    save_snapshot_cache_file(cpath, snap, core_db, 31001ULL, cfg);

    SnapshotMetrics loaded;
    // 1. Identical ruleset MUST hit
    VERIDECK_CHECK(load_snapshot_cache_file(cpath, loaded, core_db, 31001ULL, cfg));
    // 2. Different ruleset file (spell_combo.card) MUST miss (prevents cross-ruleset cache poisoning)
    VERIDECK_CHECK(!load_snapshot_cache_file(cpath, loaded, combo_db, 31001ULL, cfg));
    // 3. Single card stat edit in same ruleset MUST miss
    CardDatabase stat_mod = core_db;
    stat_mod.cards[0].hp += 1;
    VERIDECK_CHECK(!load_snapshot_cache_file(cpath, loaded, stat_mod, 31001ULL, cfg));
    // 4. Single global rule edit MUST miss
    CardDatabase rule_mod = core_db;
    rule_mod.rules.hero_hp += 1;
    VERIDECK_CHECK(!load_snapshot_cache_file(cpath, loaded, rule_mod, 31001ULL, cfg));
    std::remove(cpath.c_str());

    std::cout << "[PASS] test_v31_cache_ruleset_fingerprint_isolation\n";
}

void test_v31_red_team_witness_replay_and_custom_loss_weights() {
    // 1. Custom loss_weights parsing & validation
    PatchSpec ps = parse_patch_json_string(R"({
        "cards": [],
        "rules": {},
        "loss_weights": {
            "first_player_dev": 3.0,
            "exploitability": 4.0,
            "entropy_deficit": 0.2,
            "target_skill_wr": 0.90
        }
    })");
    VERIDECK_CHECK(std::abs(ps.loss_weights.first_player_dev - 3.0) < 1e-9);
    VERIDECK_CHECK(std::abs(ps.loss_weights.exploitability - 4.0) < 1e-9);
    VERIDECK_CHECK(std::abs(ps.loss_weights.entropy_deficit - 0.2) < 1e-9);
    VERIDECK_CHECK(std::abs(ps.loss_weights.target_skill_wr - 0.90) < 1e-9);

    SnapshotMetrics m;
    m.first_player_wr = 0.60; // dev = 0.10
    m.exploitability = 0.05;
    m.norm_entropy = 0.50;    // deficit = 0.50
    m.skill_wr = 0.80;        // gap = 0.10 vs 0.90
    m.fast_otk_rate = 0.0;
    m.max_abs_card_delta = 0.0;
    double l_custom = compute_balance_loss(m, ps.loss_weights);
    // 3.0*0.10 + 4.0*0.05 + 0.2*0.50 + 1.5*0.10 = 0.30 + 0.20 + 0.10 + 0.15 = 0.75
    VERIDECK_CHECK(std::abs(l_custom - 0.75) < 1e-9);

    bool rejected_neg = false;
    try {
        (void)parse_patch_json_string(R"({ "loss_weights": { "exploitability": -1.0 } })");
    } catch (...) {
        rejected_neg = true;
    }
    VERIDECK_CHECK(rejected_neg);

    bool rejected_unknown = false;
    try {
        (void)parse_patch_json_string(R"({ "loss_weights": { "bogus_weight": 1.0 } })");
    } catch (...) {
        rejected_unknown = true;
    }
    VERIDECK_CHECK(rejected_unknown);

    // 2. Red-Team PSRO produces a non-empty reproducible witness replay & search budget metadata
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    CardDatabase db = DslParser::parse_file(root + "/rules/core_duel.card");
    GameEngine eng(db);
    EvolutionConfig ecfg;
    ecfg.population_size = 8;
    ecfg.generations = 4;
    ecfg.deck_size = 20;
    ecfg.top_decks_for_matrix = 4;
    ecfg.matrix_games_per_pair = 8;
    ecfg.matrix_ismcts_iters = 16;
    ecfg.mcts_eval_interval = 4;
    ecfg.num_threads = 2;
    EvolutionResult evo = run_deck_evolution(eng, ecfg, 31011ULL);

    RedTeamConfig rcfg;
    rcfg.psro_rounds = 1;
    rcfg.red_pop_size = 8;
    rcfg.red_generations = 3;
    rcfg.search_games_per_deck = 6;
    rcfg.stage1_mcts_rerank_iters = 10;
    rcfg.top_candidates_to_verify = 2;
    rcfg.stage2a_val_pairs = 4;
    rcfg.holdout_pairs = 6;
    rcfg.holdout_ismcts_iters = 16;
    rcfg.num_threads = 2;
    RedTeamPsroResult rt = run_red_team_psro(eng, evo, rcfg, 31012ULL);
    VERIDECK_CHECK(!rt.rounds.empty());
    const auto& r0 = rt.rounds.front();
    VERIDECK_CHECK(r0.witness_seed != 0);
    VERIDECK_CHECK(r0.witness_turns > 0);
    VERIDECK_CHECK(!r0.witness_replay_log.empty());
    VERIDECK_CHECK(r0.witness_meta_deck.size() == 20);
    VERIDECK_CHECK(r0.red_pop_size == 8 && r0.red_generations == 3 && r0.holdout_ismcts_iters == 16);

    std::cout << "[PASS] test_v31_red_team_witness_replay_and_custom_loss_weights (witness_events="
              << r0.witness_replay_log.size() << ")\n";
}

void test_v31_regression_gate_catches_planted_bugs() {
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    CardDatabase loop_db = DslParser::parse_file(root + "/benchmarks/regression_cases/loop_base.card");
    PatchVerifyConfig cfg;
    cfg.games = 20;
    cfg.skill_games = 12;
    cfg.ismcts_iters = 16;
    cfg.deck_size = 20;
    cfg.ablation_pairs = 8;
    cfg.psro_rounds = 1;
    cfg.num_threads = 2;
    cfg.run_red_team = false;

    PatchSpec noop = parse_patch_json_string(R"({ "cards": [], "rules": {} })");
    PatchVerifyResult r_clean = run_patch_verification(loop_db, noop, cfg, 31020ULL);
    VERIDECK_CHECK(r_clean.gate_passed);
    VERIDECK_CHECK(std::abs(r_clean.patched_loss - r_clean.base_loss) < 1e-9);

    PatchSpec loop_bug = parse_patch_json_string(R"({ "cards": [{ "name": "Echo Phoenix", "cost": 1 }], "rules": {} })");
    PatchVerifyResult r_loop = run_patch_verification(loop_db, loop_bug, cfg, 31020ULL);
    VERIDECK_CHECK(!r_loop.gate_passed);
    VERIDECK_CHECK(r_loop.patched.infinite_loops > 0);

    std::cout << "[PASS] test_v31_regression_gate_catches_planted_bugs (loops=" << r_loop.patched.infinite_loops << ")\n";
}

void test_v32_uint64_seed_cache_cross_version_and_shrunk_loss() {
#ifdef VERIDECK_SOURCE_DIR
    const std::string root = std::string(VERIDECK_SOURCE_DIR);
#else
    const std::string root = ".";
#endif
    CardDatabase db = DslParser::parse_file(root + "/rules/core_duel.card");

    // 1. P0 regression test: 64-bit seed & witness_seed > INT64_MAX (> 2^53) lossless round-trip
    constexpr uint64_t kHighSeed = 16329668893983629928ULL;
    constexpr uint64_t kHighWitness = 18446744073709551599ULL;
    PatchVerifyConfig cfg;
    cfg.games = 20;
    cfg.skill_games = 12;
    cfg.ismcts_iters = 20;
    cfg.deck_size = 20;
    cfg.ablation_pairs = 8;
    cfg.psro_rounds = 1;
    cfg.run_red_team = true;
    cfg.meta_solver = "mwu";

    SnapshotMetrics snap;
    snap.first_player_wr = 0.51;
    snap.skill_wr = 0.90;
    snap.norm_entropy = 0.85;
    snap.exploitability = 0.04;
    snap.br_holdout_wr = 0.54;
    snap.br_ci_low = 0.48;
    snap.red_team_holdout_games = 48;
    snap.red_team_status = "CONVERGED";
    snap.witness_seed = kHighWitness;
    snap.meta_decks = {{0, 1, 2, 3}, {4, 5, 6, 7}};
    snap.meta_weights = {0.6, 0.4};
    snap.card_ablation.resize(db.cards.size());
    for (auto& ab : snap.card_ablation) {
        ab.delta = 0.06;
        ab.paired_se = 0.05; // |0.06| - 1.5 * 0.05 = 0 -> shrunk to 0
        ab.pairs = 16;
    }
    snap.max_abs_card_delta = 0.06;

    const std::string cache_path = "test_v32_u64_cache_tmp.json";
    save_snapshot_cache_file(cache_path, snap, db, kHighSeed, cfg);
    SnapshotMetrics loaded;
    VERIDECK_CHECK(load_snapshot_cache_file(cache_path, loaded, db, kHighSeed, cfg));
    VERIDECK_CHECK(loaded.witness_seed == kHighWitness);
    VERIDECK_CHECK(loaded.meta_decks.size() == 2 && loaded.meta_weights.size() == 2);
    VERIDECK_CHECK(!load_snapshot_cache_file(cache_path, loaded, db, kHighSeed + 1ULL, cfg));
    std::remove(cache_path.c_str());

    // 2. P1-2 test: Confidence-shrunk balance loss filters small-sample noise
    BalanceLossWeights w;
    double shrunk_loss = compute_balance_loss(snap, w);
    SnapshotMetrics synth = snap;
    synth.red_team_holdout_games = 0;
    synth.card_ablation.clear();
    double raw_loss = compute_balance_loss(synth, w);
    VERIDECK_CHECK(shrunk_loss < raw_loss - 0.05);

    // 3. P1-1 test: max_cross_version_exploit threshold parsing
    PatchSpec pspec = parse_patch_json_string(R"({ "cards": [], "rules": {}, "thresholds": { "max_cross_version_exploit": 0.15 } })");
    VERIDECK_CHECK(std::abs(pspec.thresholds.max_cross_version_exploit - 0.15) < 1e-9);

    std::cout << "[PASS] test_v32_uint64_seed_cache_cross_version_and_shrunk_loss (shrunk="
              << shrunk_loss << " < raw=" << raw_loss << ")\n";
}

void test_v33_entropy_collapse_and_cross_version_fields() {
    PatchSpec pspec = parse_patch_json_string(R"({
        "cards": [],
        "rules": {},
        "thresholds": {
            "max_cross_version_exploit": 0.14,
            "min_entropy_drop": 0.22
        }
    })");
    VERIDECK_CHECK(std::abs(pspec.thresholds.max_cross_version_exploit - 0.14) < 1e-9);
    VERIDECK_CHECK(std::abs(pspec.thresholds.min_entropy_drop - 0.22) < 1e-9);

    // 1. Default initialization of causal cross-version telemetry fields
    PatchVerifyResult res;
    VERIDECK_CHECK(std::abs(res.cross_version_base_wr - 0.5) < 1e-9);
    VERIDECK_CHECK(std::abs(res.cross_version_causal_delta) < 1e-9);
    VERIDECK_CHECK(std::abs(res.cross_version_diff_z) < 1e-9);

    auto make_healthy = []() {
        PatchVerifyResult r;
        r.baseline.first_player_wr = 0.50;
        r.patched.first_player_wr = 0.51;
        r.baseline.skill_wr = 0.90;
        r.patched.skill_wr = 0.90;
        r.baseline.norm_entropy = 0.90;
        r.patched.norm_entropy = 0.85;
        return r;
    };
    PatchThresholds th; // default: min_entropy_drop=0.35, max_cross_version_exploit=0.12

    // 2. Entropy collapse TP: drop 0.60 > 0.35 AND patched norm_entropy 0.30 < 0.35 -> FAIL
    {
        PatchVerifyResult r = make_healthy();
        r.patched.norm_entropy = 0.30;
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(!r.gate_passed);
        bool found = false;
        for (const auto& msg : r.gate_reasons) {
            if (msg.find("Meta diversity collapsed significantly") != std::string::npos) found = true;
        }
        VERIDECK_CHECK(found);
    }

    // 3. Entropy collapse FP guard: drop 0.40 > 0.35 BUT patched norm_entropy 0.50 >= 0.35 -> PASS
    {
        PatchVerifyResult r = make_healthy();
        r.patched.norm_entropy = 0.50;
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(r.gate_passed);
        VERIDECK_CHECK(r.gate_reasons.empty());
    }

    // 4. Cross-Version Meta Break TP: high WR + high causal_delta + z >= 2.0 -> FAIL
    {
        PatchVerifyResult r = make_healthy();
        r.cross_version_games = 48;
        r.cross_version_br_wr = 0.75;
        r.cross_version_base_wr = 0.48;
        r.cross_version_causal_delta = 0.27;
        r.cross_version_diff_z = 3.20;
        r.cross_version_ci_low = 0.60;
        r.cross_version_exploit = 0.25;
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(!r.gate_passed);
        bool found = false;
        for (const auto& msg : r.gate_reasons) {
            if (msg.find("Cross-Version Meta Break detected") != std::string::npos) found = true;
        }
        VERIDECK_CHECK(found);
    }

    // 5. Cross-Version Counterfactual FP guard: high WR on weak baseline (small causal_delta) -> PASS
    {
        PatchVerifyResult r = make_healthy();
        r.cross_version_games = 48;
        r.cross_version_br_wr = 0.75;
        r.cross_version_base_wr = 0.71;
        r.cross_version_causal_delta = 0.04;
        r.cross_version_diff_z = 0.90;
        r.cross_version_ci_low = 0.60;
        r.cross_version_exploit = 0.25;
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(r.gate_passed);
        VERIDECK_CHECK(r.gate_reasons.empty());
    }

    std::cout << "[PASS] test_v33_entropy_collapse_and_cross_version_fields (parse + 4 behavioral gate cases)\n";
}

void test_v34_james_stein_bt_shrinkage() {
    using namespace verideck::core;
    // 1. Small-sample low-signal field (6 entities, 1 game per directed pair, noisy near-50/50)
    const std::size_t n = 6;
    std::vector<std::vector<uint32_t>> g_small(n, std::vector<uint32_t>(n, 1));
    for (std::size_t i = 0; i < n; ++i) g_small[i][i] = 0;
    std::vector<double> noisy_pi = {1.35, 1.15, 1.05, 0.95, 0.88, 0.74};
    auto js_small = shrink_bt_ratings_james_stein(noisy_pi, g_small, 1.15, 1.5);
    VERIDECK_CHECK(js_small.pi.size() == n);
    VERIDECK_CHECK(js_small.mean_shrink_factor < 0.35);
    VERIDECK_CHECK(std::abs(js_small.rating[0] - 0.5) < std::abs((noisy_pi[0] / (noisy_pi[0] + 1.0)) - 0.5));

    // 2. Large-sample high-signal field (100 games per directed pair, clear skill spread)
    std::vector<std::vector<uint32_t>> g_large(n, std::vector<uint32_t>(n, 100));
    for (std::size_t i = 0; i < n; ++i) g_large[i][i] = 0;
    std::vector<double> strong_pi = {4.0, 2.5, 1.4, 0.8, 0.45, 0.25};
    auto js_large = shrink_bt_ratings_james_stein(strong_pi, g_large, 1.15, 1.5);
    VERIDECK_CHECK(js_large.mean_shrink_factor > 0.95);
    for (std::size_t i = 0; i + 1 < n; ++i) {
        VERIDECK_CHECK(js_large.rating[i] > js_large.rating[i + 1]);
    }
    std::cout << "[PASS] test_v34_james_stein_bt_shrinkage (small-sample shrink=" << js_small.mean_shrink_factor
              << ", large-sample preserve=" << js_large.mean_shrink_factor << ")\n";
}

void test_v36_cross_version_twin_witness_and_non_mirror() {
    const std::string base_path = std::string(VERIDECK_SOURCE_DIR) + "/rules/core_duel.card";
    CardDatabase db = DslParser::parse_file(base_path);
    PatchSpec broken = parse_patch_json_string(R"({
        "cards": [{"name": "Iron Squire", "cost": 1, "atk": 6, "hp": 6}],
        "rules": {}
    })");
    PatchVerifyConfig cfg;
    cfg.games = 20;
    cfg.skill_games = 16;
    cfg.ismcts_iters = 20;
    cfg.deck_size = 20;
    cfg.ablation_pairs = 12;
    cfg.psro_rounds = 1;
    cfg.num_threads = 2;
    cfg.run_red_team = true;

    PatchVerifyResult pv = run_patch_verification(db, broken, cfg, 36001ULL);
    VERIDECK_CHECK(!pv.gate_passed);
    VERIDECK_CHECK(pv.cross_version_games == 48);
    VERIDECK_CHECK(pv.cross_version_witness.seed != 0);
    VERIDECK_CHECK(!pv.cross_version_witness.br_deck.empty());
    VERIDECK_CHECK(!pv.cross_version_witness.meta_deck.empty());
    VERIDECK_CHECK(!pv.cross_version_witness.base_replay_log.empty());
    VERIDECK_CHECK(!pv.cross_version_witness.patched_replay_log.empty());
    // When multiple distinct baseline meta decks exist, non-mirror conditioning guarantees br_deck != meta_deck
    bool has_distinct_base = false;
    for (const auto& d : pv.baseline.meta_decks) {
        if (d != pv.cross_version_witness.br_deck) { has_distinct_base = true; break; }
    }
    if (has_distinct_base) {
        VERIDECK_CHECK(pv.cross_version_witness.br_deck != pv.cross_version_witness.meta_deck);
    }
    std::cout << "[PASS] test_v36_cross_version_twin_witness_and_non_mirror (seed="
              << pv.cross_version_witness.seed
              << ", flip=" << (pv.cross_version_witness.causal_flip ? "YES" : "NO")
              << ", base_log=" << pv.cross_version_witness.base_replay_log.size()
              << ", pat_log=" << pv.cross_version_witness.patched_replay_log.size() << ")\n";
}

void test_v51_cross_version_power_aware_topup() {
    // 1. Threshold parsing for the Direction E power-aware top-up fields
    PatchSpec parsed = parse_patch_json_string(R"({
        "cards": [],
        "rules": {},
        "thresholds": {
            "cross_version_ci_threshold": 0.58,
            "cross_version_topup_ci_floor": 0.40,
            "cross_version_topup_target_pairs": 80
        }
    })");
    VERIDECK_CHECK(std::abs(parsed.thresholds.cross_version_ci_threshold - 0.58) < 1e-9);
    VERIDECK_CHECK(std::abs(parsed.thresholds.cross_version_topup_ci_floor - 0.40) < 1e-9);
    VERIDECK_CHECK(parsed.thresholds.cross_version_topup_target_pairs == 80);
    VERIDECK_CHECK(parsed.thresholds.enable_cross_version_topup);
    {
        auto must_throw = [](const char* json) {
            try {
                (void)parse_patch_json_string(json);
                return false;
            } catch (const std::exception&) {
                return true;
            }
        };
        VERIDECK_CHECK(must_throw(R"({"cards":[],"rules":{},"thresholds":{"cross_version_topup_target_pairs":0}})"));
        VERIDECK_CHECK(must_throw(R"({"cards":[],"rules":{},"thresholds":{"cross_version_topup_target_pairs":-4}})"));
        VERIDECK_CHECK(must_throw(R"({"cards":[],"rules":{},"thresholds":{"cross_version_topup_target_pairs":1025}})"));
        VERIDECK_CHECK(must_throw(R"({"cards":[],"rules":{},"thresholds":{"cross_version_topup_target_pairs":96.5}})"));
        VERIDECK_CHECK(must_throw(R"({"cards":[],"rules":{},"thresholds":{"cross_version_topup_ci_floor":0.60}})"));
        VERIDECK_CHECK(must_throw(R"({"cards":[],"rules":{},"thresholds":{"cross_version_ci_threshold":1.5}})"));
        VERIDECK_CHECK(must_throw(R"({"cards":[],"rules":{},"thresholds":{"enable_cross_version_topup":"yes"}})"));
    }
    {
        PatchSpec parsed_off = parse_patch_json_string(R"({
            "cards": [], "rules": {},
            "thresholds": {"enable_cross_version_topup": false, "cross_version_topup_target_pairs": 1024}
        })");
        VERIDECK_CHECK(!parsed_off.thresholds.enable_cross_version_topup);
        VERIDECK_CHECK(parsed_off.thresholds.cross_version_topup_target_pairs == 1024u);
    }

    // 2. Default initialization of new audit fields
    PatchVerifyResult fresh;
    VERIDECK_CHECK(!fresh.cross_version_topup_triggered);
    VERIDECK_CHECK(fresh.cross_version_initial_pairs == 0);
    VERIDECK_CHECK(fresh.cross_version_topup_added_pairs == 0);
    VERIDECK_CHECK(fresh.cross_version_final_pairs == 0);

    auto make_healthy = []() {
        PatchVerifyResult r;
        r.baseline.first_player_wr = 0.50;
        r.patched.first_player_wr = 0.51;
        r.baseline.skill_wr = 0.90;
        r.patched.skill_wr = 0.90;
        r.baseline.norm_entropy = 0.90;
        r.patched.norm_entropy = 0.85;
        return r;
    };
    PatchThresholds th;

    // 3. TP after top-up: pooled 96 pairs, ci_low 0.56 > 0.54, exploit 0.16 > 0.12 -> FAIL with top-up note
    {
        PatchVerifyResult r = make_healthy();
        r.cross_version_games = 192;
        r.cross_version_br_wr = 0.66;
        r.cross_version_base_wr = 0.35;
        r.cross_version_causal_delta = 0.31;
        r.cross_version_diff_z = 7.90;
        r.cross_version_ci_low = 0.56;
        r.cross_version_exploit = 0.16;
        r.cross_version_topup_triggered = true;
        r.cross_version_initial_pairs = 24;
        r.cross_version_final_pairs = 96;
        r.cross_version_initial_ci_low = 0.478;
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(!r.gate_passed);
        bool found = false;
        for (const auto& msg : r.gate_reasons) {
            if (msg.find("Cross-Version Meta Break detected") != std::string::npos &&
                msg.find("24->96") != std::string::npos &&
                msg.find("power-aware top-up") != std::string::npos) found = true;
        }
        VERIDECK_CHECK(found);
    }

    // 4. FP guard: same causal/exploit signal but pooled ci_low 0.53 (still in ambiguous band, NOT > 0.54) -> PASS
    {
        PatchVerifyResult r = make_healthy();
        r.cross_version_games = 192;
        r.cross_version_br_wr = 0.66;
        r.cross_version_base_wr = 0.35;
        r.cross_version_causal_delta = 0.31;
        r.cross_version_diff_z = 7.90;
        r.cross_version_ci_low = 0.53;
        r.cross_version_exploit = 0.16;
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(r.gate_passed);
        VERIDECK_CHECK(r.gate_reasons.empty());
    }

    // 5. FP guard: ci_low > 0.54 but pooled exploit <= 0.12 (WR 0.60) -> PASS (exploit threshold untouched)
    {
        PatchVerifyResult r = make_healthy();
        r.cross_version_games = 192;
        r.cross_version_br_wr = 0.60;
        r.cross_version_base_wr = 0.35;
        r.cross_version_causal_delta = 0.25;
        r.cross_version_diff_z = 5.50;
        r.cross_version_ci_low = 0.70;
        r.cross_version_exploit = 0.10;
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(r.gate_passed);
        VERIDECK_CHECK(r.gate_reasons.empty());
    }

    // 6. Real C++ integration: force the ambiguous band deterministically on a planted broken patch
    //    (ci_threshold=0.99, floor=0.0, target=32) so the top-up path executes and pools 24+8 pairs.
    const std::string base_path = std::string(VERIDECK_SOURCE_DIR) + "/rules/core_duel.card";
    CardDatabase db = DslParser::parse_file(base_path);
    PatchSpec broken = parse_patch_json_string(R"({
        "cards": [{"name": "Iron Squire", "cost": 1, "atk": 6, "hp": 6}],
        "rules": {},
        "thresholds": {
            "cross_version_ci_threshold": 0.99,
            "cross_version_topup_ci_floor": 0.0,
            "cross_version_topup_target_pairs": 32
        }
    })");
    PatchVerifyConfig cfg;
    cfg.games = 20;
    cfg.skill_games = 16;
    cfg.ismcts_iters = 20;
    cfg.deck_size = 20;
    cfg.ablation_pairs = 12;
    cfg.psro_rounds = 1;
    cfg.num_threads = 2;
    cfg.run_red_team = true;

    PatchVerifyResult on = run_patch_verification(db, broken, cfg, 36001ULL);
    VERIDECK_CHECK(on.cross_version_initial_pairs == 24);
    VERIDECK_CHECK(on.cross_version_initial_games == 48);
    VERIDECK_CHECK(on.cross_version_topup_triggered);
    VERIDECK_CHECK(on.cross_version_topup_added_pairs == 8);
    VERIDECK_CHECK(on.cross_version_final_pairs == 32);
    VERIDECK_CHECK(on.cross_version_games == 64);
    VERIDECK_CHECK(on.cross_version_initial_br_wr > 0.62);
    VERIDECK_CHECK(on.cross_version_initial_causal_delta > 0.08);
    VERIDECK_CHECK(on.cross_version_initial_diff_z >= 2.0);
    VERIDECK_CHECK(on.cross_version_initial_exploit > 0.12);

    PatchSpec broken_off = broken;
    broken_off.thresholds.enable_cross_version_topup = false;
    PatchVerifyResult off = run_patch_verification(db, broken_off, cfg, 36001ULL);
    VERIDECK_CHECK(!off.cross_version_topup_triggered);
    VERIDECK_CHECK(off.cross_version_topup_added_pairs == 0);
    VERIDECK_CHECK(off.cross_version_final_pairs == 24);
    VERIDECK_CHECK(off.cross_version_games == 48);
    // Initial batch identical with/without top-up; with top-up disabled, final == initial.
    VERIDECK_CHECK(std::abs(off.cross_version_br_wr - on.cross_version_initial_br_wr) < 1e-9);
    VERIDECK_CHECK(std::abs(off.cross_version_ci_low - on.cross_version_initial_ci_low) < 1e-9);
    VERIDECK_CHECK(std::abs(off.cross_version_br_wr - off.cross_version_initial_br_wr) < 1e-9);
    VERIDECK_CHECK(std::abs(off.cross_version_diff_z - off.cross_version_initial_diff_z) < 1e-9);

    std::cout << "[PASS] test_v51_cross_version_power_aware_topup (topup 24->32 pairs; initial wr="
              << on.cross_version_initial_br_wr << " ci_lo=" << on.cross_version_initial_ci_low
              << ", pooled wr=" << on.cross_version_br_wr << " ci_lo=" << on.cross_version_ci_low
              << ", games=" << on.cross_version_games << ")\n";
}

// v6.0.0: paired-CRN summary parity. The fixed arrays and expected numbers are
// mirrored in python/test_holdout_parity.py; both engines must agree on the
// same inputs (ddof=1 SE, 1.96*se_pat CI lower bound, z sentinel).
void test_v60_paired_crn_summary_parity() {
    // Array A: n=4, pat=[1,1,0,0], base=[0.5]*4 -> diff=[0.5,0.5,-0.5,-0.5]
    const std::vector<double> patA = {1.0, 1.0, 0.0, 0.0};
    const std::vector<double> diffA = {0.5, 0.5, -0.5, -0.5};
    auto [mA, ciA, dA, zA] = summarize_paired_crn(patA, diffA);
    VERIDECK_CHECK(std::abs(mA - 0.5) < 1e-12);
    VERIDECK_CHECK(std::abs(ciA - 0.0) < 1e-12);
    VERIDECK_CHECK(std::abs(dA - 0.0) < 1e-12);
    VERIDECK_CHECK(std::abs(zA - 0.0) < 1e-12);

    // Array B: n=24, 18x1.0 + 6x0.0, base 18x0.70 + 6x0.30
    std::vector<double> patB(18, 1.0);
    patB.insert(patB.end(), 6, 0.0);
    std::vector<double> baseB(18, 0.70);
    baseB.insert(baseB.end(), 6, 0.30);
    std::vector<double> diffB(24, 0.0);
    for (size_t i = 0; i < 24; ++i) diffB[i] = patB[i] - baseB[i];
    auto [mB, ciB, dB, zB] = summarize_paired_crn(patB, diffB);
    VERIDECK_CHECK(std::abs(mB - 0.75) < 1e-12);
    VERIDECK_CHECK(std::abs(ciB - 0.5730327959639192) < 1e-9);
    VERIDECK_CHECK(std::abs(dB - 0.15) < 1e-12);
    VERIDECK_CHECK(std::abs(zB - 2.768874620972692) < 1e-9);
    std::cout << "[PASS] test_v60_paired_crn_summary_parity (n=4 and n=24 reference arrays match Python bridge)\n";
}

// v6.0.0: cross-version final-verdict boundary flips.
// Strict: ci_low > 0.54, exploit > 0.12, causal_delta > 0.08; non-strict: z >= 2.0.
void test_v60_cross_version_boundary_flips() {
    auto healthy = []() {
        PatchVerifyResult r;
        r.baseline.first_player_wr = 0.50;
        r.patched.first_player_wr = 0.51;
        r.baseline.skill_wr = 0.90;
        r.patched.skill_wr = 0.90;
        r.baseline.norm_entropy = 0.90;
        r.patched.norm_entropy = 0.85;
        r.cross_version_games = 48;
        return r;
    };
    PatchThresholds th;
    auto set = [](PatchVerifyResult& r, double ci, double exploit, double delta, double z) {
        r.cross_version_ci_low = ci;
        r.cross_version_exploit = exploit;
        r.cross_version_causal_delta = delta;
        r.cross_version_diff_z = z;
    };

    // Interior satisfying -> break detected (gate FAIL).
    {
        auto r = healthy();
        set(r, 0.60, 0.16, 0.20, 3.0);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(!r.gate_passed);
    }
    // ci_low == 0.54 -> PASS (strict >); ci_low == 0.54 + 1e-9 -> FAIL.
    {
        auto r = healthy();
        set(r, 0.54, 0.16, 0.20, 3.0);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(r.gate_passed);
    }
    {
        auto r = healthy();
        set(r, 0.54 + 1e-9, 0.16, 0.20, 3.0);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(!r.gate_passed);
    }
    // exploit == 0.12 -> PASS; exploit == 0.12 + 1e-9 -> FAIL.
    {
        auto r = healthy();
        set(r, 0.60, 0.12, 0.20, 3.0);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(r.gate_passed);
    }
    {
        auto r = healthy();
        set(r, 0.60, 0.12 + 1e-9, 0.20, 3.0);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(!r.gate_passed);
    }
    // causal_delta == 0.08 -> PASS; causal_delta == 0.08 + 1e-9 -> FAIL.
    {
        auto r = healthy();
        set(r, 0.60, 0.16, 0.08, 3.0);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(r.gate_passed);
    }
    {
        auto r = healthy();
        set(r, 0.60, 0.16, 0.08 + 1e-9, 3.0);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(!r.gate_passed);
    }
    // z == 2.0 -> FAIL (>= non-strict, others satisfied); z == 2.0 - 1e-9 -> PASS.
    {
        auto r = healthy();
        set(r, 0.60, 0.16, 0.20, 2.0);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(!r.gate_passed);
    }
    {
        auto r = healthy();
        set(r, 0.60, 0.16, 0.20, 2.0 - 1e-9);
        evaluate_snapshot_gates(r, th, true);
        VERIDECK_CHECK(r.gate_passed);
    }
    std::cout << "[PASS] test_v60_cross_version_boundary_flips (0.54/0.12/0.08 strict, z>=2.0 non-strict)\n";
}

} // namespace

int main(int argc, char** argv) {
    std::string suite = "all";
    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--suite" && i + 1 < argc) {
            suite = argv[++i];
        } else if (arg.rfind("--suite=", 0) == 0) {
            suite = arg.substr(8);
        } else if (arg == "--list-suites") {
            std::cout << "all dsl core mcts evolution patch cache stats_capi\n";
            return 0;
        } else {
            std::cerr << "Unknown argument: " << arg << "\n";
            return 2;
        }
    }

    int ran = 0;
    auto run_group = [&](const std::string& name, auto&& fn) {
        if (suite == "all" || suite == name) {
            fn();
            ++ran;
        }
    };

    run_group("dsl", []() {
        test_dsl_conditions_and_validation();
        test_targeted_spell_and_condition_branch();
        test_compound_conditions_and_or();
        test_faction_deck_constraints();
        test_v25_continuous_aura_and_reactive_secrets();
        test_v251_aura_destroy_deathtouch_and_secret_determinize();
        test_v301_aura_pending_destroy_in_combat_and_secret_lethal_guard();
    });

    run_group("core", []() {
        test_keywords_taunt_rush_charge_lifesteal();
        test_infinite_loop_guard();
        test_exclude_self_aoe_and_buff();
        test_mid_program_death_and_max_turns();
        test_zero_atk_buff_and_negative_buff_clamp();
        test_end_turn_mana_clear_and_coin_discipline();
        test_alternating_turns_and_initiative();
        test_discard_for_mana_and_discard_op();
        test_v13_combat_keywords_and_freeze();
        test_v13_spell_mana_evolve_and_hero_power();
        test_v20_gomoku_rules_renju_and_swap();
        test_v21_gomoku_swap1_guard_jump3_and_double4();
        test_v26_small_vector_and_zero_alloc_actions();
    });

    run_group("mcts", []() {
        test_alternating_heuristic_2ply_and_pass_mana_clear();
        test_v14_rule_normalized_heuristic_and_phase_exact_ramp();
        test_determinism_and_ismcts();
        test_v21_ccg_adapter_and_perfect_info_gate();
        test_v22_belief_determinization_and_tactical_rollout();
        test_v22_rave_grave_and_ccg_gomoku_concepts();
        test_v25_heuristic_features_and_weights_loader();
        test_v26_ismcts_same_turn_subtree_reuse_and_isolation();
        test_v30_ismcts_ablation_toggles();
        test_v302_mean_preserving_half_decay_and_reset();
    });

    run_group("evolution", []() {
        test_evolution_small_pool_and_crn();
        test_small_faction_equal_length_and_ablation();
        test_v14_mwu_nash_and_diversity_periodic_evolution();
        test_v14_dual_track_meta_ablation_and_na();
        test_v14_dual_pipeline_sweeps_and_paired_se();
        test_v20_gomoku_rule_sweep_pipeline();
        test_v23_map_elites_and_red_team_psro_hidden_combo();
        test_v231_qd_feedback_stage2_split_and_psro_semantics();
    });

    run_group("patch", []() {
        test_v24_patch_parser_and_apply_validation();
        test_v24_verify_patch_crn_regression_gate();
        test_v31_red_team_witness_replay_and_custom_loss_weights();
        test_v31_regression_gate_catches_planted_bugs();
        test_v33_entropy_collapse_and_cross_version_fields();
        test_v36_cross_version_twin_witness_and_non_mirror();
        test_v51_cross_version_power_aware_topup();
        test_v60_paired_crn_summary_parity();
        test_v60_cross_version_boundary_flips();
    });

    run_group("cache", []() {
        test_v241_patch_strict_validation_unicode_and_cache();
        test_v31_cache_ruleset_fingerprint_isolation();
        test_v32_uint64_seed_cache_cross_version_and_shrunk_loss();
    });

    run_group("stats_capi", []() {
        test_v20_core_concept_and_generic_solvers();
        test_v21_home_advantage_bt_eb_shrink_and_alpha_rank();
        test_v251_mini_json_weights_and_pipeline_plumbing();
        test_v30_c_api_lifecycle_and_determinism();
        test_v301_c_api_bounds_validation_and_new_rulesets();
        test_v34_james_stein_bt_shrinkage();
    });

    if (ran == 0) {
        std::cerr << "Unknown test suite: " << suite
                  << " (valid: all, dsl, core, mcts, evolution, patch, cache, stats_capi)\n";
        return 2;
    }
    if (suite == "all") {
        std::cout << "All 54 VeriDeck unit test suites passed.\n";
    } else {
        std::cout << "VeriDeck CTest suite '" << suite << "' passed.\n";
    }
    return 0;
}
