#!/usr/bin/env python3
"""
VeriDeck v3.7.1 Cross-Rule Heuristic Auto-Distiller (Zero PyTorch, Pure SciPy).

Workflow:
  1. Run `verideck_cli --export-heuristic-data <csv>` to sample 12-dim symmetric
     state features + terminal outcomes from IS-MCTS self-play.
  2. Split strictly by `match_id` (80% train / 20% validation) to prevent intra-match leakage.
  3. Apply match-equal sample weights (1 / (M_train * c_match)) so long control
     matches do not outweigh fast aggro matches, and fit non-negative (w_i >= 0)
     L2-regularized logistic regression shrunk toward W0 via SciPy L-BFGS-B.
  4. Verify distilled weights on a disjoint seed via frozen-weight paired CRN A/B
     (`verideck_cli --compare-weights <out>`).
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

FEATURE_NAMES = [
    "hero_hp_norm",
    "armor_norm",
    "hand_size",
    "active_mana",
    "spell_mana",
    "evolve_points",
    "bonus_coin",
    "excess_ramp",
    "board_atk",
    "board_hp",
    "board_keywords_and_aura",
    "active_secrets",
]

DEFAULT_PRIOR_W = np.array(
    [1.5, 0.9, 1.8, 0.25, 0.20, 1.4, 1.2, 2.2, 2.2, 1.6, 1.0, 1.6],
    dtype=np.float64,
)
DEFAULT_SCALE = 0.12


def load_dataset(csv_path: str):
    match_ids = []
    X_rows = []
    y_rows = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            match_ids.append(int(row["match_id"]))
            X_rows.append([float(row[f"f{k}"]) for k in range(12)])
            y_rows.append(int(row["label"]))
    if not X_rows:
        raise RuntimeError(f"No samples found in {csv_path}")
    return (
        np.asarray(match_ids, dtype=np.int64),
        np.asarray(X_rows, dtype=np.float64),
        np.asarray(y_rows, dtype=np.float64),
    )


def sigmoid(z: np.ndarray) -> np.ndarray:
    z_clip = np.clip(z, -40.0, 40.0)
    return 1.0 / (1.0 + np.exp(-z_clip))


def compute_match_equal_weights(match_ids: np.ndarray) -> np.ndarray:
    _, inv, counts = np.unique(match_ids, return_inverse=True, return_counts=True)
    n_matches = float(len(counts))
    return 1.0 / (n_matches * counts[inv].astype(np.float64))


def log_loss(
    w: np.ndarray,
    X: np.ndarray,
    y: np.ndarray,
    scale: float,
    sample_weight: np.ndarray | None = None,
) -> float:
    logits = (X @ w) * scale
    # Numerically stable binary cross-entropy: log(1 + exp(z)) - y * z
    per_sample = np.logaddexp(0.0, logits) - y * logits
    if sample_weight is not None:
        return float(np.dot(sample_weight, per_sample))
    return float(np.mean(per_sample))


def roc_auc(scores: np.ndarray, y: np.ndarray) -> float:
    pos = y > 0.5
    n_pos = int(np.sum(pos))
    n_neg = int(len(y) - n_pos)
    if n_pos == 0 or n_neg == 0:
        return 0.5
    order = np.argsort(scores, kind="mergesort")
    ranks = np.empty_like(order, dtype=np.float64)
    sorted_s = scores[order]
    # Average ranks for ties
    i = 0
    n = len(scores)
    while i < n:
        j = i + 1
        while j < n and sorted_s[j] == sorted_s[i]:
            j += 1
        avg_rank = 0.5 * (i + j - 1) + 1.0
        ranks[order[i:j]] = avg_rank
        i = j
    sum_pos_ranks = float(np.sum(ranks[pos]))
    return (sum_pos_ranks - n_pos * (n_pos + 1) / 2.0) / float(n_pos * n_neg)


def fit_nonneg_logistic(
    X_train: np.ndarray,
    y_train: np.ndarray,
    sample_weight: np.ndarray,
    w_prior: np.ndarray,
    scale: float,
    l2_prior: float,
):
    def loss_and_grad(w: np.ndarray):
        logits = (X_train @ w) * scale
        probs = sigmoid(logits)
        bce = float(np.dot(sample_weight, np.logaddexp(0.0, logits) - y_train * logits))
        diff = w - w_prior
        reg = 0.5 * l2_prior * float(np.dot(diff, diff))
        grad = scale * (X_train.T @ (sample_weight * (probs - y_train))) + l2_prior * diff
        return float(bce + reg), grad

    bounds = [(0.0, 10.0)] * len(w_prior)
    res = minimize(
        loss_and_grad,
        w_prior.copy(),
        method="L-BFGS-B",
        jac=True,
        bounds=bounds,
        options={"maxiter": 500, "ftol": 1e-10},
    )
    if not res.success:
        print(f"[Warn] L-BFGS-B exited with message: {res.message}", file=sys.stderr)
    return np.clip(res.x, 0.0, 10.0)


def main():
    parser = argparse.ArgumentParser(description="VeriDeck v3.7.1 Cross-Rule Heuristic Auto-Distiller")
    parser.add_argument("--cli", default="build/verideck_cli", help="Path to verideck_cli binary")
    parser.add_argument("--rules", default="rules/core_duel.card", help="DSL ruleset file")
    parser.add_argument("--out", default="distilled_weights.json", help="Output weights JSON path")
    parser.add_argument("--games", type=int, default=200, help="Self-play matches for feature export")
    parser.add_argument("--iterations", type=int, default=40, help="IS-MCTS iterations for sampling")
    parser.add_argument("--ab-games", type=int, default=120, help="CRN mirror A/B verification games")
    parser.add_argument("--ab-iterations", type=int, default=40, help="IS-MCTS iterations for A/B gate")
    parser.add_argument("--deck-size", type=int, default=20, help="Deck size")
    parser.add_argument("--threads", type=int, default=4, help="Worker threads")
    parser.add_argument("--seed", type=int, default=202625, help="Base RNG seed")
    parser.add_argument("--l2-prior", type=float, default=0.05, help="L2 shrinkage toward default prior")
    parser.add_argument("--csv", default="", help="Optional pre-exported CSV to skip sampling")
    parser.add_argument("--skip-ab", action="store_true", help="Skip CRN A/B verification step")
    args = parser.parse_args()

    tmp_csv = None
    csv_path = args.csv
    if not csv_path:
        fd, tmp_csv = tempfile.mkstemp(prefix="verideck_heur_", suffix=".csv")
        os.close(fd)
        csv_path = tmp_csv
        cmd_export = [
            args.cli,
            "--rules", args.rules,
            "--export-heuristic-data", csv_path,
            "--games", str(args.games),
            "--iterations", str(args.iterations),
            "--deck-size", str(args.deck_size),
            "--threads", str(args.threads),
            "--seed", str(args.seed),
        ]
        print(f"[Distill] Sampling self-play states: {' '.join(cmd_export)}")
        subprocess.run(cmd_export, check=True)

    try:
        match_ids, X, y = load_dataset(csv_path)
    finally:
        if tmp_csv and os.path.exists(tmp_csv):
            os.remove(tmp_csv)

    # Match-grouped 80/20 split to avoid intra-match leakage
    val_mask = (match_ids % 5) == 0
    if not np.any(val_mask) or np.all(val_mask):
        split_idx = max(1, int(len(y) * 0.8))
        train_mask = np.zeros(len(y), dtype=bool)
        train_mask[:split_idx] = True
        val_mask = ~train_mask
    else:
        train_mask = ~val_mask

    X_train, y_train, mid_train = X[train_mask], y[train_mask], match_ids[train_mask]
    X_val, y_val, mid_val = X[val_mask], y[val_mask], match_ids[val_mask]
    sw_train = compute_match_equal_weights(mid_train)
    sw_val = compute_match_equal_weights(mid_val)

    base_train_ll = log_loss(DEFAULT_PRIOR_W, X_train, y_train, DEFAULT_SCALE, sw_train)
    base_val_ll = log_loss(DEFAULT_PRIOR_W, X_val, y_val, DEFAULT_SCALE, sw_val)
    base_val_auc = roc_auc((X_val @ DEFAULT_PRIOR_W) * DEFAULT_SCALE, y_val)

    w_distilled = fit_nonneg_logistic(
        X_train, y_train, sw_train, DEFAULT_PRIOR_W, DEFAULT_SCALE, args.l2_prior
    )

    dist_train_ll = log_loss(w_distilled, X_train, y_train, DEFAULT_SCALE, sw_train)
    dist_val_ll = log_loss(w_distilled, X_val, y_val, DEFAULT_SCALE, sw_val)
    dist_val_auc = roc_auc((X_val @ w_distilled) * DEFAULT_SCALE, y_val)

    print(f"\n[Distill] Samples: total={len(y)} (train={len(y_train)}, val={len(y_val)}, match-equal weighted)")
    print(f"  Train LogLoss : {base_train_ll:.4f} -> {dist_train_ll:.4f} (delta={dist_train_ll - base_train_ll:+.4f})")
    print(f"  Val   LogLoss : {base_val_ll:.4f} -> {dist_val_ll:.4f} (delta={dist_val_ll - base_val_ll:+.4f})")
    print(f"  Val   ROC-AUC : {base_val_auc:.4f} -> {dist_val_auc:.4f} (delta={dist_val_auc - base_val_auc:+.4f})")
    print("\n  Feature Weights (Prior -> Distilled):")
    for name, wp, wd in zip(FEATURE_NAMES, DEFAULT_PRIOR_W, w_distilled):
        print(f"    {name:<24s}: {wp:6.3f} -> {wd:6.3f} ({wd - wp:+6.3f})")

    payload = {
        "version": "2.5.1",
        "rules_file": str(args.rules),
        "feature_names": FEATURE_NAMES,
        "weights": [round(float(v), 6) for v in w_distilled],
        "scale": DEFAULT_SCALE,
        "metrics": {
            "samples_total": int(len(y)),
            "samples_train": int(len(y_train)),
            "samples_val": int(len(y_val)),
            "prior_val_logloss": round(base_val_ll, 6),
            "distilled_val_logloss": round(dist_val_ll, 6),
            "prior_val_auc": round(base_val_auc, 6),
            "distilled_val_auc": round(dist_val_auc, 6),
        },
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"\n[Distill] Wrote distilled weights to {out_path}")

    if not args.skip_ab:
        ab_seed = args.seed + 99991
        cmd_ab = [
            args.cli,
            "--rules", args.rules,
            "--compare-weights", str(out_path),
            "--games", str(args.ab_games),
            "--iterations", str(args.ab_iterations),
            "--deck-size", str(args.deck_size),
            "--threads", str(args.threads),
            "--seed", str(ab_seed),
        ]
        print(f"\n[Distill] Running frozen-weight CRN mirror A/B gate (disjoint seed={ab_seed}):")
        res = subprocess.run(cmd_ab)
        if res.returncode != 0:
            print(f"[Distill] A/B gate returned exit code {res.returncode} (candidate did not beat baseline).", file=sys.stderr)
            sys.exit(res.returncode)


if __name__ == "__main__":
    main()
