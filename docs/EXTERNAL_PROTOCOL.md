# VeriDeck External Protocols (`verideck.telemetry.v1` / `verideck.sim.v1` / `verideck.project.v1`)

> **v4.0.0 冻结 Schema 与协议诊断工具**：
> - 实时外部战斗服 JSON-Stdio 线协议 Schema：[verideck.sim.v1.schema.json](schemas/verideck.sim.v1.schema.json)（所有 SDK 模板均显式宣告 `"protocol_version": "verideck.sim.v1"`，并通过 `python python/verideck_cli.py doctor --cmd "..."` 一键检测握手、确定性、回放见证、吞吐与优雅退出）
> - 统一项目配置 Schema：[verideck.project.v1.schema.json](schemas/verideck.project.v1.schema.json)（通过 `verideck init` / `verideck check-config` / `verideck run` 驱动端到端门禁、自动调平与协议自检）

## A. 离线对局遥测协议 (`verideck.telemetry.v1`)

任何外部双人对战游戏引擎（Unity / Unreal / 自研无头服务器 / 棋牌模拟器 / 格斗与 MOBA 对战服）只需按本协议导出 JSON 遥测文件，即可零改造直接接入 `python/analyze_report.py`，自动获得：

- 先后手 / 阵营 A 胜率与 **95% Wilson 置信区间**、平局率、平均对局时长
- **Entity-vs-Entity 支付矩阵**与 **两阶段最大熵纳什均衡**（均衡出场率、Meta 熵、极化率）
- **锚定 Bradley-Terry (MM)** 稀疏图实力排位（自动校正对手强弱，不要求全连接对局矩阵）
- 可选 **CRN 配对消融**（`ablation_pairs`）与 **单实体配对 SE 动态打标**（`OVERPOWERED` / `UNDERPOWERED` / `WATCH_HIGH` / `WATCH_LOW` / `BALANCED`）
- 离线自包含 **HTML + SVG 平衡审计报告**

## JSON Schema 示例

```json
{
  "protocol_version": "verideck.telemetry.v1",
  "game_meta": {
    "name": "Arena Duel 1v1",
    "genre": "moba",
    "players_per_match": 2,
    "duration_unit": "seconds",
    "benchmark_steps_per_sec": 0,
    "skill_expression": 0.92
  },
  "entities": [
    {"id": "hero_a", "name": "Vanguard", "role": "tank", "cost": 0},
    {"id": "hero_b", "name": "Shadowblade", "role": "assassin", "cost": 0}
  ],
  "matches": [
    {
      "match_id": 0,
      "p0_entity": "hero_a",
      "p1_entity": "hero_b",
      "winner": 0,
      "duration": 142.5
    }
  ],
  "ablation_pairs": [
    {
      "entity_id": "hero_a",
      "track": "meta",
      "pair_diffs": [0.5, 0.0, 0.5, -0.5, 0.0]
    }
  ]
}
```

## 字段规范

| 字段 | 必填 | 说明 |
| :--- | :--- | :--- |
| `protocol_version` | 是 | 固定 `"verideck.telemetry.v1"`，触发 `analyze_report.py` 自动识别 |
| `game_meta.name` | 是 | 游戏或实验名称（用于报告标题） |
| `game_meta.genre` | 否 | 品类标签（`moba` / `fighting` / `board` / `poker` / `autobattler` 等） |
| `game_meta.duration_unit` | 否 | 时长单位（默认 `"turns"`，实时网游可填 `"seconds"`） |
| `entities` | 是 | 参与平衡审计的实体清单（英雄 / 角色 / 棋手 / 构筑），含唯一 `id` 与 `name` |
| `matches` | 是 | 对局数组：`p0_entity`、`p1_entity`、`winner`（`0`=P0胜，`1`=P1胜，`-1`=平局）、`duration` |
| `ablation_pairs` | 否 | 可选 CRN 配对差分数组（每条记录 `pair_diffs` 为同种子实验组减对照组的净胜分差 `[-0.5, 0.5]`），用于自动计算配对 SE 与显著性打标 |

## 使用方式

```bash
python python/analyze_report.py examples/external_moba_telemetry.json --html moba_audit.html
```

---

# Live External Simulator Protocol (`SubprocessSimAdapter`, v3.3.0)

除了离线导入 `verideck.telemetry.v1` 对局日志，VeriDeck v3.3.0 还提供**跨语言持久子进程 JSON-Lines 协议**（`python/external_sim_bridge.py` 中的 `SubprocessSimAdapter`）。任何 Unity/C#、Unreal/C++、Rust、Go、Java 或 Node 无头战斗服务器只需按行读取 `stdin` JSON、向 `stdout` 输出单行 JSON（调试日志输出到 `stderr`），即可零胶水代码接入 **2D MAP-Elites + 红队 PSRO + Cross-Version 反事实门禁 + Witness Replay**。

## 消息协议（Newline-Delimited JSON）

1. **启动握手 (`info`)**
   - VeriDeck -> 战斗服：`{"op":"info"}`
   - 战斗服 -> VeriDeck：
     ```json
     {"protocol_version":"verideck.sim.v1","capabilities":["simulate_batch"],"name":"MyGame_v1.0","build_size":4,"allow_duplicates":false,"max_copies":1,"catalog":[{"id":0,"name":"Iron Vanguard","cost":2,"role":"tank","axes":[2.0,0.0]}]}
     ```
   - `capabilities` 为可选字符串数组（v6.2.0）：只有声明 `"simulate_batch"` 的服务端才会收到批量 RPC；未声明或旧版服务端自动保持逐场 `simulate` 回退，行为与 v6.1 完全一致。`protocol_version` 建议显式填写 `"verideck.sim.v1"`。
2. **确定性单局模拟 (`simulate`)**
   - VeriDeck -> 战斗服：`{"op":"simulate","build_p0":[0,1,2,3],"build_p1":[4,5,6,7],"seed":123456789,"seed_str":"123456789","record_replay":false}`
   - 战斗服 -> VeriDeck：`{"winner":0,"turns":5,"fast_otk":false,"infinite_loop":false,"replay_log":[]}`
   - 说明：`winner` 为 `0`（P0 胜）、`1`（P1 胜）或 `-1`（平局）；`seed_str` 提供精确 63/64-bit 十进制种子字符串（防止 JS/Lua 宿主的 IEEE-754 53-bit 精度截断）；相同 `(build_p0, build_p1, seed)` 必须确定性复现。
3. **可选批量模拟 (`simulate_batch`，v6.2.0 生产启用）**
   - VeriDeck -> 战斗服：`{"op":"simulate_batch","matches":[{"build_p0":[0,1],"build_p1":[2,3],"seed":1,"seed_str":"1","record_replay":false},...]}`
   - 战斗服 -> VeriDeck：`{"results":[{"winner":0,"turns":5,"fast_otk":false,"infinite_loop":false,"replay_log":[]},...]}`
   - 契约：`results` 必须与 `matches` 等长、同序；任一元素含非空 `"error"` 或 `winner`/`turns` 非法时 VeriDeck 抛出结构化 `RuntimeError`，绝不静默吞错。`SubprocessSimAdapter` 仅向声明 `capabilities:["simulate_batch"]` 的进程发送批量 RPC，并在客户端按 `BATCH_MAX_MATCHES=64` 切子批；单次批量超时随匹配数线性放大，上限 `MAX_BATCH_RPC_TIMEOUT_SEC=300s`（且不低于 `rpc_timeout_sec`）。`SubprocessSimPool` 在 worker 均声明能力时按 chunk 批量派发，否则保持逐场派发；结果与单场路径逐位一致（含 `replay_log` 与 `seed_str`）。
   - 已内置该协议并声明能力的参考/示例服务端：C++20 `examples/cpp_stdio_arena/arena_server.cpp`、`examples/mock_stdio_combat_server.py`、`examples/locm_stdio_server.py`、`examples/essence_wars_stdio_server.py`、Python/Node SDK 参考服务端（`sdk/python/verideck_sdk.py`、`sdk/node/verideck_sdk.mjs`）。自定义旧适配器无需修改。
   - **种子精度边界**：C++ arena 示例以 JSON 整数 `seed` 为准（不读取 `seed_str`；其扁平解析器直接读十进制整数 token，测试覆盖 >2^53 种子）；Python SDK / Node SDK / Essence-Wars / mock / LoCM 优先读取 `seed_str`（mock 与 LoCM 的单局与批量路径均已统一）。若宿主语言经 IEEE-754 数字解析，请同时实现 `seed_str` 优先解析。
   - **适配器接入清单（copy-paste checklist）**：
     1. `info` 中显式返回 `protocol_version:"verideck.sim.v1"` 与可选 `capabilities:["simulate_batch"]`；未实现批量时不要声明该能力，保持旧 `simulate` 即可。
     2. 为每个 `matches` 条目读取 `build_p0`、`build_p1`、`seed`（如为 JS/Lua/精确大整数宿主，优先 `seed_str`）与 `record_replay`；严格保持输入顺序。
     3. 返回 `{"results":[...]}`，长度必须等于 `matches` 长度；每个元素含 `winner`（-1/0/1）、`turns`（≥1）、`fast_otk`、`infinite_loop`、`replay_log`（`record_replay=true` 时非空），逐项与单局 `simulate` 完全一致。
     4. 单条或整批错误返回结构化 `{"error":"..."}` 帧（不要写 stdout 其它文本；日志写 stderr），不要崩溃退出。
     5. 由 bridge 负责 `BATCH_MAX_MATCHES=64` 子批切分、缩放超时（上限 300s）与响应校验；适配器无需自行分块。
     6. 自测至少覆盖：单局与批量结果 deep-equal（含 `replay_log`/顺序）、空 `matches`、畸形请求回 error 帧、大种子/`seed_str` 精度。
4. **优雅退出 (`quit`)**
   - VeriDeck -> 战斗服：`{"op":"quit"}`

## 健壮性与超时保护

- **异步 `stderr` 排空**：`SubprocessSimAdapter` 启动独立守护线程持续读取子进程 `stderr`（保留最近 64 行环形缓冲），战斗服可安全输出诊断日志而不触发 OS 管道缓冲区死锁。
- **RPC 超时熔断**：构造函数支持 `rpc_timeout_sec`（默认 `30.0` 秒），单次 `info`/`simulate` 超时后自动终止子进程并抛出含 `stderr` 尾部的 `TimeoutError`。

## 多进程并发池与零胶水 CI CLI (`SubprocessSimPool`, v3.5.0)

- **多进程持久管道池 (`SubprocessSimPool`)**：拉起 `N` 个独立子进程并经 `simulate_batch` 并发派发对局；主线程先按原序完成全部 RNG 抽样再分发并严格按输入顺序汇总，确保 `workers=1` 与 `workers=N` 产生 **100% 比特级一致** 的门禁报告。
- **零胶水 CI 命令行入口（`exit 0` PASS / `exit 2` FAIL）**：无需编写任何 Python 胶水代码，直接对接任意语言战斗服二进制：

```bash
python python/external_sim_bridge.py \
  --base-cmd "./my_battle_server --version base" \
  --patched-cmd "./my_battle_server --version patched" \
  --workers 4 --verify-parity \
  --out-json gate_report.json \
  --out-pr-md pr_audit.md \
  --out-workbench gate_workbench.html

# 自动修复任意外部 JSON-Stdio 引擎的连续/离散数值参数（v3.6.0）
python python/external_auto_balance.py \
  --cmd-template "./my_battle_server --mult {mult} --p0-bonus {p0_bonus}" \
  --reference-cmd "./my_battle_server --mult 1.05 --p0-bonus 0.0" \
  --param mult:float:1.0:2.5:2.35 --param p0_bonus:float:-0.2:0.5:0.35 \
  --workers 4 --out-patch repaired_params.json --out-pr-md repair_pr.md
```

## 端到端参考实现与自测

```bash
python examples/mock_stdio_combat_server.py --self-test --out-json stdio_gate.json
python python/analyze_report.py stdio_gate.json --html stdio_gate.html
python benchmarks/run_locm_case_study.py --workers 4
python examples/run_cpp_stdio_gate.py --workers 4 --ipc-bench-matches 1000
```

**v5.0.0 真实开源引擎参考实现（第三方非自研）**：`examples/essence_wars_stdio_server.py` 把开源卡牌对战引擎 Essence-Wars（MIT，PyPI `essence-wars==0.12.0`）接入本协议；`verideck doctor`、`verideck gate` 与 `benchmarks/run_essence_wars_case_study.py` 可直接使用（安装与映射说明见 `docs/ESSENCE_WARS_INTEGRATION.md`，实测见 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`）。该适配器自 v5.1.0 起同时支持 `seed_str`（`resolve_request_seed`：数字串精确解析为 63-bit 整数并优先于 `seed`，非法/负数按结构化 `error` 拒绝）与 `seed` 回退；`--self-test` 覆盖 `policy=random` 确定性。

---

# Cross-Version Meta Break 的二阶段功效感知 Hold-out 增补（Sequential Power-Aware Top-up，v5.1.0）

当 `Cross-Version Meta Break` 的初始 Hold-out 处于"效应量/因果条件已成立、但置信下界落在阈值附近"的统计模糊带时，门禁会**一次性**追加独立种子配对并池化重算。该机制在 C++ `run_patch_verification` 与 Python `run_external_patch_gate` 两侧语义一致。

## 1. 触发条件与流程

- **初始 Hold-out**：C++ 固定 `24` 对（48 局）；Python 为 `24` 对（`pop_size >= 28` 时为 `32` 对）。`rng` 种子独立派生（`cross_version_holdout` 域），与 v5.0 的初批完全一致。
- **追加资格（全部满足才触发）**：
  - `enable_cross_version_topup = true`（默认）且 `cross_version_topup_target_pairs > 初始对数`；
  - `exploit > 0.12 && causal_delta > 0.08 && diff_z >= 2.0`（沿用既有确认条件，不做改动）；
  - `cross_version_topup_ci_floor <= ci_low <= cross_version_ci_threshold`（默认 `[0.42, 0.54]`；注意 `ci_low == 0.54` 在模糊带内会触发增补，而最终仍要求 `ci_low > 0.54` 才判 FAIL）。
- **增补与池化**：用**独立派生种子**（`cross_version_topup` 域）追加配对直至目标对数（默认 `96` 对 = 192 局；仅对当前唯一 champion 执行），与初批全部配对记录合并后重算均值、ddof=1 样本标准差、`diff_z`、95% CI（截断到 `[0,1]`）、`exploit` 与双生反事实见证。
- **最终判定**：仍按**原封不动的四条件** `ci_low > 0.54 && exploit > max_cross_version_exploit (0.12) && causal_delta > 0.08 && diff_z >= 2.0`（`ci_low` 阈值可经 `cross_version_ci_threshold` 配置），只执行一次增补，**禁止二次追加**。
- **不触发时**：输出与 v5.0 逐位一致（顶端 `br_wr/base_wr/causal_delta/diff_z/ci_low/exploit/games` 即初批值，`top_up_triggered=false`）。

## 2. 配置键与默认值

| 位置 | 键 | 默认 | 说明 |
| :--- | :--- | :--- | :--- |
| `patch.json` `thresholds` / `GateThresholds` / `PatchThresholds` | `cross_version_ci_threshold` | `0.54` | 确认用 `ci_low` 阈值（未触发增补时也可独立使用）；须在 `(0, 1]` |
| 同上 | `cross_version_topup_ci_floor` | `0.42` | 模糊带下界（`ci_low < 0.42` 视为欠功效，不追样本直接 PASS）；须在 `[0, cross_version_ci_threshold]` |
| 同上 | `cross_version_topup_target_pairs` | `96` | 池化目标对数；须为 `[1, 1024]` 的整数（**硬上限 1024 对**，Python `MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS` 与 C++ `kMaxTopupTargetPairs` 一致，防误配导致超长运行）；C++ `parse_patch_json` 对非数/越界抛异常；Python `GateThresholds` 构造时校验；CLI 设 `0` 表示禁用（负值或 >1024 为参数错误） |
| 同上 | `enable_cross_version_topup` | `true` | **布尔开关**：C++ `PatchThresholds` 与 JSON `patch.json` `thresholds.enable_cross_version_topup`；Python `GateThresholds` 与 `verideck.project.json` `thresholds.enable_cross_version_topup`（`project_config.py` 校验其为 bool） |
| CLI（`external_sim_bridge.py`） | `--cv-topup-target-pairs <int>` / `--no-cv-topup` | `96` / 不填 | 0 或 `--no-cv-topup` 禁用 |

**筛选与终审的阈值策略（`external_auto_balance.py`，防止 top-up 扰动 ES 适应度地形）**：自动调平器的 Stage 1/2（候选搜索与 Hold-out 入围）显式使用 `enable_cross_version_topup=False` 的快速 24/32 对基线 Hold-out；只有 Stage 3 无偏最终确认使用完整生产门禁（top-up 启用）。因此调平搜索结果与 v5.0 保持同一适应度口径（v5.1.0 实测：top-up 一旦进入筛选阶段会改变被选冠军，导致 `run_live_combat_drill.py` Drill 2 的最终确认因 Red-Team `UNCOUNTERED_THREAT` 而失败；筛选阶段关闭后 3/3 drill 恢复 PASS）；正式 CI/发布门禁（`verideck gate`、`--verify-patch`、`run_external_patch_gate` 默认）始终启用 top-up。

## 3. 报告字段（`cross_version` 对象）

- 原有字段 `br_wr`、`base_wr`、`causal_delta`、`diff_z`、`ci_low`、`exploit`、`games`（以及 `deck`/`scout_max_causal_delta`/`witness`）：**始终为最终池化值**（未触发 = 初始值）。
- 新增审计字段：`top_up_triggered`（bool）、`top_up_initial_pairs`、`top_up_added_pairs`、`top_up_final_pairs`、`initial_br_wr`、`initial_base_wr`、`initial_causal_delta`、`initial_diff_z`、`initial_ci_low`、`initial_exploit`、`initial_games`。
- 触发时门禁 reason 文本与 stdout/CLI 行追加 `hold-out pairs 24->N (power-aware top-up; initial CI low X%)` 与 `cv_topup_pairs=24->N`；`--verify-parity` 额外比对 `cv_topup_triggered` 与 `cv_final_pairs`。

## 4. 统计口径诚实披露（必读）

- 该增补**不是**严格 group-sequential / α-spending 过程（无 OBF/Pocock 边界或 α 消耗），也没有采用组合 p 值/组合检验；它是"预先固定模糊带 + 一次性增补 + 用池化样本重算朴素 CI"的功效补救。
- 中期查看后按结果决定追加样本、再按名义 1.96 常规区间判断，会抬高 I 类错误（Proschan & Hunsberger 1995 https://digirepo.wip.nlm.nih.gov/txt/nlm:nlmuid-101760568-pdf ；FDA 2019 Adaptive Designs 指南 https://www.hhs.gov/guidance/sites/default/files/hhs-guidance-documents/FDA/28545126fnl.pdf）；promising zone 设计只有在增补区域预先固定时才可沿用常规检验（Mehta & Pocock 2011 https://onlinelibrary.wiley.com/doi/pdf/10.1002/sim.4102 ；ICH E20 https://www.hhs.gov/guidance/sites/default/files/hhs-guidance-documents/FDA/e20_adaptive_designs_for_clinical_trials.pdf）。本实现固定了模糊带 `[0.42, 0.54]`、目标对数与"仅一次"，但仍**不宣称 FPR 已被解析控制**；FPR 影响以经验基准实测为准（8 场景回归基准 + 多种子门禁消融基准 `V3_VeriDeck_Full` 对照）。
- 可选停止后朴素 CI 的名义覆盖率可能偏倚（可高估或低估，方向不定），报告中 `ci_low` 应理解为附带披露的池化样本近似区间，而非严格频率学覆盖保证。

## 5. 关联的模板一致性检查与发布回归（v5.1.0）

```bash
python python/sim_protocol.py --check-templates       # 4 个多语言模板 ↔ schema required tokens 静态断言（required 由 $defs 推导；optional 为人工维护在产子集，optional_not_enforced 列出 axis_names/seed_str/record_replay；含 Node 模板复用 SDK 校验）
python python/test_cross_version_topup.py             # 方向 E top-up 单元测试（纯标准库）
pwsh scripts/verify_release.ps1 -Quick                # 编译 + CTest + 54 组单测 + 全部自测/doctor/模板检查
```
