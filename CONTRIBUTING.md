# 贡献指南（Contributing to VeriDeck）

感谢你愿意为 VeriDeck 贡献改进。本指南说明本地开发环境、验证命令与提交 PR 的约定；请先阅读 [README.md](README.md) 与 [README.en.md](README.en.md) 了解项目范围与诚实边界。

## 开发环境

- **Python**：>= 3.10，依赖 `numpy>=1.24`、`scipy>=1.10`。
- **C++ 工具链**（参与 C++ 引擎/CTest 时）：CMake 与 C++20 编译器。
- **可选**：Node.js >= 18（仅 Node 模板相关改动）。

建议在虚拟环境中开发：

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install .
```

## 本地验证

### 一键发布回归

```bash
python scripts/verify_release.py --quick
```

`--quick` 包含静态检查、CMake 构建、7 个 CTest 套件与 C++ 单元套件；无 Essence-Wars 引擎时可加 `--skip-essence-wars`。`--list` 可查看计划执行的步骤图。

### Python 测试

仓内 Python 测试为 plain-script 风格（退出码 0 = 通过，1 = 失败），从仓库根目录运行：

```bash
python python/test_sim_protocol_certification.py
python python/test_replay_bundle.py
python python/test_cli_scaffold.py
python python/test_holdout_parity.py
python python/test_cross_version_topup.py
python python/test_auto_balance_perf_parity.py
```

### C++ 测试

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
ctest --test-dir build --output-on-failure
```

### 文本与编码检查

```bash
python python/check_utf8.py
```

所有提交的文本文件必须是 BOM-less UTF-8、不含 U+FFFD；新增文档请避免引入无法解码的字符。协议模板与 schema 的静态一致性检查：

```bash
python python/sim_protocol.py --check-templates
python python/sim_protocol.py --self-test
```

## 提交 PR 约定

- 保持改动聚焦：一个 PR 只解决一个问题，避免混入无关格式化或重构。
- 公共 API、CLI 退出码、线协议字段、schema 与报告字段属于兼容边界；破坏性改动请在 PR 描述中按 SemVer 说明理由。
- 新增或修改协议/SDK 行为时，同步更新对应测试与文档。
- PR 描述请包含：动机、改动点、验证命令与结果（含本地环境）、已知限制。
- 不要提交 `build/`、`dist/`、`__pycache__/`、`*.egg-info/` 等构建产物（已在 `.gitignore` 中忽略）。

## 报告安全问题

安全漏洞请通过私密渠道报告，不要公开 issue；流程见 [SECURITY.md](SECURITY.md)。
