# VeriDeck v3.7.0 工程与科研推进规划（Roadmap & Live Combat Drill Plan）

**基线版本**：v3.6.0（53 组 C++20 单测 + 23 个 Python 脚本 + 8/8 C++ 回归基准 + 4/4 LoCM + 3 届 168 盘 FIDE + 双生反事实见证 + 2D 外部自动调平全绿）  
**目标版本**：**v3.7.0**（科研实证校准 + 高维代理辅助自动调平 + 开源基础设施封装 + 多语言接入模板 + 端到端实战演练）  
**制定日期**：2026-12-25

---

## 一、目标总览

v3.7.0 同步推进**科研硬核可信度（路线 A）**、**开源 CI/CD 基础设施与多语言接入生态（路线 B）**以及**模拟真实研发事故的端到端实战演练（Live Combat Drills）**，形成 4 大可独立验收的交付支柱：

| 支柱 | 核心交付物 | 验收硬门禁 |
| :--- | :--- | :--- |
| **Pillar 1：多种子门禁校准与组件消融基准** | `benchmarks/run_gate_ablation_bench.py` → `benchmarks/GATE_ABLATION_REPORT.md` | 多随机种子 × 多场景对比 4 组消融门禁变体（去跨版本 / 允许镜像 / 纯 diff 选冠 / VeriDeck 完整门禁），产出 Recall/FPR 95% Wilson CI 与论文级 LaTeX 表 |
| **Pillar 2：RBF 代理辅助高维外部调平 + 工作台 Panel 05 一键修复** | `examples/cpp_stdio_arena/arena_server.cpp`（扩展至 5D 连续参数）、`python/external_auto_balance.py`（RBF 代理辅助 + 多维度联合调参 + 角色/节奏目标）、`python/workbench.py`（Panel 05 白名单一键自动修复 API） | 在编译期 C++20 5D 竞技场上实测黑盒同时修复多参数失衡（含跨版本镜像坍塌 + 先手偏移 + 坦度溢出），通过独立 Hold-out 与无偏 Final Confirm (`Gate=PASS`)，工作台 `--self-test` 全绿 |
| **Pillar 3：开源基础设施封装与多语言接入模板** | `pyproject.toml`、`python/verideck_cli.py`（统一 `verideck` CLI）、`action.yml`（可复用 GitHub Composite Action）、`examples/sdk_templates/`（C#/Unity、Rust、Go、Node.js JSON-Stdio 无头模板） | 本地安装/运行统一 `verideck` CLI 全部子命令通过；本机已安装运行时的多语言模板执行实机 JSON-Stdio 端到端门禁测试 |
| **Pillar 4：真实研发场景实战演练（Live Combat Drills）** | `benchmarks/run_live_combat_drill.py` → `benchmarks/LIVE_COMBAT_DRILL_REPORT.md` | 3 组真实事故全链路闭环实战演练 100% PASS：（1）CCG 策划 CSV 改坏数值 → CI 阻断 + PR 报告 → 修复回写复测通过；（2）C++20 5D 多漏洞事故 → 零胶水拦截 + 双生见证 → RBF 自动修复复测通过；（3）LoCM-1.2 多补丁发版列车经统一 `verideck` CLI 精准放行/拦截 |

---

## 二、分步实施计划

### Step 1：扩展 C++20 竞技场至 5D 参数 + RBF 代理辅助高维外部调平 + 工作台 Panel 05 闭环
1. **`examples/cpp_stdio_arena/arena_server.cpp`**：
   - 在保持原有 `--sniper-chrono-mult` 与 `--p0-speed-bonus` 向后兼容的基础上，新增 3 个带有限性/合法范围校验的平衡旋钮：
     - `--vanguard-hp-scale`（默认 `1.0`，前排坦克生命倍率）
     - `--skirmisher-atk-scale`（默认 `1.0`，中排战士攻击倍率）
     - `--medic-heal-scale`（默认 `1.0`，治疗辅助回复倍率）
   - 保持 `-Wall -Wextra -Wpedantic` 零警告与确定性回放。
2. **`python/external_auto_balance.py`**：
   - 新增零额外依赖的 **Ridge 正则化高斯 RBF 代理模型（`RbfSurrogate`）**：基于已评估样本在归一化 `[0, 1]^d` 空间拟合代理曲面与局部距离不确定度，每代对 `64` 个候选做 LCB（Lower Confidence Bound）预筛选，挑出高潜力候选与指标解耦交叉候选一并送入真实 `SubprocessSimPool`，大幅提升 3D–8D 连续/离散混合空间收敛效率。
   - 新增 `--surrogate`（默认开启，支持 `--no-surrogate` 做消融对比）与 `--out-workbench` 一键产出最终确认离线工作台。
   - 保留 2D 快速 `--self-test`，新增 `--self-test-5d` 验证 3–5 维联合黑盒修复。
3. **`python/workbench.py`**：
   - 在 Panel 05 新增严格白名单接口 `POST /api/external_autobalance` 与前端 **Auto-Repair External Bug** 按钮，允许策划一键调用 `external_auto_balance.py` 修复外部 C++20 竞技场漏洞并即时渲染修复参数、Pareto 前沿与 Final Confirm 门禁结果。

### Step 2：多种子门禁校准与组件消融基准（`benchmarks/run_gate_ablation_bench.py`）
- 在 `python/external_sim_bridge.py` 中暴露干净的门禁消融配置开关（`GateAblationConfig`：默认全开，不改变默认生产行为）：
  - `enable_cross_version: bool = True`
  - `enable_non_mirror: bool = True`
  - `use_conjunction_stage2a: bool = True`
  - `screen_map_elites_archive: bool = True`
- 构建 `benchmarks/run_gate_ablation_bench.py`：
  - 跨 **多随机种子（默认 5 种子，可配置 `--seeds`）** × **6 类实战场景**（C++20 竞技场 Clean / Synergy Exploit / Seat Skew；LoCM-1.2 Clean / Broken Item / Broken Burn = **30 次完整门禁评测/变体**），横向对比 4 组门禁变体：
    1. `V0_IntraOnly`（无 Cross-Version）
    2. `V1_CV_Mirror`（有 Cross-Version，但允许自镜像）
    3. `V2_CV_DiffOnly`（非镜像，但 Stage-2a 仅按 `diff` 选冠且不扫 MAP-Elites 归档）
    4. `V3_VeriDeck_Full`（完整 v3.7.0 门禁）
  - 输出汇总 Recall（含 95% Wilson CI）、FPR（含 95% Wilson CI）、各漏洞类别召回明细与论文级 LaTeX 表格至 `benchmarks/GATE_ABLATION_REPORT.md`。

### Step 3：开源基础设施封装与多语言 SDK 模板
1. **`pyproject.toml` + `python/verideck_cli.py`**：
   - 提供标准 Python 包配置与统一命令行入口 `verideck`（子命令：`gate` / `autobalance` / `pr-comment` / `workbench` / `table` / `bench` / `drill`），兼容直接 `python python/verideck_cli.py ...` 与 `pip install -e .`。
2. **`action.yml`**：
   - 标准 GitHub Composite Action，支持 `mode: external | ccg`，自动拉起门禁、输出 `gate_passed` / `report_json` / `pr_markdown` / `workbench_html` 并将 PR 审计写入 `$GITHUB_STEP_SUMMARY`。
3. **`examples/sdk_templates/`**：
   - 提供可直接拷贝接入的 4 种语言最小 JSON-Stdio 无头战斗服模板：
     - `examples/sdk_templates/node_stdio_server.mjs`（Node.js 零依赖，若本机已安装 Node 将执行真实端到端门禁测试）
     - `examples/sdk_templates/UnityHeadlessServer.cs`（Unity / C# `.NET` 无头模板）
     - `examples/sdk_templates/rust_stdio_server.rs`（Rust 零外部 crate 模板）
     - `examples/sdk_templates/go_stdio_server.go`（Go stdlib 模板）

### Step 4：端到端真实研发事故实战演练（`benchmarks/run_live_combat_drill.py`）
- **Drill 1（CCG 策划表改坏 → 门禁阻断 → PR 审计 → 修复回写 → 复测通过）**：
  - 全自动执行：`extract-dsl` 导出 CSV → 模拟策划把 `Iron Squire` 改成 1 费 6/6 → `table_patch_mapper diff` 生成 `patch.json` → C++ `verideck_cli --verify-patch` 精准拦截（`exit 2` + 双生见证）→ `pr_comment.py` 生成 PR 阻断评论 → 修正 CSV 为合理微调 → 复测 `PASS (exit 0)`。
- **Drill 2（C++20 5D 外部战斗服多漏洞事故 → 零胶水拦截 → RBF 代理自动修复 → 终态复测通过）**：
  - 植入三重复合失衡（`sniper_chrono_mult=2.35` + `p0_speed_bonus=0.35` + `vanguard_hp_scale=1.60`）→ 零胶水 CLI 拦截（`exit 2` + `CAUSAL FLIP` 双生见证）→ `external_auto_balance.py`（RBF 代理辅助 ES）联合修复 3 个维度 → 独立 Final Confirm `PASS (exit 0)` + 导出 PR Markdown 与离线工作台 HTML。
- **Drill 3（LoCM-1.2 多补丁发版列车 + 统一 `verideck` CLI + 多语言模板实机测试）**：
  - 通过统一 `verideck gate` 依次审计 `clean_patch`（`exit 0`）与 `broken_item` / `broken_burn`（`exit 2` + `CAUSAL FLIP`），并实测已安装运行时的多语言 SDK 模板。
- 生成完整实战报告 `benchmarks/LIVE_COMBAT_DRILL_REPORT.md`。

### Step 5：自我对抗性审查、修复与全栈封版
- 完成全部实现后，执行一轮完整的自我对抗性代码与统计审查（边界输入、并发、数值稳定、跨平台路径、CI 配置、无脏文件残留），修复发现的所有问题，在**原生 Windows PowerShell（零 MinGW PATH）**下跑通全量 53+ C++ 单测、全部 Python 自测、门禁消融基准与 3 场实战演练，回填全部实测数据至 `README.md`、`docs/HANDOVER.md` 与 `docs/EXTERNAL_PROTOCOL.md`。
