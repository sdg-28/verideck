# SDK 协议合规认证（`verideck.sim.v1`）

> v6.0.0 增量能力：在既有 `doctor` 协议诊断之上，把实测结果固化为结构化合规判定、
> Markdown 认证报告与 SVG 徽章。本文档描述其含义、适用对象、命令、字段、退出码与诚实边界。

## 1. 这是什么 / 不是什么

**这是协议合规认证（protocol conformance certification）**：判定一个外部 JSON-Stdio
战斗服务器是否遵守冻结的 `verideck.sim.v1` 线协议（见
[`docs/schemas/verideck.sim.v1.schema.json`](schemas/verideck.sim.v1.schema.json)）。

它 **不是**：

- **不是安全审计**：不检查鉴权、注入、内存安全、供应链或漏洞；
- **不是功能/质量认证**：不评价对局平衡性、玩法正确性、AI 强度或用户体验；
- **不是性能认证**：吞吐探针只做信息性测量，不设通过率阈值；
- **不是跨版本兼容承诺**：仅证明被测进程对 `verideck.sim.v1` 这一协议版本合规；
  未来的 `v2` 线协议不在本认证范围内。

合规判定完全来自对被测进程的实测握手、消息 schema、确定性、回放见证、健壮性与
生命周期行为；不读取源码、不假设实现正确。

## 2. 适用对象

任何以 newline-delimited JSON-Lines 经 stdin/stdout 提供战斗服务的外部进程，例如：

- Python / Node.js / C++20 / Unity C# / Rust / Go 无头服务器；
- 通过 `sdk/python/verideck_sdk.py`、`sdk/node/verideck_sdk.mjs` 包装的自定义模拟器；
- `examples/sdk_templates/` 下的 polyglot 模板所代表的服务形态。

被测对象必须能用一条命令行启动（`--cmd`），并在收到 `quit` 帧后干净退出。

## 3. 运行命令

### 3.1 直接调用 doctor 脚本

```bash
# 仅诊断（既有行为，退出码 0/1）
python python/sim_protocol.py --cmd "node examples/sdk_templates/node_stdio_server.mjs"

# 认证：同时产出报告、徽章与完整 JSON
python python/sim_protocol.py --cmd "node examples/sdk_templates/node_stdio_server.mjs" \
    --report-out docs/examples/sdk_certification_report.md \
    --badge-out  docs/badges/verideck-sim-v1-compliant.svg \
    --json-report build/sdk_certification_report.json
```

可选参数：

| 参数 | 说明 |
| :--- | :--- |
| `--cmd "<command>"` | 被测服务器命令行（必填，除非 `--self-test` / `--check-templates`） |
| `--report-out PATH` | 写出 Markdown 认证报告 |
| `--badge-out PATH` | 写出 SVG 合规徽章 |
| `--json-report PATH` | 写出完整认证结果 JSON（含全部检查项与错误/警告） |
| `--out-json PATH` | 既有诊断 JSON 输出（`--json-report` 的兼容别名，保留） |
| `--rpc-timeout S` | 单次 RPC 超时秒数（默认 10.0） |
| `--bench-matches N` | 吞吐探针对局数（默认 40，信息性） |
| `--self-test` | 跑内置正向 + 4 类对抗性负向自测 |
| `--check-templates` | 静态核对 4 个 polyglot 模板与 schema 的字段一致性 |

`certify` 是等价的位置参数别名，下列两条命令效果相同：

```bash
python python/sim_protocol.py certify --cmd "python sdk/python/verideck_sdk.py --demo" \
    --report-out build/report.md --badge-out build/badge.svg
python python/sim_protocol.py --cmd "python sdk/python/verideck_sdk.py --demo" \
    --report-out build/report.md --badge-out build/badge.svg
```

### 3.2 经统一 CLI

```bash
python python/verideck_cli.py doctor --cmd "node examples/sdk_templates/node_stdio_server.mjs" \
    --report-out build/report.md --badge-out build/badge.svg
```

### 3.3 已提交的示例证据

- 示例报告：[`docs/examples/sdk_certification_report.md`](examples/sdk_certification_report.md)
- 合规徽章：[`docs/badges/verideck-sim-v1-compliant.svg`](badges/verideck-sim-v1-compliant.svg)

两份产物均由对随仓模板（Node.js SDK 模板、Python SDK demo 服务）的真实 doctor 运行
生成；报告内逐项检查结果来自那次实测，非手写。

## 4. 结构化判定字段

认证结果 JSON（`--json-report` 或 `--out-json`）在既有 doctor 结果上扩展以下字段：

| 字段 | 类型 | 含义 |
| :--- | :--- | :--- |
| `protocol` | string | 被测协议版本，固定 `verideck.sim.v1`（`protocol_version` 为兼容保留别名） |
| `compliant` | bool | 是否全部检查通过、零错误；`true` 即合规 |
| `verdict` | string | 完整判定文案：`verideck.sim.v1 compliant` / `verideck.sim.v1 non-compliant` |
| `certified_at` | string | 本次运行的 UTC 时间戳（ISO-8601） |
| `exit_code` | int | 该判定对应的进程退出码（见 §6） |
| `passed` | bool | 既有 doctor 通过标志，与 `compliant` 一致（保留兼容） |
| `command` | string[] | 实际启动被测进程的命令行 token |
| `elapsed_s` | number | 本次诊断耗时（秒） |
| `errors` | string[] | 导致不合规的错误列表；空表示无错误 |
| `warnings` | string[] | 不阻断合规的警告（例如省略 `protocol_version` 的兼容提示） |
| `checks` | object | 逐项检查结果（见 §5） |
| `doctor_version` | string | 运行时 doctor 版本号（取自 `DOCTOR_VERSION`，不随报告手填） |

## 5. 检查项

| 检查 ID | 名称 | 实测内容 |
| :--- | :--- | :--- |
| `handshake_info` | 握手 / info | 启动进程、协商 `protocol_version`，校验 `name` / `build_size` / `catalog` schema、目录 ID 唯一性与构建容量 |
| `single_simulate` | 对局 schema | 一次 `simulate`：`winner ∈ {-1, 0, 1}`、`turns >= 1` |
| `determinism` | 确定性 | 相同 `(build_p0, build_p1, seed)` 重复对局，签名必须一致 |
| `replay_witness` | 回放见证 | `record_replay=True` 返回非空 `replay_log`，且不改变对局结果 |
| `throughput_probe` | 吞吐探针 | 短窗口内测量 matches/sec；**信息性**，不设阈值 |
| `robustness` | 未知 / 非法消息 | 未知 op 与畸形 JSON 应返回优雅错误帧；进程保持可响应 |
| `graceful_quit` | 生命周期 / 退出 | 收到 `quit` 后干净退出（rc 0） |

> 批量 RPC（`simulate_batch` / `matches`）不在 doctor 与本认证的覆盖范围内。

## 6. 退出码

| 退出码 | 含义 | 触发条件 |
| :--- | :--- | :--- |
| `0` | 合规 | 全部检查通过、零错误（`compliant=true`） |
| `1` | 不合规 | 任一检查失败 / 握手或进程启动失败 / 进程崩溃或超时（`compliant=false`） |
| `2` | 认证产物写入失败 | 报告 / 徽章 / JSON 落盘时发生 I/O 错误；与协议判定相互独立 |

不合规场景不会被伪装为通过：即使产物写入失败，协议判定仍以 `compliant=false` 为准，
且退出码 2 只表示“报告没写出来”，不代表被测进程合规。

## 7. 报告与徽章

### 7.1 Markdown 报告

报告包含：判定文案、协议版本、doctor 版本、认证时间、被测命令、耗时、退出码、
逐项检查表（状态 + 细节）、警告、错误，以及一段原始结果 JSON 摘要；若提供
`--json-report`，报告会标注完整 JSON 附件路径。

### 7.2 SVG 徽章

- 合规：绿色（`#4c1`）`verideck.sim.v1 compliant`；
- 不合规：红色（`#e05d44`）`verideck.sim.v1 non-compliant`；
- 徽章为自包含 SVG，无外部引用，可在浏览器与 Markdown 阅读器中直接渲染。

### 7.3 本地徽章用法（当前不联网发布）

本仓库当前 **不** 将徽章上传到任何在线徽章服务（如 shields.io 动态端点）。徽章是
本地生成的静态 SVG，可：

- 在 Markdown 中用相对路径引用，例如示例报告中的 `../badges/verideck-sim-v1-compliant.svg`；
- 随仓库一同提交，供文档与 README 引用；
- 由 CI 在每次构建时重新生成并覆盖，确保徽章与最新诊断结果一致。

若未来接入在线徽章服务，应在 CI 中保存一份不可伪造的认证 JSON 作为佐证，避免徽章
文案与实际判定脱节。

## 8. 与既有 doctor 能力的差异

| 维度 | 既有 `doctor` | v6.0.0 认证层 |
| :--- | :--- | :--- |
| 输出 | 控制台逐项 PASS/FAIL + 可选诊断 JSON | 结构化 `compliant` / `verdict` 判定 + 报告 / 徽章 / 完整 JSON |
| 判定 | `passed` 布尔标志 | 同义 `compliant` 布尔标志 + 人类可读 `verdict` 文案 |
| 健壮性检查 | 无独立未知 op / 畸形输入探针 | 新增 `robustness` 检查项 |
| 产物 | 无 | Markdown 报告、SVG 徽章、认证 JSON |
| 退出码 | 0 通过 / 1 失败 | 0 合规 / 1 不合规 / 2 产物写入失败 |
| 兼容性 | — | 既有参数、自测与 `verify_release` 步骤行为保持不变；新字段只增不删 |

## 9. 诚实边界

- **抽样性**：确定性、schema 与回放见证均基于有限次抽样对局；认证通过不等于在所有
  输入组合下行为正确。
- **时点性**：认证只对被诊断的命令、主机与代码快照有效；修改服务实现、依赖或启动
  方式后应重新运行。
- **覆盖范围有限**：未覆盖批量 RPC、并发会话、长时运行内存增长、性能压测与安全
  相关行为。
- **警告不阻断**：存在警告时仍可判为合规，但应在报告中复核警告内容。
- **实现无关**：认证只观测线协议行为；通过认证不代表源码质量、架构或可维护性达标。
- **版本来源**：报告中的 `doctor_version` 取自运行时 `DOCTOR_VERSION`；本认证层
  不做全仓版本号替换，协议版本固定为 `verideck.sim.v1`。

## 10. 自测与回归

```bash
python python/sim_protocol.py --self-test          # doctor 正向 + 4 类对抗性负向自测
python python/sim_protocol.py --check-templates    # 模板 / schema 静态一致性
python python/test_sim_protocol_certification.py   # 认证层专项测试
```
