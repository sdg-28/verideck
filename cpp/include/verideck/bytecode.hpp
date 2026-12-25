#pragma once

#include <cstdint>
#include <vector>

namespace verideck {

enum class TriggerType : uint8_t {
    OnPlay = 0,
    OnDeath = 1,
    OnTurnStart = 2,
    OnTurnEnd = 3,
    OnAttack = 4,
    Count = 5
};

// 条件分支判断码（用于 JumpIfFalse / JumpIfTrue 扁平字节码跳转）
enum class CondCode : int16_t {
    SelfHpLe = 0,      // self_hp <= threshold
    SelfHpGe = 1,      // self_hp >= threshold
    EnemyHpLe = 2,     // enemy_hp <= threshold
    EnemyHpGe = 3,     // enemy_hp >= threshold
    SelfBoardGe = 4,   // self_board >= threshold
    SelfBoardLe = 5,   // self_board <= threshold
    EnemyBoardGe = 6,  // enemy_board >= threshold
    EnemyBoardLe = 7,  // enemy_board <= threshold
    HandCountGe = 8,   // hand_count >= threshold
    HandCountLe = 9,   // hand_count <= threshold
    ManaLeftGe = 10,   // mana_left >= threshold
    ManaLeftLe = 11,   // mana_left <= threshold
    GraveyardGe = 12,  // graveyard >= threshold
    GraveyardLe = 13,  // graveyard <= threshold
    TurnGe = 14,       // turn >= threshold
    TurnLe = 15,       // turn <= threshold
    ArmorGe = 16,      // armor >= threshold
    ArmorLe = 17       // armor <= threshold
};

// 字节码操作码：DSL 在加载期编译为扁平定长指令，推演期零字符串解析
enum class OpCode : uint8_t {
    Nop = 0,
    DamageHero,          // arg0: 0=self, 1=enemy; arg1: amount
    DamageRandomMinion,  // arg0: 0=self, 1=enemy; arg1: amount
    DamageAllMinions,    // arg0: 0=self, 1=enemy, 2=both; arg1: amount; arg2: 1=exclude_self
    DamageTarget,        // arg0: amount (作用于 PlayCard 选定的目标)
    HealHero,            // arg0: 0=self, 1=enemy; arg1: amount
    HealTarget,          // arg0: amount
    BuffSelf,            // arg0: atk_delta; arg1: hp_delta
    BuffBoard,           // arg0: atk_delta; arg1: hp_delta; arg2: 1=exclude_self
    BuffTarget,          // arg0: atk_delta; arg1: hp_delta
    DestroyTarget,       // 消灭选定目标随从
    Draw,                // arg0: 0=self, 1=enemy; arg1: count
    Discard,             // arg0: 0=self, 1=enemy; arg1: count (随机弃牌)
    GainMana,            // arg0: 0=self, 1=enemy; arg1: amount (临时法力)
    GainMaxMana,         // arg0: 0=self, 1=enemy; arg1: amount (永久法力上限加速)
    GainArmor,           // arg0: 0=self, 1=enemy; arg1: amount (英雄护甲)
    FreezeTarget,        // 冻结选定目标随从（使其下回合无法攻击）
    SummonToken,         // arg0: atk; arg1: hp
    SummonSelf,          // 召唤当前触发卡牌的一份新拷贝（支持亡语复生与死循环压测）
    CounterSpell,        // v2.5: 奥秘反制当前正在施放的敌方法术（仅在 secret_effect 中有效）
    JumpIfFalse,         // arg0: CondCode; arg1: threshold; arg2: skip_instructions
    JumpIfTrue           // arg0: CondCode; arg1: threshold; arg2: skip_instructions (用于 || 短路)
};

struct Instruction {
    OpCode op = OpCode::Nop;
    int16_t arg0 = 0;
    int16_t arg1 = 0;
    int16_t arg2 = 0;
};

using BytecodeProgram = std::vector<Instruction>;

} // namespace verideck
