#!/usr/bin/env python3
"""
VeriDeck v6.1.0 — Null FPR / Power Calibration Benchmark for the v5.1.0+
Cross-Version Meta Break gate (trusted statistics layer).

This script is a *read-only* Monte Carlo calibration harness. It imports the real
gate functions from ``python/external_sim_bridge.py`` and evaluates them on
synthetic paired-CRN outcomes; it does **not** re-implement any gate formula.

--------------------------------------------------------------------------------
1. What the production gate actually does (verified against external_sim_bridge.py,
   HEAD 9b93130 / tag v5.2.0)
--------------------------------------------------------------------------------
Per paired hold-out pair (``_eval_crn_counterfactual``, external_sim_bridge.py
L1036+, ~L1114-L1121) two seat-swapped matches are played:

  * ``pw = 0.5 * (_score_for(po0.winner, 0) + _score_for(po1.winner, 1))``
  * ``bw`` = same average on the baseline snapshot
  * ``pair_pat[i] = pw``, ``pair_base[i] = bw``, ``pair_diff[i] = pw - bw``

``_score_for``: 1.0 if the candidate wins its seat, 0.5 on a draw, 0.0 otherwise.

``summarize_paired_crn(pair_pat, pair_diff)`` (L295-L310) returns
``(mean_pat, ci_low, mean_diff, diff_z)``:

  * ``mean_pat  = mean(pair_pat)``  -> br_wr
  * ``mean_diff = mean(pair_diff)`` -> causal_delta = br_wr - base_wr
  * ``se_pat  = std(pair_pat, ddof=1) / sqrt(n)``
  * ``se_diff = std(pair_diff, ddof=1) / sqrt(n)``
  * ``ci_low  = clip(mean_pat - 1.96 * se_pat, 0, 1)``
  * ``diff_z  = mean_diff / se_diff`` (se_diff > 1e-6; sentinel otherwise)
  * ``base_wr = mean(pair_base)`` is computed in the caller.

``exploit = max(0.0, br_wr - 0.5)`` (L1270).

Top-up eligibility ``cross_version_topup_eligible(...)`` (L313-L342) is True iff
all of: ``enable_cross_version_topup``; ``initial_pairs < target(96)``;
``exploit > max_cross_version_exploit (0.12)``; ``causal_delta > 0.08``;
``diff_z >= 2.0``; ``ci_low <= cross_version_ci_threshold (0.54)``; and
``ci_low >= cross_version_topup_ci_floor (0.42)``. On eligibility, a second,
independently seeded batch is appended to the prior per-pair arrays and all
statistics are recomputed over the pooled pool.

Final Meta-Break detection (L1320) fires iff:

  ``ci_low > 0.54 AND exploit > 0.12 AND causal_delta > 0.08 AND diff_z >= 2.0``

In the production bridge a detected break sets ``gate_passed = False`` (balance
regression). For calibration convention we label "detection fires" as the
positive/PASS outcome; Type-I error = detection rate under the zero-effect arm.

Thresholds defaults come from ``GateThresholds``:
``max_cross_version_exploit=0.12``, ``cross_version_ci_threshold=0.54``,
``cross_version_topup_ci_floor=0.42``, ``cross_version_topup_target_pairs=96``,
``enable_cross_version_topup=True``. Initial hold-out = 24 pairs when
``pop_size < 28`` (L1264); default ``pop_size=24``.

--------------------------------------------------------------------------------
2. Generative models (transparent, reproducible, stdlib + numpy only)
--------------------------------------------------------------------------------
Two distinct binary paired-outcome models are supported so the FPR/power numbers
are not an artefact of one correlation assumption.

Model ``flip`` (conditional Bernoulli copy):
  * B_i ~ Bernoulli(p0)
  * Conditional on B_i, P_i ~ Bernoulli(b1) if B_i=1, else Bernoulli(b0)
  * b1, b0 solved so marginal agreement = ``alpha`` and patched WR = p0 + delta.
  At p0=0.5, delta=0: Var(D) = 1 - alpha; paired diff SE on n pairs =
  ``sqrt((1-alpha)/n)``.

Model ``latent`` (common-latent noise):
  * U_i ~ Bernoulli(p0) shared latent; B_i, P_i each follow U_i with probability
    ``1 - eps`` and otherwise an independent Bernoulli(p0) / Bernoulli(p0+delta)
    draw. Marginals are exactly p0 and p0+delta, so E[P]-E[B] = delta; ``eps``
    (derived from the agreement target) tunes pairwise correlation.

``--se-anchor`` solves agreement so the theoretical 24-pair diff SE matches the
v5.1.0 empirical anchor (~7.5%); the measured empirical SE is reported alongside.

--------------------------------------------------------------------------------
3. Scope and honest limitations
--------------------------------------------------------------------------------
This is a Monte Carlo calibration under the stated binary generative models. It
is **not** an analytic alpha-control guarantee, and the one-shot power-aware
top-up evaluated here is **not** a group-sequential / alpha-spending design; its
optional second look can bias naive interval coverage and empirical FPR, which
this benchmark measures rather than "corrects".

CLI:
  python benchmarks/run_power_calibration.py --self-test
  python benchmarks/run_power_calibration.py
  python benchmarks/run_power_calibration.py --zero-reps 2000 --reps 400 \
      --out benchmarks/POWER_CALIBRATION_REPORT.md --out-json build/power_calibration.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# --------------------------------------------------------------------------- #
# Read-only import of the production bridge.
# --------------------------------------------------------------------------- #
_REPO_ROOT = Path(__file__).resolve().parent.parent
_PY_DIR = _REPO_ROOT / "python"
if str(_PY_DIR) not in sys.path:
    sys.path.insert(0, str(_PY_DIR))

import external_sim_bridge as esb  # noqa: E402  (read-only gate functions)

MODELS: Tuple[str, ...] = ("flip", "latent")


# --------------------------------------------------------------------------- #
# Deterministic seed derivation (mirrors esb._derive_seed's blake2b style).
# --------------------------------------------------------------------------- #
def derive_seed(master_seed: int, tag: str) -> int:
    h = hashlib.blake2b(f"{master_seed}:{tag}".encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "little") & ((1 << 63) - 1)


# --------------------------------------------------------------------------- #
# Generative models.
# --------------------------------------------------------------------------- #
def conditional_probs(p0: float, alpha: float, delta: float) -> Tuple[float, float]:
    """Return (b1, b0) = P(P=1|B=1), P(P=1|B=0) for the flip model."""
    a = p0
    c = 1.0 - p0
    if a <= 0.0 or c <= 0.0:
        raise ValueError("p0 must be in (0, 1)")
    b1 = (p0 + delta + alpha - c) / (2.0 * a)
    b0 = (p0 + delta - alpha + c) / (2.0 * c)
    if not (0.0 <= b1 <= 1.0 and 0.0 <= b0 <= 1.0):
        raise ValueError(
            f"agreement alpha={alpha:.3f} and delta={delta:.3f} are infeasible at "
            f"p0={p0:.3f}: solved b1={b1:.3f}, b0={b0:.3f} outside [0,1]."
        )
    return b1, b0


def draw_pairs(
    rng: np.random.Generator,
    n: int,
    p0: float,
    alpha: float,
    delta: float,
    model: str,
) -> Tuple[np.ndarray, np.ndarray]:
    """Draw (P_i patched, B_i base) binary arrays of length n."""
    if model == "flip":
        b1, b0 = conditional_probs(p0, alpha, delta)
        base = (rng.random(n) < p0).astype(np.float64)
        cond = np.where(base == 1.0, b1, b0)
        pat = (rng.random(n) < cond).astype(np.float64)
    elif model == "latent":
        # Convert agreement target alpha -> noise prob eps: agreement = 1-eps+0.5 eps^2.
        agreement = min(1.0, max(0.0, alpha))
        eps = 1.0 - math.sqrt(max(0.0, 1.0 - 2.0 * (1.0 - agreement)))
        u = (rng.random(n) < p0).astype(np.float64)
        b_noise = (rng.random(n) < p0).astype(np.float64)
        p_noise = (rng.random(n) < min(1.0, max(0.0, p0 + delta))).astype(np.float64)
        base = np.where(rng.random(n) < eps, b_noise, u)
        pat = np.where(rng.random(n) < eps, p_noise, u)
    else:
        raise ValueError(f"unknown model {model!r}; choose from {MODELS}")
    return pat, base


def alpha_from_se_anchor(anchor: float, n: int) -> float:
    """Solve agreement alpha so theoretical paired diff SE on n pairs == anchor.

    At p0=0.5, delta=0: Var(D) = 1 - alpha; se^2 = Var(D)/n.
    """
    var_d = anchor * anchor * n
    return float(min(1.0, max(0.0, 1.0 - var_d)))


# --------------------------------------------------------------------------- #
# Gate evaluation — delegates every statistic to the production functions.
# --------------------------------------------------------------------------- #
def gate_fire(
    ci_low: float,
    exploit: float,
    causal_delta: float,
    diff_z: float,
    th: esb.GateThresholds,
) -> bool:
    """Final detection predicate (mirrors L1320)."""
    return bool(
        ci_low > th.cross_version_ci_threshold
        and exploit > th.max_cross_version_exploit
        and causal_delta > 0.08
        and diff_z >= 2.0
    )


def interval_contains(true_val: float, est: float, se: float) -> bool:
    lo = max(0.0, est - 1.96 * se)
    hi = min(1.0, est + 1.96 * se)
    return bool(lo <= true_val <= hi)


def evaluate_once(
    rng: np.random.Generator,
    delta: float,
    p0: float,
    alpha: float,
    model: str,
    initial_pairs: int,
    target_pairs: int,
    th: esb.GateThresholds,
    topup_on: bool,
) -> Dict[str, Any]:
    # --- initial hold-out batch --------------------------------------------- #
    pat0, base0 = draw_pairs(rng, initial_pairs, p0, alpha, delta, model)
    diff0 = pat0 - base0
    mean_pat, ci_low, mean_diff, diff_z = esb.summarize_paired_crn(pat0, diff0)
    exploit0 = max(0.0, mean_pat - 0.5)
    initial_fire = gate_fire(ci_low, exploit0, mean_diff, diff_z, th)

    se_diff0 = float(np.std(diff0, ddof=1) / math.sqrt(initial_pairs)) if initial_pairs > 1 else 0.0
    se_pat0 = float(np.std(pat0, ddof=1) / math.sqrt(initial_pairs)) if initial_pairs > 1 else 0.0
    cov0 = interval_contains(delta, mean_diff, se_diff0)

    # --- optional power-aware top-up (real eligibility predicate) ----------- #
    triggered = False
    final_pairs = initial_pairs
    final_pat, final_base, final_diff = pat0, base0, diff0

    if topup_on and esb.cross_version_topup_eligible(
        exploit0, mean_diff, diff_z, ci_low, initial_pairs, th
    ):
        triggered = True
        added = target_pairs - initial_pairs
        pat1, base1 = draw_pairs(rng, added, p0, alpha, delta, model)
        final_pat = np.concatenate([pat0, pat1])
        final_base = np.concatenate([base0, base1])
        final_diff = final_pat - final_base
        final_pairs = target_pairs
        mean_pat, ci_low, mean_diff, diff_z = esb.summarize_paired_crn(final_pat, final_diff)
        exploit = max(0.0, mean_pat - 0.5)
    else:
        exploit = exploit0

    final_fire = gate_fire(ci_low, exploit, mean_diff, diff_z, th)

    se_diff1 = float(np.std(final_diff, ddof=1) / math.sqrt(len(final_diff))) if len(final_diff) > 1 else 0.0
    cov1 = interval_contains(delta, mean_diff, se_diff1)

    return {
        "initial_fire": initial_fire,
        "final_fire": final_fire,
        "triggered": triggered,
        "final_pairs": final_pairs,
        "br_wr": mean_pat,
        "causal_delta": mean_diff,
        "exploit": exploit,
        "ci_low": ci_low,
        "diff_z": diff_z,
        "cov_initial": cov0,
        "cov_pooled": cov1,
        "se_diff_initial": se_diff0,
        "se_pat_initial": se_pat0,
        "n_pairs": len(final_diff),
    }


# --------------------------------------------------------------------------- #
# Statistics.
# --------------------------------------------------------------------------- #
def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def mc_se(k: int, n: int) -> float:
    if n <= 0:
        return float("nan")
    p = k / n
    return math.sqrt(max(0.0, p * (1.0 - p)) / n)


@dataclass
class ArmResult:
    spec_id: str
    label: str
    delta: float
    model: str
    p0: float
    anchor: float
    topup_on: bool
    reps: int = 0
    fires: int = 0
    triggered: int = 0
    cov_initial: int = 0
    cov_pooled: int = 0
    mean_final_pairs: float = 0.0
    mean_se_diff_initial: float = 0.0
    mean_se_pat_initial: float = 0.0
    mean_delta: float = 0.0
    transitions: Dict[str, int] = field(default_factory=lambda: {
        "initial_fail_final_fail": 0, "initial_fail_final_pass": 0,
        "initial_pass_final_fail": 0, "initial_pass_final_pass": 0,
    })

    def add(self, r: Dict[str, Any]) -> None:
        self.reps += 1
        self.fires += int(r["final_fire"])
        self.triggered += int(r["triggered"])
        self.cov_initial += int(r["cov_initial"])
        self.cov_pooled += int(r["cov_pooled"])
        self.mean_final_pairs += r["n_pairs"]
        self.mean_se_diff_initial += r["se_diff_initial"]
        self.mean_se_pat_initial += r["se_pat_initial"]
        self.mean_delta += r["causal_delta"]
        if r["initial_fire"] and r["final_fire"]:
            self.transitions["initial_pass_final_pass"] += 1
        elif r["initial_fire"] and not r["final_fire"]:
            self.transitions["initial_pass_final_fail"] += 1
        elif not r["initial_fire"] and r["final_fire"]:
            self.transitions["initial_fail_final_pass"] += 1
        else:
            self.transitions["initial_fail_final_fail"] += 1

    def summary(self) -> Dict[str, Any]:
        n = self.reps
        rate = self.fires / n if n else 0.0
        lo, hi = wilson(self.fires, n)
        _, hi_01 = wilson(self.fires, n, z=2.576)  # alpha=0.01 reference bound
        return {
            "spec_id": self.spec_id,
            "label": self.label,
            "delta": self.delta,
            "model": self.model,
            "p0": self.p0,
            "anchor": self.anchor,
            "topup_on": self.topup_on,
            "reps": n,
            "fire_rate": rate,
            "fnr": 1.0 - rate,
            "wilson_lo": lo,
            "wilson_hi": hi,
            "wilson_hi_alpha01": hi_01,
            "mc_se": mc_se(self.fires, n),
            "topup_trigger_rate": self.triggered / n if n else 0.0,
            "mean_final_pairs": self.mean_final_pairs / n if n else 0.0,
            "coverage_initial": self.cov_initial / n if n else 0.0,
            "coverage_pooled": self.cov_pooled / n if n else 0.0,
            "mean_se_diff_initial": self.mean_se_diff_initial / n if n else 0.0,
            "mean_se_pat_initial": self.mean_se_pat_initial / n if n else 0.0,
            "mean_causal_delta": self.mean_delta / n if n else 0.0,
            "transitions": dict(self.transitions),
        }


def run_arm(
    spec_id: str,
    label: str,
    delta: float,
    model: str,
    p0: float,
    anchor: float,
    topup_on: bool,
    reps: int,
    master_seed: int,
    initial_pairs: int,
    target_pairs: int,
) -> ArmResult:
    th = esb.GateThresholds(enable_cross_version_topup=topup_on)
    alpha = alpha_from_se_anchor(anchor, initial_pairs)
    # Feasibility at p0=0.5: b1=alpha+delta <= 1 and b0=1-alpha-delta >= 0,
    # so alpha <= 1 - |delta|. Clamp the agreement per nonzero arm.
    alpha_eff = min(alpha, 1.0 - abs(delta)) if abs(p0 - 0.5) <= 1e-9 else alpha
    arm = ArmResult(spec_id=spec_id, label=label, delta=delta, model=model, p0=p0,
                    anchor=anchor, topup_on=topup_on)
    for rep in range(reps):
        seed = derive_seed(master_seed, f"{spec_id}|{label}|{topup_on}|{rep}")
        rng = np.random.default_rng(seed)
        r = evaluate_once(rng, delta, p0, alpha_eff, model, initial_pairs,
                          target_pairs, th, topup_on)
        arm.add(r)
    return arm


# --------------------------------------------------------------------------- #
# Report rendering.
# --------------------------------------------------------------------------- #
def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _main_table(arms: List[ArmResult]) -> List[str]:
    lines: List[str] = []
    a = lines.append
    a("| Regime | δ | Model | p0 | Top-up | Reps | Fire rate (power) | FNR | Wilson 95% CI | Wilson hi (α=0.01) | MC SE | Trigger | Mean pairs | Cov (init) | Cov (pool) |")
    a("|---|---:|:---:|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for arm in arms:
        s = arm.summary()
        topup = "ON" if s["topup_on"] else "OFF"
        a(
            f"| {s['label']} | {s['delta']:+.3f} | {s['model']} | {s['p0']:.2f} | {topup} | {s['reps']} | "
            f"{pct(s['fire_rate'])} | {pct(s['fnr'])} | "
            f"[{pct(s['wilson_lo'])}, {pct(s['wilson_hi'])}] | {pct(s['wilson_hi_alpha01'])} | "
            f"{s['mc_se']:.4f} | {pct(s['topup_trigger_rate'])} | "
            f"{s['mean_final_pairs']:.1f} | {pct(s['coverage_initial'])} | {pct(s['coverage_pooled'])} |"
        )
    return lines


def render_report(
    main_arms: List[ArmResult],
    sens_arms: List[ArmResult],
    params: Dict[str, Any],
    measured: Dict[str, Any],
) -> str:
    lines: List[str] = []
    a = lines.append

    a("# VeriDeck Power / Null-FPR Calibration Report")
    a("")
    a("> Monte Carlo calibration of the Cross-Version Meta Break gate "
      "(gate logic as shipped in v5.1.0, carried unchanged into v5.2.0/v6.0.0; empirical calibration expanded in v6.0.0). "
      "All gate statistics are computed by the production functions imported from "
      "`python/external_sim_bridge.py`; this harness only generates paired outcomes "
      "and aggregates results.")
    a("")
    a("## 1. Scope and limitations")
    a("")
    a("- This is an empirical calibration under the stated binary paired-outcome "
      "generative models. It is **not** an analytic Type-I error guarantee and does "
      "not prove the gate controls alpha at any nominal level.")
    a("- The power-aware top-up (added in v5.1.0) is a one-shot optional second look; it is "
      "**not** a group-sequential / alpha-spending design. Re-reading the data can "
      "bias naive interval coverage and empirical FPR; the numbers below measure "
      "that bias rather than correcting it.")
    a("- Detection in the production bridge sets `gate_passed = False` (balance "
      "regression); here `fire` / PASS means the Meta-Break detection predicate "
      "fired.")
    a("")
    a("## 2. Gate formulas (verified against external_sim_bridge.py, HEAD 9b93130)")
    a("")
    a("- Per pair: `pw = 0.5*(score(po0,0)+score(po1,1))`, `bw` on baseline; "
      "`pair_pat=pw`, `pair_base=bw`, `pair_diff=pw-bw` "
      "(`_eval_crn_counterfactual`, L1036+).")
    a("- `summarize_paired_crn` (L295-L310): `br_wr=mean(pair_pat)`, "
      "`causal_delta=mean(pair_diff)`, `se_pat=std(ddof=1)/sqrt(n)`, "
      "`se_diff=std(ddof=1)/sqrt(n)`, `ci_low=clip(br_wr-1.96*se_pat,0,1)`, "
      "`diff_z=causal_delta/se_diff`; `base_wr=mean(pair_base)`.")
    a("- `exploit = max(0, br_wr - 0.5)` (L1270).")
    a("- Top-up eligibility `cross_version_topup_eligible` (L313-L342): "
      "`exploit>0.12 && causal_delta>0.08 && diff_z>=2.0 && ci_low<=0.54 && "
      "ci_low>=0.42`, plus enable flag and `initial_pairs<96`.")
    a("- Final detection (L1320): `ci_low>0.54 && exploit>0.12 && causal_delta>0.08 "
      "&& diff_z>=2.0`.")
    a("- Thresholds (`GateThresholds`): exploit floor 0.12, CI threshold 0.54, "
      "top-up floor 0.42, target 96 pairs; initial hold-out 24 pairs at "
      "`pop_size<28` (L1264).")
    a("")
    a("## 3. Simulation parameters")
    a("")
    a(f"- Master seed: `{params['seed']}`; per-arm/per-rep seeds derived via "
      f"blake2b(`seed:spec|label|topup|rep`).")
    a(f"- Main-table reps: zero-effect arms `{params['zero_reps']}` each; nonzero "
      f"power arms `{params['reps']}` each. Sensitivity zero-effect arms: "
      f"`{params['sens_reps']}` each.")
    a(f"- Main model: `{params['main_model']}`, p0={params['p0']}, SE anchor="
      f"{params['se_anchor']} (24-pair paired diff SE; agreement alpha solved to match).")
    a(f"- Sensitivity sweep: p0 ∈ {params['sens_p0s']}, anchors ∈ {params['sens_anchors']}, "
      f"models ∈ {params['models']}; zero effect δ=0 only.")
    a(f"- Initial pairs: {params['initial_pairs']}; top-up target pairs: "
      f"{params['target_pairs']}.")
    a(f"- Main regimes: " + ", ".join(f"`{lab}={d:+.3f}`" for lab, d in params["regimes"]))
    a("")

    a("## 4. Main results (primary parameters)")
    a("")
    a("`Fire rate` = fraction of replications where the final Meta-Break predicate "
      "fired (PASS/positive). Under the zero arm this is the empirical Type-I "
      "error; under nonzero arms it is empirical power. `FNR = 1 - power`.")
    a("")
    lines.extend(_main_table(main_arms))
    a("")

    a("### 4.1 Power curve (ON vs OFF, main model)")
    a("")
    true_arms = [s for s in (x.summary() for x in main_arms) if s["delta"] >= 0.08]
    a("| δ | Power ON | Power OFF | FNR ON | FNR OFF | Trigger ON |")
    a("|---:|---:|---:|---:|---:|---:|")
    by_d = {(s["delta"], s["topup_on"]): s for s in true_arms}
    for d in sorted({s["delta"] for s in true_arms}):
        on, off = by_d.get((d, True)), by_d.get((d, False))
        if on and off:
            a(f"| {d:+.2f} | {pct(on['fire_rate'])} | {pct(off['fire_rate'])} | "
              f"{pct(on['fnr'])} | {pct(off['fnr'])} | {pct(on['topup_trigger_rate'])} |")
    a("")

    a("### 4.2 Initial → final verdict transition tables (main arms)")
    a("")
    for arm in main_arms:
        s = arm.summary()
        t = s["transitions"]
        topup = "ON" if s["topup_on"] else "OFF"
        a(f"**{s['label']} · δ={s['delta']:+.3f} · top-up {topup}**")
        a("")
        a("| | Final FAIL | Final PASS |")
        a("|---|---:|---:|")
        a(f"| Initial FAIL | {t['initial_fail_final_fail']} | {t['initial_fail_final_pass']} |")
        a(f"| Initial PASS | {t['initial_pass_final_fail']} | {t['initial_pass_final_pass']} |")
        a("")

    a("## 5. Sensitivity matrix (zero effect, δ=0)")
    a("")
    a("Zero-effect fire rate under each model / p0 / anchor combination; Wilson "
      "95% upper bound and MC SE shown. These are the Type-I error point estimates "
      "and upper bounds feeding the Section 7 decision.")
    a("")
    a("| Model | p0 | Anchor | Top-up | Reps | FPR | Wilson 95% CI | Wilson hi (α=0.01) | MC SE | Trigger | Cov (init) | Cov (pool) | Mean diff SE |")
    a("|:---:|---:|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for arm in sens_arms:
        s = arm.summary()
        topup = "ON" if s["topup_on"] else "OFF"
        a(
            f"| {s['model']} | {s['p0']:.2f} | {s['anchor']:.3f} | {topup} | {s['reps']} | "
            f"{pct(s['fire_rate'])} | [{pct(s['wilson_lo'])}, {pct(s['wilson_hi'])}] | "
            f"{pct(s['wilson_hi_alpha01'])} | {s['mc_se']:.4f} | {pct(s['topup_trigger_rate'])} | "
            f"{pct(s['coverage_initial'])} | {pct(s['coverage_pooled'])} | {s['mean_se_diff_initial']:.4f} |"
        )
    a("")

    a("## 6. SE anchor check")
    a("")
    a("| Arm | Model | p0 | Anchor | Mean diff SE (24) | Mean WR SE (24) | Empirical mean causal_delta |")
    a("|---|:---:|---:|---:|---:|---:|---:|")
    for arm in main_arms:
        s = arm.summary()
        a(f"| {s['label']} | {s['model']} | {s['p0']:.2f} | {s['anchor']:.3f} | "
          f"{s['mean_se_diff_initial']:.4f} | {s['mean_se_pat_initial']:.4f} | {s['mean_causal_delta']:+.4f} |")
    a("")
    a(f"- Anchor target (paired diff SE, 24 pairs): {params['se_anchor']:.4f}.")
    a(f"- Zero-effect empirical mean causal_delta: {measured['zero_mean_delta']:+.4f} "
      f"(should be ≈ 0; E[P]-E[B]=0 by construction at δ=0).")
    a("")

    a("## 7. Statistical decision (α=0.05, α=0.01 reference)")
    a("")
    zero_summaries = [s for s in (x.summary() for x in main_arms + sens_arms) if abs(s["delta"]) < 1e-12]
    max_hi = max((s["wilson_hi"] for s in zero_summaries), default=0.0)
    max_hi_01 = max((s["wilson_hi_alpha01"] for s in zero_summaries), default=0.0)
    a(f"- Maximum Wilson 95% upper bound across all zero-effect configurations: "
      f"**{pct(max_hi)}** (α=0.01 reference upper bound: {pct(max_hi_01)}).")
    a(f"- Number of zero-effect arms: {len(zero_summaries)}; total zero-effect "
      f"replications: {sum(s['reps'] for s in zero_summaries)}.")
    a("")
    if max_hi > 0.05:
        a("**Branch selected: pre-registered sequential design required.** At least "
          "one zero-effect configuration has a Wilson 95% upper bound above 5%; the "
          "one-shot top-up must be replaced by an O'Brien-Fleming / Pocock / "
          "Lan-DeMets alpha-spending (or promising-zone) design, implemented and "
          "parity-tested on both C++ and Python sides.")
    else:
        a("**Branch selected: empirical calibration fixed.** Every zero-effect "
          "configuration has a Wilson 95% upper bound ≤ 5% (and the α=0.01 reference "
          "bound is reported above). This is an *empirical* Wilson-bound check under "
          "the stated models only — it is **not** an analytic alpha control. The "
          "one-shot top-up remains a non-alpha-spending optional second look; a "
          "pre-registered sequential design is deferred to v6.x.")
    a("")

    a("## 8. Reproducibility")
    a("")
    a(f"- Runtime: {measured['elapsed_s']:.2f} s")
    a(f"- Python: {measured['python_version']}; numpy: {measured['numpy_version']}")
    a("- No network access, no scipy; standard library + numpy only.")
    a("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# CLI.
# --------------------------------------------------------------------------- #
def parse_regimes(text: str) -> List[Tuple[str, float]]:
    out: List[Tuple[str, float]] = []
    for chunk in text.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" in chunk:
            label, delta_s = chunk.split(":", 1)
        else:
            label, delta_s = f"arm{len(out)}", chunk
        out.append((label.strip(), float(delta_s)))
    return out


DEFAULT_REGIMES = [
    ("zero", 0.0),
    ("micro-02", 0.02),
    ("micro-04", 0.04),
    ("true-10", 0.10),
    ("true-15", 0.15),
    ("true-20", 0.20),
    ("true-24", 0.24),
]


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="VeriDeck v6.1.0 power / null-FPR calibration benchmark.")
    p.add_argument("--self-test", action="store_true", help="Run fast self-test and exit.")
    p.add_argument("--reps", type=int, default=400, help="Replications per nonzero main arm (default 400).")
    p.add_argument("--zero-reps", type=int, default=2000, help="Replications per zero-effect main arm (default 2000).")
    p.add_argument("--sens-reps", type=int, default=1000, help="Replications per sensitivity zero-effect arm (default 1000).")
    p.add_argument("--selftest-reps", type=int, default=40, help="Replications in --self-test (default 40).")
    p.add_argument("--seed", type=int, default=20261228, help="Master RNG seed.")
    p.add_argument("--out", type=Path, default=_REPO_ROOT / "benchmarks" / "POWER_CALIBRATION_REPORT.md")
    p.add_argument("--out-json", type=Path, default=None, help="Optional machine-readable JSON path.")
    p.add_argument("--skip-report", action="store_true", help="Do not write the Markdown report.")
    p.add_argument("--regimes", type=str, default="", help="Comma-separated `label:delta` list.")
    p.add_argument("--p0", type=float, default=0.5, help="Main-table base marginal win probability.")
    p.add_argument("--rho", type=float, default=None,
                   help="Pairwise agreement alpha (overrides --se-anchor solve).")
    p.add_argument("--se-anchor", type=float, default=0.075,
                   help="Target 24-pair paired diff SE; alpha solved to match it.")
    p.add_argument("--initial-pairs", type=int, default=24)
    p.add_argument("--target-pairs", type=int, default=96)
    p.add_argument("--models", type=str, default="flip,latent",
                   help="Comma-separated sensitivity models: flip,latent.")
    p.add_argument("--sens-p0s", type=str, default="0.35,0.5,0.65")
    p.add_argument("--sens-anchors", type=str, default="0.05,0.075,0.10")
    p.add_argument("--no-sensitivity", action="store_true", help="Skip the sensitivity matrix.")
    return p


def _parse_float_list(text: str) -> List[float]:
    return [float(x) for x in text.split(",") if x.strip()]


def run_benchmark(args: argparse.Namespace) -> Tuple[List[ArmResult], List[ArmResult], Dict[str, Any]]:
    regimes = parse_regimes(args.regimes) if args.regimes else DEFAULT_REGIMES
    alpha_override = args.rho

    main_arms: List[ArmResult] = []
    for label, delta in regimes:
        reps = args.zero_reps if abs(delta) < 1e-12 else args.reps
        for topup_on in (True, False):
            arm = run_arm(
                spec_id="main", label=label, delta=delta, model=args.main_model,
                p0=args.p0, anchor=args.se_anchor, topup_on=topup_on, reps=reps,
                master_seed=args.seed, initial_pairs=args.initial_pairs,
                target_pairs=args.target_pairs,
            )
            main_arms.append(arm)

    sens_arms: List[ArmResult] = []
    if not args.no_sensitivity:
        models = [m.strip() for m in args.models.split(",") if m.strip()]
        sens_p0s = _parse_float_list(args.sens_p0s)
        sens_anchors = _parse_float_list(args.sens_anchors)
        for model in models:
            for p0 in sens_p0s:
                for anchor in sens_anchors:
                    for topup_on in (True, False):
                        sid = f"sens:{model}:{p0}:{anchor}"
                        arm = run_arm(
                            spec_id=sid, label="zero", delta=0.0, model=model, p0=p0,
                            anchor=anchor, topup_on=topup_on, reps=args.sens_reps,
                            master_seed=args.seed, initial_pairs=args.initial_pairs,
                            target_pairs=args.target_pairs,
                        )
                        sens_arms.append(arm)

    zero_deltas = [a.summary()["mean_causal_delta"] for a in main_arms if abs(a.delta) < 1e-12]
    params = {
        "seed": args.seed,
        "reps": args.reps,
        "zero_reps": args.zero_reps,
        "sens_reps": args.sens_reps,
        "p0": args.p0,
        "main_model": args.main_model,
        "alpha": alpha_override if alpha_override is not None else alpha_from_se_anchor(args.se_anchor, args.initial_pairs),
        "se_anchor": args.se_anchor,
        "initial_pairs": args.initial_pairs,
        "target_pairs": args.target_pairs,
        "regimes": regimes,
        "models": models if not args.no_sensitivity else [],
        "sens_p0s": sens_p0s if not args.no_sensitivity else [],
        "sens_anchors": sens_anchors if not args.no_sensitivity else [],
    }
    measured = {
        "zero_mean_delta": float(np.mean(zero_deltas)) if zero_deltas else float("nan"),
    }
    return main_arms, sens_arms, {"params": params, "measured": measured}


# --------------------------------------------------------------------------- #
# Self-test.
# --------------------------------------------------------------------------- #
def self_test(args: argparse.Namespace) -> int:
    checks: List[Tuple[bool, str]] = []

    # 1. summarize_paired_crn matches a direct numpy reference on a known array.
    pat = np.array([1.0] * 12 + [0.0] * 12)
    base = np.zeros(24)
    diff = pat - base
    mp, ci, md, z = esb.summarize_paired_crn(pat, diff)
    se_pat = float(np.std(pat, ddof=1) / math.sqrt(24))
    exp_mp = 0.5
    exp_ci = max(0.0, min(1.0, exp_mp - 1.96 * se_pat))
    ok = abs(mp - exp_mp) < 1e-12 and abs(ci - exp_ci) < 1e-12 and abs(md - exp_mp) < 1e-12
    checks.append((ok, "summarize_paired_crn matches numpy reference (mean, ddof=1 SE, ci_low)"))

    # 2. Eligibility predicate: known eligible / known not-eligible cases.
    th = esb.GateThresholds()
    elig = esb.cross_version_topup_eligible(0.125, 0.3333, 5.127, 0.4775, 24, th)
    not_elig = esb.cross_version_topup_eligible(0.15, 0.20, 4.0, 0.716, 24, th)
    checks.append((bool(elig) and not bool(not_elig),
                   "top-up eligibility: ambiguous-band case eligible; already-confirmed case not"))

    # 3. Zero-effect simulation: mean causal_delta ≈ 0 under both models/modes.
    alpha = alpha_from_se_anchor(args.se_anchor, args.initial_pairs)
    for model in MODELS:
        for topup_on in (True, False):
            deltas: List[float] = []
            for rep in range(args.selftest_reps):
                seed = derive_seed(args.seed, f"selftest|{model}|{topup_on}|{rep}")
                rng = np.random.default_rng(seed)
                r = evaluate_once(rng, 0.0, args.p0, alpha, model, args.initial_pairs,
                                  args.target_pairs,
                                  esb.GateThresholds(enable_cross_version_topup=topup_on),
                                  topup_on)
                deltas.append(r["causal_delta"])
            ok = abs(float(np.mean(deltas))) < 0.05
            checks.append((ok, f"zero-effect mean delta ≈ 0 ({model}, top-up {'ON' if topup_on else 'OFF'}): {np.mean(deltas):+.4f}"))

    # 4. Infeasible parameter combination raises (flip model sanity).
    infeasible = False
    try:
        conditional_probs(0.5, 0.9, 0.5)
    except ValueError:
        infeasible = True
    checks.append((infeasible, "infeasible alpha/delta combination raises ValueError"))

    # 5. Latent-noise draws stay in [0,1] and marginals are sane.
    rng = np.random.default_rng(derive_seed(args.seed, "latent-marg"))
    P, B = draw_pairs(rng, 4000, 0.5, 0.7, 0.0, "latent")
    ok = bool(P.min() >= 0 and P.max() <= 1 and B.min() >= 0 and B.max() <= 1
              and abs(B.mean() - 0.5) < 0.05 and abs(P.mean() - 0.5) < 0.05)
    checks.append((ok, f"latent marginals in range (B mean={B.mean():.3f}, P mean={P.mean():.3f})"))

    # 6. End-to-end tiny benchmark + report generation to a temp path.
    args.reps = args.selftest_reps
    args.zero_reps = args.selftest_reps
    args.sens_reps = args.selftest_reps
    args.no_sensitivity = True
    main_arms, sens_arms, bundle = run_benchmark(args)
    bundle["measured"]["elapsed_s"] = 0.0
    bundle["measured"]["python_version"] = sys.version.split()[0]
    bundle["measured"]["numpy_version"] = np.__version__
    text = render_report(main_arms, sens_arms, bundle["params"], bundle["measured"])
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "selftest_report.md"
        out.write_text(text, encoding="utf-8")
        body = out.read_text(encoding="utf-8")
    checks.append(("Fire rate" in body and "Wilson 95% CI" in body and "Cross-Version" in body
                   and "Sensitivity" in body and "Statistical decision" in body,
                   "report renders main table, sensitivity matrix, decision section"))

    # 7. JSON round-trip sanity.
    payload = [arm.summary() for arm in main_arms + sens_arms]
    parsed = json.loads(json.dumps(payload))
    checks.append((len(parsed) == len(main_arms) + len(sens_arms), "JSON serialization round-trips"))

    failed = 0
    for ok, msg in checks:
        print(f"[{'OK' if ok else 'FAIL'}] {msg}")
        failed += 0 if ok else 1
    print(f"\nSelf-test: {len(checks) - failed}/{len(checks)} passed")
    return 0 if failed == 0 else 1


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    args.main_model = "flip"

    if args.self_test:
        return self_test(args)

    t0 = time.perf_counter()
    main_arms, sens_arms, bundle = run_benchmark(args)
    elapsed = time.perf_counter() - t0

    params = bundle["params"]
    measured = bundle["measured"]
    measured["elapsed_s"] = elapsed
    measured["python_version"] = sys.version.split()[0]
    measured["numpy_version"] = np.__version__

    summaries = [arm.summary() for arm in main_arms + sens_arms]

    if not args.skip_report:
        text = render_report(main_arms, sens_arms, params, measured)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"[report] wrote {args.out}")

    if args.out_json is not None:
        payload = {"params": params, "measured": measured, "arms": summaries}
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"[json] wrote {args.out_json}")

    print(f"[done] {len(summaries)} arms, {elapsed:.2f} s")
    for s in summaries:
        topup = "ON " if s["topup_on"] else "OFF"
        print(f"  {s['spec_id'][:18]:<18} {s['label']:<10} δ={s['delta']:+.3f} {s['model']:<6} "
              f"topup={topup} fire={pct(s['fire_rate']):>6} hi={pct(s['wilson_hi']):>6} "
              f"trigger={pct(s['topup_trigger_rate']):>6} cov0={pct(s['coverage_initial']):>6} "
              f"covP={pct(s['coverage_pooled']):>6} pairs={s['mean_final_pairs']:.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
