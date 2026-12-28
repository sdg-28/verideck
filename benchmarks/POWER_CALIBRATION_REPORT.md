# VeriDeck Power / Null-FPR Calibration Report

> Monte Carlo calibration of the Cross-Version Meta Break gate (gate logic as shipped in v5.1.0, carried unchanged into v5.2.0/v6.0.0; empirical calibration expanded in v6.0.0). All gate statistics are computed by the production functions imported from `python/external_sim_bridge.py`; this harness only generates paired outcomes and aggregates results.

## 1. Scope and limitations

- This is an empirical calibration under the stated binary paired-outcome generative models. It is **not** an analytic Type-I error guarantee and does not prove the gate controls alpha at any nominal level.
- The power-aware top-up (added in v5.1.0) is a one-shot optional second look; it is **not** a group-sequential / alpha-spending design. Re-reading the data can bias naive interval coverage and empirical FPR; the numbers below measure that bias rather than correcting it.
- Detection in the production bridge sets `gate_passed = False` (balance regression); here `fire` / PASS means the Meta-Break detection predicate fired.

## 2. Gate formulas (verified against external_sim_bridge.py, HEAD 9b93130)

- Per pair: `pw = 0.5*(score(po0,0)+score(po1,1))`, `bw` on baseline; `pair_pat=pw`, `pair_base=bw`, `pair_diff=pw-bw` (`_eval_crn_counterfactual`, L1036+).
- `summarize_paired_crn` (L295-L310): `br_wr=mean(pair_pat)`, `causal_delta=mean(pair_diff)`, `se_pat=std(ddof=1)/sqrt(n)`, `se_diff=std(ddof=1)/sqrt(n)`, `ci_low=clip(br_wr-1.96*se_pat,0,1)`, `diff_z=causal_delta/se_diff`; `base_wr=mean(pair_base)`.
- `exploit = max(0, br_wr - 0.5)` (L1270).
- Top-up eligibility `cross_version_topup_eligible` (L313-L342): `exploit>0.12 && causal_delta>0.08 && diff_z>=2.0 && ci_low<=0.54 && ci_low>=0.42`, plus enable flag and `initial_pairs<96`.
- Final detection (L1320): `ci_low>0.54 && exploit>0.12 && causal_delta>0.08 && diff_z>=2.0`.
- Thresholds (`GateThresholds`): exploit floor 0.12, CI threshold 0.54, top-up floor 0.42, target 96 pairs; initial hold-out 24 pairs at `pop_size<28` (L1264).

## 3. Simulation parameters

- Master seed: `20261228`; per-arm/per-rep seeds derived via blake2b(`seed:spec|label|topup|rep`).
- Main-table reps: zero-effect arms `2000` each; nonzero power arms `400` each. Sensitivity zero-effect arms: `1000` each.
- Main model: `flip`, p0=0.5, SE anchor=0.075 (24-pair paired diff SE; agreement alpha solved to match).
- Sensitivity sweep: p0 ∈ [0.35, 0.5, 0.65], anchors ∈ [0.05, 0.075, 0.1], models ∈ ['flip', 'latent']; zero effect δ=0 only.
- Initial pairs: 24; top-up target pairs: 96.
- Main regimes: `zero=+0.000`, `micro-02=+0.020`, `micro-04=+0.040`, `true-10=+0.100`, `true-15=+0.150`, `true-20=+0.200`, `true-24=+0.240`

## 4. Main results (primary parameters)

`Fire rate` = fraction of replications where the final Meta-Break predicate fired (PASS/positive). Under the zero arm this is the empirical Type-I error; under nonzero arms it is empirical power. `FNR = 1 - power`.

| Regime | δ | Model | p0 | Top-up | Reps | Fire rate (power) | FNR | Wilson 95% CI | Wilson hi (α=0.01) | MC SE | Trigger | Mean pairs | Cov (init) | Cov (pool) |
|---|---:|:---:|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| zero | +0.000 | flip | 0.50 | ON | 2000 | 0.1% | 100.0% | [0.0%, 0.3%] | 0.4% | 0.0005 | 0.6% | 24.4 | 96.9% | 97.4% |
| zero | +0.000 | flip | 0.50 | OFF | 2000 | 0.1% | 99.9% | [0.0%, 0.4%] | 0.5% | 0.0007 | 0.0% | 24.0 | 96.2% | 96.2% |
| micro-02 | +0.020 | flip | 0.50 | ON | 400 | 0.0% | 100.0% | [0.0%, 1.0%] | 1.6% | 0.0000 | 1.2% | 24.9 | 92.2% | 92.5% |
| micro-02 | +0.020 | flip | 0.50 | OFF | 400 | 0.2% | 99.8% | [0.0%, 1.4%] | 2.1% | 0.0025 | 0.0% | 24.0 | 92.0% | 92.0% |
| micro-04 | +0.040 | flip | 0.50 | ON | 400 | 0.2% | 99.8% | [0.0%, 1.4%] | 2.1% | 0.0025 | 1.2% | 24.9 | 92.0% | 92.8% |
| micro-04 | +0.040 | flip | 0.50 | OFF | 400 | 0.8% | 99.2% | [0.3%, 2.2%] | 2.9% | 0.0043 | 0.0% | 24.0 | 91.8% | 91.8% |
| true-10 | +0.100 | flip | 0.50 | ON | 400 | 6.5% | 93.5% | [4.5%, 9.4%] | 10.4% | 0.0123 | 11.8% | 32.5 | 93.0% | 93.2% |
| true-10 | +0.100 | flip | 0.50 | OFF | 400 | 5.0% | 95.0% | [3.3%, 7.6%] | 8.6% | 0.0109 | 0.0% | 24.0 | 93.2% | 93.2% |
| true-15 | +0.150 | flip | 0.50 | ON | 400 | 26.8% | 73.2% | [22.6%, 31.3%] | 32.8% | 0.0221 | 24.0% | 41.3 | 90.0% | 88.5% |
| true-15 | +0.150 | flip | 0.50 | OFF | 400 | 13.0% | 87.0% | [10.1%, 16.7%] | 17.9% | 0.0168 | 0.0% | 24.0 | 90.8% | 90.8% |
| true-20 | +0.200 | flip | 0.50 | ON | 400 | 63.5% | 36.5% | [58.7%, 68.1%] | 69.4% | 0.0241 | 34.2% | 48.7 | 89.2% | 88.5% |
| true-20 | +0.200 | flip | 0.50 | OFF | 400 | 29.8% | 70.2% | [25.5%, 34.4%] | 35.9% | 0.0229 | 0.0% | 24.0 | 86.8% | 86.8% |
| true-24 | +0.240 | flip | 0.50 | ON | 400 | 79.0% | 21.0% | [74.7%, 82.7%] | 83.8% | 0.0204 | 29.8% | 45.4 | 94.0% | 93.5% |
| true-24 | +0.240 | flip | 0.50 | OFF | 400 | 53.0% | 47.0% | [48.1%, 57.8%] | 59.3% | 0.0250 | 0.0% | 24.0 | 94.5% | 94.5% |

### 4.1 Power curve (ON vs OFF, main model)

| δ | Power ON | Power OFF | FNR ON | FNR OFF | Trigger ON |
|---:|---:|---:|---:|---:|---:|
| +0.10 | 6.5% | 5.0% | 93.5% | 95.0% | 11.8% |
| +0.15 | 26.8% | 13.0% | 73.2% | 87.0% | 24.0% |
| +0.20 | 63.5% | 29.8% | 36.5% | 70.2% | 34.2% |
| +0.24 | 79.0% | 53.0% | 21.0% | 47.0% | 29.8% |

### 4.2 Initial → final verdict transition tables (main arms)

**zero · δ=+0.000 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 1999 | 0 |
| Initial PASS | 0 | 1 |

**zero · δ=+0.000 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 1998 | 0 |
| Initial PASS | 0 | 2 |

**micro-02 · δ=+0.020 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 400 | 0 |
| Initial PASS | 0 | 0 |

**micro-02 · δ=+0.020 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 399 | 0 |
| Initial PASS | 0 | 1 |

**micro-04 · δ=+0.040 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 399 | 0 |
| Initial PASS | 0 | 1 |

**micro-04 · δ=+0.040 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 397 | 0 |
| Initial PASS | 0 | 3 |

**true-10 · δ=+0.100 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 374 | 9 |
| Initial PASS | 0 | 17 |

**true-10 · δ=+0.100 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 380 | 0 |
| Initial PASS | 0 | 20 |

**true-15 · δ=+0.150 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 293 | 59 |
| Initial PASS | 0 | 48 |

**true-15 · δ=+0.150 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 348 | 0 |
| Initial PASS | 0 | 52 |

**true-20 · δ=+0.200 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 146 | 121 |
| Initial PASS | 0 | 133 |

**true-20 · δ=+0.200 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 281 | 0 |
| Initial PASS | 0 | 119 |

**true-24 · δ=+0.240 · top-up ON**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 84 | 118 |
| Initial PASS | 0 | 198 |

**true-24 · δ=+0.240 · top-up OFF**

| | Final FAIL | Final PASS |
|---|---:|---:|
| Initial FAIL | 188 | 0 |
| Initial PASS | 0 | 212 |

## 5. Sensitivity matrix (zero effect, δ=0)

Zero-effect fire rate under each model / p0 / anchor combination; Wilson 95% upper bound and MC SE shown. These are the Type-I error point estimates and upper bounds feeding the Section 7 decision.

| Model | p0 | Anchor | Top-up | Reps | FPR | Wilson 95% CI | Wilson hi (α=0.01) | MC SE | Trigger | Cov (init) | Cov (pool) | Mean diff SE |
|:---:|---:|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| flip | 0.35 | 0.050 | ON | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 99.5% | 99.5% | 0.0421 |
| flip | 0.35 | 0.050 | OFF | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 99.2% | 99.2% | 0.0414 |
| flip | 0.35 | 0.075 | ON | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.1% | 95.1% | 95.2% | 0.0715 |
| flip | 0.35 | 0.075 | OFF | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 95.4% | 95.4% | 0.0727 |
| flip | 0.35 | 0.100 | ON | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.1% | 92.3% | 92.4% | 0.0971 |
| flip | 0.35 | 0.100 | OFF | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 92.9% | 92.9% | 0.0968 |
| flip | 0.50 | 0.050 | ON | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.3% | 99.1% | 99.3% | 0.0424 |
| flip | 0.50 | 0.050 | OFF | 1000 | 0.2% | [0.1%, 0.7%] | 1.0% | 0.0014 | 0.0% | 99.4% | 99.4% | 0.0419 |
| flip | 0.50 | 0.075 | ON | 1000 | 0.3% | [0.1%, 0.9%] | 1.2% | 0.0017 | 1.0% | 95.5% | 96.2% | 0.0718 |
| flip | 0.50 | 0.075 | OFF | 1000 | 0.1% | [0.0%, 0.6%] | 0.8% | 0.0010 | 0.0% | 95.7% | 95.7% | 0.0712 |
| flip | 0.50 | 0.100 | ON | 1000 | 0.8% | [0.4%, 1.6%] | 1.9% | 0.0028 | 1.5% | 94.1% | 95.2% | 0.0984 |
| flip | 0.50 | 0.100 | OFF | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 94.1% | 94.1% | 0.0988 |
| flip | 0.65 | 0.050 | ON | 1000 | 0.2% | [0.1%, 0.7%] | 1.0% | 0.0014 | 0.2% | 99.3% | 99.4% | 0.0421 |
| flip | 0.65 | 0.050 | OFF | 1000 | 0.2% | [0.1%, 0.7%] | 1.0% | 0.0014 | 0.0% | 99.3% | 99.3% | 0.0432 |
| flip | 0.65 | 0.075 | ON | 1000 | 0.8% | [0.4%, 1.6%] | 1.9% | 0.0028 | 0.5% | 96.9% | 97.3% | 0.0719 |
| flip | 0.65 | 0.075 | OFF | 1000 | 0.9% | [0.5%, 1.7%] | 2.1% | 0.0030 | 0.0% | 96.1% | 96.1% | 0.0725 |
| flip | 0.65 | 0.100 | ON | 1000 | 2.5% | [1.7%, 3.7%] | 4.1% | 0.0049 | 0.9% | 93.5% | 94.3% | 0.0985 |
| flip | 0.65 | 0.100 | OFF | 1000 | 2.0% | [1.3%, 3.1%] | 3.5% | 0.0044 | 0.0% | 93.3% | 93.3% | 0.0986 |
| latent | 0.35 | 0.050 | ON | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 99.7% | 99.7% | 0.0396 |
| latent | 0.35 | 0.050 | OFF | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 99.7% | 99.7% | 0.0398 |
| latent | 0.35 | 0.075 | ON | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 97.7% | 97.7% | 0.0672 |
| latent | 0.35 | 0.075 | OFF | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 97.5% | 97.5% | 0.0679 |
| latent | 0.35 | 0.100 | ON | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 94.5% | 94.5% | 0.0936 |
| latent | 0.35 | 0.100 | OFF | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 94.4% | 94.4% | 0.0926 |
| latent | 0.50 | 0.050 | ON | 1000 | 0.1% | [0.0%, 0.6%] | 0.8% | 0.0010 | 0.0% | 99.4% | 99.4% | 0.0433 |
| latent | 0.50 | 0.050 | OFF | 1000 | 0.0% | [0.0%, 0.4%] | 0.7% | 0.0000 | 0.0% | 99.1% | 99.1% | 0.0423 |
| latent | 0.50 | 0.075 | ON | 1000 | 0.1% | [0.0%, 0.6%] | 0.8% | 0.0010 | 0.2% | 97.9% | 98.1% | 0.0712 |
| latent | 0.50 | 0.075 | OFF | 1000 | 0.1% | [0.0%, 0.6%] | 0.8% | 0.0010 | 0.0% | 94.9% | 94.9% | 0.0716 |
| latent | 0.50 | 0.100 | ON | 1000 | 0.2% | [0.1%, 0.7%] | 1.0% | 0.0014 | 1.6% | 92.7% | 93.8% | 0.0983 |
| latent | 0.50 | 0.100 | OFF | 1000 | 0.2% | [0.1%, 0.7%] | 1.0% | 0.0014 | 0.0% | 93.5% | 93.5% | 0.0983 |
| latent | 0.65 | 0.050 | ON | 1000 | 0.1% | [0.0%, 0.6%] | 0.8% | 0.0010 | 0.2% | 99.7% | 99.8% | 0.0400 |
| latent | 0.65 | 0.050 | OFF | 1000 | 0.2% | [0.1%, 0.7%] | 1.0% | 0.0014 | 0.0% | 99.4% | 99.4% | 0.0397 |
| latent | 0.65 | 0.075 | ON | 1000 | 1.1% | [0.6%, 2.0%] | 2.3% | 0.0033 | 0.8% | 96.6% | 97.3% | 0.0674 |
| latent | 0.65 | 0.075 | OFF | 1000 | 0.7% | [0.3%, 1.4%] | 1.8% | 0.0026 | 0.0% | 97.0% | 97.0% | 0.0684 |
| latent | 0.65 | 0.100 | ON | 1000 | 1.8% | [1.1%, 2.8%] | 3.2% | 0.0042 | 1.4% | 94.4% | 95.8% | 0.0932 |
| latent | 0.65 | 0.100 | OFF | 1000 | 1.8% | [1.1%, 2.8%] | 3.2% | 0.0042 | 0.0% | 94.4% | 94.4% | 0.0929 |

## 6. SE anchor check

| Arm | Model | p0 | Anchor | Mean diff SE (24) | Mean WR SE (24) | Empirical mean causal_delta |
|---|:---:|---:|---:|---:|---:|---:|
| zero | flip | 0.50 | 0.075 | 0.0709 | 0.1020 | -0.0022 |
| zero | flip | 0.50 | 0.075 | 0.0713 | 0.1020 | -0.0010 |
| micro-02 | flip | 0.50 | 0.075 | 0.0686 | 0.1021 | +0.0253 |
| micro-02 | flip | 0.50 | 0.075 | 0.0704 | 0.1021 | +0.0201 |
| micro-04 | flip | 0.50 | 0.075 | 0.0721 | 0.1021 | +0.0394 |
| micro-04 | flip | 0.50 | 0.075 | 0.0718 | 0.1016 | +0.0397 |
| true-10 | flip | 0.50 | 0.075 | 0.0680 | 0.0996 | +0.0873 |
| true-10 | flip | 0.50 | 0.075 | 0.0691 | 0.1000 | +0.1020 |
| true-15 | flip | 0.50 | 0.075 | 0.0702 | 0.0968 | +0.1376 |
| true-15 | flip | 0.50 | 0.075 | 0.0707 | 0.0970 | +0.1496 |
| true-20 | flip | 0.50 | 0.075 | 0.0810 | 0.0927 | +0.1974 |
| true-20 | flip | 0.50 | 0.075 | 0.0809 | 0.0943 | +0.2033 |
| true-24 | flip | 0.50 | 0.075 | 0.0865 | 0.0893 | +0.2393 |
| true-24 | flip | 0.50 | 0.075 | 0.0871 | 0.0887 | +0.2461 |

- Anchor target (paired diff SE, 24 pairs): 0.0750.
- Zero-effect empirical mean causal_delta: -0.0016 (should be ≈ 0; E[P]-E[B]=0 by construction at δ=0).

## 7. Statistical decision (α=0.05, α=0.01 reference)

- Maximum Wilson 95% upper bound across all zero-effect configurations: **3.7%** (α=0.01 reference upper bound: 4.1%).
- Number of zero-effect arms: 38; total zero-effect replications: 40000.

**Branch selected: empirical calibration fixed.** Every zero-effect configuration has a Wilson 95% upper bound ≤ 5% (and the α=0.01 reference bound is reported above). This is an *empirical* Wilson-bound check under the stated models only — it is **not** an analytic alpha control. The one-shot top-up remains a non-alpha-spending optional second look; a pre-registered sequential design is deferred to v6.x.

## 8. Reproducibility

- Runtime: 6.73 s
- Python: 3.13.16; numpy: 2.5.5
- No network access, no scipy; standard library + numpy only.
