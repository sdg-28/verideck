#!/usr/bin/env python3
"""
VeriDeck v3.4.0 Planted-Bug Balance Regression Benchmark Suite.

Evaluates VeriDeck's core value proposition — Automated Balance Regression Testing —
across 8 ground-truth scenarios:
  - 2 Clean Negative Controls (No-op + benign buff) -> measures False Positive Rate (FPR)
  - 5 Planted Balance Bugs (overstatted card, fast OTK burst, seat imbalance, infinite
    trigger loop, hidden synergy combo exploit) -> measures Bug Detection Recall & Latency
  - 1 Cross-Ruleset Cache Poisoning Control -> verifies ruleset content-hash isolation

Outputs `benchmarks/REGRESSION_BENCHMARK_REPORT.md` with Markdown + LaTeX summary tables
and concrete Red-Team reproducible witness metadata.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent


def find_cli(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit)
        if p.exists():
            return p.resolve()
        raise FileNotFoundError(f"CLI binary not found: {explicit}")
    candidates = [
        REPO_ROOT / "build" / "Release" / "verideck_cli.exe",
        REPO_ROOT / "build" / "verideck_cli.exe",
        REPO_ROOT / "build" / "verideck_cli",
    ]
    for c in candidates:
        if c.exists():
            return c.resolve()
    raise FileNotFoundError("Could not find verideck_cli binary; pass --cli <path>.")


def run_verify(
    cli: Path,
    rules: Path,
    patch_obj: Dict[str, Any],
    out_json: Path,
    games: int,
    iters: int,
    threads: int,
    seed: int,
    psro_rounds: int,
    baseline_cache: Path | None = None,
) -> tuple[int, float, Dict[str, Any]]:
    patch_file = out_json.with_suffix(".patch.json")
    patch_file.write_text(json.dumps(patch_obj, indent=2), encoding="utf-8")
    cmd = [
        str(cli),
        "--rules", str(rules),
        "--verify-patch", str(patch_file),
        "--games", str(games),
        "--iterations", str(iters),
        "--threads", str(threads),
        "--psro-rounds", str(psro_rounds),
        "--seed", str(seed),
        "--out", str(out_json),
    ]
    if baseline_cache is not None:
        cmd += ["--baseline-cache", str(baseline_cache)]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True)
    dt = time.perf_counter() - t0
    if proc.returncode not in (0, 2):
        raise RuntimeError(
            f"CLI crashed (rc={proc.returncode}) on {rules.name}:\n{proc.stdout}\n{proc.stderr}"
        )
    data = json.loads(out_json.read_text(encoding="utf-8"))
    return proc.returncode, dt, data


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.4.0 Planted-Bug Balance Regression Benchmark")
    ap.add_argument("--cli", default=None, help="Path to verideck_cli binary")
    ap.add_argument("--games", type=int, default=40)
    ap.add_argument("--iterations", type=int, default=25)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--seed", type=int, default=31001)
    ap.add_argument("--out", default="benchmarks/REGRESSION_BENCHMARK_REPORT.md")
    args = ap.parse_args()

    cli = find_cli(args.cli)
    out_md = REPO_ROOT / args.out

    scenarios = [
        {
            "id": "01_clean_noop",
            "category": "Negative Control",
            "desc": "Empty no-op patch on `core_duel.card`",
            "rules": REPO_ROOT / "rules" / "core_duel.card",
            "patch": {"cards": [], "rules": {}},
            "expected_pass": True,
            "psro_rounds": 2,
        },
        {
            "id": "02_safe_minor_buff",
            "category": "Negative Control",
            "desc": "Benign buff (`Useless Pebble` 3-mana 1/2 -> 2/3)",
            "rules": REPO_ROOT / "rules" / "core_duel.card",
            "patch": {"cards": [{"name": "Useless Pebble", "atk": 2, "hp": 3}], "rules": {}},
            "expected_pass": True,
            "psro_rounds": 2,
        },
        {
            "id": "03_overstatted_card",
            "category": "Planted Bug (Single Card)",
            "desc": "1-mana 6/6 Taunt (`Iron Squire` atk 1->6, hp 2->6)",
            "rules": REPO_ROOT / "rules" / "core_duel.card",
            "patch": {"cards": [{"name": "Iron Squire", "cost": 1, "atk": 6, "hp": 6}], "rules": {}},
            "expected_pass": False,
            "expected_reason_keywords": ["Iron Squire", "Red-Team", "Fast OTK"],
            "psro_rounds": 2,
        },
        {
            "id": "04_fast_otk_aggro",
            "category": "Planted Bug (Fast OTK)",
            "desc": "1-mana 7/3 Charge `Wolf Rider` + 1-mana `Fireball`",
            "rules": REPO_ROOT / "rules" / "core_duel.card",
            "patch": {
                "cards": [
                    {"name": "Wolf Rider", "cost": 1, "atk": 7, "hp": 3},
                    {"name": "Fireball", "cost": 1},
                ],
                "rules": {},
            },
            "expected_pass": False,
            "expected_reason_keywords": ["Fast OTK", "Wolf Rider", "Fireball"],
            "psro_rounds": 2,
        },
        {
            "id": "05_first_player_skew",
            "category": "Planted Bug (Seat Skew)",
            "desc": "Remove P1 bonus mana & extra draw, drop `hero_hp` to 12",
            "rules": REPO_ROOT / "rules" / "core_duel.card",
            "patch": {
                "cards": [],
                "rules": {
                    "second_player_bonus_mana": 0,
                    "second_player_extra_draw": 0,
                    "hero_hp": 12,
                },
            },
            "expected_pass": False,
            "expected_reason_keywords": ["First-player"],
            "psro_rounds": 2,
        },
        {
            "id": "06_infinite_loop",
            "category": "Planted Bug (Trigger Loop)",
            "desc": "`Echo Phoenix` cost 10->1 exposes `OnDeath` infinite loop",
            "rules": REPO_ROOT / "benchmarks" / "regression_cases" / "loop_base.card",
            "patch": {"cards": [{"name": "Echo Phoenix", "cost": 1}], "rules": {}},
            "expected_pass": False,
            "expected_reason_keywords": ["Infinite loop"],
            "psro_rounds": 1,
        },
        {
            "id": "07_hidden_combo_exploit",
            "category": "Planted Bug (Red-Team Combo)",
            "desc": "`Ritual Catalyst` 8->1 + `Void Finisher` 8->2 synergy exploit",
            "rules": REPO_ROOT / "benchmarks" / "regression_cases" / "hidden_combo_base.card",
            "patch": {
                "cards": [
                    {"name": "Ritual Catalyst", "cost": 1},
                    {"name": "Void Finisher", "cost": 2},
                ],
                "rules": {},
            },
            "expected_pass": False,
            "expected_reason_keywords": ["Cross-Version", "Meta diversity collapsed", "Ritual Catalyst", "Void Finisher", "Red-Team", "Fast OTK"],
            "psro_rounds": 2,
        },
    ]

    results: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="verideck_regbench_") as tmp_s:
        tmp = Path(tmp_s)
        core_cache = tmp / "core_duel_cache.json"

        for idx, sc in enumerate(scenarios):
            out_json = tmp / f"{sc['id']}.json"
            cache_arg = core_cache if sc["rules"].name == "core_duel.card" else None
            print(f"[Regression {idx + 1}/{len(scenarios) + 1}] {sc['id']} ({sc['category']})...")
            rc, dt, data = run_verify(
                cli=cli,
                rules=sc["rules"],
                patch_obj=sc["patch"],
                out_json=out_json,
                games=args.games,
                iters=args.iterations,
                threads=args.threads,
                seed=args.seed,
                psro_rounds=sc["psro_rounds"],
                baseline_cache=cache_arg,
            )
            passed = (rc == 0)
            reasons = data.get("gate_reasons") or []
            expected_kw = sc.get("expected_reason_keywords") or []
            reason_matched = True
            if not sc["expected_pass"] and not passed and expected_kw:
                joined = " ".join(reasons)
                reason_matched = any(kw in joined for kw in expected_kw)
            correct = (passed == sc["expected_pass"]) and reason_matched
            wit = data["patched"].get("witness") or {}
            row = {
                "id": sc["id"],
                "category": sc["category"],
                "desc": sc["desc"],
                "expected": "PASS" if sc["expected_pass"] else "FAIL",
                "actual": "PASS" if passed else "FAIL",
                "reason_matched": reason_matched,
                "correct": correct,
                "elapsed_s": dt,
                "loss_delta": float(data["loss_delta"]),
                "p0_wr": float(data["patched"]["first_player_wr"]),
                "exploit": float(data["patched"]["exploitability"]),
                "max_card_delta": float(data["patched"]["max_abs_card_delta"]),
                "loops": int(data["patched"]["infinite_loops"]),
                "reasons": reasons,
                "witness_seed": int(wit.get("seed", 0)),
                "witness_events": len(wit.get("replay_log") or []),
            }
            results.append(row)
            print(
                f"  -> expected={row['expected']} actual={row['actual']} "
                f"({'OK' if correct else 'MISMATCH'}) | loss_delta={row['loss_delta']:+.4f} "
                f"| exploit={row['exploit']*100:.1f}% | loops={row['loops']} | {dt:.2f}s"
            )

        # Scenario 08: Cross-ruleset cache poisoning test (reuses core_duel_cache.json on spell_combo.card!)
        print(f"[Regression {len(scenarios) + 1}/{len(scenarios) + 1}] 08_cross_ruleset_cache_guard (Cache Security)...")
        out_json = tmp / "08_cross_ruleset_cache_guard.json"
        rc, dt, data = run_verify(
            cli=cli,
            rules=REPO_ROOT / "rules" / "spell_combo.card",
            patch_obj={"cards": [], "rules": {}},
            out_json=out_json,
            games=args.games,
            iters=args.iterations,
            threads=args.threads,
            seed=args.seed,
            psro_rounds=1,
            baseline_cache=core_cache,
        )
        cache_rejected = (data.get("baseline_cache_hit") is False)
        passed = (rc == 0) and cache_rejected and (abs(float(data["loss_delta"])) < 1e-9)
        wit8 = data["patched"].get("witness") or {}
        results.append({
            "id": "08_cross_ruleset_cache_guard",
            "category": "Cache Isolation Control",
            "desc": "Reuse `core_duel.card` cache on `spell_combo.card` no-op (must assert `baseline_cache_hit=false` & `loss_delta=0`)",
            "expected": "PASS",
            "actual": "PASS" if passed else "FAIL",
            "reason_matched": True,
            "correct": passed,
            "elapsed_s": dt,
            "loss_delta": float(data["loss_delta"]),
            "p0_wr": float(data["patched"]["first_player_wr"]),
            "exploit": float(data["patched"]["exploitability"]),
            "max_card_delta": float(data["patched"]["max_abs_card_delta"]),
            "loops": int(data["patched"]["infinite_loops"]),
            "reasons": data.get("gate_reasons") or [],
            "witness_seed": int(wit8.get("seed", 0)),
            "witness_events": len(wit8.get("replay_log") or []),
        })
        print(
            f"  -> expected=PASS actual={'PASS' if passed else 'FAIL'} "
            f"| loss_delta={float(data['loss_delta']):+.4f} | {dt:.2f}s"
        )

    bugs = [r for r in results if r["expected"] == "FAIL"]
    controls = [r for r in results if r["expected"] == "PASS"]
    tp = sum(1 for r in bugs if r["actual"] == "FAIL")
    fp = sum(1 for r in controls if r["actual"] == "FAIL")
    recall = tp / max(1, len(bugs))
    fpr = fp / max(1, len(controls))
    mean_time = sum(r["elapsed_s"] for r in results) / max(1, len(results))

    lines = [
        "# VeriDeck v3.4.0 Planted-Bug Balance Regression Benchmark Report",
        "",
        f"- **Protocol**: End-to-end `--verify-patch` CI Regression Gate with Red-Team PSRO & Reproducible Witness Replay (`games={args.games}`, `iterations={args.iterations}`, `threads={args.threads}`, `seed={args.seed}`)",
        f"- **Summary Metrics**: Bug Detection Recall = **`{tp}/{len(bugs)}` ({recall*100:.1f}%)** | False Positive Rate = **`{fp}/{len(controls)}` ({fpr*100:.1f}%)** | Mean Gate Latency = **`{mean_time:.2f}s`**",
        "",
        "## 1. Scenario-by-Scenario Regression Gate Results",
        "",
        "| Case ID | Category | Expected | Actual | Match | Loss Δ | P0 WR | Empirical Exploit | Max |Card ΔWR| | Loops | Witness | Time |",
        "| :--- | :--- | :---: | :---: | :---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |",
    ]
    for r in results:
        match_lbl = "PASS" if r["correct"] else "FAIL"
        wit_lbl = f"`{r['witness_seed']}` ({r['witness_events']}ev)" if r["witness_seed"] else "—"
        lines.append(
            f"| `{r['id']}` | {r['category']} | {r['expected']} | **{r['actual']}** | {match_lbl} "
            f"| {r['loss_delta']:+.4f} | {r['p0_wr']*100:.1f}% | {r['exploit']*100:.1f}% "
            f"| {r['max_card_delta']*100:.1f}% | {r['loops']} | {wit_lbl} | {r['elapsed_s']:.2f}s |"
        )

    lines += [
        "",
        "## 2. Triggered Violation Reasons (Bug Scenarios)",
        "",
    ]
    for r in results:
        if r["reasons"]:
            lines.append(f"- **`{r['id']}`** ({r['desc']}): " + "; ".join(r["reasons"]))
        elif r["expected"] == "PASS":
            lines.append(f"- **`{r['id']}`** ({r['desc']}): Clean PASS (0 violations).")

    lines += [
        "",
        "## 3. Publication-Ready LaTeX Summary",
        "",
        "```latex",
        r"\begin{table}[t]",
        r"\centering",
        r"\caption{VeriDeck v3.4.0 Balance Regression Gate Performance on Planted Balance Bugs and Controls.}",
        r"\label{tab:verideck-regression-bench}",
        r"\begin{tabular}{llccc}",
        r"\toprule",
        r"Scenario & Category & Expected / Actual & $\Delta L(\theta)$ & Latency (s) \\",
        r"\midrule",
    ]
    for r in results:
        cid = r["id"].replace("_", r"\_")
        lines.append(
            f"\\texttt{{{cid}}} & {r['category']} & {r['expected']} / {r['actual']} "
            f"& {r['loss_delta']:+.4f} & {r['elapsed_s']:.2f} \\\\"
        )
    lines += [
        r"\midrule",
        f"\\multicolumn{{5}}{{l}}{{Bug Detection Recall: {tp}/{len(bugs)} ({recall*100:.1f}\\%) \\quad | \\quad False Positive Rate: {fp}/{len(controls)} ({fpr*100:.1f}\\%) \\quad | \\quad Mean Latency: {mean_time:.2f}s}} \\\\",
        r"\bottomrule",
        r"\end{tabular}",
        r"\end{table}",
        "```",
        "",
    ]

    out_md.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n[Summary] Recall={tp}/{len(bugs)} ({recall*100:.1f}%) | FPR={fp}/{len(controls)} ({fpr*100:.1f}%) | Mean={mean_time:.2f}s")
    print(f"Wrote regression benchmark report to {out_md}")
    return 0 if (tp == len(bugs) and fp == 0) else 1


if __name__ == "__main__":
    sys.exit(main())
