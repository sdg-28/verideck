# VeriDeck v6.2.0 — Automated Balance Regression Testing for Competitive Games

![CI](https://github.com/sdg-28/verideck/actions/workflows/verideck-ci.yml/badge.svg?branch=main)
![Release](https://img.shields.io/github/v/release/sdg-28/verideck)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)

> English entry point. For the full Chinese documentation, see [README.md](README.md).

## What's new in v6.2.0

- **Batch JSON-Lines RPC + capability negotiation (opt-in)**: servers may advertise `info.capabilities: ["simulate_batch"]`; the bridge splits requests into sub-batches of at most 64 matches, scales timeouts up to a 300 s cap, validates `{"results":[...]}` strictly, and keeps exact order. Adapters that do not advertise the capability automatically stay on the legacy one-`simulate`-per-match path with no changes required. C++ arena, mock, LoCM, Essence-Wars, and both SDK reference servers implement ordered batch replies; new `python/test_batch_rpc.py` has 41 checks (verify step `batch-rpc-tests`, full 47 / quick 39 / skip-Essence-Wars 36 steps).
- **Measured payoff (clean 3-rep median, workers=4, frozen v5.2.0 baseline)**: C++ arena **2.85×** (23.64→8.29 s) and mock **3.15×** (38.37→12.20 s), with bit-identical outputs (only version-string diffs); see [benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md](benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md) §10 for load disclosure and boundaries.
- **Roadmap**: [docs/ROADMAP_V7.md](docs/ROADMAP_V7.md) covers the next minor (optional formal sequential α-spending, off by default) and adoption/real-engine validation tracks. Earlier v6.1.0 notes: MIT `LICENSE` + PEP 639 metadata, `verideck init-adapter` scaffold (39 checks), C++ 11-field `thresholds` snapshot parity (replay 108 checks); optional alpha-spending remains evaluated but not implemented.

## What is VeriDeck?

VeriDeck is an automated balance regression testing infrastructure for competitive games (C++20 + Python). At CI time it actively searches for unbalanced compositions with MAP-Elites diversification and red-team best-response PSRO, records reproducible counter-example witnesses, and blocks balance-breaking patches from merging.

It also ships:

- A zero-glue JSON-Lines stdio protocol (`verideck.sim.v1`) that lets any external combat simulator (Python, Node.js, C++, Unity C#, Go, Rust) plug into the CI gate, auto-balancer, and web workbench.
- A preservation-aware Pareto auto-balancer with surrogate-assisted search and constraint audits.
- Replay bundles (`verideck.replay.v1`) that rebuild a gate run from seeds, parsed budgets, threshold snapshots, engine commands, and deterministic witnesses.
- Offline HTML/Markdown audit reports and a local designer workbench.

## Why use it?

- Catch balance regressions before merge, instead of after live play.
- Drive the same gate against your own simulator without touching VeriDeck's C++ core or DSL.
- Get reproducible witnesses and cross-version hold-out evidence for every CI decision.

## Quick Start

Requirements: Python >= 3.10 (`numpy>=1.24`, `scipy>=1.10` are installed automatically). A C++20 compiler and CMake are only needed for the C++ engine and CTest cases; Node.js is only needed for Node templates.

From a local checkout:

```bash
git clone https://github.com/sdg-28/verideck.git
cd verideck
pip install .
```

Or install directly from Git:

```bash
pip install git+https://github.com/sdg-28/verideck.git
```

Verify the CLI:

```bash
verideck version
verideck --help
```

Validate one of the built-in demo servers with the protocol doctor (run from a checkout):

```bash
verideck doctor --cmd "python sdk/python/verideck_sdk.py --demo"
verideck doctor --cmd "node sdk/node/verideck_sdk.mjs --demo"
```

Or scaffold a starter adapter instead of writing one from scratch:

```bash
verideck init-adapter --lang python --out ./my-adapter
verideck doctor --cmd "python ./my-adapter/adapter_server.py"
```

(`--lang node` generates a Node.js starter instead; the generated server is a self-contained placeholder you replace with your own deterministic simulator. Existing starter files are never overwritten unless `--force` is passed; `--out` pointing at an existing file exits 2.)

Then scaffold a project config and run the gate:

```bash
verideck init verideck.project.json --name MyGame
verideck check-config verideck.project.json
verideck run verideck.project.json
```

See [docs/SDK_QUICKSTART.md](docs/SDK_QUICKSTART.md) for the full SDK walkthrough.

## SDK / Adapter Entry Points by Language

All adapters speak the `verideck.sim.v1` JSON-Lines stdio protocol ([schema](docs/schemas/verideck.sim.v1.schema.json)).

| Language | SDK / Template | Notes |
| :--- | :--- | :--- |
| Python | [sdk/python/verideck_sdk.py](sdk/python/verideck_sdk.py) | Zero third-party dependencies; thread-safe stdout isolation and strict wire validation. |
| Node.js (ES module) | [sdk/node/verideck_sdk.mjs](sdk/node/verideck_sdk.mjs) | Zero npm dependencies; `validateMatchResult` is a named export. |
| C++20 | [examples/cpp_stdio_arena/arena_server.cpp](examples/cpp_stdio_arena/arena_server.cpp) | Zero-dependency stdio arena server. |
| Unity / .NET C# | [examples/sdk_templates/UnityHeadlessServer.cs](examples/sdk_templates/UnityHeadlessServer.cs) | Headless server template. |
| Go (stdlib) | [examples/sdk_templates/go_stdio_server.go](examples/sdk_templates/go_stdio_server.go) | No external Go packages. |
| Rust (zero-crate) | [examples/sdk_templates/rust_stdio_server.rs](examples/sdk_templates/rust_stdio_server.rs) | No external crates. |
| Node reference template | [examples/sdk_templates/node_stdio_server.mjs](examples/sdk_templates/node_stdio_server.mjs) | Reuses the Node SDK validator. |

Protocol and audit documentation:

- [docs/SDK_QUICKSTART.md](docs/SDK_QUICKSTART.md) — adapter quickstart for all languages.
- [docs/EXTERNAL_PROTOCOL.md](docs/EXTERNAL_PROTOCOL.md) — external telemetry/bridge protocol.
- [docs/SDK_CERTIFICATION.md](docs/SDK_CERTIFICATION.md) — SDK doctor certification report and badge.

## Honest Boundaries and Limitations

VeriDeck is a research/engineering gate, not a proof of game balance:

- **Empirical exploitability is a finite-budget lower bound.** A reported 0.0% means no dominant counter-strategy was found within the configured population, generations, PSRO rounds, MCTS iterations, and hold-out matches; it is not a game-theoretic proof of zero exploitability.
- **The gate assists; it does not replace playtesting.** Auto-balancing only proposes candidates under explicit planning constraints (parameter deltas, turn limits, cost, mechanic-preservation audit) and cannot measure fun, feel, or long-term player psychology.
- **Second native engine status.** The CCG engine and a native Gomoku/Renju engine are first-class; the second real third-party engine integration is Essence-Wars 0.12.0, which exposes no card/deck editing or numeric patch hook. More third-engine candidates were evaluated and recorded as negative results rather than forced integrations.
- **Performance figures are measured, not theoretical.** v6.0 measurement: mock end-to-end 2.44x, C++ 1.35x (bit-identical outputs, diff=0). v6.1 re-measurement (3 reps, median): mock **2.15x**, C++ **1.54x**; profiling shows the standalone C++ demo engine computes a match in ~0.06 ms and the residual bottleneck is synchronous per-match JSON-Lines RPC round-trips, not engine compute. The batch wire protocol was not implemented in v6.1; the 2x C++ target is honestly reported as not met.
- **Provenance attestation proves source, not correctness.** Replay bundle provenance proves the bundle bytes came from this repository's workflow; it does not embed signatures and does not prove the gate logic, engine, or patch are correct. Cross-platform or cross-version floating-point drift can make legitimate replays differ.
- **Template doctor compliance.** The shipped Python and Node SDKs and the reference node template pass `verideck doctor` locally; the C#, Go and Rust templates are compiled and doctor-checked in GitHub Actions (`template-compile` job, ubuntu-latest, CI green in v6.0.0).
- **Statistical calibration.** Null FPR and power are empirically calibrated (zero-effect arms, 40,000 replicates); the Wilson 95% upper bound is an empirical calibration, not an analytic alpha control.

## Project Files

- [README.md](README.md) — full Chinese documentation.
- [LICENSE](LICENSE) — MIT License.
- [CONTRIBUTING.md](CONTRIBUTING.md) — development setup, validation, and PR conventions.
- [SECURITY.md](SECURITY.md) — vulnerability reporting policy.
- [docs/alpha_spending_evaluation.md](docs/alpha_spending_evaluation.md) — why optional alpha-spending is deferred to v6.x (evaluation only).
