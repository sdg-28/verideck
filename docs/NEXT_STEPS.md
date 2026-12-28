# VeriDeck 接手记录与下一步方向（2026-12-28）

## 0. 当前状态快照

| 项目 | 值 |
| :--- | :--- |
| 版本 | `v4.2.0`（SemVer MINOR，向后兼容新增面向用户 CLI 入口 `--self-test`） |
| Git | 分支 `main`，HEAD `3d9e859`（2026-12-28 09:21:32 +0800），annotated tag `v4.2.0`，工作区干净 |
| 远端 | **未配置 remote**；`.github/workflows/verideck-ci.yml` 已更新但未在远端实际执行 |
| HEAD 提交规模 | 32 个文件，+530 / −129 |
| 交接文档 | `docs/HANDOVER.md`（已同步 v4.2.0 状态与 2026-12-28 变更行）、`README.md`、`docs/SDK_QUICKSTART.md` |

## 1. 本轮（v4.1.0 → v4.2.0）关键改动

1. **双语言 SDK 自测对齐 + 校验加固**
   - `sdk/node/verideck_sdk.mjs`：新增零 Python 依赖 `--self-test`（真 stdio JSON-Lines，覆盖 `info` 握手/`axes` 同步、>2^53 `seed_str` BigInt 精度、确定性、`record_replay` 见证一致性、`simulate_batch` 与单局逐位一致、未知 op 结构化错误、`quit` 退出码 0、`console.log` 只落 stderr，以及 `fast_otk`/`infinite_loop`/`replay_log`/`winner` 4 项非法输出负测且报错后服务存活）。
   - `sdk/python/verideck_sdk.py`：`--self-test` 补 9 项进程内负测；`serve_stdio` 异常路径关闭 `dup_fd` 防泄漏。
   - 两端 `MatchResult` 统一**拒绝**非 `bool` 标志与非 `str` 的 `replay_log` 元素（不再静默强转）。升级注意：v4.1.0 曾对这两类值强转/放行，依赖旧口径的适配层需改用合规类型（已写入 README / HANDOVER / SDK_QUICKSTART）。
2. **历史补丁回放报告隔离（P1 修复）**
   - `benchmarks/run_historical_patch_replay.py`：正式报告仅在全量（非 smoke）且验收通过时写入 `benchmarks/HISTORICAL_PATCH_REPLAY_REPORT.md`；`--smoke` 写 `build/ci_historical_replay_smoke.md`（标注 `PARTIAL SMOKE RUN`），失败运行写 `build/ci_historical_replay_FAILED.md`；`--report-out` 对 smoke/失败运行强制拦截 canonical 路径；回放服务补 `simulate_batch` RPC；`--self-test` 新增 5 条 report_guard 断言（12 doctor + 5 guard）。
   - 接手时工作区里那份未提交的报告，经查是 `--smoke --workers 2` 产物（Part 2 丢失 H4 行），判定不通过；已用全量 `--workers 2` 重跑恢复。
3. **历史事实边界修正（provenance）**
   - `examples/historical_patches/patch_manifest.json` 新增 `provenance`：H1 补丁 2.1.0.7628（2015-01-29 UTC）、H2 补丁 10.2（公告 2018-01-29 UTC，上线 2018-02-06）、H3 补丁 3.2.0.10604（2015-10-20 UTC）、H5 为受 2019-11-18 Oko 标准禁用启发的抽象代理（真实 Oko 为 3 费旅法师，+1 造 3/3 Elk）、H4 `Night Spawner` 无单一可查证真实补丁（说明性合成代理）、H6 良性对照。
4. **版本与发布收口**
   - 全仓对齐 `4.2.0`（`CMakeLists.txt`、`pyproject.toml`、`action.yml`、C++/Python/双端 SDK/4 个多语言模板头注）；`patch.cpp` 拆出 `cache_format_version=4.1.0`（格式未变）与 `engine_version=4.2.0`。
   - CI 新增 `node sdk/node/verideck_sdk.mjs --self-test`，smoke 步显式 `--report-out build/ci_historical_replay_smoke.md`。
   - `benchmarks/LIVE_COMBAT_DRILL_REPORT.md` 重生成（3/3 PASS，90.54s，v4.2.0）。

## 2. 实机验证结果（Windows / PowerShell / Python 3.13.16 / Node v22.23.2 / CLion CMake+Ninja）

| 验证项 | 结果 |
| :--- | :--- |
| CMake Release 增量重编 | 成功 |
| CTest | **7/7 通过**（50.14s） |
| `python sdk\python\verideck_sdk.py --self-test` | PASS（v4.2.0，`validation_neg=9/9`，warnings=0，throughput 2,430.5 m/s） |
| `node sdk\node\verideck_sdk.mjs --self-test` | PASS（v4.2.0，`validation_neg=4/4`，protocol=OK） |
| `verideck_cli.py doctor`（Python / Node SDK） | PASS（0.28s / 0.24s） |
| `workbench.py --self-test` / `workbench_generator.py --self-test` | PASS（live_verify=PASS，external_pool_2w=OK；30703 bytes，js_syntax=OK） |
| `verideck_py.py --self-test`、`verideck_cli.py version` | PASS（v4.2.0，cpp_arena=OK） |
| `run_historical_patch_replay.py --self-test` | PASS（12/12 doctor，report_guard=5/5） |
| 全量历史回放 `--workers 2` | rc=0，总耗时 136.00s：Part 1 Recall 5/5、FPR 0/1、见证 100%；Part 2 H1 `hp_gain_per_dr 1.0→0.1991`（Loss 2.4485→0.2692，Pres 0.705）、H4 `death_spawns 3.0→0.0`（Loss 1.4575→0.1710，Pres 0.450），均 `Gate=PASS` |
| smoke 绕过测试 | 触发 WARN 并写 `build/ci_historical_replay_smoke.md`，canonical 报告 SHA256 前后一致 |
| `run_live_combat_drill.py --workers 2` | 3/3 DRILLS PASSED（90.54s） |
| 其余自测（table_patch_mapper / pr_comment / sim_protocol / project_config / mock_stdio / locm_stdio / custom_autobattler / compileall / `node --check`） | 全部 PASS / rc=0 |

## 3. 对抗审查与信息核实结论

- **对抗性审查 Agent（独立上下文，只读，3 轮）**
  - Wave 1：P0=0，P1=3，P2=4，P3=3；Python SDK 改动通过、Node SDK diff 通过、回放报告改动**不通过**（smoke 覆盖正式报告、报告缺 H4、Node 缺 `--self-test`）。
  - Wave 2（返工后复审）：**通过（PASS）**，P0/P1/P2 阻塞缺陷=0，Wave 1 全部 10 条 findings 闭环。
  - Wave 2.1（提交前增量复审）：**通过（PASS）**，6 项建议闭环，未引入回归。
  - 报告路径：`...\s_000qKnyRFDG\adversarial_review_wave1.md` / `wave2.md` / `wave2_delta.md`。
- **信息搜集与核实 Agent（只读，≥2 轮检索 + 冲突裁决，结论附 URL 与可信等级）**
  - JSON Lines 协议：https://jsonlines.org/ （A）
  - Python `os.dup/dup2` stdout 隔离与 MCP 官方 Python SDK 同构：https://docs.python.org/3.13/library/os.html （A）、https://github.com/modelcontextprotocol/python-sdk/blob/main/src/mcp/server/stdio.py （C）、https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio （A）
  - Node.js 重写 `process.stdout.write` 拦截不到 `fs.writeSync(1, ...)`：https://nodejs.org/api/console.html 、https://nodejs.org/api/process.html 、https://nodejs.org/api/fs.html （A）
  - SemVer 2.0.0：新增向后兼容 CLI 入口属 MINOR，4.1.0→4.2.0 恰当：https://semver.org/index.html （A）
  - 历史补丁事实：H1 https://hearthstone.blizzard.com/en-us/news/17796670/ （A）；H2 https://hearthstone.blizzard.com/en-gb/news/21361570 、https://news.blizzard.com/en-us/hearthstone/21507224/ （A）；H3 https://hearthstone.blizzard.com/en-us/news/19921310/ （A）；H5 https://magic.wizards.com/en/news/announcements/november-18-2019-banned-and-restricted-announcement （A）、https://mtg.wtf/card/eld/271/Oko-Thief-of-Crowns （D）；H4 查不到真实卡牌/补丁，按说明性合成代理处理。
  - 公开检索：GitHub 仅有 3 个无关同名仓库（C），PyPI / npm 404，`verideck.dev` DNS NXDOMAIN（schema `$id` 仅为占位标识）。
  - 审计产物：`...\s_000qKnyRFlN\information_verification.md`、`...\round2_audit.md`。

## 4. 遗留事项（均非阻塞）

- `examples/sdk_templates/node_stdio_server.mjs` 模板仍未复用 turnkey SDK 的 `MatchResult` 校验（pre-existing P3）。
- `examples/sdk_templates/{UnityHeadlessServer.cs, go_stdio_server.go, rust_stdio_server.rs, node_stdio_server.mjs}` 不在 CI 的编译/协议门禁内，目前只有文档与人工审查背书（本机有 `dotnet`，无 `go`/`rustc`）。
- H4 无真实历史补丁可对照，仅作说明性合成回归场景。
- `--report-out` 不支持 `~` 展开；fallback 路径符号链接未额外防御（低风险）。
- 仓库无 remote，CI 工作流未在远端实际执行（仅在本地 Windows 全量验证）。

## 5. 下一步方向（按优先级）

### 方向 A（推荐，下一小版本 v4.3.0）：把"多语言支持"从文档承诺变成可执行证据
- 现状：README 宣称 6 语言接入（Python / Node / C++20 / C# / Go / Rust），但只有 Python、Node SDK 有 `--self-test` 且被 CI 门禁；4 个模板无人自动验证，Node 模板还缺字段校验（遗留 P3）。
- 做法：`node_stdio_server.mjs` 复用 SDK 校验；把模板纳入 `verideck doctor` 或 CI 的编译+握手烟雾（本机可先验证 C# via `dotnet`，Go/Rust 至少静态 lint/协议字段一致性检查）；补一条"模板 ↔ `verideck.sim.v1.schema.json` 字段对齐"的自动断言。
- 验收：每个模板都有可复现的 smoke 命令与输出；CI 新增对应步骤；`docs/SDK_QUICKSTART.md` 同步。

### 方向 B（与 A 并行/紧随）：首次远端跨平台 CI + 本地一键发布验证
- 现状：`verideck-ci.yml` 从未在 ubuntu-latest / windows-latest 实跑；本地验证靠一条条手敲命令。
- 做法：建远端仓库推送 `main` 与 tag，跑通双平台 CI 并修掉 Linux 侧差异；新增 `scripts/verify_release.ps1`（或等价入口）串起本轮全部 ~20 条自测，作为发布前一键回归。
- 验收：双平台 CI 绿；一键脚本一条命令全绿且纳入 HANDOVER §3.1。

### 方向 C（中期，v5.0 候选）：真实开源引擎接入案例，回应"真实商业泛化边界"
- 现状：README 诚实边界第 3 条写明 9 套规则、C++20 竞技场、LoCM-1.2、3 品类盲测均为自研可控基准。
- 做法：挑一个开源真实卡牌/自走棋战斗实现（GitHub 上的开源项目），用 `verideck.sim.v1` 或 `verideck.telemetry.v1` 做第一个"非自研真实引擎"适配案例（先由调研核实选型，再落地适配与报告）。
- 验收：可复现的第三方引擎接入文档 + 实测报告 + 诚实边界更新。

### 方向 D（顺手清理）
- `--report-out` 支持 `~` 展开与符号链接防御；H4 标注复核；`docs/HANDOVER.md` §2 目录树注释里的旧版本号（如 CMakeLists 3.7.1 / README v3.7.1）统一刷新。