# VeriDeck v6.2.0 — NEXT_STEPS / 收尾与交付记录

> 本文件当前版本为 **v6.2.0** 的单页事实底账（见下方「v6.2.0」节）；其后 v6.1.0 与 §0–§8 为历史存档（其中步骤数 46/38/35、108 checks 等为当时口径，v6.2 现行为 47/39/36、新增 `batch-rpc-tests` / `test_batch_rpc.py` 41 checks）。所有数字来自本机/CI 真实执行；未执行或无法验证的项目均明确标注。

## v6.2.0（2026-12-30，SemVer MINOR：批量 JSON-Lines RPC + 能力协商 + 路线图）

- **发布版本**：`v6.2.0`（SemVer 2.0.0 §7 MINOR：线协议能力标签与批量 op 为后向兼容新增，未声明能力的适配器行为不变；默认阈值/`gate_passed` 语义/`cache_format_version=4.1.0` 不变）
- **提交 / 标签**：release commit `5eb1a2f`（完整 `5eb1a2fe993b70dd42bbbcabf04f4244278a81c6`）；annotated tag `v6.2.0`（tag object `de4b4cd` → commit `5eb1a2f`）；GitHub Release id `503946747`（https://github.com/sdg-28/verideck/releases/tag/v6.2.0 ，target `5eb1a2f`）；`main` 与 tag 已 `git push origin`。
- **基线**：v6.1.0（HEAD `c746aa9`，tag `v6.1.0`）
- **仓库 / 分支**：`https://github.com/sdg-28/verideck` `main`
- **验证入口**：`python scripts/verify_release.py`（全量 **47** 步；`--quick` **39** 步；`--skip-essence-wars` **36** 步；新增 `batch-rpc-tests`）
- **规划文档**：`docs/ROADMAP_V7.md`（两阶段路线图 + 独立对抗审查 Round 1 FAIL→修订→Round 2 PASS 记录）

### 1. 路线图摘要（docs/ROADMAP_V7.md）

- **Phase 1 / v6.2.0（本轮已交付）**：批量 JSON-Lines RPC + 能力协商，消除 v6.1 profile 的同步逐场 RPC 往返瓶颈（C++ 目标 ≥2× 定为 stretch，实测 2.85×）。
- **Phase 2 / 下一大方向（v6.3.0 候选，SemVer 待 design freeze 判定）**：可选正式序贯检验 α-spending（OBF/Lan-DeMets/Pocock，默认 off，opt-in，双端同步 + 校准复核）；采用/真实引擎验证轨（PyPI 需凭据、文档站/在线 demo、第二真实引擎时间盒、holdout 24 vs 32 统一均为条件项）。
- **不做清单**：不放松统计阈值/工作量/RNG、不改 default 门禁语义、不做无凭据 PyPI 发布、不引入未核实引擎、不重写历史基线；规划与实现均不得自审。
- 独立对抗审查：Roadmap Round 1 **FAIL**（0 BLOCKER / 1 MAJOR：§0 与未提交工作树漂移 / 7 MINOR / 4 NIT）→ 修订后 Round 2 **PASS**（0 BLOCKER / 0 MAJOR；r2-1 计数 32→38 已修，r2-2 adapter checklist 已补）。

### 2. 实现摘要（批量 RPC + 能力协商）

- **协议**：`info.capabilities` 可选 string 数组；`"simulate_batch"` 能力为 opt-in，未声明则保持逐场 `simulate`；未知能力标签忽略、畸形 capabilities 报错（不额外探测）。
- **请求/响应**：`{"op":"simulate_batch","matches":[...]}`，bridge 按 `BATCH_MAX_MATCHES=64` 切子批，超时 `max(rpc_timeout, min(rpc_timeout*n, 300s))`；响应 `{"results":[...]}` 严格校验 list/等长/每项 winner/turns/error/replay_log，按下标保序、含 `seed_str`/`record_replay`；schema 新增 `InfoResponse.capabilities` 与 `SimulateBatchResponse`。
- **适配器**：C++ arena（嵌套对象/转义解析加固、锚定 bool 解析、`>2^53` seed 整数 token、声明能力）、mock、LoCM、Essence-Wars、Python/Node SDK 参考服务端均声明并实现批量；`docs/EXTERNAL_PROTOCOL.md` 更新规则并新增 copy-paste 适配器接入清单与 `seed_str` 精度边界。
- **测试**：新增 `python/test_batch_rpc.py` **41 checks**（能力协商/legacy 回退/计数、保序/replay/seed_str、130 局 64/64/2 子批、畸形响应拒绝、pool legacy/1w/2w、20 次重复压力、schema 静态断言、C++ batch==single/4w==1w/原始解析边界、mock batch==single/畸形请求 error frame 不崩/seed_str 大数优先级），注册 verify 步 `batch-rpc-tests`。
- **Wave 1 独立对抗审查**：**PASS**（0 BLOCKER / 0 MAJOR / 6 MINOR / 4 NIT）。已闭环：w1-1 mock/LoCM 批量 `seed_str` 优先、w1-3 mock 批量畸形条目 error 帧不崩、w1-4 C++ 注释注明 `seed_str` 忽略与 int 范围假设、w1-6 请求侧畸形/survival 断言；w1-5 replay/报告对等由冻结基线 parity（pass=3 fail=0，diff 仅版本串）与 batch==single 覆盖；w1-2 LoCM/Essence 批量对等自动化留作后续（二者共用已测单局路径，Essence 自测与 full case study PASS）。
- **性能（benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md §10）**：最终清洁 3-rep（median，workers=4，冻结 v5.2.0 基线）C++ 23.64→8.29s **2.85×**（reps before 23.638/24.363/22.697，after 8.288/7.864/8.434）；Mock 38.37→12.20s **3.15×**；micro 构造 C++ 3.11× / Mock 3.28×；parity 仅 3 个版本串差异。诚实披露：另一清洁首跑 C++ 2.90×/Mock 3.09×；与审查测试并发时 C++ 仅 1.78×/Mock 2.95×（宿主负载约 60%），均写入 §10。

### 3. 本地验证（实测回填）

- **全量**：`python scripts/verify_release.py --log-dir build/release_verify_v62_final` → **`RESULT: PASS (47/47 steps green, 0 skipped, 0 warned)`**（log `build/v62_full_verify.log`，summary `build/release_verify_v62_final/summary.json` generated_at `2026-12-30T13:01:49Z`；含 C++ build/CTest 7 套件/54 单测、`autobalance-perf-parity` PASS、`batch-rpc-tests` 41 checks、replay 108、scaffold 39、SDK 认证、Essence-Wars 全套、历史回放、power calibration；canonical 报告中 Essence-Wars / historical-replay / live-combat-drill 三份已按 v6.2.0 重生成，LoCM/REGRESSION 等历史套件报告保留其基准标题版本）。注：`--list` 三档 47/39/36 不含全新 build 触发的条件步 `cmake-configure`，本次 summary 实际执行并包含该步（47/47）。性能倍数按一位小数四舍五入展示，原始值见 `speedup_summary.json`（2.852× / 3.146×）。
- **只读核实 Round 2**：独立复核 **PASS**（报告 `verification_v7_round2.md`）：三档计数、summary 47/47、性能数字与 §10 一致、bridge/适配器/schema/版本常量与 Wave1 修复均核实；观察项（C++ 批量单帧异常边界、历史报告标题、四舍五入口径）已在本节与 ROADMAP 注明。外部文献补充 RFC 9113 HTTP/2 多路复用（A 级，rfc-editor.org）佐证通道复用摊薄往返机理。
- **独立对抗审查 Wave 2**（`adversarial_review_v62_wave2.md`）：结论 **PASS**（0 BLOCKER / 0 MAJOR / 2 MINOR / 6 NIT）。已闭环 w1-3/4/6/7/8/9/10；部分闭环 w1-1（mock 全路径、LoCM 单局路径本轮补 `resolve_request_seed`）、w1-5（由 parity 套件覆盖）；w1-2（LoCM/Essence 批量对等自动化）仍记录为后续项。w2-1 LoCM 单局 seed_str 已修；w2-4/w2-5/w2-6 文档 NIT 已同步。
- **外部核实**：见 §5（Round 1 已完成；Round 2 见下）。
- **GitHub Actions 实跑（commit `5eb1a2f`，2026-12-30，API 复核）**：push `main` run [`52756543305`](https://github.com/sdg-28/verideck/actions/runs/52756543305) **success**（updated 13:14:01Z）；push tag `v6.2.0` run [`52756555274`](https://github.com/sdg-28/verideck/actions/runs/52756555274) **success**（updated 13:13:40Z）。tag run jobs：Quick release verification `ubuntu-latest` 成功（13:08:52→13:12:42）、`windows-latest` 成功（13:08:46→13:13:40）、Compile & doctor polyglot templates (C# / Go / Rust) 成功（39s）、Replay bundle provenance attestation 成功（24s）、Full release verification 仅 nightly/manual 触发（skipped）；artifacts：`release-verify-ubuntu-latest` 75,947 B、`release-verify-windows-latest` 77,363 B、`template-compile-Linux` 3,790 B、`provenance-attest-52756555274` 15,533 B。main run 同样 4 jobs 成功（quick ubuntu/windows、模板编译、attestation），artifacts 75,949 / 77,382 / 3,791 / 15,502 B。
- **推送后 `git+https` 复测**：本地 Windows 全新 venv `build/venv_v62_postpush`，`pip install --no-deps git+https://github.com/sdg-28/verideck.git` rc=0；`pip show verideck` → `Version: 6.2.0`、`License-Expression: MIT`；安装态 `verideck version` → `VeriDeck v6.2.0 | verideck_cli=NOT_BUILT | cpp_arena=NOT_BUILT`（rc=0）。云主机 Linux 复测未在本轮重做（CI ubuntu-latest 已实跑成功），不虚报。

### 4. 诚实边界与遗留

- C++ 性能在并发负载下可降至 1.78×，清洁 3-rep 为 2.85×；报告同时保留三组数字与测量条件，不择优宣称。
- C++ arena 示例不读取 `seed_str`（以整数 `seed` token 为准，>2^53 整数精确），已在代码注释与 EXTERNAL_PROTOCOL 清单写明；LoCM/Essence 批量对等未单独加入 batch 套件（由 self-test/case study 覆盖单局路径）。
- 下一阶段 α-spending、PyPI、文档站/在线 demo、第二真实引擎、holdout 24/32 统一均未在本轮实施，列为路线图条件项。

## v6.1.0（2026-12-29，SemVer MINOR：开源采用层 + 首用体验 + 技术遗留收口）

- **发布版本**：`v6.1.0`（SemVer 2.0.0 §7 MINOR：仅向后兼容新增/文档/元数据；线协议、默认阈值、`gate_passed` 语义、`cache_format_version=4.1.0` 均未改）
- **基线**：v6.0.0（HEAD `65ea63b`，tag `v6.0.0`）
- **提交 / 标签**：release commit `d0c5659`；annotated tag `v6.1.0`（tag object `eaab33c` → commit `d0c5659`，本地与 `origin` 一致）
- **仓库 / 分支**：`https://github.com/sdg-28/verideck` `main`
- **验证入口**：`python scripts/verify_release.py`（全量 **46** 步；`--quick` **38** 步；`--skip-essence-wars` **35** 步；v6.1 新增 `verideck-cli-scaffold-tests`）

### 1. 开源合规与发布运营

- `LICENSE`：标准 MIT 文本，`Copyright (c) 2026 sdg-28 / VeriDeck contributors`（纯 ASCII）。
- `pyproject.toml`：采用 PEP 639 现代元数据——`build-system.requires = ["setuptools>=77.0.3"]`、`license = "MIT"`、`license-files = ["LICENSE"]`（移除 deprecated License classifier）、classifiers/keywords/authors、`[project.urls]`（Homepage/Repository/Issues/Releases）；`py-modules` 补入 `replay_bundle`（安装态可调用 `verideck replay`）。
- `README.md`：顶部 CI / Release / Python badges；新增「安装」章节（pip / git+https / 源码、验证命令、安装边界）与许可证/社区链接；`README.en.md` 英文入口（是什么/为什么/3 命令快速开始/6 语言 SDK 入口/诚实边界/中文 README 链接）。
- `CONTRIBUTING.md`、`SECURITY.md`、`.github/ISSUE_TEMPLATE/bug_report.yml`、`feature_request.yml`（PyYAML `safe_load` 通过；相对链接 24 条全部解析）。
- GitHub 运营（经 opencli 已登录 sdg-28 上下文与仓库 API 实做）：创建 Release `v6.0.0`（https://github.com/sdg-28/verideck/releases/tag/v6.0.0）；设置 repo topics `card-game,ci,cpp,game-balance,mcts,python,testing`；About description 更新；创建 Release `v6.1.0`（id `501996461`，https://github.com/sdg-28/verideck/releases/tag/v6.1.0 ，target `d0c5659`，release notes 已写入）；GitHub API 识别 `license = MIT License (spdx_id: MIT)`。

### 2. 首用体验（干净 venv 实测）

- `pip install .`（`build/venv_pkg`，Python 3.13.16）：EXIT=0，70.1s；装得 numpy 2.6.0、scipy 1.18.1、verideck；`pip wheel . --no-deps` 15.5s 生成 `verideck-6.0.0-py3-none-any.whl`（199,559 B；**该次构建在 bump 6.1.0 之前的基线树**），METADATA 含 `License-Expression: MIT`、`License-File: LICENSE`、4 条 Project-URL、LICENSE 位于 `licenses/LICENSE`、14 个 Python 模块齐全。`verideck version`（`verideck_cli=NOT_BUILT | cpp_arena=NOT_BUILT`，未编译 C++ 属预期）、`verideck --help`、`verideck doctor --cmd ...` 在安装态正常。
- **bump 6.1.0 后干净 venv 复测**（`build/venv_v61`，Python 3.13.16）：`pip install .` EXIT=0；`pip show verideck` → `Version: 6.1.0`、`License-Expression: MIT`；`verideck version` → `VeriDeck v6.1.0 | verideck_cli=NOT_BUILT | cpp_arena=NOT_BUILT`；`verideck --help` EXIT=0；安装态 `init-adapter` 落盘 EXIT=0；`pip wheel . --no-deps` EXIT=0 生成 `verideck-6.1.0-py3-none-any.whl`（202,638 B），METADATA 含 `Version: 6.1.0`、`License-Expression: MIT`、`License-File: LICENSE`、4 条 Project-URL，wheel 内含 LICENSE。
- `pip install git+https://github.com/sdg-28/verideck.git`（独立 venv）：EXIT=0，72.0s，解析到远端 HEAD `65ea63b`（v6.0.0）；**诚实边界**：推送前远端旧 `pyproject.toml` 无新许可元数据，故该次 wheel 无 License 行；v6.1 许可元数据需推送后新安装才生效。
- `verideck init-adapter --lang python|node --out DIR [--name NAME] [--force]`：内嵌 starter（Python stdlib / Node readline 零依赖，不依赖 package data）；`python/test_cli_scaffold.py` **39 checks** 全过（两语言 starter doctor 全 checks 通过、seed=null 容错、参数/路径错误校验、覆盖守卫与 `--force`）；默认拒绝覆盖已有 starter，`--out` 指向文件时结构化退出 2；安装态控制台脚本复测可正常落盘 starter。

### 3. 技术遗留收口

- **C++ thresholds 回写**：`cpp/src/main.cpp` 的 `verify-patch` JSON 报告新增顶层 11 字段 `thresholds` 块，字段名/类型与 Python `thresholds_to_dict` 一致（float / int target / bool enable；不输出 C++ 额外 `min_skill_wr`/`max_card_abs_delta`）；默认与自定义 patch JSON 注入（0.10/0.50/48/false/0.25）实测逐字段回显。`replay_bundle.py` 既有 `compare_thresholds`（容差 1e-9）现用于 C++ 回放；旧二进制缺块记 `thresholds_checked=False` 跳过不计失败（兼容契约已测试）。`test_replay_bundle.py` 96→**108 checks**（新增真实 C++ 报告块/11 键/默认一致/合成篡改/缺键/旧二进制跳过/live replay `thresholds_checked=True` 断言）；`docs/REPLAY_BUNDLE.md` §7 旧限制已更新。
- **C++ 性能（先 profile，诚实未达 2×）**：v6.1 官方 3-rep 复测（冻结 v5.2.0 隔离基线，workers=4，median）：Mock 26.92→12.51s = **2.15×**；C++ 16.33→10.57s = **1.54×**（未达 2×）；micro 构造 Mock 2.81× / C++ 3.20×；`test_auto_balance_perf_parity.py` `pass=3 skip=0 fail=0`（排除键仅 `elapsed_s` 与版本串）。profile（§9.2）：单次插桩总 12.081s，`evaluate_external_snapshot` 8.961s（26 次，中位 0.334s），`simulate_batch` 9.335s/2652 批/63,236 场，18 次池构造 1.020s；单场引擎计算 0.06ms vs 父进程 RPC wait 0.182ms、JSON encode 0.025ms/decode 0.017ms → **更正 v6.0「child-compute-bound」说法**，瓶颈是同步 JSON-Lines 逐场往返；未落批量协议（需同时改 bridge + 两后端 + 触碰 replay 线协议），列为未来选项，未通过砍场次/放松阈值/RNG 换时间。`benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md` 已加时间线说明与 §9 复测，§1–§6 明确为 v6.0 当时记录。
- **α-spending 评估**：新增 `docs/alpha_spending_evaluation.md`（当前两 look 自适应非 α-spending；Pocock/OBF/Lan-DeMets 边界与适用性、双端成本、与经验校准关系）；决定 **v6.1 不做**，默认行为与既有测试不变；若未来转 ≥3 次计划 look/在线监控建议 LDM 并重跑 null 校准。
- **保留的已知边界**：Python 初始 holdout 32-if-pop>=28 vs C++ 24 的差异保持不变（v6.0 已披露）；`thresholds_checked=False` 仅用于旧 C++ 二进制（新二进制严格比对）。

### 4. 本地验证（实测回填）

- **Quick（`--quick --skip-essence-wars`，`build/release_verify_v61_q1`）**：`RESULT: PASS (35/35 steps green, 0 skipped, 0 warned)`；日志 `build/v61_q1.log`，`summary.json` generated_at `2026-12-29T06:23:43Z`；含 `verideck-cli-scaffold-tests`、`python-replay-bundle-tests`、C++ 构建/CTest 7 套件/54 组单测，全部 PASS。
- **全量（verify_release.py 无参数，含 Essence-Wars、canonical 基准报告重生成、power calibration full）**：`RESULT: PASS (46/46 steps green, 0 skipped, 0 warned)`；日志 `build/v61_full_final.log`，日志目录 `build/release_verify_v61_final`，`summary.json` generated_at `2026-12-29T06:55:20Z`（最终修复后重跑：verify `--list` 实测 46/38/35 与 runner 一致；scaffold 39 checks；replay 108 checks；全量 canonical 报告已按 v6.1.0 重生成）。
- **GitHub Actions 实跑（commit `d0c5659`，2026-12-29，均已在仓库 Actions 页面复核）**：push `main` run [`52469762089`](https://github.com/sdg-28/verideck/actions/runs/52469762089) **success**（4m 3s）；push tag `v6.1.0` run [`52469776608`](https://github.com/sdg-28/verideck/actions/runs/52469776608) **success**（4m 8s）。tag run jobs：Quick release verification `ubuntu-latest` / `windows-latest` 均成功、Compile & doctor polyglot templates (C# / Go / Rust) 成功（49s）、Replay bundle provenance attestation 成功（21s）、Full release verification 仅 nightly/manual 触发（skipped）；artifacts：`release-verify-ubuntu-latest` 73.9 KB、`release-verify-windows-latest` 75.2 KB、`template-compile-Linux` 3.69 KB、`provenance-attest-52469776608` 15.4 KB。
- **推送后 `git+https` 复测**：云主机 Linux 全新 venv `pip install --no-deps git+https://github.com/sdg-28/verideck.git` 装到 `Version: 6.1.0`、`License-Expression: MIT`、`License-File: LICENSE`；本地 Windows 全新 venv `build/venv_v61_postpush` 复测 rc=0（82.4s）→ `Version: 6.1.0`、`License-Expression: MIT`，`verideck version` → `VeriDeck v6.1.0 | verideck_cli=NOT_BUILT | cpp_arena=NOT_BUILT`（推送后本地复测原先因环境离线中断，已补测）。

### 5. 独立只读核实与对抗审查

- **只读核实 Round 1**（`verification_v61_round1.md`，230 行）：MIT 标准文本/版权行（choosealicense/OSI/SPDX，A 级）；PEP 639 指出 `license = "MIT"` 需 setuptools>=77.0.3、旧表形式与 classifier deprecated（peps.python.org/pep-0639，A 级）→ 已按建议升级；GitHub 文档指出 Release 与 tag 独立、topics ≤20 个（docs.github.com，A 级）并核对仓库 0 Release/topics 现状；α-spending 学术（Lan-DeMets 1983 DOI 10.1093/biomet/70.3.659，A 级）与 RPC profile 先分段测量建议已吸收。
- **只读核实 Round 2**（`verification_v61_round2.md`）：独立复核工作树基本 PASS。确认 LICENSE 标准 MIT、PEP 639 元数据与本地 wheel（`verideck-6.1.0`，`License-Expression: MIT`、`License-File: LICENSE`、4 条 Project-URL、LICENSE 入 wheel）、3 个 badge URL HTTP 200、主文档本地链接 0 死链、issue YAML 合规、C++ 11 字段与 Python 逐字段同名同类型、replay 108 checks/topup 44 项通过、性能 2.15×/1.54× 复算一致且未达 2× 如实披露、α-spending 明确未实现、v6.0.0 Release 与 7 个 topics/About 已设置、活动版本串全高 6.1.0 且 `cache_format_version` 保持 4.1.0。指出待闭环：全量 verify 未跑完（当时）、未提交/未推送、canonical 报告头仍 v6.0.0、`--list` 少报 1 步（与对抗审查 P2-1 同源）、SECURITY 兜底/α 文献 inline 引用（已补 DOI 文献）。核实依据含 docs.github.com、peps.python.org/pep-0639、PyPA 与 GitHub/SPDX 公开文档（A 级）。
- **独立对抗审查 Wave 1**（`adversarial_review_v61_wave1.md`）：结论 **PASS WITH FIXES**（P0=0，P1=0，P2=2，P3=5）；独立复跑 utf8 146 文件 0 错、scaffold 29 checks（修复前）、replay 108 checks、topup 44、SDK 认证 52/52、holdout/perf parity PASS。P2-1 `verify_release.py` `plan_step_names` 漏登 `verideck-cli-scaffold-tests`（导致 `--list` 少 1 步）；P2-2 `init-adapter` 静默覆盖已有 starter、`--out` 指向文件抛 traceback、starter `seed=null` 无容错。**修复**：`plan_step_names` 补步（`--list` 实测 46/38/35）；`init-adapter` 增加覆盖守卫（默认拒绝、`--force` 才覆写）、`--out` 非目录结构化退出 2、starter 对 `seed=null` 容错；`test_cli_scaffold.py` 扩为 **39 checks** 并全过。P3 卫生项同步收口（HANDOVER 当前版本标签、α 文档 44/54 与文献引用、CONTRIBUTING 加 scaffold 测试、NEXT_STEPS bump 后 wheel 复测口径、replay 帮助版本标注统一）。
- **独立对抗审查 Wave 2**（`adversarial_review_v61_wave2.md`）：结论 **PASS**（P0=0，P1=0，P2=0，P3=2 NIT + 1 历史观察项）。独立实测确认 Wave 1 的 P2-1/P2-2 与五项 P3 全部闭环：`--list` 46/38/35 与 runner/文档一致；`--force` 覆盖守卫默认退出 2 且不覆写、`--out` 非目录结构化退出 2 无 traceback、Python/Node seed=null 容错；`test_cli_scaffold.py` 39 checks、replay 108、topup 44、SDK 认证 52/52、holdout/perf parity 全过；全量 summary 46/46 PASS（06:55:20Z）与 NEXT_STEPS §4 一致；canonical 报告头 v6.1.0 且统计结论未改。残留 NIT：NEXT_STEPS 一处 0x0B 控制字符（已修回 `verify_release.py`）、Node seed=null 断言未覆盖（代码已容错，测试后续补）；历史观察项：REGRESSION 报告 control 行 verdict 标签口径为 v6.0 既有、不阻断。

### 6. 诚实边界与遗留

- C++ e2e **1.54× 未达 2×**（v6.1 复测），剩余杠杆是批量线协议（跨 bridge/双后端/replay 格式），本轮未做；v6.0 与 v6.1 两轮实测数字都保留并注明口径/时间，不择优宣传。
- α-spending 未实现（仅评估文档），默认统计语义不变；序贯设计仍为 v6.x 候选。
- `pip install git+https://...` 推送后已复测（云主机 Linux + 本地 Windows 双端）：装到 `6.1.0`，METADATA 含 `License-Expression: MIT`、`License-File: LICENSE` 与 `verideck` entry point。
- `verideck init-adapter` 生成的是自包含占位 starter（需替换 catalog/simulate 为真实确定性模拟器），不是完整游戏实现。
- 发布后运营已回填确认：Release `v6.1.0` 已创建（id `501996461`）、topics/license 识别正常（`spdx_id: MIT`）、GitHub Actions 双平台运行 success（run `52469762089` / `52469776608`）。
- 本地无 dotnet SDK/go/rustc/gh：模板真实编译与在线 attestation 仍由 GitHub Actions 完成；C++ 二进制需 CMake 构建（pip 安装态 `cpp_arena=NOT_BUILT` 属预期）。

---

## 0. 版本快照

- **发布版本**：`v6.0.0`（SemVer MAJOR；基线 `v5.2.0`）
- **提交 / 标签**：`2f5e95a`（release）→ `ed69185`（CI 首跑修复，最终发布树）；annotated tag `v6.0.0`（tag object `fbbc0fd` → commit `ed69185`；`git show v6.0.0` 可核对）
- **仓库 / 分支**：`https://github.com/sdg-28/verideck` `main`
- **更新日期**：2026-12-28
- **缓存格式**：`cache_format_version = 4.1.0`（未改）
- **验证入口**：`python scripts/verify_release.py`（全量 45 步；`--quick` 37 步；`--skip-essence-wars` 34 步）

### SemVer 6.0.0 判定理由（公开 API 边界 + 破坏点清单）

**本项目对 SemVer 声明的公共 API 边界**（本次明确写入，回应独立核实 round2）：① 线协议 `verideck.sim.v1` / `verideck.project.v1` 与双语言 SDK 导出；② Replay Bundle schema `verideck.replay.v1`（含 `validate`/`replay` 校验规则）；③ CLI 子命令/参数/退出码；④ SDK 认证契约（`doctor` 合规判定字段与退出码）；⑤ 公开基准/案例脚本与 canonical 报告的**场景标识符和字段结构**；⑥ `scripts/verify_release.py` 步骤名/`summary.json`。按 SemVer 2.0.0 §8，公共 API 存在不兼容变更时必须升 MAJOR；本轮存在以下三处实际不兼容变动：

1. **Replay Bundle schema 收紧**：`docs/schemas/verideck.replay.v1.schema.json` 的 `determinism.thresholds` 新增 11 字段全部 required 且 `additionalProperties:false`，同时新增可选 `provenance` 块。v5.2.0 `replay_bundle.py build` 未显式传阈值时默认只写 4 个字段（`max_first_player_dev`/`abs_max_first_player_dev`/`max_exploitability`/`min_entropy_drop`），这类既有 v5.2.0 bundle 在新 schema 下校验不再通过（需要重新生成或补全快照）。这是对既有公开产物 schema 的真实破坏。
2. **场景标识符无别名改名**：`benchmarks/run_essence_wars_case_study.py` 与 canonical 报告把公开控制场景键 `control_same_rules` 改为 `control_identical_rules_absolute_health`（旧名无别名、不再作为现行场景名）；下游按旧 key 读取报告/脚本输出会断裂。
3. **`doctor` 默认合规口径收紧**：`python/sim_protocol.py doctor` 新增 `robustness` 探针（未知 op + 畸形 JSON），旧版能通过但在这两类输入上挂起/崩溃的适配器现被判 `verideck.sim.v1 non-compliant`（退出码 1）；默认认证行为变化。

**兼容增量部分（如实说明）**：线协议 required 字段、双 SDK 既有导出、CLI 旧参数、`gate_passed` 合取语义、11 个统计阈值默认值与门禁 PASS/FAIL 数值、`cache_format_version`（4.1.0）均未改变；新增字段/CLI 为加法。若把公共 API 边界缩窄到仅线协议+SDK，本轮可判 MINOR；本项目按上述公开契约范围判定 **MAJOR 6.0.0**，并把三处破坏点明示于此与 README。只读核实 round2 的独立意见（"按线协议/SDK 字面偏 MINOR；若声明上述公共 API 边界并列出破坏点则 MAJOR 可辩护"）已吸收：本文件即补全后的边界与清单。

## 1. 改动总览

### 1.1 统计可信层与门禁语义

- `benchmarks/run_power_calibration.py` 重写 + `benchmarks/POWER_CALIBRATION_REPORT.md` 重生成：
  - 主表零效应 **2000 reps/臂**、非零 400 reps/臂；敏感性矩阵 p0 ∈ {0.35, 0.5, 0.65} × anchors {0.05, 0.075, 0.10} × 两生成模型（flip 配对 CRN / latent 共享潜变量噪声），零效应 1000 reps/臂；
  - 合计 **38 个零效应臂 / 40,000 次零效应重复**，全量约 6.85s，复用 `external_sim_bridge.py` 生产终审谓词；
  - 所有零效应配置 Wilson 95% 上界最大 **3.7%**（α=0.01 参考 4.1%）≤5% → 按二选一选择**固化经验校准**分支（未实现 OBF/Pocock/Lan-DeMets 序贯设计；报告明确 Monte Carlo 经验上界 ≠ 解析 α 控制、top-up 非 alpha-spending、序贯设计留 v6.x）；
  - 主表 power（ON/OFF）：δ=0.10 6.5%/5.0%、0.15 26.8%/13.0%、0.20 63.5%/29.8%、0.24 79.0%/53.0%；零效应 ON 0.1%（95% 上界 0.3%）、OFF 0.1%（上界 0.4%）；`--self-test` 10/10。
- `python/external_sim_bridge.py`：
  - 新增 `--thresholds-json PATH`（11 个 `THRESHOLD_FIELDS` 子集严格校验；报告回显完整 `thresholds` 快照；显式 topup flags 在其后覆盖）；
  - 保留 `gate_passed`（合取，向后兼容），新增 `absolute_health_gate_passed`、`relative_regression_gate_passed`、`gate_scope`、`gate_reasons_scope`（reasons 带 scope），终审判定抽为 `cross_version_break_detected`；
  - 阈值语义/默认值/统计计算与种子/RNG 未改。
- `benchmarks/run_essence_wars_case_study.py` + `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`：控制场景改名 `control_same_rules` → `control_identical_rules_absolute_health`；全量重生成（约 101.6s）：control FAIL = abs FAIL / rel PASS（`UNCOUNTERED_THREAT`，两池快照逐字相等）；mode_switch PASS / abs PASS / rel PASS（+23.4pp，z=7.93，CI low 51.3%）；policy_swap FAIL / abs PASS / rel FAIL（85.4% vs 29.2%，z=8.11）。
- 新增 `python/test_holdout_parity.py`（C++/Python 共享数组 parity、资格/终审边界、阈值快照、真实 C++ `--verify-patch` 报告逐字段复核；如实断言已知设计差异：Python 初始 32 if pop>=28 else 24，C++ 固定 24）；
- `cpp/src/patch.cpp` / `cpp/include/verideck/patch.hpp` 导出 `summarize_paired_crn`；`cpp/tests/test_verideck.cpp` 新增双端 parity 与阈值边界翻转单测（`ci_low>0.54`、`exploit>0.12`、`delta>0.08` 严格，`z>=2.0` 非严格，含 ±1e-9 边界）；C++ 阈值仍经 patch spec JSON `thresholds` 对象透传（无独立 CLI flag）；
- `python/test_cross_version_topup.py` 44 项 `[OK]` 断言全过；`cpp` ctest 7/7、`verideck_tests` 54/54。

### 1.2 Replay 阈值全透传 + 可选 Provenance

- `python/replay_bundle.py`：
  - bundle `determinism.thresholds` 完整记录 11 个 GateThresholds 字段；外部 replay 用 tempdir `--thresholds-json` 透传并在回放后逐字段比对报告 `thresholds` 与快照（容差 1e-9；旧报告无该块则 `thresholds_checked=False` 跳过）；
  - `replay --thresholds-json` 仅作诊断校验，bundle 为准，冲突退出 1；旧桥接缺 `--thresholds-json` 且非默认阈值时报错不静默；
  - C++ 路径从原始 patch 派生临时 patch JSON 注入阈值快照；原始 patch 缺失显式报错；C++ 报告不回写 `thresholds` 块属已知限制；
  - 可选 out-of-band provenance：bundle 顶层 `provenance` 块（`scheme`: `unsigned`/`github-artifact-attestation`，`status`、`subject="bundle_file"`、`subject_digest=""` 避免循环引用、`attestation_file`、`verify_command`、`note`；纳入 `bundle_id` 摘要可被篡改检出；schema 未新增 required）；
  - CLI：`build --provenance-scheme github-artifact-attestation`、`provenance-attach <bundle> ...`、`verify-provenance <bundle> [--attestation] [--repo sdg-28/verideck]`（0 验证 / 3 SKIP 无 gh 或未附 / 1 失败）、`replay --require-provenance`（默认 false，无 attestation 仍 CONSISTENT 退出 0；true 时 SKIP/失败非 0）。
  - 本机无 `gh`：`verify-provenance` 实测退出 3；`--self-test` 通过。
- 新增 `docs/REPLAY_PROVENANCE.md`；更新 `docs/REPLAY_BUNDLE.md`、`docs/schemas/verideck.replay.v1.schema.json`；`python/test_replay_bundle.py` 扩至 **96 checks**（含非默认阈值 e2e：`--thresholds-json` 设 `cross_version_ci_threshold=0.50`、`max_otk_rate=0.25`，replay CONSISTENT、篡改快照退出 1；并含 v5.2.0 默认 5 键阈值快照（缺 6 个 v6 必填字段）被 v6 validator 拒绝的回归检查，坐实 SemVer MAJOR 破坏点 1）。
- 选型依据（只读核实 round1 §2）：GitHub OIDC artifact attestations 公开仓库 Free 可用（`id-token: write`/`contents: read`/`attestations: write`，`gh attestation verify` / 离线 bundle）；本地无 `gh` 不阻塞 replay；不声称 SLSA L2/L3 认证或内嵌签名。

### 1.3 CI 升级 + 模板真实编译 + Nightly 全量

- `.github/workflows/verideck-ci.yml` 重写为 4 jobs：
  1. `release-verify`（ubuntu + windows matrix，快速 `--quick --skip-essence-wars`，timeout 20m，pip 缓存 + `actions/cache@v6` 缓存 `build/CMakeFiles` 对象中间产物，key 含 OS + hashFiles）；
  2. `release-verify-full`（ubuntu，仅 schedule cron `17 18 * * *` = 北京 02:17 或 workflow_dispatch `full==true`，timeout 55m，安装 `essence-wars==0.12.0`，跑 `verify_release.py --skip-canonical` 全量不跳过 EW，上传 artifact `release-verify-full-<run_id>` 30 天）；
  3. `template-compile`（ubuntu，setup-dotnet 8.0.x / setup-go 1.26 / actions-rust-lang/setup-rust-toolchain@v2，跑 `scripts/ci_compile_templates.py` 真实编译 C#/Go/Rust 模板并用 `sim_protocol.py --cmd ... --out-json` doctor；缺工具链记 SKIP；汇总 `build/release_verify/template_compile/template_compile_summary.json`；无 FAIL exit 0）；
  4. `provenance-attest`（ubuntu，非 PR 触发；job permissions contents:read / id-token:write / attestations:write；mock 生成 demo bundle → validate → `provenance-attach --out replay_bundle.attested.json` → `actions/attest-build-provenance@v4` → 拷 attestation.jsonl 并交付 attested bundle → `gh attestation verify ... -R sdg-28/verideck` + `replay_bundle.py verify-provenance`（rc 必须 0）→ 上传 artifact `provenance-attest-<run_id>`）；
- Actions 版本（只读核实 round1 交叉确认部分）：checkout@v7（v7.0.1）、setup-python@v7（v7.1.0）、setup-node@v7（v7.2.0，项目 Node 22）、upload-artifact@v7（v7.0.2）、cache@v6（v6.1.0）、setup-dotnet@v6（v6.1.0）、setup-go@v7（v7.0.0/7.1.0）、actions-rust-lang/setup-rust-toolchain@v2（v2.0.2）、actions/attest-build-provenance@v4（v4.2.2）；旧 Node20 major 已消除；
- 新增 `scripts/ci_compile_templates.py`（C# 生成 net8.0 csproj，模板无 UnityEngine 依赖仅 System.Text.Json；Go `go build`；Rust `rustc -O`）、`docs/CI.md`；本地只做了 YAML pyyaml 校验、脚本 py_compile、C#/Go/Rust 均 SKIP（本机无 dotnet SDK/go/rustc）与静态链路实测，真实编译/attestation 以 GitHub 首跑为准并回填 §4。

### 1.4 SDK 认证（`verideck.sim.v1 compliant`）

- `python/sim_protocol.py doctor` 保留旧 `passed`/`protocol_version`/`checks`/`errors`/`warnings`，新增 `compliant`、`protocol="verideck.sim.v1"`、`verdict="verideck.sim.v1 compliant"|"verideck.sim.v1 non-compliant"`、`certified_at`、`exit_code`；新增 `robustness` 检查（未知 op + 畸形 JSON 探针）；新增 `--report-out PATH`（Markdown）、`--badge-out PATH`（SVG 绿 `#4c1` / 红 `#e05d44`）、`--json-report PATH`（`--out-json` 保留别名）、`certify` 别名；退出码 0 合规 / 1 不合规 / 2 写入失败；纯 stdlib。
- 新增 `python/test_sim_protocol_certification.py`（**52/52**，含不合规 fixture/坏命令/写入失败/UTF-8 与动态 `doctor_version == DOCTOR_VERSION`）、`docs/SDK_CERTIFICATION.md`、`docs/badges/verideck-sim-v1-compliant.svg`、`docs/examples/sdk_certification_report.md`（真实 Node 模板与 Python SDK demo 双目标运行生成，Doctor version=6.0.0，7/7 检查 PASS）。
- 口径收紧诚实披露：未知 op/畸形 JSON 挂起崩溃现在判不合规，旧适配器可能因此不合规。

### 1.5 第二真实引擎时间盒核实（负结果，不硬凑）

只读核实 round1 对照 7 候选（Pokémon Showdown、OpenRA、Wesnoth、Freeciv、0 A.D.、OpenTTD、OpenFront）：**无一同时满足**「pip/npm 单文件安装 + 现成 `verideck.sim.v1` 适配器 + 数值可 patch/可调 + 宽松许可（让商用/再分发无虞）+ 可在时间盒内真实编译实跑」。具体：Showdown MIT 但 IP/法务风险高且需自写桥接/数值 patch 钩子；OpenRA GPL-3.0、Wesnoth GPL-2.0+、Freeciv GPL-2.0（copyleft 传染性与构建体量）；0 A.D. 镜像归档/混合许可；OpenTTD 非战斗向；OpenFront AGPL-3.0/WebSocket 实时且无离线确定性单文件。结论：**本版不新增第二真实引擎**，沿用既有 Essence-Wars 原生开关（game_mode/policy）与自研 C++ 20 引擎数值 patch 路径；候选留后续法务/工程量评估，不虚报集成。

### 1.6 AutoBalance 性能 Profile + 优化

- `python/external_auto_balance.py`：`_PersistentPoolCache` 按渲染命令 tuple 复用存活池（修正为跨 Stage1→2→3 保留，仅终态 return 回收）；Stage-1 评估缓存 key=(train_seed, params, ref_cmd, target 指纹, policy 指纹, max_edit_cost)；统计逻辑/顺序/RNG/输出未改。
- `python/external_sim_bridge.py`：`SubprocessSimPool` 并行 worker spawn（4-worker 构造 1.487→0.391s，3.81×；索引顺序确定、失败关闭清理、≤1 原路径）；`simulate_batch` 改为按 worker 连续分块（chunk_size=ceil(n/k)），每 worker 一线程独占直调 `simulate_match`，结果按全局索引回填，绕开 `_idle` 队列与每 match Future；异常捕获后 join 其余块线程并原样重抛，不关闭池。单条 `simulate_match`/`num_workers<=1`/`len<=1` 路径不变。
- 基准方法：冻结 HEAD `9b93130` 的 `external_auto_balance.py`/`external_sim_bridge.py`/`pr_comment.py` 到 `build/perf_baseline/before_pkg/`（SHA-256 与 `git show HEAD` 一致），before 隔离子进程 `PYTHONPATH=before_pkg;python_dir`，harness 断言 `esb.__file__` 前缀；3 reps 中位数，workers=4，空闲机器（Python 3.13.16，Ryzen 9 8945HX）。
- **最终实测**（`benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md`）：

| 负载 | before 中位数 | after 中位数 | 加速比 | 逐位 diff |
|---|---:|---:|---:|---:|
| Mock Python stdio（1-D，ref ON） | 25.499 s | 10.446 s | **2.44×** | 0 |
| C++ 二进制（2-D，ref ON） | 15.878 s | 11.753 s | **1.35×** | 0 |
| 微池构造（4-worker，5 reps 中位） | mock 0.804 s / cpp 0.243 s | mock 0.279 s / cpp 0.063 s | **2.88× / 3.87×** | — |

- 逐位一致口径：仅排除 `elapsed_s`（顶层 + `final_gate_report`）与 after-only 非统计新字段（`absolute_health_gate_passed`/`relative_regression_gate_passed`/`gate_scope`/`gate_reasons_scope`/`thresholds` 含子键）；其余种子、WR、exploitability、entropy、OTK/loop、loss/delta、preservation、Pareto、gate reasons、CV、witness 全部精确相等。
- **达标判定与诚实边界**：Mock 端到端 **2.44× 落在 2–4× 目标区间**；C++ 计算密集型 **1.35× 未达 2×**，如实列为次要结果（per-match C++ 对局计算占主导，池 spawn/派发开销占比小）。归因：after 由 ① `external_auto_balance.py` 持久池/评估缓存 ② bridge 并行 spawn ③ bridge chunk 派发三部分叠加，②③ 不计入 ① 名下。残余瓶颈：父进程 RPC JSON 序列化/握手（bridge 只读未改协议）与 C++ 对局计算。

### 1.7 版本对齐与文档

- 全仓版本对齐 `6.0.0`：`CMakeLists.txt`、`pyproject.toml`、`action.yml`、`scripts/verify_release.ps1`、C++ `c_api`/`main`/`patch`/单测、Python 脚本（analyze_report/external_auto_balance/external_sim_bridge/pr_comment/project_config/replay_bundle/sim_protocol/verideck_cli/verideck_py/workbench/workbench_generator）、双语言 SDK、4 模板头注、基准脚本、Essence-Wars 适配器；`cache_format_version` 保持 `4.1.0`；历史基线/comparison 注释（`frozen HEAD v5.2.0`、`HEAD 9b93130 / tag v5.2.0`、`v5.1.0` 历史来源）保留。
- `scripts/verify_release.py` 新增 quick 步骤：`python-holdout-parity-tests`、`sdk-certification`（`_val_cert_json` 检查 compliant=true + verdict）、`node-template-certification`（有 node 时同 validator，无 node skip）、`autobalance-perf-parity`（`_val_contains("fail=0")`）；plan 名单已同步（quick skip-EW 34 / quick 37 / full 45）。
- canonical 报告在版本 bump 后重生成：`benchmarks/POWER_CALIBRATION_REPORT.md`、`benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`、`benchmarks/HISTORICAL_PATCH_REPLAY_REPORT.md`、`benchmarks/LIVE_COMBAT_DRILL_REPORT.md` 等（以全量 verify 实际输出为准，见 §3）。
- 文档：`README.md`（标题、能力矩阵 3 行、条目 23、快速开始 7.2/7.3、v6.0.0 里程碑）、`docs/HANDOVER.md`（状态、里程碑、命令、Changelog）、`docs/NEXT_STEPS.md`（本文件）、`docs/REPLAY_BUNDLE.md`、`docs/REPLAY_PROVENANCE.md`（新）、`docs/SDK_CERTIFICATION.md`（新）、`docs/CI.md`（新）、`docs/ESSENCE_WARS_INTEGRATION.md`、`docs/examples/sdk_certification_report.md`（新）、`docs/badges/verideck-sim-v1-compliant.svg`（新）。

## 2. 变更文件清单

- 统计/门禁/C++：`python/external_sim_bridge.py`、`python/test_cross_version_topup.py`、`python/test_holdout_parity.py`（新）、`benchmarks/run_power_calibration.py`、`benchmarks/POWER_CALIBRATION_REPORT.md`、`benchmarks/run_essence_wars_case_study.py`、`benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`、`cpp/src/patch.cpp`、`cpp/include/verideck/patch.hpp`、`cpp/tests/test_verideck.cpp`
- Replay：`python/replay_bundle.py`、`python/test_replay_bundle.py`、`docs/REPLAY_BUNDLE.md`、`docs/REPLAY_PROVENANCE.md`（新）、`docs/schemas/verideck.replay.v1.schema.json`
- CI/模板：`.github/workflows/verideck-ci.yml`、`scripts/ci_compile_templates.py`（新）、`docs/CI.md`（新）
- SDK 认证：`python/sim_protocol.py`、`python/test_sim_protocol_certification.py`（新）、`docs/SDK_CERTIFICATION.md`（新）、`docs/badges/verideck-sim-v1-compliant.svg`（新）、`docs/examples/sdk_certification_report.md`（新）
- 性能：`python/external_auto_balance.py`、`python/external_sim_bridge.py`、`benchmarks/run_auto_balance_speedup.py`（新）、`benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md`（新）、`python/test_auto_balance_perf_parity.py`（新）
- 发布/文档：`scripts/verify_release.py`、`docs/ESSENCE_WARS_INTEGRATION.md`、`README.md`、`docs/HANDOVER.md`、`docs/NEXT_STEPS.md`，以及 §1.7 列举的所有版本对齐文件

## 3. 本地全量验证证据

**全量 `python scripts/verify_release.py`（本地 Windows / Python 3.13.16 / Node 22 / CMake+CTest）**

`- **命令**：`python scripts/verify_release.py --log-dir build\release_verify_v60_full3`
- **时间**：2026-12-28（Wave 1 修复后最终全量复跑；`summary.json` 生成时间 11:50:02）
- **结果**：**RESULT: PASS（45/45 steps green，0 skipped，0 warned）**；`build\release_verify_v60_full3\summary.json`（完整日志同目录，`build\v60_full3.log`）。
- 前序记录：`full2` 亦为 45/45 PASS（Wave 1 之前）；`full1` 仅 `autobalance-perf-parity` 因版本串 `5.2.0` vs `6.0.0` 失败，修复 comparator 版本串豁免后全绿（豁免仅 `elapsed_s`、`version`、`bridge_version`、`verideck_version`，统计量/输出/场景数值逐位一致）。
- 关键步骤（摘自 full3 summary）：

| 步骤 | 状态 | 秒 |
|---|---|---|
| `utf8-validation` | PASS | 1.5 |
| `ctest-7-suites` | PASS | 69.3 |
| `cpp-unit-all-54` | PASS | 76.7 |
| `python-direction-e-topup-tests` | PASS | 1.1 |
| `python-holdout-parity-tests` | PASS | 39.7 |
| `sdk-certification` | PASS | 1.5 |
| `node-template-certification` | PASS | 1.4 |
| `autobalance-perf-parity` | PASS | 57.8 |
| `python-replay-bundle-tests` | PASS | 69.0 |
| `power-calibration-selftest` | PASS | 1.6 |
| `power-calibration-full` | PASS | 7.6 |
| `essence-wars-case-study-full` | PASS | 103.3 |
| `historical-replay-full` | PASS | 80.0 |
| `live-combat-drill` | PASS | 74.5 |
| `regression-bench-8-scenarios` | PASS | 69.3 |
| `gate-ablation-fpr-seeds5` | PASS | 54.5 |
| `locm-case-study` | PASS | 15.6 |

- 关键统计数字（与 `benchmarks/POWER_CALIBRATION_REPORT.md`、`benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md`、`benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md` 一致）：38 零效应臂/40,000 zero-effect reps，最大 Wilson 95% 上界 **3.7%**（α=0.01 参考线 4.1%）≤ 5% → 选择固化经验校准分支；主表 power ON/OFF δ=.20 **63.5/29.8**、δ=.24 **79.0/53.0**；C++/Python holdout parity PASS 且阈值边界翻转用例 PASS；`control_identical_rules_absolute_health` 报告：control FAIL=abs FAIL/rel PASS，mode_switch 全 PASS（+23.4pp），policy_swap FAIL/abs PASS/rel FAIL（85.4% vs 29.2%，z=8.11）；auto_balance 3 reps 中位 workers=4：mock 25.499→10.446 s（**2.44×**，diff=0），C++ 15.878→11.753 s（**1.35×**，diff=0，未达 2× 如实披露）。`

附加专项实测：

| 检查 | 结果 |
|---|---|
| `python python/check_utf8.py` | 139 files, 0 errors |
| `python python/test_replay_bundle.py` | 96 checks PASS（~56.6s） |
| `python python/test_sim_protocol_certification.py` | 52/52 PASS |
| `python python/sim_protocol.py --self-test` | v6.0.0 PASS（Py/C++/Node OK、templates 4/4、负向 4/4） |
| `python python/sim_protocol.py --check-templates` | ok=true |
| `python benchmarks/run_power_calibration.py --self-test` | 10/10 PASS；全量 ~6.85s |
| `python python/test_holdout_parity.py` | PASS（见全量 verify） |
| `python python/test_auto_balance_perf_parity.py` | `pass=3 skip=0 fail=0` |
| `python python/external_auto_balance.py --self-test --workers 4` | PASS（2D，15.37s；Loss -2.9137，Gate=PASS） |
| `python python/external_auto_balance.py --self-test-3d --workers 4` | PASS（3D，20.66s；Gate=PASS, Confirmed=PASS） |
| `ctest --test-dir build` | 7/7 PASS |
| `build/verideck_tests --suite all` | 54/54 PASS |
| `python -m compileall -q python benchmarks cpp` | exit 0 |
| `scripts/ci_compile_templates.py` 本地 | C#/Go/Rust 均 SKIP（本机无对应工具链；脚本静态与 SKIP 路径通过）；真实编译待 GitHub CI |

## 4. GitHub Actions CI 实跑与回填

### 首次实跑：真实暴露 2 类失败并修复（commit `2f5e95a`）

- 首跑 run（main `52291596147`、tag `52291608848`，均 **FAIL**）：
  - `release-verify` ubuntu + windows：`python-replay-bundle-tests` 失败（本地 96 checks，CI 94 passed / 2 failed）。根因：`verify-provenance` 的跳过用例假设运行环境无 `gh`，但 GitHub hosted runner 自带未认证的 `gh` CLI，CLI 走在线校验分支返回 exit 1（提示缺少 `GH_TOKEN`），而非预期的 exit 3 skipped。修复：`python/test_replay_bundle.py` 用空目录覆盖 `PATH`（并移除 `GH_TOKEN`）显式模拟 `gh` 缺失；本地复跑 **96 checks PASS**。这是测试环境假设缺陷，不是 provenance 实现缺陷。
  - `template-compile`：C#/Go/Rust 三语言**编译全部成功**（`compile_rc=0`），但 v6.0.0 新增的 doctor `robustness` 探针失败：Go/Rust 对未知 op 不返回错误帧（客户端 1.5s 超时）；C# 对畸形 JSON 未捕获 `JsonException`（进程异常退出 -6）；Go 畸形 JSON 错误帧未做 JSON 转义。修复：Go 增加 `default` 未知 op 错误帧 + `json.Marshal` 构造畸形 JSON 错误帧；Rust 对未知 op / 非法 JSON 均返回合法 `{"error":...}` 帧并保持循环；C# `try/catch JsonException` 输出 error 帧并继续响应；Node 模板原本已合规。
  - `provenance-attest` 首跑即 **SUCCESS**（OIDC 权限、`actions/attest-build-provenance@v4`、`gh attestation verify`、`verify-provenance` rc=0 全链路通过；artifact `provenance-attest-52291596147`）。
- 修复提交：`ed69185`（`fix(v6.0.0): CI first-run fixes for polyglot template robustness and provenance skip test`，4 文件 +36/−3）。

### 最终实跑记录（HEAD `ed69185`，annotated tag `v6.0.0` 指向该提交）

| Run ID / URL | 触发 | 结果 | Jobs（GitHub Actions 实测） |
|---|---|---|---|
| [52292874892](https://github.com/sdg-28/verideck/actions/runs/52292874892) | push `main` | **success** | quick ubuntu **success**（artifact `summary.json`：`result=PASS, passed=35, failed=0, skipped=0`，35 步含条件步骤 `cmake-configure`）；quick windows **success**；template-compile **success**；provenance-attest **success**；full skipped（按设计仅 schedule/dispatch） |
| [52293925872](https://github.com/sdg-28/verideck/actions/runs/52293925872) | push tag `v6.0.0` | **success** | quick ubuntu **success**；quick windows **success**；template-compile **success**；provenance-attest **success**；full skipped（按设计） |
| [52294040551](https://github.com/sdg-28/verideck/actions/runs/52294040551) | workflow_dispatch（`full=true`，`main`） | **success** | **Full release verification success**（`--skip-canonical`，artifact `release-verify-full-52294040551`：`result=PASS, passed=46, failed=0, skipped=0`，46 步含条件 `cmake-configure`；安装 `essence-wars==0.12.0` 并跑慢基准）；quick ubuntu/windows、template-compile、provenance-attest 亦全部 **success** |

- **模板真编译取证**（run 52292874892 的 `template-compile-Linux` artifact，`template_compile_summary.json`）：`result=PASS`，`elapsed_s=17.98`；C# `dotnet` SDK 编译 `compile_rc=0` + `doctor_passed=true`；Go `go1.26.12 linux/amd64` `compile_rc=0` + `doctor_passed=true`；Rust `rustc 1.101.0` `compile_rc=0` + `doctor_passed=true`；静态 `check-templates` PASS。
- **Provenance 在线验签取证**（run 52292874892 的 `provenance-attest-52292874892` artifact）：包含 `replay_bundle.attested.json`、`replay_bundle.json`、`replay_bundle.json.attestation.jsonl`、`report.json`；job 内 `gh attestation verify ... -R sdg-28/verideck` 与 `verify-provenance` 均通过。
- **历史失败 run 保留链接**：[52291596147](https://github.com/sdg-28/verideck/actions/runs/52291596147)（main `2f5e95a`）与 [52291608848](https://github.com/sdg-28/verideck/actions/runs/52291608848)（tag `2f5e95a` 首次指向，后经 `git tag -fa` 移到 `ed69185` 并强推 tag），如实记录首次失败与修复过程。
- **诚实边界**：full job 按 workflow 设计只在 `ubuntu-latest` 运行（双平台 quick 另由 ubuntu/windows matrix 覆盖）；本轮以 `workflow_dispatch full=true` 手动实跑验证同一 `if` 条件与全量执行图，未等待夜间 schedule 自然触发；`template-compile` 与 `provenance-attest` 仅 ubuntu 覆盖。

## 5. 独立对抗性审查（不得自审）

### Wave 1（独立对抗审查，只读、不得自审）

- 报告：`adversarial_review_v60_wave1.md`（217 行）。独立复跑（本机，全部 rc=0）：`check_utf8` 139 文件 0 错；`verify_release --self-test` 8/8；`replay_bundle` 95 checks（当时；加旧快照回归后 96）；SDK 认证 52 checks；topup 44 `[OK]` 断言；`test_holdout_parity` PASS；perf-parity `pass=3 skip=0 fail=0`；校准自测 10/10、全量复跑 38 零效应臂/40,000 reps、最大 Wilson 上界 3.7%、主表 63.5/29.8、79.0/53.0 与报告吻合；sim_protocol 自测 templates 4/4、负向 4/4；`--check-templates` ok=true；workflow YAML 4 jobs 解析通过、权限三件套正确。
- **Wave 1 结论：PASS WITH FIXES**（P0=0，P1=0；P2=2，P3=7）。核对通过项：11 阈值键在 bridge/replay/schema 三处默认值一致；门禁拆分为纯加法、`gate_passed` 合取保留；性能基线隔离（`git show HEAD` 冻结 + `PYTHONPATH` 隔离 + `__file__` 断言）与逐位一致口径无统计量漏排；版本常量全仓 6.0.0、`cache_format_version` 4.1.0、活动代码无 5.2.0/`v6.0-alpha` 残留；SemVer 三处破坏点已披露且可辩护。
- **Wave 1 问题处理**：
  - P2-1（NEXT_STEPS §3 占位）→ 已回填最终全量 45/45 PASS 结果（见 §3）。
  - P2-2（模板编译/attestation 仅静态）→ 保留为 §4/§7 诚实边界，以 GitHub 首跑为准回填。
  - P3-1（SDK 51 vs 52）→ HANDOVER 统一 52/52。
  - P3-2（topup 45 / 36+9 vs 实测）→ 按实际运行输出统一为 44 项 `[OK]` 断言。
  - P3-3（缺旧阈值快照 bundle 负向夹具）→ `test_replay_bundle.py` 新增 v5.2.0 默认 5 键阈值快照（缺 6 个 v6 必填字段）被 v6 validator 拒绝回归检查（96 checks；Wave 2 指出原夹具漏留 `max_exploit_increase`，已补齐为 v5.2 默认 5 键）。
  - P3-4（fast-OTK 绝对/相对 scope 标签混合）→ 统一保留在 absolute scope 但在 `gate_scope` 文案与 gate reason 中明确其为"绝对阈值 + >3pp 基线恶化守卫"组合条件（仅文案澄清，不改判定逻辑/数值）。
  - P3-5（CI.md §5 本机状态过时）→ 刷新为当前 45/45 全量本地验证与未验证项。
  - P3-6（actions 用 major tag 未钉 SHA）→ 维持官方 major tag（R1/R2 核实版本与 Node24），列为卫生项；不伪称 SHA 钉死。
  - P3-7（HANDOVER 目录树旧版本注释）→ 已更新为 v6.0.0 并补充新文档条目。

### Wave 2（修复后复审）

- 报告：`adversarial_review_v60_wave2.md`（154 行）。只读复审；独立复跑全部 rc=0：`check_utf8` 139 文件 0 错 / 自测 7/7；`verify_release --self-test` 8 cases；`--list` full 45 步；`replay_bundle` **96 checks**；SDK **52 checks**；topup **44 `[OK]`**；`test_holdout_parity` PASS；perf-parity `pass=3 skip=0 fail=0`；ps1 `-List -Quick` rc=0；full3 summary 45/45 PASS、0 skip/0 warned；EW 三场景 / 校准 / 性能数字与报告逐条一致。
- **Wave 2 结论：PASS WITH FIXES**（P0=0，P1=0；P2=1 为既定待 CI 首跑观察项 `template-compile`/`provenance-attest`，非代码缺陷；P3=5 文档/夹具卫生项）。放行判定：可 commit、可准备 annotated tag `v6.0.0`；P3 收口后打 tag；push 后必须观察首次 CI 的 `template-compile` 与 `provenance-attest` 全绿再对外宣告发布。
- **Wave 2 问题处理**：
  - P3-1（README L112/L122、HANDOVER 历史计数口径）→ README 条目 21/22 与 HANDOVER changelog 的旧计数均标注"v5.1.0/v5.2.0 交付口径；现行为 44 项 / 96 checks"。
  - P3-2（NEXT_STEPS Round 2 标题重复）→ 已删除重复标题行。
  - P3-3（CI.md L107 指向 full2）→ 更新为 `build/release_verify_v60_full3/summary.json`。
  - P3-4（legacy 夹具未逐字复刻 v5.2 默认 5 键）→ 已补 `max_exploit_increase`（5 键快照、缺 6 个必填字段；`test_replay_bundle.py` 复跑 96 checks PASS）。
  - P3-5（HANDOVER 文件注释旧版本）→ `replay_bundle.py`/`test_replay_bundle.py`/`check_utf8.py` 注释刷新为当前口径，历史起源保留在 Changelog。
  - **作者收口时额外发现并修复**：README.md 在早前重写中被批量把反引号替换为字面 `t`（反引号 1896→2），Wave 2 报告未识别此格式损坏（其引用的语义结论仍与源一致）。已从 HEAD 基线重建 README 并重放全部 v6.0.0 修改：反引号恢复（2072 个）、所有旧计数口径标注与 v6 条目保留，`check_utf8` 复跑 139 文件 0 错；随后交审查者做快速确认（见下方 Addendum）。

## 6. 只读信息核实（≥2 轮，来源附 URL/可信等级）

### Round 1 关键结论（详见原报告 `verification_v60_round1.md`）

- Actions 版本：checkout v7.0.1、setup-python v7.1.0、setup-node v7.2.0、upload-artifact v7.0.2、cache v6.1.0、setup-dotnet v6.1.0、setup-go v7.0.0/7.1.0、actions-rust-lang/setup-rust-toolchain v2.0.2、actions/attest-build-provenance v4.2.2（官方 Releases A 级 URL，如 `https://github.com/actions/checkout/releases/tag/v7.0.1` 等）；
- GitHub artifact attestations：公开仓库 Free 可用、OIDC keyless、权限 `id-token: write`/`contents: read`/`attestations: write`、`gh attestation verify --repo`、可离线 bundle（https://docs.github.com/en/actions/security-guides/using-artifact-attestations-to-establish-provenance-for-builds 、https://github.com/actions/attest 、https://cli.github.com/manual/gh_attestation_verify ）；
- 序贯方法文献：Lan-DeMets 1983、rpact、gsDesign、Mehta-Pocock 2011、Wilson、Brown-Cai-DasGupta（用于说明为何本轮固化经验校准而非实现序贯 α-spending）；
- `verideck.sim.v1` 无第三方 conformance 先例；
- 第二真实引擎 7 候选负结果（见 §1.5）；
- SemVer：若存在字段改名/默认门禁行为变化可主张 MAJOR，否则宜 MINOR；`cache_format_version` 保持 4.1.0；
- 未验证项：actions/attest Windows 支持、Mehta-Pocock 付费墙原文、Showdown patch hook 细节等。

### Round 2 结论（最终状态复核，详见 `verification_v60_round2.md`，235 行）

- **R1 事实复核仍成立**：CI pins 与官方 Releases 最新版本一致（setup-dotnet v6.1.0、setup-go v7.1.0、rust-toolchain v2.0.2、attest-build-provenance v4.2.2；A 级官方 Releases 页）；`gh attestation verify -R/--bundle`、权限三件套、Wilson 公式、非 α-spending 口径与实现/文档一致，无夸大。
- **Bridge/Replay/SDK/性能一致性**：11 键 `THRESHOLD_FIELDS` 在 bridge、replay_bundle 默认值与 replay schema required 三处一致；`gate_passed` 合取保留，四字段为加法；provenance 在 schema 中可选，模块 docstring、schema 描述、`REPLAY_PROVENANCE.md` 三处均明确"非内嵌签名、不声称 SLSA L2/L3"，退出码 0/3/1 与 `--require-provenance` 实现-文档一致；`verideck.sim.v1 compliant` 字段/退出码 0/1/2 与文档一致；性能 25.499/10.446≈2.44×、15.878/11.753≈1.35× 复算一致且口径未夸大。
- **问题分级**：P0 无。P1 三项均已在本文件与产物中处理：① canonical 报告表头/版本（已全量 verify 重生成，见 §3）② NEXT_STEPS 重写与核实回填（本文件）③ SemVer 论证链（本文件 §0 已显式声明公共 API 边界并列出三处破坏点，其中确认 v5.2 默认 5 键阈值快照 bundle 在新 schema 下校验不通过（缺 6 个 v6 必填字段））。P2：模板编译/attestation 仅 ubuntu 覆盖与首跑待确认（§4/§7 已披露）；性能报告 5.2.0 文案残留（已刷新）。P3：现行代码 `v6.0-alpha` 标签已刷新为 6.0.0（历史叙述保留）；HANDOVER 目录段与 CI 备注属卫生项；第二引擎候选证据表已归档于本文件 §6.1。
- **未验证项（R2 诚实清单，待本机/CI 实跑确认）**：96 checks / 52/52 / 44 项 topup 断言等测试计数与 PASS 状态、模板真编译、attestation 在线验签、全量 verify 与步骤数、C++/Python parity 边界数值——其中本地部分由 §3 实跑与 §4 CI 首跑结果补齐；本轮无法验证的以 CI 日志为准。

### 6.1 第二真实引擎候选证据表（时间盒核实归档，2026-12-28 读取）

| # | 候选 | 仓库 URL | License | 安装/调用 | 数值 patch | 接入代价 | 主要风险 / 结论 | 可信等级 |
|---|---|---|---|---|---|---|---|---|
| 1 | Pokémon Showdown | https://github.com/smogon/pokemon-showdown | MIT（代码） | Node/TS CLI 可被非 JS 调用 | 高（data/、mods） | 中（需自写 stdio 桥接） | Pokémon 名称/角色/数据 IP 属 Nintendo/Game Freak，MIT 不覆盖数据；对外发布须先法务评估 | A（仓库）+B（IP 提示） |
| 2 | OpenRA | https://github.com/OpenRA/OpenRA | GPL-3.0 | 无 pip/npm，源码构建 | 中（YAML traits/Lua） | 高（无 stdio，headless 改造大） | GPL copyleft；桌面 RTS 自动化成本高 | A |
| 3 | Battle for Wesnoth | https://github.com/wesnoth/wesnoth | GPL-2.0+ | vcpkg/SCons，无单文件 | 中（WML/Lua） | 高（无 stdio，构建重） | 美术/音乐混合许可；接入改造量大 | A |
| 4 | Freeciv | https://github.com/freeciv/freeciv | GPL-2.0 | autogen/meson，server 可无头 | 中（data/Lua） | 高（配置/构建复杂，周期长） | GPL；判定/战报映射量大 | A |
| 5 | 0 A.D. | https://github.com/0ad/0ad | 混合 GPL-2.0/LGPL-2.1/MIT | 源码构建；GitHub 镜像已归档迁 Gitea (https://gitea.wildfiregames.com) | 中（XML recipes） | 高（无 stdio） | 镜像非上游，多许可逐项核对 | A（镜像）+需核 Gitea 活跃度 |
| 6 | OpenTTD | https://github.com/OpenTTD/OpenTTD | GPL-2.0（含部分 3rdparty 混合） | CMake 源码构建 | 中（经济/车辆数值） | 高 | 非战斗向，与平衡验证目标不符 | A |
| 7 | OpenFront | https://github.com/openfrontio/OpenFrontIO | AGPL-3.0（另有资产许可） | Node 仓库，WebSocket 多人 | 中（TS 规则/数值） | 中高（需包 stdio） | AGPL 网络分发强 copyleft；实时领土 RTS 对局周期长 | A（仓库）+B（许可义务） |

**结论**：无一同时满足 pip/npm 单文件 + 现成 `verideck.sim.v1` 适配器 + 战斗/卡牌数值可 patch + 宽松许可；最接近为 Showdown（受 IP/法务阻塞）。本版不新增第二真实引擎，不虚报集成。

## 7. 诚实边界与遗留

1. **C++ 性能未达 2×**（1.35×，计算密集型）；mock 2.44× 达标。剩余瓶颈在父进程 RPC 序列化与 C++ 对局计算，未改 bridge 协议。
2. **第二真实引擎未落地**：7 候选均不满足硬条件；本版如实记录负结果，未虚报集成。
3. **CI 新配置（actions v7/v6、模板编译、attestation job、nightly 全量）**：本地无法完整替代 GitHub runner 实跑，真实结果见 §4；本地无 dotnet SDK/go/rustc/gh，模板编译与 attestation 本地只验证 SKIP/静态路径。
4. **C++ Replay 阈值限制**：C++ 报告不回写 `thresholds` 块；非默认阈值 replay 依赖原始 patch 派生临时 spec，原始 patch 缺失显式报错。
5. **序贯设计未实现**：校准结果为固化经验校准（Wilson 上界 ≤5%），非解析 α 控制；OBF/Pocock/Lan-DeMets alpha-spending 留 v6.x。
6. **Provenance**：GitHub OIDC attestation 仅证明 bundle 字节来自该仓库 workflow，不证明 verdict/引擎/补丁正确；本地无 `gh` 时 `verify-provenance` 返回 3（跳过），不是验证成功；不声称 SLSA 认证。
7. **doctor 收紧**：旧适配器若在未知 op/畸形 JSON 上挂起或崩溃，现判 non-compliant。
8. **已知设计差异**：Python 初始 holdout 32 if pop>=28 else 24，C++ 固定 24（parity 测试各自断言同一共享数组/判定逻辑，不强行等同初始对数值）。
9. **历史 5.2.0 残留**：仅保留在基线/历史说明（冻结基线、版本演进、测试历史来源注释），现行版本与现行场景名无旧名残留。

## 8. 复现命令

```powershell
# 全量本地验收（重生成 canonical 报告）
python scripts/verify_release.py
# 快速验收（CI 同图）
python scripts/verify_release.py --quick --skip-essence-wars
# 统计可信层
python benchmarks/run_power_calibration.py --self-test
python benchmarks/run_power_calibration.py
# C++/Python parity + 边界
python python/test_holdout_parity.py
python python/test_cross_version_topup.py
# Replay 阈值透传 + provenance
python python/test_replay_bundle.py
python python/replay_bundle.py verify-provenance bundle.json   # 无 gh -> 3
# SDK 认证
python python/sim_protocol.py --cmd "python sdk/python/verideck_sdk.py --demo" --report-out build/cert.md --badge-out build/badge.svg --json-report build/cert.json
python python/test_sim_protocol_certification.py
# 性能基准与逐位一致
python benchmarks/run_auto_balance_speedup.py --reps 3 --workloads mock,cpp --micro-pool-reps 5
python python/test_auto_balance_perf_parity.py
```