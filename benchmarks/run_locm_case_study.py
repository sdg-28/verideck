#!/usr/bin/env python3
"""
VeriDeck v3.5.0 Real-Genre External Case Study Benchmark: Two-Lane LoCM-1.2 over JSON-Stdio.

Evaluates VeriDeck's SubprocessSimAdapter + MAP-Elites + Red-Team PSRO +
Cross-Version Counterfactual CI Gate on an external two-lane tactical card
battler (LoCM-1.2 mechanics: 2 lanes, 6 keywords B/C/D/G/L/W, Green/Red/Blue
items) across 4 patch scenarios (1 clean control + 3 distinct balance regressions):
  1. clean_patch   : Iron Sentinel 3-cost 2/5 -> 2/6 Guard (Expected: PASS)
  2. broken_item   : Vampiric Steel green item 4->1 cost +4/+3 BCDW (Expected: FAIL)
  3. broken_guard  : Valkyrie Guard 4->2 cost 4/8 DGLW wall (Expected: FAIL)
  4. broken_burn   : Arcane Flare blue item 2->1 cost -4/-6 + draw 1 (Expected: FAIL)

Outputs:
  - benchmarks/LOCM_CASE_STUDY_REPORT.md (Markdown + publication-ready LaTeX table)
  - Optional interactive Balance Workbench HTML on the broken_item witness
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))

from external_sim_bridge import (  # noqa: E402
    BridgeConfig,
    GateThresholds,
    SubprocessSimPool,
    run_external_patch_gate,
)
from workbench_generator import build_workbench_html  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.5.0 Two-Lane LoCM-1.2 External Case Study Benchmark")
    ap.add_argument("--seed", type=int, default=34100)
    ap.add_argument("--workers", type=int, default=4, help="SubprocessSimPool worker count (>=1)")
    ap.add_argument("--out", default=str(REPO_ROOT / "benchmarks" / "LOCM_CASE_STUDY_REPORT.md"))
    ap.add_argument("--out-workbench", default=None, help="Optional interactive HTML workbench path for broken_item")
    args = ap.parse_args()
    workers = max(1, int(args.workers))

    server_script = str(REPO_ROOT / "examples" / "locm_stdio_server.py")
    scenarios = [
        ("clean_patch",  "Control: Iron Sentinel +1 HP (2/5 -> 2/6 Guard)", True),
        ("broken_item",  "Bug 1: Vampiric Steel Green Item Snowball (4->1 cost, +4/+3 BCDW)", False),
        ("broken_guard", "Bug 2: Valkyrie Guard Wall Regression (4->2 cost, 4/8 DGLW)", False),
        ("broken_burn",  "Bug 3: Arcane Flare Blue-Item Burn OTK (2->1 cost, -4/-6 + draw)", False),
    ]

    cfg = BridgeConfig(
        pop_size=18,
        generations=5,
        eval_pairs_per_ind=3,
        top_meta_k=5,
        matrix_pairs_per_matchup=6,
        psro_rounds=2,
        red_pop_size=16,
        red_generations=5,
        stage2a_val_pairs=6,
        holdout_pairs=16,
        seed=args.seed,
    )
    th = GateThresholds()

    t0 = time.perf_counter()
    rows: List[Dict[str, Any]] = []
    broken_item_report: Dict[str, Any] | None = None

    for idx, (variant, desc, expected_pass) in enumerate(scenarios):
        sc_cfg = BridgeConfig(**{**cfg.__dict__, "seed": args.seed + idx * 101})
        with SubprocessSimPool([sys.executable, server_script, "--serve", "--variant", "baseline"], num_workers=workers) as base_sim, \
             SubprocessSimPool([sys.executable, server_script, "--serve", "--variant", variant], num_workers=workers) as pat_sim:
            rep = run_external_patch_gate(base_sim, pat_sim, sc_cfg, th, patch_label=f"locm_{variant}")
        passed = bool(rep["gate_passed"])
        matched = (passed == expected_pass)
        cv = rep["cross_version"]
        rows.append({
            "variant": variant,
            "desc": desc,
            "expected": "PASS" if expected_pass else "FAIL",
            "actual": "PASS" if passed else "FAIL",
            "match": matched,
            "cv_wr": float(cv["br_wr"]),
            "cv_base": float(cv["base_wr"]),
            "cv_delta": float(cv["causal_delta"]),
            "cv_z": float(cv["diff_z"]),
            "entropy_b": float(rep["baseline"]["norm_entropy"]),
            "entropy_p": float(rep["patched"]["norm_entropy"]),
            "witness_turns": int(rep["patched"]["witness"].get("turns", 0)),
            "elapsed_s": float(rep["elapsed_s"]),
            "reasons": rep["gate_reasons"],
        })
        if variant == "broken_item":
            broken_item_report = rep
        print(
            f"[{idx+1}/{len(scenarios)}] {variant:13s} | Exp={'PASS' if expected_pass else 'FAIL'} "
            f"Act={'PASS' if passed else 'FAIL'} ({'OK' if matched else 'MISMATCH'}) | "
            f"CrossVer={cv['br_wr']*100:5.1f}% vs {cv['base_wr']*100:5.1f}% "
            f"({cv['causal_delta']*100:+5.1f}%, z={cv['diff_z']:5.2f}) | {rep['elapsed_s']:.2f}s"
        )

    total_s = time.perf_counter() - t0
    bugs = [r for r in rows if r["expected"] == "FAIL"]
    ctrls = [r for r in rows if r["expected"] == "PASS"]
    tp = sum(1 for r in bugs if r["actual"] == "FAIL")
    fp = sum(1 for r in ctrls if r["actual"] == "FAIL")
    recall = tp / max(1, len(bugs))
    fpr = fp / max(1, len(ctrls))

    md = [
        "# VeriDeck v3.5.0 External Two-Lane LoCM-1.2 Case Study Benchmark",
        "",
        f"- **Protocol**: Cross-language persistent JSON-Lines `SubprocessSimPool` (`workers={workers}`) driving an external Two-Lane LoCM-1.2 combat server (`examples/locm_stdio_server.py`, 2 lanes, 6 keywords `B/C/D/G/L/W`, Green/Red/Blue items, 24-card pool, 10-slot decks with up to 2 copies) with **zero changes to VeriDeck's core**.",
        f"- **Summary**: Bug Recall = **{tp}/{len(bugs)} ({recall*100:.1f}%)** | Control FPR = **{fp}/{len(ctrls)} ({fpr*100:.1f}%)** | Total Wall Time = **`{total_s:.2f}s`** (`workers={workers}`)",
        "",
        "| Scenario | Expected | Actual | Match | Cross-Ver WR vs Base | Causal ΔWR ($z$) | Meta Entropy | Witness Turns | Time |",
        "| :--- | :---: | :---: | :---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        md.append(
            f"| `{r['variant']}` ({r['desc']}) | {r['expected']} | **{r['actual']}** | "
            f"{'PASS' if r['match'] else 'FAIL'} | {r['cv_wr']*100:.1f}% vs {r['cv_base']*100:.1f}% | "
            f"{r['cv_delta']*100:+.1f}% (z={r['cv_z']:.2f}) | {r['entropy_b']:.2f}->{r['entropy_p']:.2f} | "
            f"{r['witness_turns']}T | {r['elapsed_s']:.2f}s |"
        )
    md += [
        "",
        "## Publication-Ready LaTeX Table",
        "",
        "```latex",
        r"\begin{table}[t]",
        r"\centering",
        r"\caption{VeriDeck v3.5.0 Zero-Core-Modification External Case Study on a Two-Lane LoCM-1.2 Headless Server via JSON-Stdio.}",
        r"\label{tab:verideck-locm-case-study}",
        r"\begin{tabular}{lccccc}",
        r"\toprule",
        r"Scenario & Expected & Verdict & Cross-Ver WR & Causal $\Delta$ ($z$) & Time \\",
        r"\midrule",
    ]
    for r in rows:
        tex_var = r["variant"].replace("_", r"\_")
        md.append(
            f"\\texttt{{{tex_var}}} & {r['expected']} & {r['actual']} & "
            f"{r['cv_wr']*100:.1f}\\% vs {r['cv_base']*100:.1f}\\% & "
            f"{r['cv_delta']*100:+.1f}\\% ({r['cv_z']:.2f}) & {r['elapsed_s']:.2f}s \\\\"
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
    print(f"\nReport written to: {out_path.resolve()} (Recall={recall*100:.1f}%, FPR={fpr*100:.1f}%)")

    if args.out_workbench and broken_item_report is not None:
        wb_html = build_workbench_html(broken_item_report, [], [], title="Two-Lane LoCM-1.2 Case Study")
        wb_path = Path(args.out_workbench)
        wb_path.parent.mkdir(parents=True, exist_ok=True)
        wb_path.write_text(wb_html, encoding="utf-8")
        print(f"Interactive workbench written to: {wb_path.resolve()}")

    return 0 if all(r["match"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
