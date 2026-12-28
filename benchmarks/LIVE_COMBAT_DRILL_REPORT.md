# VeriDeck v5.0.0 Live Combat Drill Report (端到端实战演练报告)

- **Verdict**: **3/3 DRILLS PASSED** | Total Wall Time = **`96.05s`** (`workers=2`, zero mocks, plain OS runtime).
- **Scope**: Exercises 3 distinct languages/engines (**C++20 CCG Engine**, **Standalone C++20 5D Tactical Arena**, **Python Two-Lane LoCM-1.2**, and **Live Node.js ES-Module Combat Server**) through the unified `verideck` CLI (`table`, `gate`, `pr-comment`, `autobalance`).

| Drill | Verdict | Wall Time | Verified End-to-End Evidence |
| :--- | :---: | ---: | :--- |
| **Drill 1: CCG CSV Incident -> Block -> PR Audit -> Fix -> Re-Verify** | **PASS** | `24.95s` | Broken Iron Squire blocked (`exit 2`, `2` violation(s), PR Markdown `4631B`); repaired CSV re-verified with `baseline_cache_hit=True` -> `PASS (exit 0)`. |
| **Drill 2: C++20 5D Triple-Bug -> Block -> 3D RBF Surrogate Auto-Repair -> Final Confirm** | **PASS** | `39.99s` | Triple regression `(2.35, +0.35, 1.65)` blocked (`exit 2`, `CAUSAL FLIP`); RBF Surrogate ES repaired to `(1.092, +0.019, 1.594)` with Final Confirm Loss `2.885 -> 0.291` (`PASS`) & offline workbench `43378B`. |
| **Drill 3: Polyglot Release Train (Unified `verideck` CLI: LoCM-1.2 + Live Node.js SDK)** | **PASS** | `31.07s` | LoCM-1.2 clean `PASS (exit 0)` & broken_item `FAIL (exit 2, CAUSAL FLIP)`; Live Node.js ES-Module server (`workers=2`, 100% 1w==4w parity): clean `PASS (exit 0)` & synergy bug `FAIL (exit 2, CAUSAL FLIP)`. |
