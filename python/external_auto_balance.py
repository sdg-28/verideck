#!/usr/bin/env python3
"""
VeriDeck v6.2.0 Universal External-Engine Multi-Objective Auto-Balancer
(Baseline-Cached Cross-Version Repair + Preservation-Driven RBF Surrogate ES + Rollback Guard + Pareto Frontier).

Automatically tunes continuous (`float`) and discrete (`int`) numeric parameters of ANY
external JSON-Stdio battle simulator (C++/Unreal/Unity/Rust/Go/Python) without rewriting
game rules in `.card` DSL, using a strict 3-seed anti-overfitting protocol:

  Stage 1 (Train Seed — Baseline-Cached Adaptive Diagonal ES + Axis/Diagonal Probes):
    - Evaluates the optional healthy `--reference-cmd` ONCE on `train_seed` (reused via
      `cached_base` across all candidates -> zero redundant baseline overhead), capturing
      both intra-version balance health AND same-version-mirror-immune Cross-Version Meta
      Breaks against the reference release.
    - Explores the bounded continuous/discrete parameter box using structured axis +
      multi-knob diagonal probes in Gen 0 followed by `(mu, lambda)` elitist adaptive
      diagonal-sigma Evolution Strategy.
    - Jointly minimizes Designer Target-Meta Loss (first-player WR vs `target_p0_wr`,
      empirical exploitability, Red-Team threat, Cross-Version causal exploit, Meta
      entropy vs `target_entropy`, fast OTK, loops, and optional `target_avg_turns`) and
      normalized L1 Edit Cost.

  Stage 2 (Independent Hold-out Seed — Baseline-Cached Pareto Frontier Verification):
    - Extracts non-dominated `(Loss × Edit Cost)` representatives and re-verifies them on
      an independent `--holdout-seed` with full PSRO + CRN Counterfactual Gate.

  Stage 3 (Independent Final Seed — Unbiased Champion Confirmation):
    - Confirms the selected champion on a 3rd disjoint `--final-seed` to eliminate Max-of-K
      selection bias, writing `recommended_external_patch.json`, `pareto_frontier.json`,
      and optional GitHub PR Markdown audit summary.

Usage:
  python python/external_auto_balance.py --self-test --workers 4
  python python/external_auto_balance.py \\
    --cmd-template "./build/verideck_cpp_arena_demo --sniper-chrono-mult {sniper_chrono_mult} --p0-speed-bonus {p0_speed_bonus}" \\
    --reference-cmd "./build/verideck_cpp_arena_demo --sniper-chrono-mult 1.05 --p0-speed-bonus 0.0" \\
    --param sniper_chrono_mult:float:1.0:2.5:2.35 \\
    --param p0_speed_bonus:float:-0.2:0.5:0.35 \\
    --workers 4 --out-patch repaired_params.json --out-pareto repaired_pareto.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shlex
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_DIR = Path(__file__).resolve().parent
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))

import external_sim_bridge as esb  # noqa: E402
import pr_comment as prc  # noqa: E402

EXT_BALANCER_VERSION = "6.2.0"


def _screening_thresholds() -> esb.GateThresholds:
    """v5.1.0: thresholds for candidate SCREENING (Stage 1 search + Stage 2 hold-out shortlist).

    Screening intentionally keeps the fast v5.0 baseline Cross-Version Hold-out (24 / 32 pairs)
    with the Direction E Sequential Power-Aware Top-up DISABLED: top-up only fires in the
    ambiguous CI band and would add up to 72 extra pairs per triggered candidate, perturbing the
    ES fitness landscape and runtime relative to v5.0 without changing which candidate is reported.
    The Stage 3 unbiased final confirmation uses the full production gate (top-up ENABLED), so a
    confirmed candidate is judged by exactly the same gate as `verideck gate` / `--verify-patch`.
    """
    th = esb.GateThresholds()
    th.enable_cross_version_topup = False
    return th


def _final_confirmation_thresholds() -> esb.GateThresholds:
    """v5.1.0: full production gate thresholds (Direction E top-up ENABLED) for Stage 3 confirmation."""
    return esb.GateThresholds()


class _PersistentPoolCache:
    """Reusable persistent `SubprocessSimPool` instances keyed by rendered command.

    The bridge pool/adapter holds no per-match state between
    `evaluate_external_snapshot` / `run_external_patch_gate` calls: every RNG seed is
    derived from `cfg.seed` inside the bridge, and the simulator itself is deterministic
    in `(build_p0, build_p1, seed)`. A pool spawned for a fixed command can therefore be
    reused across snapshots and across stages without changing simulated outcomes.

    This avoids the per-candidate pool construct/teardown cycle (spawning
    `workers` child interpreters/binaries + shutting them down) that dominated the
    pre-optimization profile. Pools are closed in :meth:`close_all` when the run ends.
    """

    def __init__(self, workers: int, rpc_timeout: float) -> None:
        self._workers = max(1, int(workers))
        self._rpc_timeout = max(0.5, float(rpc_timeout))
        self._pools: Dict[Tuple[str, ...], esb.SubprocessSimPool] = {}
        self._order: List[Tuple[str, ...]] = []

    @staticmethod
    def _key(cmd: Sequence[str]) -> Tuple[str, ...]:
        return tuple(cmd)

    def get(self, cmd: Sequence[str]) -> esb.SubprocessSimPool:
        key = self._key(cmd)
        pool = self._pools.get(key)
        if pool is not None:
            # LRU bookkeeping: most-recently-used last.
            self._order.remove(key)
            self._order.append(key)
            return pool
        pool = esb.SubprocessSimPool(
            list(key), num_workers=self._workers, rpc_timeout_sec=self._rpc_timeout
        )
        self._pools[key] = pool
        self._order.append(key)
        return pool

    def close_all(self) -> None:
        for key in self._order:
            try:
                self._pools[key].close()
            except Exception:
                pass
        self._pools.clear()
        self._order.clear()


class RbfSurrogate:
    """Zero-dependency ridge-regularized Gaussian RBF surrogate with LCB acquisition.

    Fits a smooth response surface in normalized [0, 1]^d space over evaluated points
    and scores candidate proposals via LCB(u) = pred(u) - beta * min_dist(u, X),
    accelerating 3D-8D continuous/discrete parameter search with <1ms overhead.
    """

    def __init__(self, xs: np.ndarray, ys: np.ndarray, ridge: float = 1e-3) -> None:
        self.xs = np.asarray(xs, dtype=np.float64)
        self.ys = np.asarray(ys, dtype=np.float64)
        n, d = self.xs.shape
        self.y_mean = float(self.ys.mean())
        self.y_std = max(1e-6, float(self.ys.std()))
        y_norm = (self.ys - self.y_mean) / self.y_std
        self.ell = max(0.25, 0.40 * math.sqrt(max(1, d)))
        diff = self.xs[:, None, :] - self.xs[None, :, :]
        sq_dist = (diff * diff).sum(axis=2)
        k_mat = np.exp(-0.5 * sq_dist / (self.ell * self.ell))
        k_mat[np.diag_indices(n)] += max(1e-6, ridge)
        try:
            self.weights = np.linalg.solve(k_mat, y_norm)
        except np.linalg.LinAlgError:
            self.weights = np.linalg.lstsq(k_mat, y_norm, rcond=None)[0]

    def predict_lcb(self, cand_u: np.ndarray, beta: float = 0.25) -> np.ndarray:
        c = np.asarray(cand_u, dtype=np.float64)
        diff = c[:, None, :] - self.xs[None, :, :]
        sq_dist = (diff * diff).sum(axis=2)
        k_eval = np.exp(-0.5 * sq_dist / (self.ell * self.ell))
        pred = self.y_mean + self.y_std * (k_eval @ self.weights)
        min_d = np.sqrt(np.maximum(0.0, sq_dist.min(axis=1)))
        return pred - beta * self.y_std * min_d


@dataclass(frozen=True)
class ParamSpec:
    name: str
    ptype: str  # "float" | "int"
    lo: float
    hi: float
    base: float

    def clamp_and_cast(self, raw_val: float) -> float:
        v = min(self.hi, max(self.lo, float(raw_val)))
        if self.ptype == "int":
            return float(int(round(v)))
        return round(v, 4)

    def format_value(self, val: float) -> str:
        if self.ptype == "int":
            return str(int(round(val)))
        return f"{val:.4f}".rstrip("0").rstrip(".") or "0"


def parse_param_spec(raw: str) -> ParamSpec:
    parts = [p.strip() for p in raw.split(":")]
    if len(parts) != 5:
        raise ValueError(f"Invalid --param '{raw}'; expected name:type:lo:hi:base")
    name, ptype, lo_s, hi_s, base_s = parts
    if not name or not name.replace("_", "").isalnum():
        raise ValueError(f"Invalid parameter name '{name}'")
    ptype = ptype.lower()
    if ptype not in ("float", "int"):
        raise ValueError(f"Unsupported param type '{ptype}' (expected float|int)")
    lo, hi, base = float(lo_s), float(hi_s), float(base_s)
    if not (math.isfinite(lo) and math.isfinite(hi) and math.isfinite(base)):
        raise ValueError(f"Parameter bounds/base must be finite in '{raw}'")
    if hi <= lo:
        raise ValueError(f"Parameter upper bound must exceed lower bound in '{raw}'")
    spec = ParamSpec(name=name, ptype=ptype, lo=lo, hi=hi, base=base)
    return ParamSpec(name=name, ptype=ptype, lo=lo, hi=hi, base=spec.clamp_and_cast(base))


def compute_param_edit_cost(params: Dict[str, float], specs: Sequence[ParamSpec]) -> float:
    """Normalized L1 edit cost: 0.5 activation fee per edited knob + |delta| / range."""
    cost = 0.0
    for sp in specs:
        delta = abs(float(params[sp.name]) - sp.base)
        if delta > (1e-9 if sp.ptype == "int" else 1e-4):
            cost += 0.5 + delta / max(1e-9, sp.hi - sp.lo)
    return round(cost, 4)


def render_cmd_tokens(cmd_template: str, params: Dict[str, float], specs: Sequence[ParamSpec]) -> List[str]:
    fmt_map = {sp.name: sp.format_value(params[sp.name]) for sp in specs}
    try:
        rendered = cmd_template.format(**fmt_map)
    except KeyError as exc:
        raise ValueError(
            f"Unknown placeholder {exc} in --cmd-template; defined --param names: {sorted(fmt_map.keys())}"
        ) from exc
    tokens = shlex.split(rendered, posix=(os.name != "nt"))
    cleaned = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"') else p for p in tokens]
    if not cleaned:
        raise ValueError("Rendered command template is empty")
    return cleaned


@dataclass(frozen=True)
class DesignerPolicy:
    """Mechanism-level designer policy declaring forbidden parameters and protected invariants."""
    forbidden_changes: Tuple[str, ...] = ()
    protected_mechanics: Tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "DesignerPolicy":
        if not isinstance(raw, dict):
            return cls()
        forb = tuple(str(x) for x in (raw.get("forbidden_changes") or []))
        prot = tuple(str(x) for x in (raw.get("protected_mechanics") or []))
        return cls(forbidden_changes=forb, protected_mechanics=prot)


@dataclass(frozen=True)
class DesignerTarget:
    target_p0_wr: float = 0.50
    target_entropy: float = 0.70
    target_avg_turns: float = 0.0  # 0 disables tempo target
    max_param_delta_frac: float = 0.0  # 0 disables per-parameter relative displacement cap
    max_turn_delta: float = 0.0  # 0 disables max |patched_avg_turns - ref_avg_turns| cap
    min_preservation_score: float = 0.0  # 0 disables hard minimum mechanic_preservation_score floor
    preservation_weight: float = 0.25  # Active preservation penalty weight in optimization objective


def effective_param_bounds(
    sp: ParamSpec,
    max_param_delta_frac: float = 0.0,
    policy: DesignerPolicy = DesignerPolicy(),
) -> Tuple[float, float]:
    """Return [eff_lo, eff_hi] respecting physical [lo, hi], designer delta budget, and forbidden_changes."""
    if sp.name in policy.forbidden_changes:
        return sp.base, sp.base
    if max_param_delta_frac <= 0.0:
        return sp.lo, sp.hi
    span = sp.hi - sp.lo
    half_cap = min(1.0, max(0.0, float(max_param_delta_frac))) * span
    eff_lo = max(sp.lo, sp.base - half_cap)
    eff_hi = min(sp.hi, sp.base + half_cap)
    if eff_hi <= eff_lo:
        return sp.base, sp.base
    return eff_lo, eff_hi


def clamp_params_to_budget(
    params: Dict[str, float],
    specs: Sequence[ParamSpec],
    max_param_delta_frac: float = 0.0,
    policy: DesignerPolicy = DesignerPolicy(),
) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for sp in specs:
        eff_lo, eff_hi = effective_param_bounds(sp, max_param_delta_frac, policy)
        raw = float(params[sp.name])
        bounded = min(eff_hi, max(eff_lo, raw))
        out[sp.name] = sp.clamp_and_cast(bounded)
    return out


def evaluate_patch_rollback_guard(
    params: Dict[str, float],
    specs: Sequence[ParamSpec],
    patched_snap: Dict[str, Any],
    ref_snap: Optional[Dict[str, Any]],
    preservation: Dict[str, Any],
    target: DesignerTarget = DesignerTarget(),
    policy: DesignerPolicy = DesignerPolicy(),
) -> Dict[str, Any]:
    """Automated patch rollback check: rejects patches that break core mechanics, identity, or policy."""
    reasons: List[str] = []
    # 1. Forbidden parameter guard
    for sp in specs:
        if sp.name in policy.forbidden_changes:
            if abs(float(params[sp.name]) - sp.base) > (1e-9 if sp.ptype == "int" else 1e-4):
                reasons.append(f"Forbidden parameter modified: {sp.name} ({sp.base} -> {params[sp.name]})")
    # 2. Infinite loop & new uncountered threat guard
    if int(patched_snap.get("infinite_loops", 0)) > 0:
        reasons.append(f"New infinite loop introduced ({patched_snap['infinite_loops']})")
    base_rt = str((ref_snap or {}).get("red_team_status", "ROBUST_META"))
    pat_rt = str(patched_snap.get("red_team_status", "ROBUST_META"))
    if pat_rt == "UNCOUNTERED_THREAT" and (base_rt != "UNCOUNTERED_THREAT" or "no_new_threat" in policy.protected_mechanics):
        reasons.append("Patch introduced UNCOUNTERED_THREAT")
    # 3. Minimum preservation floor
    mps = float(preservation.get("mechanic_preservation_score", 1.0))
    if target.min_preservation_score > 0.0 and mps < target.min_preservation_score - 1e-6:
        reasons.append(
            f"Mechanic preservation score {mps:.3f} below floor {target.min_preservation_score:.3f}"
        )
    # 4. Protected mechanism invariants
    gld = float(preservation.get("game_length_delta", 0.0))
    sed = float(preservation.get("strategy_entropy_delta", 0.0))
    if "game_length_identity" in policy.protected_mechanics:
        limit_t = target.max_turn_delta if target.max_turn_delta > 0.0 else 1.5
        if abs(gld) > limit_t + 1e-6:
            reasons.append(f"Protected mechanic 'game_length_identity' violated (ΔTurns={gld:+.2f}, limit=±{limit_t:.2f})")
    if "strategy_diversity" in policy.protected_mechanics:
        if float(patched_snap.get("norm_entropy", 1.0)) < 0.45 or sed < -0.20:
            reasons.append(
                f"Protected mechanic 'strategy_diversity' violated (entropy={float(patched_snap.get('norm_entropy', 0.0)):.3f}, Δ={sed:+.3f})"
            )
    if "second_player_compensation" in policy.protected_mechanics:
        if float(patched_snap.get("first_player_wr", 0.5)) > 0.58:
            reasons.append(
                f"Protected mechanic 'second_player_compensation' violated (P0 WR={float(patched_snap.get('first_player_wr', 0.5))*100:.1f}%)"
            )
    if "no_otk_regression" in policy.protected_mechanics:
        base_otk = float((ref_snap or {}).get("fast_otk_rate", 0.0))
        pat_otk = float(patched_snap.get("fast_otk_rate", 0.0))
        if pat_otk > base_otk + 0.05:
            reasons.append(f"Protected mechanic 'no_otk_regression' violated (OTK {base_otk*100:.1f}% -> {pat_otk*100:.1f}%)")
    if target.max_turn_delta > 0.0 and abs(gld) > target.max_turn_delta + 1e-6:
        reasons.append(f"Game length drift ΔTurns={gld:+.2f} exceeds max_turn_delta=±{target.max_turn_delta:.2f}")
    return {"passed": len(reasons) == 0, "rollback_reasons": reasons}


def compute_preservation_audit(
    params: Dict[str, float],
    specs: Sequence[ParamSpec],
    patched_snap: Dict[str, Any],
    ref_snap: Optional[Dict[str, Any]],
    target: DesignerTarget,
    max_edit_cost: float = 0.0,
) -> Dict[str, Any]:
    """Compute designer gameplay-identity & parameter-budget audit metrics."""
    delta_budget: Dict[str, Dict[str, Any]] = {}
    rel_fracs: List[float] = []
    all_params_within = True
    for sp in specs:
        span = max(1e-9, sp.hi - sp.lo)
        rec = float(params[sp.name])
        abs_d = abs(rec - sp.base)
        rel_f = round(abs_d / span, 4)
        rel_fracs.append(min(1.0, rel_f))
        within = (
            True
            if target.max_param_delta_frac <= 0.0
            else (rel_f <= target.max_param_delta_frac + 1e-4)
        )
        if not within:
            all_params_within = False
        delta_budget[sp.name] = {
            "base": sp.base,
            "recommended": rec,
            "abs_delta": round(abs_d, 4),
            "rel_range_frac": rel_f,
            "max_allowed_frac": round(target.max_param_delta_frac, 4) if target.max_param_delta_frac > 0.0 else None,
            "within_budget": within,
        }

    pat_turns = float(patched_snap.get("avg_turns", 0.0))
    ref_turns = float((ref_snap or {}).get("avg_turns", pat_turns))
    turn_delta = round(pat_turns - ref_turns, 3)

    pat_ent = float(patched_snap.get("norm_entropy", 0.0))
    ref_ent = float((ref_snap or {}).get("norm_entropy", pat_ent))
    ent_delta = round(pat_ent - ref_ent, 4)

    mean_rel_delta = float(sum(rel_fracs) / max(1, len(rel_fracs)))
    param_retention = max(0.0, 1.0 - mean_rel_delta)
    tempo_retention = max(0.0, 1.0 - min(1.0, abs(turn_delta) / max(2.0, abs(ref_turns) * 0.5, 2.0)))
    entropy_retention = max(0.0, 1.0 - min(1.0, max(0.0, ref_ent - pat_ent) / 0.5))
    mech_score = round(0.55 * param_retention + 0.25 * tempo_retention + 0.20 * entropy_retention, 4)

    edit_cost = compute_param_edit_cost(params, specs)
    cost_ok = (max_edit_cost <= 0.0) or (edit_cost <= max_edit_cost + 1e-9)
    turn_ok = (target.max_turn_delta <= 0.0) or (abs(turn_delta) <= target.max_turn_delta + 1e-6)
    constraints = {
        "target_p0_wr": target.target_p0_wr,
        "target_entropy": target.target_entropy,
        "target_avg_turns": target.target_avg_turns if target.target_avg_turns > 0.0 else None,
        "max_edit_cost": max_edit_cost if max_edit_cost > 0.0 else None,
        "max_param_delta_frac": target.max_param_delta_frac if target.max_param_delta_frac > 0.0 else None,
        "max_turn_delta": target.max_turn_delta if target.max_turn_delta > 0.0 else None,
        "all_constraints_satisfied": bool(all_params_within and cost_ok and turn_ok),
    }
    return {
        "parameter_delta_budget": delta_budget,
        "mechanic_preservation_score": mech_score,
        "game_length_delta": turn_delta,
        "strategy_entropy_delta": ent_delta,
        "designer_constraints": constraints,
    }


def compute_target_loss(
    snap: Dict[str, Any],
    target: DesignerTarget,
    cross_version: Optional[Dict[str, Any]] = None,
    gate_passed: Optional[bool] = None,
) -> float:
    """Designer-customizable target-metagame balance loss (+ Cross-Version penalty when available)."""
    p0_dev = abs(float(snap.get("first_player_wr", 0.5)) - target.target_p0_wr)
    rt_status = str(snap.get("red_team_status", ""))
    threat_pen = 0.25 if rt_status == "UNCOUNTERED_THREAT" else 0.0
    ho_games = int(snap.get("red_team_holdout_games", 0))
    eff_exploit = (
        max(0.0, float(snap.get("br_ci_low", 0.5)) - 0.5)
        if ho_games > 0
        else float(snap.get("exploitability", 0.0))
    )
    ent_shortfall = max(0.0, target.target_entropy - float(snap.get("norm_entropy", 0.0)))
    otk_rate = float(snap.get("fast_otk_rate", 0.0))
    loop_pen = 5.0 if int(snap.get("infinite_loops", 0)) > 0 else 0.0
    tempo_pen = (
        0.08 * abs(float(snap.get("avg_turns", 0.0)) - target.target_avg_turns)
        if target.target_avg_turns > 0.0
        else 0.0
    )
    cv_pen = 0.0
    if cross_version and int(cross_version.get("games", 0)) > 0:
        cv_ci_lo = float(cross_version.get("ci_low", 0.0))
        cv_diff = float(cross_version.get("causal_delta", 0.0))
        cv_z = float(cross_version.get("diff_z", 0.0))
        if cv_diff > 0.05 and cv_z >= 1.65:
            cv_pen += 2.2 * max(0.0, cv_ci_lo - 0.5) + 1.0 * max(0.0, cv_diff - 0.05)
    p0_redline_pen = 4.0 * max(0.0, p0_dev - 0.08)
    gate_pen = 0.35 if gate_passed is False else 0.0
    return round(
        1.8 * p0_dev
        + p0_redline_pen
        + 2.0 * eff_exploit
        + threat_pen
        + 0.6 * ent_shortfall
        + 0.8 * otk_rate
        + tempo_pen
        + loop_pen
        + cv_pen
        + gate_pen,
        6,
    )


def _is_snapshot_healthy(
    snap: Dict[str, Any],
    target: DesignerTarget,
    gate_passed: Optional[bool] = None,
    ref_snap: Optional[Dict[str, Any]] = None,
) -> bool:
    p0_limit = esb.GateThresholds().abs_max_first_player_dev  # 0.15 aligned with CI Gate red-line
    p0_ok = abs(float(snap.get("first_player_wr", 0.5)) - target.target_p0_wr) <= p0_limit
    loops_ok = int(snap.get("infinite_loops", 0)) == 0
    rt_ok = str(snap.get("red_team_status", "")) != "UNCOUNTERED_THREAT"
    gate_ok = True if gate_passed is None else bool(gate_passed)
    turn_ok = True
    if target.max_turn_delta > 0.0 and ref_snap is not None:
        turn_ok = abs(float(snap.get("avg_turns", 0.0)) - float(ref_snap.get("avg_turns", 0.0))) <= target.max_turn_delta + 1e-6
    return p0_ok and loops_ok and rt_ok and gate_ok and turn_ok


def extract_pareto_front(items: Sequence[Dict[str, Any]], loss_key: str) -> List[Dict[str, Any]]:
    """Extract non-dominated (Edit Cost × Balance Loss × Mechanic Preservation) Pareto frontier."""
    front: List[Dict[str, Any]] = []
    for a in items:
        ac = float(a["edit_cost"])
        al = float(a[loss_key])
        ap = float(a.get("mechanic_preservation_score", 1.0))
        dominated = False
        for b in items:
            if b is a:
                continue
            bc = float(b["edit_cost"])
            bl = float(b[loss_key])
            bp = float(b.get("mechanic_preservation_score", 1.0))
            if (
                bc <= ac + 1e-9
                and bl <= al + 1e-9
                and bp >= ap - 1e-9
                and (bc < ac - 1e-9 or bl < al - 1e-9 or bp > ap + 1e-9)
            ):
                dominated = True
                break
        if not dominated:
            front.append(a)
    front.sort(key=lambda x: (float(x["edit_cost"]), float(x[loss_key]), -float(x.get("mechanic_preservation_score", 1.0))))
    return front


def _format_params_label(params: Dict[str, float], specs: Sequence[ParamSpec]) -> str:
    return ", ".join(f"{sp.name}={sp.format_value(params[sp.name])}" for sp in specs)


def _evaluate_candidate(
    cmd_template: str,
    params: Dict[str, float],
    specs: Sequence[ParamSpec],
    cfg: esb.BridgeConfig,
    target: DesignerTarget,
    workers: int,
    rpc_timeout: float,
    ref_sim: Optional[esb.SubprocessSimPool] = None,
    cached_ref_snap: Optional[Dict[str, Any]] = None,
    policy: DesignerPolicy = DesignerPolicy(),
    max_edit_cost: float = 0.0,
    pool_cache: Optional[_PersistentPoolCache] = None,
) -> Dict[str, Any]:
    cmd = render_cmd_tokens(cmd_template, params, specs)
    label = _format_params_label(params, specs)
    if pool_cache is not None:
        sim = pool_cache.get(cmd)
        own_pool = False
    else:
        sim = esb.SubprocessSimPool(cmd, num_workers=workers, rpc_timeout_sec=rpc_timeout)
        own_pool = True
    try:
        if ref_sim is not None and cached_ref_snap is not None:
            rep = esb.run_external_patch_gate(
                ref_sim, sim, cfg=cfg, thresholds=_screening_thresholds(), patch_label=label, cached_base=cached_ref_snap
            )
            snap = rep["patched"]
            cv = rep.get("cross_version")
            gate_passed: Optional[bool] = bool(rep["gate_passed"])
        else:
            snap = esb.evaluate_external_snapshot(sim, cfg, cfg.seed)
            for k in ("_meta_builds", "_meta_weights", "_archive_builds", "_last_champ", "_crn_pair_p0", "_crn_probe_meta"):
                snap.pop(k, None)
            rep = None
            cv = None
            gate_passed = None
    finally:
        if own_pool:
            sim.close()
    bal_loss = compute_target_loss(snap, target, cross_version=cv, gate_passed=gate_passed)
    pres = compute_preservation_audit(params, specs, snap, cached_ref_snap, target, max_edit_cost=max_edit_cost)
    rb = evaluate_patch_rollback_guard(params, specs, snap, cached_ref_snap, pres, target=target, policy=policy)
    # Preservation-aware composite search loss: penalizes large identity drift & rollback violations directly
    pres_pen = max(0.0, float(target.preservation_weight)) * (1.0 - float(pres["mechanic_preservation_score"]))
    rb_pen = 0.0 if rb["passed"] else 0.75 * len(rb["rollback_reasons"])
    loss = round(bal_loss + pres_pen + rb_pen, 6)
    healthy = _is_snapshot_healthy(snap, target, gate_passed=gate_passed, ref_snap=cached_ref_snap) and rb["passed"]
    return {
        "params": dict(params),
        "label": label,
        "edit_cost": compute_param_edit_cost(params, specs),
        "train_balance_loss": bal_loss,
        "train_loss": loss,
        "train_healthy": healthy,
        "train_gate_passed": gate_passed,
        "train_snap": snap,
        "train_cv": cv,
        "train_report": rep,
        "mechanic_preservation_score": pres["mechanic_preservation_score"],
        "game_length_delta": pres["game_length_delta"],
        "strategy_entropy_delta": pres["strategy_entropy_delta"],
        "rollback_guard": rb,
    }


def run_external_auto_balance(
    cmd_template: str,
    specs: Sequence[ParamSpec],
    *,
    reference_cmd: Optional[List[str]] = None,
    target: DesignerTarget = DesignerTarget(),
    policy: DesignerPolicy = DesignerPolicy(),
    workers: int = 4,
    es_generations: int = 3,
    es_lambda: int = 6,
    pareto_verify_k: int = 3,
    max_edit_cost: float = 0.0,
    min_improvement: float = 0.05,
    train_seed: int = 361001,
    holdout_seed: int = 369009,
    final_seed: int = 376928,
    train_pop: int = 16,
    train_gens: int = 5,
    holdout_pop: int = 18,
    holdout_gens: int = 6,
    holdout_pairs: int = 16,
    use_surrogate: bool = True,
    rpc_timeout: float = 30.0,
    verbose: bool = True,
) -> Dict[str, Any]:
    if len({train_seed, holdout_seed, final_seed}) != 3:
        raise ValueError("train_seed, holdout_seed, and final_seed must all be distinct")
    if not specs:
        raise ValueError("At least one --param specification is required")

    t_start = time.perf_counter()
    rng = random.Random(train_seed ^ 0x517CC1B7)
    d = len(specs)
    base_params = {sp.name: sp.base for sp in specs}

    # Persistent, reusable pools keyed by rendered command (see `_PersistentPoolCache`).
    pool_cache = _PersistentPoolCache(workers, rpc_timeout)
    # Stage-1 candidate evaluation cache: identical (seed, params, reference config,
    # target/policy/constraints) hits return the previously computed result without
    # re-spawning engines or re-running games. The key covers every input that can
    # affect the snapshot; cross-rule / cross-seed results can never collide.
    eval_cache: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    train_cfg = esb.BridgeConfig(
        pop_size=max(8, train_pop),
        generations=max(2, train_gens),
        eval_pairs_per_ind=3,
        top_meta_k=5,
        matrix_pairs_per_matchup=4,
        psro_rounds=2,
        red_pop_size=max(8, train_pop),
        red_generations=max(2, train_gens),
        stage2a_val_pairs=4,
        holdout_pairs=max(8, holdout_pairs),
        crn_seat_pairs=40,
        cv_scout_builds=16,
        seed=train_seed,
    )
    ho_cfg = esb.BridgeConfig(
        pop_size=max(10, holdout_pop),
        generations=max(3, holdout_gens),
        eval_pairs_per_ind=3,
        top_meta_k=5,
        matrix_pairs_per_matchup=6,
        psro_rounds=2,
        red_pop_size=max(10, holdout_pop),
        red_generations=max(3, holdout_gens),
        stage2a_val_pairs=6,
        holdout_pairs=max(12, holdout_pairs),
        crn_seat_pairs=40,
        cv_scout_builds=32,
        seed=holdout_seed,
    )
    final_cfg = esb.BridgeConfig(**{**ho_cfg.__dict__, "seed": final_seed})

    # Stage 1: Train Search (with baseline-cached reference pool when --reference-cmd is supplied)
    ref_train_pool: Optional[esb.SubprocessSimPool] = None
    cached_ref_train: Optional[Dict[str, Any]] = None
    try:
        if reference_cmd:
            ref_train_pool = pool_cache.get(reference_cmd)
            cached_ref_train = esb.evaluate_external_snapshot(ref_train_pool, train_cfg, train_seed)

        base_eval = _evaluate_candidate(
            cmd_template, base_params, specs, train_cfg, target, workers, rpc_timeout,
            ref_sim=ref_train_pool, cached_ref_snap=cached_ref_train, policy=policy,
            max_edit_cost=max_edit_cost, pool_cache=pool_cache,
        )
        if verbose:
            cv_txt = ""
            if base_eval["train_cv"] and base_eval["train_cv"].get("games", 0) > 0:
                cv_txt = f" | CrossVer={base_eval['train_cv']['br_wr']*100:.0f}%({base_eval['train_cv']['causal_delta']*100:+.0f}%)"
            print(
                f"[ExtAutoBalance v{EXT_BALANCER_VERSION}] Stage 1/3 Train Search "
                f"(seed={train_seed}, workers={workers}, ref={'ON' if reference_cmd else 'OFF'})\n"
                f"  [BASE] {base_eval['label']} | TrainLoss={base_eval['train_loss']:.4f} | "
                f"P0={base_eval['train_snap']['first_player_wr']*100:.1f}% | "
                f"Exploit={base_eval['train_snap']['exploitability']*100:.1f}%{cv_txt} | "
                f"Healthy={'YES' if base_eval['train_healthy'] else 'NO'}"
            )

        evaluated: List[Dict[str, Any]] = [base_eval]
        seen_keys = {tuple(base_params[sp.name] for sp in specs)}

        eff_bounds = [effective_param_bounds(sp, target.max_param_delta_frac, policy) for sp in specs]
        mean_u = np.array(
            [
                (sp.base - eff_bounds[i][0]) / max(1e-9, eff_bounds[i][1] - eff_bounds[i][0])
                for i, sp in enumerate(specs)
            ],
            dtype=np.float64,
        )
        sigma_u = np.full(d, 0.35, dtype=np.float64)
        mu = max(2, es_lambda // 2)

        for gen in range(max(1, es_generations)):
            proposals: List[Dict[str, float]] = []
            if gen == 0:
                if d == 1:
                    qs = (0.05, 0.25, 0.50, 0.75, 0.95)
                    elo, ehi = eff_bounds[0]
                    for q in qs:
                        proposals.append({specs[0].name: specs[0].clamp_and_cast(elo + q * (ehi - elo))})
                else:
                    # Latin-Hypercube stratified probes across [0.05, 0.95]^d of effective designer-allowed box
                    n_lhs = max(es_lambda, 2 * d + 2)
                    strata = [list(range(n_lhs)) for _ in range(d)]
                    for dim_s in strata:
                        rng.shuffle(dim_s)
                    for k_idx in range(n_lhs):
                        cand = {}
                        for dim_i, sp in enumerate(specs):
                            elo, ehi = eff_bounds[dim_i]
                            u = (strata[dim_i][k_idx] + 0.5) / n_lhs
                            cand[sp.name] = sp.clamp_and_cast(elo + u * (ehi - elo))
                        proposals.append(cand)
            elif gen >= 1:
                # Hybrid Memetic ES (general-purpose, zero game-specific assumptions):
                # 1) Metric-factorized crossover: splice best-P0 elite with best-Exploit/CV elite
                best_p0_e = min(
                    evaluated,
                    key=lambda e: abs(float(e["train_snap"].get("first_player_wr", 0.5)) - target.target_p0_wr),
                )
                def _exploit_score(e: Dict[str, Any]) -> float:
                    cv = e.get("train_cv") or {}
                    cv_ex = max(0.0, float(cv.get("br_wr", 0.5)) - 0.5) if int(cv.get("games", 0)) > 0 else 0.0
                    return float(e["train_snap"].get("exploitability", 0.0)) + 2.0 * cv_ex
                best_ex_e = min(evaluated, key=_exploit_score)
                if d >= 2 and best_p0_e["label"] != best_ex_e["label"]:
                    # Try both complementary axis splices between the two specialist elites
                    for splice_dim in range(min(d, 2)):
                        spliced = {}
                        for dim_i, sp in enumerate(specs):
                            src = best_ex_e if dim_i == splice_dim else best_p0_e
                            spliced[sp.name] = src["params"][sp.name]
                        proposals.append(spliced)
                # 2) RBF Surrogate-Assisted LCB acquisition (screens 64 virtual candidates in <1ms)
                if use_surrogate and len(evaluated) >= d + 2:
                    xs_fit = np.array(
                        [
                            [
                                (e["params"][sp.name] - eff_bounds[i][0]) / max(1e-9, eff_bounds[i][1] - eff_bounds[i][0])
                                for i, sp in enumerate(specs)
                            ]
                            for e in evaluated
                        ],
                        dtype=np.float64,
                    )
                    ys_fit = np.array([float(e["train_loss"]) for e in evaluated], dtype=np.float64)
                    rbf = RbfSurrogate(xs_fit, ys_fit)
                    pool_u = []
                    for _ in range(48):
                        u_vec = [min(1.0, max(0.0, float(mean_u[i] + rng.gauss(0.0, float(sigma_u[i]) * 1.15)))) for i in range(d)]
                        pool_u.append(u_vec)
                    for _ in range(16):
                        pool_u.append([rng.random() for _ in range(d)])
                    pool_arr = np.array(pool_u, dtype=np.float64)
                    lcb_scores = rbf.predict_lcb(pool_arr, beta=0.20)
                    n_surr = 3 if d >= 3 else 2
                    for s_idx in np.argsort(lcb_scores)[:n_surr]:
                        u_pick = pool_arr[int(s_idx)]
                        proposals.append({
                            sp.name: sp.clamp_and_cast(eff_bounds[i][0] + float(u_pick[i]) * (eff_bounds[i][1] - eff_bounds[i][0]))
                            for i, sp in enumerate(specs)
                        })
                # 3) Local Hooke-Jeeves step from best overall elite along a random axis
                best_all = min(evaluated, key=lambda e: (0 if e["train_healthy"] else 1, e["train_loss"]))
                for sign in (-1.0, 1.0):
                    axis_i = rng.randrange(d)
                    sp = specs[axis_i]
                    elo, ehi = eff_bounds[axis_i]
                    step_cand = dict(best_all["params"])
                    step_cand[sp.name] = sp.clamp_and_cast(
                        min(ehi, max(elo, step_cand[sp.name] + sign * float(sigma_u[axis_i]) * (ehi - elo) * 0.6))
                    )
                    proposals.append(step_cand)
            while len(proposals) < es_lambda:
                cand = {}
                for i, sp in enumerate(specs):
                    elo, ehi = eff_bounds[i]
                    u = float(mean_u[i] + rng.gauss(0.0, float(sigma_u[i])))
                    u = min(1.0, max(0.0, u))
                    cand[sp.name] = sp.clamp_and_cast(elo + u * (ehi - elo))
                proposals.append(cand)

            tgt_fp = (
                target.target_p0_wr, target.target_entropy, target.target_avg_turns,
                target.max_param_delta_frac, target.max_turn_delta,
                target.min_preservation_score, target.preservation_weight,
            )
            pol_fp = (tuple(policy.forbidden_changes), tuple(policy.protected_mechanics))
            ref_cmd_fp = tuple(reference_cmd or ())
            for raw_cand in proposals:
                cand = clamp_params_to_budget(raw_cand, specs, target.max_param_delta_frac, policy)
                key = tuple(cand[sp.name] for sp in specs)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                cache_key = (train_seed, key, ref_cmd_fp, tgt_fp, pol_fp, max_edit_cost)
                ev = eval_cache.get(cache_key)
                if ev is None:
                    ev = _evaluate_candidate(
                        cmd_template, cand, specs, train_cfg, target, workers, rpc_timeout,
                        ref_sim=ref_train_pool, cached_ref_snap=cached_ref_train, policy=policy,
                        max_edit_cost=max_edit_cost, pool_cache=pool_cache,
                    )
                    eval_cache[cache_key] = ev
                evaluated.append(ev)
                if verbose:
                    cv_s = ""
                    if ev["train_cv"] and ev["train_cv"].get("games", 0) > 0:
                        cv_s = f" | CV={ev['train_cv']['br_wr']*100:4.0f}%"
                    print(
                        f"  [Gen {gen}] {ev['label']:40s} | Cost={ev['edit_cost']:4.2f} | "
                        f"Loss={ev['train_loss']:.4f} | P0={ev['train_snap']['first_player_wr']*100:4.1f}%{cv_s} | "
                        f"Healthy={'YES' if ev['train_healthy'] else 'NO'}"
                    )

            elites = sorted(evaluated, key=lambda e: (0 if e["train_healthy"] else 1, e["train_loss"], e["edit_cost"]))[:mu]
            elite_u = np.array(
                [
                    [
                        (e["params"][sp.name] - eff_bounds[i][0]) / max(1e-9, eff_bounds[i][1] - eff_bounds[i][0])
                        for i, sp in enumerate(specs)
                    ]
                    for e in elites
                ],
                dtype=np.float64,
            )
            # Standard CMA-ES log-linear rank weights for elites
            rank_w = np.array([math.log(mu + 0.5) - math.log(i + 1) for i in range(len(elites))], dtype=np.float64)
            rank_w /= float(rank_w.sum())
            new_mean = (rank_w[:, None] * elite_u).sum(axis=0)
            spread = np.sqrt(((rank_w[:, None] * ((elite_u - new_mean) ** 2))).sum(axis=0))
            mean_u = new_mean if gen == 0 else (0.75 * new_mean + 0.25 * mean_u)
            sigma_u = np.clip(0.45 * sigma_u + 0.55 * np.maximum(spread, 0.08), 0.06, 0.35)
    finally:
        # Pools are deliberately kept alive through Stage 2/3: the bridge pool/adapter
        # holds no per-match state (every seed derives from cfg.seed), so reference /
        # baseline / broken-baseline / candidate pools can be reused across stages.
        # Teardown happens at the two terminal returns below; the adapter `__del__`
        # still closes any pool leaked on an early exception.
        ref_train_pool = None

    def _within_cost(item: Dict[str, Any]) -> bool:
        return (max_edit_cost <= 0.0) or (float(item["edit_cost"]) <= max_edit_cost + 1e-9)

    non_base = [e for e in evaluated if e["edit_cost"] > 1e-9]
    # Any candidate with train_loss >= base_loss is strictly dominated by doing nothing (x_base, edit_cost=0)
    improving = [e for e in non_base if e["train_loss"] < base_eval["train_loss"] - 1e-6]
    cand_pool = improving if improving else non_base
    healthy_pool = [e for e in cand_pool if e["train_healthy"] and _within_cost(e)]
    fallback_pool = [e for e in cand_pool if _within_cost(e)] or cand_pool
    pf_source = healthy_pool if healthy_pool else fallback_pool
    train_pf = extract_pareto_front(pf_source, "train_loss")

    verify_k = max(1, int(pareto_verify_k))
    if len(train_pf) <= verify_k:
        shortlist = list(train_pf)
    else:
        idxs = sorted({0, len(train_pf) - 1} | {int(round(i * (len(train_pf) - 1) / max(1, verify_k - 1))) for i in range(verify_k)})
        shortlist = [train_pf[i] for i in idxs[:verify_k]]
    # Ensure best low-CV/low-exploit & lowest-loss candidates are represented if shortlist has room or lacks a healthy pick
    def _cv_p0_rank(e: Dict[str, Any]) -> Tuple[int, float, float]:
        cv = e.get("train_cv") or {}
        cv_lift = max(0.0, float(cv.get("causal_delta", 0.0))) if int(cv.get("games", 0)) > 0 else 0.0
        p0_d = abs(float(e["train_snap"].get("first_player_wr", 0.5)) - target.target_p0_wr)
        return (0 if e["train_healthy"] else 1, round(cv_lift + 2.0 * p0_d, 4), float(e["train_loss"]))

    seen_lbl = {x["label"] for x in shortlist}
    best_causal = min(fallback_pool, key=_cv_p0_rank) if fallback_pool else None
    if best_causal is not None and best_causal["label"] not in seen_lbl:
        if len(shortlist) < verify_k:
            shortlist.append(best_causal)
        else:
            # Replace highest-loss (lowest-priority) Pareto point if best_causal beats it on loss or health
            worst_idx = max(range(len(shortlist)), key=lambda i: shortlist[i]["train_loss"])
            if best_causal["train_loss"] <= shortlist[worst_idx]["train_loss"] + 0.05:
                shortlist[worst_idx] = best_causal
        seen_lbl = {x["label"] for x in shortlist}
    if len(shortlist) < verify_k:
        for pool in (pf_source, fallback_pool):
            for e in sorted(pool, key=lambda x: (0 if x["train_healthy"] else 1, x["train_loss"], x["edit_cost"])):
                if e["label"] not in seen_lbl:
                    shortlist.append(e)
                    seen_lbl.add(e["label"])
                if len(shortlist) >= verify_k:
                    break
            if len(shortlist) >= verify_k:
                break

    # Stage 2: Independent Hold-out verification (baseline-cached!)
    if verbose:
        print(f"\n[ExtAutoBalance] Stage 2/3 Independent Hold-out Verification (seed={holdout_seed}, candidates={len(shortlist)})")
    gate_base_cmd = reference_cmd if reference_cmd else render_cmd_tokens(cmd_template, base_params, specs)
    broken_cmd = render_cmd_tokens(cmd_template, base_params, specs)

    b_sim = pool_cache.get(gate_base_cmd)
    cached_ho_base = esb.evaluate_external_snapshot(b_sim, ho_cfg, holdout_seed)
    if reference_cmd:
        brk_sim = pool_cache.get(broken_cmd)
        ho_broken_rep = esb.run_external_patch_gate(
            b_sim, brk_sim, cfg=ho_cfg, thresholds=_screening_thresholds(), patch_label="initial_broken", cached_base=cached_ho_base
        )
        ho_initial_loss = compute_target_loss(
            ho_broken_rep["patched"], target,
            cross_version=ho_broken_rep.get("cross_version"),
            gate_passed=ho_broken_rep["gate_passed"],
        )
    else:
        ho_initial_loss = compute_target_loss(cached_ho_base, target)

    verified_entries: List[Dict[str, Any]] = []
    best_champ: Optional[Dict[str, Any]] = None
    for idx, cand in enumerate(shortlist):
        c_cmd = render_cmd_tokens(cmd_template, cand["params"], specs)
        c_sim = pool_cache.get(c_cmd)
        rep = esb.run_external_patch_gate(
            b_sim, c_sim, cfg=ho_cfg, thresholds=_screening_thresholds(), patch_label=cand["label"], cached_base=cached_ho_base
        )
        ho_pat_loss = compute_target_loss(
            rep["patched"], target,
            cross_version=rep.get("cross_version"),
            gate_passed=rep["gate_passed"] if reference_cmd else None,
        )
        ho_delta = round(ho_pat_loss - ho_initial_loss, 6)
        ho_pres = compute_preservation_audit(
            cand["params"], specs, rep["patched"], rep.get("baseline"), target, max_edit_cost=max_edit_cost
        )
        ho_rb = evaluate_patch_rollback_guard(
            cand["params"], specs, rep["patched"], rep.get("baseline"), ho_pres, target=target, policy=policy
        )
        ho_pres_obj = round(
            ho_pat_loss + max(0.0, float(target.preservation_weight)) * (1.0 - float(ho_pres["mechanic_preservation_score"])),
            6,
        )
        ho_healthy = (
            _is_snapshot_healthy(
                rep["patched"], target,
                gate_passed=rep["gate_passed"] if reference_cmd else None,
                ref_snap=rep.get("baseline"),
            )
            and ho_rb["passed"]
            and (ho_delta <= -min_improvement)
        )
        entry = {
            "label": cand["label"],
            "params": cand["params"],
            "edit_cost": cand["edit_cost"],
            "holdout_base_loss": round(ho_initial_loss, 4),
            "holdout_patched_loss": round(ho_pat_loss, 4),
            "holdout_loss_delta": round(ho_delta, 4),
            "holdout_objective": round(ho_pres_obj, 4),
            "holdout_exploitability": round(float(rep["patched"]["exploitability"]), 4),
            "mechanic_preservation_score": ho_pres["mechanic_preservation_score"],
            "game_length_delta": ho_pres["game_length_delta"],
            "strategy_entropy_delta": ho_pres["strategy_entropy_delta"],
            "rollback_guard": ho_rb,
            "holdout_gate_passed": bool(rep["gate_passed"]),
            "holdout_healthy": bool(ho_healthy),
            "holdout_report": rep,
        }
        if verbose:
            print(
                f"  [Hold-out #{idx+1}] {cand['label']:40s} | Cost={cand['edit_cost']:4.2f} | "
                f"Loss {ho_initial_loss:.4f} -> {ho_pat_loss:.4f} ({ho_delta:+.4f}) | "
                f"Pres={ho_pres['mechanic_preservation_score']:.3f} | "
                f"P0={rep['patched']['first_player_wr']*100:.1f}% | Gate={'PASS' if rep['gate_passed'] else 'FAIL'} | "
                f"Accept={'YES' if ho_healthy else 'NO'}"
            )
        if ho_healthy and _within_cost(cand):
            verified_entries.append(entry)
            if best_champ is None or ho_pres_obj < best_champ["holdout_objective"]:
                best_champ = entry

    ho_pareto = extract_pareto_front(verified_entries, "holdout_patched_loss")
    pareto_summary = [
        {
            "label": e["label"],
            "params": e["params"],
            "edit_cost": e["edit_cost"],
            "holdout_base_loss": e["holdout_base_loss"],
            "holdout_patched_loss": e["holdout_patched_loss"],
            "holdout_loss_delta": e["holdout_loss_delta"],
            "holdout_exploitability": e["holdout_exploitability"],
            "mechanic_preservation_score": e["mechanic_preservation_score"],
            "game_length_delta": e["game_length_delta"],
            "strategy_entropy_delta": e["strategy_entropy_delta"],
        }
        for e in ho_pareto
    ]

    if best_champ is None:
        pool_cache.close_all()
        return {
            "version": EXT_BALANCER_VERSION,
            "success": False,
            "elapsed_s": round(time.perf_counter() - t_start, 2),
            "train_seed": train_seed,
            "holdout_seed": holdout_seed,
            "final_seed": final_seed,
            "base_params": base_params,
            "pareto_frontier": pareto_summary,
            "message": f"No candidate satisfied Hold-out improvement <= -{min_improvement:.3f} and health constraints.",
        }

    # Stage 3: Unbiased Final Confirmation on disjoint final_seed (baseline-cached!)
    if verbose:
        print(f"\n[ExtAutoBalance] Stage 3/3 Unbiased Final Confirmation (seed={final_seed}) on '{best_champ['label']}'...")
    champ_cmd = render_cmd_tokens(cmd_template, best_champ["params"], specs)
    b_sim = pool_cache.get(gate_base_cmd)
    cached_final_base = esb.evaluate_external_snapshot(b_sim, final_cfg, final_seed)
    if reference_cmd:
        brk_sim = pool_cache.get(broken_cmd)
        final_broken_rep = esb.run_external_patch_gate(
            b_sim, brk_sim, cfg=final_cfg, thresholds=_final_confirmation_thresholds(),
            patch_label="initial_broken", cached_base=cached_final_base
        )
        final_initial_loss = compute_target_loss(
            final_broken_rep["patched"], target,
            cross_version=final_broken_rep.get("cross_version"),
            gate_passed=final_broken_rep["gate_passed"],
        )
    else:
        final_initial_loss = compute_target_loss(cached_final_base, target)
    c_sim = pool_cache.get(champ_cmd)
    final_rep = esb.run_external_patch_gate(
        b_sim, c_sim, cfg=final_cfg, thresholds=_final_confirmation_thresholds(),
        patch_label=best_champ["label"], cached_base=cached_final_base
    )

    final_pat_loss = compute_target_loss(
        final_rep["patched"], target,
        cross_version=final_rep.get("cross_version"),
        gate_passed=final_rep["gate_passed"] if reference_cmd else None,
    )
    final_delta = round(final_pat_loss - final_initial_loss, 6)
    preservation = compute_preservation_audit(
        best_champ["params"],
        specs,
        final_rep["patched"],
        final_rep.get("baseline"),
        target,
        max_edit_cost=max_edit_cost,
    )
    rollback_guard = evaluate_patch_rollback_guard(
        best_champ["params"],
        specs,
        final_rep["patched"],
        final_rep.get("baseline"),
        preservation,
        target=target,
        policy=policy,
    )
    final_ok = (
        _is_snapshot_healthy(
            final_rep["patched"], target,
            gate_passed=final_rep["gate_passed"] if reference_cmd else None,
            ref_snap=final_rep.get("baseline"),
        )
        and (final_delta < 0.0)
        and bool(preservation["designer_constraints"]["all_constraints_satisfied"])
        and bool(rollback_guard["passed"])
    )
    if verbose:
        print(
            f"  [Final Confirm] Loss {final_initial_loss:.4f} -> {final_pat_loss:.4f} ({final_delta:+.4f}) | "
            f"P0={final_rep['patched']['first_player_wr']*100:.1f}% | "
            f"EmpiricalExploit={final_rep['patched']['exploitability']*100:.1f}% (BR LB) | "
            f"Preservation={preservation['mechanic_preservation_score']:.3f} "
            f"(ΔTurns={preservation['game_length_delta']:+.2f}, ΔEnt={preservation['strategy_entropy_delta']:+.3f}) | "
            f"Gate={'PASS' if final_rep['gate_passed'] else 'FAIL'} | Confirmed={'PASS' if final_ok else 'FAIL'}"
        )

    pool_cache.close_all()
    return {
        "version": EXT_BALANCER_VERSION,
        "success": bool(final_ok),
        "elapsed_s": round(time.perf_counter() - t_start, 2),
        "train_seed": train_seed,
        "holdout_seed": holdout_seed,
        "final_seed": final_seed,
        "final_confirmation_executed": True,
        "base_params": base_params,
        "recommended_params": best_champ["params"],
        "recommended_label": best_champ["label"],
        "edit_cost": best_champ["edit_cost"],
        "final_base_loss": round(final_initial_loss, 4),
        "final_patched_loss": round(final_pat_loss, 4),
        "final_loss_delta": round(final_delta, 4),
        "parameter_delta_budget": preservation["parameter_delta_budget"],
        "mechanic_preservation_score": preservation["mechanic_preservation_score"],
        "game_length_delta": preservation["game_length_delta"],
        "strategy_entropy_delta": preservation["strategy_entropy_delta"],
        "designer_constraints": preservation["designer_constraints"],
        "designer_policy": {
            "forbidden_changes": list(policy.forbidden_changes),
            "protected_mechanics": list(policy.protected_mechanics),
        },
        "rollback_guard": rollback_guard,
        "pareto_frontier": pareto_summary,
        "final_gate_report": final_rep,
    }


def _find_arena_binary() -> Path:
    for c in (
        REPO_ROOT / "build" / "Release" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo",
    ):
        if c.exists():
            return c.resolve()
    raise FileNotFoundError("verideck_cpp_arena_demo binary not found; build with CMake first.")


def _run_self_test(workers: int) -> int:
    arena = _find_arena_binary()
    # 2D Simultaneous Repair Test:
    # Start from DOUBLY-BROKEN C++20 Arena (sniper_chrono_mult=2.35 exploit + p0_speed_bonus=0.35 seat skew)
    # against healthy v1.0 reference (1.05, 0.0), and automatically repair BOTH knobs!
    cmd_tpl = (
        f'"{arena}" --label CppArena_Tuned '
        f'--sniper-chrono-mult {{sniper_chrono_mult}} --p0-speed-bonus {{p0_speed_bonus}}'
    )
    ref_cmd = [str(arena), "--label", "CppArena_v1.0", "--sniper-chrono-mult", "1.05", "--p0-speed-bonus", "0.0"]
    specs = [
        parse_param_spec("sniper_chrono_mult:float:1.0:2.5:2.35"),
        parse_param_spec("p0_speed_bonus:float:-0.2:0.5:0.35"),
    ]
    res = run_external_auto_balance(
        cmd_tpl,
        specs,
        reference_cmd=ref_cmd,
        workers=workers,
        es_generations=3,
        es_lambda=6,
        pareto_verify_k=3,
        train_pop=16,
        train_gens=5,
        holdout_pop=18,
        holdout_gens=6,
        holdout_pairs=16,
        verbose=True,
    )
    assert res["success"] is True, f"External auto-balancer failed to repair 2D broken C++20 Arena: {res}"
    rep_mult = float(res["recommended_params"]["sniper_chrono_mult"])
    rep_p0b = float(res["recommended_params"]["p0_speed_bonus"])
    assert rep_mult < 1.65, f"Expected repaired sniper_chrono_mult < 1.65, got {rep_mult}"
    assert abs(rep_p0b) < 0.18, f"Expected repaired |p0_speed_bonus| < 0.18, got {rep_p0b}"
    assert res["final_loss_delta"] < -0.50, f"Expected major loss drop, got {res['final_loss_delta']}"
    assert res["final_gate_report"]["gate_passed"] is True
    for req_key in (
        "parameter_delta_budget",
        "mechanic_preservation_score",
        "game_length_delta",
        "strategy_entropy_delta",
        "designer_constraints",
    ):
        assert req_key in res, f"Missing designer preservation audit key: {req_key}"
    assert 0.0 <= float(res["mechanic_preservation_score"]) <= 1.0
    assert res["rollback_guard"]["passed"] is True
    for pt in res["pareto_frontier"]:
        assert "mechanic_preservation_score" in pt, f"Pareto point missing preservation audit: {pt}"
    # Verify hard designer parameter-delta budget clamping, forbidden_changes lock & rollback rejection
    pol = DesignerPolicy(
        forbidden_changes=("p0_speed_bonus",),
        protected_mechanics=("game_length_identity", "no_otk_regression", "strategy_diversity"),
    )
    clamped = clamp_params_to_budget({"sniper_chrono_mult": 1.0, "p0_speed_bonus": -0.2}, specs, max_param_delta_frac=0.30, policy=pol)
    assert clamped["sniper_chrono_mult"] >= 2.35 - 0.30 * 1.5 - 1e-4
    assert clamped["p0_speed_bonus"] == 0.35, "forbidden_changes must lock parameter strictly to base"
    rb_fail = evaluate_patch_rollback_guard(
        {"sniper_chrono_mult": 1.2, "p0_speed_bonus": 0.0},
        specs,
        {"infinite_loops": 0, "red_team_status": "ROBUST_META", "norm_entropy": 0.30, "fast_otk_rate": 0.25},
        {"norm_entropy": 0.85, "fast_otk_rate": 0.02, "avg_turns": 8.0},
        {"mechanic_preservation_score": 0.32, "game_length_delta": -3.1, "strategy_entropy_delta": -0.55},
        target=DesignerTarget(min_preservation_score=0.50),
        policy=pol,
    )
    assert rb_fail["passed"] is False and len(rb_fail["rollback_reasons"]) >= 4, f"Expected rollback guard rejection, got {rb_fail}"
    md = prc.render_pr_markdown(res["final_gate_report"], res, title="External 2D Auto-Balance Repair (CppArena)")
    assert "Recommended Minimal-Edit Pareto Frontier" in md
    assert "Designer Gameplay-Identity & Preservation Audit" in md
    assert "Search Budget" in md
    print(
        f"[PASS] external_auto_balance 2D self-test (v{EXT_BALANCER_VERSION}) | "
        f"sniper_chrono_mult: 2.35 -> {rep_mult:.3f}, p0_speed_bonus: 0.35 -> {rep_p0b:+.3f} | "
        f"Final Loss: {res['final_base_loss']:.4f} -> {res['final_patched_loss']:.4f} ({res['final_loss_delta']:+.4f}) | "
        f"Preservation={res['mechanic_preservation_score']:.3f} | "
        f"CI Gate=PASS | Pareto={len(res['pareto_frontier'])} pts | elapsed={res['elapsed_s']:.2f}s"
    )
    return 0


def _run_self_test_3d(workers: int) -> int:
    arena = _find_arena_binary()
    # 3D Simultaneous Repair Test (Synergy Exploit + Seat Skew + Tank HP Overflow) using RBF Surrogate ES
    cmd_tpl = (
        f'"{arena}" --label CppArena_Tuned3D '
        f'--sniper-chrono-mult {{sniper_chrono_mult}} '
        f'--p0-speed-bonus {{p0_speed_bonus}} '
        f'--vanguard-hp-scale {{vanguard_hp_scale}}'
    )
    ref_cmd = [
        str(arena), "--label", "CppArena_v1.0",
        "--sniper-chrono-mult", "1.05", "--p0-speed-bonus", "0.0", "--vanguard-hp-scale", "1.0",
    ]
    specs = [
        parse_param_spec("sniper_chrono_mult:float:1.0:2.5:2.35"),
        parse_param_spec("p0_speed_bonus:float:-0.2:0.5:0.35"),
        parse_param_spec("vanguard_hp_scale:float:0.7:1.8:1.65"),
    ]
    res = run_external_auto_balance(
        cmd_tpl,
        specs,
        reference_cmd=ref_cmd,
        workers=workers,
        es_generations=4,
        es_lambda=8,
        pareto_verify_k=3,
        train_pop=16,
        train_gens=5,
        holdout_pop=18,
        holdout_gens=6,
        holdout_pairs=16,
        use_surrogate=True,
        verbose=True,
    )
    assert res["success"] is True, f"External 3D surrogate auto-balancer failed: {res}"
    rep_mult = float(res["recommended_params"]["sniper_chrono_mult"])
    rep_p0b = float(res["recommended_params"]["p0_speed_bonus"])
    rep_vhp = float(res["recommended_params"]["vanguard_hp_scale"])
    assert rep_mult < 1.65, f"Expected repaired sniper_chrono_mult < 1.65, got {rep_mult}"
    assert abs(rep_p0b) < 0.18, f"Expected repaired |p0_speed_bonus| < 0.18, got {rep_p0b}"
    assert res["final_loss_delta"] < -0.50, f"Expected major loss drop, got {res['final_loss_delta']}"
    assert res["final_gate_report"]["gate_passed"] is True
    print(
        f"[PASS] external_auto_balance 3D RBF-Surrogate self-test (v{EXT_BALANCER_VERSION}) | "
        f"mult: 2.35->{rep_mult:.3f}, p0b: +0.35->{rep_p0b:+.3f}, vhp: 1.65->{rep_vhp:.3f} | "
        f"Final Loss: {res['final_base_loss']:.4f} -> {res['final_patched_loss']:.4f} ({res['final_loss_delta']:+.4f}) | "
        f"CI Gate=PASS | elapsed={res['elapsed_s']:.2f}s"
    )
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description=f"VeriDeck v{EXT_BALANCER_VERSION} Universal External-Engine Multi-Objective Auto-Balancer"
    )
    ap.add_argument("--cmd-template", default=None, help="External JSON-Stdio command template with {param} placeholders")
    ap.add_argument("--param", action="append", default=[], help="Parameter spec: name:float|int:lo:hi:base (repeatable)")
    ap.add_argument("--reference-cmd", default=None, help="Optional healthy baseline engine command for Cross-Version gate")
    ap.add_argument("--workers", type=int, default=4, help="SubprocessSimPool workers (>=1)")
    ap.add_argument("--generations", type=int, default=3, help="Evolution Strategy generations")
    ap.add_argument("--lambda-pop", type=int, default=6, help="Candidates per ES generation")
    ap.add_argument("--pareto-verify-k", type=int, default=3, help="Pareto frontier points verified on Hold-out")
    ap.add_argument("--max-edit-cost", type=float, default=0.0, help="Optional maximum edit cost cap (0 = unlimited)")
    ap.add_argument("--max-param-delta-frac", type=float, default=0.0, help="Optional max relative range displacement per parameter in (0, 1] (0 = unlimited)")
    ap.add_argument("--max-turn-delta", type=float, default=0.0, help="Optional max |patched_avg_turns - ref_avg_turns| tempo drift (0 = unlimited)")
    ap.add_argument("--min-preservation-score", type=float, default=0.0, help="Hard floor on mechanic_preservation_score in [0, 1] (0 = advisory)")
    ap.add_argument("--preservation-weight", type=float, default=0.25, help="Multi-objective weight on (1 - mechanic_preservation_score)")
    ap.add_argument("--policy-json", default=None, help="Optional designer policy JSON ({forbidden_changes, protected_mechanics})")
    ap.add_argument("--target-p0-wr", type=float, default=0.50, help="Designer target First-Player WR")
    ap.add_argument("--target-entropy", type=float, default=0.70, help="Designer target Meta normalized entropy")
    ap.add_argument("--target-avg-turns", type=float, default=0.0, help="Optional target average match turns (0 = off)")
    ap.add_argument("--no-surrogate", action="store_true", help="Disable RBF surrogate pre-screening (for ablation)")
    ap.add_argument("--train-seed", type=int, default=361001)
    ap.add_argument("--holdout-seed", type=int, default=369009)
    ap.add_argument("--final-seed", type=int, default=376928)
    ap.add_argument("--out-patch", default=None, help="Write recommended parameters + metadata JSON")
    ap.add_argument("--out-pareto", default=None, help="Write Hold-out verified Pareto frontier JSON")
    ap.add_argument("--out-pr-md", default=None, help="Optional GitHub PR Markdown audit summary path")
    ap.add_argument("--out-workbench", default=None, help="Optional single-file offline HTML workbench output")
    ap.add_argument("--self-test", action="store_true", help="Auto-repair doubly-broken compiled C++20 Arena binary end-to-end")
    ap.add_argument("--self-test-3d", action="store_true", help="Auto-repair 3D broken compiled C++20 Arena via RBF Surrogate ES")
    args = ap.parse_args(argv)

    workers = max(1, int(args.workers))
    if args.self_test:
        return _run_self_test(workers)
    if args.self_test_3d:
        return _run_self_test_3d(workers)
    if not args.cmd_template or not args.param:
        ap.error("--cmd-template and at least one --param are required unless --self-test is passed")

    specs = [parse_param_spec(p) for p in args.param]
    ref_cmd = esb._split_cmd_cli(args.reference_cmd) if args.reference_cmd else None
    policy = DesignerPolicy.from_dict(json.loads(Path(args.policy_json).read_text(encoding="utf-8"))) if args.policy_json else DesignerPolicy()
    target = DesignerTarget(
        target_p0_wr=float(args.target_p0_wr),
        target_entropy=float(args.target_entropy),
        target_avg_turns=float(args.target_avg_turns),
        max_param_delta_frac=float(args.max_param_delta_frac),
        max_turn_delta=float(args.max_turn_delta),
        min_preservation_score=float(args.min_preservation_score),
        preservation_weight=float(args.preservation_weight),
    )
    res = run_external_auto_balance(
        args.cmd_template,
        specs,
        reference_cmd=ref_cmd,
        target=target,
        policy=policy,
        workers=workers,
        es_generations=max(1, int(args.generations)),
        es_lambda=max(2, int(args.lambda_pop)),
        pareto_verify_k=max(1, int(args.pareto_verify_k)),
        max_edit_cost=float(args.max_edit_cost),
        use_surrogate=not bool(args.no_surrogate),
        train_seed=int(args.train_seed),
        holdout_seed=int(args.holdout_seed),
        final_seed=int(args.final_seed),
    )

    if args.out_pareto:
        p_out = Path(args.out_pareto)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        p_out.write_text(
            json.dumps({"pareto_frontier": res.get("pareto_frontier", [])}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    if args.out_patch and res.get("success"):
        patch_p = Path(args.out_patch)
        patch_p.parent.mkdir(parents=True, exist_ok=True)
        out_payload = {k: v for k, v in res.items() if k != "final_gate_report"}
        patch_p.write_text(json.dumps(out_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.out_pr_md and res.get("final_gate_report"):
        md_p = Path(args.out_pr_md)
        md_p.parent.mkdir(parents=True, exist_ok=True)
        md = prc.render_pr_markdown(res["final_gate_report"], res, title="External Auto-Balance Final Confirmation")
        md_p.write_text(md, encoding="utf-8")
    if args.out_workbench and res.get("final_gate_report"):
        import workbench_generator as wg

        wb_p = Path(args.out_workbench)
        wb_p.parent.mkdir(parents=True, exist_ok=True)
        wb_html = wg.build_workbench_html(
            res["final_gate_report"],
            res.get("pareto_frontier") or [],
            [],
            title=f"External Auto-Balance ({res.get('recommended_label', '')})",
        )
        wb_p.write_text(wb_html, encoding="utf-8")

    return 0 if res.get("success") else 1


if __name__ == "__main__":
    sys.exit(main())
