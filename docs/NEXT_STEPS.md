# VeriDeck 接手记录与下一步方向（2026-12-28，v5.1.0）

## 0. 当前状态快照

| 项目 | 值 |
| :--- | :--- |
| 版本 | **`v5.1.0`（SemVer MINOR）**：方向 E 二阶段功效感知 Cross-Version Hold-out Top-up（核心）+ 方向 A/D 顺手项 + 方向 B 本地一键发布回归；线协议/Schema/既有 CLI·SDK 无破坏性变更 |
| Git | 分支 `main`；基线 `2647589`（tag `v5.0.0`）；本文件随 v5.1.0 发布提交一同入库，annotated tag `v5.1.0`，工作区干净 |
| 远端 | **仍未配置 remote，本机无 `gh`**；`.github/workflows/verideck-ci.yml` 已新增 v5.1.0 步骤（`--check-templates`、`test_cross_version_topup.py`、Node 模板 doctor），但**远端双平台 CI 未实际执行**，本版全部证据来自本地 Windows 全量验证 |
| 引擎依赖 | 不变：`essence-wars==0.12.0`、`open-spiel 2.0.2`、`royalesim 0.1.76` 已装于本机 Python 3.13.16；`tope` 无新 Python 第三方依赖 |
| 交接文档 | `README.md`（标题/能力矩阵/诚实边界/条目 21/§7.2/里程碑）、`docs/HANDOVER.md`、`docs/ESSENCE_WARS_INTEGRATION.md`、`docs/EXTERNAL_PROTOCOL.md`（新增 Top-up 规范章节）、`docs/SDK_QUICKSTART.md`、`docs/schemas/verideck.project.v1.schema.json`、`scripts/verify_release.ps1`（新）均已同步 |

## 1. SemVer 判定与是否分次发布

- **版本号：`v5.1.0`（MINOR）**，依据 [SemVer 2.0.0](https://semver.org/#semantic-versioning-200)（A 级，官方规范）：
  - 未删除/改写任何既有公共 API、CLI 参数、`verideck.sim.v1` 线协议或 Schema；`cross_version` JSON 只新增可选字段（`top_up_*`、`initial_*`），原有字段含义与数值在不触发 top-up 时与 v5.0 逐位一致（C++ 单测 `test_v51_cross_version_power_aware_topup` 以禁用开关断言初批统计逐位相等）。
  - 新增阈值为向后兼容的可选配置；C++ `PatchThresholds` 新增字段默认值与原硬编码完全等价。
  - `cache_format_version` **保持 `4.1.0`**（磁盘缓存布局未变）；版本串 `5.1.0` 仅进 `engine_version` 等结果元数据。
  - 与 v4.2.0 先例一致：该项目在**收紧校验但无契约删除**时仍发 MINOR。
  - **为何不是 v6.0.0（MAJOR）**：只有把"同一引擎配置的 PASS/FAIL 判定结论"视为对外冻结契约（不允许任何翻转）时才成立 MAJOR。本项目 README 明确门禁定位为"辅助回归门禁"，且门禁阈值/算法本就随版本演进；`mode_switch_duel_attrition` 的判定在 v5.0 与 v5.1.0 实际都仍是 PASS（只是叙事从"疑似假阴性"修订为"96 对精确 PASS"），并不构成既有结论翻转。
  - **为何不是 PATCH**：新增了可配置字段、CLI 开关、行为分支与公开文档化的门禁机制，属"向后兼容的新功能"，符合 MINOR。
- **发布策略：一次发布（不拆两次）**。方向 E 与 A/D/B 互不依赖但同属向后兼容增量；E 的验收本身需要 A（模板一致性）、D（`--report-out ~`/`seed_str` 自测）、B（一键回归脚本）同批进入 CI 与发布验证，拆成两次会让 v5.1.0 的测试/文档/脚本出现"半套"，且 SemVer 收益为零。因此一次提交 + 一个 annotated tag `v5.1.0`。

## 2. 本轮（v5.0.0 → v5.1.0）关键改动

### 2.1 方向 E（核心）：Sequential Power-Aware Cross-Version Hold-out Top-up

- **问题**：Cross-Version Meta Break 的 Hold-out 只有初始 24 对（Python `pop_size>=28` 时 32 对）；高方差引擎上配对 SE 约 7.5%，`ci_low > 0.54` 在 24 对时等效要求观测胜率 ~68.7%，对 62.5% 量级的真实 Meta Break 功效不足（欠功效 → 不确定性被误读为"无信号"）。
- **机制**（Python `python/external_sim_bridge.py` 与 C++ `cpp/include/verideck/patch.hpp` / `cpp/src/patch.cpp` / `cpp/src/main.cpp` 同步）：
  1. 初始 Hold-out（C++ 固定 24 对；Python 24 对 / `pop_size>=28` 时 32 对），种子独立派生（`cross_version_holdout` 域）。
  2. **一次性**资格判定 `cross_version_topup_eligible`：`enable_cross_version_topup=true`、`target > initial_pairs`、`exploit > max_cross_version_exploit(0.12)`、`causal_delta > 0.08`、`diff_z >= 2.0`，且 `cross_version_topup_ci_floor <= ci_low <= cross_version_ci_threshold`（默认 `[0.42, 0.54]`）。
  3. 资格成立时：仅对当前唯一 champion，用独立派生种子（`cross_version_topup` 域）追加配对至目标对数（默认 **96 对 = 192 局**），在合并池上重算均值、ddof=1 样本 SD、`diff_z`、95% CI（截断 `[0,1]`）、`exploit`、双生见证；**禁止二次追加**。
  4. 最终判定沿用**原封不动的四条件** `ci_low > 0.54 && exploit > 0.12 && causal_delta > 0.08 && diff_z >= 2.0`（`ci_low` 阈值经 `cross_version_ci_threshold` 可配）；**未放宽 0.54**。
  5. 不触发时输出与 v5.0 逐位一致；触发时顶层 `br_wr/base_wr/causal_delta/diff_z/ci_low/exploit/games` 始终为**最终池化值**，`initial_*` 保留初批审计值。
- **配置/接口**：`GateThresholds`/`PatchThresholds` 新增 `cross_version_ci_threshold=0.54`、`cross_version_topup_ci_floor=0.42`、`cross_version_topup_target_pairs=96`、`enable_cross_version_topup=true`；`patch.json` 与 `verideck.project.json` 的 `thresholds` 白名单均接受这四个键（`enable_cross_version_topup` 必须为 bool；`target_pairs` 必须为 `[1, 1024]` 整数；`floor ∈ [0, threshold]`；`threshold ∈ (0, 1]`），C++ `parse_patch_json` 对非法值抛异常。**硬上限 1024 对**（Python `MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS` / C++ `kMaxTopupTargetPairs`）在使用点再次 clamp，防误配/属性篡改导致超长运行。
- **CLI**：`--cv-topup-target-pairs <int>`（默认 96；0 禁用；负值或 >1024 为参数错误）、`--no-cv-topup`；`--verify-parity` 新增校验 `cv_topup_triggered` 与 `cv_final_pairs`；stdout 行触发时追加 `| cv_topup_pairs=24->96`。
- **报告显示**：`python/pr_comment.py`、`python/analyze_report.py` 在触发时显示 Power-aware top-up 注记（初批→最终对数与初始 CI low）。
- **自动调平器的筛选 vs 终审策略（对抗审查发现后修复）**：`python/external_auto_balance.py` 的 Stage 1 搜索与 Stage 2 Hold-out 入围显式使用 `_screening_thresholds()`（关闭 top-up，保留 v5.0 的 24/32 对快速 Hold-out 与同一 ES 适应度地形）；仅 Stage 3 无偏最终确认使用 `_final_confirmation_thresholds()`（完整生产门禁，top-up 启用）。原因见 §2.6 P1-1。
- **测试**：
  - Python 新文件 `python/test_cross_version_topup.py`（纯标准库，36 项断言全 PASS）：默认值、P1 真实 mode_switch 初始摘要（62.5%/47.8%/12.5%/z=5.13）可触发、P2 合成 24+72→96 对配对数组（池化均值 67/96、ddof=1 手算 CI 参考、过线触发；初始 24 对不触发）、N1 control 不触发、N2 policy_swap 不触发、N3 `exploit==0.12` 不触发、N4 `ci_low=0.419` 不触发、N5a/b/c 边界（0.42 触发、0.54 触发、0.5401 不触发）、N6 目标已达不触发、N6b 32 对分档可触发、N7 关闭开关、`project_config` 解析/白名单/非法配置拒绝（含 bool 键、上限、floor>threshold）。
  - C++ 新测试 `test_v51_cross_version_power_aware_topup`（注册进 `patch` suite，patch suite 7/7）：阈值解析 + 7 类非法 JSON 抛异常（含小数值 96.5） + `enable=false`/target=1024 合法解析 + 默认审计字段 + TP top-up 注记（24->96）+ 2 个 FP guard（池化 ci_low 0.53 PASS；ci_low 0.70 但 exploit 0.10 PASS）+ 真实 `run_patch_verification` 集成（patch.json `ci_threshold=0.99, floor=0.0, target=32` 强制触发：初始 24 对/48 局、triggered、added 8、final 32 对/64 局、初始 exploit>0.12/delta>0.08/z>=2；`enable=false` 时 48 局/24 对且 initial 统计逐位相等）。
  - C++ 单元测试总数由 53 组增至 **54 组**（`--suite all` 54 PASS）。

### 2.2 实测口径修订（诚实披露，不夸大）

- **Essence-Wars `mode_switch_duel_attrition`**：初始 24 对 `br_wr 62.5%`、base `29.2%`、`+33.3 pp`、`z=5.13`、`ci_low 47.8%`、`exploit 12.5%`（落在模糊带 `[0.42,0.54]` 且其余条件满足 → 触发一次 top-up）；**96 对（192 局）池化后**：`br_wr 58.85%`、base `35.42%`、`causal_delta +23.44 pp`、`z=7.93`、`ci_low 51.3%`、`exploit 8.85%` → **门禁仍 PASS**（未达 `ci_low > 54%` 与 `exploit > 12%` 的预注册判据）。
- 结论：top-up 把 24 对高方差边缘读数精确化为"真实但未达 effect-size 红线的因果效应"→ **决断性 PASS**。**不是**"把假阴性改判为 FAIL"，也**没有**放宽 `0.54`。v5.0.0 文档中"验收：`mode_switch_duel_attrition` 应判 FAIL"的口径本身不成立，已在本版全面修订（README 条目 20 附 v5.1.0 复核注记 + 条目 21；ESSENCE_WARS_INTEGRATION §6/§7；本文件 §2.2 与 §5）。
- 同一门禁对 `policy_swap_greedy_random` 仍 FAIL（初始 `ci_low 71.6% > 54%`，不触发 top-up），`control_same_rules` 仍 FAIL（绝对 meta 健康门禁 `UNCOUNTERED_THREAT`，top-up 因 `causal_delta=0` 永不触发）。三者对照见重生成的 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md` §3.3 审计表。

### 2.3 方向 A：多语言模板一致性 + Node SDK 复用

- `sdk/node/verideck_sdk.mjs`：`validateMatchResult` 改为 `export function`（仍零 npm 依赖）；`examples/sdk_templates/node_stdio_server.mjs` 相对导入复用该校验（`import { validateMatchResult } from "../../sdk/node/verideck_sdk.mjs"`），`node --check` 通过，`verideck doctor` Node 模板 6/6 PASS。
- `python/sim_protocol.py`：新增 `TEMPLATE_FILES`、`check_templates_against_schema()`（从 `docs/schemas/verideck.sim.v1.schema.json` `$defs` 推导 required tokens，检查 C#/Go/Rust/Node 4 个模板；并检查 Node 模板复用 SDK 校验）；`--check-templates` 输出 JSON；`--self-test` 增断言（实测 `ok: true`、`templates=4/4`、`missing=[]`）。C#/Go/Rust 本机无编译器（`dotnet`/`go`/`rustc` 不存在），静态检查不等于编译（已在 `docs/SDK_QUICKSTART.md` 写明）。

### 2.4 方向 D：干净收尾

- `benchmarks/run_historical_patch_replay.py`：`_resolve_report_path` 使用 `Path(report_out).expanduser()`（`~` 可展开；canonical guard 仍拒绝覆盖已提交报告，self-test 新增 2 断言并打印 `report_guard=7/7 PASS`）。
- `examples/essence_wars_stdio_server.py`：新增 `_SEED_STR_RE`、`resolve_request_seed(req)`（`seed_str` 数字串优先于 `seed`，精确解析为 63-bit 整数；非法/负数拒绝；保留 `seed` 回退）；`serve_stdio` 调用该函数；`--self-test` 新增 2c（63 位 `"5648426374100168515"` 覆盖 float 精度丢失风险、int 回退、4 类非法 payload 拒绝、负 seed_str 拒绝、同 seed 两次结果逐位一致）与 2d（`policy="random"` 两次结果逐位相等），实测全 `[OK]`。

### 2.5 方向 B：本地一键发布回归 + CI 步骤

- 新文件 `scripts/verify_release.ps1`：`-Quick`（静态检查 → CMake 重编 → 7 个 CTest → 54 组 C++ 单测 → 方向 E 单测 → 双 SDK 自测/doctor → 协议/模板/配置/调平器/PR 评论/工作台自测 → 4 个示例适配器 → 历史回放/真实引擎自测）约 2–3 分钟；默认全量再追加工作台 live 自测、8 场景回归基准、5 seeds 门禁消融、LoCM 案例、实战演练、历史回放全量、Essence-Wars 案例全量并重生成 canonical 报告。逐步日志写 `build/release_verify/<step>.log`，汇总写 `summary.json`，任一失败退出码 1。`-SkipCanonical`/`-SkipEssenceWars`/`-Reconfigure`/`-CMake`/`-CTest` 可选。
- `.github/workflows/verideck-ci.yml`：在 smoke 步骤新增 `python python/sim_protocol.py --check-templates`、`python python/test_cross_version_topup.py`、`python python/verideck_cli.py doctor --cmd "node examples/sdk_templates/node_stdio_server.mjs --demo"`。**如实说明**：仓库无 remote、本机无 `gh`，GitHub Actions 未实际运行；脚本仅在本机 Windows（pwsh 7.6.4 / Python 3.13.16 / Node v22.23.2 / CLion 自带 CMake）全量验证。

### 2.6 独立对抗审查与返工（Wave 1 → 修复 → Wave 2 复审）

- **Wave 1 结论：FAIL（条件性）**，P0=0、P1=1、P2=3、P3=4（报告：`adversarial_review_v51_wave1.md`，只读独立 Agent `s_000qbo6unFK`）。已证实正确项包括：C++/Python 谓词与池化统计逐位一致（12 组边界探针 + 30 组手算参考）、种子独立确定、字段口径正确、版本号全仓一致、`cache_format_version=4.1.0`、无 BOM/无跟踪临时文件、探测数值与文档口径自洽无夸大、消融 FPR 0/10、回归 Recall 5/5 FPR 0/3。
- **修复清单**：
  - **P1-1（阻塞）**：`run_live_combat_drill.py` Drill 2 在 v5.1 全量回归失败（Stage 3 终审 `EmpiricalExploit=37.5%`、`UNCOUNTERED_THREAT`、Gate=FAIL、rc=1）。已用只读 trace 定位：全流程 37 次 gate 调用中仅 1 次触发 top-up（`initial_ci_low=53.6% → pooled 60.5%`），但 `external_auto_balance.py` 的搜索/入围阶段也走默认阈值，top-up 改变了候选损失与 ES 轨迹，最终选出的冠军在独立终审 seed 上被 Red-Team 判 `UNCOUNTERED_THREAT`。**修复**：筛选阶段（Stage 1/2，共 3 处调用）显式关闭 top-up，仅 Stage 3 无偏最终确认（2 处调用）使用完整生产门禁。修复后复测：`run_live_combat_drill.py` **3/3 PASS**（Drill 2 复现 v5.0 结果：champion `(1.0919, 0.0187, 1.5938)`、`Final Confirm PASS`、`Loss 2.885→0.291`、`EmpiricalExploit=0.0%`），`external_auto_balance.py --self-test` PASS（并已加入 `verify_release.ps1` 快检步骤）。
  - **P2-1**：`enable_cross_version_topup` 未进 JSON 白名单 → 已加入 C++ `parse_patch_json`（必须为 bool）、Python `project_config.py` `ALLOWED_THRESHOLD_KEYS`（校验 bool、`_build_thresholds` 正确转换）、`docs/schemas/verideck.project.v1.schema.json` `thresholds` 属性（含新增数值键），并补 Python/C++ 单测。
  - **P2-2**：`target_pairs` 无上限/无取值校验 → Python `GateThresholds.__post_init__` 与 C++ `parse_patch_json` 统一校验：`target_pairs ∈ [1, 1024]`（硬上限）、`floor ∈ [0, threshold]`、`threshold ∈ (0, 1]`；`llround` 前先做有限性与范围检查避免 `uint32_t` 回绕；使用点（`cross_version_topup_eligible`、Stage 2b、C++ `run_patch_verification`）再次 clamp 至 1024；CLI 负值/超上限报 `ap.error`。测试新增 7 类非法 JSON 抛异常 + 合法边界（1024、`enable=false`）+ Python 7 项校验断言。
  - **P2-3**：`external_auto_balance.py` 5 处门禁调用未传阈值的意图已按 P1-1 明确落地并文档化（`docs/EXTERNAL_PROTOCOL.md` 新增"筛选与终审的阈值策略"段；README 条目 21；代码 docstring）。
- **Wave 2 复审：PASS**（同一独立 Agent 复审最终 diff 与文档，见 §3 末尾"Wave 2 复审结论"）。

## 3. 实机验证证据（2026-12-28，Windows x64 / Python 3.13.16 / Node v22.23.2 / CMake(CLion)）

命令：`pwsh scripts/verify_release.ps1`（全量；日志 `build/v51_release_full2.log` 与 `build/release_verify/*.log`）。

| 步骤（按执行顺序，`build/v51_release_full2.log` / `build/v51_release_full2_summary.json`） | 结果 |
| :--- | :--- |
| `compileall` / `node-syntax`（SDK + Node 模板） | PASS |
| `cmake-build-release`（Release，9 目标） | PASS（0.3s，增量重链） |
| `ctest-7-suites` | PASS **7/7**（69.1s） |
| `cpp-unit-all-54`（`verideck_tests.exe --suite all`） | PASS **54/54 组**（77.0s；含 `test_v51_cross_version_power_aware_topup`） |
| `python-direction-e-topup-tests` | PASS **36/36**（1.0s） |
| `python-sdk-selftest` / `node-sdk-selftest` | PASS |
| `node-template-doctor`（Node 模板复用 SDK 校验） | PASS **6/6** |
| `sim-protocol-selftest` / `sim-protocol-check-templates` | PASS（`templates=4/4`、17 tokens、`ok=true`；`optional_not_enforced=[axis_names, seed_str, record_replay]`） |
| `verideck-cli-version` | `v5.1.0`（protocol 1.1 / engine 5.1.0） |
| `verideck-py-capi-selftest` / `project-config-selftest` / `autobalance-selftest` / `table-patch-mapper-selftest` / `pr-comment-selftest` / `workbench-generator-selftest` | 全部 PASS（`project_config` neg 6/6、example_gate PASS；`external_auto_balance 2D self-test` Final Confirm PASS） |
| `python-sdk-doctor-demo` / `node-sdk-doctor-demo` | PASS 各 6/6 |
| `mock-stdio-selftest` / `locm-stdio-selftest` / `custom-autobattler-adapter`（含 `analyze_report.py` HTML 渲染） | PASS |
| `historical-replay-selftest` | PASS（`report_guard=7/7`，含 `~` 展开 2 断言） |
| `essence-wars-adapter-selftest` | PASS（含 2c `seed_str` 精确性、2d `policy=random` 确定性） |
| `essence-wars-doctor` | PASS 6/6 |
| `essence-wars-case-study-selftest` | PASS（26.4s） |
| `workbench-live-selftest` | PASS（11.6s） |
| `regression-bench-8-scenarios` | PASS **8/8**：Recall **5/5 (100%)**、FPR **0/3 (0%)**，Mean 8.48s（68.0s） |
| `gate-ablation-fpr-seeds5` | PASS：`V3_VeriDeck_Full` Recall **20/20 (100%)**、Control FPR **0/10 (0%)**（vs IntraOnly 7/20；70.7s） |
| `locm-case-study` | PASS（24.0s） |
| `live-combat-drill` | PASS **3/3**（85.2s；Drill 1 PASS 19.9s、**Drill 2 PASS 34.8s**——`Final Confirm PASS`、`Loss 2.885→0.291`、`EmpiricalExploit=0.0%`、champion `(1.0919, 0.0187, 1.5938)`（与 v5.0 逐位一致）、Drill 3 PASS 30.3s 含 Node ES-module 实跑 `1w==4w` parity） |
| `historical-replay-full` | PASS（135.1s；6 场景 **Recall 5/5**、Benign Control **FPR 0/1**；重生成 `benchmarks/HISTORICAL_PATCH_REPLAY_REPORT.md` v5.1.0） |
| `essence-wars-case-study-full` | PASS（129.7s；重生成 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md` v5.1.0：`control_same_rules` FAIL / `mode_switch_duel_attrition` PASS（24→96 对池化）/ `policy_swap_greedy_random` FAIL，§3.3 top-up 审计表与 `build/probe_mode_switch_duel_attrition.json` 一致） |
| **汇总** | **34/34 步 PASS，0 failed，0 skipped；`RESULT: PASS (all steps green, 0 skipped)`** |

- **时间线如实说明**：上述 34 步全量 PASS 完成后，仅对 3 个非基准文件做了 Wave 1 P3 收尾（`python/sim_protocol.py` `--check-templates` 增补可选字段来源/未强制项透明输出、`examples/verideck.project.example.json` 登记新阈值键、`scripts/verify_release.ps1` CMake/CTest 探测改为环境变量+多候选路径）。这些改动已单独复检：`sim_protocol.py --self-test` PASS（`templates=4/4 (17 tokens)`）、`sim_protocol.py --check-templates` `ok=true`、`project_config.py --self-test` PASS、`verify_release.ps1 -Quick` **27/27 步 PASS**；它们不影响回归/消融/案例/回放/演练的数值，故未为纯文档/探测收尾再次重跑 ~9 分钟全量基准。
- `benchmarks/REGRESSION_BENCHMARK_REPORT.md` 表头沿用脚本历史文案（v3.4.0 标题未改），数据行为本次 v5.1.0 重生成（Recall 5/5、FPR 0/3）；`benchmarks/LOCM_CASE_STUDY_REPORT.md` 表头同样沿用脚本历史文案（v3.5.0），数据行为本次运行结果。
- **Wave 2 之后（仅 P3 非阻塞项收尾，不触碰基准数值）**：C++ `parse_patch_json` 拒绝 `cross_version_topup_target_pairs` 小数值（与 Python 对齐，补 1 条抛异常断言）；`sim_protocol.py` docstring 修正为批处理 RPC 不在静态模板检查范围；README 条目 20 补注 v5.1.0 已对齐 `5.1.0`。复检：`cmake --build` Release 重链、`verideck_tests.exe --suite patch` PASS（含新断言）、`python/test_cross_version_topup.py` PASS、`verify_release.ps1 -Quick` **27/27 PASS**。

Wave 2 复审结论：**PASS**（同一只读独立 Agent `s_000qbo6unFK`，2026-12-28；报告 `adversarial_review_v51_wave2.md`，168 行）。计数 **P0=0、P1=0、P2=0、P3=5（均为非阻塞 nit）**：P1-1、P2-1~3、P3-1~3 逐条闭环核实通过；独立复跑 `run_live_combat_drill.py` **3/3 PASS**（75.62s，冠军 `(1.0919, 0.0187, 1.5938)`、`Loss 2.885→0.291`、Final Confirm PASS，与全量日志 `build/v51_release_full2.log` 逐位一致）；`verideck_tests.exe --suite all` 54/54、Python 36 项、`--check-templates` 4/4、回归/消融/历史/案例数字全部对得上。5 项 P3：① C++ 接受 target 小数值经 `llround` 取整、Python 拒绝（Wave 2 后已收紧为双侧拒绝，仅该 P3 做了代码收尾）；② `sim_protocol.py` docstring 原提 `simulate_batch` 实际清单不含（Wave 2 后已修正措辞，批处理 RPC 不在静态检查范围）；③ 残留历史文案（README 条目 20"对齐 5.0.0"、LOCM 报告表头 v3.5.0，均为历史条目/脚本标题，已补注）；④ `-Quick` 27/27 与 `ProgramFiles(x86)` 回退路径审查者未独立执行（Main 自查已执行）；⑤ Drill 2 `EmpiricalExploit=0.0%` 仅 autobalance 自测日志有旁证、drill 摘要行未单独打印。**未核实项**：4 个 hhs/wiley URL 403、NLM 链接 SSL 失败（反爬/环境原因，不判失效；仅 semver.org 200）；远端 CI 未实跑（无 remote/无 `gh`）；C#/Go/Rust 模板未编译。**残留风险判断**：全量 PASS 后改动均为非基准文件/校验收尾，门禁统计与基准数值未受影响，风险可接受。

## 4. 诚实边界与统计披露（必读）

1. **Top-up 不是严格的 group-sequential / α-spending 矫正**：没有 OBF/Pocock 边界，也没有组合 p 值/组合检验；而是"预注册模糊带 + 一次性独立种子增补 + 池化重算朴素 CI"。中期查看后据结果追加样本再按名义 1.96 检验不加矫正会抬高 I 类错误——Proschan & Hunsberger 1995（B 级）https://digirepo.wip.nlm.nih.gov/txt/nlm:nlmuid-101760568-pdf ；FDA 2019 Adaptive Designs 指南（A 级）https://www.hhs.gov/guidance/sites/default/files/hhs-guidance-documents/FDA/28545126fnl.pdf ；promising zone 只有预先固定区间才能沿用常规检验——Mehta & Pocock 2011（B 级）https://onlinelibrary.wiley.com/doi/pdf/10.1002/sim.4102 ；ICH E20（A 级）https://www.hhs.gov/guidance/sites/default/files/hhs-guidance-documents/FDA/e20_adaptive_designs_for_clinical_trials.pdf 。因此**不宣称 FPR 已被解析控制**。
2. **FPR 以经验基准实测不抬升为准**：8 场景回归基准 Recall 5/5、FPR 0/3；5 seeds 门禁消融 `V3_VeriDeck_Full` Recall 20/20、Control FPR **0/10**（top-up 默认启用条件下）；Essence-Wars `control_same_rules` 仍 FAIL（绝对 meta 健康门禁，非 top-up 引入）。
3. **可选停止后朴素 CI 覆盖率可能有偏**（方向不定，倾向高估均值）：https://onlinelibrary.wiley.com/doi/full/10.1002/sim.70202 ；报告中的 `ci_low` 应理解为池化样本近似区间，不是严格频率学覆盖保证。
4. **C++ 初批固定 24 对，Python 为 24 对（`pop_size>=28` 时 32 对）**：既有差异本版未改；两侧最终默认都扩至同一目标 96 对。C++ 与 Python 的谓词、池化公式、种子派生、字段口径经独立探针核实逐位一致。
5. **Top-up 不改写搜索阶段**：`external_auto_balance.py` 筛选（Stage 1/2）禁用 top-up，仅 Stage 3 终审启用；这保证 v5.0 的调平行为/ drills 不漂移，但也意味着调平器筛选阶段不会因 top-up 提前淘汰"终审会失败"的候选（终审仍会拦住）。
6. **真实引擎边界（v5.0 延续）**：`essence-wars==0.12.0` 无卡牌/牌组编辑与数值补丁 hook；本案例仅覆盖真实引擎内容 + 引擎原生开关（`--game-mode`/`--policy`）；`fast_otk = turns<=5` 仅协议兼容映射；上游 GitHub URL 2026-12-28 仍 404，MIT 仅由 PyPI/wheel 元数据支撑。
7. **本机工具链限制**：无 `dotnet`/`go`/`rustc`，C#/Go/Rust 模板仅静态一致性检查、未编译；远端 CI 未实际执行；无 remote、无 `gh`。
8. **查不到/未独立复现**：EMA 2007 Reflection Paper 原始 PDF 直链未找到；Essence-Wars 案例逐对方差原始向量未单独公开（均值/CI 由池化报告数值复核）；上游 Essence-Wars 源码仓库不可达（沿用既有 404 记录）。

## 5. 遗留 / 下一步方向（建议，按优先级）

1. **（若需要严格 α 控制）实现正式 group-sequential / α-spending 边界**：把 `cross_version_ci_threshold` 与 `top-up target` 升级为 OBF/Pocock 或 Lan-DeMets α-spending 边界（或 Mehta-Pocock promising-zone 条件误差保持），并用解析推导替代"经验 FPR 不抬升"；当前 1024 对硬上限与一次 top-up 可作为其子集。这是把统计口径从"工程功效补救"升级为"严格频率学保证"的唯一路径。
2. **对齐 C++ / Python 初批 Hold-out 口径**：C++ 固定 24 对，Python 在 `pop_size>=28` 时 32 对；如需 parity 完全一致可令 C++ 也支持 32 档（需重算基线数值与报告）。
3. **给 top-up 增加独立可重复的 FPR 专项基准**：在 `run_gate_ablation_bench.py` 中专门统计"触发 top-up 且最终翻转 PASS→FAIL/保持 PASS"的对照与 bug 分布，量化边际 α 消耗（当前仅有 `V3_VeriDeck_Full` 总体 FPR 0/10）。
4. **远端 CI 落地**：添加 remote 并在 GitHub 上实际跑通双平台 Actions（当前仅静态新增步骤与本地 PowerShell 验证；无 `gh`、无 remote 无法实跑）。CI 可再补 `external_auto_balance.py --self-test`、`verify_release.ps1 -Quick` 等。
5. **`control_same_rules` 绝对健康门禁 vs 相对退化门禁的字段区分**：核实 Agent 建议在结果字段/文档分别命名"绝对 meta 健康红线"与"相对退化门禁"，便于读者区分 `UNCOUNTERED_THREAT` 与 `Cross-Version Meta Break`；本版未新增结果字段，仅在文档中显式区分（`docs/ESSENCE_WARS_INTEGRATION.md` §6/§7 与 README 条目 21）。
6. **性能观察**：top-up 仅在模糊带触发；`mode_switch_duel_attrition` 全量案例从 ~124s 增至 ~141s（一次 top-up 追加 72 对）。若将 target 增大（上限 1024）需评估运行时成本。
7. **模板真实编译**：在装有 `dotnet`/`go`/`rustc` 的环境编译 4 个多语言模板并各跑一次 `verideck doctor`；本机仅 Node 可执行。

## 6. 复现与交接清单（v5.1.0 封版命令）

```powershell
cd D:\Workspace\VeriDeck
# 1) 快检（~2-3 分钟）：静态检查 + CMake 重编 + 7 CTest + 54 组 C++ 单测 + 方向 E 36 项 + 全部自测/doctor/模板检查
pwsh scripts/verify_release.ps1 -Quick
# 2) 全量（~10 分钟）：追加 8 场景回归 / 5-seed 消融 / LoCM / 实战演练 / 历史回放 / Essence-Wars 案例并重生成 canonical 报告
pwsh scripts/verify_release.ps1
# 3) 方向 E 专项
python python/test_cross_version_topup.py
.\build\verideck_tests.exe --suite patch
# 4) 模板一致性 / 历史回放 / 适配器自测
python python/sim_protocol.py --check-templates
python benchmarks/run_historical_patch_replay.py --self-test
python examples/essence_wars_stdio_server.py --self-test
# 5) 版本与工作区检查
python python/verideck_cli.py version
git status --short
git tag -n v5.1.0
```

交接注意：
- `build/` 与 `build/release_verify/` 全部是 gitignored 过程目录，可删除重跑；canonical 报告在 `benchmarks/*.md`（已被本次全量运行重生成）。
- 任何修改 `external_sim_bridge.py` 门禁统计的改动都必须重跑 `python/test_cross_version_topup.py`、C++ `patch` suite 与 `verify_release.ps1` 全量，并重新评估 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md` 的 `mode_switch_duel_attrition` 数值。
- 新增阈值字段必须同步五处：`GateThresholds`（Python）、`ALLOWED_THRESHOLD_KEYS`+`project_config` 校验、C++ `PatchThresholds`、C++ `parse_patch_json` 白名单、`docs/schemas/verideck.project.v1.schema.json` 与 `docs/EXTERNAL_PROTOCOL.md`。