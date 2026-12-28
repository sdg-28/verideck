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
     {"name":"MyGame_v1.0","build_size":4,"allow_duplicates":false,"max_copies":1,"catalog":[{"id":0,"name":"Iron Vanguard","cost":2,"role":"tank","axes":[2.0,0.0]}]}
     ```
2. **确定性单局模拟 (`simulate`)**
   - VeriDeck -> 战斗服：`{"op":"simulate","build_p0":[0,1,2,3],"build_p1":[4,5,6,7],"seed":123456789,"seed_str":"123456789","record_replay":false}`
   - 战斗服 -> VeriDeck：`{"winner":0,"turns":5,"fast_otk":false,"infinite_loop":false,"replay_log":[]}`
   - 说明：`winner` 为 `0`（P0 胜）、`1`（P1 胜）或 `-1`（平局）；`seed_str` 提供精确 63/64-bit 十进制种子字符串（防止 JS/Lua 宿主的 IEEE-754 53-bit 精度截断）；相同 `(build_p0, build_p1, seed)` 必须确定性复现。
3. **可选批量模拟 (`simulate_batch`)**
   - VeriDeck -> 战斗服：`{"op":"simulate_batch","matches":[{"build_p0":[0,1],"build_p1":[2,3],"seed":1,"seed_str":"1","record_replay":false}]}`
   - 战斗服 -> VeriDeck：`{"results":[{"winner":0,"turns":5,"fast_otk":false,"infinite_loop":false,"replay_log":[]}]}`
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

**v5.0.0 真实开源引擎参考实现（第三方非自研）**：`examples/essence_wars_stdio_server.py` 把开源卡牌对战引擎 Essence-Wars（MIT，PyPI `essence-wars==0.12.0`）接入本协议；`verideck doctor`、`verideck gate` 与 `benchmarks/run_essence_wars_case_study.py` 可直接使用（安装与映射说明见 `docs/ESSENCE_WARS_INTEGRATION.md`，实测见 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`）。
