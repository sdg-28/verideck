# VeriDeck v5.0.0 Historical Balance Patch Replay Report

> **Honest Scope & Statistical Caveat**: All 6 scenarios (`examples/historical_patches/patch_manifest.json`) are stylized symmetric-combat proxy reproductions (`30/30` HP simultaneous resolution, `verideck.sim.v1`) — NOT proprietary commercial game binaries. `H1` (Undertaker 2015), `H2` (Patches 2018), `H3` (Warsong Commander 2015) and `H5` (inspired by the 2019 Oko Standard ban) are anchored to documented public patches/rulings with abstracted statlines; `H4` (Night Spawner) is an illustrative composite token-spawn proxy with no verified single real-world patch; `H6` is a benign control. With `N=5` regression scenarios and `N=1` benign control, this suite is a **proof-of-concept** (not a low-FPR statistical guarantee; see the wide Wilson CIs below). In Part 2, `H1` searches a continuous parameter (real card deployment would discretize), and `H4` (`3 -> 0`) illustrates the preservation trade-off when a broken mechanic is fully removed.
> **Protocol**: Unmodified `run_external_adaptive_gate` (`fast_ci -> thorough`, default `GateThresholds()`, zero threshold tuning) + real `external_auto_balance` with `DesignerTarget(max_param_delta_frac=1.00, min_preservation_score=0.40, preservation_weight=0.25)` & `DesignerPolicy`, `workers=2`, total elapsed `140.85s`.

## 1. Forward Historical Regression Gate (Post-Nerf Baseline → Pre-Nerf Regression)

- **Historical Regression Recall**: **`5/5` (100.0%)** | 95% Wilson CI `[56.6%, 100.0%]`
- **Benign Control FPR**: **`0/1` (0.0%)** | 95% Wilson CI `[0.0%, 79.3%]` (`N=1` control)
- **Search Budget Coverage**: **`6/6` (100%)** | **Replayable Failure Witnesses**: **`5/5` (100%)**

| Case | Expected | Verdict | Escalated | Cross-Ver WR (Causal Δ, z) | P0 WR | Replay Seed | Latency |
| :--- | :---: | :---: | :---: | ---: | ---: | :--- | ---: |
| `H1_undertaker_snowball` | `FAIL` | `FAIL` | `NO` | `89.6% (+64.6%, z=6.97)` | `47.5%` | `5648426374100168515` | `2.21s` |
| `H2_patches_free_charge` | `FAIL` | `FAIL` | `NO` | `95.8% (+89.6%, z=21.16)` | `47.5%` | `593407649872676651` | `1.88s` |
| `H3_warsong_patron_combo` | `FAIL` | `FAIL` | `NO` | `100.0% (+64.6%, z=8.43)` | `50.0%` | `5073425372768599445` | `1.66s` |
| `H4_spawner_death_snowball` | `FAIL` | `FAIL` | `YES` | `70.3% (+26.6%, z=2.72)` | `55.0%` | `2688769223464091295` | `6.11s` |
| `H5_oko_repeatable_neutralize` | `FAIL` | `FAIL` | `NO` | `95.8% (+41.7%, z=5.36)` | `50.0%` | `3177445366289388325` | `1.83s` |
| `H6_benign_underplayed_buff` | `PASS` | `PASS` | `NO` | `33.3% (-4.2%, z=-1.45)` | `53.8%` | `—` | `1.62s` |

## 2. Reverse Autonomous Nerf Alignment (Real `external_auto_balance` Runs)

| Case | Parameter | Pre-Nerf | VeriDeck Repaired | Official Nerf | Final Loss (Base → Repaired) | Preservation | Direction Aligned | Elapsed |
| :--- | :--- | ---: | ---: | :--- | ---: | ---: | :---: | ---: |
| `H1_undertaker_snowball` | `hp_gain_per_dr` | `1.0` | **`0.1991`** | `decrease (1.0 -> 0.0)` | `2.4485 → 0.2692` | `0.705` | ✅ YES | `70.16s` |
| `H4_spawner_death_snowball` | `death_spawns` | `3.0` | **`0.0`** | `decrease (3 -> 0/1)` | `1.4575 → 0.1710` | `0.450` | ✅ YES | `29.52s` |
