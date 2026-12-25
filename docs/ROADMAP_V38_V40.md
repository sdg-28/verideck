# VeriDeck v3.8 – v4.0 Roadmap: Real Generalization, Adaptive CI & Preservation-Aware Balancing

> **Baseline**: `v3.7.1` (Git tag `v3.7.1`, commit `6b198d2` — 7 granular CTests, 53 C++ unit tests, designer preservation audit fields, `search_budget` disclosure, and `TaxLedger` blind benchmark).
> **Strategic Pivot**: Stop horizontal feature sprawl (no extra `.card` prototypes, no redundant statistical estimators, no extra language templates, no premature cloud SaaS). Focus exclusively on **out-of-distribution generalization**, **cost-effective adaptive CI detection**, and **gameplay-preserving patch optimization**.

---

## 1. Core Empirical Motivation

The `v3.7.1` unseen-genre blind benchmark (`TaxLedger Economy Battler`) exposed the central trade-off for production CI adoption:

| Search Budget Tier | Pop × Gens | Blind Bug Recall | Benign Control FPR | Implication |
| :--- | :---: | ---: | ---: | :--- |
| `fast_ci` | `18 × 5` | `66.7%` (`6/9`) | `0.0%` (`0/3`) | Too leaky on low-base-rate (`~2%`) zero-gradient combos |
| `thorough_ci` | `32 × 8` | `100.0%` (`9/9`) | `0.0%` (`0/3`) | High recall, but unnecessarily slow for routine clean PRs |

**Core Research & Engineering Question for v3.8**:
> How do we maintain sub-minute CI latency on routine clean patches while pushing `fast_ci` / adaptive recall above `85%–95%` with `<= 5%` FPR across **multiple independent, unseen game genres** (not just `TaxLedger`)?

---

## 2. Version Roadmap

### v3.8 — Multi-Genre Blind Generalization & Two-Stage Adaptive CI (Current Target)

1. **Multi-Genre Independent Blind Benchmark Suite (`benchmarks/run_blind_suite_v38.py`)**:
   - Expand from 1 unseen genre (`TaxLedger`) to **3 completely independent game categories** with zero shared combat code:
     1. **`TaxLedger`** (Economy / Upkeep Taxation & Compound Interest Battler — `15` units, `5`-unit decks, `3,003` builds).
     2. **`HexDraft`** (Turn-Based Asymmetric Tactical Squad Skirmisher — `16` heroes across 4 tactical roles, `4`-hero squads, `1,820` builds, range/flanking, stun/shred/regen, cooldowns).
     3. **`BidCraft`** (Simultaneous Sealed-Bid Auction / Trick-Taking Card Game — `18` cards across 3 trump suits, `5`-card decks, `8,568` builds, auction bidding & victory-point tempo).
   - **30 Blind Scenarios** (`10` per genre: `2` benign controls + `8` distinct imbalance mechanisms covering single-unit stat outliers, 2-piece combos, low-frequency zero-gradient 3-piece needles, delayed late-game scaling leaks, asymmetric seat skew, counterfactual meta breaks, fast tempo/OTK collapses, and non-transitive cycle breaks).
   - **Strict Blindness Protocol**: Scenarios are evaluated through an opaque harness that never exposes scenario names, bug classes, or expected labels to VeriDeck; all evaluations use unmodified default `GateThresholds()`.
2. **5-Tier Budget Sensitivity Curve (`tiny` / `fast_ci` / `standard` / `thorough` / `research`)**:
   - Standardize 5 named search-budget tiers in `external_sim_bridge.py` (`BUDGET_TIERS`).
   - Record Recall, FPR, wall-clock runtime, per-scenario miss breakdown, and budget curves (`Recall vs Runtime`, `Recall vs Search Budget`, `FPR vs Hold-out Games`) in `benchmarks/BLIND_SUITE_V38_REPORT.md`.
3. **Two-Stage Adaptive CI Escalation + Low-Cost Diversity Needle Scout**:
   - Add a low-overhead **Cross-Version Diversity Needle Scout** in Stage 2a (screens fresh diverse builds cheaply before selecting the single Stage 2b Hold-out champion, boosting zero-gradient 3-piece needle discovery with zero Max-of-K inflation).
   - Implement `run_external_adaptive_gate` (`--budget-tier adaptive`):
     - **Stage 1 (`fast_ci`)**: Immediately returns `FAIL` on clear regressions (fast fail). On `PASS`, inspects pure telemetry uncertainty triggers (`borderline_cross_version`, `borderline_exploit`, `entropy_drift`, `seat_drift`, `loss_drift`, `scout_suspicion`).
     - **Stage 2 (`thorough`)**: Escalates ONLY borderline/ambiguous cases, keeping routine clean commits fast while approaching `thorough` recall.
   - **100% Replayable Failure Witnesses**: Guarantee every `gate_passed == False` outcome (including seat-skew, OTK, entropy collapse, or infinite-loop failures) attaches a deterministic replayable `failure_witness` (`seed_str` + `replay_log`).

### v3.9 — Gameplay-Preserving Multi-Objective Auto-Balancing (Core Integrated in v3.8)

1. **Preservation-Driven Multi-Objective Optimization**:
   - Move `mechanic_preservation_score`, `game_length_delta`, and `strategy_entropy_delta` from post-hoc reporting into the live optimization objective and Pareto selection (`Balance Loss × Edit Cost × Mechanic Preservation`).
   - Support hard `--min-preservation-score` filtering alongside `--max-param-delta-frac` and `--max-turn-delta`.
2. **Mechanism-Level Designer Policy (`--policy-json`)**:
   - Allow designers to declare `forbidden_changes` (locked parameters) and `protected_mechanics` (`game_length_identity`, `strategy_diversity`, `second_player_compensation`, `no_new_threat`, `no_otk_regression`).
3. **Automated Patch Rollback Guard**:
   - Explicitly reject/rollback candidate patches that introduce new `UNCOUNTERED_THREAT`, regress OTK/loops, violate `forbidden_changes`, breach `min_preservation_score`, or collapse Meta entropy.

### v4.0 — Production Workflow Consolidation (Next Phase)

1. **Unified Project Configuration (`verideck.project.json`)**: Centralize engine command, baseline reference, budget tier, designer policy, seeds, and output paths.
2. **Decision-First Workbench**: Surface culprit build, replay seed, failing gate rule, recommended minimal-edit preservation-aware fix, residual risk, and search budget limits front-and-center.
3. **Versioned External Simulator SDK & JSON Schema**: Freeze protocol schema (`verideck.sim.v1`), compatibility negotiation, crash/timeout diagnostics, and turnkey Python / Unity C# / Node.js packages.

---

## 3. Explicit Non-Goals (Do Not Prioritize)

- Adding more `.card` DSL game prototypes.
- Adding redundant statistical estimators beyond BT-MM / James-Stein / Seat-Balanced EB / α-Rank.
- Adding more polyglot language templates.
- Inflating README feature lists or prematurely building a hosted cloud SaaS.
- Micro-optimizing C++ MCTS before proving multi-genre out-of-distribution generalization.

---

## 4. v3.8 Quantitative Acceptance Criteria

| Criterion | Target | Verification Source |
| :--- | :--- | :--- |
| Independent Game Genres | `>= 3` | `TaxLedger`, `HexDraft`, `BidCraft` |
| Imbalance Mechanisms per Genre | `>= 5` | `8` distinct bug classes per genre |
| Total External Blind Scenarios | `>= 30` | `30` blind scenarios (`24` bugs + `6` benign controls) |
| `thorough` Blind Recall | `>= 95%` | `benchmarks/BLIND_SUITE_V38_REPORT.md` |
| `thorough` Blind FPR | `<= 5%` | `benchmarks/BLIND_SUITE_V38_REPORT.md` |
| `fast_ci` / `adaptive` Blind Recall | `>= 85%` | `benchmarks/BLIND_SUITE_V38_REPORT.md` |
| `fast_ci` / `adaptive` Blind FPR | `<= 5%` | `benchmarks/BLIND_SUITE_V38_REPORT.md` |
| Reports Including `search_budget` | `100%` | Automated assertion across all 30 runs & C++ CLI |
| Auto-Balance Patches with Preservation Audit | `100%` | `external_auto_balance.py --self-test` & policy/rollback tests |
| Replayable Failure Witnesses | `100%` | Automated assertion across every `FAIL` in blind suite |
| Granular C++ CTests | `7/7 PASS` | `ctest --test-dir build --output-on-failure` |
| End-to-End Live Combat Drills | `3/3 PASS` | `benchmarks/run_live_combat_drill.py --workers 4` |
