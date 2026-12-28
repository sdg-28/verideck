# VeriDeck 接手记录与下一步方向（2026-12-28，v5.2.0 · 产品里程碑 v6.0-alpha 可信交付层）

## 0. 当前状态快照

| 项目 | 值 |
| :--- | :--- |
| 版本 | **`v5.2.0`（SemVer MINOR）**：产品里程碑 **v6.0-alpha · Trusted Delivery Layer**——① Replay Bundle `verideck.replay.v1`；② 跨平台发布回归 `scripts/verify_release.py` + `.ps1` 薄封装 + `python/check_utf8.py`；③ CI 重写 + GitHub 公开仓库与双平台 Actions；④ Power Calibration 基准；⑤ 全仓版本对齐 `5.2.0`（`cache_format_version` 保持 `4.1.0`）；无既有 API/CLI/线协议/Schema 删改 |
| Git | 分支 `main`；基线 `e33c4959e4ef9d46072b998e545716c7f6ce78ce`（tag `v5.1.0`）；本文件随 v5.2.0 提交入库，annotated tag `v5.2.0`；工作区干净 |
| 远端 | `origin https://github.com/sdg-28/verideck.git`（public，由 opencli browser 创建，无 README/.gitignore/LICENSE）；`main` 与既有 tags（v3.7.0…v5.1.0）已推送；旧 CI run `52250252180`（基线 v5.1.0 旧 workflow）实跑结论 **Failure（ubuntu 与 windows 两个 job 均失败）**，暴露 `analyze_report.py` `NameError` 与 pwsh 多行 `run` 不 fail-fast；**v5.2.0 新 workflow run `52256690398`（HEAD `d166b44`）已双平台全绿 Success**，详见 §4 |
| 引擎依赖 | 不变：`essence-wars==0.12.0` 已装本机；`python/requirements.txt` 仅 numpy/scipy（由现成 CI 的 `pip install -r` 安装）；Replay Bundle 与 Power Calibration 均为纯标准库（Power Calibration 另用 numpy，已在 requirements 内） |
| 交接文档 | `README.md`（标题/能力矩阵 Replay 行/§7.2/§7.3/条目 22/里程碑）、`docs/HANDOVER.md`、`docs/NEXT_STEPS.md`（本文）、`docs/REPLAY_BUNDLE.md`、`docs/schemas/verideck.replay.v1.schema.json`、`docs/ESSENCE_WARS_INTEGRATION.md`（报告版本注记）、`benchmarks/POWER_CALIBRATION_REPORT.md` 均已同步 |

## 1. SemVer 判定（只读核实 Agent 建议 + 规范依据）

- **正式版本号：`5.2.0`（MINOR）**，依据 [SemVer 2.0.0 §7](https://semver.org/#semantic-versioning-200)（官方规范，A 级）：本轮全部为**向后兼容增量**——新增 JSON Schema `verideck.replay.v1`、新模块 `python/replay_bundle.py`、新 CLI 子命令 `verideck replay`、新可选参数 `--replay-bundle-out`/`--engine-name`/`--engine-version`、新脚本 `scripts/verify_release.py`/`python/check_utf8.py`/`benchmarks/run_power_calibration.py`、新文档；既有 C++/Python/Node API、`verideck.sim.v1`/`verideck.project.v1` 线协议与 Schema、既有统计与门禁数值均未删除或改变语义；`cache_format_version` 保持 `4.1.0`。
- **为何不用 `6.0.0-alpha.x`**：按 SemVer §9，`6.0.0-alpha.x` 属于 **6.0.0 主线**的预发布版本，表示目标为 MAJOR 6.0.0；本轮无破坏性变更，用它发布会误导下游依赖版本范围解析（`^5.x` 消费者不会收到）。`v6.0-alpha` 只能作为**产品里程碑名**或构建元数据（如 `5.2.0+milestone.v6-alpha`，SemVer §10）；PEP 440 下若确需预发布应为 `5.2.0a1`。
- **为何不是 PATCH**：新增公开 schema、模块、CLI 路由与文档化行为，属"向后兼容的新功能"→ MINOR。

## 2. 本轮（v5.1.0 → v5.2.0）关键改动

### 2.1 Replay Bundle `verideck.replay.v1`（可信交付层核心）

- **Schema**：`docs/schemas/verideck.replay.v1.schema.json`（draft 2020-12；顶层 required：`schema`/`bundle_id`/`created_at`/`producer`/`environment`/`subject`/`determinism`/`commands`/`witness`/`verdict`/`source_report`/`replay_contract`；`additionalProperties: true`）。字段逐条映射到 SLSA v1.0 / in-toto 概念（digest、external/internal parameters、builder 版本、verdict），但**当前实现明确为非签名 provenance**——只做内容摘要与可重放，不抗篡改。
- **实现**：`python/replay_bundle.py`（纯标准库，Python 3.10+）：`canonical_json`、`bundle_digest`（`bundle_id` = 除 `bundle_id` 外全部字段 canonical JSON 的 sha256）、`collect_environment`、`build_replay_bundle`、`validate_replay_bundle`（手写校验，无 jsonschema 依赖）、`compare_reports`（14 个 verdict 字段，浮点容差 `1e-9`，bool/str/list/dict 精确比较）、`replay_bundle`、CLI `build|validate|replay|--self-test`（exit 0 一致 / 2 不一致 / 1 错误）。
- **重放正确性（本轮审查后修复并加测）**：
  - 外部 gate：`_derive_external_argv` 对命名预算档（`tiny`/`fast_ci`/`standard`/`thorough`/`research`）与 `adaptive` 走 `--budget-tier <tier>`（因为这些档还改变 `red_pop_size`/`red_generations`/`eval_pairs_per_ind`/`crn_seat_pairs` 等 BridgeConfig 字段，不能只凭 4 个数值重建）；仅 `custom` 传显式数值 flag；`--label` 透传；top-up 开关映射为 `--no-cv-topup` / `--cv-topup-target-pairs`。
  - C++ gate：`_derive_cpp_argv` 仅使用 `cpp/src/main.cpp` 真实存在的 flag（`--rules/--verify-patch/--games/--iterations/--psro-rounds/--no-red-team/--threads/--seed/--out`）；`red_team_enabled=false` 时传 `--no-red-team`；`skill_games`/`ablation_pairs`/red-team holdout 数由二进制内部派生；**不存在 `--ablation-pairs` flag**；当前 C++ 报告不记录 `threads`，重放用二进制默认线程数（验证 patch 结果按种子确定性、与线程数无关）。
  - 临时报告：`build/replay_bundle_test/replay_report_<pid>.json`，运行前先删除旧文件；先判 `rc ∈ {0,2}` 再读报告，崩溃/缺失报告一律抛 `ReplayError`（不会误读上次陈旧报告）；子进程强制 UTF-8。
  - `witness` 源优先级统一：`cross_version.witness` 优先、`failure_witness` 回退（构建与比对同一口径，避免两者并存时误报 mismatch）。
  - `producer.version` 取源报告 `verideck_version` 或 `5.2.0`（不再硬编码里程碑字符串）；`environment.engine` 记录适配器/引擎标识，新增可选 `engine_version`（bridge `--engine-name/--engine-version`）；C++ bundle 自动读取 `build/CMakeCache.txt` 的 `CMAKE_CXX_COMPILER`/`CMAKE_CXX_COMPILER_VERSION`。
- **接入**：`python/external_sim_bridge.py` 新增 `--replay-bundle-out`/`--engine-name`/`--engine-version`，`_attach_replay_bundle` **仅在传入 `--replay-bundle-out` 且 bundle 已写盘时**在 report 上挂轻量 `replay` 块（schema、`bundle_file`、`bundle_digest`、commands、seed、environment、thresholds、witness seed、replay_command；未传该参数时不挂指针块，避免指向未落盘的 bundle）；**不改动任何统计/门禁函数或数值**；bundle 在挂载前构建，故 `source_report.sha256` 对应不含 `replay` 块的报告。`python/analyze_report.py` 渲染 `06 / Replay Bundle` HTML 区块；`python/verideck_cli.py` 新增 `replay` 路由。
- **顺带修复**：`analyze_report.py` 的 `render_external_html` 原引用未定义变量 `data`（`NameError`），由基线 run `52250252180` 首次实跑暴露；改为显式 `search_budget: dict | None = None` 形参，`main` 传 `data.get("search_budget") or {}`，并把 `{sb_html}` 真正插入 HTML；新增 `external-csv-analyze-smoke` 回归步骤。
- **测试**：`python/test_replay_bundle.py` **45 项 PASS**（schema 正负例、摘要稳定/篡改检出、canonical 顺序无关、容差、命名档/adaptive/custom 映射、`--label`、C++ `--no-red-team`/`--threads`、witness 优先序、`producer.version`/`engine_version`、崩溃 gate 抛错、external mock 端到端生成→validate→replay CONSISTENT rc=0、C++ live replay PASS）。

### 2.2 跨平台发布回归 + UTF-8 校验

- **`scripts/verify_release.py`（唯一执行图）**：`--quick` **33 步**（含 3 个 Essence-Wars 步骤；`--skip-essence-wars` 为 30 步；CI 即用后者）／全量 **41 步**（追加 `workbench-live-selftest`、`regression-bench-8-scenarios`、`gate-ablation-fpr-seeds5`、`locm-case-study`、`live-combat-drill`、`historical-replay-full`、`essence-wars-case-study-full`、`power-calibration-full`）；`--list`、`--skip-canonical`、`--skip-essence-wars`、`--reconfigure`、`--cmake/--ctest/--python`（`--node` 参数不存在；`node` 由 `shutil.which("node")` 从 PATH 探测）、`--log-dir`、`--build-dir`、`--parallel`、`--self-test`；`summary.json` schema `verideck.release_verify.v1`；退出码 0 全过 / 1 失败 / 2 参数或环境错误；子进程强制 UTF-8；路径用 `as_posix()`；CMake/CTest 探测顺序为 CLI 参数 → 环境变量 `VERIDECK_CMAKE`/`VERIDECK_CTEST` → PATH → CLion 回退路径。
- **新增冒烟步骤**：`cpp-verify-patch-cli-smoke`（`build/cpp_smoke`：noop rc0 / 破坏性补丁 rc2 / 跨规则缓存守卫 rc0，30 games/20 iters/threads 2/psro 2/seed 31001）与 `external-csv-analyze-smoke`（`examples/import_external_csv.py` → `analyze_report.py --html`，回归刚修的 `NameError`）。
- **`scripts/verify_release.ps1`**：改为薄封装，保留 `-Quick/-SkipCanonical/-SkipEssenceWars/-Reconfigure/-CMake/-CTest/-LogDir` 并新增 `-List/-Python/-BuildDir/-Parallel`，全部原样转发 `python scripts/verify_release.py` 并透传退出码。
- **`python/check_utf8.py`**：扫描仓库文本（`.md/.py/.json/.yml/.yaml/.cpp/.hpp/.h/.mjs/.js/.toml/.ps1/.cs/.go/.rs/.txt/.card/.csv/.html` + `.gitignore`），跳过 `.git/build/dist/__pycache__/node_modules/cmake-build-*`；严格 UTF-8 解码、0 个 U+FFFD、无 BOM、`.json` 必须可解析；`--self-test` 7/7；全仓实测 **129 文件** 0 错误（对抗审查 P3 后补齐 `.h/.csv/.html/.gitignore`）。为 verify 第 1 步与 CI 步骤。

### 2.3 GitHub 远端仓库、CI 重写与首次实跑

- **建仓**：用 opencli（`opencli github whoami` 确认已登录 `sdg-28` id 304489410；`opencli browser session verideck` 打开 `https://github.com/new`，`browser fill` 填仓库名与描述；`browser click` 报 `Native input requires a visible browser page`，改用 `browser eval` 提交表单）创建公开仓库 `https://github.com/sdg-28/verideck`（未勾选 README/.gitignore/LICENSE，避免导入冲突）；`git remote add origin https://github.com/sdg-28/verideck.git`；`git push -u origin main`、`git push origin --tags`。
- **基线旧 workflow 实跑（run `52250252180`，HEAD `e33c495`）**：结论 **Failure**——`ubuntu-latest` 在 Smoke 步骤 `python python/analyze_report.py build/ci_locm.json --html build/ci_locm.html` 抛 `NameError: name 'data' is not defined` 失败；`windows-latest` 因 pwsh 默认不因单条原生命令失败中止而继续执行后续命令（同页出现同一 NameError 仍继续跑），最终退出码 1。双坑均由本轮修复：代码侧修 `render_external_html`；CI 侧改用单一 Python 执行图，两平台行为一致。
- **新 `.github/workflows/verideck-ci.yml`**：单 job `release-verify`，matrix `[ubuntu-latest, windows-latest]`；steps：`actions/checkout@v4` → `actions/setup-python@v5`（3.11）→ `actions/setup-node@v4`（20）→ `python -m pip install -r python/requirements.txt` → `python python/check_utf8.py` → `python scripts/verify_release.py --quick --skip-essence-wars` → `actions/upload-artifact@v4`（`build/release_verify/`，`if: always()`）；触发 `push`（main/master/tags v*）、`pull_request`、`workflow_dispatch`；`permissions: contents: read`。基线 run 页面曾提示 checkout@v4/setup-python@v5/setup-node@v4 的 Node 20 runtime 已弃用并被强制跑在 Node 24（仅 warning，仍可运行）。

### 2.4 Power Calibration 基准

- 新增 `benchmarks/run_power_calibration.py`（stdlib + numpy；`--self-test` 7/7；`--reps` 默认 200，`--seed 20261228`；报告写 `benchmarks/POWER_CALIBRATION_REPORT.md`，可 `--out-json`）与报告。**只读**导入 `python/external_sim_bridge.py` 的真实统计函数（`summarize_paired_crn`、`cross_version_topup_eligible` 等价谓词、终审四条件），不另写门禁公式。
- 实测（10 臂 × 200 reps = **2,000 次蒙特卡洛**；其中零效应 `zero_on`/`zero_off` 各 200 次，共 400 次）：零效应 ON/OFF 触发率 **0.0% / 0.0%**（Wilson 95% CI `[0.0%, 1.9%]`），top-up 触发 0.5% / 0.0%，覆盖率 97.5–98.0%；`true-20` ON 56.5%（FNR 43.5%，触发 26.5%）vs OFF 31.5%（FNR 68.5%）；`true-24` ON 82.0%（FNR 18.0%，触发 34.0%）vs OFF 52.5%（FNR 47.5%）；零效应配对 SE 实测 0.0702 ≈ 锚点 0.075。
- **诚实边界**：该基准是单一二元配对生成模型下的 Monte Carlo 标定，不是解析 α 控制保证；一次性 top-up 不是 alpha-spending；检测语义为 Meta-Break 谓词触发（生产 bridge 中即 `gate_passed=False` / 回归拦截）。

### 2.5 版本对齐与报告重生成

- 全仓活动常量/元数据 `5.1.0 → 5.2.0`：`CMakeLists.txt`、`pyproject.toml`、`action.yml`、`cpp/src/c_api.cpp`（`vd_version`）、`cpp/src/main.cpp`（`verideck_version` JSON）、`cpp/src/patch.cpp`（`kSnapshotEngineVersion`）、`cpp/tests/test_verideck.cpp` 断言、`python/{analyze_report,external_auto_balance,external_sim_bridge,pr_comment,project_config,sim_protocol,test_cross_version_topup,verideck_cli,verideck_py,workbench,workbench_generator}.py`、`sdk/node/verideck_sdk.mjs`、`sdk/python/verideck_sdk.py`、`benchmarks/run_{essence_wars_case_study,historical_patch_replay,live_combat_drill}.py`、`examples/essence_wars_stdio_server.py`、4 个多语言模板头注。历史注释/历史句子中的 `v5.1.0`（Direction E 等）保留不动。
- 全量 verify 重生成 canonical 报告：`ESSENCE_WARS_CASE_STUDY_REPORT.md`、`HISTORICAL_PATCH_REPLAY_REPORT.md`、`LIVE_COMBAT_DRILL_REPORT.md`、`LOCM_CASE_STUDY_REPORT.md`、`REGRESSION_BENCHMARK_REPORT.md`（数据与 v5.1.0 一致：Recall 5/5、FPR 0/3、演练 3/3、Essence 案例 3 场景结论不变）。

## 3. 本机全量验证证据（2026-12-28，Windows x64 / Python 3.13.16 / Node v22.23.2 / CMake(CLion)）

命令：`python scripts/verify_release.py --log-dir build\release_verify_v52_full`（日志 `build/v52_full1.log` 与 `build/release_verify_v52_full/*.log`、`summary.json`）。

| 步骤 | 结果 |
| :--- | :--- |
| `utf8-validation` | PASS（1.6s） |
| `node-syntax` / `compileall` | PASS |
| `cmake-build-release` | PASS（20.3s） |
| `ctest-7-suites` | PASS **7/7**（65.5s） |
| `cpp-unit-all-54` | PASS **54/54 组**（72.2s） |
| `python-direction-e-topup-tests` | PASS 36/36（1.2s） |
| `python-sdk-selftest` / `node-sdk-selftest` / `node-template-doctor` | PASS（1.4s / 0.7s / 1.6s） |
| `sim-protocol-selftest` / `sim-protocol-check-templates` | PASS（4.7s / 0.8s） |
| `verideck-cli-version` | PASS：`VeriDeck v5.2.0 \| verideck_cli=OK \| cpp_arena=OK` |
| `verideck-py-capi-selftest` / `project-config-selftest` / `autobalance-selftest` / `table-patch-mapper-selftest` / `pr-comment-selftest` / `workbench-generator-selftest` | 全部 PASS |
| `python-sdk-doctor-demo` / `node-sdk-doctor-demo` | PASS |
| `replay-bundle-selftest` | PASS（0.7s） |
| `python-replay-bundle-tests` | PASS **45 checks**（39.3s；external e2e gate 4.16s + replay 3.78s CONSISTENT；C++ live replay 3.72s PASS） |
| `power-calibration-selftest` | PASS 7/7（1.3s） |
| `mock-stdio-selftest` / `locm-stdio-selftest` / `custom-autobattler-adapter` | PASS |
| `historical-replay-selftest` | PASS（15.1s，`report_guard=7/7`） |
| `cpp-verify-patch-cli-smoke` | PASS 3/3（58.7s） |
| `external-csv-analyze-smoke` | PASS（12.3s，回归 `render_external_html` 修复路径） |
| `essence-wars-adapter-selftest` / `essence-wars-doctor` / `essence-wars-case-study-selftest` | PASS（5.2s / 4.1s / 27.9s） |
| `workbench-live-selftest` | PASS（14.7s） |
| `regression-bench-8-scenarios` | PASS **8/8**：Recall 5/5（100.0%）、FPR 0/3（0.0%）、Mean 8.90s（71.5s） |
| `gate-ablation-fpr-seeds5` | PASS：Full Gate Recall **20/20（100.0%）**、FPR **0/10（0.0%）**（vs IntraOnly 7/20；51.4s） |
| `locm-case-study` | PASS（Recall 100.0% / FPR 0.0%；16.4s） |
| `live-combat-drill` | PASS **3/3**（72.2s；Drill 1 22.65s、Drill 2 25.47s `Final Confirm PASS`、Drill 3 23.82s 含 Node ES-module `1w==4w` parity） |
| `historical-replay-full` | PASS（132.1s；6 场景 Recall 5/5、Benign Control FPR 0/1；重生成 `HISTORICAL_PATCH_REPLAY_REPORT.md` v5.2.0） |
| `essence-wars-case-study-full` | PASS（127.9s；重生成 `ESSENCE_WARS_CASE_STUDY_REPORT.md` v5.2.0：`mode_switch_duel_attrition` PASS 58.9% vs 35.4%（z=7.93，CI_low 51.3%）/ `policy_swap_greedy_random` FAIL / 其余与 v5.1.0 一致） |
| `power-calibration-full` | PASS（1.9s；重生成 `POWER_CALIBRATION_REPORT.md`） |
| **汇总** | **41/41 步 PASS，0 failed，0 skipped，0 warned；`RESULT: PASS (41/41 steps green, 0 skipped, 0 warned)`** |

- **时间线如实说明**：全量 41/41 完成后，仅对 `benchmarks/run_power_calibration.py` 文案（核实 Agent P2：`v6.0-beta`→`v5.2.0 (milestone v6.0-alpha)`、补 10 臂×200 reps 口径说明）、`docs/schemas/verideck.replay.v1.schema.json`（`rules_file` 去掉 `minLength` 与校验器对齐）与文档做了非逻辑收尾；随后单独复跑 `check_utf8.py`、`replay_bundle.py --self-test`、`power_calibration --self-test` 与 `test_replay_bundle.py`（结果见 §5 收尾复检），数值未受任何影响。
- `scripts/verify_release.ps1 -List -Quick` 实测转发正常（rc=0）；`verify_release.py --list` 实测 quick 33（skip-EW 30）/ full 41。**步骤数口径**：`--list` 只列固定图（quick 30 = 不含 Essence-Wars 3 步；全量 41）；当 `build/` 尚未配置时实际运行会在 `cmake-build-release` 前多一个条件步骤 `cmake-configure`（本机全量已配置故 41 步；CI 全新 checkout 上为 30+1=31 步）。

## 4. 远端 GitHub Actions 实跑记录（如实回填）

- **基线（旧 workflow，run `52250252180`）**：`https://github.com/sdg-28/verideck/actions/runs/52250252180`，HEAD `e33c495`，结论 **Failure**（ubuntu Smoke 因 `analyze_report.py` NameError 失败；windows 同因失败并因 pwsh 不 fail-fast 继续执行；总耗时 4m48s）。
- **v5.2.0 新 workflow 实跑（五次 run，全部如实记录）**：
  1. **Run `52255648342`**（HEAD `e2b4999`，首次推送）：`https://github.com/sdg-28/verideck/actions/runs/52255648342` —— **Failure**：`ubuntu-latest`（job `161596978147`）与 `windows-latest`（job `161596978652`）均在 `utf8-validation` 通过后，仅 `ctest-7-suites` 一步失败。下载 job 日志与 artifact 定位：两个平台的 CTest 实际都 **7/7 全通过**，但 GitHub runner 预装的是 **CMake/CTest 4.x**，无失败时摘要行输出 `100% tests passed out of 7`（3.x 才有 `, 0 tests failed` 子句），被 `verify_release.py` 的 `_val_ctest` 正则误判为失败（**假 FAIL，仅校验器格式过紧，非测试失败**）。
  2. **修复提交 `d166b44`**：`_val_ctest` 兼容 CTest 3.x/4.x 两种摘要（同时仍拒绝任何非 100% 摘要、非零 `The following tests FAILED` 块与套件数≠7），新增 `verify_release.py --self-test` 8 个校验器用例（本地 PASS），并推送。
  3. **Run `52256690398`**（HEAD `d166b44`，修复后）：`https://github.com/sdg-28/verideck/actions/runs/52256690398` —— **Success（双平台全绿）**：`ubuntu-latest`（job `161600420916`，08:27:30–08:30:17 UTC，约 2m47s）success；`windows-latest`（job `161600420467`，08:27:18–08:30:52 UTC，约 3m34s）success。下载两份 artifact（`release-verify-ubuntu-latest` / `release-verify-windows-latest`）核对 `summary.json`：`result=PASS, passed=31, failed=0, skipped=0, warned=0`（31 = quick --skip-essence-wars 的 30 个列出步骤 + CI 全新 `build/` 触发的条件步骤 `cmake-configure`）。各步骤含 `cmake-build-release`、`ctest-7-suites`（7/7）、`cpp-unit-all-54`（54/54）、`python-replay-bundle-tests`（45 checks）、`cpp-verify-patch-cli-smoke`、`external-csv-analyze-smoke`、`power-calibration-selftest` 等全部 PASS。CI 日志提示 checkout@v4/setup-python@v5/setup-node@v4 的 Node 20 runtime 已弃用并自动转 Node 24（warning，不影响结果）。
  4. **Run `52258251390`**（HEAD `cdbf4d7`，对抗审查 P3 收尾后）：`https://github.com/sdg-28/verideck/actions/runs/52258251390` —— **Success（双平台全绿）**：`ubuntu-latest`（job `161605508739`，08:37:34–08:39:50 UTC，约 2m16s）success；`windows-latest`（job `161605508199`，08:37:31–08:40:34 UTC，约 3m3s）success；两份 artifact `summary.json` 均 `result=PASS, passed=31, failed=0, skipped=0, warned=0`（新增 CI `concurrency` 组与 `timeout-minutes: 20`）。本 run 覆盖 `check_utf8.py` 扩展（129 文件）、`--list` 条件步骤说明、ps1 参数透传、bridge 仅在写盘时挂 `replay` 块等收尾改动。
  5. **Run `52258959337`**（HEAD `ad2c15c`，Wave 2 文档回填提交）：`https://github.com/sdg-28/verideck/actions/runs/52258959337` —— **Success（双平台全绿）**：`ubuntu-latest`（job `161607846874`）success；`windows-latest`（job `161607847431`）success。
  6. **本地薄封装实跑（如实披露）**：作者以 `pwsh scripts/verify_release.ps1 -Quick --skip-essence-wars` 调用时误用了 bash 风格参数，PowerShell 参数绑定未识别 `--skip-essence-wars`（开关应为 `-SkipEssenceWars`），于是按默认包含 Essence-Wars 执行，结果 **33/33 步 PASS、EXIT=0**（日志 `build/v52_ps1_quick.log`、`build/release_verify/summary.json`；含 `essence-wars-doctor` 4.1s、`essence-wars-case-study-selftest` 27.9s 等）；该次实跑同时验证了薄封装与 Python 执行图等价（含 Essence-Wars 全路径），但也说明 PowerShell 入口不接受 GNU 风格长参数，传参请用 `-Quick`/`-SkipEssenceWars` 等。

## 5. 独立对抗性审查（每轮出报告；PASS 才封版；审查者非产出方）

审查者为独立子 Agent（非作者，只读，未修改仓库文件），报告文件：`C:\Users\yuhe.shen\AppData\Local\Doubao\User Data\Default\.doubao\agent_mode\workspace\.sessions\38462322180492034\agents\s_000qHbJ3f6T\adversarial_review_v52_wave1.md`。

- **Wave 1（基线 `e33c495` → HEAD `d166b44` + 未提交文档；独立复跑 `check_utf8` 7/7、`replay_bundle --self-test`、`test_replay_bundle.py` 45 checks、`test_cross_version_topup.py` 36/36、`power_calibration --self-test` 7/7、`verify_release --self-test` 8 例、同 seed 全量校准表逐值一致）**：
  - **总结论：CONDITIONAL PASS；P0=0，P1=0，P2=0，P3=11**（无阻断项）。核查确认：Replay 外部/C++ CLI flag 与 tier/adaptive/custom 映射逐一对齐生产代码；`external_sim_bridge.py` 提交级 diff 未触碰任何统计/门禁数值；`render_external_html` NameError 修复调用点核对；门禁谓词 `ci_low>0.54 && exploit>0.12 && causal_delta>0.08 && diff_z≥2.0` 与 `exploit=max(0,mean_pat-0.5)` 一致；活动常量 5.2.0、`cache_format_version` 4.1.0、残留 5.1.0 全为历史引用；校准 Wilson/MC SE 公式标准、未夸大为解析 α 控制。
  - **P3 处置（提交 `cdbf4d7`）**：① C++ 报告无 `threads` → 已在 `docs/REPLAY_BUNDLE.md` 与 `NEXT_STEPS` 如实说明（保留可选 `--threads` 前向派生，非缺陷）；② 白名单字段子集对比 → 已在 `REPLAY_BUNDLE.md` §4 明示（未列字段漂移不可见）；③ `--list` 漏条件步骤 → `--list` JSON 增加 `conditional_steps: ["cmake-configure"]` 与说明；④ 步骤 timeout/子串校验 → 维持现状并披露；⑤ CI 无 concurrency/timeout → 已加 `concurrency` 组与 `timeout-minutes: 20`；⑥ 远端双绿待复核/回填文档未提交 → 已在 §4 回填并经 run `52258251390` 在最终代码上复验双绿，文档随本提交入库；⑦ `check_utf8.py` 漏 `.h/.csv/.html/.gitignore` → 已扩展，全仓扫描 129 文件 0 错误；⑧ 校准报告历史口径 → 已改为 "v5.2.0 (milestone v6.0-alpha) / gate logic as shipped in v5.1.0, carried unchanged into v5.2.0"，并补 10 臂×200 reps 口径；⑨ 未传 `--replay-bundle-out` 仍挂指针块 → 已改为仅写盘时挂载并新增 `bundle_file`，同步 `REPLAY_BUNDLE.md`（45 项测试复跑 PASS）；⑩ `producer.version` 兜底 `5.2.0` → 保留并说明（取源报告优先）；⑪ ps1 未透传 `--build-dir/--parallel/--python` → 已加 `-BuildDir/-Parallel/-Python` 透传。
  - **审查者未独立验证项（如实记录）**：远端双平台 run 未由审查者独立访问（由作者以 GitHub API + artifact 下载记录并在本文件给出）；external/CSV 整页渲染未由审查者手工实跑（CI quick 步骤覆盖）；本机旧 `build/` 二进制可能为 5.1.0 陈旧构建（CI fresh 重编，非源码缺陷）。
- **Wave 2 复审（针对 `d166b44..ad2c15c`，只读独立复查；报告 `...\s_000qHbJ3f6T\adversarial_review_v52_wave2.md`）**：
  - **总结论：PASS（准予封版打 annotated tag `v5.2.0`）；P0=0，P1=0，P2=0，P3=6**（残余均为不阻断封版的文档/测试覆盖/证据卫生项）。审查者独立复跑：`check_utf8.py` 129 文件 0 错误 + 自测 7/7；`verify_release --self-test` 8 例 PASS；`test_replay_bundle.py` 45 checks PASS；`test_cross_version_topup.py` 36/36 OK；`pwsh verify_release.ps1 -List -Quick` rc=0（33 steps + conditional_steps）；核对本地留存的 final artifact `summary.json`（ubuntu/windows 均 `result=PASS, passed=31, failed=0`，含 `cmake-configure.log`）与失败 run 日志均确证 CTest 4.x 摘要误判根因。
  - **Wave 2 残余 P3 处置（本提交）**：① `NEXT_STEPS` §3 误列不存在的 `--node` → 已更正（node 由 PATH 探测）；② §4 第 5/6 条本地薄封装口径不实 → 已按实际改写为"误传 bash 风格 `--skip-essence-wars` 未生效、默认含 EW 实跑 33/33 PASS"；③ 下载的 `ci_v52_*.zip` 实为 BOM 文本伪装（仅本地 `build/` 证据卫生，非仓库文件）→ 记入此处备查，不入库；④ 未传 `--replay-bundle-out` 早返回分支无单测 → 列为后续测试覆盖项；⑤ README 能力矩阵仅写 run `52256690398` → 已补全 `52256690398`/`52258251390`/`52258959337`；⑥ ps1 注释未列新参数 → 已补 `-BuildDir/-Parallel/-List/-Python` 说明。**封版结论：Wave 2 PASS，可创建 annotated tag。**

## 6. 只读信息核实报告（同一 Agent 两轮，只读，未修改仓库）

报告文件：`C:\Users\yuhe.shen\AppData\Local\Doubao\User Data\Default\.doubao\agent_mode\workspace\.sessions\38462322180492034\agents\s_000qHbhnHlO\verification_v52_research.md`（386 行）。

- **第一轮（基线检索）**：23 条来源分 3 个独立域（官方 Actions/GitHub 域 9 条 A；标准规范/学术域 10 条 A + 1 条 B；社区实践 3 条 B/C），每条附 URL、机构、等级、访问状态；4 项「查不到/未能独立验证」（官方 fork-PR 批准页面 URL、checkout autocrlf 官方说明、Mehta-Pocock 2011 全文、镜像标签滚动映射）。关键结论：Windows runner 默认 pwsh / Linux 默认 bash，双平台镜像均预装 CMake 3.31.6 与 Python 3.11 缓存；网页建仓导入既有仓库必须不勾选 README/.gitignore/LICENSE；Replay bundle 字段已映射到 SLSA v1.0 / in-toto 概念（当前实现属无签名可重放层）；UTF-8 实测 248 文本文件 0 失败/0 U+FFFD/0 BOM；**SemVer 建议 `5.2.0` MINOR，`6.0.0-alpha.x` 会误导下游**。
- **第二轮（实现核对，实测 HEAD `e33c495` 未提交工作区）**：`verify_release.py` 执行图/`as_posix`/UTF-8/退出码/summary schema、ps1 转发、`--list` 计数（quick skip-EW 30 / quick 33 / full 41 / full skip-EW 37）；`check_utf8.py` 自测 7/7、全仓 120 文件 0 错误（收尾补齐 `.h/.csv/.html/.gitignore` 扩展后为 129 文件 0 错误）；Replay Bundle schema/校验/摘要/容差/witness 优先序/tier 映射/stale 防护/`test_replay_bundle.py` 45 项全 PASS（含 external e2e CONSISTENT 与 C++ live replay PASS）；Power Calibration 同种子复跑 10 臂与提交报告逐值一致、自测 7/7；活动常量全对齐 5.2.0、`cache_format_version` 保持 4.1.0、残留 5.1.0 均为历史引用。
- **第二轮问题与处置**：P0=0；**P1=1**（README/HANDOVER 引用尚未实跑的 v5.2.0 CI 结果 → 已要求先实跑后回填 §4；最终 tag 树只包含实际跑完的 run）；**P2=3**（① 校准脚本文案 `v6.0-beta` → 已改 `v5.2.0 (milestone v6.0-alpha)` 并重生成报告；② "2,000 次零效应蒙特卡洛" 措辞夸大 → 已改为"10 臂 × 200 reps = 2,000 次蒙特卡洛，其中零效应 2 臂各 200 次共 400 次"；③ 本文件状态快照滞后 → 已更新）；**P3=4**（步骤数口径已注明 Essence-Wars 开关；`rules_file` schema `minLength` 与校验器对齐已修；harness 局部镜像谓词风险与校准报告散文 v5.1.0 口径已改）。
- **未能独立验证**：GitHub Actions 真实 run 状态（首轮时未推送；第二轮已由作者补跑记录）、C#/Go/Rust 模板编译（本机无 `dotnet`/`go`/`rustc`）、全量 C++/基准数值（第二轮未重跑，以作者全量日志为准）。

## 7. 诚实边界与限制（必读）

1. **Replay Bundle 不是签名 provenance**：无密码学签名、无身份证明，不防篡改；任何人可改 bundle 并重算 `bundle_id`。它只保证"内容摘要一致 + 可由记录输入重放同一门禁调用并逐字段比对"。与 SLSA v1.0 / in-toto 当前属 L1 以下的"无签名可重放"定位。
2. **跨平台/跨版本重放不保证比特一致**：浮点行为、线程调度（若影响 RNG 顺序）、引擎/二进制版本差异可致合法不一致；不一致时逐字段列出 expected/actual。external 重放以 CLI 默认阈值运行（bridge CLI 未暴露全部阈值 flag，bundle 内记录阈值快照供审计）；C++ 当前报告无 `threads` 字段，重放用二进制默认线程数。
3. **Power Calibration 是单一生成模型的 Monte Carlo**：零效应臂各 200 次（Fire 0.0%，Wilson 上限 1.9%），不是解析 α 控制；top-up 非 alpha-spending；真实场景 d 与 p0 未必落在该模型参数内。
4. **GitHub Actions 稳定性**：新 workflow 只用官方 actions（checkout@v4 / setup-python@v5 / setup-node@v4 / upload-artifact@v4 在基线 run 页面有 Node 20→24 弃用 warning）；CI 只跑 quick（`--skip-essence-wars`，无 `essence-wars` 第三方依赖），全量基准只在本地 Windows 实跑。
5. **本机工具链限制**：无 `dotnet`/`go`/`rustc`，C#/Go/Rust 模板仅静态一致性检查未编译；CMake/CTest 来自 CLion 内置（不在 PATH，verify 脚本有探测）；本地 Python 3.13.16 / Node 22.23.2 与 CI 的 3.11 / 20 有版本差，CI 用 Python 3.11 实跑结果见 §4。
6. **historical/benchmarks 报告表头**：`REGRESSION_BENCHMARK_REPORT.md`（脚本标题仍写 v3.4.0 文案）与 `LOCM_CASE_STUDY_REPORT.md`（脚本标题仍写 v3.5.0 文案）沿用历史文案，数据行为本次 v5.2.0 重生成；`ESSENCE_WARS_CASE_STUDY_REPORT.md` 内部"unchanged in v5.1.0"等句子为历史说明。
7. **查不到/未独立验证**：见 §6 第一轮 4 项 + 未能验证项。

## 8. 遗留 / 下一步方向（优先级建议）

1. **真实签名 provenance**：在 `verideck.replay.v1` 之上增加可选 Sigstore/cosign 或 GitHub OIDC attestations（`attestations`），补 SLSA Build L2/L3；当前 bundle 仅内容摘要。
2. **Replay 的阈值全透传**：把 `GateThresholds` 其余阈值暴露为 bridge CLI flags 或让 `replay_bundle` 支持 `--thresholds-json` 覆盖，消掉"重放走 CLI 默认阈值"的限制（对非默认阈值 bundle 当前会不一致并在比对中显式报出）。
3. **Power Calibration 扩展到多模型/多 p0/真实 top-up 触发分布的离线复算**，并补 group-sequential/α-spending 解析口径（承接 v5.1.0 遗留 1）。
4. **CI 提速与覆盖**：当前 CI quick 约 5–7 分钟/平台（含 C++ 构建/CTest/54 组单测）；可加 `actions/cache` 缓存 CMake 构建，或新增 nightly/manual 全量 job（装 `essence-wars==0.12.0` 跑含 Essence-Wars 的全量 41 步）。
5. **actions 版本跟进**：checkout@v4/setup-python@v5/setup-node@v4 已被提示 Node 20 runtime 弃用，可评估升级到当前主版本。
6. **C++ 报告补 `threads` 字段**：使 bundle 的 `search_budget` 更完整（非必须；验证结果确定性与线程数无关）。
7. **模板真实编译**：在装有 `dotnet`/`go`/`rustc` 的环境编译 4 个多语言模板（v5.1.0 遗留）。
8. **`control_same_rules` 字段命名区分**（v5.1.0 遗留 5）。

## 9. 复现与交接清单（v5.2.0 封版命令）

```bash
cd /d D:\Workspace\VeriDeck   # 或 PowerShell: cd D:\Workspace\VeriDeck
# 1) 快检（跨平台；Windows PowerShell 可用 pwsh scripts/verify_release.ps1 -Quick）
python scripts/verify_release.py --quick
# 2) 全量（追加工作台 live / 8 场景回归 / 5-seed 消融 / LoCM / 实战演练 / 历史回放 / Essence-Wars 案例 / Power Calibration）
python scripts/verify_release.py
# 3) 本轮新能力专项
python python/check_utf8.py --self-test
python python/replay_bundle.py --self-test
python python/test_replay_bundle.py
python benchmarks/run_power_calibration.py --self-test
python benchmarks/run_power_calibration.py --reps 200 --seed 20261228
# 4) Replay Bundle 端到端示例
python python/external_sim_bridge.py \
  --base-cmd "python examples/mock_stdio_combat_server.py --serve --label base" \
  --patched-cmd "python examples/mock_stdio_combat_server.py --serve --label clean" \
  --seed 35001 --pop-size 6 --generations 1 --psro-rounds 1 --holdout-pairs 4 \
  --out-json build/replay_e2e_report.json --replay-bundle-out build/replay_e2e_bundle.json
python python/replay_bundle.py validate build/replay_e2e_bundle.json
python python/replay_bundle.py replay build/replay_e2e_bundle.json --workers 1
# 5) 版本/工作区/tag 检查
python python/verideck_cli.py version
git status --short
git tag -n v5.2.0
```

交接注意：
- `build/` 全部是 gitignored 过程目录，可删除重跑；canonical 报告在 `benchmarks/*.md`。
- 任何修改 `external_sim_bridge.py` 门禁统计的改动都必须重跑 `python/test_cross_version_topup.py`、C++ `patch` suite 与 `verify_release.py` 全量，并重新评估 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md` 的 `mode_switch_duel_attrition` 数值。
- 修改 Replay Bundle schema/实现/文档需五处同步：`docs/schemas/verideck.replay.v1.schema.json`、`python/replay_bundle.py`（build/validate/compare）、`docs/REPLAY_BUNDLE.md`、`python/test_replay_bundle.py`、HTML 渲染 `python/analyze_report.py`。
- verify 执行图变更需同步 `.github/workflows/verideck-ci.yml`（CI 调 `verify_release.py --quick --skip-essence-wars`）；`python/requirements.txt` 是 CI 唯一 pip 安装源（当前 numpy/scipy）。