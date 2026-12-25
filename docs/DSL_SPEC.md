# VeriDeck 卡牌规则 DSL 语法规范 (v2.5.1)

本规范定义 VeriDeck 使用的 `.card` 声明式卡牌规则语言。设计目标是**用接近自然规则书的极简语法覆盖主流双人构筑卡牌（炉石、MTG、影之诗、LoR、阴阳师百闻牌、原神七圣召唤）的核心机制**，并在加载期一次性编译为定长扁平字节码（Bytecode），运行期零字符串解析、零堆分配。

## 1. 游戏全局规则块 (`game`)

每个 `.card` 文件顶部可声明一个 `game` 块，用于参数化底层对称规则、行动节拍、构筑约束与特色资源系统：

```text
game {
  hero_hp: 30
  starting_hand: 3
  max_hand: 8
  max_board: 5
  max_mana: 10
  second_player_extra_draw: 1
  second_player_bonus_mana: 1
  max_turns: 40
  max_trigger_depth: 32

  // v1.2 节拍与构筑约束
  turn_mode: standard | alternating   // alternating 启用单步交替行动 + 先宣告结束抢下轮先手
  discard_for_mana: 0                 // >0 时开启弃手牌换费（元素调和），每次获得 N 点临时法力
  max_discards_per_turn: 2            // 每回合最多弃牌换费次数（开启 discard_for_mana 时默认 2）
  max_factions: 0                     // >0 时限制单套卡组最多携带 N 种非中立阵营

  // v1.3 特色游戏机制
  max_spell_mana: 0                   // >0 时启用法术法力银行（LoR 风格，回合末结余存入，法术优先消耗）
  evolve_points: 0                    // >0 时启用进化点系统（影之诗风格，每回合限 1 次 +2/+2 并获突袭）
  evolve_unlock_turn: 5               // 先手进化解锁回合（后手带额外进化点时提前 1 回合解锁）
  second_player_extra_evolve: 0       // 后手额外进化点数
  hero_power_cost: 2                  // 英雄技能费用
  hero_power: { damage(enemy_hero, 1) } // 英雄技能效果块（每回合限用 1 次，支持所有非 target 动作原语）
}
```

## 2. 卡牌定义块 (`card`)

```text
card "Card Name" {
  type: minion | spell
  faction: "neutral"                                     // 可选，默认中立（不可重复声明，全库上限 254 种）
  cost: <int>
  atk: <int>                                             // 仅 minion 需要
  hp: <int>                                              // 仅 minion 需要（必须 >= 1）
  target: none | enemy_any | enemy_minion | friendly_minion  // 可选，默认 none
  keywords: [taunt, rush, charge, lifesteal, divine_shield, deathtouch, trample]

  // v2.5 持续光环（仅 minion，在场时动态计算，离场不动点自动收回，不免疫 destroy/deathtouch）
  aura_ally_atk: <int>                                   // [-10, 10] 为其他友方随从提供持续攻击力修正
  aura_ally_hp: <int>                                    // [-10, 10] 为其他友方随从提供持续生命值修正
  aura_spell_cost_delta: <int>                           // [-10, 10] 己方法术费用修正（如 -1 减费）

  // v2.5 奥秘 / 瞬发响应窗口（仅 spell 且 target: none，同 ID 不可重复挂起，对手视角经 determinize 隐藏重采样）
  secret_trigger: on_enemy_spell | on_enemy_attack | on_enemy_play_minion
  secret_effect: { <statement>* }

  on_play: { <statement>* }
  on_attack: { <statement>* }                            // v1.3 随从发起攻击前触发
  on_death: { <statement>* }
  on_turn_start: { <statement>* }
  on_turn_end: { <statement>* }
}
```

### 指向性目标规范 (`target`)
- `none`（默认）：非指向性卡牌，打出时无需选目标。
- `enemy_any`：可指向敌方英雄或任意敌方随从。
- `enemy_minion`：必须指向一个敌方随从；敌方空场时无法打出。
- `friendly_minion`：必须指向一个己方随从；己方空场时无法打出。

### 支持的 7 种关键词 (`keywords`)
- `taunt`（嘲讽）：敌方随从必须先攻击具有嘲讽的随从。
- `rush`（突袭）：入场当回合即可攻击敌方随从，但不能攻击敌方英雄。
- `charge`（冲锋）：入场当回合即可攻击任意敌方目标（含英雄）。
- `lifesteal`（吸血）：战斗或技能/法术造成伤害时为己方英雄恢复等量生命。
- `divine_shield`（圣盾/屏障）：抵消首次受到的任意正数伤害（含剧毒）并移除圣盾。
- `deathtouch`（剧毒/死触/必杀）：对无圣盾随从造成任意正数战斗伤害时直接消灭目标。
- `trample`（践踏/碾压/贯通）：攻击随从时若伤害超过目标当前生命值（且目标无圣盾），溢出伤害穿透至敌方英雄。

## 3. ECA 复合条件与动作原语 (`statements`)

所有异能采用 **Event-Condition-Action (ECA)** 模型，支持 `if (<expr>) { ... }` 嵌套条件块以及 `&&`（优先级高于 `||`）和 `||` 逻辑组合，编译期直接展平为短路字节码（`JumpIfFalse` + `JumpIfTrue`）。

### 支持的 18 组对称条件表达式 (`if (...)`)

全部 9 组状态量均对称支持 `<=` 与 `>=`：

| 条件语法 | 语义 |
| :--- | :--- |
| `self_hp <= N` / `self_hp >= N` | 己方英雄当前血量阈值 |
| `enemy_hp <= N` / `enemy_hp >= N` | 敌方英雄当前血量阈值 |
| `self_board <= N` / `self_board >= N` | 己方场上随从数量阈值 |
| `enemy_board <= N` / `enemy_board >= N` | 敌方场上随从数量阈值 |
| `hand_count <= N` / `hand_count >= N` | 己方当前手牌数量阈值 |
| `mana_left <= N` / `mana_left >= N` | 己方本回合剩余法力值阈值 |
| `graveyard <= N` / `graveyard >= N` | 己方墓地计数（已死随从 + 已打法术） |
| `turn <= N` / `turn >= N` | 当前全局回合数阈值（用于觉醒/勾玉阶段） |
| `armor <= N` / `armor >= N` | 己方当前英雄护甲值阈值 |

### 支持的动作原语

| 原语 | 语义 | 示例 |
| :--- | :--- | :--- |
| `damage(target, amount)` | 对选定目标 / 英雄 / 随机随从造成伤害（英雄优先扣护甲，随从优先破圣盾） | `damage(target, 5)` |
| `damage_all_enemies(amount)` | 对所有敌方随从造成 AOE 伤害 | `damage_all_enemies(2)` |
| `damage_all_minions(amount)` | 对全场所有随从造成 AOE 伤害 | `damage_all_minions(8)` |
| `damage_other_minions(amount)` | 对除当前触发源随从外的所有随从造成 AOE 伤害 | `damage_other_minions(8)` |
| `heal(target, amount)` | 为选定目标或英雄恢复生命（不超过上限） | `heal(self_hero, 6)` |
| `armor(player, amount)` | 为指定玩家英雄叠加护甲（无上限，优先吸收伤害） | `armor(self, 5)` |
| `freeze(target)` | 冻结目标随从（使其下回合无法攻击，己方回合末解冻） | `freeze(target)` |
| `buff(target, atk, hp)` | 给选定指向随从增加攻/血（攻击力下限钳制为 0） | `buff(target, 3, 3)` |
| `destroy(target)` | 直接消灭选定指向随从 | `destroy(target)` |
| `draw(player, count)` | 指定玩家抽牌（牌库空则触发疲劳伤害） | `draw(self, 2)` |
| `discard(player, count)` | 指定玩家随机弃牌 | `discard(self, 1)` |
| `gain_mana(player, amount)` | 本回合临时获得法力水晶 | `gain_mana(self, 1)` |
| `gain_max_mana(player, amount)` | 永久提升法力上限（不超过 `max_mana`）并增加当前可用法力 | `gain_max_mana(self, 1)` |
| `buff_self(atk, hp)` | 给当前触发源随从增加攻/血 | `buff_self(1, 1)` |
| `buff_friendly_minions(atk, hp)` | 给己方场上所有随从增加攻/血 | `buff_friendly_minions(1, 1)` |
| `buff_other_friendly_minions(atk, hp)` | 给除当前触发源外的己方其他随从增加攻/血 | `buff_other_friendly_minions(1, 1)` |
| `summon(atk, hp)` | 为己方召唤一个白板衍生物随从 | `summon(2, 2)` |
| `summon_self()` | 重新召唤一张与当前触发源同 ID 的卡牌（保留其异能与关键词） | `summon_self()` |
| `counter_spell()` | v2.5 仅允许在 `on_enemy_spell` 奥秘的 `secret_effect` 中使用，反制敌方法术并立即结束该响应窗口 | `counter_spell()` |

### 内置目标关键字 (`target` / `player`)
- 玩家：`self`（触发者）、`enemy`（对手）
- 目标：`target`（允许在 `target != none` 卡牌的 `on_play` 中使用，或在 `on_enemy_attack` / `on_enemy_play_minion` 奥秘的 `secret_effect` 中指向触发该奥秘的敌方随从）、`self_hero`、`enemy_hero`、`random_enemy_minion`、`random_friendly_minion`

## 4. 字节码指令集映射

解析器将每个触发器块、`secret_effect` 及 `hero_power` 编译成定长四字段指令数组 `Instruction { OpCode op; int16_t arg0; int16_t arg1; int16_t arg2; }`（共 22 条 `OpCode` 枚举值与 18 条 `CondCode`）：

- 伤害与控制：`DamageHero`, `DamageRandomMinion`, `DamageAllMinions`, `DamageTarget`, `DestroyTarget`, `FreezeTarget`, `CounterSpell`
- 生存与资源：`HealHero`, `HealTarget`, `GainArmor`, `Draw`, `Discard`, `GainMana`, `GainMaxMana`
- 随从与召唤：`BuffSelf`, `BuffBoard`, `BuffTarget`, `SummonToken`, `SummonSelf`
- 短路流控：`JumpIfFalse (CondCode, threshold, skip_count)`, `JumpIfTrue (CondCode, threshold, skip_count)`

## 5. 编译期校验与防死循环安全机制

1. **严格加载期校验**：解析器拒绝空规则集（0 张卡）、重名卡牌、单卡重复触发器块或重复 `faction` 字段、超过 254 种阵营溢出、越界整数（`starting_hand`/`max_hand <= 10`、`max_board <= 7`）、`cost < 0`、随从 `hp < 1`、未闭合跨行字符串，以及在非 `on_play` 触发器或 `target: none` 卡牌中引用 `target`。
2. **跨波次防死循环熔断**：虚拟机在顶层动作边界（`start_turn` / `end_turn` / `apply_action`）重置 `trigger_depth`，并在连续 `execute_program` 与 `resolve_deaths` 多波次亡语连锁中持续累计；超过 `max_trigger_depth`（默认 32）时立即中止连锁并置位 `infinite_loop_detected = true`。
