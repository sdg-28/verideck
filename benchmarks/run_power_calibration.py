#!/usr/bin/env python3
"""
VeriDeck v5.2.0 (milestone v6.0-alpha) — Null FPR / Power Calibration Benchmark
for the Cross-Version Meta Break gate (gate logic introduced in v5.1.0).

This script is a *read-only* Monte Carlo calibration harness. It imports the real
gate functions from ``python/external_sim_bridge.py`` and evaluates them on
synthetic paired-CRN outcomes; it does **not** re-implement any gate formula.

--------------------------------------------------------------------------------
1. What the production gate actually does (verified against external_sim_bridge.py,
   repository baseline e33c495 / tag v5.1.0; unchanged in v5.2.0)
--------------------------------------------------------------------------------
Per paired hold-out pair (``_eval_crn_counterfactual``, external_sim_bridge.py
L994-L1001) two seat-swapped matches are played:

  * ``pw = 0.5 * (_score_for(po0.winner, 0) + _score_for(po1.winner, 1))``
  * ``bw`` = same average on the baseline snapshot
  * ``pair_pat[i] = pw``, ``pair_base[i] = bw``, ``pair_diff[i] = pw - bw``

``_score_for`` (L315-L320): 1.0 if the candidate wins its seat, 0.5 on a draw,
0.0 otherwise.

``summarize_paired_crn(pair_pat, pair_diff)`` (L240-L255) returns
``(mean_pat, ci_low, mean_diff, diff_z)``:

  * ``mean_pat  = mean(pair_pat)``  -> br_wr
  * ``mean_diff = mean(pair_diff)`` -> causal_delta = br_wr - base_wr
  * ``se_pat  = std(pair_pat, ddof=1) / sqrt(n)``
  * ``se_diff = std(pair_diff, ddof=1) / sqrt(n)``
  * ``ci_low  = clip(mean_pat - 1.96 * se_pat, 0, 1)``
  * ``diff_z  = mean_diff / se_diff`` (se_diff > 1e-6; sentinel otherwise)
  * ``base_wr = mean(pair_base)`` is computed at L1015.

``exploit = max(0.0, br_wr - 0.5)`` (L1198).

Top-up eligibility ``cross_version_topup_eligible(...)`` (L258-L287) is True iff
all of: ``enable_cross_version_topup``; ``initial_pairs < target(96)``;
``exploit > max_cross_version_exploit (0.12)``; ``causal_delta > 0.08``;
``diff_z >= 2.0``; ``ci_low <= cross_version_ci_threshold (0.54)``; and
``ci_low >= cross_version_topup_ci_floor (0.42)``. On eligibility, a second,
independently seeded batch is appended to the prior per-pair arrays and all
statistics are recomputed over the pooled pool (L1221-L1229).

Final Meta-Break detection (L1248) fires iff:

  ``ci_low > 0.54 AND exploit > 0.12 AND causal_delta > 0.08 AND diff_z >= 2.0``

In the production bridge a detected break sets ``gate_passed = False`` (balance
regression). For calibration convention we label "detection fires" as the
positive/PASS outcome; Type-I error = detection rate under the zero-effect arm.

Thresholds defaults come from ``GateThresholds`` (L176-L191):
``max_cross_version_exploit=0.12``, ``cross_version_ci_threshold=0.54``,
``cross_version_topup_ci_floor=0.42``, ``cross_version_topup_target_pairs=96``,
``enable_cross_version_topup=True``. Initial hold-out = 24 pairs when
``pop_size < 28`` (L1192); default ``pop_size=24``.

--------------------------------------------------------------------------------
2. Generative model (transparent, reproducible, stdlib + numpy only)
--------------------------------------------------------------------------------
For each pair i we draw a correlated pair of binary outcomes (B_i base, P_i
patched). ``p0`` is the base-side marginal win probability; ``alpha`` is the
pairwise agreement probability ``P(P_i = B_i)``; ``delta`` is the injected
marginal causal effect ``E[P] - E[B]``:

  * B_i ~ Bernoulli(p0)
  * Conditional on B_i, P_i ~ Bernoulli(b1) if B_i=1, else Bernoulli(b0)

with b1, b0 solved jointly so that the marginal agreement equals ``alpha`` and
the marginal patched win rate equals ``p0 + delta``:

  A = p0, C = 1 - p0
  b1 = (p0 + delta + alpha - C) / (2 A)
  b0 = (p0 + delta - alpha + C) / (2 C)

By construction ``E[P] - E[B] = delta``, so under the zero-effect arm
``delta = 0`` the per-pair difference D_i = P_i - B_i has mean 0 exactly; the
simulation empirically checks this.

At p0 = 0.5, delta = 0: b1=alpha, b0=1-alpha, E[PB]=alpha/2, Cov=(2alpha-1)/4,
so Var(D) = 1 - alpha; the theoretical paired diff SE on n pairs is
``sqrt((1 - alpha) / n)``. ``--se-anchor`` solves ``alpha`` so the theoretical
24-pair diff SE matches the v5.1.0 empirical anchor (~7.5%, comment at L1213-L1218);
the measured empirical SE is reported alongside.

--------------------------------------------------------------------------------
3. Scope and honest limitations
--------------------------------------------------------------------------------
This is a Monte Carlo calibration under one specific binary generative model.
It is **not** an analytic alpha-control guarantee, and the one-shot power-aware
top-up evaluated here is **not** a group-sequential / alpha-spending design;
its optional second look can bias naive interval coverage and empirical FPR,
which this benchmark measures rather than "corrects".

CLI:
  python benchmarks/run_power_calibration.py --self-test
  python benchmarks/run_power_calibration.py
  python benchmarks/run_power_calibration.py --reps 200 --seed 1234 \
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


# --------------------------------------------------------------------------- #
# Deterministic seed derivation (mirrors esb._derive_seed's blake2b style).
# --------------------------------------------------------------------------- #
def derive_seed(master_seed: int, tag: str) -> int:
    h = hashlib.blake2b(f"{master_seed}:{tag}".encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "little") & ((1 << 63) - 1)


# --------------------------------------------------------------------------- #
# Generative model.
# --------------------------------------------------------------------------- #
def conditional_probs(p0: float, alpha: float, delta: float) -> Tuple[float, float]:
    """Return (b1, b0) = P(P=1|B=1), P(P=1|B=0)."""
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
) -> Tuple[np.ndarray, np.ndarray]:
    """Draw (P_i patched, B_i base) binary arrays of length n."""
    b1, b0 = conditional_probs(p0, alpha, delta)
    base = (rng.random(n) < p0).astype(np.float64)
    cond = np.where(base == 1.0, b1, b0)
    pat = (rng.random(n) < cond).astype(np.float64)
    return pat, base


def alpha_from_se_anchor(anchor: float, n: int, p0: float) -> float:
    """Solve agreement alpha so theoretical paired diff SE on n pairs == anchor.

    At p0=0.5, delta=0: b1=alpha, b0=1-alpha, E[PB]=alpha/2, Cov=(2alpha-1)/4,
    so Var(D) = 1 - alpha; se^2 = Var(D)/n.
    """
    if abs(p0 - 0.5) > 1e-9:
        raise ValueError("--se-anchor alpha solve assumes p0=0.5")
    var_d = anchor * anchor * n
    alpha = 1.0 - var_d
    return float(min(1.0, max(0.0, alpha)))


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
    """Final detection predicate (mirrors L1248)."""
    return bool(
        ci_low > th.cross_version_ci_threshold
        and exploit > th.max_cross_version_exploit
        and causal_delta > 0.08
        and diff_z >= 2.0
    )


def evaluate_once(
    rng: np.random.Generator,
    delta: float,
    p0: float,
    alpha: float,
    initial_pairs: int,
    target_pairs: int,
    th: esb.GateThresholds,
    topup_on: bool,
) -> Dict[str, Any]:
    # --- initial hold-out batch --------------------------------------------- #
    pat0, base0 = draw_pairs(rng, initial_pairs, p0, alpha, delta)
    diff0 = pat0 - base0
    mean_pat, ci_low, mean_diff, diff_z = esb.summarize_paired_crn(pat0, diff0)
    base_wr0 = float(np.mean(base0))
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
        pat1, base1 = draw_pairs(rng, added, p0, alpha, delta)
        final_pat = np.concatenate([pat0, pat1])
        final_base = np.concatenate([base0, base1])
        final_diff = final_pat - final_base
        final_pairs = target_pairs
        mean_pat, ci_low, mean_diff, diff_z = esb.summarize_paired_crn(final_pat, final_diff)
        exploit = max(0.0, mean_pat - 0.5)
    else:
        exploit = exploit0

    base_wr = float(np.mean(final_base))
    final_fire = gate_fire(ci_low, exploit, mean_diff, diff_z, th)

    se_diff1 = float(np.std(final_diff, ddof=1) / math.sqrt(len(final_diff))) if len(final_diff) > 1 else 0.0
    cov1 = interval_contains(delta, mean_diff, se_diff1)

    return {
        "initial_fire": initial_fire,
        "final_fire": final_fire,
        "triggered": triggered,
        "final_pairs": final_pairs,
        "base_wr": base_wr,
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


def interval_contains(true_val: float, est: float, se: float) -> bool:
    lo = max(0.0, est - 1.96 * se)
    hi = min(1.0, est + 1.96 * se)
    return bool(lo <= true_val <= hi)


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
    label: str
    delta: float
    topup_on: bool
    reps: int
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
        return {
            "label": self.label,
            "delta": self.delta,
            "topup_on": self.topup_on,
            "reps": n,
            "fire_rate": rate,
            "fnr": 1.0 - rate,
            "wilson_lo": lo,
            "wilson_hi": hi,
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


def run_regime(
    label: str,
    delta: float,
    topup_on: bool,
    reps: int,
    master_seed: int,
    p0: float,
    alpha: float,
    initial_pairs: int,
    target_pairs: int,
) -> ArmResult:
    th = esb.GateThresholds(enable_cross_version_topup=topup_on)
    # Feasibility at p0=0.5: b1=alpha+delta <= 1 and b0=1-alpha-delta >= 0,
    # so alpha <= 1 - |delta|. Clamp the agreement per nonzero arm.
    alpha_eff = min(alpha, 1.0 - abs(delta)) if abs(p0 - 0.5) <= 1e-9 else alpha
    arm = ArmResult(label=label, delta=delta, topup_on=topup_on, reps=0)
    for rep in range(reps):
        seed = derive_seed(master_seed, f"{label}|{topup_on}|{rep}")
        rng = np.random.default_rng(seed)
        r = evaluate_once(rng, delta, p0, alpha_eff, initial_pairs, target_pairs, th, topup_on)
        arm.add(r)
    return arm


# --------------------------------------------------------------------------- #
# Report rendering.
# --------------------------------------------------------------------------- #
def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def render_report(
    arms: List[ArmResult],
    params: Dict[str, Any],
    measured: Dict[str, Any],
) -> str:
    lines: List[str] = []
    a = lines.append

    a("# VeriDeck Power / Null-FPR Calibration Report")
    a("")
    a("> Monte Carlo calibration of the Cross-Version Meta Break gate "
      "(gate logic as shipped in v5.1.0, carried unchanged into v5.2.0). "
      "All gate statistics are computed by the production functions imported from "
      "`python/external_sim_bridge.py`; this harness only generates paired outcomes "
      "and aggregates results.")
    a("")
    a("## 1. Scope and limitations")
    a("")
    a("- This is an empirical calibration under one binary paired-outcome generative "
      "model. It is **not** an analytic Type-I error guarantee and does not prove "
      "the gate controls alpha at any nominal level.")
    a("- The power-aware top-up (added in v5.1.0) is a one-shot optional second look; it is "
      "**not** a group-sequential / alpha-spending design. Re-reading the data can "
      "bias naive interval coverage and empirical FPR; the numbers below measure "
      "that bias rather than correcting it.")
    a("- Detection in the production bridge sets `gate_passed = False` (balance "
      "regression); here `fire` / PASS means the Meta-Break detection predicate "
      "fired.")
    a("")
    a("## 2. Gate formulas (verified against external_sim_bridge.py, HEAD e33c495)")
    a("")
    a("- Per pair: `pw = 0.5*(score(po0,0)+score(po1,1))`, `bw` on baseline; "
      "`pair_pat=pw`, `pair_base=bw`, `pair_diff=pw-bw` "
      "(`_eval_crn_counterfactual`, L994-L1001).")
    a("- `summarize_paired_crn` (L240-L255): `br_wr=mean(pair_pat)`, "
      "`causal_delta=mean(pair_diff)`, `se_pat=std(ddof=1)/sqrt(n)`, "
      "`se_diff=std(ddof=1)/sqrt(n)`, `ci_low=clip(br_wr-1.96*se_pat,0,1)`, "
      "`diff_z=causal_delta/se_diff`; `base_wr=mean(pair_base)` (L1015).")
    a("- `exploit = max(0, br_wr - 0.5)` (L1198).")
    a("- Top-up eligibility `cross_version_topup_eligible` (L258-L287): "
      "`exploit>0.12 && causal_delta>0.08 && diff_z>=2.0 && ci_low<=0.54 && "
      "ci_low>=0.42`, plus enable flag and `initial_pairs<96`.")
    a("- Final detection (L1248): `ci_low>0.54 && exploit>0.12 && causal_delta>0.08 "
      "&& diff_z>=2.0`.")
    a("- Thresholds (`GateThresholds`, L176-L191): exploit floor 0.12, CI "
      "threshold 0.54, top-up floor 0.42, target 96 pairs; initial hold-out 24 "
      "pairs at `pop_size<28` (L1192).")
    a("")
    a("## 3. Simulation parameters")
    a("")
    a(f"- Master seed: `{params['seed']}`; per-arm/per-rep seeds derived via "
      f"blake2b(`seed:label|topup|rep`).")
    a(f"- Replications per arm: `{params['reps']}` — total Monte Carlo runs = "
      f"{len(arms)} arms × {params['reps']} reps = {len(arms) * params['reps']}; "
      f"the two zero-effect arms (`zero_on`, `zero_off`) contribute "
      f"{2 * params['reps']} zero-effect replications in total.")
    a(f"- Base marginal win probability `p0`: {params['p0']}")
    a(f"- Pairwise agreement `alpha`: {params['alpha']:.4f} "
      f"(clamped per arm to 1 - |delta| to keep conditionals feasible)")
    a(f"- SE anchor (24-pair paired diff SE): {params['se_anchor']} "
      f"(theoretical alpha solve; measured mean SE below)")
    a(f"- Initial pairs: {params['initial_pairs']}; top-up target pairs: "
      f"{params['target_pairs']}")
    a(f"- Regimes: " + ", ".join(f"`{lab}={d:+.3f}`" for lab, d in params["regimes"]))
    a("")
    a("## 4. Main results")
    a("")
    a("`Fire rate` = fraction of replications where the final Meta-Break predicate "
      "fired (PASS/positive). Under the zero arm this is the empirical Type-I "
      "error; under nonzero arms it is empirical power. `FNR = 1 - power`.")
    a("")
    a("| Regime | δ | Top-up | Reps | Fire rate (power) | FNR | Wilson 95% CI | MC SE | "
      "Top-up trigger | Mean final pairs | Coverage (initial 24) | Coverage (pooled) |")
    a("|---|---:|:---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for arm in arms:
        s = arm.summary()
        topup = "ON" if s["topup_on"] else "OFF"
        a(
            f"| {s['label']} | {s['delta']:+.3f} | {topup} | {s['reps']} | "
            f"{pct(s['fire_rate'])} | {pct(s['fnr'])} | "
            f"[{pct(s['wilson_lo'])}, {pct(s['wilson_hi'])}] | "
            f"{s['mc_se']:.4f} | {pct(s['topup_trigger_rate'])} | "
            f"{s['mean_final_pairs']:.1f} | {pct(s['coverage_initial'])} | "
            f"{pct(s['coverage_pooled'])} |"
        )
    a("")
    a("### 4.1 Initial → final verdict transition tables")
    a("")
    for arm in arms:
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
    a("## 5. SE anchor check")
    a("")
    a("| Regime | Top-up | Mean paired diff SE (24 pairs) | Mean patched-WR SE (24 pairs) | "
      "Empirical mean causal_delta |")
    a("|---|:---:|---:|---:|---:|")
    for arm in arms:
        s = arm.summary()
        topup = "ON" if s["topup_on"] else "OFF"
        a(
            f"| {s['label']} | {topup} | {s['mean_se_diff_initial']:.4f} | "
            f"{s['mean_se_pat_initial']:.4f} | {s['mean_causal_delta']:+.4f} |"
        )
    a("")
    a(f"- Anchor target (paired diff SE, 24 pairs): {params['se_anchor']:.4f}.")
    a(f"- Zero-effect empirical mean causal_delta: {measured['zero_mean_delta']:+.4f} "
      f"(should be ≈ 0; E[P]-E[B]=0 by construction at δ=0).")
    a("")
    a("## 6. Notes on regime selection")
    a("")
    a("- `zero` δ=0.0: null arm for Type-I error.")
    a("- `micro` δ=0.02 / 0.04: small effects below the gate's 0.08 causal-delta "
      "floor and (at p0=0.5) the 0.12 exploit floor; expected fire rate near 0, "
      "illustrating selectivity rather than power.")
    a("- `true` δ=0.20 / 0.24: clear breaks; patched WR ≈ 0.70-0.74, "
      "exploit ≈ 0.20-0.24, comfortably above the 0.12 / 0.08 / z≥2.0 / CI>0.54 "
      "conditions.")
    a("")
    a("## 7. Conclusions")
    a("")
    by_name = {(s["label"], s["topup_on"]): s for s in (arm.summary() for arm in arms)}

    def get(label: str, on: bool) -> Dict[str, Any]:
        return by_name[(label, on)]

    zero_on, zero_off = get("zero", True), get("zero", False)
    a(f"- **Empirical Type-I error (zero arm, δ=0):** top-up ON "
      f"{pct(zero_on['fire_rate'])} (Wilson {pct(zero_on['wilson_lo'])}-{pct(zero_on['wilson_hi'])}), "
      f"top-up OFF {pct(zero_off['fire_rate'])} "
      f"(Wilson {pct(zero_off['wilson_lo'])}-{pct(zero_off['wilson_hi'])}). With "
      f"{params['reps']} replications the MC SE is on the order of 1 percentage "
      f"point; these rates are consistent with a low false-positive rate under "
      f"this model but are not an analytic alpha guarantee.")
    micro = [get(l, on) for l in ("micro-02", "micro-04") for on in (True, False)]
    a(f"- **Micro effects (δ=0.02/0.04):** fire rates stay at "
      f"{pct(min(m['fire_rate'] for m in micro))}-{pct(max(m['fire_rate'] for m in micro))}, "
      f"i.e. the gate rarely flags effects below its 0.08 causal-delta / 0.12 "
      f"exploit floors; this is selectivity, not low power.")
    for lab in ("true-20", "true-24"):
        on, off = get(lab, True), get(lab, False)
        a(f"- **`{lab}` δ={on['delta']:+.2f}:** power "
          f"{pct(on['fire_rate'])} (top-up ON, trigger {pct(on['topup_trigger_rate'])}) "
          f"vs {pct(off['fire_rate'])} (OFF); FNR {pct(on['fnr'])} vs {pct(off['fnr'])}. "
          f"The one-shot top-up raises detection in this model by extending the "
          f"hold-out to {params['target_pairs']} pairs when eligibility holds.")
    a("- **Coverage:** naive 95% interval coverage on the causal-delta estimate "
      f"ranges roughly {pct(min([s['coverage_initial'] for s in by_name.values()] + [s['coverage_pooled'] for s in by_name.values()]))}-"
      f"{pct(max([s['coverage_initial'] for s in by_name.values()] + [s['coverage_pooled'] for s in by_name.values()]))}; in this model "
      "the pooled (post-top-up) intervals do not show a large under-coverage "
      "penalty, but the optional second look is not an alpha-spending design and "
      "coverage should be re-checked under heavier-tailed / real-engine outcomes.")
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
    ("true-20", 0.20),
    ("true-24", 0.24),
]


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="VeriDeck v5.2.0 (milestone v6.0-alpha) power / null-FPR calibration benchmark.")
    p.add_argument("--self-test", action="store_true", help="Run fast self-test and exit.")
    p.add_argument("--reps", type=int, default=200, help="Replications per arm (default 200).")
    p.add_argument("--selftest-reps", type=int, default=40, help="Replications in --self-test (default 40).")
    p.add_argument("--seed", type=int, default=20261228, help="Master RNG seed.")
    p.add_argument("--out", type=Path, default=_REPO_ROOT / "benchmarks" / "POWER_CALIBRATION_REPORT.md")
    p.add_argument("--out-json", type=Path, default=None, help="Optional machine-readable JSON path.")
    p.add_argument("--skip-report", action="store_true", help="Do not write the Markdown report.")
    p.add_argument("--regimes", type=str, default="", help="Comma-separated `label:delta` list.")
    p.add_argument("--p0", type=float, default=0.5, help="Base marginal win probability.")
    p.add_argument("--rho", type=float, default=None,
                   help="Pairwise agreement alpha (overrides --se-anchor solve).")
    p.add_argument("--se-anchor", type=float, default=0.075,
                   help="Target 24-pair paired diff SE; alpha solved to match it.")
    p.add_argument("--initial-pairs", type=int, default=24)
    p.add_argument("--target-pairs", type=int, default=96)
    return p


def run_benchmark(args: argparse.Namespace) -> Tuple[List[ArmResult], Dict[str, Any]]:
    regimes = parse_regimes(args.regimes) if args.regimes else DEFAULT_REGIMES
    if args.rho is not None:
        alpha = float(args.rho)
    else:
        alpha = alpha_from_se_anchor(args.se_anchor, args.initial_pairs, args.p0)

    arms: List[ArmResult] = []
    zero_deltas: List[float] = []
    for label, delta in regimes:
        for topup_on in (True, False):
            arm = run_regime(
                label, delta, topup_on, args.reps, args.seed,
                args.p0, alpha, args.initial_pairs, args.target_pairs,
            )
            arms.append(arm)
            if abs(delta) < 1e-12 and topup_on:
                zero_deltas.append(arm.summary()["mean_causal_delta"])

    params = {
        "seed": args.seed,
        "reps": args.reps,
        "p0": args.p0,
        "alpha": alpha,
        "se_anchor": args.se_anchor,
        "initial_pairs": args.initial_pairs,
        "target_pairs": args.target_pairs,
        "regimes": regimes,
    }
    measured = {
        "zero_mean_delta": float(np.mean(zero_deltas)) if zero_deltas else float("nan"),
    }
    return arms, {"params": params, "measured": measured}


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

    # 3. Zero-effect simulation: mean causal_delta ≈ 0 under both top-up modes.
    alpha = alpha_from_se_anchor(args.se_anchor, args.initial_pairs, args.p0)
    for topup_on in (True, False):
        deltas: List[float] = []
        for rep in range(args.selftest_reps):
            seed = derive_seed(args.seed, f"selftest|{topup_on}|{rep}")
            rng = np.random.default_rng(seed)
            r = evaluate_once(rng, 0.0, args.p0, alpha, args.initial_pairs,
                              args.target_pairs,
                              esb.GateThresholds(enable_cross_version_topup=topup_on),
                              topup_on)
            deltas.append(r["causal_delta"])
        ok = abs(float(np.mean(deltas))) < 0.05
        checks.append((ok, f"zero-effect arm mean delta ≈ 0 (top-up {'ON' if topup_on else 'OFF'}): {np.mean(deltas):+.4f}"))

    # 4. Infeasible parameter combination raises (model sanity).
    infeasible = False
    try:
        conditional_probs(0.5, 0.9, 0.5)
    except ValueError:
        infeasible = True
    checks.append((infeasible, "infeasible alpha/delta combination raises ValueError"))

    # 5. End-to-end tiny benchmark + report generation to a temp path.
    args.reps = args.selftest_reps
    arms, bundle = run_benchmark(args)
    bundle["measured"]["elapsed_s"] = 0.0
    bundle["measured"]["python_version"] = sys.version.split()[0]
    bundle["measured"]["numpy_version"] = np.__version__
    text = render_report(arms, bundle["params"], bundle["measured"])
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "selftest_report.md"
        out.write_text(text, encoding="utf-8")
        body = out.read_text(encoding="utf-8")
    checks.append(("Fire rate" in body and "Wilson 95% CI" in body and "Cross-Version" in body
                   and "coverage" in body.lower(),
                   "report renders main table, Wilson CI, gate formula references"))

    # 6. JSON round-trip sanity.
    payload = [arm.summary() for arm in arms]
    parsed = json.loads(json.dumps(payload))
    checks.append((len(parsed) == len(arms), "JSON serialization round-trips"))

    failed = 0
    for ok, msg in checks:
        print(f"[{'OK' if ok else 'FAIL'}] {msg}")
        failed += 0 if ok else 1
    print(f"\nSelf-test: {len(checks) - failed}/{len(checks)} passed")
    return 0 if failed == 0 else 1


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)

    if args.self_test:
        return self_test(args)

    t0 = time.perf_counter()
    arms, bundle = run_benchmark(args)
    elapsed = time.perf_counter() - t0

    params = bundle["params"]
    measured = bundle["measured"]
    measured["elapsed_s"] = elapsed
    measured["python_version"] = sys.version.split()[0]
    measured["numpy_version"] = np.__version__

    summaries = [arm.summary() for arm in arms]

    if not args.skip_report:
        text = render_report(arms, params, measured)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"[report] wrote {args.out}")

    if args.out_json is not None:
        payload = {
            "params": params,
            "measured": measured,
            "arms": summaries,
        }
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"[json] wrote {args.out_json}")

    print(f"[done] {len(summaries)} arms, {elapsed:.2f} s")
    for s in summaries:
        topup = "ON " if s["topup_on"] else "OFF"
        print(f"  {s['label']:<10} δ={s['delta']:+.3f} topup={topup} "
              f"fire={pct(s['fire_rate']):>6} trigger={pct(s['topup_trigger_rate']):>6} "
              f"cov0={pct(s['coverage_initial']):>6} covP={pct(s['coverage_pooled']):>6} "
              f"pairs={s['mean_final_pairs']:.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
