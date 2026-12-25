#include "verideck/engine.hpp"
#include "verideck/core/mini_json.hpp"
#include <algorithm>
#include <cmath>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <string>

namespace verideck {

namespace {

inline void apply_minion_buff(MinionInstance& m, int16_t atk_delta, int16_t hp_delta) {
    m.atk = static_cast<int16_t>(std::max<int>(0, static_cast<int>(m.atk) + atk_delta));
    m.hp = static_cast<int16_t>(static_cast<int>(m.hp) + hp_delta);
    m.max_hp = static_cast<int16_t>(std::max<int>(1, static_cast<int>(m.max_hp) + hp_delta));
    if (m.hp > m.max_hp) m.hp = m.max_hp;
}

inline int16_t apply_hero_damage(PlayerState& tp, int16_t dmg) {
    if (dmg <= 0) return 0;
    int16_t rem = dmg;
    if (tp.armor > 0) {
        int16_t absorbed = std::min(tp.armor, rem);
        tp.armor -= absorbed;
        rem -= absorbed;
    }
    if (rem > 0) tp.hero_hp -= rem;
    return dmg;
}

inline int16_t apply_minion_damage(MinionInstance& m, int16_t dmg, bool deathtouch) {
    if (dmg <= 0) return 0;
    if ((m.keywords & Keyword::DivineShield) != 0) {
        m.keywords &= static_cast<uint8_t>(~Keyword::DivineShield);
        return 0;
    }
    m.hp -= dmg;
    if (deathtouch) {
        m.hp = 0;
        m.pending_destroy = true;
    }
    return dmg;
}

inline void bank_spell_mana(PlayerState& ps, const GameRules& rules) {
    if (rules.max_spell_mana > 0 && ps.mana > 0) {
        ps.spell_mana = static_cast<uint8_t>(
            std::min<int>(ps.spell_mana + ps.mana, rules.max_spell_mana));
    }
}

inline uint16_t evolve_unlock_for(uint8_t p, const GameRules& rules) {
    if (p == 1 && rules.second_player_extra_evolve > 0 && rules.evolve_unlock_turn > 1) {
        return static_cast<uint16_t>(rules.evolve_unlock_turn - 1);
    }
    return rules.evolve_unlock_turn;
}

inline bool is_aura_source_active(const CardDatabase& db, const PlayerState& ps, uint8_t idx) {
    if (idx >= ps.board_size || ps.board[idx].pending_destroy) return false;
    if (ps.board[idx].hp > 0) return true;
    // 允许被另一健康光环随从抬至 >0 的光环源继续生效，但不产生递归死循环
    int hp = ps.board[idx].hp;
    for (uint8_t j = 0; j < ps.board_size; ++j) {
        if (j == idx || ps.board[j].pending_destroy || ps.board[j].hp <= 0) continue;
        uint16_t jcid = ps.board[j].card_id;
        if (jcid != TOKEN_CARD_ID && jcid < db.cards.size()) {
            hp += db.cards[jcid].aura_ally_hp;
        }
    }
    return hp > 0;
}

} // namespace

HeuristicWeights load_heuristic_weights_file(const std::string& filepath) {
    std::ifstream ifs(filepath);
    if (!ifs.is_open()) throw std::runtime_error("Cannot open heuristic weights file: " + filepath);
    std::ostringstream oss;
    oss << ifs.rdbuf();

    verideck::core::MiniJsonParser parser(oss.str());
    verideck::core::JsonVal root = parser.parse();
    if (root.type != verideck::core::JsonVal::Type::Object) {
        throw std::runtime_error("Heuristic weights JSON root must be an object");
    }
    auto wit = root.obj.find("weights");
    if (wit == root.obj.end() || wit->second.type != verideck::core::JsonVal::Type::Array) {
        throw std::runtime_error("Heuristic weights JSON missing required array 'weights'");
    }
    if (wit->second.arr.size() != NUM_HEURISTIC_FEATURES) {
        throw std::runtime_error("Expected exactly 12 entries in 'weights' array, got " +
                                 std::to_string(wit->second.arr.size()));
    }
    HeuristicWeights out;
    for (std::size_t i = 0; i < NUM_HEURISTIC_FEATURES; ++i) {
        const auto& elem = wit->second.arr[i];
        if (elem.type != verideck::core::JsonVal::Type::Number || !std::isfinite(elem.num)) {
            throw std::runtime_error("Heuristic weight must be a finite number");
        }
        if (elem.num < 0.0) {
            throw std::runtime_error("Heuristic weight must be non-negative (>= 0.0)");
        }
        out.w[i] = elem.num;
    }
    auto sit = root.obj.find("scale");
    if (sit != root.obj.end()) {
        if (sit->second.type != verideck::core::JsonVal::Type::Number ||
            !std::isfinite(sit->second.num) || sit->second.num <= 0.0) {
            throw std::runtime_error("Heuristic 'scale' must be a finite number > 0");
        }
        out.scale = sit->second.num;
    }
    return out;
}

int16_t GameEngine::effective_minion_atk(const GameState& state, uint8_t side, uint8_t board_idx) const {
    const auto& ps = state.players[side];
    if (board_idx >= ps.board_size) return 0;
    int atk = ps.board[board_idx].atk;
    for (uint8_t i = 0; i < ps.board_size; ++i) {
        if (i == board_idx || !is_aura_source_active(db_, ps, i)) continue;
        uint16_t cid = ps.board[i].card_id;
        if (cid != TOKEN_CARD_ID && cid < db_.cards.size()) {
            atk += db_.cards[cid].aura_ally_atk;
        }
    }
    return static_cast<int16_t>(std::max(0, atk));
}

int16_t GameEngine::effective_minion_hp(const GameState& state, uint8_t side, uint8_t board_idx) const {
    const auto& ps = state.players[side];
    if (board_idx >= ps.board_size) return 0;
    int hp = ps.board[board_idx].hp;
    for (uint8_t i = 0; i < ps.board_size; ++i) {
        if (i == board_idx || !is_aura_source_active(db_, ps, i)) continue;
        uint16_t cid = ps.board[i].card_id;
        if (cid != TOKEN_CARD_ID && cid < db_.cards.size()) {
            hp += db_.cards[cid].aura_ally_hp;
        }
    }
    return static_cast<int16_t>(hp);
}

bool GameEngine::is_minion_alive(const GameState& state, uint8_t side, uint8_t board_idx) const {
    const auto& ps = state.players[side];
    if (board_idx >= ps.board_size) return false;
    if (ps.board[board_idx].pending_destroy) return false;
    return effective_minion_hp(state, side, board_idx) > 0;
}

uint8_t GameEngine::effective_card_cost(const GameState& state, uint8_t side, uint16_t card_id) const {
    if (card_id == TOKEN_CARD_ID || card_id >= db_.cards.size()) return 0;
    const CardDef& def = db_.cards[card_id];
    int cost = def.cost;
    if (def.type == CardType::Spell) {
        const auto& ps = state.players[side];
        for (uint8_t i = 0; i < ps.board_size; ++i) {
            if (!is_aura_source_active(db_, ps, i)) continue;
            uint16_t cid = ps.board[i].card_id;
            if (cid != TOKEN_CARD_ID && cid < db_.cards.size()) {
                cost += db_.cards[cid].aura_spell_cost_delta;
            }
        }
    }
    return static_cast<uint8_t>(std::clamp(cost, 0, 20));
}

GameState GameEngine::init_match(const std::vector<uint16_t>& deck0,
                                 const std::vector<uint16_t>& deck1,
                                 uint64_t seed,
                                 MatchTelemetry* telemetry) const {
    GameState state;
    state.rng.reseed(seed);
    state.current_player = 0;
    state.turn_number = 1;
    state.match_uid = (seed == 0ULL) ? 0x9E3779B97F4A7C15ULL : seed;
    state.action_seq = 0;
    if (telemetry) {
        telemetry->seed = seed;
        telemetry->winner = -1;
        telemetry->total_turns = 0;
        telemetry->infinite_loop = false;
        telemetry->drawn_cards[0].clear();
        telemetry->drawn_cards[1].clear();
        telemetry->played_cards[0].clear();
        telemetry->played_cards[1].clear();
        telemetry->replay_log.clear();
    }
    const auto& rules = db_.rules;
    const std::vector<uint16_t>* decks[2] = {&deck0, &deck1};
    for (uint8_t p = 0; p < 2; ++p) {
        auto& ps = state.players[p];
        ps.hero_hp = rules.hero_hp;
        ps.max_hero_hp = rules.hero_hp;
        ps.armor = 0;
        ps.spell_mana = 0;
        ps.evolve_points = static_cast<uint8_t>(
            rules.evolve_points + ((p == 1) ? rules.second_player_extra_evolve : 0));
        ps.deck_size = static_cast<uint8_t>(std::min(decks[p]->size(), MAX_DECK_SIZE));
        for (uint8_t i = 0; i < ps.deck_size; ++i) ps.deck[i] = (*decks[p])[i];
        state.rng.shuffle(ps.deck.data(), ps.deck_size);
    }
    state.players[1].has_bonus_mana_coin = (rules.second_player_bonus_mana > 0);
    for (uint8_t i = 0; i < rules.starting_hand && !state.game_over; ++i) {
        draw_card(state, 0, telemetry);
        if (!state.game_over) draw_card(state, 1, telemetry);
    }
    for (uint8_t i = 0; i < rules.second_player_extra_draw && !state.game_over; ++i) {
        draw_card(state, 1, telemetry);
    }
    if (!state.game_over) {
        if (rules.turn_mode == TurnMode::Alternating) {
            start_round_alternating(state, telemetry);
        } else {
            start_turn(state, telemetry);
        }
    }
    if (state.game_over && telemetry) {
        telemetry->winner = state.winner;
        telemetry->total_turns = state.turn_number;
        telemetry->infinite_loop = state.infinite_loop_detected;
    }
    return state;
}

void GameEngine::start_turn(GameState& state, MatchTelemetry* telemetry) const {
    state.trigger_depth = 0;
    uint8_t p = state.current_player;
    auto& ps = state.players[p];
    if (ps.max_mana < db_.rules.max_mana) ps.max_mana++;
    ps.mana = ps.max_mana;
    ps.evolved_this_turn = false;
    ps.hero_power_used = false;
    ps.discards_this_turn = 0;
    for (uint8_t i = 0; i < ps.board_size; ++i) {
        ps.board[i].summoned_this_turn = false;
        ps.board[i].can_attack = !ps.board[i].frozen;
    }
    draw_card(state, p, telemetry);
    if (state.game_over) return;

    if (telemetry && telemetry->record_replay) {
        std::ostringstream oss;
        oss << "T" << state.turn_number << " P" << static_cast<int>(p)
            << " start (HP " << state.players[0].hero_hp << " vs "
            << state.players[1].hero_hp << ", Mana " << static_cast<int>(ps.mana) << ")";
        telemetry->replay_log.push_back(oss.str());
    }
    for (uint8_t i = 0; i < ps.board_size && !state.game_over; ++i) {
        if (!is_minion_alive(state, p, i)) continue;
        uint16_t cid = ps.board[i].card_id;
        if (cid != TOKEN_CARD_ID) {
            const auto& prog = db_.get(cid).triggers[static_cast<size_t>(TriggerType::OnTurnStart)];
            if (!prog.empty()) {
                execute_program(state, prog, p, i, cid, TargetSpec::None, TARGET_NONE, telemetry);
            }
        }
    }
    resolve_deaths(state, telemetry);
    check_winner(state);
}

void GameEngine::start_round_alternating(GameState& state, MatchTelemetry* telemetry) const {
    state.trigger_depth = 0;
    state.round_passed = {false, false};
    state.first_pass_claimed = false;
    uint8_t first = state.current_player;
    state.next_round_first_player = first;

    for (uint8_t step = 0; step < 2 && !state.game_over; ++step) {
        uint8_t p = (step == 0) ? first : static_cast<uint8_t>(1 - first);
        auto& ps = state.players[p];
        if (ps.max_mana < db_.rules.max_mana) ps.max_mana++;
        ps.mana = ps.max_mana;
        ps.evolved_this_turn = false;
        ps.hero_power_used = false;
        ps.discards_this_turn = 0;
        for (uint8_t i = 0; i < ps.board_size; ++i) {
            ps.board[i].summoned_this_turn = false;
            ps.board[i].can_attack = !ps.board[i].frozen;
        }
        draw_card(state, p, telemetry);
    }
    if (state.game_over) return;

    if (telemetry && telemetry->record_replay) {
        std::ostringstream oss;
        oss << "R" << state.turn_number << " start (First=P" << static_cast<int>(first)
            << ", HP " << state.players[0].hero_hp << " vs " << state.players[1].hero_hp
            << ", Mana " << static_cast<int>(state.players[0].mana) << "/"
            << static_cast<int>(state.players[1].mana) << ")";
        telemetry->replay_log.push_back(oss.str());
    }

    for (uint8_t step = 0; step < 2 && !state.game_over; ++step) {
        uint8_t p = (step == 0) ? first : static_cast<uint8_t>(1 - first);
        auto& ps = state.players[p];
        for (uint8_t i = 0; i < ps.board_size && !state.game_over; ++i) {
            if (!is_minion_alive(state, p, i)) continue;
            uint16_t cid = ps.board[i].card_id;
            if (cid != TOKEN_CARD_ID) {
                const auto& prog = db_.get(cid).triggers[static_cast<size_t>(TriggerType::OnTurnStart)];
                if (!prog.empty()) {
                    execute_program(state, prog, p, i, cid, TargetSpec::None, TARGET_NONE, telemetry);
                }
            }
        }
    }
    resolve_deaths(state, telemetry);
    check_winner(state);
}

void GameEngine::end_round_alternating(GameState& state, MatchTelemetry* telemetry) const {
    state.trigger_depth = 0;
    uint8_t first = state.next_round_first_player;
    for (uint8_t step = 0; step < 2 && !state.game_over; ++step) {
        uint8_t p = (step == 0) ? first : static_cast<uint8_t>(1 - first);
        auto& ps = state.players[p];
        for (uint8_t i = 0; i < ps.board_size && !state.game_over; ++i) {
            if (!is_minion_alive(state, p, i)) continue;
            uint16_t cid = ps.board[i].card_id;
            if (cid != TOKEN_CARD_ID) {
                const auto& prog = db_.get(cid).triggers[static_cast<size_t>(TriggerType::OnTurnEnd)];
                if (!prog.empty()) {
                    execute_program(state, prog, p, i, cid, TargetSpec::None, TARGET_NONE, telemetry);
                }
            }
        }
    }
    resolve_deaths(state, telemetry);
    check_winner(state);
    if (state.game_over) return;

    for (uint8_t p = 0; p < 2; ++p) {
        auto& ps = state.players[p];
        ps.mana = 0;
        for (uint8_t i = 0; i < ps.board_size; ++i) {
            ps.board[i].frozen = false;
        }
    }

    if (state.turn_number >= db_.rules.max_turns) {
        state.game_over = true;
        if (state.players[0].hero_hp > state.players[1].hero_hp) state.winner = 0;
        else if (state.players[1].hero_hp > state.players[0].hero_hp) state.winner = 1;
        else state.winner = -1;
        return;
    }
    state.turn_number++;
    state.current_player = state.next_round_first_player;
    start_round_alternating(state, telemetry);
}

void GameEngine::end_turn(GameState& state, MatchTelemetry* telemetry) const {
    if (db_.rules.turn_mode == TurnMode::Alternating) {
        uint8_t p = state.current_player;
        uint8_t opp = static_cast<uint8_t>(1 - p);
        auto& ps = state.players[p];
        ps.last_turn_unspent_mana = ps.mana;
        bank_spell_mana(ps, db_.rules);
        ps.mana = 0;
        state.round_passed[p] = true;
        bool claimed = false;
        if (!state.first_pass_claimed) {
            state.first_pass_claimed = true;
            state.next_round_first_player = p;
            claimed = true;
        }
        if (telemetry && telemetry->record_replay) {
            telemetry->replay_log.push_back(
                "  P" + std::to_string(p) + " declares Round End" + (claimed ? " (claims next first)" : ""));
        }
        if (state.round_passed[opp]) {
            end_round_alternating(state, telemetry);
        } else {
            state.current_player = opp;
        }
        return;
    }

    state.trigger_depth = 0;
    uint8_t p = state.current_player;
    auto& ps = state.players[p];
    for (uint8_t i = 0; i < ps.board_size && !state.game_over; ++i) {
        if (!is_minion_alive(state, p, i)) continue;
        uint16_t cid = ps.board[i].card_id;
        if (cid != TOKEN_CARD_ID) {
            const auto& prog = db_.get(cid).triggers[static_cast<size_t>(TriggerType::OnTurnEnd)];
            if (!prog.empty()) {
                execute_program(state, prog, p, i, cid, TargetSpec::None, TARGET_NONE, telemetry);
            }
        }
    }
    resolve_deaths(state, telemetry);
    check_winner(state);
    if (state.game_over) return;

    for (uint8_t i = 0; i < ps.board_size; ++i) {
        ps.board[i].frozen = false;
    }
    ps.last_turn_unspent_mana = ps.mana;
    bank_spell_mana(ps, db_.rules);
    ps.mana = 0;
    state.current_player = 1 - p;
    if (state.current_player == 0) {
        if (state.turn_number >= db_.rules.max_turns) {
            state.game_over = true;
            if (state.players[0].hero_hp > state.players[1].hero_hp) state.winner = 0;
            else if (state.players[1].hero_hp > state.players[0].hero_hp) state.winner = 1;
            else state.winner = -1;
            return;
        }
        state.turn_number++;
    }
    start_turn(state, telemetry);
}

void GameEngine::draw_card(GameState& state, uint8_t player, MatchTelemetry* telemetry) const {
    state.stochastic_epoch++;
    auto& ps = state.players[player];
    if (ps.deck_size == 0) {
        ps.fatigue_counter++;
        apply_hero_damage(ps, ps.fatigue_counter);
        check_winner(state);
        return;
    }
    uint16_t cid = ps.deck[--ps.deck_size];
    uint8_t hand_cap = std::min<uint8_t>(db_.rules.max_hand, static_cast<uint8_t>(MAX_HAND_SIZE));
    if (ps.hand_size < hand_cap) {
        ps.hand[ps.hand_size++] = cid;
        if (telemetry) telemetry->drawn_cards[player].push_back(cid);
    } else {
        ps.graveyard_count++;
    }
}

void GameEngine::get_legal_actions(const GameState& state, ActionList& out) const {
    get_legal_actions_impl(state, out);
}

void GameEngine::get_legal_actions(const GameState& state, std::vector<Action>& out) const {
    get_legal_actions_impl(state, out);
}

template <typename OutList>
void GameEngine::get_legal_actions_impl(const GameState& state, OutList& out) const {
    out.clear();
    if (state.game_over) return;
    uint8_t p = state.current_player, opp = 1 - p;
    const auto& ps = state.players[p];
    const auto& ops = state.players[opp];

    if (ps.has_bonus_mana_coin && ps.mana < db_.rules.max_mana) {
        out.push_back({ActionType::UseBonusMana, 0, TARGET_NONE, TOKEN_CARD_ID});
    }

    if (db_.rules.discard_for_mana > 0 && ps.mana < db_.rules.max_mana &&
        (db_.rules.max_discards_per_turn == 0 || ps.discards_this_turn < db_.rules.max_discards_per_turn)) {
        for (uint8_t i = 0; i < ps.hand_size; ++i) {
            uint16_t cid = ps.hand[i];
            bool duplicate = false;
            for (uint8_t j = 0; j < i; ++j) {
                if (ps.hand[j] == cid) { duplicate = true; break; }
            }
            if (duplicate) continue;
            out.push_back({ActionType::DiscardForMana, i, TARGET_NONE, cid});
        }
    }

    if (!db_.rules.hero_power.empty() && !ps.hero_power_used && ps.mana >= db_.rules.hero_power_cost) {
        out.push_back({ActionType::UseHeroPower, 0, TARGET_NONE, TOKEN_CARD_ID});
    }

    if (ps.evolve_points > 0 && !ps.evolved_this_turn &&
        state.turn_number >= evolve_unlock_for(p, db_.rules)) {
        for (uint8_t i = 0; i < ps.board_size; ++i) {
            out.push_back({ActionType::EvolveMinion, i, TARGET_NONE, ps.board[i].card_id});
        }
    }

    uint8_t board_cap = std::min<uint8_t>(db_.rules.max_board, static_cast<uint8_t>(MAX_BOARD_SIZE));
    for (uint8_t i = 0; i < ps.hand_size; ++i) {
        uint16_t cid = ps.hand[i];
        bool duplicate = false;
        for (uint8_t j = 0; j < i; ++j) {
            if (ps.hand[j] == cid) { duplicate = true; break; }
        }
        if (duplicate) continue;
        const CardDef& def = db_.get(cid);
        uint8_t eff_cost = effective_card_cost(state, p, cid);
        uint16_t avail_mana = (def.type == CardType::Spell)
            ? static_cast<uint16_t>(ps.mana + ps.spell_mana)
            : static_cast<uint16_t>(ps.mana);
        if (eff_cost > avail_mana) continue;
        if (def.type == CardType::Minion && ps.board_size >= board_cap) continue;
        if (def.is_secret()) {
            if (ps.secret_size >= MAX_SECRETS) continue;
            bool dup_secret = false;
            for (uint8_t s = 0; s < ps.secret_size; ++s) {
                if (ps.secrets[s] == cid) { dup_secret = true; break; }
            }
            if (dup_secret) continue;
        }

        switch (def.target_spec) {
            case TargetSpec::None:
                out.push_back({ActionType::PlayCard, i, TARGET_NONE, cid});
                break;
            case TargetSpec::EnemyAny:
                out.push_back({ActionType::PlayCard, i, TARGET_ENEMY_HERO, cid});
                for (uint8_t t = 0; t < ops.board_size; ++t) {
                    out.push_back({ActionType::PlayCard, i, t, cid});
                }
                break;
            case TargetSpec::EnemyMinion:
                if (ops.board_size > 0) {
                    for (uint8_t t = 0; t < ops.board_size; ++t) {
                        out.push_back({ActionType::PlayCard, i, t, cid});
                    }
                } else if (def.type == CardType::Minion) {
                    out.push_back({ActionType::PlayCard, i, TARGET_NONE, cid});
                }
                break;
            case TargetSpec::FriendlyMinion:
                if (ps.board_size > 0) {
                    for (uint8_t t = 0; t < ps.board_size; ++t) {
                        out.push_back({ActionType::PlayCard, i, t, cid});
                    }
                } else if (def.type == CardType::Minion) {
                    out.push_back({ActionType::PlayCard, i, TARGET_NONE, cid});
                }
                break;
        }
    }

    bool opp_has_taunt = false;
    for (uint8_t j = 0; j < ops.board_size; ++j) {
        if ((ops.board[j].keywords & Keyword::Taunt) != 0) { opp_has_taunt = true; break; }
    }

    for (uint8_t i = 0; i < ps.board_size; ++i) {
        const auto& m = ps.board[i];
        if (!m.can_attack || m.frozen || effective_minion_atk(state, p, i) <= 0) continue;
        for (uint8_t j = 0; j < ops.board_size; ++j) {
            if (opp_has_taunt && (ops.board[j].keywords & Keyword::Taunt) == 0) continue;
            out.push_back({ActionType::AttackMinion, i, j, TOKEN_CARD_ID});
        }
        bool can_hit_hero = !opp_has_taunt && (!m.summoned_this_turn || (m.keywords & Keyword::Charge) != 0);
        if (can_hit_hero) {
            out.push_back({ActionType::AttackHero, i, TARGET_ENEMY_HERO, TOKEN_CARD_ID});
        }
    }

    out.push_back({ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID});
}

void GameEngine::apply_action(GameState& state, const Action& action, MatchTelemetry* telemetry) const {
    if (state.game_over) return;
    ++state.action_seq;
    state.trigger_depth = 0;
    uint8_t p = state.current_player, opp = 1 - p;
    auto& ps = state.players[p];
    auto& ops = state.players[opp];
    bool passes_initiative = false;

    switch (action.type) {
        case ActionType::EndTurn:
            end_turn(state, telemetry);
            break;

        case ActionType::UseBonusMana:
            if (ps.has_bonus_mana_coin) {
                ps.has_bonus_mana_coin = false;
                ps.mana = static_cast<uint8_t>(std::min<int>(ps.mana + db_.rules.second_player_bonus_mana, db_.rules.max_mana));
                if (telemetry && telemetry->record_replay) {
                    telemetry->replay_log.push_back("  P" + std::to_string(p) + " uses Bonus Mana Coin");
                }
            }
            break;

        case ActionType::DiscardForMana: {
            if (db_.rules.discard_for_mana == 0) break;
            if (db_.rules.max_discards_per_turn > 0 && ps.discards_this_turn >= db_.rules.max_discards_per_turn) break;
            int hand_idx = -1;
            if (action.src_idx < ps.hand_size && ps.hand[action.src_idx] == action.card_id) {
                hand_idx = action.src_idx;
            } else {
                for (uint8_t i = 0; i < ps.hand_size; ++i) {
                    if (ps.hand[i] == action.card_id) { hand_idx = i; break; }
                }
            }
            if (hand_idx < 0) break;
            uint16_t cid = ps.hand[hand_idx];
            for (uint8_t i = static_cast<uint8_t>(hand_idx); i + 1 < ps.hand_size; ++i) {
                ps.hand[i] = ps.hand[i + 1];
            }
            ps.hand_size--;
            ps.graveyard_count++;
            ps.discards_this_turn++;
            ps.mana = static_cast<uint8_t>(std::min<int>(ps.mana + db_.rules.discard_for_mana, db_.rules.max_mana));
            if (telemetry && telemetry->record_replay) {
                telemetry->replay_log.push_back(
                    "  P" + std::to_string(p) + " tunes [" + db_.get(cid).name + "] for +" +
                    std::to_string(db_.rules.discard_for_mana) + " mana");
            }
            break;
        }

        case ActionType::EvolveMinion: {
            if (ps.evolve_points == 0 || ps.evolved_this_turn ||
                state.turn_number < evolve_unlock_for(p, db_.rules) ||
                action.src_idx >= ps.board_size) break;
            auto& m = ps.board[action.src_idx];
            ps.evolve_points--;
            ps.evolved_this_turn = true;
            apply_minion_buff(m, 2, 2);
            m.keywords |= Keyword::Rush;
            if (!m.frozen) m.can_attack = true;
            if (telemetry && telemetry->record_replay) {
                std::string mn = (m.card_id == TOKEN_CARD_ID) ? "Token" : db_.get(m.card_id).name;
                telemetry->replay_log.push_back("  P" + std::to_string(p) + " evolves [" + mn + "] (+2/+2 Rush)");
            }
            break;
        }

        case ActionType::UseHeroPower: {
            if (db_.rules.hero_power.empty() || ps.hero_power_used || ps.mana < db_.rules.hero_power_cost) break;
            ps.mana -= db_.rules.hero_power_cost;
            ps.hero_power_used = true;
            if (telemetry && telemetry->record_replay) {
                telemetry->replay_log.push_back(
                    "  P" + std::to_string(p) + " uses Hero Power (cost " +
                    std::to_string(db_.rules.hero_power_cost) + ")");
            }
            execute_program(state, db_.rules.hero_power, p, -1, TOKEN_CARD_ID, TargetSpec::None, TARGET_NONE, telemetry);
            resolve_deaths(state, telemetry);
            check_winner(state);
            passes_initiative = true;
            break;
        }

        case ActionType::PlayCard: {
            int hand_idx = -1;
            if (action.src_idx < ps.hand_size && ps.hand[action.src_idx] == action.card_id) {
                hand_idx = action.src_idx;
            } else {
                for (uint8_t i = 0; i < ps.hand_size; ++i) {
                    if (ps.hand[i] == action.card_id) { hand_idx = i; break; }
                }
            }
            if (hand_idx < 0) break;

            uint16_t cid = ps.hand[hand_idx];
            const CardDef& def = db_.get(cid);
            uint8_t eff_cost = effective_card_cost(state, p, cid);
            if (def.type == CardType::Spell) {
                if (eff_cost > static_cast<uint16_t>(ps.mana + ps.spell_mana)) break;
                if (def.is_secret()) {
                    if (ps.secret_size >= MAX_SECRETS) break;
                    bool dup = false;
                    for (uint8_t s = 0; s < ps.secret_size; ++s) {
                        if (ps.secrets[s] == cid) { dup = true; break; }
                    }
                    if (dup) break;
                }
                uint8_t use_sm = std::min(ps.spell_mana, eff_cost);
                ps.spell_mana -= use_sm;
                ps.mana -= static_cast<uint8_t>(eff_cost - use_sm);
            } else {
                if (eff_cost > ps.mana) break;
                ps.mana -= eff_cost;
            }
            for (uint8_t i = static_cast<uint8_t>(hand_idx); i + 1 < ps.hand_size; ++i) {
                ps.hand[i] = ps.hand[i + 1];
            }
            ps.hand_size--;

            if (telemetry) {
                telemetry->played_cards[p].push_back(cid);
                if (telemetry->record_replay) {
                    std::ostringstream oss;
                    oss << "  P" << static_cast<int>(p) << " plays [" << def.name
                        << "] (cost " << static_cast<int>(eff_cost) << ")";
                    if (action.dst_idx == TARGET_ENEMY_HERO) {
                        oss << " -> Enemy Hero";
                    } else if (action.dst_idx != TARGET_NONE) {
                        oss << " -> Slot " << static_cast<int>(action.dst_idx);
                    }
                    telemetry->replay_log.push_back(oss.str());
                }
            }

            int board_idx = -1;
            bool spell_countered = false;
            if (def.type == CardType::Minion) {
                uint8_t board_cap = std::min<uint8_t>(db_.rules.max_board, static_cast<uint8_t>(MAX_BOARD_SIZE));
                if (ps.board_size < board_cap) {
                    board_idx = ps.board_size++;
                    auto& m = ps.board[board_idx];
                    m.card_id = cid;
                    m.atk = def.atk;
                    m.hp = def.hp;
                    m.max_hp = def.hp;
                    m.keywords = def.keywords;
                    m.summoned_this_turn = true;
                    m.frozen = false;
                    m.can_attack = def.has_keyword(Keyword::Charge) || def.has_keyword(Keyword::Rush);
                    m.pending_destroy = false;
                }
            } else {
                // v2.5: 施放法术前检查对手的 on_enemy_spell 奥秘（支持反制 counter_spell()）
                spell_countered = trigger_enemy_secrets(state, p, SecretTrigger::OnEnemySpell, TARGET_NONE, telemetry);
                if (spell_countered) {
                    ps.graveyard_count++;
                } else if (def.is_secret()) {
                    if (ps.secret_size < MAX_SECRETS) {
                        ps.secrets[ps.secret_size++] = cid;
                    }
                } else {
                    ps.graveyard_count++;
                }
            }
            if (!state.game_over && !spell_countered && !def.is_secret()) {
                const auto& prog = def.triggers[static_cast<size_t>(TriggerType::OnPlay)];
                if (!prog.empty()) {
                    execute_program(state, prog, p, board_idx, cid, def.target_spec, action.dst_idx, telemetry);
                }
            }
            if (!state.game_over && def.type == CardType::Minion && board_idx >= 0 &&
                static_cast<uint8_t>(board_idx) < ps.board_size &&
                is_minion_alive(state, p, static_cast<uint8_t>(board_idx))) {
                trigger_enemy_secrets(state, p, SecretTrigger::OnEnemyPlayMinion, static_cast<uint8_t>(board_idx), telemetry);
            }
            resolve_deaths(state, telemetry);
            check_winner(state);
            passes_initiative = true;
            break;
        }

        case ActionType::AttackMinion: {
            if (action.src_idx >= ps.board_size || action.dst_idx >= ops.board_size) break;
            auto& atk_m = ps.board[action.src_idx];
            auto& def_m = ops.board[action.dst_idx];
            if (telemetry && telemetry->record_replay) {
                std::string an = (atk_m.card_id == TOKEN_CARD_ID) ? "Token" : db_.get(atk_m.card_id).name;
                std::string dn = (def_m.card_id == TOKEN_CARD_ID) ? "Token" : db_.get(def_m.card_id).name;
                telemetry->replay_log.push_back("  P" + std::to_string(p) + " [" + an + "] trades into [" + dn + "]");
            }
            atk_m.can_attack = false;
            if (atk_m.card_id != TOKEN_CARD_ID) {
                const auto& aprog = db_.get(atk_m.card_id).triggers[static_cast<size_t>(TriggerType::OnAttack)];
                if (!aprog.empty()) {
                    execute_program(state, aprog, p, action.src_idx, atk_m.card_id, TargetSpec::None, TARGET_NONE, telemetry);
                }
            }
            if (!state.game_over && is_minion_alive(state, p, action.src_idx)) {
                trigger_enemy_secrets(state, p, SecretTrigger::OnEnemyAttack, action.src_idx, telemetry);
            }
            if (!state.game_over && !atk_m.frozen &&
                is_minion_alive(state, p, action.src_idx) &&
                is_minion_alive(state, opp, action.dst_idx)) {
                int16_t dmg_to_def = effective_minion_atk(state, p, action.src_idx);
                int16_t dmg_to_atk = effective_minion_atk(state, opp, action.dst_idx);
                int16_t def_hp_before = effective_minion_hp(state, opp, action.dst_idx);
                bool def_had_ds = (def_m.keywords & Keyword::DivineShield) != 0;
                int16_t dealt_to_def = apply_minion_damage(def_m, dmg_to_def, (atk_m.keywords & Keyword::Deathtouch) != 0);
                int16_t dealt_to_atk = apply_minion_damage(atk_m, dmg_to_atk, (def_m.keywords & Keyword::Deathtouch) != 0);
                if ((atk_m.keywords & Keyword::Trample) != 0 && !def_had_ds &&
                    dmg_to_def > def_hp_before && def_hp_before > 0) {
                    apply_hero_damage(ops, static_cast<int16_t>(dmg_to_def - def_hp_before));
                }
                if ((atk_m.keywords & Keyword::Lifesteal) != 0 && dealt_to_def > 0)
                    ps.hero_hp = static_cast<int16_t>(std::min<int>(ps.hero_hp + dealt_to_def, ps.max_hero_hp));
                if ((def_m.keywords & Keyword::Lifesteal) != 0 && dealt_to_atk > 0)
                    ops.hero_hp = static_cast<int16_t>(std::min<int>(ops.hero_hp + dealt_to_atk, ops.max_hero_hp));
            }
            resolve_deaths(state, telemetry);
            check_winner(state);
            passes_initiative = true;
            break;
        }

        case ActionType::AttackHero: {
            if (action.src_idx >= ps.board_size) break;
            auto& atk_m = ps.board[action.src_idx];
            int16_t eff_atk_log = effective_minion_atk(state, p, action.src_idx);
            if (telemetry && telemetry->record_replay) {
                std::string an = (atk_m.card_id == TOKEN_CARD_ID) ? "Token" : db_.get(atk_m.card_id).name;
                telemetry->replay_log.push_back("  P" + std::to_string(p) + " [" + an + "] hits Hero for " + std::to_string(eff_atk_log));
            }
            atk_m.can_attack = false;
            if (atk_m.card_id != TOKEN_CARD_ID) {
                const auto& aprog = db_.get(atk_m.card_id).triggers[static_cast<size_t>(TriggerType::OnAttack)];
                if (!aprog.empty()) {
                    execute_program(state, aprog, p, action.src_idx, atk_m.card_id, TargetSpec::None, TARGET_NONE, telemetry);
                }
            }
            if (!state.game_over && is_minion_alive(state, p, action.src_idx)) {
                trigger_enemy_secrets(state, p, SecretTrigger::OnEnemyAttack, action.src_idx, telemetry);
            }
            if (!state.game_over && !atk_m.frozen && is_minion_alive(state, p, action.src_idx)) {
                int16_t dmg = apply_hero_damage(ops, effective_minion_atk(state, p, action.src_idx));
                if ((atk_m.keywords & Keyword::Lifesteal) != 0 && dmg > 0)
                    ps.hero_hp = static_cast<int16_t>(std::min<int>(ps.hero_hp + dmg, ps.max_hero_hp));
            }
            resolve_deaths(state, telemetry);
            check_winner(state);
            passes_initiative = true;
            break;
        }
    }

    if (!state.game_over && db_.rules.turn_mode == TurnMode::Alternating &&
        passes_initiative && !state.round_passed[opp]) {
        state.current_player = opp;
    }

    if (state.game_over && telemetry) {
        telemetry->winner = state.winner;
        telemetry->total_turns = state.turn_number;
        telemetry->infinite_loop = state.infinite_loop_detected;
    }
}

bool GameEngine::eval_condition(const GameState& state, uint8_t caster, CondCode cond, int16_t threshold) const {
    const auto& self = state.players[caster];
    const auto& opp = state.players[1 - caster];
    switch (cond) {
        case CondCode::SelfHpLe:     return self.hero_hp <= threshold;
        case CondCode::SelfHpGe:     return self.hero_hp >= threshold;
        case CondCode::EnemyHpLe:    return opp.hero_hp <= threshold;
        case CondCode::EnemyHpGe:    return opp.hero_hp >= threshold;
        case CondCode::SelfBoardGe:  return self.board_size >= threshold;
        case CondCode::SelfBoardLe:  return self.board_size <= threshold;
        case CondCode::EnemyBoardGe: return opp.board_size >= threshold;
        case CondCode::EnemyBoardLe: return opp.board_size <= threshold;
        case CondCode::HandCountGe:  return self.hand_size >= threshold;
        case CondCode::HandCountLe:  return self.hand_size <= threshold;
        case CondCode::ManaLeftGe:   return self.mana >= threshold;
        case CondCode::ManaLeftLe:   return self.mana <= threshold;
        case CondCode::GraveyardGe:  return static_cast<int>(self.graveyard_count) >= threshold;
        case CondCode::GraveyardLe:  return static_cast<int>(self.graveyard_count) <= threshold;
        case CondCode::TurnGe:       return static_cast<int>(state.turn_number) >= threshold;
        case CondCode::TurnLe:       return static_cast<int>(state.turn_number) <= threshold;
        case CondCode::ArmorGe:      return self.armor >= threshold;
        case CondCode::ArmorLe:      return self.armor <= threshold;
    }
    return false;
}

bool GameEngine::trigger_enemy_secrets(GameState& state,
                                       uint8_t actor_side,
                                       SecretTrigger trigger,
                                       uint8_t actor_minion_idx,
                                       MatchTelemetry* telemetry) const {
    uint8_t opp = static_cast<uint8_t>(1 - actor_side);
    auto& ops = state.players[opp];
    bool any_countered = false;
    uint8_t i = 0;
    while (i < ops.secret_size && !state.game_over) {
        if (actor_minion_idx != TARGET_NONE && !is_minion_alive(state, actor_side, actor_minion_idx)) {
            break;
        }
        uint16_t scid = ops.secrets[i];
        if (scid != TOKEN_CARD_ID && scid < db_.cards.size() && db_.cards[scid].secret_trigger == trigger) {
            for (uint8_t j = i; j + 1 < ops.secret_size; ++j) { ops.secrets[j] = ops.secrets[j + 1]; }
            ops.secret_size--;
            ops.graveyard_count++;
            if (telemetry && telemetry->record_replay) {
                telemetry->replay_log.push_back(
                    "  P" + std::to_string(opp) + " Secret [" + db_.cards[scid].name + "] triggered!");
            }
            bool countered = false;
            TargetSpec tspec = (actor_minion_idx != TARGET_NONE) ? TargetSpec::EnemyMinion : TargetSpec::None;
            execute_program(state, db_.cards[scid].secret_effect, opp, -1, scid,
                            tspec, actor_minion_idx, telemetry, &countered);
            if (countered) {
                any_countered = true;
                break; // 法术已被反制，立即终止同类奥秘窗口，避免连烧第二张反制奥秘
            }
            continue; // i now points to the next secret
        }
        ++i;
    }
    return any_countered;
}

void GameEngine::execute_program(GameState& state,
                                 const BytecodeProgram& prog,
                                 uint8_t caster,
                                 int source_board_idx,
                                 uint16_t source_card_id,
                                 TargetSpec target_spec,
                                 uint8_t target_idx,
                                 MatchTelemetry* telemetry,
                                 bool* spell_countered) const {
    if (state.trigger_depth >= db_.rules.max_trigger_depth) {
        state.infinite_loop_detected = true;
        return;
    }
    state.trigger_depth++;
    uint8_t opp = 1 - caster;
    uint8_t board_cap = std::min<uint8_t>(db_.rules.max_board, static_cast<uint8_t>(MAX_BOARD_SIZE));
    bool source_lifesteal = (source_card_id != TOKEN_CARD_ID) && db_.get(source_card_id).has_keyword(Keyword::Lifesteal);
    bool source_deathtouch = (source_card_id != TOKEN_CARD_ID) && db_.get(source_card_id).has_keyword(Keyword::Deathtouch);
    auto apply_lifesteal = [&](int dmg) {
        if (source_lifesteal && dmg > 0) {
            auto& cp = state.players[caster];
            cp.hero_hp = static_cast<int16_t>(std::min<int>(cp.hero_hp + dmg, cp.max_hero_hp));
        }
    };

    for (std::size_t pc = 0; pc < prog.size() && !state.game_over; ++pc) {
        const auto& inst = prog[pc];
        switch (inst.op) {
            case OpCode::Nop:
                break;

            case OpCode::JumpIfFalse: {
                if (!eval_condition(state, caster, static_cast<CondCode>(inst.arg0), inst.arg1)) {
                    pc += static_cast<std::size_t>(inst.arg2);
                }
                break;
            }

            case OpCode::JumpIfTrue: {
                if (eval_condition(state, caster, static_cast<CondCode>(inst.arg0), inst.arg1)) {
                    pc += static_cast<std::size_t>(inst.arg2);
                }
                break;
            }

            case OpCode::DamageHero: {
                int16_t dealt = apply_hero_damage(state.players[(inst.arg0 == 0) ? caster : opp], inst.arg1);
                if (inst.arg0 == 1) apply_lifesteal(dealt);
                check_winner(state);
                break;
            }

            case OpCode::DamageRandomMinion: {
                state.stochastic_epoch++;
                auto& tp = state.players[(inst.arg0 == 0) ? caster : opp];
                if (tp.board_size > 0) {
                    int16_t dealt = apply_minion_damage(tp.board[state.rng.next_uint(tp.board_size)], inst.arg1, source_deathtouch);
                    apply_lifesteal(dealt);
                }
                break;
            }

            case OpCode::DamageAllMinions: {
                int total_dmg = 0;
                if (inst.arg0 == 0 || inst.arg0 == 2) {
                    for (uint8_t i = 0; i < state.players[caster].board_size; ++i) {
                        if (inst.arg2 != 0 && static_cast<int>(i) == source_board_idx) continue;
                        total_dmg += apply_minion_damage(state.players[caster].board[i], inst.arg1, source_deathtouch);
                    }
                }
                if (inst.arg0 == 1 || inst.arg0 == 2) {
                    for (uint8_t i = 0; i < state.players[opp].board_size; ++i) {
                        total_dmg += apply_minion_damage(state.players[opp].board[i], inst.arg1, source_deathtouch);
                    }
                }
                apply_lifesteal(total_dmg);
                break;
            }

            case OpCode::DamageTarget: {
                if (target_idx == TARGET_ENEMY_HERO) {
                    int16_t dealt = apply_hero_damage(state.players[opp], inst.arg0);
                    apply_lifesteal(dealt);
                    check_winner(state);
                } else if (target_idx != TARGET_NONE) {
                    uint8_t side = (target_spec == TargetSpec::FriendlyMinion) ? caster : opp;
                    auto& tp = state.players[side];
                    if (target_idx < tp.board_size) {
                        int16_t dealt = apply_minion_damage(tp.board[target_idx], inst.arg0, source_deathtouch);
                        apply_lifesteal(dealt);
                    }
                }
                break;
            }

            case OpCode::HealHero: {
                auto& tp = state.players[(inst.arg0 == 0) ? caster : opp];
                tp.hero_hp = static_cast<int16_t>(std::min<int>(tp.hero_hp + inst.arg1, tp.max_hero_hp));
                break;
            }

            case OpCode::HealTarget: {
                if (target_idx == TARGET_ENEMY_HERO) {
                    auto& tp = state.players[opp];
                    tp.hero_hp = static_cast<int16_t>(std::min<int>(tp.hero_hp + inst.arg0, tp.max_hero_hp));
                } else if (target_idx != TARGET_NONE) {
                    uint8_t side = (target_spec == TargetSpec::FriendlyMinion) ? caster : opp;
                    auto& tp = state.players[side];
                    if (target_idx < tp.board_size) {
                        tp.board[target_idx].hp = static_cast<int16_t>(
                            std::min<int>(tp.board[target_idx].hp + inst.arg0, tp.board[target_idx].max_hp));
                    }
                }
                break;
            }

            case OpCode::BuffSelf: {
                auto& cp = state.players[caster];
                if (source_board_idx >= 0 && source_board_idx < cp.board_size) {
                    apply_minion_buff(cp.board[source_board_idx], inst.arg0, inst.arg1);
                }
                break;
            }

            case OpCode::BuffBoard: {
                auto& cp = state.players[caster];
                for (uint8_t i = 0; i < cp.board_size; ++i) {
                    if (inst.arg2 != 0 && static_cast<int>(i) == source_board_idx) continue;
                    apply_minion_buff(cp.board[i], inst.arg0, inst.arg1);
                }
                break;
            }

            case OpCode::BuffTarget: {
                if (target_idx != TARGET_NONE && target_idx != TARGET_ENEMY_HERO) {
                    uint8_t side = (target_spec == TargetSpec::FriendlyMinion) ? caster : opp;
                    auto& tp = state.players[side];
                    if (target_idx < tp.board_size) {
                        apply_minion_buff(tp.board[target_idx], inst.arg0, inst.arg1);
                    }
                }
                break;
            }

            case OpCode::DestroyTarget: {
                if (target_idx != TARGET_NONE && target_idx != TARGET_ENEMY_HERO) {
                    uint8_t side = (target_spec == TargetSpec::FriendlyMinion) ? caster : opp;
                    auto& tp = state.players[side];
                    if (target_idx < tp.board_size) {
                        tp.board[target_idx].hp = 0;
                        tp.board[target_idx].pending_destroy = true;
                    }
                }
                break;
            }

            case OpCode::Draw:
                for (int i = 0; i < inst.arg1 && !state.game_over; ++i) {
                    draw_card(state, (inst.arg0 == 0) ? caster : opp, telemetry);
                }
                break;

            case OpCode::Discard: {
                state.stochastic_epoch++;
                auto& tp = state.players[(inst.arg0 == 0) ? caster : opp];
                for (int i = 0; i < inst.arg1 && tp.hand_size > 0; ++i) {
                    uint8_t idx = static_cast<uint8_t>(state.rng.next_uint(tp.hand_size));
                    for (uint8_t j = idx; j + 1 < tp.hand_size; ++j) {
                        tp.hand[j] = tp.hand[j + 1];
                    }
                    tp.hand_size--;
                    tp.graveyard_count++;
                }
                break;
            }

            case OpCode::GainMana: {
                auto& tp = state.players[(inst.arg0 == 0) ? caster : opp];
                tp.mana = static_cast<uint8_t>(std::min<int>(tp.mana + inst.arg1, db_.rules.max_mana));
                break;
            }

            case OpCode::GainMaxMana: {
                auto& tp = state.players[(inst.arg0 == 0) ? caster : opp];
                tp.max_mana = static_cast<uint8_t>(std::min<int>(tp.max_mana + inst.arg1, db_.rules.max_mana));
                break;
            }

            case OpCode::GainArmor: {
                auto& tp = state.players[(inst.arg0 == 0) ? caster : opp];
                tp.armor = static_cast<int16_t>(std::min<int>(tp.armor + inst.arg1, 500));
                break;
            }

            case OpCode::FreezeTarget: {
                if (target_idx != TARGET_NONE && target_idx != TARGET_ENEMY_HERO) {
                    uint8_t side = (target_spec == TargetSpec::FriendlyMinion) ? caster : opp;
                    auto& tp = state.players[side];
                    if (target_idx < tp.board_size) {
                        tp.board[target_idx].frozen = true;
                        tp.board[target_idx].can_attack = false;
                    }
                }
                break;
            }

            case OpCode::SummonToken: {
                auto& cp = state.players[caster];
                if (cp.board_size < board_cap) {
                    auto& m = cp.board[cp.board_size++];
                    m.card_id = TOKEN_CARD_ID;
                    m.atk = inst.arg0;
                    m.hp = inst.arg1;
                    m.max_hp = inst.arg1;
                    m.keywords = Keyword::None;
                    m.summoned_this_turn = true;
                    m.frozen = false;
                    m.can_attack = false;
                    m.pending_destroy = false;
                }
                break;
            }

            case OpCode::SummonSelf: {
                auto& cp = state.players[caster];
                if (source_card_id != TOKEN_CARD_ID && cp.board_size < board_cap) {
                    const CardDef& sdef = db_.get(source_card_id);
                    if (sdef.type == CardType::Minion) {
                        auto& m = cp.board[cp.board_size++];
                        m.card_id = source_card_id;
                        m.atk = sdef.atk;
                        m.hp = sdef.hp;
                        m.max_hp = sdef.hp;
                        m.keywords = sdef.keywords;
                        m.summoned_this_turn = true;
                        m.frozen = false;
                        m.can_attack = sdef.has_keyword(Keyword::Charge) || sdef.has_keyword(Keyword::Rush);
                        m.pending_destroy = false;
                    }
                }
                break;
            }

            case OpCode::CounterSpell: {
                if (spell_countered != nullptr) *spell_countered = true;
                break;
            }
        }
    }
}

void GameEngine::resolve_deaths(GameState& state, MatchTelemetry* telemetry) const {
    bool any_died = true;
    while (any_died && !state.game_over) {
        any_died = false;
        struct DeadEntry { uint8_t owner; uint16_t card_id; };
        std::array<DeadEntry, MAX_BOARD_SIZE * 2> dead_queue{};
        std::size_t dead_count = 0;
        // 先按有效生命值（含友方光环）做快照，再紧缩场面；若光环随从离场导致友军有效 HP<=0，下一轮循环自动清场
        std::array<std::array<bool, MAX_BOARD_SIZE>, 2> is_dead{};
        for (uint8_t p = 0; p < 2; ++p) {
            for (uint8_t i = 0; i < state.players[p].board_size; ++i) {
                is_dead[p][i] = !is_minion_alive(state, p, i);
            }
        }
        for (uint8_t p = 0; p < 2; ++p) {
            auto& ps = state.players[p];
            uint8_t write_idx = 0;
            for (uint8_t i = 0; i < ps.board_size; ++i) {
                if (is_dead[p][i]) {
                    any_died = true;
                    ps.graveyard_count++;
                    if (ps.board[i].card_id != TOKEN_CARD_ID && dead_count < dead_queue.size()) {
                        dead_queue[dead_count++] = {p, ps.board[i].card_id};
                    }
                } else {
                    if (write_idx != i) ps.board[write_idx] = ps.board[i];
                    write_idx++;
                }
            }
            ps.board_size = write_idx;
        }
        if (any_died) {
            if (state.trigger_depth >= db_.rules.max_trigger_depth) {
                state.infinite_loop_detected = true;
                break;
            }
        }
        for (std::size_t i = 0; i < dead_count && !state.game_over; ++i) {
            const auto& prog = db_.get(dead_queue[i].card_id).triggers[static_cast<size_t>(TriggerType::OnDeath)];
            if (!prog.empty()) {
                execute_program(state, prog, dead_queue[i].owner, -1, dead_queue[i].card_id,
                                TargetSpec::None, TARGET_NONE, telemetry);
                if (state.infinite_loop_detected) break;
            }
        }
        if (state.infinite_loop_detected) break;
    }
}

void GameEngine::check_winner(GameState& state) const {
    if (state.game_over) return;
    bool p0_dead = state.players[0].hero_hp <= 0;
    bool p1_dead = state.players[1].hero_hp <= 0;
    if (p0_dead && p1_dead) { state.game_over = true; state.winner = -1; }
    else if (p0_dead) { state.game_over = true; state.winner = 1; }
    else if (p1_dead) { state.game_over = true; state.winner = 0; }
}

GameState GameEngine::determinize(const GameState& state, uint8_t observer, Rng& sampler) const {
    GameState det = state;
    det.rng.reseed(sampler.next_u64());
    det.rng.shuffle(det.players[observer].deck.data(), det.players[observer].deck_size);
    uint8_t opp = static_cast<uint8_t>(1 - observer);
    auto& ops = det.players[opp];

    // v2.5.1: 对手暗置奥秘与手牌/牌库联合重采样（无放回且奥秘 ID 互异），杜绝 IS-MCTS 偷看隐藏奥秘
    constexpr std::size_t MAX_HIDDEN = MAX_DECK_SIZE + MAX_HAND_SIZE + MAX_SECRETS;
    std::array<uint16_t, MAX_HIDDEN> hidden{};
    std::size_t h_sz = ops.hand_size;
    std::size_t d_sz = ops.deck_size;
    std::size_t s_sz = ops.secret_size;
    std::size_t total = h_sz + d_sz;
    for (std::size_t i = 0; i < h_sz; ++i) hidden[i] = ops.hand[i];
    for (std::size_t i = 0; i < d_sz; ++i) hidden[h_sz + i] = ops.deck[i];
    if (s_sz > 0) {
        std::size_t full_total = total + s_sz;
        for (std::size_t i = 0; i < s_sz; ++i) hidden[total + i] = ops.secrets[i];
        std::array<std::size_t, MAX_HIDDEN> sec_indices{};
        std::size_t sec_cnt = 0;
        for (std::size_t i = 0; i < full_total; ++i) {
            uint16_t cid = hidden[i];
            if (cid != TOKEN_CARD_ID && cid < db_.cards.size() && db_.cards[cid].is_secret()) {
                sec_indices[sec_cnt++] = i;
            }
        }
        det.rng.shuffle(sec_indices.data(), sec_cnt);
        std::array<bool, MAX_HIDDEN> used{};
        std::size_t picked = 0;
        for (std::size_t k = 0; k < sec_cnt && picked < s_sz; ++k) {
            std::size_t idx = sec_indices[k];
            uint16_t cid = hidden[idx];
            bool dup = false;
            for (std::size_t p = 0; p < picked; ++p) {
                if (ops.secrets[p] == cid) { dup = true; break; }
            }
            if (!dup) {
                ops.secrets[picked++] = cid;
                used[idx] = true;
            }
        }
        // 紧缩剩余牌回到 hand U deck 池，确保多重集严格守恒
        if (picked == s_sz) {
            std::size_t write_idx = 0;
            for (std::size_t i = 0; i < full_total; ++i) {
                if (!used[i]) hidden[write_idx++] = hidden[i];
            }
            total = write_idx;
        }
    }
    det.rng.shuffle(hidden.data(), total);
    for (std::size_t i = 0; i < h_sz && i < total; ++i) ops.hand[i] = hidden[i];
    for (std::size_t i = 0; i < d_sz && (h_sz + i) < total; ++i) ops.deck[i] = hidden[h_sz + i];
    return det;
}

GameState GameEngine::determinize_belief(const GameState& state, uint8_t observer, Rng& sampler) const {
    GameState det = state;
    det.rng.reseed(sampler.next_u64());
    det.rng.shuffle(det.players[observer].deck.data(), det.players[observer].deck_size);

    uint8_t opp = static_cast<uint8_t>(1 - observer);
    auto& ops = det.players[opp];
    std::size_t h_sz = ops.hand_size;
    std::size_t d_sz = ops.deck_size;
    std::size_t s_sz = ops.secret_size;

    // v2.5.1: 先在 (hand U deck U secrets) 池内无放回重采样隐藏奥秘，保证不泄露对手暗置奥秘
    constexpr std::size_t MAX_HIDDEN = MAX_DECK_SIZE + MAX_HAND_SIZE + MAX_SECRETS;
    std::array<uint16_t, MAX_HIDDEN> hidden{};
    std::size_t total = h_sz + d_sz;
    for (std::size_t i = 0; i < h_sz; ++i) hidden[i] = ops.hand[i];
    for (std::size_t i = 0; i < d_sz; ++i) hidden[h_sz + i] = ops.deck[i];
    if (s_sz > 0) {
        std::size_t full_total = total + s_sz;
        for (std::size_t i = 0; i < s_sz; ++i) hidden[total + i] = ops.secrets[i];
        std::array<std::size_t, MAX_HIDDEN> sec_indices{};
        std::size_t sec_cnt = 0;
        for (std::size_t i = 0; i < full_total; ++i) {
            uint16_t cid = hidden[i];
            if (cid != TOKEN_CARD_ID && cid < db_.cards.size() && db_.cards[cid].is_secret()) {
                sec_indices[sec_cnt++] = i;
            }
        }
        det.rng.shuffle(sec_indices.data(), sec_cnt);
        std::array<bool, MAX_HIDDEN> used{};
        std::size_t picked = 0;
        for (std::size_t k = 0; k < sec_cnt && picked < s_sz; ++k) {
            std::size_t idx = sec_indices[k];
            uint16_t cid = hidden[idx];
            bool dup = false;
            for (std::size_t p = 0; p < picked; ++p) {
                if (ops.secrets[p] == cid) { dup = true; break; }
            }
            if (!dup) {
                ops.secrets[picked++] = cid;
                used[idx] = true;
            }
        }
        if (picked == s_sz) {
            std::size_t write_idx = 0;
            for (std::size_t i = 0; i < full_total; ++i) {
                if (!used[i]) hidden[write_idx++] = hidden[i];
            }
            total = write_idx;
        }
    }
    if (h_sz == 0 || d_sz == 0) {
        for (std::size_t i = 0; i < h_sz && i < total; ++i) ops.hand[i] = hidden[i];
        for (std::size_t i = 0; i < d_sz && (h_sz + i) < total; ++i) ops.deck[i] = hidden[h_sz + i];
        det.rng.shuffle(ops.deck.data(), ops.deck_size);
        return det;
    }

    // Efraimidis-Spirakis (2006) 无放回加权采样：仅基于公开信号计算留手先验权重
    struct WeightedCard {
        uint16_t card_id;
        double key; // -ln(u) / weight，越小越优先留在对手手牌中
    };
    std::array<WeightedCard, MAX_HIDDEN> pool{};
    for (std::size_t i = 0; i < total; ++i) {
        uint16_t cid = hidden[i];
        double w = 1.0;
        if (cid != TOKEN_CARD_ID && cid < db_.cards.size()) {
            const CardDef& cd = db_.cards[cid];
            if (state.turn_number <= 2) {
                // 起手调度先验：低费曲线卡略易留手，高费卡略易换回牌库
                if (cd.cost <= 2) w *= 1.35;
                else if (cd.cost >= 5) w *= 0.65;
            } else {
                // 中后期留手存活率：超当前法力上限的牌更可能滞留手牌；上回合有空余费用与场面却未打出的随从概率下调
                if (cd.cost > ops.max_mana) {
                    w *= 1.65;
                } else if (cd.cost <= ops.last_turn_unspent_mana && cd.type == CardType::Minion &&
                           ops.board_size < db_.rules.max_board) {
                    w *= 0.45;
                } else if (cd.type == CardType::Spell) {
                    w *= 1.25;
                }
            }
        }
        // u in (0, 1]
        double u = (static_cast<double>(det.rng.next_u64() >> 11) + 0.5) / 9007199254740992.0;
        pool[i] = WeightedCard{cid, -std::log(u) / w};
    }

    std::nth_element(pool.begin(), pool.begin() + static_cast<std::ptrdiff_t>(h_sz),
                     pool.begin() + static_cast<std::ptrdiff_t>(total),
                     [](const WeightedCard& a, const WeightedCard& b) { return a.key < b.key; });

    for (std::size_t i = 0; i < h_sz; ++i) ops.hand[i] = pool[i].card_id;
    for (std::size_t i = 0; i < d_sz; ++i) ops.deck[i] = pool[h_sz + i].card_id;
    det.rng.shuffle(ops.deck.data(), ops.deck_size);
    return det;
}

Action GameEngine::select_rollout_action(const GameState& state, const ActionList& legal, Rng& rng) const {
    return select_rollout_action_span(state, std::span<const Action>(legal.data(), legal.size()), rng);
}

Action GameEngine::select_rollout_action(const GameState& state, const std::vector<Action>& legal, Rng& rng) const {
    return select_rollout_action_span(state, std::span<const Action>(legal.data(), legal.size()), rng);
}

Action GameEngine::select_rollout_action_span(const GameState& state, std::span<const Action> legal, Rng& rng) const {
    if (legal.size() <= 1) {
        return legal.empty() ? Action{ActionType::EndTurn, 0, TARGET_NONE, TOKEN_CARD_ID} : legal[0];
    }
    uint8_t me = state.current_player;
    uint8_t opp = static_cast<uint8_t>(1 - me);
    const auto& ps = state.players[me];
    const auto& ops = state.players[opp];
    int opp_ehp = static_cast<int>(ops.hero_hp) + static_cast<int>(ops.armor);

    // 1. 零拷贝立即斩杀检查（仅在对手无暗置奥秘时触发，避免撞死在 on_enemy_attack 奥秘上）
    if (ops.secret_size == 0) {
        for (const auto& act : legal) {
            if (act.type == ActionType::AttackHero && act.src_idx < ps.board_size) {
                if (static_cast<int>(effective_minion_atk(state, me, act.src_idx)) >= opp_ehp) return act;
            }
        }
    }

    // 2. 15% 轻度探索（避免 Rollout 陷入完全确定性盲区），且避免空过
    if (rng.next_uint(7) == 0) {
        Action rnd = legal[rng.next_uint(static_cast<uint32_t>(legal.size()))];
        if (rnd.type != ActionType::EndTurn || legal.size() == 1) return rnd;
    }

    // 预检手牌是否存在“再多 1 费即可打出单卡或两卡连出”的组合，供硬币/调和纪律判断
    bool has_plus1_card = false;
    uint8_t avail_mana = static_cast<uint8_t>(ps.mana + 1);
    for (uint8_t i = 0; i < ps.hand_size && !has_plus1_card; ++i) {
        uint16_t cid = ps.hand[i];
        if (cid == TOKEN_CARD_ID || cid >= db_.cards.size()) continue;
        const auto& cd = db_.cards[cid];
        uint8_t c1 = effective_card_cost(state, me, cid);
        uint8_t eff = (cd.type == CardType::Spell) ? static_cast<uint8_t>(avail_mana + ps.spell_mana) : avail_mana;
        if (c1 == eff) { has_plus1_card = true; break; }
        for (uint8_t j = static_cast<uint8_t>(i + 1); j < ps.hand_size; ++j) {
            uint16_t cid2 = ps.hand[j];
            if (cid2 == TOKEN_CARD_ID || cid2 >= db_.cards.size()) continue;
            uint8_t pair_cost = static_cast<uint8_t>(c1 + effective_card_cost(state, me, cid2));
            if (pair_cost == avail_mana && pair_cost > ps.mana) { has_plus1_card = true; break; }
        }
    }

    double best_score = -1e9;
    Action best = legal[0];
    for (const auto& act : legal) {
        double sc = 0.0;
        switch (act.type) {
            case ActionType::AttackMinion: {
                if (act.src_idx < ps.board_size && act.dst_idx < ops.board_size) {
                    const auto& my = ps.board[act.src_idx];
                    const auto& en = ops.board[act.dst_idx];
                    int16_t my_atk = effective_minion_atk(state, me, act.src_idx);
                    int16_t my_hp = effective_minion_hp(state, me, act.src_idx);
                    int16_t en_atk = effective_minion_atk(state, opp, act.dst_idx);
                    int16_t en_hp = effective_minion_hp(state, opp, act.dst_idx);
                    bool my_ds = (my.keywords & Keyword::DivineShield) != 0;
                    bool en_ds = (en.keywords & Keyword::DivineShield) != 0;
                    bool my_dt = (my.keywords & Keyword::Deathtouch) != 0;
                    bool en_dt = (en.keywords & Keyword::Deathtouch) != 0;
                    bool en_taunt = (en.keywords & Keyword::Taunt) != 0;
                    bool kills_en = !en_ds && (my_atk >= en_hp || (my_dt && my_atk > 0));
                    bool my_dies = !my_ds && (en_atk >= my_hp || (en_dt && en_atk > 0));
                    double en_val = en_atk * 1.4 + en_hp * 0.9 + (en_taunt ? 2.2 : 0.0);
                    double my_val = my_atk * 1.3 + my_hp * 0.85;
                    if (kills_en && !my_dies) {
                        sc = 9.5 + en_val;
                    } else if (kills_en && my_dies) {
                        sc = 3.5 + (en_val - my_val * 0.9);
                    } else if (en_ds && !my_dies) {
                        sc = 5.0 + en_atk * 0.5;
                    } else if (!kills_en && my_dies) {
                        sc = -4.5;
                    } else {
                        sc = 0.5 + my_atk * 0.4 - en_atk * 0.5;
                    }
                    if ((my.keywords & Keyword::Lifesteal) != 0 && ps.hero_hp < ps.max_hero_hp) sc += 1.6;
                    if ((my.keywords & Keyword::Trample) != 0 && kills_en && my_atk > en_hp) {
                        sc += static_cast<double>(my_atk - en_hp) * 0.8;
                    }
                }
                break;
            }
            case ActionType::AttackHero: {
                if (act.src_idx < ps.board_size) {
                    const auto& my = ps.board[act.src_idx];
                    int16_t my_atk = effective_minion_atk(state, me, act.src_idx);
                    sc = 5.8 + my_atk * 1.15;
                    if (opp_ehp <= my_atk * 2) sc += 3.5;
                    if ((my.keywords & Keyword::Lifesteal) != 0 && ps.hero_hp < ps.max_hero_hp) sc += 1.8;
                }
                break;
            }
            case ActionType::PlayCard: {
                if (act.card_id != TOKEN_CARD_ID && act.card_id < db_.cards.size()) {
                    const auto& cd = db_.cards[act.card_id];
                    uint8_t eff_c = effective_card_cost(state, me, act.card_id);
                    sc = 4.8 + eff_c * 1.35;
                    if (cd.type == CardType::Minion) {
                        sc += (cd.atk + cd.hp) * 0.45;
                        if (cd.keywords != Keyword::None) sc += 1.2;
                        if (cd.aura_ally_atk > 0 || cd.aura_ally_hp > 0 || cd.aura_spell_cost_delta < 0) sc += 1.5;
                    } else if (cd.is_secret()) {
                        sc += 2.2;
                    } else {
                        if (act.dst_idx < ops.board_size) {
                            const auto& en = ops.board[act.dst_idx];
                            int16_t en_atk = effective_minion_atk(state, opp, act.dst_idx);
                            sc += 2.2 + en_atk * 0.8 + ((en.keywords & Keyword::Taunt) ? 1.5 : 0.0);
                        } else if (act.dst_idx == TARGET_ENEMY_HERO) {
                            sc += (opp_ehp <= 7) ? 5.0 : 1.5;
                        } else {
                            sc += 1.8;
                        }
                    }
                }
                break;
            }
            case ActionType::EvolveMinion:
                sc = (ops.board_size > 0) ? 8.0 : 6.0;
                break;
            case ActionType::UseHeroPower:
                sc = 3.0;
                break;
            case ActionType::UseBonusMana:
                sc = has_plus1_card ? 5.8 : -1.8;
                break;
            case ActionType::DiscardForMana:
                sc = (has_plus1_card && ps.hand_size >= 3) ? 2.6 : -3.5;
                break;
            case ActionType::EndTurn:
                sc = -1.2;
                break;
        }
        // 极小随机扰动打平并保持模拟多样性
        sc += static_cast<double>(rng.next_u64() >> 11) * (0.35 / 9007199254740992.0);
        if (sc > best_score) {
            best_score = sc;
            best = act;
        }
    }
    return best;
}

std::array<double, NUM_HEURISTIC_FEATURES> GameEngine::extract_heuristic_features(const GameState& state, uint8_t player) const {
    const auto& rules = db_.rules;
    bool alt = (rules.turn_mode == TurnMode::Alternating);
    double hp_scale = std::clamp(20.0 / std::max<double>(1.0, static_cast<double>(rules.hero_hp)), 0.5, 2.0);
    auto side_feats = [&](uint8_t side) -> std::array<double, NUM_HEURISTIC_FEATURES> {
        std::array<double, NUM_HEURISTIC_FEATURES> f{};
        const auto& ps = state.players[side];
        double active_mana = (alt && state.round_passed[side]) ? 0.0 : static_cast<double>(ps.mana);
        if (alt && state.first_pass_claimed && state.next_round_first_player == side) {
            active_mana += 1.4; // 1.4 * 0.25 = 0.35，与 v2.4.1 先手宣告权完全等价
        }
        f[0] = static_cast<double>(ps.hero_hp) * hp_scale;
        f[1] = static_cast<double>(ps.armor) * hp_scale;
        f[2] = static_cast<double>(ps.hand_size);
        f[3] = active_mana;
        f[4] = (rules.max_spell_mana > 0) ? static_cast<double>(ps.spell_mana) : 0.0;
        f[5] = (rules.evolve_points > 0 || rules.second_player_extra_evolve > 0)
                   ? static_cast<double>(ps.evolve_points) : 0.0;
        f[6] = ps.has_bonus_mana_coin ? 1.0 : 0.0;

        int natural_t = (alt || side == 0 || state.current_player == 1)
            ? static_cast<int>(state.turn_number)
            : std::max(0, static_cast<int>(state.turn_number) - 1);
        int natural_cap = std::min<int>(natural_t, rules.max_mana);
        int excess_ramp = std::max(0, static_cast<int>(ps.max_mana) - natural_cap);
        if (excess_ramp > 0 && rules.max_mana > 0) {
            double decay = std::max(0.0, static_cast<double>(rules.max_mana - natural_cap)) /
                           static_cast<double>(rules.max_mana);
            f[7] = static_cast<double>(excess_ramp) * decay;
        }
        for (uint8_t i = 0; i < ps.board_size; ++i) {
            const auto& m = ps.board[i];
            f[8] += static_cast<double>(effective_minion_atk(state, side, i));
            f[9] += static_cast<double>(std::max<int16_t>(0, effective_minion_hp(state, side, i)));
            double kw = 0.0;
            if ((m.keywords & Keyword::Taunt) != 0) kw += 1.2;
            if ((m.keywords & Keyword::Lifesteal) != 0) kw += 1.5;
            if ((m.keywords & Keyword::DivineShield) != 0) kw += 1.5;
            if ((m.keywords & Keyword::Deathtouch) != 0) kw += 1.8;
            if ((m.keywords & Keyword::Trample) != 0) kw += 0.8;
            if (m.frozen) kw -= 1.5;
            if (m.card_id != TOKEN_CARD_ID && m.card_id < db_.cards.size()) {
                const auto& cd = db_.cards[m.card_id];
                kw += cd.aura_ally_atk * 1.5 + cd.aura_ally_hp * 1.2 - cd.aura_spell_cost_delta * 1.5;
            }
            f[10] += kw;
        }
        f[11] = static_cast<double>(ps.secret_size);
        return f;
    };
    auto fp = side_feats(player);
    auto fo = side_feats(static_cast<uint8_t>(1 - player));
    std::array<double, NUM_HEURISTIC_FEATURES> diff{};
    for (std::size_t i = 0; i < NUM_HEURISTIC_FEATURES; ++i) diff[i] = fp[i] - fo[i];
    return diff;
}

double GameEngine::evaluate_heuristic(const GameState& state, uint8_t player) const {
    if (state.game_over) {
        if (state.winner == player) return 1.0;
        if (state.winner == -1) return 0.5;
        return 0.0;
    }
    auto feats = extract_heuristic_features(state, player);
    double diff = 0.0;
    for (std::size_t i = 0; i < NUM_HEURISTIC_FEATURES; ++i) {
        diff += weights_.w[i] * feats[i];
    }
    return 1.0 / (1.0 + std::exp(-diff * weights_.scale));
}

} // namespace verideck
