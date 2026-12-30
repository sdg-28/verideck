#!/usr/bin/env python3
"""
VeriDeck v6.2.0 External Battle Simulator Bridge (Python Custom Game Adapter, JSON-Stdio Subprocess Protocol `verideck.sim.v1`, 5-Tier Adaptive Escalation & Multi-Process Pool).

Enables any competitive game team (Unity, Unreal, Python, Rust, Excel-driven
combat sims, auto-battlers, MOBAs, fighting games, or custom TCGs) to plug
their own match simulator directly into VeriDeck's Automated Balance Regression
Testing pipeline WITHOUT rewriting rules in `.card` DSL:

  1. Adaptive 2D MAP-Elites (Quality-Diversity build/comp discovery)
  2. Unbiased Best-Response Red-Team PSRO (Stage 1 QD search -> Stage 2a
     validation selection -> Stage 2b independent Final Hold-out + Wilson 95% CI
     + Reproducible Witness Replay)
  3. MWU Maximum-Entropy Nash Equilibrium & Shannon Meta Diversity
  4. CRN Baseline-vs-Patched CI Balance Regression Gate (exit 0 PASS / exit 2 FAIL)
     with Cross-Version Meta Break & confidence-shrunk loss, exporting JSON directly
     compatible with `python/analyze_report.py`.
  5. Multi-Process `SubprocessSimPool` with order-preserving `simulate_batch` and
     100% bit-for-bit determinism parity vs. single-worker `SubprocessSimAdapter`.
"""
from __future__ import annotations

import collections
import concurrent.futures
import hashlib
import json
import math
import queue
import random
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, Hashable, List, Optional, Sequence, Tuple

import numpy as np

BRIDGE_VERSION = "6.2.0"
SIM_PROTOCOL_VERSION = "verideck.sim.v1"
REPLAY_BUNDLE_SCHEMA = "verideck.replay.v1"


@dataclass
class SimOutcome:
    """Result of a single deterministic simulated match between P0 and P1."""
    winner: int          # 0 = P0 wins, 1 = P1 wins, -1 = draw
    turns: int = 1
    fast_otk: bool = False
    infinite_loop: bool = False
    replay_log: List[str] = field(default_factory=list)


class ExternalGameAdapter(ABC):
    """Minimal adapter interface (~20-40 lines) to bridge any external simulator."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable game/ruleset identifier."""

    @abstractmethod
    def sample_build(self, rng: random.Random) -> Any:
        """Sample a legal build / deck / team composition / loadout."""

    @abstractmethod
    def mutate_build(self, build: Any, rng: random.Random) -> Any:
        """Return a mutated copy of a legal build."""

    @abstractmethod
    def crossover_builds(self, parent_a: Any, parent_b: Any, rng: random.Random) -> Any:
        """Combine two legal builds into a legal child build."""

    @abstractmethod
    def build_key(self, build: Any) -> Hashable:
        """Canonical hashable key for deduplicating identical builds."""

    @abstractmethod
    def format_build(self, build: Any) -> List[str]:
        """Human-readable token list describing the build for reports/witnesses."""

    @abstractmethod
    def behavior_descriptor(self, build: Any) -> Tuple[float, float]:
        """2D behavioral descriptor (axis_0, axis_1) for MAP-Elites grid."""

    @abstractmethod
    def simulate_match(
        self,
        build_p0: Any,
        build_p1: Any,
        seed: int,
        record_replay: bool = False,
    ) -> SimOutcome:
        """Run one deterministic match; same (build_p0, build_p1, seed) must be reproducible."""

    def simulate_batch(
        self,
        requests: Sequence[Tuple[Any, Any, int, bool]],
    ) -> List[SimOutcome]:
        """Run a batch of matches preserving exact input order (overridden by SubprocessSimPool)."""
        return [
            self.simulate_match(b0, b1, s, record_replay=rec)
            for (b0, b1, s, rec) in requests
        ]


@dataclass
class BridgeConfig:
    pop_size: int = 24
    generations: int = 8
    eval_pairs_per_ind: int = 4
    top_meta_k: int = 5
    matrix_pairs_per_matchup: int = 6
    psro_rounds: int = 2
    red_pop_size: int = 20
    red_generations: int = 8
    red_top_k_verify: int = 3
    stage2a_val_pairs: int = 8
    adaptive_stage2a: bool = True
    holdout_pairs: int = 16
    crn_seat_pairs: int = 40
    cv_scout_builds: int = 48
    budget_tier: str = "custom"
    exploit_ci_threshold: float = 0.52
    seed: int = 32001


# Standardized 5-tier search budgets for Recall-vs-Runtime CI calibration
BUDGET_TIERS: Dict[str, Dict[str, Any]] = {
    "tiny": {
        "pop_size": 12, "generations": 3, "eval_pairs_per_ind": 2,
        "top_meta_k": 4, "matrix_pairs_per_matchup": 3, "psro_rounds": 1,
        "red_pop_size": 12, "red_generations": 3, "stage2a_val_pairs": 3,
        "holdout_pairs": 8, "crn_seat_pairs": 24, "cv_scout_builds": 12,
    },
    "fast_ci": {
        "pop_size": 18, "generations": 5, "eval_pairs_per_ind": 3,
        "top_meta_k": 5, "matrix_pairs_per_matchup": 5, "psro_rounds": 2,
        "red_pop_size": 18, "red_generations": 5, "stage2a_val_pairs": 4,
        "holdout_pairs": 16, "crn_seat_pairs": 40, "cv_scout_builds": 48,
    },
    "standard": {
        "pop_size": 24, "generations": 6, "eval_pairs_per_ind": 3,
        "top_meta_k": 5, "matrix_pairs_per_matchup": 5, "psro_rounds": 2,
        "red_pop_size": 24, "red_generations": 6, "stage2a_val_pairs": 6,
        "holdout_pairs": 16, "crn_seat_pairs": 40, "cv_scout_builds": 72,
    },
    "thorough": {
        "pop_size": 32, "generations": 8, "eval_pairs_per_ind": 3,
        "top_meta_k": 5, "matrix_pairs_per_matchup": 6, "psro_rounds": 2,
        "red_pop_size": 32, "red_generations": 8, "stage2a_val_pairs": 6,
        "holdout_pairs": 16, "crn_seat_pairs": 40, "cv_scout_builds": 112,
    },
    "research": {
        "pop_size": 44, "generations": 10, "eval_pairs_per_ind": 4,
        "top_meta_k": 6, "matrix_pairs_per_matchup": 6, "psro_rounds": 3,
        "red_pop_size": 40, "red_generations": 10, "stage2a_val_pairs": 8,
        "holdout_pairs": 24, "crn_seat_pairs": 48, "cv_scout_builds": 160,
    },
}


def make_budget_config(tier: str, seed: int = 32001) -> BridgeConfig:
    """Create a standardized BridgeConfig for one of the 5 named budget tiers."""
    key = tier.strip().lower()
    if key not in BUDGET_TIERS:
        raise ValueError(f"Unknown budget tier '{tier}'; valid: {sorted(BUDGET_TIERS.keys())}")
    return BridgeConfig(**BUDGET_TIERS[key], budget_tier=key, seed=int(seed))


# v5.1.0 hard cap for Direction E top-up target pairs (defense-in-depth against runaway/runtime DoS
# from misconfigured thresholds or post-construction attribute mutation; enforced here, in CLI, in
# project_config validation and in C++ parse_patch_json / run_patch_verification).
MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS = 1024


@dataclass
class GateThresholds:
    max_first_player_dev: float = 0.08
    abs_max_first_player_dev: float = 0.15
    max_exploitability: float = 0.08
    max_exploit_increase: float = 0.03
    max_cross_version_exploit: float = 0.12
    # v5.1.0 (Direction E): Cross-Version Hold-out 门禁的确认阈值 + 序贯功效感知增补（Sequential Power-Aware Top-up）
    # 初始 Hold-out（24/32 对）的 95% CI 下界必须 > cross_version_ci_threshold 才判 Meta Break；
    # 当因果/可利用度条件已全部满足、但 ci_low 落入 [cross_version_topup_ci_floor, cross_version_ci_threshold]
    # 的"模糊带"时，仅对这一个候选按独立派生种子追加 Hold-out 对至 cross_version_topup_target_pairs，
    # 再用合并池重算统计与门禁（不降低阈值本身，避免抬高 FPR）。
    cross_version_ci_threshold: float = 0.54
    cross_version_topup_ci_floor: float = 0.42
    cross_version_topup_target_pairs: int = 96
    enable_cross_version_topup: bool = True
    max_otk_rate: float = 0.30
    min_entropy_drop: float = 0.35

    def __post_init__(self) -> None:
        thr = float(self.cross_version_ci_threshold)
        floor = float(self.cross_version_topup_ci_floor)
        raw_target = self.cross_version_topup_target_pairs
        if not math.isfinite(thr) or not (0.0 < thr <= 1.0):
            raise ValueError(f"cross_version_ci_threshold must be a finite number in (0, 1]; got {self.cross_version_ci_threshold!r}")
        if not math.isfinite(floor) or not (0.0 <= floor <= thr):
            raise ValueError(
                f"cross_version_topup_ci_floor must be a finite number in [0, cross_version_ci_threshold={thr}]; got {self.cross_version_topup_ci_floor!r}"
            )
        if isinstance(raw_target, bool) or not isinstance(raw_target, (int, float)):
            raise ValueError(
                f"cross_version_topup_target_pairs must be an integer in [1, {MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS}]; got {raw_target!r}"
            )
        if isinstance(raw_target, float) and (not math.isfinite(raw_target) or raw_target != int(raw_target)):
            raise ValueError(
                f"cross_version_topup_target_pairs must be an integer in [1, {MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS}]; got {raw_target!r}"
            )
        target = int(raw_target)
        if target < 1 or target > MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS:
            raise ValueError(
                f"cross_version_topup_target_pairs must be an integer in [1, {MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS}]; got {raw_target!r}"
            )
        self.cross_version_topup_target_pairs = target


# Full-field snapshot of GateThresholds (mirrors replay_bundle.DEFAULT_THRESHOLDS).
THRESHOLD_FIELDS: Tuple[str, ...] = (
    "max_first_player_dev",
    "abs_max_first_player_dev",
    "max_exploitability",
    "max_exploit_increase",
    "max_cross_version_exploit",
    "cross_version_ci_threshold",
    "cross_version_topup_ci_floor",
    "cross_version_topup_target_pairs",
    "enable_cross_version_topup",
    "max_otk_rate",
    "min_entropy_drop",
)

_BOOL_THRESHOLD_FIELDS = frozenset({"enable_cross_version_topup"})
_INT_THRESHOLD_FIELDS = frozenset({"cross_version_topup_target_pairs"})


def thresholds_to_dict(th: GateThresholds) -> Dict[str, Any]:
    """Full-field snapshot of the effective thresholds (replay-bundle compatible)."""
    return {name: getattr(th, name) for name in THRESHOLD_FIELDS}


def thresholds_from_mapping(obj: Dict[str, Any]) -> GateThresholds:
    """Build a GateThresholds from a partial mapping, with strict validation.

    Raises ValueError with a clear message on: unknown key, wrong type (bool/int),
    non-finite number, or out-of-range value (delegated to ``GateThresholds.__post_init__``).
    """
    if not isinstance(obj, dict):
        raise ValueError("thresholds JSON must be a JSON object")
    unknown = sorted(set(obj.keys()) - set(THRESHOLD_FIELDS))
    if unknown:
        raise ValueError(
            f"unknown threshold key(s): {', '.join(unknown)}; allowed: {', '.join(THRESHOLD_FIELDS)}"
        )
    kwargs: Dict[str, Any] = {}
    for name, value in obj.items():
        if name in _BOOL_THRESHOLD_FIELDS:
            if not isinstance(value, bool):
                raise ValueError(f"threshold '{name}' must be a boolean, got {value!r}")
        elif name in _INT_THRESHOLD_FIELDS:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"threshold '{name}' must be an integer, got {value!r}")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"threshold '{name}' must be a finite number, got {value!r}")
            if not math.isfinite(float(value)):
                raise ValueError(f"threshold '{name}' must be finite, got {value!r}")
        kwargs[name] = value
    return GateThresholds(**kwargs)


@dataclass(frozen=True)
class GateAblationConfig:
    """Component toggles for scientific gate ablation benchmarks (all True in production)."""
    enable_cross_version: bool = True
    enable_non_mirror: bool = True
    use_conjunction_stage2a: bool = True
    screen_map_elites_archive: bool = True


def wilson_ci_95(wins: float, total: int, z: float = 1.96) -> Tuple[float, float]:
    if total <= 0:
        return (0.0, 1.0)
    p = max(0.0, min(1.0, wins / total))
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def summarize_paired_crn(pair_pat: Sequence[float], pair_diff: Sequence[float]) -> Tuple[float, float, float, float]:
    """Summarize paired CRN Hold-out pairs: (mean_pat, ci_low, mean_diff, diff_z).

    Paired SE uses ddof=1 (sd/sqrt(n)); ci_low = mean_pat - 1.96 * se_pat clamped to [0, 1].
    Shared by the initial Stage-2b Hold-out and the v5.1.0 Direction E pooled top-up batch.
    """
    n = len(pair_pat)
    if n <= 0:
        return 0.5, 0.0, 0.0, 0.0
    mean_pat = float(np.mean(pair_pat))
    mean_diff = float(np.mean(pair_diff))
    se_pat = float(np.std(pair_pat, ddof=1) / math.sqrt(n)) if n > 1 else 0.0
    se_diff = float(np.std(pair_diff, ddof=1) / math.sqrt(n)) if n > 1 else 0.0
    ci_lo = max(0.0, min(1.0, mean_pat - 1.96 * se_pat))
    diff_z = (mean_diff / se_diff) if se_diff > 1e-6 else (10.0 if mean_diff > 1e-6 else 0.0)
    return mean_pat, ci_lo, mean_diff, diff_z


def cross_version_topup_eligible(
    exploit: float,
    causal_delta: float,
    diff_z: float,
    ci_low: float,
    initial_pairs: int,
    thresholds: GateThresholds = GateThresholds(),
) -> bool:
    """Direction E predicate: should the single held-out champion receive a power-aware top-up batch?

    Triggered ONLY when the causal/exploitability conditions of the Cross-Version gate already
    hold (exploit > max_cross_version_exploit, causal_delta > 0.08, diff_z >= 2.0) but the
    initial Hold-out CI lower bound falls in the ambiguous band [floor, threshold] (i.e. not yet
    > threshold, and not hopelessly below the floor). Never relaxes the 0.54 confirmation
    threshold itself and is evaluated at most once for the one Stage-2b champion.
    """
    # Re-clamp at use site: a caller may mutate the attribute after construction (e.g. CLI overrides).
    target = min(
        MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS,
        max(int(initial_pairs), int(thresholds.cross_version_topup_target_pairs)),
    )
    return bool(
        thresholds.enable_cross_version_topup
        and int(initial_pairs) < target
        and float(exploit) > float(thresholds.max_cross_version_exploit)
        and float(causal_delta) > 0.08
        and float(diff_z) >= 2.0
        and not (float(ci_low) > float(thresholds.cross_version_ci_threshold))
        and float(ci_low) >= float(thresholds.cross_version_topup_ci_floor)
    )


def cross_version_break_detected(
    ci_low: float,
    exploit: float,
    causal_delta: float,
    diff_z: float,
    thresholds: GateThresholds = GateThresholds(),
) -> bool:
    """Final Cross-Version Meta-Break verdict (Stage-2b gate final predicate).

    Mirrors ``evaluate_snapshot_gates`` in cpp/src/patch.cpp. Strict inequalities on
    ``ci_low > cross_version_ci_threshold``, ``exploit > max_cross_version_exploit``
    and ``causal_delta > 0.08``; ``diff_z >= 2.0`` is non-strict.
    """
    return bool(
        float(ci_low) > float(thresholds.cross_version_ci_threshold)
        and float(exploit) > float(thresholds.max_cross_version_exploit)
        and float(causal_delta) > 0.08
        and float(diff_z) >= 2.0
    )


def solve_mwu_nash(payoff: np.ndarray, iters: int = 1000) -> Tuple[np.ndarray, float]:
    """Symmetric zero-sum MWU time-averaged Nash equilibrium + normalized entropy."""
    n = payoff.shape[0]
    if n <= 0:
        return np.array([]), 0.0
    if n == 1:
        return np.array([1.0]), 0.0
    eta = math.sqrt(2.0 * math.log(max(2, n)) / max(1, iters))
    w = np.ones(n, dtype=np.float64) / n
    acc = np.zeros(n, dtype=np.float64)
    for _ in range(iters):
        acc += w
        u = payoff @ w
        w *= np.exp(eta * (u - 0.5))
        s = float(w.sum())
        if s <= 0.0 or not math.isfinite(s):
            w = np.ones(n, dtype=np.float64) / n
        else:
            w /= s
    nash = acc / float(acc.sum())
    ent = -sum(float(p) * math.log(float(p)) for p in nash if p > 1e-12)
    norm_ent = ent / math.log(n) if n > 1 else 0.0
    return nash, float(max(0.0, min(1.0, norm_ent)))


def _score_for(winner: int, seat: int) -> float:
    if winner == seat:
        return 1.0
    if winner < 0:
        return 0.5
    return 0.0


def _derive_seed(base_seed: int, tag: str) -> int:
    h = hashlib.blake2b(f"{base_seed}:{tag}".encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "little") & ((1 << 63) - 1)


def _bin_index(val: float, q25: float, q50: float, q75: float) -> int:
    if val <= q25:
        return 0
    if val <= q50:
        return 1
    if val <= q75:
        return 2
    return 3


def _eval_build_vs_pool(
    adapter: ExternalGameAdapter,
    build: Any,
    opponents: Sequence[Any],
    opp_weights: Optional[Sequence[float]],
    pairs: int,
    rng: random.Random,
) -> Tuple[float, int, int, int, int]:
    """Return (win_rate, p0_wins_2x, total_games, otk_count, loop_count)."""
    if not opponents or pairs <= 0:
        return (0.5, 0, 0, 0, 0)
    n_opp = len(opponents)
    reqs: List[Tuple[Any, Any, int, bool]] = []
    for _ in range(pairs):
        if opp_weights is not None:
            opp = rng.choices(opponents, weights=opp_weights, k=1)[0]
        else:
            opp = opponents[rng.randrange(n_opp)]
        s0 = rng.getrandbits(63)
        s1 = rng.getrandbits(63)
        reqs.append((build, opp, s0, False))
        reqs.append((opp, build, s1, False))
    outs = adapter.simulate_batch(reqs)
    wins = 0.0
    p0_wins = 0
    otks = 0
    loops = 0
    total = len(outs)
    for k in range(0, total, 2):
        o0 = outs[k]
        o1 = outs[k + 1]
        wins += _score_for(o0.winner, 0) + _score_for(o1.winner, 1)
        p0_wins += (1 if o0.winner == 0 else 0) + (1 if o1.winner == 0 else 0)
        otks += int(o0.fast_otk) + int(o1.fast_otk)
        loops += int(o0.infinite_loop) + int(o1.infinite_loop)
    return (wins / max(1, total), p0_wins, total, otks, loops)


def _eval_builds_vs_pool_batched(
    adapter: ExternalGameAdapter,
    builds: Sequence[Any],
    opponents: Sequence[Any],
    opp_weights: Optional[Sequence[float]],
    pairs: int,
    rng: random.Random,
) -> List[Tuple[float, int, int, int, int]]:
    """Batch-evaluate multiple builds against an opponent pool in ONE simulate_batch call.

    Preserves exact deterministic RNG draw order (build-by-build) while maximizing
    multi-worker throughput in SubprocessSimPool (1w == Nw bit-for-bit exact).
    """
    if not builds:
        return []
    if not opponents or pairs <= 0:
        return [(0.5, 0, 0, 0, 0) for _ in builds]
    n_opp = len(opponents)
    reqs: List[Tuple[Any, Any, int, bool]] = []
    stride = 2 * pairs
    for b in builds:
        for _ in range(pairs):
            if opp_weights is not None:
                opp = rng.choices(opponents, weights=opp_weights, k=1)[0]
            else:
                opp = opponents[rng.randrange(n_opp)]
            s0 = rng.getrandbits(63)
            s1 = rng.getrandbits(63)
            reqs.append((b, opp, s0, False))
            reqs.append((opp, b, s1, False))
    outs = adapter.simulate_batch(reqs)
    results: List[Tuple[float, int, int, int, int]] = []
    for idx_b in range(len(builds)):
        base = idx_b * stride
        wins = 0.0
        p0_wins = 0
        otks = 0
        loops = 0
        for k in range(base, base + stride, 2):
            o0 = outs[k]
            o1 = outs[k + 1]
            wins += _score_for(o0.winner, 0) + _score_for(o1.winner, 1)
            p0_wins += (1 if o0.winner == 0 else 0) + (1 if o1.winner == 0 else 0)
            otks += int(o0.fast_otk) + int(o1.fast_otk)
            loops += int(o0.infinite_loop) + int(o1.infinite_loop)
        results.append((wins / max(1, stride), p0_wins, stride, otks, loops))
    return results


def run_map_elites_evolution(
    adapter: ExternalGameAdapter,
    cfg: BridgeConfig,
    seed: int,
) -> Dict[str, Any]:
    """Adaptive 4x4 2D MAP-Elites discovery + payoff matrix + MWU Nash Meta."""
    rng = random.Random(_derive_seed(seed, "map_elites"))

    # 1. Calibrate 2D behavior quartiles from 64 legal sampled builds
    probe_builds = [adapter.sample_build(rng) for _ in range(64)]
    b0 = np.array([adapter.behavior_descriptor(b)[0] for b in probe_builds], dtype=np.float64)
    b1 = np.array([adapter.behavior_descriptor(b)[1] for b in probe_builds], dtype=np.float64)
    q0 = tuple(float(x) for x in np.quantile(b0, [0.25, 0.50, 0.75]))
    q1 = tuple(float(x) for x in np.quantile(b1, [0.25, 0.50, 0.75]))

    archive: Dict[Tuple[int, int], Tuple[Any, float, int]] = {}
    pop = [adapter.sample_build(rng) for _ in range(max(6, cfg.pop_size))]
    total_otk = 0
    total_loops = 0
    total_games = 0

    for gen in range(max(1, cfg.generations)):
        pop_evals = _eval_builds_vs_pool_batched(
            adapter, pop, pop, None, cfg.eval_pairs_per_ind, rng
        )
        scored: List[Tuple[Any, float]] = []
        for ind, (wr, _, g, otks, loops) in zip(pop, pop_evals):
            total_otk += otks
            total_loops += loops
            total_games += g
            scored.append((ind, wr))

            d0, d1 = adapter.behavior_descriptor(ind)
            cell = (_bin_index(d0, *q0), _bin_index(d1, *q1))
            if cell not in archive:
                archive[cell] = (ind, wr, gen)
            else:
                inc_b, inc_wr, inc_gen = archive[cell]
                # Direct 4-game mirrored playoff to eliminate stale weak occupants
                h2h_wr, _, hg, ho, hl = _eval_build_vs_pool(adapter, ind, [inc_b], None, 2, rng)
                total_otk += ho
                total_loops += hl
                total_games += hg
                if h2h_wr > 0.5 or (abs(h2h_wr - 0.5) < 1e-9 and wr > inc_wr):
                    archive[cell] = (ind, max(wr, h2h_wr), gen)

        scored.sort(key=lambda x: x[1], reverse=True)
        elite_n = max(2, len(scored) // 4)
        elites = [b for b, _ in scored[:elite_n]]
        arch_builds = [v[0] for v in archive.values()]

        next_pop: List[Any] = list(elites)
        while len(next_pop) < len(pop):
            if arch_builds and rng.random() < 0.30:
                pa = rng.choice(arch_builds)
                pb = rng.choice(elites)
            else:
                pa = rng.choice(elites)
                pb = rng.choice(elites)
            child = adapter.crossover_builds(pa, pb, rng) if rng.random() < 0.6 else pa
            child = adapter.mutate_build(child, rng)
            next_pop.append(child)
        pop = next_pop

    # Deduplicate Top-K Meta builds from archive + elites
    candidates = sorted(
        [(v[0], v[1]) for v in archive.values()],
        key=lambda x: x[1],
        reverse=True,
    )
    meta_builds: List[Any] = []
    seen = set()
    for b, _ in candidates:
        k = adapter.build_key(b)
        if k not in seen:
            seen.add(k)
            meta_builds.append(b)
            if len(meta_builds) >= cfg.top_meta_k:
                break
    while len(meta_builds) < 2:
        b = adapter.sample_build(rng)
        k = adapter.build_key(b)
        if k not in seen:
            seen.add(k)
            meta_builds.append(b)

    # Full pairwise payoff matrix with CRN mirrored seats
    n_meta = len(meta_builds)
    payoff = np.full((n_meta, n_meta), 0.5, dtype=np.float64)
    mat_p0_wins = 0.0
    mat_games = 0
    mat_otk = 0
    mat_loops = 0
    mat_turns = 0
    mat_reqs: List[Tuple[Any, Any, int, bool]] = []
    mat_slices: List[Tuple[int, int, int, int]] = []
    for i in range(n_meta):
        for j in range(i + 1, n_meta):
            start_idx = len(mat_reqs)
            for _ in range(cfg.matrix_pairs_per_matchup):
                s0 = rng.getrandbits(63)
                s1 = rng.getrandbits(63)
                mat_reqs.append((meta_builds[i], meta_builds[j], s0, False))
                mat_reqs.append((meta_builds[j], meta_builds[i], s1, False))
            mat_slices.append((i, j, start_idx, len(mat_reqs)))
    mat_outs = adapter.simulate_batch(mat_reqs)
    for i, j, s_idx, e_idx in mat_slices:
        w_i = 0.0
        for k in range(s_idx, e_idx, 2):
            o0 = mat_outs[k]
            o1 = mat_outs[k + 1]
            w_i += _score_for(o0.winner, 0) + _score_for(o1.winner, 1)
            mat_p0_wins += _score_for(o0.winner, 0) + _score_for(o1.winner, 0)
            mat_otk += int(o0.fast_otk) + int(o1.fast_otk)
            mat_loops += int(o0.infinite_loop) + int(o1.infinite_loop)
            mat_turns += o0.turns + o1.turns
            mat_games += 2
        wr_ij = w_i / max(1, 2 * cfg.matrix_pairs_per_matchup)
        payoff[i, j] = wr_ij
        payoff[j, i] = 1.0 - wr_ij

    nash, norm_ent = solve_mwu_nash(payoff)
    coverage = len(archive) / 16.0
    qd_score = sum(v[1] for v in archive.values()) / 16.0

    return {
        "meta_builds": meta_builds,
        "payoff": payoff,
        "nash": nash,
        "norm_entropy": norm_ent,
        "coverage": coverage,
        "qd_score": qd_score,
        "archive_builds": [v[0] for v in archive.values()],
        "first_player_wr": mat_p0_wins / max(1, mat_games),
        "fast_otk_rate": mat_otk / max(1, mat_games),
        "avg_turns": mat_turns / max(1, mat_games),
        "infinite_loops": total_loops + mat_loops,
        "matrix_games": mat_games,
    }


def run_red_team_psro(
    adapter: ExternalGameAdapter,
    evo: Dict[str, Any],
    cfg: BridgeConfig,
    seed: int,
) -> Dict[str, Any]:
    """Unbiased 3-stage Best-Response Red-Team PSRO with Witness Replay."""
    meta_builds = list(evo["meta_builds"])
    payoff = evo["payoff"].copy()
    nash = evo["nash"].copy()
    archive_seeds = list(evo["archive_builds"])

    rounds: List[Dict[str, Any]] = []
    any_expanded = False
    extra_loops = 0

    for r in range(max(1, cfg.psro_rounds)):
        rng_s1 = random.Random(_derive_seed(seed, f"psro_r{r}_s1"))
        rng_s2a = random.Random(_derive_seed(seed, f"psro_r{r}_s2a"))
        rng_s2b = random.Random(_derive_seed(seed, f"psro_r{r}_s2b"))

        # Stage 1: Diversity-seeded Best-Response search against Nash Meta
        red_pop: List[Any] = []
        for b in archive_seeds[: cfg.red_pop_size // 2]:
            red_pop.append(adapter.mutate_build(b, rng_s1))
        while len(red_pop) < cfg.red_pop_size:
            red_pop.append(adapter.sample_build(rng_s1))

        best_seen: Dict[Hashable, Tuple[Any, float]] = {}
        weights_list = [float(x) for x in nash]
        for _ in range(max(1, cfg.red_generations)):
            red_evals = _eval_builds_vs_pool_batched(
                adapter, red_pop, meta_builds, weights_list, cfg.eval_pairs_per_ind, rng_s1
            )
            scored: List[Tuple[Any, float]] = []
            for ind, (wr, _, _, _, loops) in zip(red_pop, red_evals):
                extra_loops += loops
                scored.append((ind, wr))
                k = adapter.build_key(ind)
                if k not in best_seen or wr > best_seen[k][1]:
                    best_seen[k] = (ind, wr)
            scored.sort(key=lambda x: x[1], reverse=True)
            elites = [b for b, _ in scored[: max(2, len(scored) // 4)]]
            next_pop = list(elites)
            while len(next_pop) < len(red_pop):
                pa = rng_s1.choice(elites)
                pb = rng_s1.choice(elites)
                child = adapter.crossover_builds(pa, pb, rng_s1) if rng_s1.random() < 0.6 else pa
                next_pop.append(adapter.mutate_build(child, rng_s1))
            red_pop = next_pop

        top_cands = sorted(best_seen.values(), key=lambda x: x[1], reverse=True)[: cfg.red_top_k_verify]

        # Stage 2a: Contention-adaptive independent validation selection (eliminates Max-of-K bias without wasting budget)
        champ = top_cands[0][0]
        top_wr = top_cands[0][1]
        if cfg.adaptive_stage2a:
            contenders = [(b, w) for b, w in top_cands if w > 0.50 and (top_wr - w) <= 0.20]
            run_s2a = len(contenders) >= 2
            s2a_cands = contenders
        else:
            run_s2a = len(top_cands) >= 2
            s2a_cands = top_cands
        if run_s2a:
            s2a_evals = _eval_builds_vs_pool_batched(
                adapter, [c for c, _ in s2a_cands], meta_builds, weights_list, cfg.stage2a_val_pairs, rng_s2a
            )
            champ_val_wr = -1.0
            for (cand, _), (v_wr, _, _, _, loops) in zip(s2a_cands, s2a_evals):
                extra_loops += loops
                if v_wr > champ_val_wr:
                    champ_val_wr = v_wr
                    champ = cand

        # Stage 2b: Completely fresh Final Hold-out on single champion + Witness Replay
        ho_reqs: List[Tuple[Any, Any, int, bool]] = []
        ho_meta: List[Tuple[int, int, Any]] = []
        for _ in range(cfg.holdout_pairs):
            opp_idx = rng_s2b.choices(range(len(meta_builds)), weights=weights_list, k=1)[0]
            opp = meta_builds[opp_idx]
            s0 = rng_s2b.getrandbits(63)
            s1 = rng_s2b.getrandbits(63)
            ho_reqs.append((champ, opp, s0, False))
            ho_reqs.append((opp, champ, s1, False))
            ho_meta.append((s0, s1, opp))
        ho_outs = adapter.simulate_batch(ho_reqs)
        ho_wins = 0.0
        ho_games = 0
        witness_info = None
        for idx_p, (s0, s1, opp) in enumerate(ho_meta):
            o0 = ho_outs[2 * idx_p]
            o1 = ho_outs[2 * idx_p + 1]
            extra_loops += int(o0.infinite_loop) + int(o1.infinite_loop)
            ho_wins += _score_for(o0.winner, 0) + _score_for(o1.winner, 1)
            ho_games += 2
            if witness_info is None and o0.winner == 0:
                witness_info = (s0, True, opp)
            elif witness_info is None and o1.winner == 1:
                witness_info = (s1, False, opp)

        if witness_info is None:
            fallback_seed = rng_s2b.getrandbits(63)
            witness_info = (fallback_seed, True, meta_builds[0])

        w_seed, w_br_first, w_opp = witness_info
        w_out = (
            adapter.simulate_match(champ, w_opp, w_seed, record_replay=True)
            if w_br_first
            else adapter.simulate_match(w_opp, champ, w_seed, record_replay=True)
        )

        ho_wr = ho_wins / max(1, ho_games)
        ci_lo, ci_hi = wilson_ci_95(ho_wins, ho_games)
        exploit = max(0.0, ho_wr - 0.5)

        rr = {
            "round": r,
            "meta_size": len(meta_builds),
            "br_build": adapter.format_build(champ),
            "br_holdout_wr": ho_wr,
            "br_ci_low": ci_lo,
            "br_ci_high": ci_hi,
            "exploitability": exploit,
            "holdout_games": ho_games,
            "added_to_meta": False,
            "witness": {
                "seed": w_seed,
                "seed_str": str(w_seed),
                "br_first": w_br_first,
                "turns": w_out.turns,
                "br_deck": adapter.format_build(champ),
                "meta_deck": adapter.format_build(w_opp),
                "replay_log": w_out.replay_log,
            },
        }

        champ_key = adapter.build_key(champ)
        in_meta = any(adapter.build_key(b) == champ_key for b in meta_builds)
        if ci_lo > cfg.exploit_ci_threshold and not in_meta and (r + 1 < cfg.psro_rounds):
            rr["added_to_meta"] = True
            any_expanded = True
            rounds.append(rr)

            n_old = len(meta_builds)
            meta_builds.append(champ)
            new_payoff = np.full((n_old + 1, n_old + 1), 0.5, dtype=np.float64)
            new_payoff[:n_old, :n_old] = payoff
            rng_exp = random.Random(_derive_seed(seed, f"psro_r{r}_expand"))
            exp_reqs: List[Tuple[Any, Any, int, bool]] = []
            for j in range(n_old):
                opp_j = meta_builds[j]
                for _ in range(cfg.matrix_pairs_per_matchup):
                    s0 = rng_exp.getrandbits(63)
                    s1 = rng_exp.getrandbits(63)
                    exp_reqs.append((champ, opp_j, s0, False))
                    exp_reqs.append((opp_j, champ, s1, False))
            exp_outs = adapter.simulate_batch(exp_reqs)
            stride_exp = 2 * cfg.matrix_pairs_per_matchup
            for j in range(n_old):
                base_j = j * stride_exp
                w_new = 0.0
                for k in range(base_j, base_j + stride_exp, 2):
                    o0 = exp_outs[k]
                    o1 = exp_outs[k + 1]
                    w_new += _score_for(o0.winner, 0) + _score_for(o1.winner, 1)
                    extra_loops += int(o0.infinite_loop) + int(o1.infinite_loop)
                wr_new = w_new / max(1, stride_exp)
                new_payoff[n_old, j] = wr_new
                new_payoff[j, n_old] = 1.0 - wr_new
            payoff = new_payoff
            nash, _ = solve_mwu_nash(payoff)
        else:
            rounds.append(rr)
            break

    last = rounds[-1]
    if last["br_ci_low"] <= cfg.exploit_ci_threshold:
        status = "ABSORBED_BY_META" if any_expanded else "ROBUST_META"
    else:
        status = "EXPLOIT_FOUND_UNEXPANDED" if cfg.psro_rounds <= 1 else "UNCOUNTERED_THREAT"

    _, final_ent = solve_mwu_nash(payoff)
    return {
        "status": status,
        "rounds": rounds,
        "initial_exploitability": rounds[0]["exploitability"],
        "residual_exploitability": last["exploitability"],
        "br_holdout_wr": last["br_holdout_wr"],
        "br_ci_low": last["br_ci_low"],
        "holdout_games": last["holdout_games"],
        "final_entropy": final_ent,
        "witness": last["witness"],
        "extra_loops": extra_loops,
        "final_meta_builds": meta_builds,
        "final_meta_weights": [float(x) for x in nash],
        "last_champ_build": champ,
    }


def evaluate_external_snapshot(
    adapter: ExternalGameAdapter,
    cfg: BridgeConfig,
    seed: int,
) -> Dict[str, Any]:
    evo = run_map_elites_evolution(adapter, cfg, seed)
    rt = run_red_team_psro(adapter, evo, cfg, seed)

    # Dedicated CRN-paired seat & tempo probe (40 mirrored pairs = 80 games) using identical
    # sampled builds & match seeds across Baseline and Patched to eliminate deck-evolution confounding.
    rng_crn = random.Random(_derive_seed(seed, "crn_seat_eval"))
    crn_pairs = max(1, int(cfg.crn_seat_pairs))
    crn_reqs: List[Tuple[Any, Any, int, bool]] = []
    for _ in range(crn_pairs):
        b0 = adapter.sample_build(rng_crn)
        b1 = adapter.sample_build(rng_crn)
        ms = rng_crn.getrandbits(63)
        crn_reqs.append((b0, b1, ms, False))
        crn_reqs.append((b1, b0, ms, False))
    crn_outs = adapter.simulate_batch(crn_reqs)
    crn_p0_pts = 0.0
    crn_pair_p0: List[float] = []
    crn_probe_meta: List[Tuple[Any, Any, int, int, int, bool, bool]] = []
    crn_draws = 0
    crn_otks = 0
    crn_turns = 0
    crn_loops = 0
    for k in range(0, len(crn_outs), 2):
        o0 = crn_outs[k]
        o1 = crn_outs[k + 1]
        b0_req, b1_req, ms_req, _ = crn_reqs[k]
        pair_p0 = _score_for(o0.winner, 0) + _score_for(o1.winner, 0)
        crn_p0_pts += pair_p0
        crn_pair_p0.append(0.5 * pair_p0)
        crn_probe_meta.append((
            b0_req, b1_req, ms_req, int(o0.winner), int(o1.winner),
            bool(o0.fast_otk or o1.fast_otk), bool(o0.infinite_loop or o1.infinite_loop),
        ))
        crn_draws += int(o0.winner == -1) + int(o1.winner == -1)
        crn_otks += int(o0.fast_otk) + int(o1.fast_otk)
        crn_turns += o0.turns + o1.turns
        crn_loops += int(o0.infinite_loop) + int(o1.infinite_loop)
    crn_games = 2 * crn_pairs
    first_player_wr = crn_p0_pts / max(1, crn_games)
    draw_rate = crn_draws / max(1, crn_games)
    fast_otk_rate = crn_otks / max(1, crn_games)
    avg_turns = crn_turns / max(1, crn_games)

    loops = int(evo["infinite_loops"] + rt["extra_loops"] + crn_loops)
    p0_dev = abs(first_player_wr - 0.5)
    threat_pen = 0.25 if rt["status"] == "UNCOUNTERED_THREAT" else 0.0
    eff_exploit = (
        max(0.0, rt["br_ci_low"] - 0.5) if rt["holdout_games"] > 0 else rt["residual_exploitability"]
    )
    loss = (
        1.5 * p0_dev
        + 2.0 * eff_exploit
        + threat_pen
        + 0.4 * (1.0 - rt["final_entropy"])
        + 0.8 * fast_otk_rate
    )
    return {
        "first_player_wr": first_player_wr,
        "draw_rate": draw_rate,
        "avg_turns": avg_turns,
        "fast_otk_rate": fast_otk_rate,
        "infinite_loops": loops,
        "matrix_games": crn_games,
        "skill_wr": 1.0,  # N/A for external black-box combat sim unless explicit random bot is supplied
        "norm_entropy": rt["final_entropy"],
        "map_elites_coverage": evo["coverage"],
        "map_elites_qd": evo["qd_score"],
        "initial_exploitability": rt["initial_exploitability"],
        "residual_exploitability": rt["residual_exploitability"],
        "exploitability": rt["residual_exploitability"],
        "br_holdout_wr": rt["br_holdout_wr"],
        "br_ci_low": rt["br_ci_low"],
        "red_team_holdout_games": rt["holdout_games"],
        "red_team_iters": 0,
        "red_team_status": rt["status"],
        "max_abs_card_delta": 0.0,
        "witness": rt["witness"],
        "loss": loss,
        "_meta_builds": rt["final_meta_builds"],
        "_meta_weights": rt["final_meta_weights"],
        "_archive_builds": evo["archive_builds"],
        "_last_champ": rt["last_champ_build"],
        "_crn_pair_p0": crn_pair_p0,
        "_crn_probe_meta": crn_probe_meta,
    }


def run_external_patch_gate(
    baseline_adapter: ExternalGameAdapter,
    patched_adapter: ExternalGameAdapter,
    cfg: BridgeConfig = BridgeConfig(),
    thresholds: GateThresholds = GateThresholds(),
    patch_label: str = "external_patch",
    cached_base: Optional[Dict[str, Any]] = None,
    cached_pat: Optional[Dict[str, Any]] = None,
    ablation: GateAblationConfig = GateAblationConfig(),
) -> Dict[str, Any]:
    """CRN Baseline vs Patched regression gate for any external game simulator.

    Pass `cached_base` / `cached_pat` (raw dicts returned by `evaluate_external_snapshot`)
    to reuse already-computed snapshots non-destructively across multi-candidate tuning
    or paired gate-component ablations.
    """
    t0 = time.perf_counter()
    base = dict(cached_base) if cached_base is not None else evaluate_external_snapshot(baseline_adapter, cfg, cfg.seed)
    pat = dict(cached_pat) if cached_pat is not None else evaluate_external_snapshot(patched_adapter, cfg, cfg.seed)
    elapsed_s = time.perf_counter() - t0

    gate_passed = True
    # v6.0.0: split the aggregate verdict into two scopes so a same-rule control
    # snapshot can fail the absolute health gate without implying a baseline-relative
    # regression. `gate_passed` stays the backward-compatible conjunction.
    absolute_health_gate_passed = True
    relative_regression_gate_passed = True
    reasons: List[str] = []
    gate_reasons_scope: List[Dict[str, str]] = []

    def _fail_gate(scope: str, reason: str) -> None:
        nonlocal gate_passed, absolute_health_gate_passed, relative_regression_gate_passed
        gate_passed = False
        if scope == "absolute":
            absolute_health_gate_passed = False
        else:
            relative_regression_gate_passed = False
        reasons.append(reason)
        gate_reasons_scope.append({"scope": scope, "reason": reason})

    gate_scope = (
        "absolute = same-version meta-health limits (infinite loops, absolute seat-skew red-line, "
        "fast-OTK absolute threshold with a >3pp baseline-worsening guard, "
        "UNCOUNTERED_THREAT, meta entropy collapse); "
        "relative = baseline-relative degradation (seat-skew worsening, residual exploitability "
        "increase, cross-version Meta Break)."
    )

    if pat["infinite_loops"] > 0:
        _fail_gate("absolute", f"Infinite loop detected in patched simulator ({pat['infinite_loops']})")

    base_pair_p0 = base.pop("_crn_pair_p0", [])
    pat_pair_p0 = pat.pop("_crn_pair_p0", [])
    base_probe_meta = base.pop("_crn_probe_meta", [])
    pat_probe_meta = pat.pop("_crn_probe_meta", [])
    base_p0_dev = abs(base["first_player_wr"] - 0.5)
    pat_p0_dev = abs(pat["first_player_wr"] - 0.5)
    n_mat = max(1, int(pat.get("matrix_games", 120)))
    if len(base_pair_p0) == len(pat_pair_p0) and len(pat_pair_p0) > 1:
        m_pairs = len(pat_pair_p0)
        diffs = [p - b for p, b in zip(pat_pair_p0, base_pair_p0)]
        mean_d = sum(diffs) / m_pairs
        var_d = sum((d - mean_d) ** 2 for d in diffs) / (m_pairs - 1)
        paired_se = math.sqrt(var_d / m_pairs)
        p0_noise_guard = max(0.015, 1.96 * paired_se)
    else:
        p0_noise_guard = max(0.015, 1.5 * math.sqrt(0.25 / n_mat))
    if pat_p0_dev > thresholds.abs_max_first_player_dev and pat_p0_dev > base_p0_dev + p0_noise_guard:
        _fail_gate("absolute", "First-player deviation worsened past absolute red-line")
    elif pat_p0_dev > thresholds.max_first_player_dev and pat_p0_dev > base_p0_dev + p0_noise_guard:
        _fail_gate("relative", "First-player deviation regressed above threshold")

    if pat["fast_otk_rate"] > thresholds.max_otk_rate and pat["fast_otk_rate"] > base["fast_otk_rate"] + 0.03:
        _fail_gate("absolute", "Fast OTK rate exceeded absolute threshold and worsened over baseline by >3pp")

    if pat["red_team_status"] == "UNCOUNTERED_THREAT" and pat["br_ci_low"] > cfg.exploit_ci_threshold:
        _fail_gate("absolute", "Red-Team detected UNCOUNTERED_THREAT after PSRO expansion")
    elif (
        pat["br_ci_low"] > cfg.exploit_ci_threshold
        and pat["exploitability"] > thresholds.max_exploitability
        and pat["exploitability"] > base["exploitability"] + thresholds.max_exploit_increase
    ):
        _fail_gate("relative", "Red-Team residual Hold-out exploitability regressed significantly")

    if base["norm_entropy"] - pat["norm_entropy"] > thresholds.min_entropy_drop and pat["norm_entropy"] < 0.35:
        _fail_gate(
            "absolute",
            f"Meta diversity collapsed significantly ({base['norm_entropy']:.3f} -> {pat['norm_entropy']:.3f})",
        )

    # v3.2.1: Cross-Version Meta Break (Patched champions vs Baseline Nash Meta pool, 2-stage Hold-out)
    base_meta_builds = base.pop("_meta_builds", [])
    base_meta_weights = base.pop("_meta_weights", [])
    base.pop("_archive_builds", None)
    base.pop("_last_champ", None)
    pat_meta_builds = pat.pop("_meta_builds", [])
    pat.pop("_meta_weights", None)
    pat_archive_builds = pat.pop("_archive_builds", [])
    pat_last_champ = pat.pop("_last_champ", None)

    cv_info: Dict[str, Any] = {
        "br_wr": 0.5, "base_wr": 0.5, "causal_delta": 0.0, "diff_z": 0.0,
        "ci_low": 0.0, "exploit": 0.0, "games": 0, "deck": [], "witness": {},
        "top_up_triggered": False, "top_up_initial_pairs": 0,
        "top_up_added_pairs": 0, "top_up_final_pairs": 0,
        "initial_br_wr": 0.5, "initial_base_wr": 0.5, "initial_causal_delta": 0.0,
        "initial_diff_z": 0.0, "initial_ci_low": 0.0, "initial_exploit": 0.0, "initial_games": 0,
    }
    if ablation.enable_cross_version and base_meta_builds and pat_meta_builds:
        base_meta_keys = [baseline_adapter.build_key(b) for b in base_meta_builds]

        def _non_mirror_pool(cand: Any) -> Tuple[List[Any], List[float]]:
            if not ablation.enable_non_mirror:
                return list(base_meta_builds), [float(w) for w in base_meta_weights]
            ck = patched_adapter.build_key(cand)
            opps: List[Any] = []
            wts: List[float] = []
            for b, bk, w in zip(base_meta_builds, base_meta_keys, base_meta_weights):
                if bk != ck:
                    opps.append(b)
                    wts.append(float(w))
            if opps and sum(wts) > 1e-12:
                return opps, wts
            return list(base_meta_builds), [float(w) for w in base_meta_weights]

        def _eval_crn_counterfactual(
            cand: Any,
            n_pairs: int,
            rng_local: random.Random,
            record_twin: bool = False,
            prior_state: Optional[Dict[str, Any]] = None,
        ) -> Tuple[float, float, float, float, float, Dict[str, Any], Dict[str, Any]]:
            """Evaluate (or extend, when prior_state is given) paired CRN Hold-out for one candidate.

            v5.1.0 (Direction E): returns the per-pair state as a 7th value so a second,
            independently seeded batch can be pooled with the initial batch for the
            Sequential Power-Aware Top-up. With prior_state, the new batch is appended to the
            prior per-pair arrays and all statistics/witness selection are recomputed over the
            pooled pairs (prior pairs keep their original order and seeds).
            """
            opps, wts = _non_mirror_pool(cand)
            reqs: List[Tuple[Any, Any, int, bool]] = []
            new_pair_meta: List[Tuple[int, int, Any]] = []
            for _ in range(n_pairs):
                opp = rng_local.choices(opps, weights=wts, k=1)[0]
                s0 = rng_local.getrandbits(63)
                s1 = rng_local.getrandbits(63)
                reqs.append((cand, opp, s0, False))
                reqs.append((opp, cand, s1, False))
                new_pair_meta.append((s0, s1, opp))
            pat_outs = patched_adapter.simulate_batch(reqs)
            base_outs = baseline_adapter.simulate_batch(reqs)
            new_pair_pat: List[float] = []
            new_pair_base: List[float] = []
            new_pair_diff: List[float] = []
            for k in range(0, len(reqs), 2):
                po0, po1 = pat_outs[k], pat_outs[k + 1]
                bo0, bo1 = base_outs[k], base_outs[k + 1]
                pw = 0.5 * (_score_for(po0.winner, 0) + _score_for(po1.winner, 1))
                bw = 0.5 * (_score_for(bo0.winner, 0) + _score_for(bo1.winner, 1))
                new_pair_pat.append(pw)
                new_pair_base.append(bw)
                new_pair_diff.append(pw - bw)
            if prior_state is not None:
                pair_pat: List[float] = list(prior_state["pair_pat"]) + new_pair_pat
                pair_base: List[float] = list(prior_state["pair_base"]) + new_pair_base
                pair_diff: List[float] = list(prior_state["pair_diff"]) + new_pair_diff
                pair_meta: List[Tuple[int, int, Any]] = list(prior_state["pair_meta"]) + new_pair_meta
                pat_outs_all: List[Any] = list(prior_state["pat_outs"]) + list(pat_outs)
                base_outs_all: List[Any] = list(prior_state["base_outs"]) + list(base_outs)
            else:
                pair_pat, pair_base, pair_diff = new_pair_pat, new_pair_base, new_pair_diff
                pair_meta = new_pair_meta
                pat_outs_all, base_outs_all = list(pat_outs), list(base_outs)
            n_total = len(pair_pat)
            mean_pat, ci_lo, mean_diff, diff_z = summarize_paired_crn(pair_pat, pair_diff)
            mean_base = float(np.mean(pair_base)) if n_total > 0 else 0.5

            twin_witness: Dict[str, Any] = {}
            if record_twin and pair_meta:
                sel_seed, sel_br_first, sel_opp = pair_meta[0][0], True, pair_meta[0][2]
                found_flip = False
                found_win = False
                best_turn_gain = -9999
                for idx_p, (s0, s1, opp) in enumerate(pair_meta):
                    if found_flip:
                        break
                    for g_seed, br_first, po, bo in (
                        (s0, True, pat_outs_all[2 * idx_p], base_outs_all[2 * idx_p]),
                        (s1, False, pat_outs_all[2 * idx_p + 1], base_outs_all[2 * idx_p + 1]),
                    ):
                        br_seat = 0 if br_first else 1
                        if po.winner == br_seat and bo.winner != br_seat:
                            sel_seed, sel_br_first, sel_opp = g_seed, br_first, opp
                            found_flip = True
                            break
                        if po.winner == br_seat:
                            gain = int(bo.turns) - int(po.turns)
                            if (not found_win) or gain > best_turn_gain:
                                found_win = True
                                best_turn_gain = gain
                                sel_seed, sel_br_first, sel_opp = g_seed, br_first, opp
                if sel_br_first:
                    b_rep = baseline_adapter.simulate_match(cand, sel_opp, sel_seed, record_replay=True)
                    p_rep = patched_adapter.simulate_match(cand, sel_opp, sel_seed, record_replay=True)
                else:
                    b_rep = baseline_adapter.simulate_match(sel_opp, cand, sel_seed, record_replay=True)
                    p_rep = patched_adapter.simulate_match(sel_opp, cand, sel_seed, record_replay=True)
                br_seat = 0 if sel_br_first else 1
                twin_witness = {
                    "seed": sel_seed,
                    "seed_str": str(sel_seed),
                    "br_first": sel_br_first,
                    "causal_flip": bool(p_rep.winner == br_seat and b_rep.winner != br_seat),
                    "br_deck": patched_adapter.format_build(cand),
                    "meta_deck": baseline_adapter.format_build(sel_opp),
                    "base_winner": int(b_rep.winner),
                    "base_turns": int(b_rep.turns),
                    "base_replay_log": list(b_rep.replay_log),
                    "patched_winner": int(p_rep.winner),
                    "patched_turns": int(p_rep.turns),
                    "patched_replay_log": list(p_rep.replay_log),
                }
            cv_state = {
                "pair_pat": pair_pat,
                "pair_base": pair_base,
                "pair_diff": pair_diff,
                "pair_meta": pair_meta,
                "pat_outs": pat_outs_all,
                "base_outs": base_outs_all,
            }
            return mean_pat, ci_lo, mean_base, mean_diff, diff_z, twin_witness, cv_state

        # Screen Meta builds + optional MAP-Elites diverse niche archive + Red-Team champion in Stage 2a
        # (Stage 2b evaluates ONLY the single selected champion on a fresh 24-pair Hold-out seed -> zero Max-of-K bias)
        cands: List[Any] = []
        k_set = set()
        raw_cands = list(pat_meta_builds) + ([pat_last_champ] if pat_last_champ is not None else [])
        if ablation.screen_map_elites_archive:
            raw_cands += list(pat_archive_builds)
        for b in raw_cands:
            bk = patched_adapter.build_key(b)
            if bk not in k_set:
                k_set.add(bk)
                cands.append(b)
        rng_cv = random.Random(_derive_seed(cfg.seed, "cross_version_meta_break"))

        # Low-cost Cross-Version Diversity Needle Scout (2 quick CRN pairs per fresh diverse build):
        # Boosts recall on low-base-rate zero-gradient multi-piece combos with ZERO Max-of-K FPR inflation
        # because Stage 2b still evaluates ONLY the single selected champion on a fresh 24-pair Hold-out.
        scout_max_diff = 0.0
        n_scout = max(0, int(getattr(cfg, "cv_scout_builds", 0))) if ablation.screen_map_elites_archive else 0
        if n_scout > 0:
            scout_builds: List[Any] = []
            tries = 0
            while len(scout_builds) < n_scout and tries < n_scout * 4:
                tries += 1
                sb = patched_adapter.sample_build(rng_cv)
                sbk = patched_adapter.build_key(sb)
                if sbk not in k_set:
                    k_set.add(sbk)
                    scout_builds.append(sb)
            if scout_builds:
                scout_pairs = 2
                sc_reqs: List[Tuple[Any, Any, int, bool]] = []
                for sb in scout_builds:
                    opps_s, wts_s = _non_mirror_pool(sb)
                    for _ in range(scout_pairs):
                        opp_s = rng_cv.choices(opps_s, weights=wts_s, k=1)[0]
                        s0 = rng_cv.getrandbits(63)
                        s1 = rng_cv.getrandbits(63)
                        sc_reqs.append((sb, opp_s, s0, False))
                        sc_reqs.append((opp_s, sb, s1, False))
                sc_pat_outs = patched_adapter.simulate_batch(sc_reqs)
                sc_base_outs = baseline_adapter.simulate_batch(sc_reqs)
                sc_stride = 2 * scout_pairs
                promoted: List[Tuple[float, Any]] = []
                for idx_s, sb in enumerate(scout_builds):
                    off = idx_s * sc_stride
                    p_sum = 0.0
                    d_sum = 0.0
                    for k in range(off, off + sc_stride, 2):
                        pw = 0.5 * (_score_for(sc_pat_outs[k].winner, 0) + _score_for(sc_pat_outs[k + 1].winner, 1))
                        bw = 0.5 * (_score_for(sc_base_outs[k].winner, 0) + _score_for(sc_base_outs[k + 1].winner, 1))
                        p_sum += pw
                        d_sum += (pw - bw)
                    swr = p_sum / scout_pairs
                    sdiff = d_sum / scout_pairs
                    if sdiff > scout_max_diff:
                        scout_max_diff = sdiff
                    if swr >= 0.625 and sdiff >= 0.25:
                        promoted.append((min(swr - 0.5, sdiff), sb))
                promoted.sort(key=lambda x: x[0], reverse=True)
                for _sc, sb in promoted[:6]:
                    cands.append(sb)

        best_cand = cands[0]
        best_sel_score = -2.0
        best_sel_wr = -1.0
        best_sel_diff = -2.0
        # Scale Stage 2a CRN selection pairs & Stage 2b Hold-out pairs with budget so higher tiers are monotonically sharper
        sel_pairs = 10 if cfg.pop_size >= 24 else 6
        # Stratified shared-CRN opponent schedule across all candidates (eliminates cross-candidate draw lottery noise)
        shared_u = [((k + 0.5) / sel_pairs) for k in range(sel_pairs)]
        shared_seeds = [(rng_cv.getrandbits(63), rng_cv.getrandbits(63)) for _ in range(sel_pairs)]

        def _pick_by_u(opps: Sequence[Any], wts: Sequence[float], u: float) -> Any:
            tot = sum(wts)
            if tot <= 0.0:
                return opps[0]
            acc = 0.0
            target_w = u * tot
            for op, w in zip(opps, wts):
                acc += w
                if acc >= target_w:
                    return op
            return opps[-1]

        sel_reqs: List[Tuple[Any, Any, int, bool]] = []
        for cand in cands:
            opps, wts = _non_mirror_pool(cand)
            for idx_p in range(sel_pairs):
                opp = _pick_by_u(opps, wts, shared_u[idx_p])
                s0, s1 = shared_seeds[idx_p]
                sel_reqs.append((cand, opp, s0, False))
                sel_reqs.append((opp, cand, s1, False))
        sel_pat_outs = patched_adapter.simulate_batch(sel_reqs)
        sel_base_outs = baseline_adapter.simulate_batch(sel_reqs)
        sel_stride = 2 * sel_pairs
        for idx_c, cand in enumerate(cands):
            base_c = idx_c * sel_stride
            pair_pat_c: List[float] = []
            pair_diff_c: List[float] = []
            for k in range(base_c, base_c + sel_stride, 2):
                po0, po1 = sel_pat_outs[k], sel_pat_outs[k + 1]
                bo0, bo1 = sel_base_outs[k], sel_base_outs[k + 1]
                pw = 0.5 * (_score_for(po0.winner, 0) + _score_for(po1.winner, 1))
                bw = 0.5 * (_score_for(bo0.winner, 0) + _score_for(bo1.winner, 1))
                pair_pat_c.append(pw)
                pair_diff_c.append(pw - bw)
            sel_wr = float(np.mean(pair_pat_c))
            sel_diff = float(np.mean(pair_diff_c))
            # Conjunction objective matching Stage 2b gate vs legacy diff-only ablation
            sel_score = min(sel_wr - 0.5, sel_diff) if ablation.use_conjunction_stage2a else sel_diff
            if (
                sel_score > best_sel_score + 1e-9
                or (abs(sel_score - best_sel_score) <= 1e-9 and sel_wr > best_sel_wr + 1e-9)
                or (abs(sel_score - best_sel_score) <= 1e-9 and abs(sel_wr - best_sel_wr) <= 1e-9 and sel_diff > best_sel_diff)
            ):
                best_sel_score = sel_score
                best_sel_wr = sel_wr
                best_sel_diff = sel_diff
                best_cand = cand
        ho_pairs = 32 if cfg.pop_size >= 28 else 24
        rng_cv_ho = random.Random(_derive_seed(cfg.seed, "cross_version_holdout"))
        ho_wr, cv_ci_lo, ho_base_wr, ho_diff, ho_diff_z, twin_wit, cv_state = _eval_crn_counterfactual(
            best_cand, ho_pairs, rng_cv_ho, record_twin=True
        )
        ho_games = ho_pairs * 2
        cv_exploit = max(0.0, ho_wr - 0.5)
        cv_topup_target = min(
            MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS,
            max(ho_pairs, int(thresholds.cross_version_topup_target_pairs)),
        )
        initial_cv = {
            "initial_br_wr": ho_wr,
            "initial_base_wr": ho_base_wr,
            "initial_causal_delta": ho_diff,
            "initial_diff_z": ho_diff_z,
            "initial_ci_low": cv_ci_lo,
            "initial_exploit": cv_exploit,
            "initial_games": ho_games,
        }
        # v5.1.0 (Direction E): Sequential Power-Aware Top-up.
        # A 24-pair hold-out has paired SE ~7.5% on high-variance engines, so ci_low > 0.54
        # is under-powered for borderline-to-moderate breaks. When the causal/exploitability
        # conditions already hold but the CI lower bound lands in the ambiguous band
        # [floor, threshold], extend ONLY this single champion with an independently derived
        # seed batch up to target pairs and re-gate on the pooled data (thresholds unchanged).
        top_up_triggered = False
        top_up_added_pairs = 0
        if cross_version_topup_eligible(cv_exploit, ho_diff, ho_diff_z, cv_ci_lo, ho_pairs, thresholds):
            top_up_triggered = True
            top_up_added_pairs = cv_topup_target - ho_pairs
            rng_cv_topup = random.Random(_derive_seed(cfg.seed, "cross_version_topup"))
            ho_wr, cv_ci_lo, ho_base_wr, ho_diff, ho_diff_z, twin_wit, cv_state = _eval_crn_counterfactual(
                best_cand, top_up_added_pairs, rng_cv_topup, record_twin=True, prior_state=cv_state
            )
            ho_games = (ho_pairs + top_up_added_pairs) * 2
            cv_exploit = max(0.0, ho_wr - 0.5)
        cv_final_pairs = ho_pairs + top_up_added_pairs
        cv_info = {
            "br_wr": ho_wr,
            "base_wr": ho_base_wr,
            "causal_delta": ho_diff,
            "diff_z": ho_diff_z,
            "ci_low": cv_ci_lo,
            "exploit": cv_exploit,
            "games": ho_games,
            "top_up_triggered": top_up_triggered,
            "top_up_initial_pairs": ho_pairs,
            "top_up_added_pairs": top_up_added_pairs,
            "top_up_final_pairs": cv_final_pairs,
            **initial_cv,
            "scout_max_causal_delta": round(float(scout_max_diff), 4),
            "deck": patched_adapter.format_build(best_cand),
            "witness": twin_wit,
        }
        if cross_version_break_detected(cv_ci_lo, cv_exploit, ho_diff, ho_diff_z, thresholds):
            topup_note = (
                f", hold-out pairs {ho_pairs}->{cv_final_pairs} (power-aware top-up; initial CI low "
                f"{initial_cv['initial_ci_low']*100:.1f}%)"
                if top_up_triggered else ""
            )
            _fail_gate(
                "relative",
                f"Cross-Version Meta Break detected: patched build dominates baseline meta "
                f"({ho_wr*100:.1f}% WR vs {ho_base_wr*100:.1f}% base, +{ho_diff*100:.1f}% causal, z={ho_diff_z:.2f}, "
                f"95% CI low {cv_ci_lo*100:.1f}%, exploit +{cv_exploit*100:.1f}%{topup_note})",
            )

    # Guarantee 100% deterministic replayability for every Gate FAIL (including seat-skew, OTK, loop, or entropy failures)
    failure_witness: Dict[str, Any] = {}
    if not gate_passed:
        cv_wit = cv_info.get("witness") or {}
        rt_wit = pat.get("witness") or {}
        if cv_wit.get("patched_replay_log") and (
            cv_wit.get("causal_flip") or any("Cross-Version" in r for r in reasons)
        ):
            failure_witness = {
                "source": "cross_version_twin",
                "seed": cv_wit.get("seed", 0),
                "seed_str": str(cv_wit.get("seed_str", cv_wit.get("seed", 0))),
                "causal_flip": bool(cv_wit.get("causal_flip", False)),
                "p0_build": cv_wit.get("br_deck") if cv_wit.get("br_first", True) else cv_wit.get("meta_deck"),
                "p1_build": cv_wit.get("meta_deck") if cv_wit.get("br_first", True) else cv_wit.get("br_deck"),
                "base_winner": cv_wit.get("base_winner", -1),
                "base_turns": cv_wit.get("base_turns", 0),
                "patched_winner": cv_wit.get("patched_winner", -1),
                "patched_turns": cv_wit.get("patched_turns", 0),
                "replay_log": list(cv_wit.get("patched_replay_log") or []),
                "base_replay_log": list(cv_wit.get("base_replay_log") or []),
            }
        elif rt_wit.get("replay_log") and any("Red-Team" in r for r in reasons):
            failure_witness = {
                "source": "red_team_psro",
                "seed": rt_wit.get("seed", 0),
                "seed_str": str(rt_wit.get("seed_str", rt_wit.get("seed", 0))),
                "causal_flip": False,
                "p0_build": rt_wit.get("br_deck") if rt_wit.get("br_first", True) else rt_wit.get("meta_deck"),
                "p1_build": rt_wit.get("meta_deck") if rt_wit.get("br_first", True) else rt_wit.get("br_deck"),
                "patched_winner": 0 if rt_wit.get("br_first", True) else 1,
                "patched_turns": rt_wit.get("turns", 0),
                "replay_log": list(rt_wit.get("replay_log") or []),
            }
        elif pat_probe_meta:
            # Select the most informative CRN probe match (loop > OTK > P0 causal flip > first pair)
            pick = pat_probe_meta[0]
            for idx_m, pm in enumerate(pat_probe_meta):
                bm = base_probe_meta[idx_m] if idx_m < len(base_probe_meta) else None
                if pm[6]:  # infinite loop
                    pick = pm
                    break
                if pm[5] and (bm is None or not bm[5]):  # new fast OTK
                    pick = pm
                    break
                if bm is not None and pm[3] == 0 and bm[3] != 0:  # P0 seat flip
                    pick = pm
                    break
            b0_w, b1_w, ms_w = pick[0], pick[1], int(pick[2])
            b_out = baseline_adapter.simulate_match(b0_w, b1_w, ms_w, record_replay=True)
            p_out = patched_adapter.simulate_match(b0_w, b1_w, ms_w, record_replay=True)
            failure_witness = {
                "source": "crn_probe_twin",
                "seed": ms_w,
                "seed_str": str(ms_w),
                "causal_flip": bool(p_out.winner != b_out.winner),
                "p0_build": patched_adapter.format_build(b0_w),
                "p1_build": patched_adapter.format_build(b1_w),
                "base_winner": int(b_out.winner),
                "base_turns": int(b_out.turns),
                "patched_winner": int(p_out.winner),
                "patched_turns": int(p_out.turns),
                "replay_log": list(p_out.replay_log) or [f"RESULT: winner={p_out.winner} in {p_out.turns}T"],
                "base_replay_log": list(b_out.replay_log) or [f"RESULT: winner={b_out.winner} in {b_out.turns}T"],
            }
        elif cv_wit.get("patched_replay_log"):
            failure_witness = {
                "source": "cross_version_twin",
                "seed": cv_wit.get("seed", 0),
                "seed_str": str(cv_wit.get("seed_str", cv_wit.get("seed", 0))),
                "causal_flip": bool(cv_wit.get("causal_flip", False)),
                "replay_log": list(cv_wit.get("patched_replay_log") or []),
            }

    elapsed_s = time.perf_counter() - t0
    return {
        "mode": "patch_verify",
        "bridge_version": BRIDGE_VERSION,
        "verideck_version": BRIDGE_VERSION,
        "rules_file": baseline_adapter.name,
        "patch_file": patch_label,
        "seed": cfg.seed,
        "seed_str": str(cfg.seed),
        "elapsed_s": round(elapsed_s, 3),
        "search_budget": {
            "budget_tier": getattr(cfg, "budget_tier", "custom"),
            "pop_size": cfg.pop_size,
            "generations": cfg.generations,
            "psro_rounds": cfg.psro_rounds,
            "red_pop_size": cfg.red_pop_size,
            "red_generations": cfg.red_generations,
            "holdout_games": cfg.holdout_pairs * 2,
            "crn_seat_pairs": cfg.crn_seat_pairs,
            "cv_scout_builds": getattr(cfg, "cv_scout_builds", 0),
            "cross_version_games": int(cv_info.get("games", 0)),
            "exploitability_semantics": "empirical_finite_budget_br_lower_bound",
            "note": "Empirical exploitability is a finite-budget Best-Response lower bound; 0% does not prove zero theoretical exploitability.",
        },
        "gate_passed": gate_passed,
        "absolute_health_gate_passed": absolute_health_gate_passed,
        "relative_regression_gate_passed": relative_regression_gate_passed,
        "gate_scope": gate_scope,
        "gate_reasons_scope": gate_reasons_scope,
        "gate_reasons": reasons,
        "thresholds": thresholds_to_dict(thresholds),
        "failure_witness": failure_witness,
        "base_loss": base["loss"],
        "patched_loss": pat["loss"],
        "loss_delta": pat["loss"] - base["loss"],
        "cross_version": cv_info,
        "baseline": base,
        "patched": pat,
        "modified_cards": [],
    }


def evaluate_escalation_triggers(
    stage1_report: Dict[str, Any],
    thresholds: GateThresholds = GateThresholds(),
) -> List[str]:
    """Pure telemetry uncertainty triggers deciding whether a Stage-1 PASS escalates to Stage 2."""
    triggers: List[str] = []
    base = stage1_report.get("baseline") or {}
    pat = stage1_report.get("patched") or {}
    cv = stage1_report.get("cross_version") or {}

    if int(cv.get("games", 0)) > 0:
        if (
            float(cv.get("causal_delta", 0.0)) >= 0.045
            or float(cv.get("diff_z", 0.0)) >= 1.35
            or float(cv.get("br_wr", 0.5)) >= 0.58
            or float(cv.get("scout_max_causal_delta", 0.0)) >= 0.35
        ):
            triggers.append(
                f"borderline_cross_version(wr={float(cv.get('br_wr', 0.5))*100:.1f}%,"
                f"diff={float(cv.get('causal_delta', 0.0))*100:+.1f}%,z={float(cv.get('diff_z', 0.0)):.2f},"
                f"scout={float(cv.get('scout_max_causal_delta', 0.0))*100:+.1f}%)"
            )
    if (
        float(pat.get("exploitability", 0.0)) >= 0.055
        or float(pat.get("br_holdout_wr", 0.5)) >= 0.57
        or str(pat.get("red_team_status", "ROBUST_META")) != "ROBUST_META"
    ):
        triggers.append(
            f"borderline_exploit(exp={float(pat.get('exploitability', 0.0))*100:.1f}%,"
            f"status={pat.get('red_team_status', 'N/A')})"
        )
    ent_drop = float(base.get("norm_entropy", 0.0)) - float(pat.get("norm_entropy", 0.0))
    if ent_drop >= 0.14 or (float(pat.get("norm_entropy", 1.0)) < 0.45 and ent_drop >= 0.08):
        triggers.append(f"entropy_drift(drop={ent_drop:.3f})")
    p0_dev = abs(float(pat.get("first_player_wr", 0.5)) - 0.5)
    p0_shift = abs(float(pat.get("first_player_wr", 0.5)) - float(base.get("first_player_wr", 0.5)))
    if p0_dev >= thresholds.max_first_player_dev * 0.90 and p0_shift >= 0.045:
        triggers.append(f"seat_drift(p0={float(pat.get('first_player_wr', 0.5))*100:.1f}%,shift={p0_shift*100:.1f}%)")
    if float(stage1_report.get("loss_delta", 0.0)) >= 0.055:
        triggers.append(f"loss_drift(delta={float(stage1_report.get('loss_delta', 0.0)):+.4f})")
    if (
        float(pat.get("fast_otk_rate", 0.0)) >= thresholds.max_otk_rate * 0.70
        and float(pat.get("fast_otk_rate", 0.0)) > float(base.get("fast_otk_rate", 0.0)) + 0.04
    ):
        triggers.append(f"otk_drift(otk={float(pat.get('fast_otk_rate', 0.0))*100:.1f}%)")
    return triggers


def run_external_adaptive_gate(
    baseline_adapter: ExternalGameAdapter,
    patched_adapter: ExternalGameAdapter,
    seed: int = 35001,
    *,
    stage1_tier: str = "fast_ci",
    stage2_tier: str = "thorough",
    thresholds: GateThresholds = GateThresholds(),
    patch_label: str = "external_patch",
    cached_stage1_base: Optional[Dict[str, Any]] = None,
    cached_stage2_base: Optional[Dict[str, Any]] = None,
    ablation: GateAblationConfig = GateAblationConfig(),
) -> Dict[str, Any]:
    """Two-Stage Adaptive CI Gate: fast_ci first, escalating to thorough ONLY on borderline/ambiguous PASS."""
    t_total = time.perf_counter()
    cfg1 = make_budget_config(stage1_tier, seed=seed)
    rep1 = run_external_patch_gate(
        baseline_adapter,
        patched_adapter,
        cfg=cfg1,
        thresholds=thresholds,
        patch_label=patch_label,
        cached_base=cached_stage1_base,
        ablation=ablation,
    )
    t1_elapsed = round(time.perf_counter() - t_total, 3)

    if not rep1["gate_passed"]:
        rep1["escalation"] = {
            "enabled": True,
            "escalated": False,
            "stage1_tier": stage1_tier,
            "stage2_tier": None,
            "triggers": [],
            "stage1_elapsed_s": t1_elapsed,
            "stage2_elapsed_s": 0.0,
            "total_elapsed_s": t1_elapsed,
            "decision": "stage1_fast_fail",
        }
        return rep1

    triggers = evaluate_escalation_triggers(rep1, thresholds=thresholds)
    if not triggers:
        rep1["escalation"] = {
            "enabled": True,
            "escalated": False,
            "stage1_tier": stage1_tier,
            "stage2_tier": None,
            "triggers": [],
            "stage1_elapsed_s": t1_elapsed,
            "stage2_elapsed_s": 0.0,
            "total_elapsed_s": t1_elapsed,
            "decision": "stage1_clean_pass",
        }
        return rep1

    t2_start = time.perf_counter()
    stage2_seed = seed if cached_stage2_base is not None else _derive_seed(seed, f"escalate_{stage2_tier}")
    cfg2 = make_budget_config(stage2_tier, seed=stage2_seed)
    rep2 = run_external_patch_gate(
        baseline_adapter,
        patched_adapter,
        cfg=cfg2,
        thresholds=thresholds,
        patch_label=patch_label,
        cached_base=cached_stage2_base,
        ablation=ablation,
    )
    t2_elapsed = round(time.perf_counter() - t2_start, 3)
    tot_elapsed = round(time.perf_counter() - t_total, 3)
    rep2["elapsed_s"] = tot_elapsed
    rep2["escalation"] = {
        "enabled": True,
        "escalated": True,
        "stage1_tier": stage1_tier,
        "stage2_tier": stage2_tier,
        "triggers": triggers,
        "stage1_elapsed_s": t1_elapsed,
        "stage2_elapsed_s": t2_elapsed,
        "total_elapsed_s": tot_elapsed,
        "decision": "stage2_escalated_fail" if not rep2["gate_passed"] else "stage2_escalated_pass",
    }
    return rep2


def save_gate_report(report: Dict[str, Any], out_path: str) -> None:
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)


class SubprocessSimAdapter(ExternalGameAdapter):
    """Cross-language persistent JSON-Lines stdin/stdout simulator bridge (v6.0.0).

    Lets any external headless combat binary (Unity/C#, Unreal/C++, Rust, Go,
    Java, Node, or standalone Python server) plug into VeriDeck's MAP-Elites +
    Red-Team PSRO + Cross-Version Counterfactual CI Gate with zero Python glue.

    Protocol (newline-delimited JSON on stdin/stdout; diagnostics on stderr):
      -> {"op": "info"}
      <- {"name": "...", "build_size": 4, "allow_duplicates": false, "max_copies": 1,
          "catalog": [{"id": 0, "name": "UnitA", "cost": 2, "role": "dps", "axes": [2.0, 1.0]}, ...]}

      -> {"op": "simulate", "build_p0": [0, 1, 2, 3], "build_p1": [4, 5, 6, 7],
          "seed": 12345, "record_replay": false}
      <- {"winner": 0, "turns": 5, "fast_otk": false, "infinite_loop": false, "replay_log": []}

      -> {"op": "quit"}

    Optional batch RPC (v6.2.0): an adapter that advertises
    ``"capabilities": ["simulate_batch"]`` in its ``info`` reply accepts
    ``{"op":"simulate_batch","matches":[...]}`` and returns ``{"results":[...]}``.
    Adapters without the capability keep using one ``simulate`` RPC per match.
    """

    BATCH_MAX_MATCHES = 64
    MAX_BATCH_RPC_TIMEOUT_SEC = 300.0

    def __init__(
        self,
        cmd: Sequence[str],
        cwd: Optional[str] = None,
        label_override: Optional[str] = None,
        rpc_timeout_sec: float = 30.0,
    ) -> None:
        self._cmd = list(cmd)
        self._cwd = cwd
        self._rpc_timeout_sec = max(0.5, float(rpc_timeout_sec))
        self._proc: Optional[subprocess.Popen[str]] = None
        self._stdout_queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._stderr_lines: Deque[str] = collections.deque(maxlen=64)
        self._stderr_lock = threading.Lock()
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._closed = False
        self._start_process()
        try:
            info = self._rpc({"op": "info"})
            self._raw_info = info
            proto = info.get("protocol_version")
            if proto is not None and str(proto) != SIM_PROTOCOL_VERSION:
                raise RuntimeError(
                    f"Incompatible simulator protocol_version {proto!r}; expected {SIM_PROTOCOL_VERSION!r}"
                )
            self.protocol_version = str(proto or SIM_PROTOCOL_VERSION)
            raw_caps = info.get("capabilities", [])
            if raw_caps is None:
                raw_caps = []
            if not isinstance(raw_caps, list) or any(not isinstance(c, str) for c in raw_caps):
                raise RuntimeError(f"info.capabilities must be a list of strings, got {raw_caps!r}")
            self.capabilities: List[str] = list(dict.fromkeys(raw_caps))
            self.supports_simulate_batch = "simulate_batch" in self.capabilities
            self._name = label_override or str(info.get("name", "SubprocessSim"))
            raw_bs = info.get("build_size", 4)
            if isinstance(raw_bs, bool) or not isinstance(raw_bs, int):
                raise RuntimeError(f"info.build_size must be int, got {raw_bs!r}")
            self.build_size = int(raw_bs)
            self.allow_duplicates = bool(info.get("allow_duplicates", False))
            raw_mc = info.get("max_copies", 2 if self.allow_duplicates else 1)
            if isinstance(raw_mc, bool) or not isinstance(raw_mc, int):
                raise RuntimeError(f"info.max_copies must be int, got {raw_mc!r}")
            self.max_copies = int(raw_mc)
            raw_cat = info.get("catalog")
            if not isinstance(raw_cat, list) or len(raw_cat) < 2:
                raise RuntimeError(f"SubprocessSimAdapter info.catalog must contain >=2 items, got: {info}")
            self.catalog: List[Dict[str, Any]] = []
            self._id_to_item: Dict[int, Dict[str, Any]] = {}
            for idx, item in enumerate(raw_cat):
                if not isinstance(item, dict):
                    raise RuntimeError(f"info.catalog[{idx}] must be an object")
                raw_cid = item.get("id", idx)
                if isinstance(raw_cid, bool) or not isinstance(raw_cid, int):
                    raise RuntimeError(f"info.catalog[{idx}].id must be int, got {raw_cid!r}")
                cid = int(raw_cid)
                if cid in self._id_to_item:
                    raise RuntimeError(f"Duplicate catalog id {cid} in info.catalog")
                cost = float(item.get("cost", 1.0))
                if not math.isfinite(cost):
                    raise RuntimeError(f"Non-finite cost on catalog item {cid}")
                role = str(item.get("role", ""))
                axes = item.get("axes")
                if isinstance(axes, list) and len(axes) >= 2:
                    ax0, ax1 = float(axes[0]), float(axes[1])
                elif "ax0" in item and "ax1" in item:
                    ax0, ax1 = float(item["ax0"]), float(item["ax1"])
                else:
                    ax0 = cost
                    ax1 = 1.0 if role.lower() in ("dps", "assassin", "aggro", "burst") else 0.0
                if not (math.isfinite(ax0) and math.isfinite(ax1)):
                    raise RuntimeError(f"Non-finite behavioral axes on catalog item {cid}")
                entry = {
                    "id": cid,
                    "name": str(item.get("name", f"Unit_{cid}")),
                    "cost": cost,
                    "role": role,
                    "ax0": ax0,
                    "ax1": ax1,
                }
                self.catalog.append(entry)
                self._id_to_item[cid] = entry
            self._all_ids: List[int] = [e["id"] for e in self.catalog]
            max_pool = len(self._all_ids) * (max(1, self.max_copies) if self.allow_duplicates else 1)
            if self.build_size <= 0 or max_pool < self.build_size:
                raise RuntimeError(
                    f"Catalog capacity ({max_pool}) < build_size ({self.build_size}) "
                    f"(catalog={len(self._all_ids)}, allow_duplicates={self.allow_duplicates}, max_copies={self.max_copies})"
                )
        except Exception:
            self.close()
            raise

    def _start_process(self) -> None:
        self._proc = subprocess.Popen(
            self._cmd,
            cwd=self._cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        def _drain_stdout(stream: Any, out_q: "queue.Queue[Optional[str]]") -> None:
            try:
                for line in iter(stream.readline, ""):
                    out_q.put(line)
            except Exception:
                pass
            finally:
                out_q.put(None)

        def _drain_stderr(stream: Any) -> None:
            try:
                for line in iter(stream.readline, ""):
                    stripped = line.rstrip("\r\n")
                    if stripped:
                        with self._stderr_lock:
                            self._stderr_lines.append(stripped)
            except Exception:
                pass

        self._stdout_thread = threading.Thread(
            target=_drain_stdout, args=(self._proc.stdout, self._stdout_queue), daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=_drain_stderr, args=(self._proc.stderr,), daemon=True
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _rpc(self, payload: Dict[str, Any], timeout_sec: Optional[float] = None) -> Dict[str, Any]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("SubprocessSimAdapter process is not running")
        timeout = self._rpc_timeout_sec if timeout_sec is None else max(0.5, float(timeout_sec))
        try:
            self._proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            err_tail = self._read_stderr_tail()
            raise RuntimeError(f"SubprocessSimAdapter I/O error ({exc}); stderr: {err_tail}") from exc
        try:
            line = self._stdout_queue.get(timeout=timeout)
        except queue.Empty as exc:
            err_tail = self._read_stderr_tail()
            self.close()
            raise TimeoutError(
                f"SubprocessSimAdapter RPC timed out after {timeout:.1f}s "
                f"on op={payload.get('op')!r}; stderr: {err_tail}"
            ) from exc
        if not line:
            try:
                rc = self._proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                rc = self._proc.poll()
            err_tail = self._read_stderr_tail()
            if rc in (3221225781, -1073741515):
                dll_hint = (
                    " [Windows 0xC0000135 STATUS_DLL_NOT_FOUND: add MinGW/MSYS2 bin to PATH or rebuild with static runtime]"
                )
            elif rc in (3221225595, -1073741701):
                dll_hint = (
                    " [Windows 0xC000007B STATUS_INVALID_IMAGE_FORMAT: 32/64-bit DLL mismatch on PATH; rebuild with static winpthread]"
                )
            else:
                dll_hint = ""
            raise RuntimeError(
                f"SubprocessSimAdapter child exited unexpectedly (rc={rc}){dll_hint}; stderr: {err_tail}"
            )
        try:
            resp = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"SubprocessSimAdapter invalid JSON reply: {line[:200]!r}") from exc
        if not isinstance(resp, dict):
            raise RuntimeError(f"SubprocessSimAdapter reply must be JSON object, got {type(resp).__name__}")
        if "error" in resp and resp["error"]:
            raise RuntimeError(f"SubprocessSimAdapter remote error: {resp['error']}")
        return resp

    def _read_stderr_tail(self) -> str:
        with self._stderr_lock:
            if not self._stderr_lines:
                return ""
            return " | ".join(list(self._stderr_lines)[-8:])[-500:]

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write('{"op":"quit"}\n')
                proc.stdin.flush()
                proc.stdin.close()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                proc.kill()
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            for th in (self._stdout_thread, self._stderr_thread):
                if th is not None and th.is_alive():
                    th.join(timeout=0.5)

    def __enter__(self) -> "SubprocessSimAdapter":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    @property
    def name(self) -> str:
        return self._name

    def sample_build(self, rng: random.Random) -> Tuple[int, ...]:
        if not self.allow_duplicates:
            return tuple(sorted(rng.sample(self._all_ids, self.build_size)))
        pool = [cid for cid in self._all_ids for _ in range(max(1, self.max_copies))]
        return tuple(sorted(rng.sample(pool, self.build_size)))

    def mutate_build(self, build: Tuple[int, ...], rng: random.Random) -> Tuple[int, ...]:
        squad = list(build)
        counts: Dict[int, int] = {}
        for cid in squad:
            counts[cid] = counts.get(cid, 0) + 1
        max_c = max(1, self.max_copies) if self.allow_duplicates else 1
        avail = [cid for cid in self._all_ids if counts.get(cid, 0) < max_c]
        if avail:
            idx = rng.randrange(len(squad))
            squad[idx] = rng.choice(avail)
        return tuple(sorted(squad))

    def crossover_builds(
        self, parent_a: Tuple[int, ...], parent_b: Tuple[int, ...], rng: random.Random
    ) -> Tuple[int, ...]:
        max_c = max(1, self.max_copies) if self.allow_duplicates else 1
        combined = list(parent_a) + list(parent_b)
        rng.shuffle(combined)
        child: List[int] = []
        counts: Dict[int, int] = {}
        for cid in combined:
            if counts.get(cid, 0) < max_c:
                child.append(cid)
                counts[cid] = counts.get(cid, 0) + 1
                if len(child) >= self.build_size:
                    break
        while len(child) < self.build_size:
            avail = [cid for cid in self._all_ids if counts.get(cid, 0) < max_c]
            if not avail:
                break
            pick = rng.choice(avail)
            child.append(pick)
            counts[pick] = counts.get(pick, 0) + 1
        return tuple(sorted(child))

    def build_key(self, build: Tuple[int, ...]) -> Tuple[int, ...]:
        return build

    def format_build(self, build: Tuple[int, ...]) -> List[str]:
        return [self._id_to_item[cid]["name"] for cid in build]

    def behavior_descriptor(self, build: Tuple[int, ...]) -> Tuple[float, float]:
        n = max(1, len(build))
        ax0 = sum(self._id_to_item[cid]["ax0"] for cid in build) / n
        ax1 = sum(self._id_to_item[cid]["ax1"] for cid in build) / n
        return (ax0, ax1)

    @staticmethod
    def _parse_simulate_response(resp: Dict[str, Any], context: str = "simulate") -> SimOutcome:
        if not isinstance(resp, dict):
            raise RuntimeError(f"Invalid {context} result: expected JSON object, got {type(resp).__name__}")
        if "error" in resp and resp["error"]:
            raise RuntimeError(f"SubprocessSimAdapter remote error ({context}): {resp['error']}")
        raw_w = resp.get("winner", -1)
        raw_t = resp.get("turns", 1)
        if isinstance(raw_w, bool) or not isinstance(raw_w, int) or raw_w not in (-1, 0, 1):
            raise RuntimeError(f"Invalid {context} winner {raw_w!r} (expected -1, 0, or 1)")
        if isinstance(raw_t, bool) or not isinstance(raw_t, int) or raw_t < 1:
            raise RuntimeError(f"Invalid {context} turns {raw_t!r} (expected int >= 1)")
        raw_log = resp.get("replay_log")
        if raw_log is None:
            log_list: List[str] = []
        elif isinstance(raw_log, list):
            log_list = [str(x) for x in raw_log]
        else:
            raise RuntimeError(f"Invalid {context} replay_log type {type(raw_log).__name__} (expected list)")
        return SimOutcome(
            winner=int(raw_w),
            turns=int(raw_t),
            fast_otk=bool(resp.get("fast_otk", False)),
            infinite_loop=bool(resp.get("infinite_loop", False)),
            replay_log=log_list,
        )

    def simulate_match(
        self,
        build_p0: Tuple[int, ...],
        build_p1: Tuple[int, ...],
        seed: int,
        record_replay: bool = False,
    ) -> SimOutcome:
        resp = self._rpc({
            "op": "simulate",
            "build_p0": list(build_p0),
            "build_p1": list(build_p1),
            "seed": int(seed),
            "seed_str": str(int(seed)),
            "record_replay": bool(record_replay),
        })
        return self._parse_simulate_response(resp, "simulate")

    def _batch_rpc_timeout(self, n_matches: int) -> float:
        scaled = self._rpc_timeout_sec * max(1, n_matches)
        return max(self._rpc_timeout_sec, min(scaled, self.MAX_BATCH_RPC_TIMEOUT_SEC))

    def simulate_batch(
        self,
        requests: Sequence[Tuple[Any, Any, int, bool]],
    ) -> List[SimOutcome]:
        """Run matches in order; use batched JSON-Lines RPC only when advertised.

        Capability `simulate_batch` is opt-in via the `info` reply. Requests are
        split into sub-batches of at most BATCH_MAX_MATCHES to bound single-RPC
        latency and timeout; each sub-batch timeout scales with its match count
        up to MAX_BATCH_RPC_TIMEOUT_SEC. Legacy adapters fall back to one
        `simulate` RPC per match with identical semantics/order.
        """
        if not requests:
            return []
        if not self.supports_simulate_batch:
            return super().simulate_batch(requests)
        outcomes: List[SimOutcome] = []
        reqs = list(requests)
        for start in range(0, len(reqs), self.BATCH_MAX_MATCHES):
            chunk = reqs[start:start + self.BATCH_MAX_MATCHES]
            matches = []
            for (b0, b1, seed, rec) in chunk:
                seed_int = int(seed)
                matches.append({
                    "build_p0": list(b0),
                    "build_p1": list(b1),
                    "seed": seed_int,
                    "seed_str": str(seed_int),
                    "record_replay": bool(rec),
                })
            resp = self._rpc(
                {"op": "simulate_batch", "matches": matches},
                timeout_sec=self._batch_rpc_timeout(len(chunk)),
            )
            raw_results = resp.get("results")
            if not isinstance(raw_results, list):
                raise RuntimeError(
                    f"Invalid simulate_batch response: results must be a list, got {type(raw_results).__name__}"
                )
            if len(raw_results) != len(chunk):
                raise RuntimeError(
                    f"Invalid simulate_batch response length {len(raw_results)} != requested {len(chunk)}"
                )
            for idx, item in enumerate(raw_results):
                outcomes.append(self._parse_simulate_response(item, f"simulate_batch[{start + idx}]"))
        return outcomes


class SubprocessSimPool(ExternalGameAdapter):
    """Multi-process persistent JSON-Lines worker pool with 100% deterministic batch order.

    Spawns `num_workers` independent `SubprocessSimAdapter` child processes running the
    same external engine command. `simulate_batch` dispatches requests concurrently across
    idle workers while preserving exact input order, guaranteeing bit-for-bit identical
    results to `SubprocessSimAdapter` (workers=1) whenever the external simulator is
    deterministic in `(build_p0, build_p1, seed)`.
    """

    def __init__(
        self,
        cmd: Sequence[str],
        num_workers: int = 4,
        cwd: Optional[str] = None,
        rpc_timeout_sec: float = 30.0,
    ) -> None:
        self.cmd = list(cmd)
        self.num_workers = max(1, int(num_workers))
        self.rpc_timeout_sec = max(0.5, float(rpc_timeout_sec))
        self._closed = False
        self._workers: List[SubprocessSimAdapter] = []
        self._idle: "queue.Queue[SubprocessSimAdapter]" = queue.Queue()
        self._executor: Optional[concurrent.futures.ThreadPoolExecutor] = None

        self._workers = self._build_workers(cwd)
        for w in self._workers:
            self._idle.put(w)

        ref = self._workers[0]
        for idx, w in enumerate(self._workers[1:], start=1):
            if (w.name != ref.name or w.build_size != ref.build_size or w._all_ids != ref._all_ids
                    or w.capabilities != ref.capabilities):
                self.close()
                raise RuntimeError(
                    f"SubprocessSimPool worker {idx} catalog mismatch vs worker 0 ({w.name} != {ref.name})"
                )

        self._name = ref.name
        self.build_size = ref.build_size
        self.allow_duplicates = ref.allow_duplicates
        self.max_copies = ref.max_copies
        self.catalog = ref.catalog
        self._all_ids = ref._all_ids
        self._id_to_item = ref._id_to_item
        self.capabilities: List[str] = ref.capabilities
        self.supports_simulate_batch = ref.supports_simulate_batch
        if self.num_workers > 1:
            self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=self.num_workers)

    def _build_workers(self, cwd: Optional[str]) -> List[SubprocessSimAdapter]:
        """Construct all worker adapters, returning them in deterministic index order.

        For ``num_workers > 1`` the ``Popen`` + info handshake run concurrently on
        a temporary thread pool (spawn/pipe waits release the GIL); the returned
        list still follows index 0..N-1. On any construction failure, workers
        already built are closed and the temporary executor is shut down before
        the original exception propagates. ``num_workers <= 1`` keeps the old
        single-threaded path.
        """
        if self.num_workers <= 1:
            try:
                return [
                    SubprocessSimAdapter(
                        self.cmd, cwd=cwd, rpc_timeout_sec=self.rpc_timeout_sec
                    )
                ]
            except Exception:
                self._closed = True
                raise

        def _construct(_idx: int) -> SubprocessSimAdapter:
            return SubprocessSimAdapter(self.cmd, cwd=cwd, rpc_timeout_sec=self.rpc_timeout_sec)

        build_executor = concurrent.futures.ThreadPoolExecutor(max_workers=self.num_workers)
        built: List[SubprocessSimAdapter] = []
        try:
            futures = [build_executor.submit(_construct, i) for i in range(self.num_workers)]
            for f in futures:
                built.append(f.result())
        except Exception:
            build_executor.shutdown(wait=True)
            for w in built:
                try:
                    w.close()
                except Exception:
                    pass
            self._closed = True
            raise
        build_executor.shutdown(wait=True)
        return built

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None
        for w in self._workers:
            try:
                w.close()
            except Exception:
                pass
        self._workers.clear()

    def __enter__(self) -> "SubprocessSimPool":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    @property
    def name(self) -> str:
        return self._name

    def sample_build(self, rng: random.Random) -> Tuple[int, ...]:
        return self._workers[0].sample_build(rng)

    def mutate_build(self, build: Tuple[int, ...], rng: random.Random) -> Tuple[int, ...]:
        return self._workers[0].mutate_build(build, rng)

    def crossover_builds(
        self, parent_a: Tuple[int, ...], parent_b: Tuple[int, ...], rng: random.Random
    ) -> Tuple[int, ...]:
        return self._workers[0].crossover_builds(parent_a, parent_b, rng)

    def build_key(self, build: Tuple[int, ...]) -> Tuple[int, ...]:
        return build

    def format_build(self, build: Tuple[int, ...]) -> List[str]:
        return self._workers[0].format_build(build)

    def behavior_descriptor(self, build: Tuple[int, ...]) -> Tuple[float, float]:
        return self._workers[0].behavior_descriptor(build)

    def _run_one(self, req: Tuple[Tuple[int, ...], Tuple[int, ...], int, bool]) -> SimOutcome:
        b0, b1, seed, rec = req
        w = self._idle.get()
        try:
            return w.simulate_match(b0, b1, seed, record_replay=rec)
        finally:
            self._idle.put(w)

    def _simulate_worker_chunk(
        self,
        worker: SubprocessSimAdapter,
        indexed: List[Tuple[int, Tuple[Any, Any, int, bool]]],
        out: List[Any],
    ) -> None:
        """Run one worker's assigned chunk directly, writing results by global index.

        The worker is used exclusively by this thread, so no idle-queue handoff or
        per-match Future is needed. Results are written to ``out[global_index]``;
        request order is restored by index backfill, so batch output order is
        identical to sequential dispatch.
        """
        if worker.supports_simulate_batch:
            results = worker.simulate_batch([
                (b0, b1, seed, rec) for _gi, (b0, b1, seed, rec) in indexed
            ])
            for (gi, _req), outcome in zip(indexed, results):
                out[gi] = outcome
        else:
            for gi, req in indexed:
                b0, b1, seed, rec = req
                out[gi] = worker.simulate_match(b0, b1, seed, record_replay=rec)

    def simulate_match(
        self,
        build_p0: Tuple[int, ...],
        build_p1: Tuple[int, ...],
        seed: int,
        record_replay: bool = False,
    ) -> SimOutcome:
        return self._run_one((build_p0, build_p1, seed, record_replay))

    def simulate_batch(
        self,
        requests: Sequence[Tuple[Any, Any, int, bool]],
    ) -> List[SimOutcome]:
        if not requests:
            return []
        if self._executor is None or len(requests) <= 1:
            if self.supports_simulate_batch and len(requests) > 1:
                return self._workers[0].simulate_batch(requests)
            return [self._run_one(req) for req in requests]

        n = len(requests)
        workers = self._workers
        k = len(workers)
        chunk_size = (n + k - 1) // k
        chunks: List[List[Tuple[int, Tuple[Any, Any, int, bool]]]] = [[] for _ in range(k)]
        for gi, req in enumerate(requests):
            chunks[min(gi // chunk_size, k - 1)].append((gi, req))

        out: List[Any] = [None] * n
        futures = [
            self._executor.submit(self._simulate_worker_chunk, workers[wid], chunk, out)
            for wid, chunk in enumerate(chunks)
            if chunk
        ]
        first_exc: Optional[BaseException] = None
        for f in futures:
            try:
                f.result()
            except BaseException as exc:
                if first_exc is None:
                    first_exc = exc
        # Wait for any still-running chunk before returning; the pool itself is
        # left open for the caller to reuse or close.
        if first_exc is not None:
            for f in futures:
                try:
                    f.result()
                except BaseException:
                    pass
            raise first_exc
        return out  # type: ignore[return-value]


def _split_cmd_cli(cmd_str: str) -> List[str]:
    import os
    import shlex

    # Preserve Windows backslashes cleanly while supporting quoted arguments on all OSes
    parts = shlex.split(cmd_str, posix=(os.name != "nt"))
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"') else p for p in parts]


def _attach_replay_bundle(
    rep: Dict[str, Any],
    *,
    base_cmd: List[str],
    pat_cmd: List[str],
    thresholds: Any,
    tier: str,
    bundle_out: Optional[str],
    engine_name: Optional[str] = None,
    engine_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a verideck.replay.v1 bundle and attach a lightweight replay pointer to `rep`.

    The bundle is constructed BEFORE any `replay` metadata block is attached to the
    report, so `source_report.sha256` hashes the report without the replay block.
    """
    import replay_bundle as rb  # stdlib-only module in the same python/ directory
    from pathlib import Path
    import sys

    bundle = rb.build_replay_bundle(
        rep,
        base_cmd=base_cmd,
        patched_cmd=pat_cmd,
        kind="external_patch_gate",
        thresholds=thresholds,
        budget_tier=tier,
        producer_name="verideck.external_sim_bridge",
        producer_version=BRIDGE_VERSION,
        generator="external_sim_bridge._cli_main",
        engine_name=engine_name,
        engine_version=engine_version,
        replay_command=(
            [sys.executable, str(Path(__file__).resolve().parent / "replay_bundle.py"), "replay", str(bundle_out)]
            if bundle_out else []
        ),
    )
    witness = bundle.get("witness")
    if not bundle_out:
        # Do not attach a `replay` pointer block when no bundle file is actually written:
        # the report must never advertise a bundle that was not persisted.
        return bundle
    rep["replay"] = {
        "schema": REPLAY_BUNDLE_SCHEMA,
        "bundle_file": str(bundle_out),
        "bundle_digest": bundle["bundle_id"],
        "commands": dict(bundle["commands"]),
        "seed_str": bundle["determinism"]["seed_str"],
        "environment": bundle["environment"],
        "thresholds": bundle["determinism"]["thresholds"],
        "witness_seed_str": witness.get("seed_str") if witness else None,
        "replay_command": list(bundle["commands"].get("replay") or []),
    }
    out = Path(bundle_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")
    return bundle


def _cli_main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    from pathlib import Path

    ap = argparse.ArgumentParser(
        description=(
            f"VeriDeck v{BRIDGE_VERSION} Zero-Glue External CI Balance Regression Gate "
            "(exit 0 PASS / exit 2 FAIL)"
        )
    )
    ap.add_argument("--base-cmd", required=True, help="Baseline external JSON-Stdio engine command string")
    ap.add_argument("--patched-cmd", required=True, help="Patched external JSON-Stdio engine command string")
    ap.add_argument("--label", default="external_patch", help="Patch label recorded in report")
    ap.add_argument("--workers", type=int, default=4, help="SubprocessSimPool worker count (>=1)")
    ap.add_argument("--seed", type=int, default=35001, help="Deterministic master seed")
    ap.add_argument(
        "--budget-tier",
        default="custom",
        choices=["custom", "tiny", "fast_ci", "standard", "thorough", "research", "adaptive"],
        help="Named search budget tier or 'adaptive' (2-stage fast_ci -> thorough escalation)",
    )
    ap.add_argument("--pop-size", type=int, default=18)
    ap.add_argument("--generations", type=int, default=5)
    ap.add_argument("--psro-rounds", type=int, default=2)
    ap.add_argument("--holdout-pairs", type=int, default=16)
    ap.add_argument(
        "--cv-topup-target-pairs",
        type=int,
        default=96,
        help="Direction E: target Hold-out pair count for the Sequential Power-Aware Top-up (default 96; 0 disables)",
    )
    ap.add_argument(
        "--no-cv-topup",
        action="store_true",
        help="Disable the Cross-Version Sequential Power-Aware Top-up (fixed 24/32-pair Hold-out)",
    )
    ap.add_argument("--rpc-timeout", type=float, default=30.0, help="Per-RPC timeout seconds")
    ap.add_argument("--verify-parity", action="store_true", help="Assert 1w vs Nw bit-for-bit gate parity")
    ap.add_argument("--out-json", default=None, help="Write JSON gate report compatible with analyze_report.py")
    ap.add_argument("--replay-bundle-out", default=None, help="Write a verideck.replay.v1 replay bundle JSON")
    ap.add_argument(
        "--thresholds-json",
        default=None,
        help="Optional JSON object subset-overriding GateThresholds fields; unknown keys/type/range errors abort",
    )
    ap.add_argument("--engine-name", default=None, help="Optional external engine name recorded in the replay bundle environment")
    ap.add_argument("--engine-version", default=None, help="Optional external engine/simulator version recorded in the replay bundle environment")
    ap.add_argument("--out-pr-md", default=None, help="Optional GitHub PR Markdown audit summary path")
    ap.add_argument("--out-workbench", default=None, help="Optional offline single-file HTML workbench output")
    args = ap.parse_args(argv)

    base_cmd = _split_cmd_cli(args.base_cmd)
    pat_cmd = _split_cmd_cli(args.patched_cmd)
    if not base_cmd or not pat_cmd:
        ap.error("--base-cmd and --patched-cmd must both be non-empty commands")
    workers = max(1, int(args.workers))
    th = GateThresholds()
    if args.thresholds_json:
        thresholds_path = Path(args.thresholds_json)
        if not thresholds_path.exists():
            ap.error(f"--thresholds-json file not found: {args.thresholds_json}")
        try:
            raw_thresholds = json.loads(thresholds_path.read_text(encoding="utf-8"))
            th = thresholds_from_mapping(raw_thresholds)
        except (ValueError, json.JSONDecodeError) as exc:
            ap.error(f"--thresholds-json invalid: {exc}")
    req_target = int(args.cv_topup_target_pairs)
    if bool(args.no_cv_topup) or req_target == 0:
        th.enable_cross_version_topup = False
    else:
        if req_target < 0 or req_target > MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS:
            ap.error(
                f"--cv-topup-target-pairs must be 0 (disable) or in [1, {MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS}], got {req_target}"
            )
        th.cross_version_topup_target_pairs = req_target
    tier = str(args.budget_tier).strip().lower()
    if tier in BUDGET_TIERS:
        cfg = make_budget_config(tier, seed=int(args.seed))
    else:
        cfg = BridgeConfig(
            pop_size=max(6, int(args.pop_size)),
            generations=max(1, int(args.generations)),
            psro_rounds=max(1, int(args.psro_rounds)),
            holdout_pairs=max(4, int(args.holdout_pairs)),
            seed=int(args.seed),
        )

    with SubprocessSimPool(base_cmd, num_workers=workers, rpc_timeout_sec=args.rpc_timeout) as base_sim, \
         SubprocessSimPool(pat_cmd, num_workers=workers, rpc_timeout_sec=args.rpc_timeout) as pat_sim:
        if tier == "adaptive":
            rep = run_external_adaptive_gate(base_sim, pat_sim, seed=int(args.seed), patch_label=args.label, thresholds=th)
        else:
            rep = run_external_patch_gate(base_sim, pat_sim, cfg=cfg, thresholds=th, patch_label=args.label)

    _attach_replay_bundle(
        rep,
        base_cmd=base_cmd,
        pat_cmd=pat_cmd,
        thresholds=th,
        tier=tier,
        bundle_out=args.replay_bundle_out,
        engine_name=args.engine_name,
        engine_version=args.engine_version,
    )

    if args.verify_parity and workers > 1:
        with SubprocessSimAdapter(base_cmd, rpc_timeout_sec=args.rpc_timeout) as b1, \
             SubprocessSimAdapter(pat_cmd, rpc_timeout_sec=args.rpc_timeout) as p1:
            if tier == "adaptive":
                rep_1w = run_external_adaptive_gate(b1, p1, seed=int(args.seed), patch_label=args.label, thresholds=th)
            else:
                rep_1w = run_external_patch_gate(b1, p1, cfg=cfg, thresholds=th, patch_label=args.label)
        checks = (
            ("gate_passed", rep["gate_passed"], rep_1w["gate_passed"]),
            ("loss_delta", round(rep["loss_delta"], 9), round(rep_1w["loss_delta"], 9)),
            ("p0_wr_pat", round(rep["patched"]["first_player_wr"], 9), round(rep_1w["patched"]["first_player_wr"], 9)),
            ("exploit_pat", round(rep["patched"]["exploitability"], 9), round(rep_1w["patched"]["exploitability"], 9)),
            ("cv_delta", round(rep["cross_version"]["causal_delta"], 9), round(rep_1w["cross_version"]["causal_delta"], 9)),
            ("cv_z", round(rep["cross_version"]["diff_z"], 6), round(rep_1w["cross_version"]["diff_z"], 6)),
            ("cv_topup_triggered", rep["cross_version"].get("top_up_triggered"), rep_1w["cross_version"].get("top_up_triggered")),
            ("cv_final_pairs", rep["cross_version"].get("top_up_final_pairs"), rep_1w["cross_version"].get("top_up_final_pairs")),
            ("cv_twin_seed", rep["cross_version"].get("witness", {}).get("seed_str"), rep_1w["cross_version"].get("witness", {}).get("seed_str")),
            ("cv_twin_flip", rep["cross_version"].get("witness", {}).get("causal_flip"), rep_1w["cross_version"].get("witness", {}).get("causal_flip")),
        )
        mismatches = [(k, a, b) for k, a, b in checks if a != b]
        if mismatches:
            print(f"[FAIL] Parity mismatch (workers={workers} vs 1): {mismatches}")
            return 1
        print(
            f"[PARITY OK] workers={workers} ({rep['elapsed_s']:.2f}s) == workers=1 ({rep_1w['elapsed_s']:.2f}s) "
            f"| speedup={rep_1w['elapsed_s']/max(1e-6, rep['elapsed_s']):.2f}x | 100% bit-for-bit exact"
        )

    cv = rep["cross_version"]
    verdict = "PASS" if rep["gate_passed"] else "FAIL"
    topup_note = (
        f" | cv_topup_pairs={cv.get('top_up_initial_pairs', 0)}->{cv.get('top_up_final_pairs', 0)}"
        if cv.get("top_up_triggered") else ""
    )
    print(
        f"[VeriDeck External Gate v{BRIDGE_VERSION}] {args.label} -> {verdict} | "
        f"loss_delta={rep['loss_delta']:+.4f} | "
        f"cross_ver={cv['br_wr']*100:.1f}% vs {cv['base_wr']*100:.1f}% "
        f"({cv['causal_delta']*100:+.1f}%, z={cv['diff_z']:.2f}){topup_note} | "
        f"workers={workers} | elapsed={rep['elapsed_s']:.2f}s"
    )
    if rep["gate_reasons"]:
        for r in rep["gate_reasons"]:
            print(f"  - {r}")

    if args.out_json:
        Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
        save_gate_report(rep, args.out_json)
    if args.out_pr_md:
        import sys as _sys_mod

        py_dir = str(Path(__file__).resolve().parent)
        if py_dir not in _sys_mod.path:
            _sys_mod.path.insert(0, py_dir)
        import pr_comment as prc

        md = prc.render_pr_markdown(rep, title=f"{rep.get('rules_file', '')} · {args.label}")
        md_path = Path(args.out_pr_md)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(md, encoding="utf-8")
    if args.out_workbench:
        import sys as _sys_mod

        py_dir = str(Path(__file__).resolve().parent)
        if py_dir not in _sys_mod.path:
            _sys_mod.path.insert(0, py_dir)
        import workbench_generator as wg

        wb_html = wg.build_workbench_html(rep, [], [], title=f"VeriDeck External Gate ({args.label})")
        wb_path = Path(args.out_workbench)
        wb_path.parent.mkdir(parents=True, exist_ok=True)
        wb_path.write_text(wb_html, encoding="utf-8")

    return 0 if rep["gate_passed"] else 2


if __name__ == "__main__":
    import sys as _sys

    _sys.exit(_cli_main())
