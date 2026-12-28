# VeriDeck Power / Null-FPR Calibration Report

> Monte Carlo calibration of the Cross-Version Meta Break gate (gate logic as shipped in v5.1.0, carried unchanged into v5.2.0). All gate statistics are computed by the production functions imported from `python/external_sim_bridge.py`; this harness only generates paired outcomes and aggregates results.

## 1. Scope and limitations

- This is an empirical calibration under one binary paired-outcome generative model. It is **not** an analytic Type-I error guarantee and does not prove the gate controls alpha at any nominal level.
- The power-aware top-up (added in v5.1.0) is a one-shot optional second look; it is **not** a group-sequential / alpha-spending design. Re-reading the data can bias naive interval coverage and empirical FPR; the numbers below measure that bias rather than correcting it.
- Detection in the production bridge sets `gate_passed = False` (balance regression); here `fire` / PASS means the Meta-Break detection predicate fired.

## 2. Gate formulas (verified against external_sim_bridge.py, HEAD e33c495)

- Per pair: `pw = 0.5*(score(po0,0)+score(po1,1))`, `bw` on baseline; `pair_pat=pw`, `pair_base=bw`, `pair_diff=pw-bw` (`_eval_crn_counterfactual`, L994-L1001).
- `summarize_paired_crn` (L240-L255): `br_wr=mean(pair_pat)`, `causal_delta=mean(pair_diff)`, `se_pat=std(ddof=1)/sqrt(n)`, `se_diff=std(ddof=1)/sqrt(n)`, `ci_low=clip(br_wr-1.96*se_pat,0,1)`, `diff_z=causal_delta/se_diff`; `base_wr=mean(pair_base)` (L1015).
- `exploit = max(0, br_wr - 0.5)` (L1198).
- Top-up eligibility `cross_version_topup_eligible` (L258-L287): `exploit>0.12 && causal_delta>0.08 && diff_z>=2.0 && ci_low<=0.54 && ci_low>=0.42`, plus enable flag and `initial_pairs<96`.
- Final detection (L1248): `ci_low>0.54 && exploit>0.12 && causal_delta>0.08 && diff_z>=2.0`.
- Thresholds (`GateThresholds`, L176-L191): exploit floor 0.12, CI threshold 0.54, top-up floor 0.42, target 96 pairs; initial hold-out 24 pairs at `pop_size<28` (L1192).

## 3. Simulation parameters

- Master seed: `20261228`; per-arm/per-rep seeds derived via blake2b(`seed:label|topup|rep`).
- Replications per arm: `200` — total Monte Carlo runs = 10 arms × 200 reps = 2000; the two zero-effect arms (`zero_on`, `zero_off`) contribute 400 zero-effect replications in total.
- Base marginal win probability `p0`: 0.5
- Pairwise agreement `alpha`: 0.8650 (clamped per arm to 1 - |delta| to keep conditionals feasible)
- SE anchor (24-pair paired diff SE): 0.075 (theoretical alpha solve; measured mean SE below)
- Initial pairs: 24; top-up target pairs: 96
- Regimes: `zero=+0.000`, `micro-02=+0.020`, `micro-04=+0.040`, `true-20=+0.200`, `true-24=+0.240`

## 4. Main results

`Fire rate` = fraction of replications where the final Meta-Break predicate fired (PASS/positive). Under the zero arm this is the empirical Type-I error; under nonzero arms it is empirical power. `FNR = 1 - power`.

| Regime | δ | Top-up | Reps | Fire rate (power) | FNR | Wilson 95% CI | MC SE | Top-up trigger | Mean final pairs | Coverage (initial 24) | Coverage (pooled) |
|---|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| zero | +0.000 | ON | 200 | 0.0% | 100.0% | [0.0%, 1.9%] | 0.0000 | 0.5% | 24.4 | 97.5% | 98.0% |
| zero | +0.000 | OFF | 200 | 0.0% | 100.0% | [0.0%, 1.9%] | 0.0000 | 0.0% | 24.0 | 98.0% | 98.0% |
| micro-02 | +0.020 | ON | 200 | 0.5% | 99.5% | [0.1%, 2.8%] | 0.0050 | 2.5% | 25.8 | 95.0% | 97.0% |
| micro-02 | +0.020 | OFF | 200 | 1.0% | 99.0% | [0.3%, 3.6%] | 0.0070 | 0.0% | 24.0 | 92.0% | 92.0% |
| micro-04 | +0.040 | ON | 200 | 0.0% | 100.0% | [0.0%, 1.9%] | 0.0000 | 3.5% | 26.5 | 94.5% | 95.5% |
| micro-04 | +0.040 | OFF | 200 | 1.0% | 99.0% | [0.3%, 3.6%] | 0.0070 | 0.0% | 24.0 | 91.5% | 91.5% |
| true-20 | +0.200 | ON | 200 | 56.5% | 43.5% | [49.6%, 63.2%] | 0.0351 | 26.5% | 43.1 | 81.0% | 81.5% |
| true-20 | +0.200 | OFF | 200 | 31.5% | 68.5% | [25.5%, 38.2%] | 0.0328 | 0.0% | 24.0 | 88.0% | 88.0% |
| true-24 | +0.240 | ON | 200 | 82.0% | 18.0% | [76.1%, 86.7%] | 0.0272 | 34.0% | 48.5 | 94.0% | 93.0% |
| true-24 | +0.240 | OFF | 200 | 52.5% | 47.5% | [45.6%, 59.3%] | 0.0353 | 0.0% | 24.0 | 96.0% | 96.0% |

### 4.1 Initial → final verdict transition tables

**zero · δ=+0.000 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 200 | 0 |
| Initial PASS | 0 | 0 |

**zero · δ=+0.000 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 200 | 0 |
| Initial PASS | 0 | 0 |

**micro-02 · δ=+0.020 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 199 | 0 |
| Initial PASS | 0 | 1 |

**micro-02 · δ=+0.020 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 198 | 0 |
| Initial PASS | 0 | 2 |

**micro-04 · δ=+0.040 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 200 | 0 |
| Initial PASS | 0 | 0 |

**micro-04 · δ=+0.040 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 198 | 0 |
| Initial PASS | 0 | 2 |

**true-20 · δ=+0.200 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 87 | 49 |
| Initial PASS | 0 | 64 |

**true-20 · δ=+0.200 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 137 | 0 |
| Initial PASS | 0 | 63 |

**true-24 · δ=+0.240 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 36 | 67 |
| Initial PASS | 0 | 97 |

**true-24 · δ=+0.240 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 95 | 0 |
| Initial PASS | 0 | 105 |

## 5. SE anchor check

| Regime | Top-up | Mean paired diff SE (24 pairs) | Mean patched-WR SE (24 pairs) | Empirical mean causal_delta |
|---|:---:|---:|---:|---:|
| zero | ON | 0.0702 | 0.1021 | -0.0009 |
| zero | OFF | 0.0702 | 0.1019 | -0.0027 |
| micro-02 | ON | 0.0717 | 0.1018 | +0.0331 |
| micro-02 | OFF | 0.0705 | 0.1021 | +0.0202 |
| micro-04 | ON | 0.0724 | 0.1017 | +0.0447 |
| micro-04 | OFF | 0.0712 | 0.1016 | +0.0404 |
| true-20 | ON | 0.0786 | 0.0932 | +0.1882 |
| true-20 | OFF | 0.0813 | 0.0934 | +0.2048 |
| true-24 | ON | 0.0865 | 0.0897 | +0.2385 |
| true-24 | OFF | 0.0861 | 0.0893 | +0.2358 |

- Anchor target (paired diff SE, 24 pairs): 0.0750.
- Zero-effect empirical mean causal_delta: -0.0009 (should be ≈ 0; E[P]-E[B]=0 by construction at δ=0).

## 6. Notes on regime selection

- `zero` δ=0.0: null arm for Type-I error.
- `micro` δ=0.02 / 0.04: small effects below the gate's 0.08 causal-delta floor and (at p0=0.5) the 0.12 exploit floor; expected fire rate near 0, illustrating selectivity rather than power.
- `true` δ=0.20 / 0.24: clear breaks; patched WR ≈ 0.70-0.74, exploit ≈ 0.20-0.24, comfortably above the 0.12 / 0.08 / z≥2.0 / CI>0.54 conditions.

## 7. Conclusions

- **Empirical Type-I error (zero arm, δ=0):** top-up ON 0.0% (Wilson 0.0%-1.9%), top-up OFF 0.0% (Wilson 0.0%-1.9%). With 200 replications the MC SE is on the order of 1 percentage point; these rates are consistent with a low false-positive rate under this model but are not an analytic alpha guarantee.
- **Micro effects (δ=0.02/0.04):** fire rates stay at 0.0%-1.0%, i.e. the gate rarely flags effects below its 0.08 causal-delta / 0.12 exploit floors; this is selectivity, not low power.
- **`true-20` δ=+0.20:** power 56.5% (top-up ON, trigger 26.5%) vs 31.5% (OFF); FNR 43.5% vs 68.5%. The one-shot top-up raises detection in this model by extending the hold-out to 96 pairs when eligibility holds.
- **`true-24` δ=+0.24:** power 82.0% (top-up ON, trigger 34.0%) vs 52.5% (OFF); FNR 18.0% vs 47.5%. The one-shot top-up raises detection in this model by extending the hold-out to 96 pairs when eligibility holds.
- **Coverage:** naive 95% interval coverage on the causal-delta estimate ranges roughly 81.0%-98.0%; in this model the pooled (post-top-up) intervals do not show a large under-coverage penalty, but the optional second look is not an alpha-spending design and coverage should be re-checked under heavier-tailed / real-engine outcomes.

## 8. Reproducibility

- Runtime: 0.64 s
- Python: 3.13.16; numpy: 2.5.5
- No network access, no scipy; standard library + numpy only.
