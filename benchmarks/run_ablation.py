#!/usr/bin/env python3
"""
VeriDeck v3.0.2 Paper-Grade ISMCTS Component Ablation Runner.

Evaluates the individual and combined impact of VeriDeck's 4 ISMCTS enhancements:
  1. Tactical 1-Ply Rollout Policy (vs uniform random rollout)
  2. RAVE / GRAVE AMAF Rapid Value Estimation
  3. Opponent Hand Belief Determinization
  4. Same-Turn Warm-Start Subtree Reuse (Zero-Alloc Arena + stochastic_epoch guard)

Uses paired Common Random Numbers (CRN) seat-swapped A/B matches (`Full ISMCTS`
vs each ablated variant) across 6 heterogeneous card game rulesets (including
the new Yu-Gi-Oh! Speed Duel, Pokemon TCG, and Marvel Snap prototypes), and
generates `benchmarks/ABLATION_REPORT.md` with both Markdown and LaTeX tables.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

DEFAULT_RULESETS = [
    ("Core Duel", "rules/core_duel.card"),
    ("Hearthstone", "rules/experiments/exp_hearthstone.card"),
    ("Magic: The Gathering", "rules/experiments/exp_mtg.card"),
    ("Yu-Gi-Oh! Speed Duel", "rules/experiments/exp_yugioh_speed.card"),
    ("Pokemon TCG", "rules/experiments/exp_pokemon_tcg.card"),
    ("Aura Blitz (Snap-Inspired)", "rules/experiments/exp_marvel_snap.card"),
]

VARIANT_LABELS = {
    "no_tactical_rollout": "w/o Tactical Rollout",
    "no_rave_grave": "w/o RAVE/GRAVE",
    "no_belief_det": "w/o Belief Determinization",
    "no_subtree_reuse": "w/o Subtree Reuse",
    "vanilla_ismcts": "Vanilla ISMCTS (All 4 OFF)",
}


def run_ablation(
    cli_path: Path,
    repo_root: Path,
    games: int,
    iters: int,
    threads: int,
    seed: int,
    out_md: Path,
) -> None:
    tmp_dir = out_md.parent / "_tmp_ablation"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    all_results: List[Dict[str, Any]] = []
    for idx, (label, rel_rules) in enumerate(DEFAULT_RULESETS):
        rules_file = repo_root / rel_rules
        out_json = tmp_dir / f"ablation_{idx}.json"
        cmd = [
            str(cli_path),
            "--rules", str(rules_file),
            "--ablate-mcts",
            "--games", str(games),
            "--iterations", str(iters),
            "--threads", str(threads),
            "--seed", str(seed + idx * 1009),
            "--out", str(out_json),
        ]
        print(f"[Ablation {idx + 1}/{len(DEFAULT_RULESETS)}] {label} ({rel_rules})...")
        proc = subprocess.run(cmd, cwd=str(repo_root), capture_output=True, text=True, check=True)
        print(proc.stdout.strip())
        data = json.loads(out_json.read_text(encoding="utf-8"))
        data["label"] = label
        data["rules"] = rel_rules
        all_results.append(data)

    variant_keys = list(VARIANT_LABELS.keys())
    agg: Dict[str, Dict[str, float]] = {}
    for vk in variant_keys:
        wrs, zs, ds, trs = [], [], [], []
        for res in all_results:
            for v in res["variants"]:
                if v["name"] == vk:
                    wrs.append(v["full_wr"])
                    zs.append(v["z_score"])
                    ds.append(v["cohens_d"])
                    trs.append(v["time_ratio"])
        n = max(1, len(wrs))
        agg[vk] = {
            "mean_wr": sum(wrs) / n,
            "mean_z": sum(zs) / n,
            "mean_d": sum(ds) / n,
            "mean_time_ratio": sum(trs) / n,
        }

    lines: List[str] = [
        "# VeriDeck v3.0.1 ISMCTS Component Ablation Report",
        "",
        "- **Protocol**: Paired Common Random Numbers (CRN), seat-swapped A/B matches (`Full ISMCTS` vs ablated variant)",
        f"- **Budget**: `{games}` games per variant (`{max(10, games // 2)}` paired deck-seed trials), `{iters}` ISMCTS iterations/move, `{threads}` threads, base seed `{seed}` across `{len(DEFAULT_RULESETS)}` heterogeneous games",
        "- **Interpretation**: `Full WR > 50%` indicates the removed component contributes positive playing strength; `Time Ratio > 1.00x` indicates `Full ISMCTS` is faster than the ablated variant.",
        "",
        f"## 1. Cross-Ruleset Summary (Mean Across {len(DEFAULT_RULESETS)} Heterogeneous Games)",
        "",
        "| Ablated Variant (Full vs Variant) | Mean Full WR | Mean Paired z | Mean Cohen's d | Mean Time Ratio (Var/Full) |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for vk in variant_keys:
        a = agg[vk]
        lines.append(
            f"| {VARIANT_LABELS[vk]} | **{a['mean_wr']*100:.1f}%** | {a['mean_z']:+.2f} | {a['mean_d']:+.2f} | {a['mean_time_ratio']:.2f}x |"
        )

    lines += ["", "## 2. Per-Ruleset Paired CRN Breakdown", ""]
    for res in all_results:
        lines.append(f"### {res['label']} (`{res['rules']}`)")
        lines.append("")
        lines.append("| Variant | Full WR (95% Paired CI) | Paired SE | z-score | Cohen's d | W/D/L | Time Ratio |")
        lines.append("| :--- | ---: | ---: | ---: | ---: | :---: | ---: |")
        for v in res["variants"]:
            lbl = VARIANT_LABELS.get(v["name"], v["name"])
            lines.append(
                f"| {lbl} | {v['full_wr']*100:.1f}% [{v['ci_low']*100:.1f}%, {v['ci_high']*100:.1f}%] "
                f"| {v['paired_se']*100:.2f}% | {v['z_score']:+.2f} | {v['cohens_d']:+.2f} "
                f"| {v['full_wins']}/{v['draws']}/{v['var_wins']} | {v['time_ratio']:.2f}x |"
            )
        lines.append("")

    lines += [
        "## 3. Publication-Ready LaTeX Table",
        "",
        "```latex",
        r"\begin{table}[t]",
        r"\centering",
        f"\\caption{{Paired CRN Component Ablation of VeriDeck v3.0.1 ISMCTS across {len(DEFAULT_RULESETS)} Heterogeneous Card Game Rulesets.}}",
        r"\label{tab:verideck-ablation}",
        r"\begin{tabular}{lcccc}",
        r"\toprule",
        r"Ablated Variant (Full vs.\ Variant) & Mean Full WR & Mean $z$ & Mean $d$ & Time Ratio \\",
        r"\midrule",
    ]
    for vk in variant_keys:
        a = agg[vk]
        tex_lbl = VARIANT_LABELS[vk].replace("&", r"\&")
        lines.append(
            f"{tex_lbl} & {a['mean_wr']*100:.1f}\\% & {a['mean_z']:+.2f} & {a['mean_d']:+.2f} & {a['mean_time_ratio']:.2f}$\\times$ \\\\"
        )
    lines += [
        r"\bottomrule",
        r"\end{tabular}",
        r"\end{table}",
        "```",
        "",
    ]

    out_md.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote ablation report to {out_md}")


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.0.1 ISMCTS Ablation Suite")
    ap.add_argument("--cli", default="build/verideck_cli", help="Path to verideck_cli")
    ap.add_argument("--games", type=int, default=40, help="Games per variant per ruleset")
    ap.add_argument("--iters", type=int, default=25, help="ISMCTS iterations per move")
    ap.add_argument("--threads", type=int, default=4, help="Worker threads")
    ap.add_argument("--seed", type=int, default=30001, help="Base RNG seed")
    ap.add_argument("--out", default="benchmarks/ABLATION_REPORT.md", help="Output Markdown path")
    args = ap.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    cli_path = Path(args.cli)
    if not cli_path.is_absolute():
        cli_path = repo_root / cli_path
    out_md = Path(args.out)
    if not out_md.is_absolute():
        out_md = repo_root / out_md

    run_ablation(cli_path, repo_root, args.games, args.iters, args.threads, args.seed, out_md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
