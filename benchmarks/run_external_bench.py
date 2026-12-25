#!/usr/bin/env python3
"""
VeriDeck v3.0.2 External Telemetry & Statistical Estimator Benchmark.

Directly imports and benchmarks VeriDeck's REAL statistical meta-game solvers
from `python/analyze_report.py`:
  1. `solve_home_advantage_bt_mm_py` (Multiplicative Home-Advantage Bradley-Terry MM)
  2. `shrink_payoff_matrix_seat_balanced_eb_py` (Pairwise Seat-Balanced Empirical Bayes Matrix Shrinkage)
  3. `solve_alpha_rank_py` (Evolutionary alpha-Rank stationary distribution)
  4. Naive Raw Win Rate (unadjusted baseline)

Evaluates both:
  - Part A: Synthetic LoCM-Style Benchmark Sample (`examples/locm_archetype_matches.csv`,
            explicitly synthetic — not official competition logs)
  - Part B: Controlled Seat-Confounding Stress Benchmark (Monte Carlo trials with known
            ground-truth latent strengths and severe seat confounding)
"""
from __future__ import annotations

import argparse
import csv
import math
import random
import sys
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))

from analyze_report import (  # type: ignore[import-not-found]
    shrink_payoff_matrix_seat_balanced_eb_py,
    solve_alpha_rank_py,
    solve_home_advantage_bt_mm_py,
)


def sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def build_seat_matrices(
    n_players: int,
    matches: List[Tuple[int, int, int]],
) -> Tuple[List[List[float]], List[List[int]], List[float], List[int]]:
    p0_wins = [[0.0] * n_players for _ in range(n_players)]
    p0_games = [[0] * n_players for _ in range(n_players)]
    tot_w = [0.0] * n_players
    tot_g = [0] * n_players

    for p0, p1, winner in matches:
        s0 = 1.0 if winner == 0 else (0.0 if winner == 1 else 0.5)
        s1 = 1.0 - s0
        p0_wins[p0][p1] += s0
        p0_games[p0][p1] += 1
        tot_w[p0] += s0
        tot_g[p0] += 1
        tot_w[p1] += s1
        tot_g[p1] += 1

    naive_wr = [(tot_w[i] / tot_g[i]) if tot_g[i] > 0 else 0.5 for i in range(n_players)]
    return p0_wins, p0_games, naive_wr, tot_g


def spearman_rho(a: List[float], b: List[float]) -> float:
    def ranks(vals: List[float]) -> List[float]:
        order = sorted(range(len(vals)), key=lambda i: vals[i])
        r = [0.0] * len(vals)
        for pos, idx in enumerate(order):
            r[idx] = float(pos + 1)
        return r

    ra, rb = ranks(a), ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    num = sum((ra[i] - ma) * (rb[i] - mb) for i in range(n))
    den = math.sqrt(sum((ra[i] - ma) ** 2 for i in range(n)) * sum((rb[i] - mb) ** 2 for i in range(n)))
    return num / den if den > 1e-12 else 0.0


def evaluate_locm_csv(csv_path: Path) -> Dict[str, object]:
    names_set = set()
    raw_rows = []
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            p0 = row["p0_entity"].strip()
            p1 = row["p1_entity"].strip()
            w = int(row["winner"])
            names_set.add(p0)
            names_set.add(p1)
            raw_rows.append((p0, p1, w))

    names = sorted(names_set)
    n = len(names)
    idx_map = {name: i for i, name in enumerate(names)}
    matches = [(idx_map[p0], idx_map[p1], w) for p0, p1, w in raw_rows]

    p0_wins, p0_games, naive_wr, counts = build_seat_matrices(n, matches)
    bt_pi, bt_wr, gamma_odds = solve_home_advantage_bt_mm_py([0.5] * n, p0_wins, p0_games)
    eb_mat = shrink_payoff_matrix_seat_balanced_eb_py(p0_wins, p0_games, bt_pi, gamma_odds)
    alpha_dist = solve_alpha_rank_py(eb_mat)

    geo_mean = math.exp(sum(math.log(max(1e-12, x)) for x in bt_pi) / n)
    bt_norm_pi = [x / geo_mean for x in bt_pi]
    bt_wr = [pi / (pi + 1.0) for pi in bt_norm_pi]
    eb_avg_wr = [
        sum(eb_mat[i][j] for j in range(n) if j != i) / max(1, n - 1)
        for i in range(n)
    ]

    p0_total_wins = sum(1 for _, _, w in matches if w == 0)
    rows = []
    for i, name in enumerate(names):
        rows.append({
            "name": name,
            "games": counts[i],
            "naive_wr": naive_wr[i],
            "eb_wr": eb_avg_wr[i],
            "bt_pi": bt_norm_pi[i],
            "bt_implied_wr": bt_wr[i],
            "alpha_rank": alpha_dist[i],
        })
    rows.sort(key=lambda r: r["bt_pi"], reverse=True)
    return {
        "n_matches": len(matches),
        "raw_p0_wr": p0_total_wins / max(1, len(matches)),
        "bt_gamma_odds": gamma_odds,
        "bt_p0_implied": gamma_odds / (1.0 + gamma_odds),
        "rows": rows,
    }


def evaluate_synthetic_confounding(trials: int = 50, seed: int = 30001) -> Dict[str, float]:
    """
    8 archetypes with known true strengths theta* in [-1.2, +1.2] and strong true
    first-player advantage gamma_log* = +0.75 (gamma_odds* = exp(0.75) = 2.117,
    mirror P0 WR = 67.9%). Weaker decks are assigned P0 78% of the time.
    Evaluates VeriDeck's real `solve_home_advantage_bt_mm_py` and
    `shrink_payoff_matrix_seat_balanced_eb_py` directly.
    """
    rng = random.Random(seed)
    n_players = 8
    true_theta = [-1.2, -0.85, -0.45, -0.15, 0.15, 0.45, 0.85, 1.2]
    true_pair = [
        [0.5 if i == j else sigmoid(true_theta[i] - true_theta[j]) for j in range(n_players)]
        for i in range(n_players)
    ]
    true_rr_wr = [
        sum(true_pair[i][j] for j in range(n_players) if j != i) / (n_players - 1)
        for i in range(n_players)
    ]
    true_gamma_log = 0.75
    true_gamma_odds = math.exp(true_gamma_log)

    rmse_naive, rmse_eb, rmse_bt = [], [], []
    pw_naive, pw_eb, pw_bt = [], [], []
    rho_naive, rho_eb, rho_bt = [], [], []
    gamma_p0_errs = []

    for _ in range(trials):
        matches: List[Tuple[int, int, int]] = []
        for _m in range(160):
            i = rng.randrange(n_players)
            j = rng.randrange(n_players - 1)
            if j >= i:
                j += 1
            lo, hi = (i, j) if i < j else (j, i)
            if rng.random() < 0.78:
                p0, p1 = lo, hi
            else:
                p0, p1 = hi, lo
            prob_p0 = sigmoid(true_theta[p0] - true_theta[p1] + true_gamma_log)
            winner = 0 if rng.random() < prob_p0 else 1
            matches.append((p0, p1, winner))

        p0_wins, p0_games, naive_wr, _ = build_seat_matrices(n_players, matches)
        bt_pi, _bt_anchor_wr, gamma_odds = solve_home_advantage_bt_mm_py([0.5] * n_players, p0_wins, p0_games)
        eb_mat = shrink_payoff_matrix_seat_balanced_eb_py(p0_wins, p0_games, bt_pi, gamma_odds)

        bt_pair = [
            [0.5 if i == j else (bt_pi[i] / max(1e-12, bt_pi[i] + bt_pi[j])) for j in range(n_players)]
            for i in range(n_players)
        ]
        bt_rr_wr = [
            sum(bt_pair[i][j] for j in range(n_players) if j != i) / (n_players - 1)
            for i in range(n_players)
        ]
        eb_rr_wr = [
            sum(eb_mat[i][j] for j in range(n_players) if j != i) / (n_players - 1)
            for i in range(n_players)
        ]

        raw_pair = [[0.5] * n_players for _ in range(n_players)]
        for i in range(n_players):
            for j in range(n_players):
                if i == j:
                    continue
                g_tot = p0_games[i][j] + p0_games[j][i]
                if g_tot > 0:
                    w_tot = p0_wins[i][j] + (p0_games[j][i] - p0_wins[j][i])
                    raw_pair[i][j] = w_tot / g_tot

        rmse_naive.append(math.sqrt(sum((naive_wr[k] - true_rr_wr[k]) ** 2 for k in range(n_players)) / n_players))
        rmse_eb.append(math.sqrt(sum((eb_rr_wr[k] - true_rr_wr[k]) ** 2 for k in range(n_players)) / n_players))
        rmse_bt.append(math.sqrt(sum((bt_rr_wr[k] - true_rr_wr[k]) ** 2 for k in range(n_players)) / n_players))

        n_off = n_players * (n_players - 1)
        pw_naive.append(math.sqrt(sum((raw_pair[i][j] - true_pair[i][j]) ** 2 for i in range(n_players) for j in range(n_players) if i != j) / n_off))
        pw_eb.append(math.sqrt(sum((eb_mat[i][j] - true_pair[i][j]) ** 2 for i in range(n_players) for j in range(n_players) if i != j) / n_off))
        pw_bt.append(math.sqrt(sum((bt_pair[i][j] - true_pair[i][j]) ** 2 for i in range(n_players) for j in range(n_players) if i != j) / n_off))

        rho_naive.append(spearman_rho(naive_wr, true_theta))
        rho_eb.append(spearman_rho(eb_rr_wr, true_theta))
        rho_bt.append(spearman_rho(bt_rr_wr, true_theta))

        true_mirror_p0 = true_gamma_odds / (1.0 + true_gamma_odds)
        hat_mirror_p0 = gamma_odds / (1.0 + gamma_odds)
        gamma_p0_errs.append(abs(hat_mirror_p0 - true_mirror_p0))

    return {
        "trials": float(trials),
        "rmse_naive": sum(rmse_naive) / trials,
        "rmse_eb": sum(rmse_eb) / trials,
        "rmse_bt": sum(rmse_bt) / trials,
        "pw_naive": sum(pw_naive) / trials,
        "pw_eb": sum(pw_eb) / trials,
        "pw_bt": sum(pw_bt) / trials,
        "rho_naive": sum(rho_naive) / trials,
        "rho_eb": sum(rho_eb) / trials,
        "rho_bt": sum(rho_bt) / trials,
        "gamma_p0_mae": sum(gamma_p0_errs) / trials,
        "true_gamma_odds": true_gamma_odds,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.0.2 Real-Solver Estimator Benchmark")
    ap.add_argument("--locm-csv", default="examples/locm_archetype_matches.csv")
    ap.add_argument("--trials", type=int, default=50)
    ap.add_argument("--seed", type=int, default=30001)
    ap.add_argument("--out", default="benchmarks/EXTERNAL_BENCHMARK_REPORT.md")
    args = ap.parse_args()

    csv_path = REPO_ROOT / args.locm_csv
    out_md = REPO_ROOT / args.out

    locm = evaluate_locm_csv(csv_path)
    synth = evaluate_synthetic_confounding(args.trials, args.seed)

    lines = [
        "# VeriDeck v3.0.2 External Telemetry & Statistical Estimator Benchmark",
        "",
        "> **Solver Provenance**: All metrics below are computed directly by VeriDeck's production solvers in `python/analyze_report.py` (`solve_home_advantage_bt_mm_py`, `shrink_payoff_matrix_seat_balanced_eb_py`, and `solve_alpha_rank_py`).",
        "",
        "## 1. Synthetic LoCM-Style Telemetry (`examples/locm_archetype_matches.csv` — Synthetic Benchmark Sample, Not Official Competition Logs)",
        "",
        f"- **Matches Analyzed**: `{locm['n_matches']}`",
        f"- **Raw First-Player Win Rate**: `{locm['raw_p0_wr']*100:.1f}%`",
        f"- **Deconfounded BT-MM First-Player Odds**: $\\hat{{\\gamma}} = {locm['bt_gamma_odds']:.3f}\\times$ (implied mirror P0 WR `{locm['bt_p0_implied']*100:.1f}%`)",
        "",
        "| Archetype | Games | Naive WR | Seat-Balanced EB Matrix Mean | BT-MM $\\hat{\\pi}$ | BT-MM Implied WR | $\\alpha$-Rank |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in locm["rows"]:
        lines.append(
            f"| {r['name']} | {r['games']} | {r['naive_wr']*100:.1f}% | {r['eb_wr']*100:.1f}% "
            f"| {r['bt_pi']:.3f} | {r['bt_implied_wr']*100:.1f}% | {r['alpha_rank']*100:.1f}% |"
        )

    lines += [
        "",
        f"## 2. Controlled Seat-Confounding Stress Benchmark ({int(synth['trials'])} Monte Carlo Trials, 160 Matches/Trial)",
        "",
        f"True latent strengths $\\theta^* \\in [-1.2, +1.2]$, true first-player odds $\\gamma^* = {synth['true_gamma_odds']:.3f}\\times$ (`67.9%` mirror P0 WR), with severe seat confounding (weaker archetypes assigned P0 78% of the time).",
        "",
        "| Estimator (Real `analyze_report.py` Solvers) | Round-Robin WR RMSE (Lower is Better) | Pairwise Matrix RMSE (Lower is Better) | Rank Recovery Spearman $\\rho$ (Higher is Better) |",
        "| :--- | ---: | ---: | ---: |",
        f"| Naive Raw Win Rate / Empirical Matrix | {synth['rmse_naive']*100:.2f}% | {synth['pw_naive']*100:.2f}% | {synth['rho_naive']:.3f} |",
        f"| Seat-Balanced Empirical Bayes (`shrink_payoff_matrix_seat_balanced_eb_py`) | {synth['rmse_eb']*100:.2f}% | {synth['pw_eb']*100:.2f}% | {synth['rho_eb']:.3f} |",
        f"| **Home-Advantage Bradley-Terry MM (`solve_home_advantage_bt_mm_py`)** | **{synth['rmse_bt']*100:.2f}%** | **{synth['pw_bt']*100:.2f}%** | **{synth['rho_bt']:.3f}** |",
        "",
        f"- **BT-MM Mirror First-Player WR Recovery MAE**: `{synth['gamma_p0_mae']*100:.2f}%`",
        f"- **RMSE Reduction vs Naive WR (BT-MM)**: `{(1.0 - synth['rmse_bt']/max(1e-9, synth['rmse_naive']))*100:.1f}%`",
        "",
    ]

    out_md.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote external benchmark report to {out_md}")
    print(
        f"[Summary] Real-Solver Confounded Stress Test ({int(synth['trials'])} trials): "
        f"RMSE Naive={synth['rmse_naive']*100:.2f}% -> EB={synth['rmse_eb']*100:.2f}% -> BT-MM={synth['rmse_bt']*100:.2f}% | "
        f"Spearman rho: Naive={synth['rho_naive']:.3f} -> EB={synth['rho_eb']:.3f} -> BT-MM={synth['rho_bt']:.3f}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
