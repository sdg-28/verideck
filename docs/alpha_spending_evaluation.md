# Optional Sequential α-Spending Mode — Evaluation (v6.1.0)

**Status:** Evaluated, **not implemented**. Default gate behavior, thresholds, and all
existing tests are unchanged. This document records the feasibility analysis, formulas,
estimated cost, and the decision rationale for a future optional sequential-testing mode.

## 1. Context and current multi-look structure

The VeriDeck cross-version gate currently uses an **adaptive two-look** held-out design:

1. **Initial look.** A fixed number of held-out pairs are evaluated first (Python rule:
   32 pairs when `pop_size >= 28`, else 24; C++ fixed 24).
2. **Single optional top-up.** If the initial CI lands in the ambiguous band
   `[cross_version_topup_ci_floor, cross_version_ci_threshold]` while the exploit /
   causal-delta / z conditions already hold, the single Stage-2b champion receives one
   power-aware top-up batch up to `cross_version_topup_target_pairs` (default 96).

The top-up is **power-aware, not α-spending**: the confirmation rules stay fixed
(`ci_low > cross_version_ci_threshold = 0.54`, `exploit > 0.12`, `delta > 0.08`,
`z >= 2.0`). No type-I error budget is allocated across the two looks, and the second
look exists only to reduce variance on a borderline champion.

## 2. What α-spending would change

Under repeated looks, a fixed critical value (e.g. `z >= 2.0`) tested at every look
inflates the family-wise type-I error: the chance of crossing the boundary at least once
under the null grows above the nominal per-test α. An α-spending design spends the
prespecified α budget across looks and chooses look-specific boundaries so that the
overall type-I error stays at α.

Three standard boundary families:

- **Pocock (1977).** The same boundary constant `b_P` applies at every look; early stopping is
  as easy as late stopping. For `K` looks and α = 0.05, `b_P` ≈ 2.4–2.5 (rising slowly
  with `K`); α = 0.01 needs a higher constant.
- **O'Brien-Fleming (1979).** Boundary at look `k` is `b_k = c / sqrt(t_k)`, where
  `t_k = n_k / N` is the information fraction and `c` is chosen so the overall α is met.
  Very conservative early, approaching the ordinary `z ≈ 1.96` at the final look; early
  false positives are rare.
- **Lan-DeMets (1983) α-spending.** A spending function `α*(t)` (OBF- or Pocock-shaped)
  defines how much α has been spent by information fraction `t`; the boundary at each
  look is inverted numerically so the cumulative spent α matches the spending curve.
  Supports unplanned / uneven look spacings, which fixed OBF/Pocock tables do not.

For the current two-look VeriDeck design (`n0` initial → `N = 96` after top-up), an
α-spending mode would replace the fixed `z >= 2.0` with a look-1 boundary and a look-2
boundary chosen so `Pr(reject at look 1 ∪ look 2 | H0) = α`, under the null model used
for the boundary calculation.

## 3. Feasibility assessment

| Aspect | Assessment |
|---|---|
| Wire protocol / report format | No new field required for a read-only diagnostic; an enabled mode would record the active boundary and spent α per look. Additive, optional flag. |
| Python side | New boundary helper (two-look OBF/Pocock/LDM), wired into `cross_version_topup_eligible` / `cross_version_break_detected` behind a disabled-by-default mode. |
| C++ side | Mirrored boundary function in `cpp/src/patch.cpp`, exposed through the same gate predicates; dual-end parity required. |
| Statistics | Boundaries assume approximately independent, normal pair scores; CRN mirrored pairs and the existing MWU/Nash summary feed the same `diff_z`/`ci_low` today. Validity of the normal approximation at small `n0` should be checked before relying on analytic bounds. |
| Calibration | The v6.0 empirical calibration (`benchmarks/POWER_CALIBRATION_REPORT.md`) measured the null FPR empirically (Wilson 95% upper bound 3.7% ≤ 5%); an analytic α-spending layer would be an additional guard, not a replacement. |
| Tests | New dual-end boundary unit tests (boundary values, spend monotonicity, mode off = current behavior) plus holdout parity; existing Python 44-item / C++ 54-suite tests must stay green. |

## 4. Decision: do not implement in v6.1

The optional mode is **not** implemented this round, for the following reasons:

1. **No demonstrated defect.** The empirical null calibration shows the observed FPR
   Wilson upper bound is **3.7%** (α = 0.01 reference upper bound 4.1%), comfortably at or
   below the nominal 5% level across the tested parameter/grid models. There is no
   measured type-I inflation that an α-spending layer would fix.
2. **Production workflow is effectively two looks, not a long sequential trial.** The
   top-up fires at most once for one champion; repeated peeking that drives α inflation
   is not present in the current pipeline.
3. **Complexity vs. benefit.** A correct dual-end α-spending implementation needs boundary
   tables/numerical inversion, C++/Python parity, null-model validity checks, and fresh
   calibration; enabling it changes gate verdicts. That is a separate, scoped feature,
   not a safe drop-in.
4. **Backward compatibility.** The v6.0 decision was to keep empirical calibration and
   leave sequential design to a future v6.x; this evaluation confirms that stance.

## 5. Relationship to the empirical calibration

These are complementary guards, not substitutes:

- **Empirical calibration (current, default).** Measures the realized null FPR on
  simulated null-effect arms; reports point estimate, Wilson upper bound, and MC standard
  error. Non-analytic: it does not assume a null distribution, and it covers the
  one-shot top-up as actually deployed.
- **Analytic α-spending (possible future).** Provides a formal family-wise type-I bound
  under the assumed null model and look schedule; useful if the design moves to many
  planned looks or an online/adaptive campaign.

If the design later moves to ≥3 planned looks, continuous monitoring, or a product
release that markets the gate as a formal hypothesis test, revisit this document: implement
the LDM spending mode (most flexible for uneven look spacings), dual-end it, and
re-run the null calibration to confirm the empirical FPR stays within budget under the
new boundaries.

## 6. Reproduction / pointers

- Null FPR evidence: `benchmarks/POWER_CALIBRATION_REPORT.md` (§7 decision, Wilson bounds).
- Gate predicates: `python/external_sim_bridge.py` (`cross_version_topup_eligible`,
  `cross_version_break_detected`); mirrored in `cpp/src/patch.cpp`.
- Threshold snapshot: 11 fields defined in `GateThresholds`; emitted in both the Python
  bridge report and (v6.1+) the C++ `verify-patch` report.
- Boundary-family references:
  - Pocock SJ (1977), "Group sequential methods in the design and analysis of clinical trials",
    *Biometrika* 64(2):191–199, DOI `10.1093/biomet/64.2.191`.
  - O'Brien PC, Fleming TR (1979), "A multiple testing procedure for clinical trials",
    *Biometrics* 35(3):549–556, DOI `10.2307/2530245`.
  - Lan KKG, DeMets DL (1983), "Discrete sequential boundaries for clinical trials",
    *Biometrika* 70(3):659–663, DOI `10.1093/biomet/70.3.659`.
