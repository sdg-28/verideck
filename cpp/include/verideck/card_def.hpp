#pragma once

#include "verideck/bytecode.hpp"
#include <array>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

namespace verideck {

enum class CardType : uint8_t {
    Minion = 0,
    Spell = 1
};

enum class TargetSpec : uint8_t {
    None = 0,
    EnemyAny = 1,       // 敌方英雄或任意敌方随从
    EnemyMinion = 2,    // 任意敌方随从
    FriendlyMinion = 3  // 任意己方随从
};

enum class TurnMode : uint8_t {
    Standard = 0,       // 标准单方完整回合制（炉石/影之诗/万智牌/百闻牌）
    Alternating = 1     // 交替单步行动 + 先结束回合抢下轮先手（七圣召唤/LoR）
};

enum class SecretTrigger : uint8_t {
    None = 0,
    OnEnemySpell = 1,       // 敌方施放法术时触发（可配合 counter_spell() 抵消）
    OnEnemyAttack = 2,      // 敌方随从宣告攻击时触发（伤害结算前）
    OnEnemyPlayMinion = 3   // 敌方打出随从入场后触发
};

namespace Keyword {
constexpr uint8_t None         = 0;
constexpr uint8_t Taunt        = 1 << 0;
constexpr uint8_t Rush         = 1 << 1;
constexpr uint8_t Charge       = 1 << 2;
constexpr uint8_t Lifesteal    = 1 << 3;
constexpr uint8_t DivineShield = 1 << 4; // 圣盾 / 屏障（抵挡首次 >0 伤害）
constexpr uint8_t Deathtouch   = 1 << 5; // 剧毒 / 死触 / 必杀（对随从造成 >0 伤害即消灭）
constexpr uint8_t Trample      = 1 << 6; // 践踏 / 碾压 / 贯通（溢出战斗伤害穿透至敌方英雄）
} // namespace Keyword

struct GameRules {
    int16_t hero_hp = 20;
    uint8_t starting_hand = 3;
    uint8_t max_hand = 8;
    uint8_t max_board = 5;
    uint8_t max_mana = 10;
    uint8_t second_player_extra_draw = 1;
    uint8_t second_player_bonus_mana = 1;
    uint16_t max_turns = 40;
    uint8_t max_trigger_depth = 32;
    TurnMode turn_mode = TurnMode::Standard;
    uint8_t discard_for_mana = 0;       // >0 时允许弃 1 张手牌换取临时法力（如七圣召唤元素调和）
    uint8_t max_discards_per_turn = 0;  // 每回合调和上限（0 且开启调和时默认 2）
    uint8_t max_factions = 0;           // >0 时限制单套卡组最多包含的非中立阵营数
    uint8_t max_spell_mana = 0;         // >0 时回合末剩余法力可储存为法术法力（如 LoR 3 点法术法力）
    uint8_t evolve_points = 0;          // >0 时开启进化点机制（如影之诗 EP，+2/+2 并获得突袭）
    uint8_t evolve_unlock_turn = 5;     // 先手解锁进化回合（后手若有额外进化点则提前 1 回合）
    uint8_t second_player_extra_evolve = 0;
    uint8_t hero_power_cost = 2;        // 英雄技能费用（当 hero_power 非空时生效，如炉石）
    BytecodeProgram hero_power;         // 每回合限一次的英雄技能字节码
};

struct CardDef {
    uint16_t id = 0;
    std::string name;
    CardType type = CardType::Minion;
    TargetSpec target_spec = TargetSpec::None;
    uint8_t cost = 1;
    int16_t atk = 0;
    int16_t hp = 0;
    uint8_t keywords = Keyword::None;
    uint8_t faction_id = 0;        // 0 = neutral（中立，任意卡组可携带）

    // v2.5: 持续光环（在场生效、离场自动收回）与瞬发/奥秘响应窗口
    int8_t aura_ally_atk = 0;         // 为其他己方随从提供攻击力光环
    int8_t aura_ally_hp = 0;          // 为其他己方随从提供生命值光环
    int8_t aura_spell_cost_delta = 0; // 己方法术费用修正（如 -1 减费，最低钳制为 0）
    SecretTrigger secret_trigger = SecretTrigger::None;
    BytecodeProgram secret_effect;

    std::array<BytecodeProgram, static_cast<size_t>(TriggerType::Count)> triggers;

    bool has_keyword(uint8_t kw) const {
        return (keywords & kw) != 0;
    }
    bool is_secret() const {
        return secret_trigger != SecretTrigger::None;
    }
};

struct CardDatabase {
    GameRules rules;
    std::vector<CardDef> cards;
    std::vector<std::string> faction_names{"neutral"};

    const CardDef& get(uint16_t id) const { return cards[id]; }
    uint16_t size() const { return static_cast<uint16_t>(cards.size()); }

    uint8_t intern_faction(const std::string& name) {
        if (name.empty() || name == "neutral") return 0;
        for (std::size_t i = 1; i < faction_names.size(); ++i) {
            if (faction_names[i] == name) return static_cast<uint8_t>(i);
        }
        if (faction_names.size() >= 255) {
            throw std::runtime_error("DSL error: too many distinct factions (max 254)");
        }
        faction_names.push_back(name);
        return static_cast<uint8_t>(faction_names.size() - 1);
    }
};

} // namespace verideck
