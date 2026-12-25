#include "verideck/dsl_parser.hpp"
#include "verideck/state.hpp"
#include <cctype>
#include <fstream>
#include <limits>
#include <set>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace verideck {

namespace {

enum class TokenKind {
    Ident, String, Number,
    LBrace, RBrace, LBracket, RBracket, LParen, RParen,
    Colon, Comma, Le, Ge, AndAnd, OrOr,
    Eof
};

struct Token {
    TokenKind kind = TokenKind::Eof;
    std::string text;
    int line = 1;
};

class Lexer {
public:
    explicit Lexer(const std::string& src) : src_(src) {}

    std::vector<Token> tokenize() {
        std::vector<Token> tokens;
        while (pos_ < src_.size()) {
            skip_ws_and_comments();
            if (pos_ >= src_.size()) break;

            char c = src_[pos_];
            int start_line = line_;

            if (c == '{') { tokens.push_back({TokenKind::LBrace, "{", start_line}); ++pos_; continue; }
            if (c == '}') { tokens.push_back({TokenKind::RBrace, "}", start_line}); ++pos_; continue; }
            if (c == '[') { tokens.push_back({TokenKind::LBracket, "[", start_line}); ++pos_; continue; }
            if (c == ']') { tokens.push_back({TokenKind::RBracket, "]", start_line}); ++pos_; continue; }
            if (c == '(') { tokens.push_back({TokenKind::LParen, "(", start_line}); ++pos_; continue; }
            if (c == ')') { tokens.push_back({TokenKind::RParen, ")", start_line}); ++pos_; continue; }
            if (c == ':') { tokens.push_back({TokenKind::Colon, ":", start_line}); ++pos_; continue; }
            if (c == ',') { tokens.push_back({TokenKind::Comma, ",", start_line}); ++pos_; continue; }

            if (c == '<' && pos_ + 1 < src_.size() && src_[pos_ + 1] == '=') {
                tokens.push_back({TokenKind::Le, "<=", start_line});
                pos_ += 2;
                continue;
            }
            if (c == '>' && pos_ + 1 < src_.size() && src_[pos_ + 1] == '=') {
                tokens.push_back({TokenKind::Ge, ">=", start_line});
                pos_ += 2;
                continue;
            }
            if (c == '&' && pos_ + 1 < src_.size() && src_[pos_ + 1] == '&') {
                tokens.push_back({TokenKind::AndAnd, "&&", start_line});
                pos_ += 2;
                continue;
            }
            if (c == '|' && pos_ + 1 < src_.size() && src_[pos_ + 1] == '|') {
                tokens.push_back({TokenKind::OrOr, "||", start_line});
                pos_ += 2;
                continue;
            }

            if (c == '"') {
                ++pos_;
                std::string val;
                while (pos_ < src_.size() && src_[pos_] != '"') {
                    if (src_[pos_] == '\n' || src_[pos_] == '\r') {
                        throw std::runtime_error("DSL error (line " + std::to_string(start_line) +
                                                 "): string literal cannot span multiple lines");
                    }
                    val.push_back(src_[pos_++]);
                }
                if (pos_ >= src_.size()) {
                    throw std::runtime_error("DSL error (line " + std::to_string(start_line) + "): unterminated string");
                }
                ++pos_;
                tokens.push_back({TokenKind::String, std::move(val), start_line});
                continue;
            }

            if (std::isdigit(static_cast<unsigned char>(c)) ||
                ((c == '-' || c == '+') && pos_ + 1 < src_.size() &&
                 std::isdigit(static_cast<unsigned char>(src_[pos_ + 1])))) {
                std::string num;
                num.push_back(src_[pos_++]);
                while (pos_ < src_.size() && std::isdigit(static_cast<unsigned char>(src_[pos_]))) {
                    num.push_back(src_[pos_++]);
                }
                tokens.push_back({TokenKind::Number, std::move(num), start_line});
                continue;
            }

            if (std::isalpha(static_cast<unsigned char>(c)) || c == '_') {
                std::string id;
                while (pos_ < src_.size() &&
                       (std::isalnum(static_cast<unsigned char>(src_[pos_])) || src_[pos_] == '_')) {
                    id.push_back(src_[pos_++]);
                }
                tokens.push_back({TokenKind::Ident, std::move(id), start_line});
                continue;
            }

            throw std::runtime_error("DSL error (line " + std::to_string(start_line) +
                                     "): unexpected character '" + std::string(1, c) + "'");
        }
        tokens.push_back({TokenKind::Eof, "", line_});
        return tokens;
    }

private:
    void skip_ws_and_comments() {
        while (pos_ < src_.size()) {
            char c = src_[pos_];
            if (c == ' ' || c == '\t' || c == '\r') ++pos_;
            else if (c == '\n') { ++pos_; ++line_; }
            else if (c == '/' && pos_ + 1 < src_.size() && src_[pos_ + 1] == '/') {
                pos_ += 2;
                while (pos_ < src_.size() && src_[pos_] != '\n') ++pos_;
            } else if (c == '#') {
                while (pos_ < src_.size() && src_[pos_] != '\n') ++pos_;
            } else break;
        }
    }

    const std::string& src_;
    std::size_t pos_ = 0;
    int line_ = 1;
};

class Parser {
public:
    explicit Parser(std::vector<Token> tokens) : tokens_(std::move(tokens)) {}

    CardDatabase parse() {
        CardDatabase db;
        std::set<std::string> seen_names;
        while (!check(TokenKind::Eof)) {
            const Token& tok = expect(TokenKind::Ident, "expected 'game' or 'card'");
            if (tok.text == "game") {
                parse_game_block(db.rules);
            } else if (tok.text == "card") {
                CardDef card = parse_card_block(db);
                if (!seen_names.insert(card.name).second) {
                    error(tok, "duplicate card name '" + card.name + "'");
                }
                card.id = static_cast<uint16_t>(db.cards.size());
                db.cards.push_back(std::move(card));
            } else {
                error(tok, "unknown top-level block '" + tok.text + "'");
            }
        }
        if (db.cards.empty()) {
            throw std::runtime_error("DSL error: ruleset must define at least one card");
        }
        if (db.rules.discard_for_mana > 0 && db.rules.max_discards_per_turn == 0) {
            db.rules.max_discards_per_turn = 2;
        }
        return db;
    }

private:
    const Token& peek() const { return tokens_[pos_]; }
    bool check(TokenKind kind) const { return peek().kind == kind; }
    bool match(TokenKind kind) { if (check(kind)) { ++pos_; return true; } return false; }

    const Token& expect(TokenKind kind, const std::string& msg) {
        if (!check(kind)) error(peek(), msg);
        return tokens_[pos_++];
    }

    [[noreturn]] void error(const Token& tok, const std::string& msg) const {
        throw std::runtime_error("DSL syntax error at line " + std::to_string(tok.line) +
                                 " (near '" + tok.text + "'): " + msg);
    }

    int16_t parse_int(int min_val = std::numeric_limits<int16_t>::min(),
                      int max_val = std::numeric_limits<int16_t>::max(),
                      const std::string& field_name = "integer") {
        const Token& tok = expect(TokenKind::Number, "expected integer");
        long long parsed = 0;
        try {
            parsed = std::stoll(tok.text);
        } catch (...) {
            error(tok, "integer overflow for " + field_name);
        }
        if (parsed < min_val || parsed > max_val) {
            error(tok, field_name + " out of range [" + std::to_string(min_val) +
                       ", " + std::to_string(max_val) + "]");
        }
        return static_cast<int16_t>(parsed);
    }

    void parse_game_block(GameRules& rules) {
        expect(TokenKind::LBrace, "expected '{'");
        while (!check(TokenKind::RBrace) && !check(TokenKind::Eof)) {
            const Token& key = expect(TokenKind::Ident, "expected game rule key");
            expect(TokenKind::Colon, "expected ':'");
            if (key.text == "hero_hp") rules.hero_hp = parse_int(1, 1000, "hero_hp");
            else if (key.text == "starting_hand") rules.starting_hand = static_cast<uint8_t>(parse_int(0, static_cast<int>(MAX_HAND_SIZE), "starting_hand"));
            else if (key.text == "max_hand") rules.max_hand = static_cast<uint8_t>(parse_int(1, static_cast<int>(MAX_HAND_SIZE), "max_hand"));
            else if (key.text == "max_board") rules.max_board = static_cast<uint8_t>(parse_int(1, static_cast<int>(MAX_BOARD_SIZE), "max_board"));
            else if (key.text == "max_mana") rules.max_mana = static_cast<uint8_t>(parse_int(1, 20, "max_mana"));
            else if (key.text == "second_player_extra_draw") rules.second_player_extra_draw = static_cast<uint8_t>(parse_int(0, 5, "second_player_extra_draw"));
            else if (key.text == "second_player_bonus_mana") rules.second_player_bonus_mana = static_cast<uint8_t>(parse_int(0, 5, "second_player_bonus_mana"));
            else if (key.text == "max_turns") rules.max_turns = static_cast<uint16_t>(parse_int(1, 500, "max_turns"));
            else if (key.text == "max_trigger_depth") rules.max_trigger_depth = static_cast<uint8_t>(parse_int(1, 200, "max_trigger_depth"));
            else if (key.text == "turn_mode") {
                const Token& val = expect(TokenKind::Ident, "expected 'standard' or 'alternating'");
                if (val.text == "standard") rules.turn_mode = TurnMode::Standard;
                else if (val.text == "alternating") rules.turn_mode = TurnMode::Alternating;
                else error(val, "unknown turn_mode '" + val.text + "'");
            } else if (key.text == "discard_for_mana") {
                rules.discard_for_mana = static_cast<uint8_t>(parse_int(0, 3, "discard_for_mana"));
            } else if (key.text == "max_discards_per_turn") {
                rules.max_discards_per_turn = static_cast<uint8_t>(parse_int(1, 10, "max_discards_per_turn"));
            } else if (key.text == "max_factions") {
                rules.max_factions = static_cast<uint8_t>(parse_int(0, 6, "max_factions"));
            } else if (key.text == "max_spell_mana") {
                rules.max_spell_mana = static_cast<uint8_t>(parse_int(0, 10, "max_spell_mana"));
            } else if (key.text == "evolve_points") {
                rules.evolve_points = static_cast<uint8_t>(parse_int(0, 5, "evolve_points"));
            } else if (key.text == "evolve_unlock_turn") {
                rules.evolve_unlock_turn = static_cast<uint8_t>(parse_int(1, 20, "evolve_unlock_turn"));
            } else if (key.text == "second_player_extra_evolve") {
                rules.second_player_extra_evolve = static_cast<uint8_t>(parse_int(0, 3, "second_player_extra_evolve"));
            } else if (key.text == "hero_power_cost") {
                rules.hero_power_cost = static_cast<uint8_t>(parse_int(0, 10, "hero_power_cost"));
            } else if (key.text == "hero_power") {
                rules.hero_power = parse_trigger_block(false);
            } else error(key, "unknown game rule '" + key.text + "'");
            match(TokenKind::Comma);
        }
        expect(TokenKind::RBrace, "expected '}'");
    }

    bool program_uses_target(const BytecodeProgram& prog) const {
        for (const auto& inst : prog) {
            if (inst.op == OpCode::DamageTarget || inst.op == OpCode::HealTarget ||
                inst.op == OpCode::BuffTarget || inst.op == OpCode::DestroyTarget ||
                inst.op == OpCode::FreezeTarget) {
                return true;
            }
        }
        return false;
    }

    static bool program_uses_counter(const BytecodeProgram& prog) {
        for (const auto& inst : prog) {
            if (inst.op == OpCode::CounterSpell) return true;
        }
        return false;
    }

    CardDef parse_card_block(CardDatabase& db) {
        CardDef card;
        const Token& name_tok = expect(TokenKind::String, "expected card name string");
        if (name_tok.text.empty()) error(name_tok, "card name cannot be empty");
        card.name = name_tok.text;
        expect(TokenKind::LBrace, "expected '{'");

        bool hp_set = false;
        bool faction_set = false;
        bool secret_trigger_set = false;
        bool secret_effect_set = false;
        std::array<bool, static_cast<size_t>(TriggerType::Count)> trigger_seen{};
        while (!check(TokenKind::RBrace) && !check(TokenKind::Eof)) {
            const Token& key = expect(TokenKind::Ident, "expected card property");
            expect(TokenKind::Colon, "expected ':'");

            if (key.text == "type") {
                const Token& val = expect(TokenKind::Ident, "expected 'minion' or 'spell'");
                if (val.text == "minion") card.type = CardType::Minion;
                else if (val.text == "spell") card.type = CardType::Spell;
                else error(val, "unknown card type '" + val.text + "'");
            } else if (key.text == "target") {
                const Token& val = expect(TokenKind::Ident, "expected target spec");
                if (val.text == "none") card.target_spec = TargetSpec::None;
                else if (val.text == "enemy_any") card.target_spec = TargetSpec::EnemyAny;
                else if (val.text == "enemy_minion") card.target_spec = TargetSpec::EnemyMinion;
                else if (val.text == "friendly_minion") card.target_spec = TargetSpec::FriendlyMinion;
                else error(val, "unknown target spec '" + val.text + "'");
            } else if (key.text == "cost") {
                card.cost = static_cast<uint8_t>(parse_int(0, 20, "cost"));
            } else if (key.text == "atk") {
                card.atk = parse_int(0, 100, "atk");
            } else if (key.text == "hp") {
                card.hp = parse_int(1, 100, "hp");
                hp_set = true;
            } else if (key.text == "aura_ally_atk") {
                card.aura_ally_atk = parse_int(-10, 10, "aura_ally_atk");
            } else if (key.text == "aura_ally_hp") {
                card.aura_ally_hp = parse_int(-10, 10, "aura_ally_hp");
            } else if (key.text == "aura_spell_cost_delta") {
                card.aura_spell_cost_delta = parse_int(-10, 10, "aura_spell_cost_delta");
            } else if (key.text == "secret_trigger") {
                if (secret_trigger_set) error(key, "duplicate secret_trigger field in card '" + card.name + "'");
                secret_trigger_set = true;
                const Token& val = expect(TokenKind::Ident, "expected secret trigger");
                if (val.text == "on_enemy_spell") card.secret_trigger = SecretTrigger::OnEnemySpell;
                else if (val.text == "on_enemy_attack") card.secret_trigger = SecretTrigger::OnEnemyAttack;
                else if (val.text == "on_enemy_play_minion") card.secret_trigger = SecretTrigger::OnEnemyPlayMinion;
                else error(val, "unknown secret_trigger '" + val.text + "'");
            } else if (key.text == "secret_effect") {
                if (secret_effect_set) error(key, "duplicate secret_effect block in card '" + card.name + "'");
                secret_effect_set = true;
                card.secret_effect = parse_trigger_block(true, true);
            } else if (key.text == "faction") {
                if (faction_set) error(key, "duplicate faction field in card '" + card.name + "'");
                faction_set = true;
                if (check(TokenKind::String)) {
                    card.faction_id = db.intern_faction(expect(TokenKind::String, "expected faction name").text);
                } else {
                    card.faction_id = db.intern_faction(expect(TokenKind::Ident, "expected faction name").text);
                }
            } else if (key.text == "keywords") {
                expect(TokenKind::LBracket, "expected '['");
                while (!check(TokenKind::RBracket) && !check(TokenKind::Eof)) {
                    const Token& kw = expect(TokenKind::Ident, "expected keyword");
                    if (kw.text == "taunt") card.keywords |= Keyword::Taunt;
                    else if (kw.text == "rush") card.keywords |= Keyword::Rush;
                    else if (kw.text == "charge") card.keywords |= Keyword::Charge;
                    else if (kw.text == "lifesteal") card.keywords |= Keyword::Lifesteal;
                    else if (kw.text == "divine_shield") card.keywords |= Keyword::DivineShield;
                    else if (kw.text == "deathtouch") card.keywords |= Keyword::Deathtouch;
                    else if (kw.text == "trample") card.keywords |= Keyword::Trample;
                    else error(kw, "unknown keyword '" + kw.text + "'");
                    match(TokenKind::Comma);
                }
                expect(TokenKind::RBracket, "expected ']'");
            } else if (key.text == "on_play") {
                size_t idx = static_cast<size_t>(TriggerType::OnPlay);
                if (trigger_seen[idx]) error(key, "duplicate on_play block in card '" + card.name + "'");
                trigger_seen[idx] = true;
                card.triggers[idx] = parse_trigger_block(true, false);
            } else if (key.text == "on_death") {
                size_t idx = static_cast<size_t>(TriggerType::OnDeath);
                if (trigger_seen[idx]) error(key, "duplicate on_death block in card '" + card.name + "'");
                trigger_seen[idx] = true;
                card.triggers[idx] = parse_trigger_block(false, false);
            } else if (key.text == "on_turn_start") {
                size_t idx = static_cast<size_t>(TriggerType::OnTurnStart);
                if (trigger_seen[idx]) error(key, "duplicate on_turn_start block in card '" + card.name + "'");
                trigger_seen[idx] = true;
                card.triggers[idx] = parse_trigger_block(false, false);
            } else if (key.text == "on_turn_end") {
                size_t idx = static_cast<size_t>(TriggerType::OnTurnEnd);
                if (trigger_seen[idx]) error(key, "duplicate on_turn_end block in card '" + card.name + "'");
                trigger_seen[idx] = true;
                card.triggers[idx] = parse_trigger_block(false, false);
            } else if (key.text == "on_attack") {
                size_t idx = static_cast<size_t>(TriggerType::OnAttack);
                if (trigger_seen[idx]) error(key, "duplicate on_attack block in card '" + card.name + "'");
                trigger_seen[idx] = true;
                card.triggers[idx] = parse_trigger_block(false, false);
            } else {
                error(key, "unknown card field '" + key.text + "'");
            }
            match(TokenKind::Comma);
        }
        expect(TokenKind::RBrace, "expected '}'");

        if (card.type == CardType::Minion && (!hp_set || card.hp <= 0)) {
            error(name_tok, "minion card '" + card.name + "' must specify hp >= 1");
        }
        if ((card.aura_ally_atk != 0 || card.aura_ally_hp != 0 || card.aura_spell_cost_delta != 0) &&
            card.type != CardType::Minion) {
            error(name_tok, "aura fields are only valid on minion card '" + card.name + "'");
        }
        if (secret_trigger_set || secret_effect_set) {
            if (card.type != CardType::Spell) {
                error(name_tok, "secret card '" + card.name + "' must have type: spell");
            }
            if (!secret_trigger_set || !secret_effect_set || card.secret_effect.empty()) {
                error(name_tok, "secret card '" + card.name + "' must specify both secret_trigger and non-empty secret_effect");
            }
            if (card.target_spec != TargetSpec::None) {
                error(name_tok, "secret card '" + card.name + "' cannot declare a cast target");
            }
            if (card.secret_trigger == SecretTrigger::OnEnemySpell && program_uses_target(card.secret_effect)) {
                error(name_tok, "secret card '" + card.name + "' with on_enemy_spell cannot reference 'target'");
            }
            if (card.secret_trigger != SecretTrigger::OnEnemySpell && program_uses_counter(card.secret_effect)) {
                error(name_tok, "counter_spell() in card '" + card.name + "' requires secret_trigger: on_enemy_spell");
            }
        }
        if (card.target_spec == TargetSpec::None &&
            program_uses_target(card.triggers[static_cast<size_t>(TriggerType::OnPlay)])) {
            error(name_tok, "card '" + card.name + "' uses 'target' in on_play without declaring a target spec");
        }
        return card;
    }

    int16_t parse_player_arg() {
        const Token& t = expect(TokenKind::Ident, "expected 'self' or 'enemy'");
        if (t.text == "self") return 0;
        if (t.text == "enemy") return 1;
        error(t, "unknown player selector '" + t.text + "'");
    }

    CondCode parse_condition() {
        const Token& lhs = expect(TokenKind::Ident, "expected condition variable");
        bool is_le = false;
        if (match(TokenKind::Le)) {
            is_le = true;
        } else if (match(TokenKind::Ge)) {
            is_le = false;
        } else {
            error(peek(), "expected '<=' or '>=' in condition");
        }

        if (lhs.text == "self_hp") return is_le ? CondCode::SelfHpLe : CondCode::SelfHpGe;
        if (lhs.text == "enemy_hp") return is_le ? CondCode::EnemyHpLe : CondCode::EnemyHpGe;
        if (lhs.text == "self_board") return is_le ? CondCode::SelfBoardLe : CondCode::SelfBoardGe;
        if (lhs.text == "enemy_board") return is_le ? CondCode::EnemyBoardLe : CondCode::EnemyBoardGe;
        if (lhs.text == "hand_count") return is_le ? CondCode::HandCountLe : CondCode::HandCountGe;
        if (lhs.text == "mana_left") return is_le ? CondCode::ManaLeftLe : CondCode::ManaLeftGe;
        if (lhs.text == "graveyard") return is_le ? CondCode::GraveyardLe : CondCode::GraveyardGe;
        if (lhs.text == "turn") return is_le ? CondCode::TurnLe : CondCode::TurnGe;
        if (lhs.text == "armor") return is_le ? CondCode::ArmorLe : CondCode::ArmorGe;
        error(lhs, "unknown condition variable '" + lhs.text + "'");
    }

    void parse_statements(BytecodeProgram& prog, bool allow_target, bool allow_counter = false) {
        while (!check(TokenKind::RBrace) && !check(TokenKind::Eof)) {
            const Token& fn = expect(TokenKind::Ident, "expected statement or 'if'");
            if (fn.text == "if") {
                expect(TokenKind::LParen, "expected '(' after 'if'");
                struct AtomCond { CondCode cond; int16_t threshold; };
                std::vector<std::vector<AtomCond>> or_clauses;
                do {
                    std::vector<AtomCond> and_terms;
                    do {
                        CondCode c = parse_condition();
                        int16_t th = parse_int(-100, 1000, "condition threshold");
                        and_terms.push_back({c, th});
                    } while (match(TokenKind::AndAnd));
                    or_clauses.push_back(std::move(and_terms));
                } while (match(TokenKind::OrOr));
                expect(TokenKind::RParen, "expected ')' after condition");
                expect(TokenKind::LBrace, "expected '{' after if(...)");

                std::vector<std::size_t> jump_to_body;
                std::vector<std::size_t> jump_to_after;

                for (std::size_t ci = 0; ci < or_clauses.size(); ++ci) {
                    const auto& clause = or_clauses[ci];
                    bool is_last_clause = (ci + 1 == or_clauses.size());
                    std::vector<std::size_t> jump_to_next_clause;
                    for (std::size_t ai = 0; ai < clause.size(); ++ai) {
                        bool is_last_atom = (ai + 1 == clause.size());
                        const auto& atom = clause[ai];
                        if (!is_last_atom) {
                            std::size_t idx = prog.size();
                            prog.push_back({OpCode::JumpIfFalse, static_cast<int16_t>(atom.cond), atom.threshold, 0});
                            if (is_last_clause) jump_to_after.push_back(idx);
                            else jump_to_next_clause.push_back(idx);
                        } else if (!is_last_clause) {
                            std::size_t idx = prog.size();
                            prog.push_back({OpCode::JumpIfTrue, static_cast<int16_t>(atom.cond), atom.threshold, 0});
                            jump_to_body.push_back(idx);
                        } else {
                            std::size_t idx = prog.size();
                            prog.push_back({OpCode::JumpIfFalse, static_cast<int16_t>(atom.cond), atom.threshold, 0});
                            jump_to_after.push_back(idx);
                        }
                    }
                    std::size_t next_clause_pos = prog.size();
                    for (std::size_t idx : jump_to_next_clause) {
                        prog[idx].arg2 = static_cast<int16_t>(next_clause_pos - idx - 1);
                    }
                }

                std::size_t body_start = prog.size();
                for (std::size_t idx : jump_to_body) {
                    prog[idx].arg2 = static_cast<int16_t>(body_start - idx - 1);
                }

                parse_statements(prog, allow_target, allow_counter);
                expect(TokenKind::RBrace, "expected '}' to close if block");

                std::size_t after_body = prog.size();
                for (std::size_t idx : jump_to_after) {
                    prog[idx].arg2 = static_cast<int16_t>(after_body - idx - 1);
                }
                match(TokenKind::Comma);
                continue;
            }

            expect(TokenKind::LParen, "expected '(' after action name");
            if (fn.text == "damage") {
                const Token& target = expect(TokenKind::Ident, "expected target");
                expect(TokenKind::Comma, "expected ','");
                int16_t amt = parse_int(0, 100, "damage amount");
                if (target.text == "self_hero") prog.push_back({OpCode::DamageHero, 0, amt, 0});
                else if (target.text == "enemy_hero") prog.push_back({OpCode::DamageHero, 1, amt, 0});
                else if (target.text == "random_friendly_minion") prog.push_back({OpCode::DamageRandomMinion, 0, amt, 0});
                else if (target.text == "random_enemy_minion") prog.push_back({OpCode::DamageRandomMinion, 1, amt, 0});
                else if (target.text == "target") {
                    if (!allow_target) error(target, "'target' is only valid inside on_play");
                    prog.push_back({OpCode::DamageTarget, amt, 0, 0});
                } else error(target, "unsupported damage target '" + target.text + "'");
            } else if (fn.text == "damage_all_enemies") {
                prog.push_back({OpCode::DamageAllMinions, 1, parse_int(0, 100, "damage"), 0});
            } else if (fn.text == "damage_all_minions") {
                prog.push_back({OpCode::DamageAllMinions, 2, parse_int(0, 100, "damage"), 0});
            } else if (fn.text == "damage_other_minions") {
                prog.push_back({OpCode::DamageAllMinions, 2, parse_int(0, 100, "damage"), 1});
            } else if (fn.text == "heal") {
                const Token& target = expect(TokenKind::Ident, "expected heal target");
                expect(TokenKind::Comma, "expected ','");
                int16_t amt = parse_int(0, 100, "heal amount");
                if (target.text == "self_hero") prog.push_back({OpCode::HealHero, 0, amt, 0});
                else if (target.text == "enemy_hero") prog.push_back({OpCode::HealHero, 1, amt, 0});
                else if (target.text == "target") {
                    if (!allow_target) error(target, "'target' is only valid inside on_play");
                    prog.push_back({OpCode::HealTarget, amt, 0, 0});
                } else error(target, "unsupported heal target '" + target.text + "'");
            } else if (fn.text == "armor") {
                int16_t who = parse_player_arg();
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::GainArmor, who, parse_int(0, 100, "armor amount"), 0});
            } else if (fn.text == "freeze") {
                const Token& target = expect(TokenKind::Ident, "expected 'target'");
                if (target.text != "target") error(target, "freeze() expects 'target'");
                if (!allow_target) error(target, "'target' is only valid inside on_play");
                prog.push_back({OpCode::FreezeTarget, 0, 0, 0});
            } else if (fn.text == "buff") {
                const Token& target = expect(TokenKind::Ident, "expected 'target'");
                if (target.text != "target") error(target, "buff() expects 'target'");
                if (!allow_target) error(target, "'target' is only valid inside on_play");
                expect(TokenKind::Comma, "expected ','");
                int16_t a = parse_int(-50, 50, "buff atk");
                expect(TokenKind::Comma, "expected ','");
                int16_t h = parse_int(-50, 50, "buff hp");
                prog.push_back({OpCode::BuffTarget, a, h, 0});
            } else if (fn.text == "destroy") {
                const Token& target = expect(TokenKind::Ident, "expected 'target'");
                if (target.text != "target") error(target, "destroy() expects 'target'");
                if (!allow_target) error(target, "'target' is only valid inside on_play");
                prog.push_back({OpCode::DestroyTarget, 0, 0, 0});
            } else if (fn.text == "draw") {
                int16_t who = parse_player_arg();
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::Draw, who, parse_int(0, 10, "draw count"), 0});
            } else if (fn.text == "discard") {
                int16_t who = parse_player_arg();
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::Discard, who, parse_int(0, 10, "discard count"), 0});
            } else if (fn.text == "gain_mana") {
                int16_t who = parse_player_arg();
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::GainMana, who, parse_int(0, 20, "gain_mana"), 0});
            } else if (fn.text == "gain_max_mana") {
                int16_t who = parse_player_arg();
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::GainMaxMana, who, parse_int(0, 10, "gain_max_mana"), 0});
            } else if (fn.text == "buff_self") {
                int16_t a = parse_int(-50, 50, "buff_self atk");
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::BuffSelf, a, parse_int(-50, 50, "buff_self hp"), 0});
            } else if (fn.text == "buff_friendly_minions") {
                int16_t a = parse_int(-50, 50, "buff atk");
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::BuffBoard, a, parse_int(-50, 50, "buff hp"), 0});
            } else if (fn.text == "buff_other_friendly_minions") {
                int16_t a = parse_int(-50, 50, "buff atk");
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::BuffBoard, a, parse_int(-50, 50, "buff hp"), 1});
            } else if (fn.text == "summon") {
                int16_t a = parse_int(0, 50, "summon atk");
                expect(TokenKind::Comma, "expected ','");
                prog.push_back({OpCode::SummonToken, a, parse_int(1, 50, "summon hp"), 0});
            } else if (fn.text == "summon_self") {
                prog.push_back({OpCode::SummonSelf, 0, 0, 0});
            } else if (fn.text == "counter_spell") {
                if (!allow_counter) error(fn, "counter_spell() is only valid inside secret_effect");
                prog.push_back({OpCode::CounterSpell, 0, 0, 0});
            } else {
                error(fn, "unknown action primitive '" + fn.text + "'");
            }

            expect(TokenKind::RParen, "expected ')'");
            match(TokenKind::Comma);
        }
    }

    BytecodeProgram parse_trigger_block(bool allow_target, bool allow_counter = false) {
        BytecodeProgram prog;
        expect(TokenKind::LBrace, "expected '{'");
        parse_statements(prog, allow_target, allow_counter);
        expect(TokenKind::RBrace, "expected '}'");
        return prog;
    }

    std::vector<Token> tokens_;
    std::size_t pos_ = 0;
};

} // namespace

CardDatabase DslParser::parse_file(const std::string& filepath) {
    std::ifstream ifs(filepath);
    if (!ifs.is_open()) throw std::runtime_error("Failed to open DSL rule file: " + filepath);
    std::ostringstream oss;
    oss << ifs.rdbuf();
    return parse_source(oss.str());
}

CardDatabase DslParser::parse_source(const std::string& source) {
    Lexer lexer(source);
    Parser parser(lexer.tokenize());
    return parser.parse();
}

} // namespace verideck
