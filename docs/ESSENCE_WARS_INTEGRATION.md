# 真实开源引擎接入案例：Essence-Wars × `verideck.sim.v1`（v5.0.0 接入；v5.1.0 方向 E 复核）

本文件是 VeriDeck v5.0.0 主线交付（`docs/NEXT_STEPS.md` §5 方向 C）的第三方引擎接入文档：把**非自研、真实存在的开源卡牌对战引擎 Essence-Wars** 通过 `verideck.sim.v1` 协议接入 VeriDeck，给出可复现的选型依据、字段映射、运行命令、实测报告与诚实边界。

- 适配器：`examples/essence_wars_stdio_server.py`
- 可复现实测脚本：`benchmarks/run_essence_wars_case_study.py`
- 实测报告：`benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`
- 协议规范：`docs/EXTERNAL_PROTOCOL.md`、`docs/schemas/verideck.sim.v1.schema.json`

---

## 1. 选型依据（2026-12-28 核实）

> 可信等级：**A** = 官方一手（仓库 LICENSE 原文 / PyPI 元数据 / 包内类型存根与本机实测），**B** = 学术论文，**C** = 社区页面/仓库主页描述。

候选对比（由只读核实 Agent 两轮检索 + 本机实测得出）：

| 候选 | 许可证 | 状态/活跃度 | 本机可运行性 | 与 `verideck.sim.v1` 的可对接性 | 结论 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Essence-Wars** | MIT（**PyPI 元数据，A**；上游 GitHub 仓库 2026-12-28 实测 HTTP 404，无法抓取 LICENSE 原文，见 §2/§7） | 0.12.0（PyPI 2026-03-18），2026-02~03 连续 0.x 发版；Beta、单维护者（C/A） | cp313-win_amd64 wheel，本机 `import essence_wars` 实测通过，`PyGame` 可跑完整对局（A，本机） | **12 个官方真实牌组**直接映射 `catalog`（`build_size=1`）；`reset(seed)` 确定性；内置确定性 bot；`game_mode` 为引擎原生规则开关 | **v5.0.0 采用（主线）** |
| OpenSpiel | Apache-2.0（A） | 2.0.2（PyPI 2026-08-12）；DeepMind 维护、论文 arXiv:1908.09453（B） | 本机实测可 `import pyspiel`、`load_game`（A，本机） | 无"牌组/阵容"概念，`build` 需适配层合成（策略原型/参数变体）；chance 节点采样须由调用方持 RNG 接线（A，本机 introspection） | 次选（可信度高但映射需合成内容） |
| RoyaleSim | MIT（`data/raw/` Supercell 数据表除外，A） | 0.1.76，stars 少（C）；Clash Royale 实时 tick 战斗 | cp310-abi3-win wheel 本机可导入；`Battle(card_names, slot_of_k)` 签名已核实（A，本机） | 卡表/牌组可配置，字段直连，但为实时 tick 引擎且数据豁免声明需注意 | 备选（未接入） |
| RLCard | MIT（C，LICENSE 原文未直接抓取） | 1.2.0 仅 sdist（PyPI 2023-04-19，A），截至 2023-04 无新发版 | Py3.13 安装未验证 | 论文 IJCAI 2020（B）；无可配置牌组 | 仅作研究对照 |
| Fireplace / SabberStone | AGPLv3 | 年代久/工具链受限（C） | 本机无 .NET / 无 Java | — | 排除（强 copyleft / 工具链） |
| XMage | — | Java/Maven 工程（C） | 本机无 Java | — | 排除 |
| Edopro | AGPLv3 + GUI 耦合（C） | — | — | — | 排除 |
| FreeKill | GPL-3.0 + Qt/Lua 联机框架（C） | — | — | — | 排除 |

**为什么最终选 Essence-Wars 作为第一个真实引擎案例**：① 牌组即构筑——引擎自带 12 个真实牌组可直接成为 `verideck.sim.v1` 的 catalog 与 build，无需像 OpenSpiel 那样由适配层合成"内容"；② `reset(seed)` 确定性 + 内置确定性 bot，使得 `SubprocessSimPool` 多进程池的 `1w == Nw` 比特一致可复用；③ 实测存在真实的 meta 失衡（见实测报告 §2：野区胜率极差 55.7–61.9 pp），使 VeriDeck 的遥测审计与门禁能真正面对"别人家的平衡问题"。

主要来源（核实 Agent 产出，URL 原样）：

- Essence-Wars PyPI：https://pypi.org/project/essence-wars/ （A；0.12.0 上传于 2026-03-18，提供 cp313-win_amd64 wheel；MIT 许可声明见 PyPI 元数据）
- Essence-Wars 上游仓库 URL（PyPI 元数据登记）：https://github.com/christianWissmann85/essence-wars （**2026-12-28 复核时仓库页与 raw LICENSE 返回 HTTP 404，当前不可达**；许可证结论仅由 PyPI 元数据与已装 wheel 元数据支撑，而非 LICENSE 原文）
- OpenSpiel 仓库 / LICENSE / PyPI：https://github.com/google-deepmind/open_spiel 、https://github.com/google-deepmind/open_spiel/blob/master/LICENSE 、https://pypi.org/project/open_spiel/ （C/A）
- OpenSpiel 论文：https://arxiv.org/abs/1908.09453 （B）
- RLCard PyPI / 论文：https://pypi.org/project/rlcard/ （A）、https://arxiv.org/abs/1910.04376 （B）
- RoyaleSim LICENSE / PyPI：https://github.com/RoyaleGym/RoyaleSim/blob/main/LICENSE 、https://pypi.org/project/royalesim/ （A）
- HearthSim 模拟器总览 / Fireplace / SabberStone：https://hearthsim.info/simulators/ 、https://github.com/HearthSim/Fireplace 、https://github.com/HearthSim/SabberStone （C）
- XMage / Edopro / FreeKill 仓库：https://github.com/magefree/mage 、https://github.com/edo9300/edopro 、https://github.com/Qsgs-Fans/FreeKill （C）

---

## 2. 已核实的引擎事实（essence-wars 0.12.0）

本机（Windows x64 / Python 3.13.16，`essence-wars==0.12.0` cp313-win_amd64 wheel）实测 + 包内 `_core.pyi` 类型存根（A）：

- 构造：`PyGame(deck1: str, deck2: str, game_mode: str | None = None)`；非法牌组名/模式抛 `ValueError`。
- 牌组：`PyGame.list_decks()` 共 **20** 个名称 = **12 个真实牌组**（`alpha_frenzy`, `archon_burst`, `architect_fortify`, `artificer_tokens`, `broodmother_pack`, `deathmaster_assassin`, `grove_regenerate`, `plague_volatile`, `sanctum_healer`, `shadow_weaver`, `sovereign_lifesteal`, `vex_piercing`）+ **8 个 `*_test` 引擎单测夹具**（`prepare_test`, `ambush_test`, `level_up_test`, `vex_flanking_test`, `dummy_test`, `dummy_attacker_test`, `vex_overload_test`, `ritual_test`）。本适配器只暴露 12 个真实牌组，`*_test` 夹具全部排除。
- 规则模式：`game_mode` 接受小写 `essence_duel`（与默认值 `None` 行为一致）与 `attrition`；两者是**真实不同的规则**（72 组探针对比：`attrition` 改变了对局结论/回合数，平均回合从 16.4 升到 18.0，见实测报告 §2）；大小写错误值（如 `Attrition`）抛 `ValueError`。
- 确定性：同一 `(deck1, deck2, game_mode, seed)` 下，`reset(seed)` 后 `greedy_action()` 或 `random_action()` 策略的整局动作序列、胜者、回合数逐位可复现（本机实测）。
- 终局：`is_done()`；`get_reward(0/1) ∈ {-1.0, 0.0, +1.0}`；`turn_number()` 为引擎回合数（实测 5–31）。
- **缺口（重要）**：公开 Python API **没有**卡牌/牌组编辑接口，也**没有**数值平衡补丁 hook；仅有 `observe()`（运行时常量 `STATE_TENSOR_SIZE=356` 维状态张量）、`action_mask()`（`ACTION_SPACE_SIZE=542` 维）、`step(action)`、`fork()`、`greedy_action/random_action/mcts_action/alphabeta_action`、`PyParallelGames`（注：安装包 `_core.pyi` 类型存根滞后，写了旧维度 328/422；以编译后的运行时导出常量为准）。因此本案例可以用引擎原生内容与原生开关（规则模式、bot 策略）做真实接入验证，但**不能**通过公开 API 做"改一张卡数值"的引擎内补丁回放——后者仍由自研 LoCM / mock 战斗服承担。
- 版本护栏：适配器 pin `essence-wars==0.12.0`；实际版本不同时 `--serve` 拒绝启动（除非显式 `--allow-other-version`），并在启动时核对 12 个真实牌组是否齐全。

---

## 3. 协议字段映射（`verideck.sim.v1` ↔ Essence-Wars）

适配器 `examples/essence_wars_stdio_server.py` 是一个常驻 JSON-Lines stdio 服务：

| 协议消息 | 适配器行为（调用真实引擎） |
| :--- | :--- |
| `{"op":"info"}` | `protocol_version="verideck.sim.v1"`；`name="EssenceWars_<ver>_<game_mode>_<policy>"`；`build_size=1`；`allow_duplicates=false`；`max_copies=1`；`catalog` = 12 个真实牌组（`id` 0..11 = `REAL_DECKS` 排序后的稳定索引），`cost=1.0`（`build_size=1` 下不使用），`role="essence_wars_deck:<mode>:<policy>"`，`axes=[mean_turns, field_win_rate]`（见 §4）。 |
| `{"op":"simulate","build_p0":[i],"build_p1":[j],"seed":N,"record_replay":bool}` | `build_p0[0]`/`build_p1[0]` 为 catalog 牌组 id → `REAL_DECKS[id]`；`PyGame(deck_p0, deck_p1, game_mode)` → `reset(int(seed))` → 循环 `action = greedy_action()` 或 `random_action()`（按 `--policy`），`step(action)` 直到 `is_done()` 或步数上限 `--max-steps`（默认 2000）。 |
| 返回 `winner` | `0`/`1` = P0/P1 胜；`-1` = 平局（`get_reward(0)==get_reward(1)`）或达到步数上限（此时附带 `infinite_loop=true`）。 |
| 返回 `turns` | `max(1, turn_number())`。 |
| 返回 `fast_otk` | 适配器映射 `turns <= 5`（纯协议兼容字段；引擎无 OTK 概念，实测见报告 §4 边界）。 |
| 返回 `infinite_loop` | 仅当达到 `--max-steps` 仍未终局时为 `true`；正常对局恒为 `false`。 |
| 返回 `replay_log` | `record_replay=true` 时记录：首行 `EssenceWars <ver> \| mode=... \| policy=... \| P0=<deck> vs P1=<deck> \| seed=<N>`；每步 `T<turn> P<player> action=<idx>`；末行 `Result: P<n> wins on turn T (r0=..., r1=...)`。 |
| `{"op":"quit"}` | 回 `{"ok":true}` 并退出码 0。 |
| 非法请求 | 未知 op / 非整数 id / id 越界 / 非整数 seed → `{"error":"<Type>: <msg>"}`（服务不退出）。 |

适配器命令行开关：

| 开关 | 含义 |
| :--- | :--- |
| `--serve` | 作为持久 JSON-Lines stdio 服务运行（`SubprocessSimAdapter`/`SubprocessSimPool`/`verideck doctor` 使用）。 |
| `--game-mode {essence_duel,attrition}` | 传给 `PyGame(..., game_mode)` 的引擎原生规则模式（默认 `essence_duel`）。 |
| `--policy {greedy,random}` | 双方座位使用的引擎内置 bot（默认 `greedy`）。 |
| `--max-steps N` | 单局步数上限（默认 2000；触顶 → `winner=-1, infinite_loop=true`）。 |
| `--allow-other-version` | 允许非 pin 版本的 `essence-wars`（默认拒绝，因校正表与行为基于 0.12.0 实测）。 |
| `--calibrate` | 重新计算并打印 §4 的校正表，同时报告内嵌表是否与新鲜结果逐项相等。 |
| `--self-test` | 快速适配器自测（确定性、种子敏感性、换座、info 契约、模式开关差异、校正表单牌组精确复现），约 3s。 |

> 说明：`axes` 的 `ax0=mean_turns` 在 `build_size=1` 时是单牌组值；`behavior_descriptor` 取 build 内均值（此处即该牌组自身）。校准把 `--game-mode essence_duel --policy greedy` 作为固定校正基准（与 `--serve` 时的选项无关）——它只是静态描述符，用于 MAP-Elites 分箱，不影响对局语义。

---

## 4. Catalog 校正描述符（`axes`）

`verideck.sim.v1` 的 `catalog.build_size=1` 下，每个牌组需要一对行为描述符（`axes=[ax0, ax1]`）供 MAP-Elites 分箱。引擎不提供此类元数据，因此由适配器**在真实引擎上实测**，并以静态表内嵌在 `examples/essence_wars_stdio_server.py`：

- 校正协议：`CALIBRATION_SEEDS = 100..111`（12 个种子）× 其余 11 个真实牌组 × 2 个座位 = 每牌组 264 局（**排除镜像局**）；固定 `game_mode=essence_duel`、`policy=greedy`。
- `ax0` = 该牌组 264 局的平均 `turn_number()`（节奏/时长）；`ax1` = 座位均衡的野区胜率（得分：胜 1、平 0.5、负 0）。
- 复现：`python examples/essence_wars_stdio_server.py --calibrate`（约 30s；会打印 `embedded_table_matches_fresh=True`）。`run_essence_wars_case_study.py` 在每次全量运行中也重新计算整张表并断言逐项相等（`calibration exact reproduction: True`）。
- 明确声明：这是**适配器侧实测描述符**，不是引擎输出，也非从牌组名臆测的标签。

实测表（essence-wars 0.12.0，Python 3.13.16 / Windows x64）：

| 牌组 | ax0 平均回合 | ax1 野区胜率 |
| :--- | ---: | ---: |
| `alpha_frenzy` | 11.2273 | 0.6136 |
| `archon_burst` | 16.3902 | 0.6023 |
| `architect_fortify` | 18.1515 | 0.3447 |
| `artificer_tokens` | 15.4356 | 0.2159 |
| `broodmother_pack` | 16.0947 | 0.2955 |
| `deathmaster_assassin` | 17.7992 | 0.6667 |
| `grove_regenerate` | 14.2652 | 0.6439 |
| `plague_volatile` | 21.2803 | 0.5833 |
| `sanctum_healer` | 16.1061 | 0.5152 |
| `shadow_weaver` | 16.1856 | 0.3485 |
| `sovereign_lifesteal` | 15.7386 | 0.6629 |
| `vex_piercing` | 16.4091 | 0.5076 |

---

## 5. 安装与运行

`essence-wars` 0.12.0 包元数据要求 `Requires-Python >=3.10`，本案例实测环境为官方 cp313-win_amd64 wheel（Windows x64 + Python 3.13.16）；其他 Python 版本/平台未实测：

```powershell
python -m pip install "essence-wars==0.12.0"

# 1) 适配器快检（~3s）
python examples/essence_wars_stdio_server.py --self-test

# 2) 协议一致性诊断（verideck doctor，6 项检查）
python python/verideck_cli.py doctor --cmd "python examples/essence_wars_stdio_server.py --serve"

# 3) 通过统一 CLI 跑真实引擎门禁（两份独立子进程池；--verify-parity 验证 1w==Nw 比特一致）
python python/verideck_cli.py gate `
  --base-cmd "python examples/essence_wars_stdio_server.py --serve --game-mode essence_duel --policy greedy" `
  --patched-cmd "python examples/essence_wars_stdio_server.py --serve --game-mode attrition --policy greedy" `
  --label ess_wars_duel_to_attrition --workers 2 --out-json build/ess_wars_gate.json --out-pr-md build/ess_wars_pr.md

# 4) 完整可复现案例（doctor + 校正复核 + 三种真实配置遥测审计 + 三个真实门禁场景；约 3 分钟，含方向 E top-up）
python benchmarks/run_essence_wars_case_study.py --workers 2
#    快速自检（不写正式报告，约 25s）
python benchmarks/run_essence_wars_case_study.py --self-test
```

产物：

- `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`（正式报告；v6.0.0 全量验证时重生成，表头 v6.0.0；含 §3.3 Direction E top-up 审计表，top-up 逻辑自 v5.1.0 起未变）
- `build/essence_wars_gate_<scenario>.json`（机器可读门禁报告，不提交，可重生成）

---

## 6. 实测结论（2026-12-28；v5.0.0 接入 / v5.1.0 方向 E 复核）

完整数据、逐牌组表格与见证原文见 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`。要点：

1. **协议一致性**：`verideck doctor` 7/7 PASS（`handshake_info`、`single_simulate`、`determinism`、`replay_witness`、`throughput_probe`、`robustness`、`graceful_quit`；`robustness` 为 v6.0.0 新增未知 op/畸形 JSON 探针）；吞吐约 96–145 matches/sec（doctor 单子进程 40 局吞吐探针；随机器负载浮动——三次独立复测 108.6 / 106.5 / 96.2 m/s，案例报告记录 120.6 m/s）。
2. **真实牌组 meta 审计（`verideck.telemetry.v1` → `analyze_report.analyze_external_telemetry`，每配置 2112 局）**：
   - `essence_duel`+greedy：P0 胜率 59.4%，Home-Adv γ 1.61，Meta Entropy 0.440，野区胜率极差 **55.7 pp**（`deathmaster_assassin` 77.8% ↔ `artificer_tokens` 22.2%），3 个 `OVERPOWERED` + 4 个 `UNDERPOWERED`。
   - `attrition`+greedy：P0 胜率 58.1%，γ 1.54，Entropy 0.418，极差 **56.2 pp**（`sovereign_lifesteal` 77.8% ↔ `artificer_tokens` 21.6%）——**并不比默认模式更平衡**。
   - `essence_duel`+random：极差 **61.9 pp**（`plague_volatile` 74.4% ↔ `artificer_tokens` 12.5%）。
   - 即：真实开源引擎确实存在幅度很大的真实失衡，并非 VeriDeck 自造 mock。
3. **真实引擎门禁（`run_external_patch_gate`，两独立 `SubprocessSimPool`，快照一致可复现）**：
   - `control_identical_rules_absolute_health`（v5.0.0–v5.2.0 称 `control_same_rules`，v6.0.0 更名为显式区分门禁语义；相同规则 vs 相同规则）→ **FAIL**（`Red-Team detected UNCOUNTERED_THREAT after PSRO expansion`）：基线/补丁快照逐字相等，门禁是确定性的；失败来自"真实发行 meta 本身有无法被 12 牌组空间内红队克制的支配牌组"这一**绝对健康度门禁**条件（v6.0.0 报告拆分字段：`absolute_health_gate_passed=false`、`relative_regression_gate_passed=true`）——说明门禁不会对第三方引擎放水。
   - `mode_switch_duel_attrition`（`essence_duel` → `attrition`，引擎原生规则开关）→ **PASS（v5.1.0 方向 E 复核：24 对欠功效 → 96 对池化后的决断性 PASS）**：
     - v5.0.0 初始 24 对 Hold-out：62.5% vs 29.2% base（+33.3 pp，z=5.13，`ci_low=47.8%`，exploit +12.5%），因 `ci_low ≤ 0.54` 未触发 `Cross-Version Meta Break`，当时被记为"v4.x 假阴性发现"。
     - v5.1.0 Sequential Power-Aware Top-up：初始 `ci_low=47.8%` 落在模糊带 `[0.42, 0.54]` 且 `exploit>0.12 && delta>0.08 && z>=2.0` 已满足 → 追加独立种子批次至 **96 对（192 局）**池化重算：**`br_wr 58.85%` vs base `35.42%`、`causal_delta +23.44 pp`、`z=7.93`、`ci_low 51.3%`、`exploit 8.85%`**。
     - **判定仍为 PASS**：池化后真实因果效应依然很大（+23.4 pp）且统计上高度显著，但未达预注册的 effect-size 红线（`ci_low > 54%` 与 `exploit > 12%`）。这不是"漏检被修好"，而是把 24 对高方差下的边缘读数**精确化**为"真实但不足以判定 Meta Break"；门禁 `0.54` 阈值未被放宽。同时 §2 遥测显示 `attrition` 并不更平衡。
     - **口径修订**：v5.0.0 `docs/NEXT_STEPS.md` 曾写"验收：`mode_switch_duel_attrition` 被正确判 FAIL"，该验收口径本身不成立（不改阈值就无法在统计上支持 FAIL），已在 v5.1.0 文档如实更正。
     - **统计披露**：该 top-up 是一次性、预先固定模糊带与目标对数的功效补救，**不是** group-sequential / α-spending 矫正；可选停止后朴素 CI 覆盖率可能有偏，FPR 是否抬升以回归/消融基准实测为准（见 `docs/EXTERNAL_PROTOCOL.md` 对应章节）。
   - `policy_swap_greedy_random`（`greedy` → `random`，引擎原生 bot 策略开关）→ **FAIL**（`Cross-Version Meta Break`：85.4% vs 29.2% base，+56.2% causal，z=8.11，CI low 71.6%，exploit +35.4%），并给出同种子双生见证（`plague_volatile` vs `deathmaster_assassin`，base 1/31T → patched 0/31T，`causal_flip=True`）；初始 `ci_low=71.6% > 54%`，不触发 top-up。

---

## 7. 诚实边界（必须与结论一起引用）

1. **没有引擎内补丁 API**：essence-wars 0.12.0 公开 API 仅暴露牌组选择、`game_mode` 与内置 bot；无卡牌/牌组编辑、无数值补丁 hook、无自定义牌组加载。因此本案例是"真实引擎内容 + 真实引擎原生开关"的接入，不是"真实引擎数值补丁回放"。C++20/DSL/LoCM/mock 路径上的改卡补丁语义不在本案例覆盖范围内。
2. **构筑空间小**：12 个 `build_size=1` 的牌组；MAP-Elites/PSRO 端到端被真实驱动，但搜索空间对 QD 几乎退化（有放回抽样）——本案例的门禁数值是**接入级证据**，不是统计校准过的"补丁检出基准"。
3. **`axes` 是适配器校正描述符**（§4），不是引擎元数据；校正种子、排除镜像局均已在代码与上文固定并精确复现。
4. **引擎成熟度与上游可达性**：0.x Beta、单维护者、2026-02~03 的高频 0.x 发版；2026-12-28 复核时 PyPI 元数据登记的 GitHub 仓库页返回 HTTP 404（LICENSE 原文不可抓取，MIT 结论仅由 PyPI/已装 wheel 元数据支撑）。故 pin `==0.12.0`、启动时校验牌组名、默认拒绝未知版本；本案例可复现性依赖已安装（或从 PyPI 获取）的 `0.12.0` wheel。
5. **bot 即"玩家"**：双方为引擎内置确定性启发式 `greedy`（默认）或 `random`（可选），不是强 AI，也不是人类；`verideck.telemetry.v1` 的 `skill_expression` 未填（未测引擎 bot 技巧深度）。
6. **`fast_otk` 无引擎语义**：适配器以 `turns <= 5` 做协议兼容映射，实测确会偶发命中（见报告 §4 边界原文），不要把它当 OTK 诊断。
7. **平台范围**：仅在 Windows x64 + Python 3.13.16 + `essence-wars==0.12.0` cp313-win_amd64 wheel 实测；Linux/macOS/其他 Python 版本未实测。
8. **上游事实时效**：星标数、最新提交、未来版本行为未纳入契约；文档只对 2026-12-28 核实到的 PyPI 元数据、本机 0.12.0 行为与可访问的来源负责（来源与可信等级见 §1；上游仓库 URL 当日 404 已如实标注）。
9. **对照条件与 top-up 不对称**：`control_identical_rules_absolute_health`（原 `control_same_rules`）的 FAIL 来自绝对 meta 健康门禁（`UNCOUNTERED_THREAT`，`absolute_health_gate_passed=false`），与跨版本增量无关（`relative_regression_gate_passed=true`），top-up 在相同规则下永不触发；top-up 只作用于跨版本 Hold-out，且 C++ 初批固定 24 对、Python 为 24/32 对（`pop_size>=28`），两侧最终都扩至同一目标 96 对；`mode_switch_duel_attrition` 在 top-up 后仍 PASS，说明门禁捕获的是"足够大且可决断"的 Meta Break，而非任意显著因果差异。

---

## 8. 接入下一个真实开源引擎的检查清单

1. **核实选型**：确认存在可安装发行物、许可证允许（优先 MIT/Apache-2.0）、最近仍有发版/提交，并记录 URL 与可信等级；排除强 copyleft/GUI 耦合/工具链缺失者。
2. **先本机跑通**：装 pin 版本，确认 import、最小对局循环、确定性（同 seed 同轨迹）、终局奖励与回合字段。
3. **设计映射**：`catalog` 用引擎真实内容（牌组/英雄/单位表）；`build_size` 用真实构筑单位；`axes` 用可复现实测描述符并内嵌 + 提供 `--calibrate`；版本不同直接拒绝启动。
4. **写 stdio 适配器**：`info`/`simulate`/`quit`；非法输入返回 `{"error": ...}` 不退出；`replay_log` 首行含引擎版本/规则/种子，末行含结果；`fast_otk`/`infinite_loop` 语义如实注释。
5. **三连验证**：适配器 `--self-test` → `verideck doctor --cmd ...` → `benchmarks/run_<engine>_case_study.py`（遥测审计 + 真实门禁场景，**如实报告** PASS/FAIL 与假阴性）。
6. **文档收口**：新增接入文档；更新 `README.md` 诚实边界、`docs/HANDOVER.md`、`docs/NEXT_STEPS.md`；不把"真实引擎接入"写成"真实商业泛化"已解决——真实商业线上服、历史补丁与玩家卡组分布仍不在覆盖内。