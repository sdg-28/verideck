# VeriDeck v6.2.0 — Automated Balance Regression Testing for Competitive Games

![CI](https://github.com/sdg-28/verideck/actions/workflows/verideck-ci.yml/badge.svg?branch=main)
![Release](https://img.shields.io/github/v/release/sdg-28/verideck)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)

**面向对抗类游戏的自动化平衡回归测试基础设施（C++20 + Python）：在 CI 阶段通过多样化策略搜索（MAP-Elites）与红队反制（Best-Response PSRO）主动发现失衡组合、录制可复现反例见证并阻止失衡补丁合并。**

```text
卡牌/规则修改 (patch.json / .card DSL)
  -> 零分配 C++20 引擎 & 战术 IS-MCTS (带规则内容指纹校验的 CRN 基线缓存)
  -> 2D MAP-Elites + 红队 Best-Response PSRO (有限预算经验可利用度 + 可复现反例见证)
  -> 逐卡配对显著性门控 + Home-Advantage BT-MM / 座位均衡 EB / α-Rank / BH-FDR
  -> CI 平衡回归门禁 (exit 0 PASS / exit 2 FAIL) + 离线 Diff/Witness HTML 报告 + 独立复测自动调平
```

### 实际支持范围（Scope & Capability Matrix）

| 游戏/数据形态 | 支持深度 | 说明 |
| :--- | :--- | :--- |
| **自定义 `.card` DSL 卡牌游戏** | **核心全链路支持** | 零分配状态机、MAP-Elites、红队 PSRO、可复现见证回放、`--verify-patch` CI 门禁与自动调平 |
| **9 款风格化卡牌原型** (`rules/experiments/`) | **实验原型** | 炉石/MTG/影之诗/LoR/百闻牌/七圣召唤/游戏王极速/宝可梦/光环快攻等机制子集原型，非商业游戏完整模拟器 |
| **任意外部战斗模拟器** (`python/external_sim_bridge.py`) | **零 DSL 桥接 + 自动调平** | 支持 Python `ExternalGameAdapter`、跨语言 `SubprocessSimAdapter` / 多进程持久池 **`SubprocessSimPool`**（零胶水 CLI `exit 0/2` + `1w == Nw` 含双生见证比特级一致）、**双生反事实见证回放**、GitHub PR 审计报告 (`pr_comment.py`) 与通用连续/离散多目标自动调平 (`external_auto_balance.py`) |
| **五子棋 / 连珠** (`--engine gomoku`) | **原生引擎适配** | 基于 `TwoPlayerGame` / `HasRolloutPolicy` 概念，支持 Renju/Swap1/Pro 与规则参数扫描 |
| **外部 PvP / MOBA / LoCM 遥测** | **统计审计接入** | 通过 `verideck.telemetry.v1` / CSV 导入，提供 BT-MM、座位均衡 EB、$\alpha$-Rank、BH-FDR 与离线 SVG 报告 |
| **真实开源卡牌对战引擎 Essence-Wars 0.12.0** (v5.0.0) | **首个第三方真实引擎接入** | `examples/essence_wars_stdio_server.py` 以零核心改动接入 `verideck.sim.v1`（12 个真实牌组为 catalog，`build_size=1`）；`verideck doctor` 6/6 PASS、真实牌组遥测审计与真实规则/策略门禁实测见 `docs/ESSENCE_WARS_INTEGRATION.md` 与 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`（诚实地界见下） |
| **Sequential Power-Aware Cross-Version Top-up** (v5.1.0) | **门禁统计功效修复** | `Cross-Version Meta Break` 初始 Hold-out（C++ 固定 24 对；Python 24 对，`pop_size>=28` 时 32 对）若 `ci_low∈[0.42,0.54]` 且因果/可利用度条件已满足，则追加独立种子批次至 96 对后池化重算并重新判定（单冠军、一次性、不放松 `0.54` 阈值、不二次追加；C++/Python 同步，阈值可配置）；非严格 group-sequential 矫正，详见条目 21 与诚实边界 |
| **可重放交付层 `verideck.replay.v1`** (v5.2.0 / v6.0.0) | **可信交付 / 可重放审计** | 一道门禁的每次调用可由自描述 Replay Bundle 重建：种子、解析后预算（含 named tier/adaptive）、**完整 11 字段阈值快照与重放自动透传**、base/patched 引擎命令、确定性见证与期望判定；`python python/replay_bundle.py validate|replay` 一键重放并逐字段比对（容差 `1e-9`，exit 0 一致 / 2 不一致 / 1 错误）；`external_sim_bridge.py --replay-bundle-out` 在门禁运行时直接产出并挂接 HTML `06 / Replay Bundle` 区块；可选 out-of-band GitHub OIDC provenance（`provenance-attach`/`verify-provenance` 0/3/1，`replay --require-provenance`）；**诚实边界**：内容摘要防意外漂移；attestation 仅证明 bundle 字节来自该仓库 workflow，不内嵌签名，不证明门禁逻辑/引擎/补丁无误；跨平台/跨版本浮点漂移可致合法不一致（详见 `docs/REPLAY_BUNDLE.md`、`docs/REPLAY_PROVENANCE.md`） |
| **跨平台发布回归 + Replay 重放链** (v5.2.0 / v6.0.0) | **一键验收 / CI 可复现** | `scripts/verify_release.py`（`--quick` 39 步含 Essence-Wars 3 步；`--skip-essence-wars` 36 步；全量 47 步；`--list`/`--log-dir`；`summary.json` `verideck.release_verify.v1`）+ `verify_release.ps1` 薄封装 + `python/check_utf8.py`；`python/test_replay_bundle.py` **108 checks**（阈值全透传/非默认阈值 e2e + provenance + external mock 生成→validate→replay CONSISTENT + C++ live replay PASS）；GitHub Actions 4 jobs（ubuntu+windows quick、nightly/手动全量、C#/Go/Rust 模板真编译、provenance attestation），详见 `docs/CI.md` |
| **统计可信层 + 门禁语义拆分 + SDK 认证 + 性能** (v6.0.0) | **统计复核 / 合规 / 性能** | 扩大 Null FPR / power calibration（38 个零效应臂、40,000 reps，所有配置 Wilson 95% 上界 ≤3.7% → 固化经验校准并如实声明非解析 α 控制）；C++/Python holdout parity 逐字段测试与阈值边界翻转测试（0.54 / 0.08 / 0.12 / z=2.0）；`gate_passed` 保留为合取，新增 `absolute_health_gate_passed`/`relative_regression_gate_passed`；SDK 合规报告与 SVG 徽章（`verideck.sim.v1 compliant`）；`SubprocessSimPool` 并行 spawn + chunk 派发 + `external_auto_balance.py` 持久池/评估缓存（mock 端到端 **2.44×**、逐位一致 diff=0；C++ 计算密集型 1.35× 如实披露；`benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md`） |
| **开源采用层 + 首用体验 + 技术遗留收口** (v6.1.0) | **开源合规 / 首用 / 回放** | MIT License（`LICENSE`）+ PEP 639 `license = "MIT"` / `license-files` + `[project.urls]`；README 顶部 CI / Release / Python badges + 安装章节 + 英文 `README.en.md` + `CONTRIBUTING.md` / `SECURITY.md` / issue forms；`verideck init-adapter --lang python|node --out DIR` 脚手架（`test_cli_scaffold.py` 39 checks）；C++ `verify-patch` 报告回写 11 字段 `thresholds` 块并与 Python 同口径回放比对（`test_replay_bundle.py` **108 checks**；旧二进制缺块记 `thresholds_checked=False`）；v6.1 性能复测 Mock **2.15×** / C++ **1.54×**（未达 2× 如实披露；profile 更正瓶颈为同步逐场 RPC，非引擎计算）；α-spending 仅评估文档（默认行为不变） |
| **批量 JSON-Lines RPC + 能力协商** (v6.2.0) | **性能 / 线协议** | `info.capabilities:["simulate_batch"]` opt-in 能力协商，未声明能力的适配器自动回退逐场 `simulate`；`simulate_batch` 按 **64 局子批**切分、超时线性缩放且封顶 300s、严格校验响应长度/类型/error/winner/turns；C++ arena、mock、LoCM、Essence-Wars 与 Python/Node SDK 参考服务端均已声明并实现保序批量；新增 `python/test_batch_rpc.py` **41 checks** 与 verify 步 `batch-rpc-tests`（全量 47 / quick 39 / skip-EW 36 步）；清洁 3-rep 实测 **C++ 2.85×**（23.64→8.29s）、**Mock 3.15×**（38.37→12.20s），逐位一致（仅版本串差异），详见 `benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md` §10；下一阶段路线图见 `docs/ROADMAP_V7.md` |

> **边界与局限声明（Honest Scope & Limitations）**：
> 1. **经验可利用度是有限预算下界**：报告中的 `Empirical Exploitability (Finite-Budget BR Lower Bound)` 取决于具体的搜索种群、代数、PSRO 轮数、MCTS 迭代次数与 Hold-out 局数（详见 JSON/PR 报告中的 `search_budget` 字段）；`0.0%` 仅表示在给定预算内未搜出显著克制策略，**不等同于博弈论意义下证明零可利用度**。
> 2. **辅助回归门禁，不替代真人试玩与策划判断**：自动调平仅在显式策划约束（`--max-param-delta-frac`、`--max-turn-delta`、改动成本与 `mechanic_preservation_score` 审计）下生成候选补丁，无法直接衡量趣味性、打击感与长期玩家心理。
> 3. **真实商业泛化边界**：内置 9 套规则原型、C++20 竞技场、LoCM-1.2 与跨 3 品类盲测集（`TaxLedger` / `HexDraft` / `BidCraft`）均为可控研究/工程基准（辅以 FIDE 2020–2024 168 盘真实公开锦标赛数据验证统计估计核）。**v5.0.0 起已接入第一个非自研真实开源卡牌对战引擎 Essence-Wars 0.12.0（MIT，`docs/ESSENCE_WARS_INTEGRATION.md`）**：经 `verideck.sim.v1` 驱动其 12 个真实牌组完成 `verideck doctor`、`verideck.telemetry.v1` meta 审计与真实规则/策略门禁实测（`benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`），并据此如实披露该引擎公开 API **无卡牌/牌组编辑与数值补丁 hook**、本案例仅覆盖"真实引擎真实内容 + 引擎原生开关（规则模式 `essence_duel`/`attrition`、内置 bot `greedy`/`random`）"、`axes` 为适配器实测校正描述符而非引擎元数据、构筑空间仅 12 个单牌组，以及 24 对固定 Hold-out 在真实规则模式切换上统计功效不足的真实边界（v5.1.0 起门禁按功效感知对模糊带增补至 96 对后判定：该案例由"欠功效"改判为**决断性 PASS**，见条目 21）；真实数值补丁回放与商业线上服（生产战斗服、历史版本补丁、真实玩家卡组分布）仍不在覆盖内。

## 核心特性

1. **通用双人博弈底座 (`verideck::core`) 与双原生引擎**：
   - C++20 零虚函数概念 `TwoPlayerGame<E>` 与可选 `HasRolloutPolicy<E>`，统一支撑 CCG 卡牌引擎（`CcgMatchAdapter`）与原生 2D 五子棋/连珠引擎（`GomokuEngine`：Renju 长连/三三/跳活三/四四禁手、Swap1 防二次互换、Pro 开局与行动方必杀冲四估值）。
   - 开放 `verideck.telemetry.v1` 外部协议（详见 `docs/EXTERNAL_PROTOCOL.md`），内置 `examples/import_external_csv.py` 与 `examples/locm_archetype_matches.csv`（180 局 6 原型 LoCM 风格外部基准样例数据集，非官方比赛原始日志），一键导入 CSV/JSONL 对局日志并生成含 3 张离线 SVG 的统计审计报告。
2. **博弈大脑（v2.2 + Phase A 精修）**：
   - 零拷贝 O(1)/动作战术 Rollout、CCG 公开信号信念加权确定化（`determinize_belief`）、1-Ply 确定性斩杀与 LCB 根节点选择、索引安全 RAVE/GRAVE AMAF（同行动方校验）。
3. **无偏统计与博弈论求解核（v2.1）**：
   - 联合估计实体强度与全局先手系数 $\gamma$ 的 **Home-Advantage Bradley-Terry (MM)**、调和有效样本量**座位均衡 Empirical Bayes** 稀疏矩阵收缩、纯 C++ MWU 最大熵纳什与 $\alpha$-Rank、**BH-FDR (`q <= 0.10`)** 多重检验门控、Sequential Racing（16/32 对早停）与对称棋类 `symmetry` 模式。
4. **真 QD MAP-Elites + Best-Response 红队与轻量 PSRO（v2.3.1）**：
   - **自适应 2D MAP-Elites**：按合法构筑卡组均费样本四分位切分 4 档曲线，跨代竞争采用 4 局镜像直接对抗消除弱鸡占坑，并每代 30% 父母反哺进化。
   - **无偏红队反制 (`--red-team`)**：Stage 1 末代轻量 IS-MCTS 精排（含 MAP-Elites 异构代表防漏慢热 Combo）→ Stage 2a 独立验证集选冠 → Stage 2b 全新种子仅测唯一冠军的 Final Hold-out（彻底消除 Max-of-K 选择偏置），按同口径棋力补算 PSRO 扩充行列并导出完整终态矩阵与权重。
5. **CI 数值回归门禁与多目标自动调平（v2.4.1）**：
   - **`--verify-patch <patch.json>`（C++20 零外部依赖）**：原生递归下降 JSON 解析器（严格白名单防拼错静默放行、拦截重复卡名、支持 `\uXXXX` UTF-8 转义）；统一对齐终态 `residual_exploitability` 与 `UNCOUNTERED_THREAT` 门禁及先手偏差绝对红线；支持 `--baseline-cache <file>` 基线快照缓存提速 ~2×，按门禁返回退出码 `0`（PASS）或 `2`（FAIL）。
   - **三阶段防过拟合自动调平 (`python/auto_balance.py`)**：Step 1 诊断（传入 `--seed` 并自动识别单卡+全局规则候选）→ Step 2 在 `--train-seed` 上复用基线缓存做单卡+规则联合搜索 → Step 3a 在 `--holdout-seed` + `--psro-rounds 2` 选优 → Step 3b 在全新 `--final-seed` 对唯一冠军做无偏最终确认。
6. **机制深度升级 + 跨规则启发式自动蒸馏（v2.5.0 ~ v2.5.1）**：
   - **持续光环与隐藏信息安全奥秘响应窗口**：DSL 原生支持 `aura_ally_atk` / `aura_ally_hp` / `aura_spell_cost_delta`（离场不动点收回，`pending_destroy` 确保 `+HP` 光环绝不免疫 `destroy` / 剧毒）与 `secret_trigger` / `secret_effect` / `counter_spell()`；`determinize` 与 `determinize_belief` 将对手暗置奥秘纳入 `hand ∪ deck ∪ secrets` 无放回联合重采样，杜绝 IS-MCTS 信息泄露。
   - **无 PyTorch 跨规则启发式蒸馏 (`python/distill_heuristic.py`)**：CLI 新增 `--export-heuristic-data <csv>`、`--weights <json>`（全管线透传至 `--verify-patch` / `--baseline-cache` / `--sweep-rule` / `--sweep-card`）与配对 CRN 检验 `--compare-weights <json>`；Python 端采用按对局等权样本加权 + `match_id` 80/20 切分 + SciPy `L-BFGS-B` 非负先验收缩逻辑回归，随后以配对 SE/$z$ 门禁验收。
7. **热路径零堆分配 + 同回合 MCTS 子树复用 + 10 规则跨游戏基准套件（v2.6.0 ~ v3.0.3）**：
   - **`SmallVector<Action, 48>` 与可复用 Arena 池**：热路径动作生成与战术 Rollout 全面切换至栈内联零堆分配（超限自动无损溢出到堆）。
   - **六重隔离主干剪枝子树复用与 `--benchmark-mcts`**：通过 `(engine, match_uid, action_seq, turn_number, observer, stochastic_epoch)` 六重隔离 + 敌方无暗置奥秘门控安全复用子树；`<60` iters 自动关闭缓存/复用实现零开销冷启动，`>=60` iters 启用**主干剪枝保均值半衰减**（`compact_subtree` 剔除 `old_v < 2` 僵尸节点并同步收紧 `avail_count = new_v`，至多抵扣 25% 预算）。80 iters 10 规则基准中 8/9 可命中规则提速 `1.01x–1.09x`（均值 `1.05x`），棋力统计中性（均值 `49.5%`）。
   - **10 规则全量基准套件 (`benchmarks/run_suite.py`)**：一键覆盖 Core Duel + 9 款游戏规则原型（默认 `--bench-iters 80`），生成 `benchmarks/BENCHMARK_REPORT.md` 与离线 SVG 看板 `benchmarks/benchmark_dashboard.html`。
8. **C ABI + 零依赖 Python 绑定 + GitHub Actions CI + 论文级消融与真实求解器基准（v3.0.0 ~ v3.0.3）**：
   - **跨平台 C ABI (`verideck_capi`) 与 `python/verideck_py.py`**：零 pybind11/Cython 依赖的 `ctypes` 绑定（含 Windows `os.add_dll_directory` 兼容、卡组/动作边界校验与 `dsl_text + weights_json_path` 透传），完整暴露引擎步进、IS-MCTS 搜索与 `--verify-patch`（`psro_rounds=2`）CI 门禁；内置 `.github/workflows/verideck-ci.yml` 双平台 CI 流水线。
   - **论文级 6 游戏消融与生产求解器基准**：`--ablate-mcts` + `benchmarks/run_ablation.py`（6 款异构规则 1,200 局配对 CRN 消融，根节点禁 AMAF + `rave_bias=0.50` 消除顺序敏感退化，Full vs Vanilla 均值 **80.4%**，自动导出 LaTeX 表格）与 `benchmarks/run_external_bench.py`（直接调用 `analyze_report.py` 真实生产求解器，50 轮强座位混杂测试中 Home-Advantage BT-MM 将循环赛 WR RMSE 从 `9.54%` 降至 **`6.72%`**（降幅 **29.5%**）、全矩阵 Pairwise RMSE 从 `24.06%` 降至 **`9.12%`**，Spearman $\rho$ 提升至 **`0.923`**）。

9. **自动化平衡回归测试与植入失衡基准套件（v3.1.0 ~ v3.1.1）**：
   - **跨规则零污染缓存 (`ruleset_fp`)**：基线快照缓存现绑定 `CardDatabase` 全量 64-bit FNV-1a 内容指纹（覆盖全部全局规则、阵营表、卡牌属性、光环/奥秘与字节码）、缓存格式版本与引擎版本，彻底杜绝跨规则/改卡复用陈旧基线造成的误判。
   - **逐卡配对显著性门控 + 可复现反例见证 (Witness Replay) + 自定义目标权重 (`loss_weights`)**：`--verify-patch` 直检被修改卡的带符号显著漂移（`swing_z >= 1.96`，含跨零翻转保护）与全池多重检验保护溢出，并将有限预算红队输出明确标定为**经验可利用度（Empirical Exploitability, BR lower bound）**，自动录制含种子、卡表与逐回合操作序列的可复现反例见证（同步渲染至 HTML Diff 04 节）；`patch.json` 支持自定义 `loss_weights` 目标权重。
   - **8 场景植入失衡回归基准 (`benchmarks/run_regression_bench.py`)**：覆盖 2 个阴性对照、5 类植入失衡与 1 个跨规则缓存投毒对照（含严格归因关键字校验），实测平均门禁耗时 `7.12s`（详见 `benchmarks/REGRESSION_BENCHMARK_REPORT.md`）；`.github/workflows/verideck-ci.yml` 同步启用正反例红队门禁与缓存隔离测试，`auto_balance.py` 强制执行 Step 3b 独立最终复测。
10. **v3.2.0 ~ v3.3.1 跨版本反事实门禁 + 跨语言 JSON-Stdio 子进程桥接 + 自适应 Stage-2a / 多目标 Pareto 调平 + 高维相变/真实公开赛基准**：
   - **C++20 门禁与统计精修（51 组 `-Werror` 单测全通过）**：64-bit `seed`/`witness_seed` 改用十进制字符串（`seed_str`/`witness_seed_str` + `std::stoull`）杜绝 JSON 精度截断；**Cross-Version Meta Break** 升级为严格 **CRN 反事实差分检验**（同批 24 对种子并行评测 `patched_engine` 与 `base_engine`，需同时满足 `ci_low > 0.54`、`exploit > max_cross_version_exploit` 与因果抬升 `diff > 8% && diff_z >= 2.0`，同步导出 `base_wr`/`causal_delta`/`diff_z`）并配套垄断级 Meta 熵崩塌门禁（`min_entropy_drop=0.35 && norm_entropy < 0.35`）；8 场景植入失衡回归基准实测 **8/8 全中**（**Recall `5/5 (100.0%)`**、**FPR `0/3 (0.0%)`**、平均耗时 **`8.63s`**，详见 `benchmarks/REGRESSION_BENCHMARK_REPORT.md`）。
   - **零 DSL 外部模拟器桥接 + 跨语言 JSON-Lines 子进程协议 + 双向数值表映射**：`python/external_sim_bridge.py` 提供 Python `ExternalGameAdapter` 与跨语言 **`SubprocessSimAdapter`**（持久 `stdin`/`stdout` JSON-Lines 协议，详见 `docs/EXTERNAL_PROTOCOL.md`；`examples/mock_stdio_combat_server.py --self-test` 实测干净补丁 `1.61s` PASS，植入漏洞精确触发反事实跨版本门禁 `95.8% vs 2.1% base, z=20.48` + 26 条 Witness 战报）；`python/table_patch_mapper.py` 支持单行/多行 `.card` DSL 与 CSV/TSV 数值表双向幂等 `diff`/`apply`/`extract-dsl`。
   - **625 场维度相变搜索基准 + FIDE 2024 真实锦标赛验证**：`benchmarks/run_search_algo_bench.py` 基于 `S0_clean` / `S0_large_clean` 收敛 Nash 基线（干净环境残余可利用度 `2.8%` / `0.0%`）横向对比 5 种算法跨小空间 `C(14,4)=1,001` 与高维空间 `C(24,6)=134,596`（`0.141%` 漏洞基率）：高维下 `Random Search` 骤降至 `14.0%`、`Plain GA` 跌至 `10.0%`（陷阱场景 `S5` 仅 `8.0%`），而 **`MAP-Elites + Adaptive Stage-2a (VeriDeck)`** 在高维取得 **`22.0%` Recall / `11.6%` Hold-out Exploit（全算法第一，其中 `S5` 达 `24.0%` 为 Plain GA 的 3.0×）**、小空间 **`78.7%`**（较裸 `MAP-Elites` `+5.4%`），Part 2 真 3 轮 PSRO 将 `S1`/`S2`/`S3` 可利用度分别压降至 `15.6%`/`1.9%`/`0.0%`；**FIDE 2024 国际象棋候选人赛 56 盘真实公开对局基准**（`examples/fide_candidates_2024.csv` + `benchmarks/run_real_dataset_bench.py`）前半程预测后半程 28 盘异色复赛中 Home-Adv BT-MM（`Brier 0.0997`）与 Seat-Balanced EB（`0.0983`）优于原始 H2H（`0.1518`）与原始胜率（`0.1018`），并逼近赛前官方 FIDE Elo 参考线（`0.0996`）。

11. **v3.4.0 独立编译 C++20 跨语言外部引擎 + 双分路 LoCM-1.2 外部案例 + 多届真实锦标赛 James-Stein EB + 交互式 Web 工作台**：
   - **真跨语言独立 C++20 战斗服验证 (`examples/cpp_stdio_arena/arena_server.cpp`)**：零 VeriDeck 头文件依赖的纯 C++20 2D 站位/技能冷却/射程/AOE 战术竞技场，经 `SubprocessSimAdapter` 持久 JSON-Lines 管道实测跨进程吞吐 **`5,066 matches/sec`**，干净补丁 `0.78s` PASS，植入后排协同漏洞 `0.89s` FAIL（`100.0% WR vs 0.0% base, +100.0% causal, z=10.00` + 21 条 Witness 战报）。
   - **双分路 LoCM-1.2 异构品类 4 场景基准 (`examples/locm_stdio_server.py` + `benchmarks/run_locm_case_study.py`)**：补齐 `external_sim_bridge.py` 固定种子 CRN 先手/节奏探针消除进化卡组漂移混杂，实测 **4/4 全绿**（`Recall = 3/3 = 100.0%`, `FPR = 0/1 = 0.0%`，详见 `benchmarks/LOCM_CASE_STUDY_REPORT.md`）。
   - **多届真实公开锦标赛 + 零参数 James-Stein EB**：`analyze_report.py` 与 C++20 核同步新增 `shrink_bt_ratings_james_stein`（基于 Fisher 信息自动抑制小样本 BT logit 过自信）。
   - **零依赖策划工作台双形态**：实时本地 HTTP 工作台 `python/workbench.py`（在线改表 + 一键运行 C++ `--verify-patch` 门禁 + 可点击 2D SVG Pareto 前沿 + `/api/export_static` 导出）与零 CDN 离线单文件生成器 `python/workbench_generator.py` 双双接入 GitHub Actions CI。
12. **v3.5.0 多进程外部桥接池 + 零胶水 CI CLI + 3 届 168 盘 FIDE 基准 + 工作台外部引擎门禁面板**：
   - **多进程持久管道池 (`SubprocessSimPool`) 与零胶水 CLI**：`python/external_sim_bridge.py` 新增整代批量派发 `simulate_batch` 与多进程池 `SubprocessSimPool`（主线程预抽 RNG 确保 `1w == Nw` 比特级一致，实测 `4w vs 1w` 加速 **`3.33×`**, `1.58s vs 5.25s`），并提供零胶水 CLI（`--base-cmd` / `--patched-cmd` / `--workers` / `--verify-parity` / `--out-workbench`，退出码 `0` PASS / `2` FAIL）；Cross-Version Stage-2a 升级为合取目标 `min(wr - 0.5, diff)` + 非镜像条件分布 + 全 MAP-Elites 归档筛选，双分路 LoCM-1.2 实测 3 组独立种子 × 4 场景 **12/12 全绿**（`Recall 100% / FPR 0%`）；`CMakeLists.txt` 为 MinGW 自动静态链接 `libgcc`/`libstdc++` 并同步同架构 `libwinpthread-1.dll`，消除原生 PowerShell 下 `0xC0000135` / `0xC000007B` 缺 DLL 或 32/64 位冲突。
   - **真实公开赛基准扩容至 3 届 168 盘 (`N_test = 84`)**：新增并核验 `examples/fide_candidates_2020.csv`（2020–2021 叶卡捷琳堡 56 盘官赛，官方积分零误差），与 2022/2024 合并评测并披露 2020–2021 13 个月疫情休赛非平稳压力测试：Pooled White `55.65%`，样本外 Brier 从 `RawH2H 0.2113` / `RawWR 0.1373` / `BT-MM 0.1528` 降至 **`JS-BT 0.1301`** 与 **`Seat-Balanced EB 0.1294`**（相对 `RawH2H` 配对 $\Delta$Brier = **`-0.0819`**，95% Bootstrap CI **`[-0.1309, -0.0364]`** 强显著，逼近赛前 FIDE Elo `0.1196`）。
   - **实时工作台 Panel 05 外部引擎门禁**：`python/workbench.py` 新增严格白名单 `GET /api/external_presets`、`POST /api/external_verify`（基于 `SubprocessSimPool`，零任意命令执行）、Panel 05 外部 JSON-Stdio 门禁/Witness 回放界面与 `--no-cli` 纯 Python 模式（实机 `--no-cli` 与全栈 `verideck_cli` 双模式 `--self-test` 全绿）。
13. **v3.6.0 双生反事实见证回放 + GitHub PR 审计机器人 + 通用外部引擎多目标自动调平**：
   - **Counterfactual Twin Witness Replay & 非镜像跨版本全栈对齐**：`cpp/src/patch.cpp` 与 `python/external_sim_bridge.py` 同步对齐非镜像基线对手条件分布，并在 Stage 2b 确定性录制**同种子基线 vs 补丁双生见证回放**（`cross_version.witness`，含 `causal_flip` 标志、双边胜者/回合数与逐回合战报），同步渲染于 `analyze_report.py` HTML 04 节、`workbench.py` Panel 03/05 与离线 `workbench_generator.py`；`verideck_tests` 扩至 **53 组 Release `-Werror` 单测**。
   - **GitHub PR 平衡审计报告生成器 (`python/pr_comment.py`)**：零外部依赖将 C++ `--verify-patch` 或外部桥接 JSON + 可选 Pareto 前沿一键渲染为可折叠 GFM PR 评论与 `$GITHUB_STEP_SUMMARY`（含双生 `CAUSAL FLIP` 见证对比表、Windows 路径反斜杠安全代码跨度），并接入 `external_sim_bridge.py --out-pr-md` 与双平台 CI。
   - **通用外部引擎连续/离散多目标自动调平 (`python/external_auto_balance.py`)**：面向任意 JSON-Stdio 外部战斗服的 3 种子防过拟合混合模因进化策略（LHS 分层初始化 + 指标解耦交叉 + Hooke-Jeeves 坐标步 + CMA 对数线性精英权重 + `cached_base` 基线缓存跨版本损失），支持策划自定义目标（`--target-p0-wr` / `--target-entropy` / `--target-avg-turns`）与 Pareto 前沿；`--self-test` 实测 `19.78s` 内黑盒联合修复双漏洞编译期 C++20 竞技场（`sniper_chrono_mult 2.35 -> 1.125`, `p0_speed_bonus +0.35 -> +0.053`，终态 Loss `3.3400 -> 0.6852 (-2.6548)`，CI Gate `PASS`）。
14. **v3.7.0 多种子门禁消融实证 + RBF 代理辅助 3D/5D 外部调平 + 开源 CI 封装与多语言实战演练**：
   - **120 场多种子配对门禁消融基准 (`benchmarks/run_gate_ablation_bench.py`)**：跨 5 组独立随机种子 × 6 类双引擎场景（C++20 竞技场 + LoCM-1.2）对 4 组门禁变体做同快照精确配对消融（`49.01s`）：去掉跨版本门禁的 `V0_IntraOnly` 召回暴跌至 **`7/20 (35.0%)`**（`cpp_synergy 1/5`、`locm_item 1/5`、`locm_burn 0/5`），而 **`V3_VeriDeck_Full`（非镜像 + 合取选冠 + MAP-Elites 全归档）** 达 **`19/20 (95.0%)` Recall `[76.4%, 99.1%]`、`0/10 (0.0%)` FPR**（`locm_burn` 从 `3/5` 升至 `5/5`，详见 `benchmarks/GATE_ABLATION_REPORT.md`）。
   - **C++20 5D 竞技场 + RBF 代理辅助高维自动调平 + 工作台 Panel 05 一键修复**：`arena_server.cpp` 扩展至 5 维平衡旋钮；`external_auto_balance.py` 引入零依赖高斯 `RbfSurrogate`（LCB 预筛 64 虚拟候选），2D 自测将终态 Loss 压降至 **`0.4263` (`-2.9137`, `Exploit=0.0%`, `2` Pareto 点)**，3D 自测 `30.23s` 内将三参数漏洞修复至 **`P0=50.0%`、Loss `2.8850 → 0.2416 (-2.6434)`、`CI Gate=PASS`**；`workbench.py` Panel 05 新增白名单 `POST /api/external_autobalance` 一键修复闭环。
   - **开源基础设施封装 + 多语言 SDK + 3 场全链路实战演练**：新增 `pyproject.toml`、统一 CLI `python/verideck_cli.py`（`verideck gate|autobalance|pr-comment|analyze|workbench|table|drill`）、防 Shell 注入的可复用 GitHub Composite Action `action.yml` 与 4 语言 JSON-Stdio 模板（`examples/sdk_templates/{node_stdio_server.mjs,UnityHeadlessServer.cs,rust_stdio_server.rs,go_stdio_server.go}`）；`benchmarks/run_live_combat_drill.py` 实测 **3/3 场端到端实战演练全绿（`78.11s`）**，覆盖 CCG 策划 CSV 事故闭环、C++20 5D 三漏洞 RBF 自动修复与 LoCM-1.2 + **实机 Node.js ES-Module 战斗服**（`workers=4`, `1w==4w` 100% 比特级一致、`CAUSAL FLIP` 精准阻断，详见 `benchmarks/LIVE_COMBAT_DRILL_REPORT.md`）。
15. **v3.7.1 外部审查加固（Git 追溯 + 7 子系统 CTest + 策划玩法保留约束 + 预算透明披露 + 盲测泛化基准）**：
   - **Git 版本基线与全仓版本对齐**：建立 `v3.7.0 -> v3.7.1` 完整 Git 提交与标签历史，统一 C++/Python/CMake/Action/SDK 模板版本号至 `3.7.1`；将单体 CTest 拆分为 **7 个独立子系统 CTest**（`verideck_dsl_tests`、`verideck_core_engine_tests`、`verideck_mcts_tests`、`verideck_evolution_redteam_tests`、`verideck_patch_gate_tests`、独立 **`verideck_cache_fingerprint_tests`** 与 `verideck_stats_and_capi_tests`，覆盖全部 53 组单元测试）。
   - **策划玩法身份保留约束与 `search_budget` 披露**：`external_auto_balance.py` 新增 `--max-param-delta-frac`（单参数相对变动上限）与 `--max-turn-delta`（对局时长漂移上限），并在补丁 JSON 与 `pr_comment.py` 中输出 `parameter_delta_budget`、`mechanic_preservation_score`、`game_length_delta`、`strategy_entropy_delta` 与 `designer_constraints`；C++ `main.cpp` 与 Python `external_sim_bridge.py` / `pr_comment.py` / `analyze_report.py` 统一输出 `search_budget` 并明确标注 `Empirical Exploitability (Finite-Budget BR Lower Bound)`。
   - **未见机制零调参盲测基准 (`benchmarks/run_blind_generalization_bench.py`)**：在完全独立、未用于校准门禁阈值的经济税收对战原型 `TaxLedger`（3,003 套构筑，对称三阵营循环克制）上以原封不动默认 `GateThresholds()` 实测 24 场盲测（详见 `benchmarks/BLIND_GENERALIZATION_REPORT.md`）：`fast_ci (18×5)` Recall `6/9 (66.7%)` / FPR `0/3 (0.0%)`（实证小预算对 2.2% 零梯度三件套针尖漏洞的检出下界），`thorough_ci (32×8)` Recall **`9/9 (100.0%)`** / FPR **`0/3 (0.0%)`**。
16. **v3.8.0 跨品类 30 场景盲测 + 两阶段自适应 CI 升级 + 玩法保留驱动调平（详见 `docs/ROADMAP_V38_V40.md`）**：
   - **5 档标准预算 + 两阶段自适应 CI 升级 (`python/external_sim_bridge.py`)**：标准化 `tiny` / `fast_ci` / `standard` / `thorough` / `research` 5 档预算，Stage 2a 新增低开销多样性针尖侦察（Cross-Version Diversity Needle Scout）与分层共享 CRN 对手调度（消除大候选池抽签噪声），并实现 `run_external_adaptive_gate`（`--budget-tier adaptive`：`fast_ci` 快筛，`PASS` 且触发不确定性信号时自动升级 `thorough`）；所有 `FAIL` 强制附带确定性可重放 `failure_witness`（覆盖率 **100%**）。
   - **3 独立未见品类 30 场景零调参盲测与 5 档预算曲线 (`benchmarks/run_blind_suite_v38.py`)**：独立生成器以不透明编号 `BLIND_01..30` 隔离标签，跨 `TaxLedger`（经济税收）、`HexDraft`（4 职业战术小队）与 `BidCraft`（暗标拍卖吃墩）3 品类 × 10 场景（24 漏洞跨 8 类机制 + 6 良性对照）零调参实测（详见 `benchmarks/BLIND_SUITE_V38_REPORT.md`）：**`fast_ci` Recall `23/24 (95.8%)` / FPR `0/6 (0.0%)`（均耗 `0.45s`）**、**`adaptive` Recall `24/24 (100.0%)` / FPR `0/6 (0.0%)`（均耗 `0.65s`，仅 17% 升级，比 `thorough` 快 40%）**、**`thorough` Recall `23/24 (95.8%)` / FPR `0/6 (0.0%)`（均耗 `1.09s`）**，5 档曲线覆盖 `tiny (88.9%, 0.18s)` 至 `research (100.0%, 2.07s)`。
   - **玩法保留驱动优化 + 机制策略与回滚守卫 (`python/external_auto_balance.py`, `python/pr_comment.py`)**：将 `mechanic_preservation_score` 直接纳入搜索目标与 3 维 `(Edit Cost × Balance Loss × Preservation)` Pareto 前沿，新增 `--min-preservation-score`、`--policy-json`（`forbidden_changes` 参数硬锁定 + `protected_mechanics` 机制不变量）与 `evaluate_patch_rollback_guard` 自动回滚拒绝机制。
17. **v4.0.0 面向真实研发流程的产品化收口（统一配置 + 冻结协议 Schema/Doctor + 决策优先工作台）**：
   - **统一声明式项目配置 (`verideck.project.v1` / `python/project_config.py`)**：通过单个 `verideck.project.json` 集中管理引擎命令、搜索预算档位、阈值、策划保留目标与机制策略、种子及产物路径，提供 `verideck init`、`verideck check-config`（6 类严格防拼错/占位符校验）与 `verideck run`（一键跑 `gate` / `autobalance` / `doctor`，详见示例 `examples/verideck.project.example.json` 与 `docs/schemas/verideck.project.v1.schema.json`）。
   - **冻结外部模拟器协议 (`verideck.sim.v1`) 与协议诊断器 (`python/sim_protocol.py` / `verideck doctor`)**：发布正式 JSON Schema `docs/schemas/verideck.sim.v1.schema.json`，全语言模板（C++20 / Node.js / Go / Rust / Unity C# / Python LoCM）显式宣告 `protocol_version`，自动校验握手版本协商、确定性、回放见证、吞吐与超时/崩溃诊断（内置 4 类对抗性故障负测），并修复 `SubprocessSimAdapter` 对 `ax0`/`ax1` 与 `axes` 双口径行为特征的兼容。
   - **决策优先型工作台与 JS 语法门禁 (`python/workbench.py` & `python/workbench_generator.py`)**：顶部新增 `00 / Designer Decision Brief` 直接给出失败原因、肇事构筑、可重放种子、推荐最小改动修复与搜索预算下界声明，补齐 `failure_witness` 全量回放兜底；并在自我对抗审查中发现并修复历史遗留的多处嵌入 JS `\n` 换行语法错误，现已将 `node --check` 纳入双工作台 `--self-test` 永久防回退。
18. **v4.1.0 开箱即用双语言外部 SDK + 历史补丁回放概念验证 + 四模型交叉安全加固**：
   - **开箱即用 Python & Node.js 外部模拟器 SDK (`sdk/python/verideck_sdk.py`, `sdk/node/verideck_sdk.mjs`, `docs/SDK_QUICKSTART.md`)**：零第三方依赖接入 `verideck.sim.v1`（同步扩展 `verideck.sim.v1.schema.json` 支持 `seed_str` 与 `simulate_batch`）。Python SDK 在 OS 文件描述符层（`os.dup(1)+os.dup2(2,1)`）隔离第三方/C 扩展 stdout 噪声；Node.js SDK 劫持 `process.stdout.write` 并以 64-bit `BigInt` 无损解析 `seed_str`/`seed`；经 `verideck doctor` 实测（v4.1.0 首发实测值）Python `5,622 m/s` / Node.js `3,913 m/s`、`0` 警告；v4.2.0 已为 Node SDK 补齐同等 `--self-test` 零警告门禁与 CI 断言。
   - **历史经典平衡补丁回放基准 (`benchmarks/run_historical_patch_replay.py`, `examples/historical_patches/patch_manifest.json`)**：基于严格对称 `30/30` HP 同步结算 16 卡代理战斗模拟器复现 6 个历史平衡场景（4 个锚定公开补丁/裁决的抽象代理 `H1`/`H2`/`H3`/`H5` + 1 个说明性合成代理 `H4` + 1 个良性对照 `H6`，详见 `patch_manifest.json` 的 `provenance`），未修改默认 `run_external_adaptive_gate` 实测 **Recall `5/5 (100.0%)` `[56.6%, 100.0%]`、FPR `0/1 (0.0%)` `[0.0%, 79.3%]`、100% 预算与可重放见证**；Part 2 真实 `external_auto_balance` 对 `H1`（`hp_gain_per_dr 1.0 -> 0.1991`, `Loss 2.45 -> 0.27`, `Pres 0.705`）与 `H4`（`death_spawns 3 -> 0`, `Loss 1.46 -> 0.17`, `Pres 0.450`）独立收敛至与官方补丁一致的削弱方向且 `Gate=PASS`（报告明示对称代理概念验证与单对照功效边界）。
   - **Workbench Panel 06 与四模型独立交叉安全加固**：`python/workbench.py` 新增 Panel 06（`verideck.project.json` 白名单运行器），并经 Antigravity-Gemini、Codex、Gemini-Web `Neon` 与豆包工作模式四路独立审查完成全栈加固——`urlsplit` 严格 Host/Origin 主机端口校验（含非法端口 `ValueError -> 403`）、POST `application/json` 强校验、拒绝 `chunked`、重计算路由 `Semaphore(2)` 并发 `429` 限流、404 路径回归测试、`cpp/src/c_api.cpp` 全边界 `catch (...)` 与 `cpp/src/patch.cpp` 缓存卡 ID 整数/范围校验。
19. **v4.2.0 双语言 SDK 自测对齐 + 历史回放报告隔离与事实边界修正（SemVer MINOR）**：
   - **Node.js SDK `--self-test` 零 Python 依赖自测入口 (`sdk/node/verideck_sdk.mjs`)**：独立拉起 `--demo` 走真实 stdio JSON-Lines，覆盖 `info` 握手、>2^53 64-bit `seed_str` BigInt 精度证明、严格确定性、`record_replay` 见证、`simulate_batch` 与单局逐位一致、未知 op 结构化错误、`quit` 优雅退出码 0、`console.log` 噪声不污染 stdout，以及 4 项非法输出负测（`fast_otk`/`infinite_loop`/`replay_log`/`winner`）；Python SDK `--self-test` 同步补齐 9 项进程内负测，两端 `MatchResult` 均拒绝非 `bool` 标志与非 `str` 的 `replay_log` 元素，CI 新增 `node sdk/node/verideck_sdk.mjs --self-test` 步骤。
   - **历史补丁回放 `--smoke` 不再覆盖正式报告 (`benchmarks/run_historical_patch_replay.py`)**：修复 `--smoke`/失败运行无条件覆写 `benchmarks/HISTORICAL_PATCH_REPLAY_REPORT.md` 的缺陷——正式报告仅在**全量运行且全部验收通过**时写入（含 H1+H4 两行；即使显式 `--report-out` 指向正式报告也会被强制重定向），`--smoke` 写到 `build/ci_historical_replay_smoke.md` 并显式标注 `PARTIAL SMOKE RUN`，失败运行写到 `build/ci_historical_replay_FAILED.md`；回放服务端补齐 `simulate_batch` RPC，并在 `examples/historical_patches/patch_manifest.json` 如实标注 `provenance`（H4 `Night Spawner` 为无单一可查证真实补丁的说明性代理，H5 为受 2019 Oko 禁用启发的抽象代理且真实 Elk 为 3/3，H1/H2/H3 附公开补丁版本/日期出处）。
   - **全仓版本对齐 `4.2.0` 与升级注意**：`CMakeLists.txt`、`pyproject.toml`、`action.yml`、C++ `c_api`/`patch`/`main`/单测、Python 全部脚本、双语言 SDK 与 4 个多语言模板头注统一升至 `4.2.0`；**发布说明**——`MatchResult` 收紧校验（v4.1.0 对非 `bool` 标志和非 `str` `replay_log` 元素静默强转/放行，v4.2.0 起两端明确拒绝并返回错误），仅影响依赖旧强转口径的非合规适配层；7/7 CTest、Python/Node SDK 自测、`verideck doctor`、双工作台自测、全量历史补丁回放（`H1+H4` 双对齐）与 CI 模板全绿。

20. **v5.0.0 首个非自研真实开源引擎接入案例：Essence-Wars 0.12.0 × `verideck.sim.v1`（路线图 v5.0 里程碑 / 方向 C）**：
   - **真实第三方引擎适配器 (`examples/essence_wars_stdio_server.py`)**：把开源 Rust 卡牌对战引擎 Essence-Wars（MIT，PyPI `essence-wars==0.12.0`，cp313-win_amd64 wheel）接入 VeriDeck 零核心改动的 JSON-Lines 协议——`catalog` = 引擎自带的 12 个真实牌组（8 个 `*_test` 夹具排除），`build_size=1`，`axes=[平均回合, 座位均衡野区胜率]` 为适配器在真实引擎上实测并内嵌的校正描述符（`--calibrate` 逐项复现，镜像局排除，12 种子 × 11 对手 × 2 座位 = 264 局/牌组）；pin `==0.12.0` 并在启动时校验牌组名；`--game-mode {essence_duel,attrition}`、`--policy {greedy,random}` 为引擎原生开关；`--self-test` 覆盖确定性/换座/模式差异/校正复现（~3s）。
   - **可复现实测报告 (`benchmarks/run_essence_wars_case_study.py` → `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`)**：`verideck doctor` **6/6 PASS**（40 局吞吐探针约 96–145 matches/sec，随机器负载浮动）；`verideck.telemetry.v1` 真实牌组 round-robin（`analyze_report.analyze_external_telemetry`，每配置 2112 局）实测 `essence_duel`+greedy 野区胜率极差 **55.7 pp**、`attrition`+greedy **56.2 pp**、`essence_duel`+random **61.9 pp**（真实失衡，非自造 mock）；真实引擎门禁三场景**如实报告**：`control_identical_rules_absolute_health`（v5.0.0–v5.2.0 旧名 `control_same_rules`，v6.0.0 更名以显式区分绝对健康门禁 vs 相对回归门禁）→ **FAIL**（`UNCOUNTERED_THREAT`，两池快照逐字相等，反映真实 meta 存在无法被 12 牌组红队克制的支配牌组）；`mode_switch_duel_attrition` → **PASS**（因果 +33.3 pp、z=5.13，但 24 对 Hold-out `ci_low=47.8%` 未过 0.54 阈值 —— 当时记为 **v4.x 门禁欠功效假阴性发现**（v6.0 候选；**v5.1.0 复核**：96 对池化后为决断性 PASS，见条目 21）；`policy_swap_greedy_random` → **FAIL**（`Cross-Version Meta Break` 85.4% vs 29.2%，z=8.11，含同种子双生见证 `causal_flip=True`）。
   - **诚实边界与升级注意**：引擎公开 API **无卡牌/牌组编辑与数值补丁 hook**，本案例只覆盖"真实引擎内容 + 引擎原生开关"，不含真实数值补丁回放；`fast_otk = turns <= 5` 仅为协议兼容映射（实测 6336 局中命中 32 局，不具 OTK 语义）；仅在 Windows x64 / Python 3.13.16 / `essence-wars==0.12.0` 实测。接入文档 `docs/ESSENCE_WARS_INTEGRATION.md`（含选型对比、映射表、下个引擎接入清单）。全仓版本号对齐 `5.0.0`（`CMakeLists.txt`、`pyproject.toml`、`action.yml`、C++ `c_api`/`patch`/`main`/单测、Python 脚本、双语言 SDK、4 个多语言模板头注、历史回放/实战演练脚本与报告）；C++ 核心、协议 Schema 与既有 CLI/API 保持向后兼容（发布语义按项目路线图 v5.0.0 里程碑，不引入破坏性变更）。

21. **v5.1.0 Sequential Power-Aware Cross-Version Hold-out Top-up + 多语言模板静态一致性断言 + 本地一键发布回归（SemVer MINOR）**：
   - **方向 E（核心）**：Python `python/external_sim_bridge.py` 与 C++ `cpp/include/verideck/patch.hpp` / `cpp/src/patch.cpp` / `cpp/src/main.cpp` 同步实现**二阶段功效感知增补**：初始 Hold-out（C++ 固定 24 对；Python 24 对，`pop_size>=28` 时 32 对）若 `ci_low ∈ [0.42, 0.54]` 且 `exploit > 0.12 && causal_delta > 0.08 && diff_z >= 2.0`，则用独立派生种子追加配对至 `cross_version_topup_target_pairs`（默认 **96 对 = 192 局**）并池化重算（ddof=1、均值、z、截断 [0,1] 的 95% CI、exploit、双生见证），再按**原封不动的门禁四条件**（`ci_low > 0.54 && exploit > 0.12 && delta > 0.08 && z >= 2.0`）判定。新增可配置阈值 `cross_version_ci_threshold`（默认 0.54）、`cross_version_topup_ci_floor`（0.42）、`cross_version_topup_target_pairs`（96，须 >0，设 0 或在 CLI 用 `--no-cv-topup` 等价禁用；C++ `PatchThresholds` 用 `enable_cross_version_topup`）与 `enable_cross_version_topup=true`；JSON `cross_version` 新增 `top_up_triggered`/`top_up_initial_pairs`/`top_up_added_pairs`/`top_up_final_pairs` 与 `initial_*` 审计字段（顶层 `br_wr/base_wr/causal_delta/diff_z/ci_low/exploit/games` 始终为最终池化值，不触发时与 v5.0 逐位一致）；`--verify-parity` 增检 `cv_topup_triggered`/`cv_final_pairs`；`pr_comment.py`/`analyze_report.py` 显示增补注记。测试：`python/test_cross_version_topup.py`（36 项，v5.1.0 交付口径；v6.0.0 现行为 44 项 `[OK]` 断言：默认值、正例/反例/边界的 ddof=1 手算参考、32 对分档、开关/边界校验与配置解析）+ C++ `test_v51_cross_version_power_aware_topup`（阈值解析/非法 target 抛错/TP+top-up 注记/2 个 FP guard/真实 `run_patch_verification` 集成断言初始 24 对与 32 对池化及禁用开关逐位一致），C++ 单测共 **54 组**。
   - **实测叙事修正（不夸大）**：Essence-Wars `mode_switch_duel_attrition` 在 24 对初始 Hold-out 为 `br_wr 62.5%`、`ci_low 47.8%`、`exploit 12.5%`（处于模糊带 → 触发增补）；96 对池化后为 **`br_wr 58.85%`、base `35.42%`、`causal_delta +23.44 pp`、`z=7.93`、`ci_low 51.3%`、`exploit 8.85%`** → **门禁仍 PASS**（未达 `ci_low>54%` 与 `exploit>12%` 预注册阈值）。即：增补并没有"把该案例改判 FAIL"，而是把 24 对边缘读数精确化为"真实但未达 effect-size 红线的因果效应"，**决断性 PASS**；`v5.0.0` 文档"验收要求判 FAIL"的口径已在本版如实修订。没有放宽 `0.54` 阈值。
   - **统计诚实边界**：该 top-up 是**一次性、单冠军、独立种子**的功效补救，**不是**严谨的 group-sequential / α-spending 矫正，也未做组合检验；可选停止后朴素 CI 的名义覆盖率可能有偏（Proschan & Hunsberger 1995；Mehta & Pocock 2011 promising zone 亦要求区间预先固定），因此**不宣称 FPR 已被解析控制**，而要求在两套既有基准上实测不抬升：8 场景回归基准（Recall/FPR）与多种子门禁消融基准（FPR 0/10 对照）。阈值 `0.54`、模糊带下界 `0.42`、目标对数 `96`（硬上限 `1024` 对，Python `MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS` / C++ `kMaxTopupTargetPairs`，防误配致超长运行）与"禁止二次追加"均预先固定。`enable_cross_version_topup` 在 C++ `patch.json` 与 Python `verideck.project.json` 的 `thresholds` 中均为可校验的布尔键。
   - **筛选 vs 终审阈值策略（对抗审查 Wave 1 修复）**：`external_auto_balance.py` 的 Stage 1/2 候选筛选显式禁用 top-up（保持 v5.0 的 24/32 对快速 Hold-out 与同一 ES 适应度地形），仅 Stage 3 无偏最终确认使用完整生产门禁（top-up 启用）。原因：对抗审查发现 top-up 进入筛选阶段后会改变被选冠军，导致 `run_live_combat_drill.py` Drill 2 最终确认因 Red-Team `UNCOUNTERED_THREAT` 失败；修正后 3/3 drills 恢复 PASS（与 v5.0 一致）。
   - **方向 A**：`sdk/node/verideck_sdk.mjs` 导出 `validateMatchResult`；`examples/sdk_templates/node_stdio_server.mjs` 相对导入复用该校验（仍零 npm 依赖）；`python/sim_protocol.py` 新增 `--check-templates`（从 `docs/schemas/verideck.sim.v1.schema.json` 的 `$defs` 推导 required tokens，对 4 个多语言模板 C#/Go/Rust/Node 做静态一致性检查，并断言 Node 模板复用了 SDK 校验；可选字段为人工维护的在产子集，`optional_not_enforced` 透明列出未强制项 `axis_names`/`seed_str`/`record_replay`——如实披露静态检查覆盖范围），`--self-test` 增断言、CI 新增步骤。
   - **方向 D**：`benchmarks/run_historical_patch_replay.py` `--report-out` 支持 `~` 展开（`Path.expanduser`，self-test `report_guard=7/7`）；`examples/essence_wars_stdio_server.py` 新增 `resolve_request_seed` 支持 `seed_str`（精确解析 63 位大整数，非法/负值拒绝），self-test 新增 seed_str 精确性（2c）与 `policy=random` 确定性（2d）断言。
   - **方向 B**：新增 `scripts/verify_release.ps1`（`-Quick` 快检 / 全量默认，逐步落日志到 `build/release_verify/` 并输出汇总表，任何一步失败退出码 1）；`.github/workflows/verideck-ci.yml` 新增模板一致性/方向 E 单测/Node 模板 doctor 步骤。**诚实披露**：仓库仍**无 remote**、本机无 `gh`，远端双平台 CI **未实际执行**，仅本地 Windows 全量验证。
   - **版本号**：全仓 `5.0.0 → 5.1.0`（**SemVer MINOR**：C++/Python/Node 既有 API、CLI 参数、`verideck.sim.v1` 线协议与 Schema 均未删除或改变语义，新增字段/阈值为向后兼容扩展，`PatchThresholds` 新字段默认值与原硬编码等价，`cache_format_version` 保持 `4.1.0`；与 v4.2.0 收紧校验仍发 MINOR 的项目先例一致。仅当把门禁 PASS/FAIL 结论视为对外冻结契约时才应论证 MAJOR，本项目 README 明确门禁为"辅助回归门禁"，不属此列）。

22. **v5.2.0 可信交付层（产品里程碑 v6.0-alpha，SemVer MINOR）**：
   - **Replay Bundle `verideck.replay.v1`**：新增 `docs/schemas/verideck.replay.v1.schema.json`（draft 2020-12）、`python/replay_bundle.py`（纯标准库：canonical JSON、`bundle_id` sha256 内容摘要、`build`/`validate`/`replay`/`--self-test`、逐字段比对容差 `1e-9`、退出码 0 一致 / 2 不一致 / 1 错误）、`python/test_replay_bundle.py`（**45 项检查**，v5.2.0 交付口径；v6.0.0 现行为 96 checks：schema 正负例、摘要稳定/篡改检出、named tier/adaptive/custom 重放参数映射、witness 优先序、stale 临时报告防护、external mock 端到端生成→校验→重放 CONSISTENT、C++ live replay PASS）与 `docs/REPLAY_BUNDLE.md`；`python/external_sim_bridge.py` 新增 `--replay-bundle-out`（以及 `--engine-name`/`--engine-version`）在门禁运行时直接产出 bundle，并在 report JSON 挂轻量 `replay` 块（**不改动任何统计/门禁数值**）；`python/analyze_report.py` 渲染 `06 / Replay Bundle` HTML 区块；`python/verideck_cli.py` 新增 `replay` 路由。**诚实边界**：内容摘要只保证"两份 bundle 一致 + 可重放"，**不是**签名 provenance（对照 SLSA v1.0 / in-toto 当前属无签名可重放层），不抗篡改；跨平台/跨版本浮点漂移可致合法不一致。
   - **顺带修复既有缺陷**：`analyze_report.py` 的 `render_external_html` 原引用未定义变量 `data`（`NameError`），导致外部 CSV/报告 HTML 路径在真实 CI 首次实跑即崩溃；已改为显式 `search_budget` 形参并新增 `external-csv-analyze-smoke` 回归步骤。
   - **跨平台发布回归**：`scripts/verify_release.py` 取代 PowerShell 作为唯一执行图（`--quick` 33 步 / 全量 41 步，`--list` 可查看，`summary.json` schema `verideck.release_verify.v1`），新增 `cpp-verify-patch-cli-smoke`（noop rc0 / broken rc2 / 跨规则缓存守卫）与 `external-csv-analyze-smoke`；`scripts/verify_release.ps1` 改为薄封装原样转发参数；`python/check_utf8.py`（严格 UTF-8、0 个 U+FFFD、0 BOM、`.json` 可解析，`--self-test` 7/7）成为 verify 第 1 步与 CI 步骤。
   - **CI 重写与首次远端实跑**：`.github/workflows/verideck-ci.yml` 改为单 job `release-verify` matrix（`ubuntu-latest` + `windows-latest`，Python 3.11 / Node 20，`permissions: contents: read`），两个平台跑**同一** `verify_release.py --quick --skip-essence-wars` 执行图并上传 `build/release_verify/`。仓库 `https://github.com/sdg-28/verideck` 已创建并推送 `main` 与既有 tags；基线 v5.1.0 旧 workflow 首次实跑如实记录**：`ubuntu-latest` 在 Smoke 步骤因上述 `analyze_report.py` `NameError` 失败，`windows-latest` 因 pwsh 多行 `run` 默认不因单条原生命令失败中止而继续执行（掩盖错误）；二者均由新 workflow 修正。v5.2.0 新 workflow 首次推送 run `52255648342`（`e2b4999`）在两平台都只挂在校验器对 **CTest 4.x** 摘要格式（`100% tests passed out of 7`）的过紧正则（假 FAIL，ctest 实际 7/7 PASS）；修复提交 `d166b44` 兼容 3.x/4.x 摘要并加 `--self-test` 后，**run `52256690398`（HEAD `d166b44`）** 与 **run `52258251390`（HEAD `cdbf4d7`，含 P3 收尾、CI `concurrency`/`timeout-minutes`）均 `ubuntu-latest` + `windows-latest` 双平台 Success**（各 31 步 PASS = quick `--skip-essence-wars` 30 步 + 条件步骤 `cmake-configure`；artifact `summary.json` `result=PASS, passed=31, failed=0`）；完整轨迹见 `docs/NEXT_STEPS.md` §4。
   - **Power Calibration 基准**：新增 `benchmarks/run_power_calibration.py`（stdlib + numpy，`--self-test` 7/7，全量默认 10 臂 × 200 reps = 2,000 次蒙特卡洛 ~0.6s，其中零效应 2 臂各 200 次共 400 次）与 `benchmarks/POWER_CALIBRATION_REPORT.md`，按 `external_sim_bridge.py` 真实终审谓词/配对统计实测当前门禁的触发率、覆盖率与相对朴素基线的 FNR 改善（**诚实边界**：Monte Carlo 实测不等于解析 α 控制，一次性 top-up 不是 α-spending，详见报告）。
   - **SemVer 与版本对齐**：正式 SemVer **`5.2.0`（MINOR）**——无既有 API/CLI/线协议/Schema 删改，新增 schema/模块/CLI 子命令均为向后兼容增量；`6.0.0-alpha.x` 按 SemVer §9 属 6.0 主线预发布，用于兼容增量会误导下游，故 `v6.0-alpha` 仅作产品里程碑名（见核实依据 `docs/NEXT_STEPS.md` §1）。全仓版本号对齐 `5.2.0`（`CMakeLists.txt`、`pyproject.toml`、`action.yml`、C++ `c_api`/`main`/`patch`/单测、Python 脚本、双语言 SDK、4 个多语言模板头注、基准脚本），`cache_format_version` 保持 `4.1.0`；历史注释中的 `v5.1.0` 字样保留不动。


23. **v6.0.0 统计可信层 + Replay 可信度 + CI 工程 + SDK 认证 + 性能（SemVer MAJOR 收口）**：
   - **统计可信层 + 门禁语义**：`benchmarks/run_power_calibration.py` 重写为 38 个零效应臂 / 40,000 zero-effect reps + 敏感性矩阵（p0∈{0.35,0.5,0.65} × anchors {0.05,0.075,0.10} × flip 配对 CRN / latent 共享潜变量噪声两模型），所有零效应配置 Wilson 95% 上界最大 **3.7%**（α=0.01 参考 4.1%）≤5% → 据结果二选一选择**固化经验校准**（明确非解析 α 控制、top-up 非 alpha-spending，OBF/Pocock/Lan-DeMets 序贯设计留作 v6.x 候选）；主表 power ON/OFF：δ=0.20 为 63.5%/29.8%、δ=0.24 为 79.0%/53.0%；`--self-test` 10/10。`python/external_sim_bridge.py` 新增 `--thresholds-json`（11 阈值键严格校验 + 报告回显完整 `thresholds` 快照）与绝对/相对门禁拆分字段（保留 `gate_passed` 合取；新增 `absolute_health_gate_passed`/`relative_regression_gate_passed`/`gate_scope`/`gate_reasons_scope`）；`benchmarks/run_essence_wars_case_study.py` 控制场景更名 `control_identical_rules_absolute_health`（旧名 `control_same_rules` 不再作为现行场景名），报告如实呈现 control FAIL=abs FAIL/rel PASS、mode_switch PASS/abs PASS/rel PASS、policy_swap FAIL/abs PASS/rel FAIL。新增 `python/test_holdout_parity.py`（C++/Python 共享数组 parity、资格/终审边界、阈值快照、真实 C++ `--verify-patch` 报告复核）；C++ 导出 `summarize_paired_crn` 并新增阈值边界翻转单测（`ci_low>0.54`/`exploit>0.12`/`delta>0.08` 严格、`z>=2.0` 非严格、±1e-9 边界）；`test_cross_version_topup.py` 44 项 `[OK]` 断言全过。
   - **Replay 可信度**：bundle `determinism.thresholds` 完整记录 11 字段；外部 replay 与 C++ 路径均自动透传非默认阈值并回比快照（容差 `1e-9`）；新增可选 out-of-band provenance（GitHub OIDC artifact attestations；`provenance` 块纳入 `bundle_id`；`provenance-attach`、`verify-provenance` 退出 0/3/1、`replay --require-provenance`；本地无 `gh` 不阻塞 replay），`docs/REPLAY_PROVENANCE.md` + `docs/REPLAY_BUNDLE.md` + schema 同步，`test_replay_bundle.py` **96 checks**（含旧 v5.2.0 默认 5 键阈值快照被 v6 validator 拒绝的回归检查）。**诚实边界**：attestation 仅证明 bundle 字节来自该仓库 workflow，不证明门禁逻辑/引擎/补丁无误，不在 bundle 内嵌私钥或签名。
   - **CI 工程**：`.github/workflows/verideck-ci.yml` 4 jobs（双平台 quick + pip/CMake 缓存；nightly/手动全量含 `essence-wars==0.12.0`；C#/Go/Rust 模板真实编译 `scripts/ci_compile_templates.py`；GitHub OIDC provenance attestation + `gh attestation verify`/`verify-provenance`）；actions 升至 checkout@v7 / setup-python@v7 / setup-node@v7 / upload-artifact@v7 / cache@v6 / setup-dotnet@v6 / setup-go@v7 / actions-rust-lang/setup-rust-toolchain@v2 / actions/attest-build-provenance@v4；配套 `docs/CI.md`。本地仅静态 YAML/py_compile 与无工具链 SKIP 路径验证，真实编译与 attestation 以 GitHub 首跑为准并回填。
   - **SDK 认证**：`python/sim_protocol.py doctor` 增加 `compliant`、`protocol="verideck.sim.v1"`、`verdict="verideck.sim.v1 compliant"|"non-compliant"`、`certified_at`、`exit_code` 与 `robustness` 探针（未知 op + 畸形 JSON），新增 `--report-out`（Markdown）/`--badge-out`（SVG）/`--json-report`，退出码 0 合规/1 不合规/2 写入失败；`test_sim_protocol_certification.py` **52/52**；`docs/SDK_CERTIFICATION.md`、`docs/badges/verideck-sim-v1-compliant.svg`、`docs/examples/sdk_certification_report.md` 由真实 Node 模板与 Python SDK demo 运行生成。**诚实边界**：doctor 收紧默认合规口径（解未知 op/畸形 JSON 挂起崩溃现判不合规）属默认门禁行为变化，旧合规适配器可能变为不合规。
   - **第二真实引擎时间盒核实**：7 候选（Pokémon Showdown/OpenRA/Wesnoth/Freeciv/0 A.D./OpenTTD/OpenFront）无一同时满足 pip/npm 单文件+现成适配器+数值可 patch+宽松许可；如实记录负结果与降级替代（Essence-Wars 原生开关 + 自研 C++ 数值 patch），不硬凑第二引擎、不虚报集成。
   - **AutoBalance 性能**：`external_auto_balance.py` 持久命令键控池缓存（跨 Stage1→2→3）+ Stage-1 评估缓存；`SubprocessSimPool` 并行 worker spawn + `simulate_batch` 按 worker 连续分块直调（异常 join 后重抛不关闭池）。冻结 HEAD v5.2.0 隔离基线、3 reps 中位（workers=4）：mock **25.499→10.446 s（2.44×，逐位 diff=0）**；C++ 计算密集型 15.878→11.753 s（**1.35×**，未达 2× 如实列为次要结果）；微池构造 mock 2.88×/cpp 3.87×；`benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md` 与 `test_auto_balance_perf_parity.py`（pass=3）。**诚实边界**：逐位一致仅排除 `elapsed_s` 与 after-only 非统计新字段；剩余瓶颈为父进程序列化/C++ 对局计算。
   - **版本对齐与 SemVer 6.0.0 理由**：全仓 `6.0.0`，`cache_format_version` 保持 `4.1.0`。公共 API 边界见 `docs/NEXT_STEPS.md` §0（线协议+SDK / Replay schema / CLI 退出码 / doctor 认证契约 / 公开基准场景与报告字段 / verify 步骤）；三处不兼容变动：① Replay schema 要求 `determinism.thresholds` 全部 11 字段且 `additionalProperties:false`，v5.2.0 默认 5 键阈值快照（缺 6 个必填字段）的旧 bundle 校验不再通过；② 场景 key `control_same_rules` 无别名改名；③ `doctor` 新增 robustness 探针收紧默认合规口径。按 SemVer 2.0.0 §8 判定 **MAJOR**；统计阈值/门禁数值/线协议 required 字段未改。独立对抗审查与只读核实 round2 见 `docs/NEXT_STEPS.md` §5/§6。

## 安装

### 环境要求

- **Python ≥ 3.10**，依赖 `numpy>=1.24`、`scipy>=1.10`（`pip install .` 自动安装）。
- **C++ 引擎与 CTest 用例**（可选）：需要 CMake 与 C++20 编译器，见下方「快速开始」第 1 步；仅使用 Python CLI / 外部模拟器桥接时无需编译 C++。
- **Node.js**（可选）：仅运行 Node/TypeScript 外部模板时需要。

### 从源码安装（开发者推荐）

```bash
git clone https://github.com/sdg-28/verideck.git
cd verideck
pip install .
```

### 从 Git 直接安装

```bash
pip install git+https://github.com/sdg-28/verideck.git
```

### 验证安装

```bash
verideck version
verideck --help
```

从零编写外部模拟器前，可先用脚手架生成可运行的 starter（`--lang python|node`），再用 doctor 校验：

```bash
verideck init-adapter --lang python --out ./my-adapter
verideck doctor --cmd "python ./my-adapter/adapter_server.py"
```

默认不会覆盖已存在的 starter（加 `--force` 才覆写）；`--out` 指向已存在文件时退出码 2。

### 安装边界（如实说明）

- pip 包仅包含 Python CLI 与 Python 模块；C++ 二进制、SDK 模板、benchmark 脚本与规则样例随仓库 checkout 提供，不随 pip 包分发。
- 在未编译 C++ 的环境中，`verideck version` 对 `cpp_arena` 显示 `NOT_BUILT` 属正常；编译 C++ 后请在仓库 checkout 内运行。
- 对接任意外部战斗模拟器时，优先在仓库 checkout 下使用 `verideck doctor`、`verideck gate` 等子命令。

本项目以 **MIT License** 发布，详见 [`LICENSE`](LICENSE)；英文入口见 [`README.en.md`](README.en.md)，贡献指南见 [`CONTRIBUTING.md`](CONTRIBUTING.md)，安全策略见 [`SECURITY.md`](SECURITY.md)。

## 快速开始

### 1. 编译 C++ 引擎（含 `verideck_capi` 动态库）并运行 7 个子系统 CTest（54 组 Release 单元测试）

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
ctest --test-dir build --output-on-failure
```

### 2. 运行植入失衡回归基准套件（验证召回率、误报率与反例见证）

```bash
python benchmarks/run_regression_bench.py --cli ./build/verideck_cli --games 40 --iterations 25 --threads 4
```

### 3. 运行 CCG 完整审计 + 红队 PSRO + HTML 报告

```bash
./build/verideck_cli --rules rules/core_duel.card --games 120 --iterations 40 --threads 4 --red-team --psro-rounds 2 --out report_v310.json
python python/analyze_report.py report_v310.json --html report_v310.html --title "Core Duel v3.1.0"
```

### 4. 运行跨语言外部战斗服（C++20 / LoCM-1.2）、交互式 Web 工作台与全套基准

```bash
python python/table_patch_mapper.py --self-test
python examples/run_cpp_stdio_gate.py --workers 4 --out-json cpp_arena_gate.json
python benchmarks/run_locm_case_study.py --workers 4
python python/verideck_cli.py version
python python/verideck_cli.py gate --base-cmd "node examples/sdk_templates/node_stdio_server.mjs --synergy-mult 1.05" --patched-cmd "node examples/sdk_templates/node_stdio_server.mjs --synergy-mult 2.40" --workers 4 --out-pr-md node_pr.md
python python/external_auto_balance.py --self-test-3d --workers 4
python benchmarks/run_gate_ablation_bench.py --seeds 5 --workers 4
python benchmarks/run_live_combat_drill.py --workers 4
python python/workbench.py --port 8765
python python/workbench_generator.py --self-test --out workbench_demo.html
python sdk/python/verideck_sdk.py --self-test
node sdk/node/verideck_sdk.mjs --self-test
python benchmarks/run_historical_patch_replay.py --self-test
python benchmarks/run_historical_patch_replay.py --workers 2   # full run -> canonical H1+H4 report (written only if acceptance passes); --smoke -> build/ only
python benchmarks/run_search_algo_bench.py --trials 25 --budget 640
python benchmarks/run_real_dataset_bench.py
```

### 5. 运行 `--verify-patch` CI 数值回归门禁（退出码 `0` PASS / `2` FAIL）

```bash
./build/verideck_cli --rules rules/core_duel.card --verify-patch patch.json --games 60 --iterations 25 --threads 4 --seed 24001 --out patch_verify.json
python python/analyze_report.py patch_verify.json --html patch_diff.html
```

### 6. 运行三阶段防过拟合多目标自动调平 & 跨规则启发式自动蒸馏

```bash
python python/auto_balance.py --cli ./build/verideck_cli --rules rules/core_duel.card --top-cards 2 --games 40 --iterations 25 --threads 4 --train-seed 241001 --holdout-seed 249009 --out-patch recommended_patch.json --out-html recommended_patch.html

# 跨规则启发式自动蒸馏（零 PyTorch，纯 SciPy L-BFGS-B + 独立种子 CRN 镜像 A/B 门禁）
python python/distill_heuristic.py --cli ./build/verideck_cli --rules rules/core_duel.card --out core_duel_weights.json --games 120 --iterations 30 --ab-games 100 --ab-iterations 30 --threads 4
```

### 7. 导入外部对局 CSV 基准并生成审计报告

```bash
python examples/import_external_csv.py examples/locm_archetype_matches.csv --out locm_telemetry.json
python python/analyze_report.py locm_telemetry.json --html locm_report.html
```

### 7.1 真实开源引擎接入实跑：Essence-Wars 0.12.0（v5.0.0）

```bash
python -m pip install "essence-wars==0.12.0"
python examples/essence_wars_stdio_server.py --self-test
python examples/essence_wars_stdio_server.py --calibrate
python python/verideck_cli.py doctor --cmd "python examples/essence_wars_stdio_server.py --serve"
python benchmarks/run_essence_wars_case_study.py --self-test   # ~25s 快速完整性检查
python benchmarks/run_essence_wars_case_study.py --workers 2   # 全量 -> benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md（~3 分钟，含方向 E top-up）
```

### 7.2 发布前一键回归（v6.0.0：跨平台 Python 执行图 + PowerShell 薄封装）

```bash
# 跨平台（Linux/macOS/Windows 同一执行图，CI 亦调用它）——快速档 39 步（含 3 个 Essence-Wars 步骤；CI 用 --skip-essence-wars 为 36 步 + 全新 build/ 触发的条件步骤 cmake-configure）/ 全量 47 步
python scripts/verify_release.py --quick
python scripts/verify_release.py                       # 全量：追加工作台 live、8 场景回归、5-seed 消融、LoCM、实战演练、历史回放、Essence-Wars 案例、Power Calibration 并重生成 canonical 报告
python scripts/verify_release.py --list --quick        # 只打印执行图，不执行
python python/check_utf8.py                            # 全仓 UTF-8 / U+FFFD / BOM / JSON 严格检查（亦为 verify 第 1 步）
# Windows PowerShell 兼容入口（薄封装，参数原样转发到 verify_release.py；-Quick/-List/-SkipCanonical/-SkipEssenceWars/...）
pwsh scripts/verify_release.ps1 -Quick
```

### 7.3 可重放 Replay Bundle + 可选 Provenance + SDK 认证 + 性能（v6.0.0）

```bash
# 门禁运行时直接产出 bundle（同时把轻量 replay 元数据块挂到 report JSON 与 HTML 06 区块）
python python/external_sim_bridge.py \
  --base-cmd "python examples/mock_stdio_combat_server.py --serve --label base" \
  --patched-cmd "python examples/mock_stdio_combat_server.py --serve --label clean" \
  --seed 35001 --pop-size 6 --generations 1 --psro-rounds 1 --holdout-pairs 4 \
  --out-json report.json --replay-bundle-out bundle.json
python python/replay_bundle.py validate bundle.json     # schema + bundle_id 摘要校验
python python/replay_bundle.py replay bundle.json --out replay_result.json   # 重建同一门禁调用并逐字段/见证/退出码比对（0 一致 / 2 不一致 / 1 错误）
python python/replay_bundle.py verify-provenance bundle.json   # 0 已验证 / 3 跳过（无 gh/无记录）/ 1 失败；本地无 gh 不阻塞 replay
python python/verideck_cli.py replay replay bundle.json # 统一 CLI 入口
python python/test_replay_bundle.py                     # 108 项检查（阈值全透传/非默认阈值 e2e + provenance + external 端到端 + C++ thresholds 回写/live replay）
python python/replay_bundle.py provenance-attach bundle.json --provenance-scheme github-artifact-attestation --attestation-file <expected.jsonl>   # 可选：附加外部 attestation 记录（详见 docs/REPLAY_PROVENANCE.md）
# 非默认阈值透传示例
echo '{"cross_version_ci_threshold": 0.50, "max_otk_rate": 0.25}' > thresholds.json
python python/external_sim_bridge.py --thresholds-json thresholds.json ...  # 生效阈值写入报告并随 bundle 重放
# 统计功效标定（Null FPR / 多模型 power）：38 个零效应臂、40,000 zero-effect reps + 多 p0/anchor/两生成模型矩阵
python benchmarks/run_power_calibration.py --self-test   # 10/10
python benchmarks/run_power_calibration.py               # 全量 ~7s -> 控制台表；报告见 benchmarks/POWER_CALIBRATION_REPORT.md
# SDK 协议合规认证（报告 + SVG 徽章）
python python/sim_protocol.py --cmd "node examples/sdk_templates/node_stdio_server.mjs" \
  --report-out build/cert_report.md --badge-out build/cert_badge.svg --json-report build/cert.json
# 性能基准（冻结 v5.2.0 基线 vs 当前树；mock 2.44× / C++ 1.35×；逐位一致 diff=0）
python benchmarks/run_auto_balance_speedup.py --reps 3 --workloads mock,cpp --micro-pool-reps 5
python python/test_auto_balance_perf_parity.py
```

规范与诚实边界见 `docs/REPLAY_BUNDLE.md`、`docs/REPLAY_PROVENANCE.md`、`docs/SDK_CERTIFICATION.md`、`docs/CI.md`；功率标定实测与局限见 `benchmarks/POWER_CALIBRATION_REPORT.md`；性能报告见 `benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md`。

### 8. 运行五子棋连珠引擎或规则扫描

```bash
./build/verideck_cli --engine gomoku --board-size 9 --gomoku-renju --games 60 --iterations 30 --threads 4 --out gomoku_v303.json
python python/analyze_report.py gomoku_v303.json --html gomoku_v303.html --title "Gomoku 9x9 Renju"

./build/verideck_cli --rules rules/experiments/exp_shadowverse.card --games 200 --iterations 30 --threads 4 --sweep-rule evolve_unlock_turn:3,4,5,6 --out sv_rule_sweep.json
python python/analyze_report.py sv_rule_sweep.json
```

## 版本里程碑

- [x] **v0.1 ~ v1.4**：零分配 C++20 状态机、声明式 `.card` DSL、6 款主流卡牌规则原型、规则归一化启发式与相位精确跳费、双轨消融与双管线 1D 扫描（22 组单测）
- [x] **v2.0 ~ v2.1**：通用 `TwoPlayerGame` 底座、五子棋/连珠引擎、外部遥测协议 `verideck.telemetry.v1`、Home-Advantage BT-MM、座位均衡 EB、$\alpha$-Rank、BH-FDR 与 3 张外部离线 SVG（28 组单测）
- [x] **v2.2 + Phase A**：`HasRolloutPolicy` 战术 Rollout、信念加权确定化、LCB 根选择、GRAVE 同边校验、BH-FDR 门控与对称棋类模式（30 组单测）
- [x] **v2.3.1**：真 QD 2D MAP-Elites（卡组均费分箱 + 跨代直接对抗 + 父母反哺）、Stage 1 MCTS 精排 + Stage 2a/2b 隔离偏置红队 PSRO 闭环、终态矩阵 JSON 导出与连珠残局全禁手防护（32 组单测）
- [x] **v2.4.0 ~ v2.4.1**：`--verify-patch` C++20 原生 CI 回归门禁（严格白名单/Unicode/终态残余可利用度/`UNCOUNTERED_THREAT` 门禁/`--baseline-cache` 2× 提速）、`auto_balance.py` 单卡+规则联合搜索与 Step 3b 无偏最终确认、外部 CSV/JSONL 转换适配器与小样本 `UNDERPOWERED` 修复（35 组单测）
- [x] **v2.5.0 ~ v2.5.1**：零堆分配持续光环 + 隐藏信息安全奥秘窗口（`pending_destroy` 修复光环免疫消灭/剧毒、`determinize`/`determinize_belief` 联合重采样隐藏奥秘、反制短路防连烧、Rollout 斩杀受奥秘门控）+ 共享 `mini_json.hpp` + `--weights` 全管线透传与缓存指纹 + 按对局等权启发式蒸馏与配对 CRN A/B 检验（39 组单测）
- [x] **v2.6.0**：热路径 `SmallVector<Action, 48>` 零堆分配 + 同回合 MCTS 子树复用与 `--benchmark-mcts` 压测 + 7 规则跨游戏基准套件 `benchmarks/run_suite.py`（Markdown 报告 + 离线 SVG 看板；41 组 Release `-Werror` 单测零警告全通过）
- [x] **v3.0.0 ~ v3.0.3**：跨平台 C ABI (`verideck_capi`) + 零依赖 Python `ctypes` 绑定 (`python/verideck_py.py`) + GitHub Actions 双平台 CI + 10 规则基准套件（默认 80 iters）与 6 游戏 1,200 局配对 CRN 消融 + 直接调用生产求解器的外部基准（循环赛 WR RMSE 与全矩阵 Pairwise RMSE 双指标对齐）+ 终版审查收口（46 组 Release `-Werror` 单测全通过）
- [x] **v3.1.0 ~ v3.1.1**：战略聚焦**自动化平衡回归测试（Automated Balance Regression Testing）**——修复基线缓存跨规则污染（`database_fingerprint` FNV-1a 全量规则/字节码内容指纹 + 引擎/缓存版本强校验）、升级逐卡配对显著性门控（含跨零翻转保护与全池多重检验防误报）、补齐红队可复现反例见证（`witness_seed`/`br_deck`/`replay_log` + HTML 04 节渲染）与经验可利用度明确口径、支持 `patch.json` 自定义 `loss_weights`、强制 `auto_balance.py` 独立最终复测、升级 CI 为正反例红队+缓存隔离门禁、新增 8 场景植入失衡回归基准（含严格归因校验）；**49 组 Release `-Werror` 单测零警告全通过**
- [x] **v3.2.0 ~ v3.3.1**：跨版本 CRN 反事实 Meta Break 门禁 + PSRO 终态熵同步 + 垄断级 Meta 熵崩塌门禁 + 8 场景回归基准 **8/8 全绿（Recall `5/5 = 100.0%`, FPR `0/3 = 0.0%`）**；零 DSL 跨语言 **`SubprocessSimAdapter`**（异步 `stderr` 防死锁 + RPC 超时熔断）、**多目标 Pareto 自动调平**（`auto_balance.py` Loss × EditCost 合规前沿）与双向数值表 `table_patch_mapper.py`；**625 场小空间 vs 高维（`C(24,6)=134,596`）相变搜索基准**（`MAP-Elites + Adaptive Stage-2a` 高维 `22.0%` Recall / `11.6%` Exploit 全算法第一、`S5` 达 `24.0%` 为 Plain GA 的 3.0×）；**51 组 Release `-Werror` 单测零警告全通过**
- [x] **v3.4.0**：独立编译零依赖 **C++20 2D 站位战术竞技场外部战斗服**（`verideck_cpp_arena_demo`，实测跨进程管道吞吐 **`5,066 matches/sec`**，反事实跨版本门禁 `z=10.00`）；**双分路 LoCM-1.2 4 场景外部案例**（补齐固定种子 CRN 先手/节奏探针，实测 **Recall `3/3 (100%)` / FPR `0/1 (0%)`**）；**多届 FIDE Candidates 2022 + 2024（112 盘官赛，`N=56` 异色复赛）真实基准** + 零参数 **Fisher 信息 James-Stein 经验贝叶斯收缩**（`Seat-Balanced EB Brier 0.1267`，相对 `Raw H2H` 95% Bootstrap CI `[-0.1313, -0.0136]` 统计显著）；**零依赖实时 Web 策划工作台 (`python/workbench.py`)** + 离线单文件工作台生成器 (`python/workbench_generator.py`) 全量接入双平台 CI
- [x] **v3.5.0**：**多进程持久管道池 (`SubprocessSimPool`) + 零胶水 CI CLI**（整代批量 `simulate_batch` 实测 `4w vs 1w` 加速 **`3.33×`** 且 100% 比特级一致，退出码 `0`/`2`）；C++/Python 两侧 Cross-Version Stage-2a 升级合取目标 `min(wr - 0.5, diff)` + 非镜像条件分布 + 全 MAP-Elites 归档筛选（LoCM-1.2 3 种子 × 4 场景 **12/12 全绿**）；**3 届 168 盘 FIDE 真实公开赛基准 (`N_test=84`)**（`SeatEB Brier 0.1294` vs `RawH2H 0.2113`，95% Bootstrap CI `[-0.1309, -0.0364]` 强显著）；实时工作台 **Panel 05 外部 JSON-Stdio 引擎门禁**与 MinGW 同架构 `libwinpthread-1.dll` 自动部署（无 MinGW PATH 原生 PowerShell 全栈通绿；**52 组 Release `-Werror` 单测零警告全通过**）
- [x] **v3.6.0**：**双生反事实见证回放 (`cross_version.witness`) & C++/Python 非镜像跨版本对齐**（同种子并排录制 Baseline vs Patched 回放与 `CAUSAL FLIP` 判定，贯通 C++ CLI / `external_sim_bridge.py` / `analyze_report.py` / 实时与离线双工作台）；**GitHub PR 平衡审计报告生成器 (`python/pr_comment.py`)** 与 `$GITHUB_STEP_SUMMARY` CI 接入；**通用外部引擎连续/离散多目标自动调平 (`python/external_auto_balance.py`)**（基线缓存跨版本修复 + LHS/指标解耦交叉/CMA 混合模因 ES + 3 种子防过拟合，实测 `19.78s` 联合修复双漏洞 C++20 竞技场至 `Gate=PASS`、`Loss -2.6548`）；**53 组 Release `-Werror` 单测 + 23 个 Python 脚本 + 8/8 C++ 回归基准 (`Mean 6.84s`) + 4/4 LoCM 案例全绿封版**
- [x] **v3.7.0**：**120 场多种子配对门禁消融基准 (`benchmarks/run_gate_ablation_bench.py`)**（Full Gate Recall **`19/20 = 95.0%`**, FPR **`0/10 = 0.0%`** vs 无跨版本 `IntraOnly` **`35.0%`**）；**C++20 5D 竞技场 + 零依赖高斯 `RbfSurrogate` 代理辅助高维调平**（2D 终态 Loss `-2.9137` / `Exploit=0.0%`、3D 终态 Loss `-2.6434` / `P0=50.0%` / `Gate=PASS`）+ **工作台 Panel 05 一键修复**；**开源 CI 封装**（`pyproject.toml` + 统一 `verideck` CLI + 防注入 `action.yml` + Node/C#/Rust/Go 4 语言 SDK 模板）；**3/3 场端到端实战演练全绿**（`78.11s`，覆盖 C++20 CCG、C++20 5D、LoCM-1.2 与实机 Node.js ES-Module 服务，**53 组 C++ 单测 + 26 个 Python 脚本原生 PowerShell 全绿**）
- [x] **v3.7.1 ~ v4.2.0**：7 子系统 CTest + 盲测泛化/跨品类盲测 + 两阶段自适应 CI（`fast_ci`→`thorough`）+ 3 品类 30 场景零调参盲测（`adaptive` Recall `24/24`、FPR `0/6`）+ `verideck.project.v1` 统一配置 + 冻结 `verideck.sim.v1` Schema/Doctor + 决策优先双工作台 + 双语言零依赖 SDK（含 Node/Python `--self-test`）+ 历史经典补丁回放（Recall `5/5`、FPR `0/1`）与 provenance 修正 + `--smoke` 报告隔离（详见各版本条目 15–19 与 `docs/HANDOVER.md`）
- [x] **v5.0.0**：**首个非自研真实开源引擎接入案例（Essence-Wars 0.12.0，MIT）**——`examples/essence_wars_stdio_server.py` 零核心改动接入 `verideck.sim.v1`（12 真实牌组 catalog、`--calibrate` 可复现的实测 `axes`、pin 版本护栏）；`verideck doctor` 6/6 PASS；`verideck.telemetry.v1` 真实牌组审计揭示 55.7–61.9 pp 真实失衡；三场景真实门禁如实报告（control `UNCOUNTERED_THREAT` FAIL / 规则模式切换 `PASS` 且记录 v4.x 假阴性发现 / bot 策略切换 `Cross-Version Meta Break` FAIL 含双生见证）；文档 `docs/ESSENCE_WARS_INTEGRATION.md` 与报告 `benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md`；全仓版本对齐 `5.0.0`（v5.1.0 已对齐 `5.1.0`）
- [x] **v5.1.0**：**方向 E Sequential Power-Aware Cross-Version Top-up**（`ci_low∈[0.42,0.54]` 单冠军一次性增补至 96 对池化重算，C++/Python 同步，不放松 0.54；新增阈值字段/审计字段/CLI 开关/54 组单测）+ 方向 A（Node SDK 导出 `validateMatchResult`、模板复用、`sim_protocol --check-templates` 4 模板↔schema 静态断言）+ 方向 D（`--report-out` `~` 展开、适配器 `seed_str` 与 random 确定性自测）+ 方向 B（`scripts/verify_release.ps1` 一键回归、CI 新增步骤；远端 CI 因无 remote 未实跑如实披露）；SemVer MINOR；全仓版本对齐 `5.1.0`
- [x] **v5.2.0（产品里程碑 v6.0-alpha 可信交付层，SemVer MINOR）**：**Replay Bundle `verideck.replay.v1`**（schema/生成器/校验/一键重放/HTML 区块/external 与 C++ 双路径/45 项测试/规范文档，不改既有统计数值）+ **跨平台发布回归**（`scripts/verify_release.py` 统一执行图、`.ps1` 薄封装、`check_utf8.py`）+ **CI 重写与 GitHub 首次实跑**（`sdg-28/verideck` public，ubuntu-latest + windows-latest 同图，修复 `analyze_report.py` 既有 `NameError`）+ **Power Calibration 基准**（`benchmarks/POWER_CALIBRATION_REPORT.md`，2,000 次零效应蒙特卡洛）+ 全仓版本对齐 `5.2.0`；核实报告与对抗审查记录见 `docs/NEXT_STEPS.md`
- [x] **v6.0.0（统计可信层 + Replay 可信度 + CI 工程 + SDK 认证 + 性能 + 版本收口，SemVer MAJOR）**：见条目 23——扩大 Null FPR/power calibration（38 零效应臂、40,000 reps，Wilson 上界 ≤3.7% → 固化经验校准，非解析 α 控制）；C++/Python holdout parity 逐字段测试 + 0.54/0.08/0.12/z=2.0 边界翻转测试；`control_same_rules` → `control_identical_rules_absolute_health` 并拆分绝对/相对门禁字段；Replay 11 阈值透传 + 可选 provenance（96 checks）；CI 4 jobs（双平台 quick、nightly/手动全量、C#/Go/Rust 模板真编译、provenance attestation）；SDK `verideck.sim.v1 compliant` 认证报告/SVG 徽章（52/52）；auto_balance 持久池缓存 + 并行 spawn/chunk（mock 2.44×/C++ 1.35×，逐位 diff=0）；全仓版本对齐 `6.0.0`、canonical 报告重生成、本地全量 verify 45/45 PASS；独立对抗审查 Wave1/Wave2 与只读核实 round1/round2 见 `docs/NEXT_STEPS.md` §5/§6
- [x] **v6.1.0（开源采用层 + 首用体验 + 技术遗留收口，SemVer MINOR）**：见条目 24 / `docs/NEXT_STEPS.md` v6.1.0 节——MIT LICENSE + PEP 639 元数据 + badges + 英文 README + CONTRIBUTING/SECURITY/issue 模板；干净 venv `pip install .` / `pip install git+https://github.com/sdg-28/verideck.git` 实测 + `verideck version`/`--help`；`verideck init-adapter` Python/Node 脚手架（39 checks）；C++ `verify-patch` 报告回写 11 字段 thresholds 块（回放 108 checks，旧二进制缺块 `thresholds_checked=False`）；C++/Python 性能 v6.1 复测 Mock 2.15× / C++ 1.54×（profile 更正瓶颈为同步 JSON-Lines 逐场 RPC，未实现批量协议，如实未达 2×）；α-spending 仅评估文档不实现（默认行为/既有测试不变）；全仓版本 `6.1.0`、`verify_release.py` 新增 `verideck-cli-scaffold-tests` 步（全量 46 步 / quick 38 步 / skip-EW 35 步）
- [x] **v6.2.0（批量 JSON-Lines RPC + 能力协商，SemVer MINOR）**：见 `docs/NEXT_STEPS.md` v6.2.0 节与 `docs/ROADMAP_V7.md`——`info.capabilities` opt-in + 64 局子批 + 300s 超时上限 + 严格响应校验，legacy 适配器零改动回退；C++ arena / mock / LoCM / Essence-Wars / 双 SDK 参考服务端支持批量保序；新增 `batch-rpc-tests`（`python/test_batch_rpc.py` 41 checks，全量 47 步 / quick 39 步 / skip-EW 36 步）；清洁 3-rep 实测 C++ **2.85×** / Mock **3.15×**，逐位一致；路线图 `docs/ROADMAP_V7.md` 规划下一阶段（可选 α-spending + 采用/真实引擎验证轨）
