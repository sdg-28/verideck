# VeriDeck 接手记录与下一步方向（2026-12-28，v5.0.0）

## 0. 当前状态快照

| 项目 | 值 |
| :--- | :--- |
| 版本 | `v5.0.0`（路线图 v5.0 里程碑：首个非自研真实开源引擎接入案例；C++ 核心 / 协议 Schema / 既有 CLI·API 无破坏性变更） |
| Git | 分支 `main`；基线 `c44d789`（v4.2.0 交接文档提交，tag `v4.2.0` = `3d9e859`）；本文件随 v5.0.0 发布提交一同入库，annotated tag `v5.0.0`，工作区干净 |
| 远端 | **未配置 remote**；`.github/workflows/verideck-ci.yml` 未改动，仍**未在远端实际执行**（仅本地 Windows 全量验证） |
| 引擎依赖 | 新增运行时依赖：`essence-wars==0.12.0`（PyPI，MIT，cp313-win_amd64 wheel，2026-03-18 发版）；已安装于本机 Python 3.13.16 |
| 交接文档 | `docs/HANDOVER.md`（已同步 v5.0.0 状态行、里程碑表、§2 目录树、§3.1 命令与 2026-12-28 changelog 行）、`docs/ESSENCE_WARS_INTEGRATION.md`（新）、`README.md`、`docs/EXTERNAL_PROTOCOL.md` |

## 1. 本轮（v4.2.0 → v5.0.0）关键改动

1. **真实开源引擎选型（方向 C，只读核实 Agent 两轮检索 + 本机实测 + Round 3 交付物复核）**
   - 采用 **Essence-Wars 0.12.0**（MIT 按 PyPI/wheel 元数据；Rust 核心 + PyO3 绑定；12 个真实牌组 + 8 个 `*_test` 夹具；`game_mode` = `essence_duel`（默认）/ `attrition`；`reset(seed)` 确定性；内置 `greedy`/`random` bot）——牌组即构筑、可直接映射 `catalog`（`build_size=1`），无需适配层合成内容。
   - 未选：OpenSpiel（Apache-2.0、2.0.2、DeepMind 维护，但无牌组概念需适配层合成策略原型）、RoyaleSim（MIT，但为实时 tick 引擎、社区极小）、RLCard（仅 sdist 停在 2023-04、Py3.13 未验证、无可配置牌组）；排除 Fireplace/SabberStone（AGPLv3 + 无 .NET）、XMage（无 Java）、Edopro（AGPLv3 + GUI 耦合）、FreeKill（GPL-3.0 + Qt/Lua 联机框架）。
   - **上游可达性注记**：PyPI 元数据登记的 GitHub 仓库 `https://github.com/christianWissmann85/essence-wars` 在 2026-12-28 复核时返回 HTTP 404（LICENSE 原文不可抓取）；MIT 结论仅由 PyPI 与已装 wheel 元数据支撑，已在接入文档与报告如实披露。可复现性依赖 PyPI 的 `0.12.0` wheel。
2. **真实第三方引擎适配器 `examples/essence_wars_stdio_server.py`（新）**
   - `verideck.sim.v1` 常驻 JSON-Lines 服务；`catalog` = 12 个真实牌组（`*_test` 夹具排除，`build_size=1`，`allow_duplicates=false`，`max_copies=1`）。
   - `axes=[mean_turns, 野区胜率]` 为**适配器实测校正描述符**（内嵌 `CALIBRATION` 表；固定 12 种子 100..111 × 11 对手 × 2 座位 = 264 局/牌组，排除镜像局，`essence_duel + greedy` 口径；`--calibrate` 逐项复现并报告 `embedded_table_matches_fresh`）。
   - 开关：`--serve` / `--game-mode {essence_duel,attrition}` / `--policy {greedy,random}` / `--max-steps`（默认 2000，触顶 → `winner=-1, infinite_loop=true`）/ `--allow-other-version` / `--calibrate` / `--self-test`。
   - 护栏：pin `==0.12.0`（默认拒绝其他版本）、启动时校验 12 牌组齐全、匿名/畸形请求入参校验（未知 op、非法 id、非整数 seed、**负 seed 按 schema `minimum: 0` 拒绝**）返回 `{"error": ...}` 且服务存活、stdout 纯净 JSON。
   - `replay_log`（`record_replay=true`）：首行引擎版本/模式/bot/牌组/种子，逐回合 `T<turn> P<player> action=<idx>`，末行 `Result: ...`。
   - 诚实映射：`fast_otk = turns <= 5`（引擎无 OTK 概念，仅短局偶发，纯协议兼容字段）。
3. **可复现案例脚本 `benchmarks/run_essence_wars_case_study.py`（新）→ 正式报告 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`**
   - 固定种子：gate `CASE_STUDY_SEED=35101`；遥测 `500..507`；校正 `100..111`；`--workers 2`；完整跑约 124s，多次重跑统计数字逐位一致（已跑 3 次）。
   - 4 步：`verideck doctor` → 校正表复现（断言逐项相等）→ 三配置真实牌组 round-robin 遥测（`verideck.telemetry.v1` → `analyze_report.analyze_external_telemetry`，每配置 2112 局）→ 三场景真实门禁（两个独立 `SubprocessSimPool`，快照一致可复现）。
   - `--self-test`（约 22.5s）：mini 遥测 + doctor + tiny-budget control gate（`baseline == patched snapshot`），不写正式报告；正式报告仅在完整运行通过前置断言（doctor rc=0、校正逐项相等）后写入。
4. **接入文档 `docs/ESSENCE_WARS_INTEGRATION.md`（新）**：选型对比与来源 URL/可信等级（A 官方一手 / B 论文 / C 社区）、已核实引擎事实（含 `observe()` 运行时 356 维 / `action_mask()` 542 维，注明安装包 `_core.pyi` 桩滞后仍写旧值 328/422）、协议字段映射表、校正表、安装运行、实测结论、8 条诚实边界、下个真实引擎接入清单。
5. **文档与版本同步**
   - `README.md`：标题 v5.0.0；Scope 表新增 Essence-Wars 行；能力矩阵新增真实第三方引擎条目；诚实边界第 3 条改写（含引擎无补丁 API、仅原生开关、axes 为适配器校正、12 构筑、门禁假阴性等边界）；changelog 条目 20；快速开始 §7.1；版本里程碑 v5.0.0。
   - `docs/EXTERNAL_PROTOCOL.md`：末尾追加 v5.0.0 Essence-Wars 参考实现指针段。
   - `docs/HANDOVER.md`：顶部版本状态整段替换为 v5.0.0；里程碑表补 v4.2.0 与 v5.0.0 行；§2 目录树更新（CMake/README/CI 版本注释刷新，新增 Essence-Wars 适配器/案例脚本/接入文档/NEXT_STEPS）；§3.1 新增 Essence-Wars 3 条命令并修正 "52 组" → "53 组" 旧文案；§4 changelog 顶部新增 2026-12-28 v5.0.0 行。
   - 全仓版本对齐 `5.0.0`：25 个版本 bump 文件（`CMakeLists.txt`、`pyproject.toml`、`action.yml`、C++ `c_api`/`main`/`patch`/单测、Python 脚本、双语言 SDK、4 个多语言模板头注、历史回放/实战演练脚本）+ 4 份文档（`README.md`、`docs/HANDOVER.md`、`docs/NEXT_STEPS.md`、`docs/EXTERNAL_PROTOCOL.md`）+ 2 份重生成报告（`HISTORICAL_PATCH_REPLAY_REPORT.md`、`LIVE_COMBAT_DRILL_REPORT.md`）+ 4 个新增文件（`examples/essence_wars_stdio_server.py`、`benchmarks/run_essence_wars_case_study.py`、`benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`、`docs/ESSENCE_WARS_INTEGRATION.md`），合计 31 改 + 4 新增；`patch.cpp` 的 `cache_format_version` **保持 4.1.0**（序列化格式未变），`engine_version=5.0.0`；历史文本中的 `4.2.0`（README 历史条目 / changelog 行 / SDK 升级注记）有意保留。
   - 重生成 canonical 报告为 v5.0.0：`benchmarks/HISTORICAL_PATCH_REPLAY_REPORT.md`、`benchmarks/LIVE_COMBAT_DRILL_REPORT.md`、`benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`。
6. **Wave 1 对抗审查与 Round 3 核实后的返工修复**
   - （P1-1）重写本 `docs/NEXT_STEPS.md` 为 v5.0.0 交接（消除 `HANDOVER.md` 称"已同步"而文件仍为 v4.2.0 的矛盾）。
   - （P2-1）吞吐表述修正：README / 接入文档由"110–145 m/s"改为"约 96–145 m/s（doctor 单子进程 40 局吞吐探针，随机器负载浮动；三次独立复测 108.6 / 106.5 / 96.2 m/s）"。
   - （P2-2）适配器 `play_match` 拒绝负 seed（`ValueError`，schema `minimum: 0`）；`--self-test` 新增第 2b 项断言。
   - （P3 抽修）UNDERPOWERED 计数 3→4；`Requires-Python >=3.10` 说明修正；案例报告 doctor 命令行去掉本机解释器绝对路径（`cmd_display`）；`observe()/action_mask()` 维度改 356/542；适配器 docstring 去掉 "fast_otk effectively always False" 的错误表述并补上游仓库 404 注记；案例脚本/报告如实标注仓库 404。

## 2. 实机验证结果（Windows / PowerShell / Python 3.13.16 / Node v22.23.2 / CLion CMake+Ninja）

| 验证项 | 结果 |
| :--- | :--- |
| CMake Release 配置 + 重编 | rc=0（configure 0.2s；`ninja: no work to do`，产物已是 5.0.0 最新构建） |
| CTest（7 子系统 / 53 组单测） | **7/7 通过**，43.63s |
| `python sdk\python\verideck_sdk.py --self-test` | PASS（v5.0.0，`validation_neg=9/9`，warnings=0，throughput 2,229.2 m/s，stdout_isolation=OK） |
| `node sdk\node\verideck_sdk.mjs --self-test` | PASS（v5.0.0，`validation_neg=4/4`，protocol=OK，1,748 m/s，stdout_isolation=OK） |
| `python python\verideck_cli.py version` | `VeriDeck v5.0.0 \| verideck_cli=OK \| cpp_arena=OK` |
| `verideck_cli.py doctor`（Python SDK `--demo` / Node SDK `--demo`） | 6/6 PASS（2,397.8 m/s / 1,733.4 m/s） |
| `verideck_cli.py doctor`（Essence-Wars `--serve`） | **6/6 PASS**（2.08s；catalog=12 build_size=1；replay_witness events=87；112.5 m/s） |
| `python python\workbench.py --cli .\build\verideck_cli.exe --self-test` | PASS（v5.0.0；rulesets=13；path_guard=OK；js_syntax=OK；export_static=45371B；live_verify=PASS；external_pool_2w=OK gate_passed=True） |
| `python python\workbench_generator.py --self-test --out build\wb_selftest.html` | PASS（v5.0.0；30,703 bytes；20 cards；js_syntax=OK） |
| `python python\verideck_py.py --self-test --rules rules\core_duel.card` | PASS（v5.0.0；cards=20；winner=P1 in 14 turns；subtree_hits=31/64） |
| `python python\table_patch_mapper.py --self-test` | PASS（20 cards / 8 rules + 单行 DSL + round-trip） |
| `python python\pr_comment.py --self-test` | PASS（v5.0.0；rendered=2917 chars；twin_flip=OK；md_escape=OK） |
| `python python\sim_protocol.py --self-test` | PASS（v5.0.0；Py=OK / C++=OK 2528.1 m/s / Node=OK；neg_tests=4/4） |
| `python python\project_config.py --self-test` | PASS（v5.0.0；neg_schema_tests=6/6；scaffold=OK；doctor=PASS；example_gate=PASS） |
| `python examples\mock_stdio_combat_server.py --self-test --out-json build\ci_stdio_gate.json` | PASS（植入漏洞 FAIL 100.0% vs 75.0% base, +25.0% causal, z=3.71） |
| `python examples\locm_stdio_server.py --self-test --out-json build\ci_locm_case_study.json` | PASS（Planted Gate=FAIL 83.3% vs 35.4% base, z=4.92） |
| `python examples\custom_autobattler_adapter.py --out-json build\ci_autobattler_gate.json` | PASS（clean gate_passed=True；planted gate_passed=False CV Meta Break 100.0% vs 81.2% base, z=3.71） |
| `python examples\essence_wars_stdio_server.py --self-test` | **PASS**（7 项 `[OK]`：确定性/种子敏感性/负 seed 拒绝/换座/info 契约/模式开关差异/校准单点精确复现；版本护栏另计，不计入 `[OK]` 组；约 3s） |
| `python benchmarks\run_historical_patch_replay.py --self-test` | PASS（v5.0.0；12/12 doctor；report_guard=5/5） |
| `python benchmarks\run_historical_patch_replay.py --workers 2`（全量） | rc=0，140.85s：Part 1 Recall **5/5**、FPR **0/1**、见证 5/5；Part 2 H1 `hp_gain_per_dr 1.0→0.1991`（Loss 2.4485→0.2692，Pres 0.705，Gate=PASS）、H4 `death_spawns 3.0→0.0`（Loss 1.4575→0.1710，Pres 0.450，Gate=PASS）；canonical 报告已重写为 v5.0.0 |
| `python benchmarks\run_live_combat_drill.py --workers 2` | **3/3 DRILLS PASSED**，96.05s；报告已重写为 v5.0.0 |
| `python benchmarks\run_essence_wars_case_study.py --self-test` | PASS，22.5s（mini 遥测 528 局；doctor PASS 2.76s；tiny-budget control gate 6.8s baseline==patched snapshot） |
| `python benchmarks\run_essence_wars_case_study.py --workers 2`（全量） | rc=0，124.4s：doctor 6/6 PASS（120.6 m/s）；`calibration exact reproduction: True`；遥测三配置见下；门禁三场景见下；canonical 报告已重写 |
| 文档中 CLI gate 示例命令（`verideck_cli.py gate --base-cmd "... --game-mode essence_duel --policy greedy" --patched-cmd "... --game-mode attrition --policy greedy" --label ess_wars_duel_to_attrition --workers 2 --out-json build\ess_wars_gate.json --out-pr-md build\ess_wars_pr.md`） | rc=0，**PASS**：`loss_delta=-0.0476`；`cross_ver=54.2% vs 45.8% (+8.3%, z=2.14)`；28.34s（独立 CLI 路径，与案例脚本门禁种子/配置不同，作为命令可用性证据记录） |
| `python -m compileall -q python sdk benchmarks examples` | rc=0 |
| `node --check sdk\node\verideck_sdk.mjs` | rc=0 |

**Essence-Wars 全量案例实测数字（2026-12-28，固定种子，三次独立运行完全一致）**

- 遥测（每配置 12×11 ordered 非镜像牌组对 × 2 座位 × 8 种子 = **2112 局**）：

| 配置 | P0 WR | Home-Adv γ（镜像 P0 WR） | Meta Entropy | 平均回合 | 野区胜率极差 | 平局 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `essence_duel` + `greedy` | 59.4% [57.3%..61.5%] | 1.61x (61.7%) | 0.440 | 16.4 | **55.7 pp**（`deathmaster_assassin` 77.8% ↔ `artificer_tokens` 22.2%；3 OVERPOWERED / 4 UNDERPOWERED） | 0.0% |
| `attrition` + `greedy` | 58.1% [56.0%..60.2%] | 1.54x (60.6%) | 0.418 | 18.0 | **56.2 pp**（`sovereign_lifesteal` 77.8% ↔ `artificer_tokens` 21.6%） | 0.0% |
| `essence_duel` + `random` | 60.9% [58.8%..62.9%] | 1.93x (65.8%) | 0.426 | 16.2 | **61.9 pp**（`plague_volatile` 74.4% ↔ `artificer_tokens` 12.5%） | 0.0% |

- 真实门禁三场景（`run_external_patch_gate`，两独立子进程池，`gate seed=35101`）：

| 场景 | 结果 | cross_ver（patched BR vs base meta） | 说明与见证 |
| :--- | :--- | :--- | :--- |
| `control_same_rules`（duel+greedy vs duel+greedy） | **FAIL** `Red-Team detected UNCOUNTERED_THREAT after PSRO expansion` | 75.0% vs 75.0%（+0.0%, z=0.00, CI low 61.8%） | 两池快照逐字相等（`baseline == patched`）；exploit 34.4%→34.4%；见证 `red_team_psro` seed=5596029660178280275 P0=`archon_burst` P1=`sovereign_lifesteal` patched=0/17T |
| `mode_switch_duel_attrition`（duel→attrition，引擎原生规则开关） | **PASS**（reasons=[]）——**记为 v4.x 门禁真实假阴性发现** | 62.5% vs 29.2%（+33.3%, z=5.13, CI low **47.8%**） | exploit 12.5%→0.0%（patched `ABSORBED_BY_META`）；未触发 `Cross-Version Meta Break` 因真实条件为 `ci_low > 0.54 && exploit > 0.12 && delta > 0.08 && z >= 2.0`（`python/external_sim_bridge.py:1090` 与 `cpp/src/patch.cpp:852-856` 一致），24 对 Hold-out 的 `ci_low=47.8%` 未达 0.54；同时遥测显示 attrition 并不更平衡；同种子双生见证 seed=1652194364861511114 br=`plague_volatile` vs meta=`deathmaster_assassin` base=1/31T → patched=0/31T，`causal_flip=True` |
| `policy_swap_greedy_random`（greedy→random，引擎内置 bot 开关） | **FAIL** `Cross-Version Meta Break detected: patched build dominates baseline meta (85.4% WR vs 29.2% base, +56.2% causal, z=8.11, 95% CI low 71.6%, exploit +35.4%)` | 85.4% vs 29.2%（+56.2%, z=8.11, CI low 71.6%） | 同种子双生见证 seed=1652194364861511114 P0=`plague_volatile` P1=`deathmaster_assassin` base=1/31T → patched=0/31T，`causal_flip=True` |

- `fast_otk`（`turns <= 5`）在 6336 局中命中 32 局（duel-greedy 8 / attrition-greedy 8 / duel-random 16），观测时长 5–31 回合；仅协议兼容字段。
- 本轮**未修改任何门禁逻辑**（假阴性发现列为 v6.0 候选，见 §5）。

## 3. 对抗审查与信息核实结论

- **对抗性审查 Agent（独立上下文，只读，Wave 1：`s_000qXzjNpvx`，报告 `...\s_000qXzjNpvx\adversarial_review_v5_wave1.md`）**
  - 结论：**FAIL（条件性）**——P0=0，P1=1，P2=2，P3=8。
  - P1-1：`docs/HANDOVER.md` 声称 `NEXT_STEPS.md` 已同步，但该文件仍为 v4.2.0（**已在 §1 第 6 条返工重写**）。
  - P2-1：吞吐下限高估（实际复测 108.6 / 106.5 / 96.2 m/s < 110；**已改文档**）；P2-2：负 seed 未校验（`-7` 直达引擎触发 OverflowError；**已在适配器预校验并加自测**）。
  - P3 抽修：UNDERPOWERED 计数 3→4、`Requires-Python`、案例报告绝对解释器路径、`observe/action_mask` 维度 356/542、上游仓库 404 注记、适配器 docstring 的 `fast_otk` 表述。保留未改：`seed_str` 未在适配器特殊处理（仅 `seed` 路径，schema 要求 `seed` 必填）、校准自测仅单点复核（全量由 `--calibrate` 与全量案例覆盖）、案例报告无独立 report_guard（无部分运行模式；`--self-test` 不写正式报告）、自测未单独断言 random 策略确定性（全量遥测中 random 配置重跑一致）。
  - 独立复验：适配器 `--self-test` PASS 3.14s；doctor 6/6 PASS；案例 `--self-test` PASS 24.3s；全量案例 138.4s 与报告统计逐位一致；三配置遥测/三场景门禁/校准表 12/12/`fast_otk 32/6336` 数字**全部证实**；门禁条件逐字核对一致；25 个 bump 文件 diff 无逻辑误伤、`cache_format_version` 保留 4.1.0、CTest 7/7 PASS；引擎 0.12.0 / MIT（wheel 内 LICENSE 原文）/ 12+8 牌组 / 无补丁 API；state 356、mask 542。受限未核：PyPI JSON 直连被拦（日期经检索快照复核）、其他候选未逐项复核、未在其他 OS/Python 版本验证。
  - **Wave 2（返工后复审，`adversarial_review_v5_wave2_delta.md`）：PASS**——P0=0，P1=0，P2=0，P3=3（均文档 nit，不阻塞封版）；P1-1 / P2-1 / P2-2 与抽修 P3 全部闭环；剩余 P3（`seed_str`、校准单点、无 report_guard、random 确定性未单独断言）接受遗留并已记入 §4。Wave 2 新发现两处文档 nit（接入文档吞吐旧值 127.9→120.6、本节自测条目数 8→7）已在提交前修正；结论为"Wave 2 复审通过（PASS），可进入 commit + tag v5.0.0"。复审独立复跑：适配器 `--self-test` 2.82s 退出码 0（含负 seed 拒绝行，7 组 OK）、doctor 6/6 PASS 1.85s 131.4 m/s、原始协议探针 11 类非法请求全部结构化错误帧 + `quit` rc=0 + stderr 空；代码侧 diff 除版本号外无逻辑改动；残留 grep 无 `110–145`/`328`/`422`/沙箱路径/内部哈希。
- **信息搜集与核实 Agent（独立上下文，只读；Round 1/2 选型 `s_000qXzj6Qxt` 报告 `engine_research.md` 36.3KB/366 行；Round 3 交付物审计 `v5_deliverables_audit.md` 23KB/242 行）**
  - Round 1/2：两轮检索结论——OpenSpiel 首选、Essence-Wars 备选 1、RoyaleSim 备选 2；RLCard 仅对照；其余排除；核实来源含官方仓库/LICENSE/PyPI/arXiv（`https://github.com/google-deepmind/open_spiel`、`https://github.com/google-deepmind/open_spiel/blob/master/LICENSE`、`https://pypi.org/project/open_spiel/`、`https://arxiv.org/abs/1908.09453`（B）、`https://pypi.org/project/rlcard/`、`https://arxiv.org/abs/1910.04376`（B）、`https://github.com/RoyaleGym/RoyaleSim/blob/main/LICENSE`、`https://pypi.org/project/royalesim/`、`https://github.com/HearthSim/Fireplace`、`https://github.com/HearthSim/SabberStone`、`https://hearthsim.info/simulators/`、`https://github.com/magefree/mage`、`https://github.com/edo9300/edopro`、`https://github.com/Qsgs-Fans/FreeKill`、`https://pypi.org/project/essence-wars/`（A））。
  - Round 3 交付物逐条审计：**总评"事实准确性：通过（带两处封版前修正项）"**。
    - 明确不符 2 项（均已修）：① `observe() 328 / action_mask() 422` 为安装包 `_core.pyi` 滞后桩值，运行时实测 **356 / 542**（`STATE_TENSOR_SIZE=356` / `ACTION_SPACE_SIZE=542`）；② `NEXT_STEPS.md` 未更新（已重写）。
    - 查不到/不可达 2 项：① Essence-Wars GitHub 仓库与 LICENSE 当前 404（MIT 结论仅 PyPI 元数据支撑；已如实写入文档/报告/适配器）；② NuGet `SabberStoneCore` 包页 404（不影响排除理由；未在文档中引用该 URL）。
    - 已核对相符：0.12.0（2026-03-18 09:33:54）、MIT、cp313-win_amd64 wheel、12 真实牌组 + 8 `*_test` 清单逐名一致、`game_mode` 仅 `essence_duel`/`attrition`、`reset(seed)` 确定性、无编辑/补丁 hook、四个 bot 签名齐全、校准口径 264 局/牌组；三场景门禁 JSON 与报告逐项一致；门禁阈值源码 `external_sim_bridge.py:1090` 与 `cpp/src/patch.cpp:852-856` 一致且与文档表述一致；`cache_format_version` 仍 4.1.0、无隐藏破坏性变更、5.0.0 为路线图里程碑号且文档透明披露兼容口径；选型/排除理由与 Round 1 一致，未见把"未确认"写成"已验证"。
    - 未独立复算：6336 局遥测极值、fast_otk 32/6336、doctor 吞吐（与脚本常量及内部算术自洽）。
    - 风险提示：Essence-Wars 为单维护者 Beta 项目且仓库当前不可达，案例可复现性依赖已装 0.12.0 wheel / PyPI 发布物。

## 4. 遗留事项（均非阻塞）

- **方向 A 未做**：`examples/sdk_templates/node_stdio_server.mjs` 模板仍未复用 turnkey SDK 的 `MatchResult` 校验（pre-existing P3）；4 个多语言模板（C#/Go/Rust/Node）不在 CI 编译/协议门禁内（本机无 `dotnet`/`go`/`rustc`——注意 v4.2.0 NEXT_STEPS 曾误写"本机有 dotnet"，本轮核实 Agent 确认无 .NET SDK，已更正）。
- **方向 B 未做**：`scripts/verify_release.ps1` 一键发布验证脚本未建立；仓库无 remote，`verideck-ci.yml` 仍未在远端双平台实际执行。
- **方向 D 未做**：`--report-out` 不支持 `~` 展开；fallback 路径符号链接未额外防御（低风险）；H4 为说明性合成代理（已在 `patch_manifest.json` 的 `provenance` 标注）。
- **本案例边界**：essence-wars 公开 API 无卡牌/牌组编辑与数值补丁 hook → 只覆盖"真实引擎内容 + 引擎原生开关"，不含真实数值补丁回放；上游 GitHub 仓库当前 404；`axes` 为适配器实测校正描述符；`build_size=1` 的 12 构筑对 QD/PSRO 搜索几乎退化；`fast_otk` 无引擎语义；仅 Windows x64 / Python 3.13.16 实测；适配器不特殊处理 `seed_str` 替代字段；`--policy random` 确定性由全量遥测重跑一致间接证明而非 self-test 单独断言；案例报告无独立 report_guard（无部分运行写入路径）。
- **v6.0 候选（门禁发现，未在本轮修改）**：`mode_switch_duel_attrition` 出现 **v4.x 假阴性**——因果反事实 +33.3 pp（z=5.13）却因 24 对 Hold-out 的 `ci_low=47.8%` 未过 0.54 阈值而放行；候选方向：Hold-out 对数自适应/功效感知（例如按效应量与 95% CI 宽度增补对数，或在 `ci_low` 接近 0.54 时触发追加评估），并注意其与误报率权衡；改动需同步 C++ `patch.cpp` 与 Python `external_sim_bridge.py` 两处阈值与既有 4 组门禁行为断言。

## 5. 下一步方向（按优先级）

### 方向 C（已完成，v5.0.0）：真实开源引擎接入案例，回应"真实商业泛化边界"
- 已交付：`docs/ESSENCE_WARS_INTEGRATION.md`、`examples/essence_wars_stdio_server.py`、`benchmarks/run_essence_wars_case_study.py`、`benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`、README 诚实边界第 3 条更新与全仓 `5.0.0`。
- 下一步延伸（可选）：按接入文档 §8 清单接入**第二个**真实引擎（如 OpenSpiel 的 `gin_rummy`/`cribbage` 或 RoyaleSim），验证同一套接入流程的可复用性；或寻找带卡牌/牌组编辑（或可加载自定义卡牌数据）的开源引擎，才能覆盖"真实引擎数值补丁回放"。

### 方向 E（建议优先，v5.1 / v6.0 候选）：修复跨版本小样本 Hold-out 假阴性
- 现状：`mode_switch_duel_attrition` 真实因果增量 +33.3 pp 但 24 对 Hold-out `ci_low=47.8% < 0.54` 被判 PASS；根因是固定 24 对在 12 构筑/高方差二值结果下 CI 下界方差大。
- 做法：C++ `patch.cpp` 与 Python `external_sim_bridge.py` 双处同步（`Cross-Version Meta Break` 合取条件 `ci_low > 0.54 && exploit > 0.12 && delta > 0.08 && z >= 2.0`）；研究功效感知增补对数（`ci_low` 接近阈值时追加 Hold-out 对）或改用与 `z` 一致的合并判据；保持 `evaluate_snapshot_gates` 4 组断言与 `run_essence_wars_case_study.py` 三场景回归。
- 验收：`mode_switch_duel_attrition` 被正确判 FAIL（`Cross-Version Meta Break`），且既有 8 场景回归基准 Recall/FPR 与 `custom_autobattler`/LoCM 案例不退化。

### 方向 A（v5.1 建议）：把"多语言支持"从文档承诺变成可执行证据
- 现状：README 宣称 6 语言接入（Python / Node / C++20 / C# / Go / Rust），但只有 Python、Node SDK 有 `--self-test` 且被 CI 门禁；4 个模板无人自动验证，Node 模板缺字段校验（遗留 P3）。
- 做法：`node_stdio_server.mjs` 复用 SDK 校验（需在 `sdk/node/verideck_sdk.mjs` 导出 `validateMatchResult` 并相对导入）；补一条"模板 ↔ `verideck.sim.v1.schema.json` 字段对齐"的自动断言；本机无 `dotnet`/`go`/`rustc`，C#/Go/Rust 至少做静态字段一致性检查。
- 验收：每个模板有可复现 smoke 命令与输出；CI 新增对应步骤；`docs/SDK_QUICKSTART.md` 同步。

### 方向 B（与 A 并行/紧随）：首次远端跨平台 CI + 本地一键发布验证
- 现状：`verideck-ci.yml` 从未在 ubuntu-latest / windows-latest 实跑；本地验证靠逐条手敲命令。
- 做法：建远端仓库推送 `main` 与 tag，跑通双平台 CI 并修掉 Linux 侧差异；新增 `scripts/verify_release.ps1`（或等价入口）串起本轮全部自测与 Essence-Wars 命令（含 `python -m pip install essence-wars==0.12.0` 前置说明）作为发布前一键回归。
- 验收：双平台 CI 绿；一键脚本一条命令全绿且纳入 HANDOVER §3.1。

### 方向 D（顺手清理）
- `--report-out` 支持 `~` 展开与符号链接防御；适配器补 `seed_str` 支持与 random 策略确定性 self-test 断言；案例脚本补 canonical 报告写入 guard（仅完整运行可写）；H4 标注复核。