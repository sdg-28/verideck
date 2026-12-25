#!/usr/bin/env python3
"""
VeriDeck v3.7.0 Multi-Seed Gate Calibration & Component Ablation Benchmark.

Empirically measures Recall, False Positive Rate (with 95% Wilson CI), and per-bug-class
detection power across multiple independent random seeds and 6 heterogeneous scenarios
(compiled C++20 2D Arena + Python Two-Lane LoCM-1.2), comparing 4 strictly paired gate
ablation variants on identical (baseline, patched) MAP-Elites + PSRO snapshots:

  1. V0_IntraOnly      : Intra-version Red-Team PSRO + CRN seat/OTK/entropy only (NO Cross-Version)
  2. V1_CV_Mirror      : + Cross-Version Counterfactual, but self-mirror opponents allowed
  3. V2_CV_DiffOnly    : + Non-mirror conditioning, but Stage-2a sorts by raw `diff` only & ignores MAP-Elites archive
  4. V3_VeriDeck_Full  : Full v3.7.0 Gate (Non-Mirror + Conjunction min(wr-0.5, diff) + Full MAP-Elites Archive)

Outputs `benchmarks/GATE_ABLATION_REPORT.md` (Markdown + publication-ready LaTeX table).
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))

import external_sim_bridge as esb  # noqa: E402


@dataclass(frozen=True)
class BenchScenario:
    sid: str
    label: str
    is_bug: bool
    base_cmd: List[str]
    pat_cmd: List[str]


def _find_arena_bin() -> Path:
    for c in (
        REPO_ROOT / "build" / "Release" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo",
    ):
        if c.exists():
            return c.resolve()
    raise FileNotFoundError("verideck_cpp_arena_demo binary not found; build with CMake first.")


def build_scenarios() -> List[BenchScenario]:
    arena = str(_find_arena_bin())
    locm = str(REPO_ROOT / "examples" / "locm_stdio_server.py")
    py = sys.executable
    return [
        BenchScenario(
            "cpp_clean", "C++20 Arena: Clean Control", False,
            [arena, "--label", "CppArena_v1.0", "--sniper-chrono-mult", "1.05"],
            [arena, "--label", "CppArena_v1.0_noop", "--sniper-chrono-mult", "1.05"],
        ),
        BenchScenario(
            "cpp_synergy", "C++20 Arena: Mirror-Collapse Synergy (2.35x)", True,
            [arena, "--label", "CppArena_v1.0", "--sniper-chrono-mult", "1.05"],
            [arena, "--label", "CppArena_v1.1_syn", "--sniper-chrono-mult", "2.35"],
        ),
        BenchScenario(
            "cpp_seat_skew", "C++20 Arena: First-Player Skew (+0.35)", True,
            [arena, "--label", "CppArena_v1.0", "--p0-speed-bonus", "0.0"],
            [arena, "--label", "CppArena_v1.1_p0", "--p0-speed-bonus", "0.35"],
        ),
        BenchScenario(
            "locm_clean", "LoCM-1.2: Benign Minor Buff (+1 HP Guard)", False,
            [py, locm, "--serve", "--variant", "baseline"],
            [py, locm, "--serve", "--variant", "clean_patch"],
        ),
        BenchScenario(
            "locm_item", "LoCM-1.2: Green-Item Snowball", True,
            [py, locm, "--serve", "--variant", "baseline"],
            [py, locm, "--serve", "--variant", "broken_item"],
        ),
        BenchScenario(
            "locm_burn", "LoCM-1.2: Niche Blue-Item Burn OTK", True,
            [py, locm, "--serve", "--variant", "baseline"],
            [py, locm, "--serve", "--variant", "broken_burn"],
        ),
    ]


VARIANTS: List[Tuple[str, str, esb.GateAblationConfig]] = [
    (
        "V0_IntraOnly",
        "Intra-Version Only (No Cross-Version)",
        esb.GateAblationConfig(enable_cross_version=False, enable_non_mirror=False, use_conjunction_stage2a=False, screen_map_elites_archive=False),
    ),
    (
        "V1_CV_Mirror",
        "Cross-Version (Mirror Allowed, No Archive)",
        esb.GateAblationConfig(enable_cross_version=True, enable_non_mirror=False, use_conjunction_stage2a=False, screen_map_elites_archive=False),
    ),
    (
        "V2_CV_DiffOnly",
        "Non-Mirror CV (Diff-Only Stage-2a, No Archive)",
        esb.GateAblationConfig(enable_cross_version=True, enable_non_mirror=True, use_conjunction_stage2a=False, screen_map_elites_archive=False),
    ),
    (
        "V3_VeriDeck_Full",
        "VeriDeck v3.7.0 Full Gate (Non-Mirror + Conjunction + Archive)",
        esb.GateAblationConfig(enable_cross_version=True, enable_non_mirror=True, use_conjunction_stage2a=True, screen_map_elites_archive=True),
    ),
]


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.7.0 Multi-Seed Gate Calibration & Component Ablation Benchmark")
    ap.add_argument("--seeds", type=int, default=5, help="Number of independent random seeds per scenario")
    ap.add_argument("--base-seed", type=int, default=37100)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default=str(REPO_ROOT / "benchmarks" / "GATE_ABLATION_REPORT.md"))
    args = ap.parse_args()

    workers = max(1, int(args.workers))
    n_seeds = max(1, int(args.seeds))
    seeds = [args.base_seed + i * 101 for i in range(n_seeds)]
    scenarios = build_scenarios()

    # Stats: variant_id -> scenario_id -> [flagged_count, total_count]
    counts: Dict[str, Dict[str, List[int]]] = {
        vid: {sc.sid: [0, 0] for sc in scenarios} for vid, _, _ in VARIANTS
    }

    t0 = time.perf_counter()
    print(f"[GateAblation v3.7.0] Running {len(scenarios)} scenarios × {n_seeds} seeds × {len(VARIANTS)} paired variants (workers={workers})...")

    for sc in scenarios:
        with esb.SubprocessSimPool(sc.base_cmd, num_workers=workers) as base_sim, \
             esb.SubprocessSimPool(sc.pat_cmd, num_workers=workers) as pat_sim:
            for sd in seeds:
                cfg = esb.BridgeConfig(
                    pop_size=16,
                    generations=5,
                    eval_pairs_per_ind=3,
                    top_meta_k=5,
                    matrix_pairs_per_matchup=6,
                    psro_rounds=2,
                    red_pop_size=16,
                    red_generations=5,
                    stage2a_val_pairs=6,
                    holdout_pairs=16,
                    crn_seat_pairs=40,
                    seed=sd,
                )
                # Compute identical baseline & patched snapshots ONCE per (scenario, seed) for exact paired ablation
                base_snap = esb.evaluate_external_snapshot(base_sim, cfg, sd)
                pat_snap = esb.evaluate_external_snapshot(pat_sim, cfg, sd)

                for vid, _, ab_cfg in VARIANTS:
                    rep = esb.run_external_patch_gate(
                        base_sim,
                        pat_sim,
                        cfg=cfg,
                        patch_label=sc.sid,
                        cached_base=base_snap,
                        cached_pat=pat_snap,
                        ablation=ab_cfg,
                    )
                    flagged = not bool(rep["gate_passed"])
                    counts[vid][sc.sid][0] += int(flagged)
                    counts[vid][sc.sid][1] += 1
        row_str = " | ".join(
            f"{vid}={counts[vid][sc.sid][0]}/{counts[vid][sc.sid][1]}" for vid, _, _ in VARIANTS
        )
        print(f"  [{sc.sid:13s}] ({'BUG ' if sc.is_bug else 'CTRL'}) {row_str}")

    elapsed_s = time.perf_counter() - t0
    bug_sids = [sc.sid for sc in scenarios if sc.is_bug]
    ctrl_sids = [sc.sid for sc in scenarios if not sc.is_bug]

    summary_rows: List[Dict[str, Any]] = []
    for vid, vlabel, _ in VARIANTS:
        tp = sum(counts[vid][s][0] for s in bug_sids)
        n_bug = sum(counts[vid][s][1] for s in bug_sids)
        fp = sum(counts[vid][s][0] for s in ctrl_sids)
        n_ctrl = sum(counts[vid][s][1] for s in ctrl_sids)
        rec = tp / max(1, n_bug)
        rec_lo, rec_hi = esb.wilson_ci_95(tp, n_bug)
        fpr = fp / max(1, n_ctrl)
        fpr_lo, fpr_hi = esb.wilson_ci_95(fp, n_ctrl)
        summary_rows.append({
            "vid": vid, "label": vlabel,
            "tp": tp, "n_bug": n_bug, "rec": rec, "rec_lo": rec_lo, "rec_hi": rec_hi,
            "fp": fp, "n_ctrl": n_ctrl, "fpr": fpr, "fpr_lo": fpr_lo, "fpr_hi": fpr_hi,
        })

    md: List[str] = [
        "# VeriDeck v3.7.0 Multi-Seed Gate Calibration & Component Ablation Report",
        "",
        f"- **Design**: Strictly paired CRN ablation across **{n_seeds} independent random seeds** × **{len(scenarios)} scenarios** (`{len(bug_sids)}` planted bugs + `{len(ctrl_sids)}` clean controls = `{len(scenarios)*n_seeds}` runs per variant, **`{len(scenarios)*n_seeds*len(VARIANTS)}` total gate evaluations** in `{elapsed_s:.2f}s`, `workers={workers}`).",
        "- **Engines Tested**: Compiled standalone C++20 2D Tactical Arena (`verideck_cpp_arena_demo`) + Two-Lane LoCM-1.2 Headless Card Server (`examples/locm_stdio_server.py`).",
        "",
        "## 1. Overall Recall & False Positive Rate Calibration (95% Wilson CI)",
        "",
        "| Gate Variant | Bug Recall (TPR) | 95% Wilson CI | Control FPR | 95% Wilson CI |",
        "| :--- | ---: | :---: | ---: | :---: |",
    ]
    for r in summary_rows:
        bold = "**" if r["vid"] == "V3_VeriDeck_Full" else ""
        md.append(
            f"| {bold}{r['label']}{bold} | {bold}{r['tp']}/{r['n_bug']} ({r['rec']*100:.1f}%){bold} | "
            f"`[{r['rec_lo']*100:.1f}%, {r['rec_hi']*100:.1f}%]` | "
            f"{bold}{r['fp']}/{r['n_ctrl']} ({r['fpr']*100:.1f}%){bold} | "
            f"`[{r['fpr_lo']*100:.1f}%, {r['fpr_hi']*100:.1f}%]` |"
        )

    md += [
        "",
        "## 2. Per-Scenario Flag Rate Breakdown (Flagged / Seeds)",
        "",
        "| Scenario | Type | " + " | ".join(vid for vid, _, _ in VARIANTS) + " |",
        "| :--- | :---: | " + " | ".join("---:" for _ in VARIANTS) + " |",
    ]
    for sc in scenarios:
        cells = " | ".join(f"{counts[vid][sc.sid][0]}/{counts[vid][sc.sid][1]}" for vid, _, _ in VARIANTS)
        md.append(f"| `{sc.sid}` ({sc.label}) | {'BUG' if sc.is_bug else 'CTRL'} | {cells} |")

    md += [
        "",
        "## 3. Paper-Ready LaTeX Table",
        "",
        "```latex",
        r"\begin{table}[t]",
        r"\centering",
        rf"\caption{{Paired multi-seed gate component ablation across {len(scenarios)} scenarios and {n_seeds} independent seeds ({len(bug_sids)*n_seeds} bug trials, {len(ctrl_sids)*n_seeds} control trials).}}",
        r"\label{tab:verideck-gate-ablation}",
        r"\begin{tabular}{lcccc}",
        r"\toprule",
        r"Gate Variant & Recall (TPR) & 95\% CI & FPR & 95\% CI \\",
        r"\midrule",
    ]
    for r in summary_rows:
        lbl = r["label"].replace("&", r"\&").replace("_", r"\_")
        md.append(
            f"{lbl} & {r['rec']*100:.1f}\\% ({r['tp']}/{r['n_bug']}) & "
            f"[{r['rec_lo']*100:.1f}\\%, {r['rec_hi']*100:.1f}\\%] & "
            f"{r['fpr']*100:.1f}\\% ({r['fp']}/{r['n_ctrl']}) & "
            f"[{r['fpr_lo']*100:.1f}\\%, {r['fpr_hi']*100:.1f}\\%] \\\\"
        )
    md += [
        r"\bottomrule",
        r"\end{tabular}",
        r"\end{table}",
        "```",
        "",
    ]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(md), encoding="utf-8")

    full_r = summary_rows[-1]
    intra_r = summary_rows[0]
    print(
        f"\n[GateAblation Summary] Full Gate: Recall={full_r['tp']}/{full_r['n_bug']} ({full_r['rec']*100:.1f}%), "
        f"FPR={full_r['fp']}/{full_r['n_ctrl']} ({full_r['fpr']*100:.1f}%) vs "
        f"IntraOnly Recall={intra_r['tp']}/{intra_r['n_bug']} ({intra_r['rec']*100:.1f}%) | {elapsed_s:.2f}s"
    )
    print(f"Report written to: {out_path.resolve()}")
    return 0 if (full_r["rec"] >= 0.90 and full_r["fpr"] <= 0.15) else 1


if __name__ == "__main__":
    raise SystemExit(main())
