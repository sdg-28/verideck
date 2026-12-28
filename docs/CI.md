# VeriDeck CI 说明（v6.0.0 工程）

> 工作流文件：`.github/workflows/verideck-ci.yml`；模板编译脚本：`scripts/ci_compile_templates.py`。
> 本文档记录触发器、job 划分、缓存策略、Action 版本与本地/CI 验证边界。

## 1. 触发器

| 事件 | 行为 |
| --- | --- |
| `push`（`main`/`master`、tag `v*`） | 快速 `release-verify` + `provenance-attest` |
| `pull_request`（`main`/`master`） | 只跑快速 `release-verify`（`provenance-attest` 跳过，避免写权限/OIDC 问题） |
| `workflow_dispatch` | 带 `full` 布尔输入（默认 `false`）：`false` → 快速 job；`true` → 追加全量 `release-verify-full`；`provenance-attest` 始终跑 |
| `schedule` cron `17 18 * * *` | 每日 18:17 UTC（北京时间次日 02:17，低峰）：全量 `release-verify-full` + `provenance-attest` |

全量 job 的门禁条件：

```yaml
if: github.event_name == 'schedule' || (github.event_name == 'workflow_dispatch' && github.event.inputs.full == 'true')
```

即：**不在每次 push/PR 上跑全量**；仅 nightly 或手动勾选 `full=true` 时执行。

## 2. Jobs

### 2.1 `release-verify`（快速回归，双平台矩阵）

- `runs-on`: `ubuntu-latest` + `windows-latest`（`fail-fast: false`），`timeout-minutes: 20`。
- 步骤：checkout → setup-python（3.11，pip 缓存）→ setup-node（22）→ 安装 `python/requirements.txt` → 恢复 CMake 缓存 → `python python/check_utf8.py` → `python scripts/verify_release.py --quick --skip-essence-wars` → 上传 `build/release_verify/`（artifact 保留 30 天）。
- 与 v6.0.0 一致：快速 job 不安装 Essence-Wars，不跑慢速基准（全量 job 在 nightly/manual 单独安装并运行）。

### 2.2 `release-verify-full`（全量回归，仅 ubuntu-latest）

- `runs-on: ubuntu-latest`，`timeout-minutes: 55`。
- 安装：`python -m pip install -r python/requirements.txt` + `python -m pip install "essence-wars==0.12.0"`（pin 版本；PyPI 0.12.0 提供 cp311 manylinux x86_64 wheel，可在 ubuntu/py3.11 安装）。
- 执行：`python scripts/verify_release.py --skip-canonical`（**不传** `--quick`、**不传** `--skip-essence-wars`）。
- 上传 `build/release_verify/`（含 `summary.json` 与各步骤日志），artifact 名带 `${{ github.run_id }}` 避免重名覆盖，保留 30 天。

**为什么用 `--skip-canonical`（诚实说明）**：全量模式默认会把慢速基准的结果重生成到仓库内已跟踪的 canonical 报告 Markdown（如 `benchmarks/REGRESSION_BENCHMARK_REPORT.md`、`LOCM_CASE_STUDY_REPORT.md` 等）。在 CI 干净检出上写这些文件属于对工作树的副作用，且基准结果存在运行间非确定性；`--skip-canonical` 下所有慢速基准**仍然执行**，仅把输出重定向到日志目录，保持检出干净。Essence-Wars 适配器自测、doctor 与案例全量步骤不受 `--skip-canonical` 影响，照常运行。

- 平台选择理由：全量 job 只跑 ubuntu。慢速基准（回归/消融/LoCM/实战演练/历史回放/EW 案例/功率校准）主要为 Python 计算，双平台边际收益低而成本/耗时翻倍；快速 job 已覆盖双平台 C++ 构建与跨平台回归。

### 2.3 `template-compile`（C#/Go/Rust 模板真编译 + 协议 doctor，仅 ubuntu-latest）

- `runs-on: ubuntu-latest`，`timeout-minutes: 25`。
- 工具链：`setup-dotnet`（.NET 8.0.x LTS）、`setup-go`（1.26）、`actions-rust-lang/setup-rust-toolchain`（stable）；Python 装 `requirements.txt`（doctor 依赖 numpy）。
- 执行 `python scripts/ci_compile_templates.py`：
  1. **C#**：在 `build/template_binaries/csharp/` 生成临时 `csproj`（net8.0、`Nullable enable`、仅包含模板源码，无 NuGet 依赖），`dotnet build -c Release`；产物 `UnityHeadlessServer.dll` 由 `dotnet <dll>` 启动跑 doctor。模板为纯 .NET（`System.Text.Json`），**不引用 UnityEngine**。
  2. **Go**：`go build -o build/template_binaries/go_arena examples/sdk_templates/go_stdio_server.go`，产物直接跑 doctor。
  3. **Rust**：`rustc -O examples/sdk_templates/rust_stdio_server.rs -o build/template_binaries/rust_arena`，产物直接跑 doctor。
  4. 静态一致性：`python python/sim_protocol.py --check-templates`（4 个模板 ↔ schema 字段检查）。
- 每个语言结果记为 `PASS`（编译 + doctor `passed:true`）/ `FAIL`（编译失败或 doctor 失败）/ `SKIP`（runner 缺工具链）；汇总写 `build/release_verify/template_compile/template_compile_summary.json`，退出码 0 仅当无 FAIL。
- 上传 `build/release_verify/template_compile/`，保留 30 天。

### 2.4 `provenance-attest`（Replay bundle 构建证明 attestation，仅 ubuntu-latest）

- `runs-on: ubuntu-latest`，`timeout-minutes: 20`；门禁 `if: github.event_name != 'pull_request'`（push/schedule/dispatch 跑，PR 跳过）。
- **权限**（job 级覆盖，不影响其他 job；workflow 顶层保持 `contents: read`）：
  ```yaml
  permissions:
    contents: read
    id-token: write        # OIDC keyless 签名身份
    attestations: write    # 发布 artifact attestation
  ```
- 步骤：
  1. checkout → setup-python 3.11（pip 缓存）→ 装 `requirements.txt`（bridge 依赖 numpy）。
  2. 生成演示 bundle：`python python/external_sim_bridge.py --base-cmd "python examples/mock_stdio_combat_server.py --serve --label base" --patched-cmd "python examples/mock_stdio_combat_server.py --serve --label clean" --seed 35001 --pop-size 6 --generations 1 --psro-rounds 1 --holdout-pairs 4 --workers 1 --out-json build/provenance/report.json --replay-bundle-out build/provenance/replay_bundle.json`。
  3. `replay_bundle.py validate build/provenance/replay_bundle.json`（schema + 摘要一致性）。
  4. `provenance-attach` 先写到临时副本 `replay_bundle.attested.json`（记录 scheme=`github-artifact-attestation`、`attestation-file=replay_bundle.json.attestation.jsonl`、verify-command），重算 `bundle_id`。
  5. `actions/attest-build-provenance@v4` 对临时副本生成 SLSA 构建证明 attestation，`subject-name: replay_bundle.json`；输出 `bundle-path` 指向生成的 attestation bundle（.jsonl）。
  6. 拷贝 attestation bundle 到 `build/provenance/replay_bundle.json.attestation.jsonl`，并把 attested 副本复制为最终 `replay_bundle.json`（字节一致，digest 匹配）。
  7. 双重验证：`gh attestation verify build/provenance/replay_bundle.json -R sdg-28/verideck --bundle build/provenance/replay_bundle.json.attestation.jsonl`（在线，`GH_TOKEN=${{ github.token }}`）；再 `replay_bundle.py verify-provenance build/provenance/replay_bundle.json --attestation build/provenance/replay_bundle.json.attestation.jsonl --repo sdg-28/verideck`（断言退出码 0；无 gh 时为 3 SKIP，CI 上必须为 0）。
  8. 上传 `build/provenance/`（report、bundle、attestation .jsonl），artifact 名 `provenance-attest-${{ github.run_id }}`，保留 30 天。
- 设计要点：先 attach 再 attest——attestation 签名的是 attach 之后的最终文件 digest；attach 记录的 `attestation_file` 与实际拷贝出的 .jsonl 同名。本地无 gh 时 `verify-provenance` 退出 3（SKIP），不构成伪造成功；详见 `docs/REPLAY_PROVENANCE.md`。

## 3. 缓存策略

| 缓存 | 实现 | 说明 |
| --- | --- | --- |
| pip wheel 缓存 | `actions/setup-python` 的 `cache: pip` + `cache-dependency-path: python/requirements.txt` | 只缓存 pip 下载缓存（`~/.cache/pip`），**不缓存已安装的虚拟环境**，避免跨平台/跨版本依赖不一致。 |
| CMake 构建缓存 | `actions/cache@v6`，`path: build/CMakeFiles` | 只缓存编译器中间产物（对象文件/编译器检测），**不缓存可执行产物**，避免陈旧二进制被链接进测试。key 含 `runner.os` 与源码 hash（`CMakeLists.txt`、`cpp/**`、`examples/cpp_stdio_arena/*`）；`restore-keys` 仅按同 OS 前缀恢复。源码变更后 hash key 失配，从干净构建开始。 |

- 未使用 ccache：quick 双平台 job 引入 ccache 需额外安装步骤，当前 C++ 代码量小，CMakeFiles 缓存已覆盖主要编译开销。

## 4. Action 版本核实（2026-12-28，GitHub API + 仓库 tag/action.yml 核实）

| 本 workflow 使用 | 最新 release | major tag | runtime | 核实来源 |
| --- | --- | --- | --- | --- |
| `actions/checkout@v7` | v7.0.1 | `v7` | node24 | https://github.com/actions/checkout/releases/tag/v7.0.1 ；https://github.com/actions/checkout/tree/v7/action.yml |
| `actions/setup-python@v7` | v7.1.0 | `v7` | node24 | https://github.com/actions/setup-python/releases/tag/v7.1.0 ；https://github.com/actions/setup-python/tree/v7/action.yml |
| `actions/setup-node@v7` | v7.2.0 | `v7` | node24 | https://github.com/actions/setup-node/releases/tag/v7.2.0 ；https://github.com/actions/setup-node/tree/v7/action.yml |
| `actions/upload-artifact@v7` | v7.0.2 | `v7` | node24 | https://github.com/actions/upload-artifact/releases/tag/v7.0.2 ；https://github.com/actions/upload-artifact/tree/v7/action.yml |
| `actions/cache@v6` | v6.1.0 | `v6` | node24 | https://github.com/actions/cache/releases/tag/v6.1.0 ；https://github.com/actions/cache/tree/v6/action.yml |
| `actions/setup-dotnet@v6` | v6.1.0 | `v6` | node24 | https://github.com/actions/setup-dotnet/releases/tag/v6.1.0 ；https://github.com/actions/setup-dotnet/tree/v6/action.yml |
| `actions/setup-go@v7` | v7.1.0 | `v7` | node24 | https://github.com/actions/setup-go/releases/tag/v7.1.0 ；https://github.com/actions/setup-go/tree/v7/action.yml |
| `actions-rust-lang/setup-rust-toolchain@v2` | v2.0.2 | `v2` | composite | https://github.com/actions-rust-lang/setup-rust-toolchain/releases/tag/v2.0.2 ；https://github.com/actions-rust-lang/setup-rust-toolchain/tree/v2/action.yml |
| `actions/attest-build-provenance@v4` | v4.2.2 | `v4` | composite（包装 `actions/attest@v4.2.1`，node24） | https://github.com/actions/attest-build-provenance/releases/tag/v4.2.2 ；https://github.com/actions/attest-build-provenance/tree/v4/action.yml |

- 备选 Rust action `dtolnay/rust-toolchain@v1`（单 tag，master 维护）未采用；官方组织维护的 `actions-rust-lang/setup-rust-toolchain@v2` 更适合 CI 矩阵。
- 备选 `actions/attest@v4`（通用 attest action，node24）未直接采用；`attest-build-provenance@v4` 是其 SLSA 构建证明专用封装，输入 `subject-path`/`subject-name`，输出 `bundle-path`（attestation bundle 文件路径）。
- 旧版本（checkout@v4 / setup-python@v5 / setup-node@v4 / upload-artifact@v4 / cache@v4）的 Node 20 弃用警告由此消除。
- 项目侧 Node 运行时由 20 升到 22（LTS）；Python 保持 3.11。

## 5. 本机可验证 / 未验证项（诚实边界）

**本机（Windows，gates on 工作区 v6.0.0）已验证**：

- 全量 `python scripts/verify_release.py` 本机 **45/45 steps green**（0 skipped / 0 warned，`build/release_verify_v60_full3/summary.json`）；`verify_release.py --quick` 37 步、`--quick --skip-essence-wars` 34 步（`--list` 核对）。CMake/CTest 由脚本自动探测自 CLion 自带目录（`D:\programs\CLion\bin\cmake\win\x64\bin\`），非依赖 PATH。
- `scripts/ci_compile_templates.py` 语法 `py_compile` 通过；`--help` 正常；本地实跑：C#/Go/Rust 均 `SKIP`（本机无 .NET SDK、无 go/rustc），`--check-templates` 静态检查 `PASS`，汇总 `result=PASS`，退出码 0。
- workflow YAML 经 Python `pyyaml` 6.0.5 `safe_load` 解析通过；jobs/触发器/矩阵/if 条件/action 版本断言全部通过（校验脚本为临时文件，已删除）。
- `essence-wars==0.12.0` PyPI 元数据核实：含 cp311 manylinux x86_64 wheel，ubuntu/py3.11 可安装；本机安装并跑通 Essence-Wars 案例全量（92.6s）。
- provenance job 本地静态链路实测：bridge 命令生成 demo bundle（2.18s，PASS）→ `replay_bundle.py validate` rc=0 → `provenance-attach --out replay_bundle.attested.json` rc=0 → 对 attested 副本再次 `validate` rc=0；本机无 `gh`，`verify-provenance` 按预期退出 3（SKIP，未伪造成功）。

**本机未能验证（依赖 CI runner）**：

- C# `dotnet build`、Go `go build`、Rust `rustc` 真编译：本机仅有 .NET 运行时、**无 .NET SDK**，无 go/rustc；三模板的编译结果与 doctor 实测需在 `template-compile` job 首次实跑确认（覆盖为 ubuntu-latest；Windows 暂未覆盖此类任务）。
- 真实 GitHub runner 上 actions@v7/v6 的安装行为（如 setup-go 版本解析、Rust toolchain 安装、缓存命中）需首次 CI 运行确认；本地仅做静态 YAML 校验与模拟执行图验证。
- **attestation 发布与在线验签**：本机无 `gh`、无 OIDC 令牌，`attest-build-provenance` 发布、`gh attestation verify` 在线身份校验未在本机执行；以 `provenance-attest` job 首次 CI 实跑为准。本地有 gh 时可手动复核：
  ```bash
  gh attestation verify replay_bundle.json -R sdg-28/verideck --bundle replay_bundle.json.attestation.jsonl
  python python/replay_bundle.py verify-provenance replay_bundle.json --attestation replay_bundle.json.attestation.jsonl --repo sdg-28/verideck
  ```

**GitHub Actions 实跑结果（v6.0.0，HEAD `ed69185`；证据见 `docs/NEXT_STEPS.md` §4）**：

- run `52292874892`（push `main`）与 `52293925872`（push tag `v6.0.0`）均 **success**：quick ubuntu/windows、`template-compile`（C#/Go/Rust 真编译 + doctor 全部 PASS）、`provenance-attest`（attestation 发布 + `gh attestation verify` + `verify-provenance`）全绿；quick ubuntu artifact `summary.json` 为 `result=PASS, passed=35, failed=0, skipped=0`。
- run `52294040551`（`workflow_dispatch full=true`）**success**：`release-verify-full` job 实测 `result=PASS, passed=46, failed=0, skipped=0`（`--skip-canonical`，含 `essence-wars==0.12.0` 与慢基准）。
- 首次实跑（run `52291596147` / `52291608848`）真实暴露两类缺陷并已修复：① `template-compile` 的 doctor `robustness` 探针发现 Go/Rust 未知 op 无错误帧、C# 畸形 JSON 未捕获异常（已补全错误帧处理）；② replay 跳过用例假设 runner 无 `gh`（改为显式空 PATH 模拟）。修复提交 `ed69185`。
- 仍保留的边界：`template-compile`/`provenance-attest`/full job 仅 `ubuntu-latest`；full job 由手动 dispatch 验证（未等待夜间 schedule 自然触发）。

## 6. 给作者的后续建议（可选增强）

> v6.0.0 的 `verify_release.py` 已接入 `python-holdout-parity-tests`、`sdk-certification`、`node-template-certification`、`autobalance-perf-parity` 四步，但**未**把 C#/Go/Rust 模板编译放进快速执行图（由独立 `template-compile` CI job 承担，避免本机无工具链/时长膨胀）；可选增强如下：

- 步骤名 `template-compile-doctor`，命令：`python scripts/ci_compile_templates.py`（在已装 dotnet/go/rust 的环境；缺工具链时脚本记 SKIP 而非 FAIL）。
- 校验器：读取 `build/release_verify/template_compile/template_compile_summary.json`，断言 `result == "PASS"` 且无 `FAIL`；`SKIP` 视为可接受（仅在工具链缺失时）。
- 预计耗时：编译 doctor 单语言 1–3 分钟（含 toolchain 已预装），三语言合计约 3–6 分钟；本地无工具链时仅静态检查 ~1s。
