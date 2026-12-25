#!/usr/bin/env python3
"""
VeriDeck v3.7.1 External Battle Simulator Bridge (Python Custom Game Adapter, JSON-Stdio Subprocess Protocol & Multi-Process Pool).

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

BRIDGE_VERSION = "3.7.1"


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
    exploit_ci_threshold: float = 0.52
    seed: int = 32001


@dataclass
class GateThresholds:
    max_first_player_dev: float = 0.08
    abs_max_first_player_dev: float = 0.15
    max_exploitability: float = 0.08
    max_exploit_increase: float = 0.03
    max_cross_version_exploit: float = 0.12
    max_otk_rate: float = 0.30
    min_entropy_drop: float = 0.35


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
    crn_draws = 0
    crn_otks = 0
    crn_turns = 0
    crn_loops = 0
    for k in range(0, len(crn_outs), 2):
        o0 = crn_outs[k]
        o1 = crn_outs[k + 1]
        pair_p0 = _score_for(o0.winner, 0) + _score_for(o1.winner, 0)
        crn_p0_pts += pair_p0
        crn_pair_p0.append(0.5 * pair_p0)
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
    reasons: List[str] = []

    if pat["infinite_loops"] > 0:
        gate_passed = False
        reasons.append(f"Infinite loop detected in patched simulator ({pat['infinite_loops']})")

    base_pair_p0 = base.pop("_crn_pair_p0", [])
    pat_pair_p0 = pat.pop("_crn_pair_p0", [])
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
        gate_passed = False
        reasons.append("First-player deviation worsened past absolute red-line")
    elif pat_p0_dev > thresholds.max_first_player_dev and pat_p0_dev > base_p0_dev + p0_noise_guard:
        gate_passed = False
        reasons.append("First-player deviation regressed above threshold")

    if pat["fast_otk_rate"] > thresholds.max_otk_rate and pat["fast_otk_rate"] > base["fast_otk_rate"] + 0.03:
        gate_passed = False
        reasons.append("Fast OTK rate regressed above threshold")

    if pat["red_team_status"] == "UNCOUNTERED_THREAT" and pat["br_ci_low"] > cfg.exploit_ci_threshold:
        gate_passed = False
        reasons.append("Red-Team detected UNCOUNTERED_THREAT after PSRO expansion")
    elif (
        pat["br_ci_low"] > cfg.exploit_ci_threshold
        and pat["exploitability"] > thresholds.max_exploitability
        and pat["exploitability"] > base["exploitability"] + thresholds.max_exploit_increase
    ):
        gate_passed = False
        reasons.append("Red-Team residual Hold-out exploitability regressed significantly")

    if base["norm_entropy"] - pat["norm_entropy"] > thresholds.min_entropy_drop and pat["norm_entropy"] < 0.35:
        gate_passed = False
        reasons.append(
            f"Meta diversity collapsed significantly ({base['norm_entropy']:.3f} -> {pat['norm_entropy']:.3f})"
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
            cand: Any, n_pairs: int, rng_local: random.Random, record_twin: bool = False
        ) -> Tuple[float, float, float, float, float, Dict[str, Any]]:
            opps, wts = _non_mirror_pool(cand)
            reqs: List[Tuple[Any, Any, int, bool]] = []
            pair_meta: List[Tuple[int, int, Any]] = []
            for _ in range(n_pairs):
                opp = rng_local.choices(opps, weights=wts, k=1)[0]
                s0 = rng_local.getrandbits(63)
                s1 = rng_local.getrandbits(63)
                reqs.append((cand, opp, s0, False))
                reqs.append((opp, cand, s1, False))
                pair_meta.append((s0, s1, opp))
            pat_outs = patched_adapter.simulate_batch(reqs)
            base_outs = baseline_adapter.simulate_batch(reqs)
            pair_pat: List[float] = []
            pair_base: List[float] = []
            pair_diff: List[float] = []
            for k in range(0, len(reqs), 2):
                po0, po1 = pat_outs[k], pat_outs[k + 1]
                bo0, bo1 = base_outs[k], base_outs[k + 1]
                pw = 0.5 * (_score_for(po0.winner, 0) + _score_for(po1.winner, 1))
                bw = 0.5 * (_score_for(bo0.winner, 0) + _score_for(bo1.winner, 1))
                pair_pat.append(pw)
                pair_base.append(bw)
                pair_diff.append(pw - bw)
            mean_pat = float(np.mean(pair_pat))
            mean_base = float(np.mean(pair_base))
            mean_diff = float(np.mean(pair_diff))
            se_pat = float(np.std(pair_pat, ddof=1) / math.sqrt(n_pairs)) if n_pairs > 1 else 0.0
            se_diff = float(np.std(pair_diff, ddof=1) / math.sqrt(n_pairs)) if n_pairs > 1 else 0.0
            ci_lo = max(0.0, min(1.0, mean_pat - 1.96 * se_pat))
            diff_z = (mean_diff / se_diff) if se_diff > 1e-6 else (10.0 if mean_diff > 1e-6 else 0.0)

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
                        (s0, True, pat_outs[2 * idx_p], base_outs[2 * idx_p]),
                        (s1, False, pat_outs[2 * idx_p + 1], base_outs[2 * idx_p + 1]),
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
            return mean_pat, ci_lo, mean_base, mean_diff, diff_z, twin_witness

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
        best_cand = cands[0]
        best_sel_score = -2.0
        best_sel_wr = -1.0
        best_sel_diff = -2.0
        sel_pairs = 6
        sel_reqs: List[Tuple[Any, Any, int, bool]] = []
        for cand in cands:
            opps, wts = _non_mirror_pool(cand)
            for _ in range(sel_pairs):
                opp = rng_cv.choices(opps, weights=wts, k=1)[0]
                s0 = rng_cv.getrandbits(63)
                s1 = rng_cv.getrandbits(63)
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
        ho_pairs = 24
        rng_cv_ho = random.Random(_derive_seed(cfg.seed, "cross_version_holdout"))
        ho_wr, cv_ci_lo, ho_base_wr, ho_diff, ho_diff_z, twin_wit = _eval_crn_counterfactual(
            best_cand, ho_pairs, rng_cv_ho, record_twin=True
        )
        ho_games = ho_pairs * 2
        cv_exploit = max(0.0, ho_wr - 0.5)
        cv_info = {
            "br_wr": ho_wr,
            "base_wr": ho_base_wr,
            "causal_delta": ho_diff,
            "diff_z": ho_diff_z,
            "ci_low": cv_ci_lo,
            "exploit": cv_exploit,
            "games": ho_games,
            "deck": patched_adapter.format_build(best_cand),
            "witness": twin_wit,
        }
        if cv_ci_lo > 0.54 and cv_exploit > thresholds.max_cross_version_exploit and ho_diff > 0.08 and ho_diff_z >= 2.0:
            gate_passed = False
            reasons.append(
                f"Cross-Version Meta Break detected: patched build dominates baseline meta "
                f"({ho_wr*100:.1f}% WR vs {ho_base_wr*100:.1f}% base, +{ho_diff*100:.1f}% causal, z={ho_diff_z:.2f}, "
                f"95% CI low {cv_ci_lo*100:.1f}%, exploit +{cv_exploit*100:.1f}%)"
            )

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
            "pop_size": cfg.pop_size,
            "generations": cfg.generations,
            "psro_rounds": cfg.psro_rounds,
            "red_pop_size": cfg.red_pop_size,
            "red_generations": cfg.red_generations,
            "holdout_games": cfg.holdout_pairs * 2,
            "crn_seat_pairs": cfg.crn_seat_pairs,
            "cross_version_games": int(cv_info.get("games", 0)),
            "exploitability_semantics": "empirical_finite_budget_br_lower_bound",
            "note": "Empirical exploitability is a finite-budget Best-Response lower bound; 0% does not prove zero theoretical exploitability.",
        },
        "gate_passed": gate_passed,
        "gate_reasons": reasons,
        "base_loss": base["loss"],
        "patched_loss": pat["loss"],
        "loss_delta": pat["loss"] - base["loss"],
        "cross_version": cv_info,
        "baseline": base,
        "patched": pat,
        "modified_cards": [],
    }


def save_gate_report(report: Dict[str, Any], out_path: str) -> None:
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)


class SubprocessSimAdapter(ExternalGameAdapter):
    """Cross-language persistent JSON-Lines stdin/stdout simulator bridge (v3.3.0).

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
    """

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

        info = self._rpc({"op": "info"})
        self._name = label_override or str(info.get("name", "SubprocessSim"))
        self.build_size = int(info.get("build_size", 4))
        self.allow_duplicates = bool(info.get("allow_duplicates", False))
        self.max_copies = int(info.get("max_copies", 2 if self.allow_duplicates else 1))
        raw_cat = info.get("catalog")
        if not isinstance(raw_cat, list) or len(raw_cat) < 2:
            self.close()
            raise RuntimeError(f"SubprocessSimAdapter info.catalog must contain >=2 items, got: {info}")
        self.catalog: List[Dict[str, Any]] = []
        self._id_to_item: Dict[int, Dict[str, Any]] = {}
        for idx, item in enumerate(raw_cat):
            cid = int(item.get("id", idx))
            cost = float(item.get("cost", 1.0))
            role = str(item.get("role", ""))
            axes = item.get("axes")
            if isinstance(axes, list) and len(axes) >= 2:
                ax0, ax1 = float(axes[0]), float(axes[1])
            else:
                ax0 = cost
                ax1 = 1.0 if role.lower() in ("dps", "assassin", "aggro", "burst") else 0.0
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
            self.close()
            raise RuntimeError(
                f"Catalog capacity ({max_pool}) < build_size ({self.build_size}) "
                f"(catalog={len(self._all_ids)}, allow_duplicates={self.allow_duplicates}, max_copies={self.max_copies})"
            )

    def _start_process(self) -> None:
        self._proc = subprocess.Popen(
            self._cmd,
            cwd=self._cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )

        def _drain_stdout(stream: Any, out_q: "queue.Queue[Optional[str]]") -> None:
            try:
                for line in iter(stream.readline, ""):
                    out_q.put(line)
            except OSError:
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
            except OSError:
                pass

        self._stdout_thread = threading.Thread(
            target=_drain_stdout, args=(self._proc.stdout, self._stdout_queue), daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=_drain_stderr, args=(self._proc.stderr,), daemon=True
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _rpc(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("SubprocessSimAdapter process is not running")
        try:
            self._proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            err_tail = self._read_stderr_tail()
            raise RuntimeError(f"SubprocessSimAdapter I/O error ({exc}); stderr: {err_tail}") from exc
        try:
            line = self._stdout_queue.get(timeout=self._rpc_timeout_sec)
        except queue.Empty as exc:
            err_tail = self._read_stderr_tail()
            self.close()
            raise TimeoutError(
                f"SubprocessSimAdapter RPC timed out after {self._rpc_timeout_sec:.1f}s "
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
            "record_replay": bool(record_replay),
        })
        return SimOutcome(
            winner=int(resp.get("winner", -1)),
            turns=int(resp.get("turns", 1)),
            fast_otk=bool(resp.get("fast_otk", False)),
            infinite_loop=bool(resp.get("infinite_loop", False)),
            replay_log=[str(x) for x in (resp.get("replay_log") or [])],
        )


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

        try:
            for _ in range(self.num_workers):
                w = SubprocessSimAdapter(self.cmd, cwd=cwd, rpc_timeout_sec=self.rpc_timeout_sec)
                self._workers.append(w)
                self._idle.put(w)
        except Exception:
            self.close()
            raise

        ref = self._workers[0]
        for idx, w in enumerate(self._workers[1:], start=1):
            if (w.name != ref.name or w.build_size != ref.build_size or w._all_ids != ref._all_ids):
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
        if self.num_workers > 1:
            self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=self.num_workers)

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
            return [self._run_one(req) for req in requests]
        return list(self._executor.map(self._run_one, requests))


def _split_cmd_cli(cmd_str: str) -> List[str]:
    import os
    import shlex

    # Preserve Windows backslashes cleanly while supporting quoted arguments on all OSes
    parts = shlex.split(cmd_str, posix=(os.name != "nt"))
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"') else p for p in parts]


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
    ap.add_argument("--pop-size", type=int, default=18)
    ap.add_argument("--generations", type=int, default=5)
    ap.add_argument("--psro-rounds", type=int, default=2)
    ap.add_argument("--holdout-pairs", type=int, default=16)
    ap.add_argument("--rpc-timeout", type=float, default=30.0, help="Per-RPC timeout seconds")
    ap.add_argument("--verify-parity", action="store_true", help="Assert 1w vs Nw bit-for-bit gate parity")
    ap.add_argument("--out-json", default=None, help="Write JSON gate report compatible with analyze_report.py")
    ap.add_argument("--out-pr-md", default=None, help="Optional GitHub PR Markdown audit summary path")
    ap.add_argument("--out-workbench", default=None, help="Optional offline single-file HTML workbench output")
    args = ap.parse_args(argv)

    base_cmd = _split_cmd_cli(args.base_cmd)
    pat_cmd = _split_cmd_cli(args.patched_cmd)
    if not base_cmd or not pat_cmd:
        ap.error("--base-cmd and --patched-cmd must both be non-empty commands")
    workers = max(1, int(args.workers))
    cfg = BridgeConfig(
        pop_size=max(6, int(args.pop_size)),
        generations=max(1, int(args.generations)),
        psro_rounds=max(1, int(args.psro_rounds)),
        holdout_pairs=max(4, int(args.holdout_pairs)),
        seed=int(args.seed),
    )

    with SubprocessSimPool(base_cmd, num_workers=workers, rpc_timeout_sec=args.rpc_timeout) as base_sim, \
         SubprocessSimPool(pat_cmd, num_workers=workers, rpc_timeout_sec=args.rpc_timeout) as pat_sim:
        rep = run_external_patch_gate(base_sim, pat_sim, cfg=cfg, patch_label=args.label)

    if args.verify_parity and workers > 1:
        with SubprocessSimAdapter(base_cmd, rpc_timeout_sec=args.rpc_timeout) as b1, \
             SubprocessSimAdapter(pat_cmd, rpc_timeout_sec=args.rpc_timeout) as p1:
            rep_1w = run_external_patch_gate(b1, p1, cfg=cfg, patch_label=args.label)
        checks = (
            ("gate_passed", rep["gate_passed"], rep_1w["gate_passed"]),
            ("loss_delta", round(rep["loss_delta"], 9), round(rep_1w["loss_delta"], 9)),
            ("p0_wr_pat", round(rep["patched"]["first_player_wr"], 9), round(rep_1w["patched"]["first_player_wr"], 9)),
            ("exploit_pat", round(rep["patched"]["exploitability"], 9), round(rep_1w["patched"]["exploitability"], 9)),
            ("cv_delta", round(rep["cross_version"]["causal_delta"], 9), round(rep_1w["cross_version"]["causal_delta"], 9)),
            ("cv_z", round(rep["cross_version"]["diff_z"], 6), round(rep_1w["cross_version"]["diff_z"], 6)),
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
    print(
        f"[VeriDeck External Gate v{BRIDGE_VERSION}] {args.label} -> {verdict} | "
        f"loss_delta={rep['loss_delta']:+.4f} | "
        f"cross_ver={cv['br_wr']*100:.1f}% vs {cv['base_wr']*100:.1f}% "
        f"({cv['causal_delta']*100:+.1f}%, z={cv['diff_z']:.2f}) | "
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
