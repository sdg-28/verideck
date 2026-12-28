#!/usr/bin/env python3
"""
VeriDeck v5.1.0 Automated GitHub PR Balance Audit Comment & Step Summary Generator.

Converts any VeriDeck `patch_verify` JSON report (from C++20 `verideck_cli --verify-patch`
or cross-language `python/external_sim_bridge.py`) + optional Pareto frontier JSON into a
scannable, self-contained GitHub-Flavored Markdown audit report suitable for PR comments
and `$GITHUB_STEP_SUMMARY`.

Features:
  - CI Gate PASS / FAIL badge, Composite Loss delta, and violation checklist
  - Paired CRN Before/After KPI table (First-Player WR, Empirical Exploitability,
    Meta Entropy, Fast OTK, Avg Turns, Infinite Loops)
  - Modified Card significance table (when present)
  - Cross-Version Counterfactual verdict + collapsible Counterfactual Twin Witness
    Replay (identical seed: Baseline outcome & turns vs. Patched outcome & turns)
  - Optional Pareto minimal-fix frontier table (from `auto_balance.py` or `external_auto_balance.py`)

Usage:
  python python/pr_comment.py gate.json [--pareto-json pareto.json] [--out-md pr_audit.md] [--append-step-summary]
  python python/pr_comment.py --self-test
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

PR_COMMENT_VERSION = "5.1.0"


def _md_escape(text: Any) -> str:
    """Escape text for Markdown table cells and prose (not inline code spans)."""
    s = str(text if text is not None else "")
    return s.replace("|", "\\|").replace("\r", " ").replace("\n", " ").replace("`", "\\`")


def _md_code(text: Any) -> str:
    """Wrap text in a GFM inline code span without doubling Windows backslashes."""
    s = str(text if text is not None else "").replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    if "`" in s:
        return f"`` {s} ``"
    return f"`{s}`"


def _winner_label(w: int) -> str:
    if w == 0:
        return "P0 Win"
    if w == 1:
        return "P1 Win"
    return "Draw"


def _format_build_summary(tokens: List[Any]) -> str:
    if not tokens:
        return "N/A"
    counts = Counter(str(t) for t in tokens)
    return ", ".join(f"{_md_escape(k)}×{v}" if v > 1 else _md_escape(k) for k, v in sorted(counts.items()))


def _extract_pareto_list(pareto_data: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(pareto_data, dict):
        return []
    if isinstance(pareto_data.get("pareto_frontier"), list):
        return list(pareto_data["pareto_frontier"])
    meta = pareto_data.get("meta")
    if isinstance(meta, dict) and isinstance(meta.get("verified_pareto_frontier"), list):
        return list(meta["verified_pareto_frontier"])
    return []


def render_pr_markdown(
    verify_data: Dict[str, Any],
    pareto_data: Optional[Dict[str, Any]] = None,
    title: str = "",
    max_replay_lines: int = 24,
) -> str:
    passed = bool(verify_data.get("gate_passed", False))
    verdict_badge = "PASS" if passed else "FAIL"
    verdict_icon = "✅" if passed else "❌"
    rules_file = _md_escape(verify_data.get("rules_file", "unknown"))
    patch_file = _md_escape(verify_data.get("patch_file", "patch"))
    seed_str = _md_escape(verify_data.get("seed_str", verify_data.get("seed", 0)))
    base_loss = float(verify_data.get("base_loss", 0.0))
    patched_loss = float(verify_data.get("patched_loss", 0.0))
    loss_delta = float(verify_data.get("loss_delta", patched_loss - base_loss))
    base = verify_data.get("baseline") or {}
    pat = verify_data.get("patched") or {}

    header_title = title if title else f"{verify_data.get('rules_file', 'unknown')} · {verify_data.get('patch_file', 'patch')}"
    lines: List[str] = [
        f"## {verdict_icon} VeriDeck v{PR_COMMENT_VERSION} Balance Regression Gate — **{verdict_badge}**",
        "",
        f"> **Target**: {_md_code(header_title)} | **CRN Seed**: {_md_code(seed_str)} | **Composite Loss**: `{base_loss:.4f} → {patched_loss:.4f}` (`{loss_delta:+.4f}`)",
        "",
    ]

    reasons = verify_data.get("gate_reasons") or []
    if reasons:
        lines.append("### Gate Violations")
        for r in reasons:
            lines.append(f"- **FAIL**: {_md_escape(r)}")
        lines.append("")
    else:
        lines.append("_All automated balance regression thresholds passed with zero violations._")
        lines.append("")

    # 1. Paired CRN Before/After KPI Table
    b_p0 = float(base.get("first_player_wr", 0.5)) * 100.0
    p_p0 = float(pat.get("first_player_wr", 0.5)) * 100.0
    b_exp = float(base.get("exploitability", 0.0)) * 100.0
    p_exp = float(pat.get("exploitability", 0.0)) * 100.0
    b_ent = float(base.get("norm_entropy", 0.0))
    p_ent = float(pat.get("norm_entropy", 0.0))
    b_otk = float(base.get("fast_otk_rate", 0.0)) * 100.0
    p_otk = float(pat.get("fast_otk_rate", 0.0)) * 100.0
    b_turns = float(base.get("avg_turns", 0.0))
    p_turns = float(pat.get("avg_turns", 0.0))
    b_loops = int(base.get("infinite_loops", 0))
    p_loops = int(pat.get("infinite_loops", 0))
    b_rt = _md_escape(base.get("red_team_status", "N/A"))
    p_rt = _md_escape(pat.get("red_team_status", "N/A"))

    lines += [
        "### Paired CRN Before vs. After Metrics",
        "",
        "| Metric | Baseline | Patched | Delta |",
        "| :--- | ---: | ---: | ---: |",
        f"| Composite Balance Loss | `{base_loss:.4f}` | `{patched_loss:.4f}` | `{loss_delta:+.4f}` |",
        f"| First-Player WR | `{b_p0:.1f}%` | `{p_p0:.1f}%` | `{p_p0 - b_p0:+.1f}%` |",
        f"| Empirical Exploitability (Finite-Budget BR Lower Bound) | `{b_exp:.1f}%` | `{p_exp:.1f}%` | `{p_exp - b_exp:+.1f}%` |",
        f"| Red-Team PSRO Status | `{b_rt}` | `{p_rt}` | — |",
        f"| Meta Diversity (Norm Entropy) | `{b_ent:.3f}` | `{p_ent:.3f}` | `{p_ent - b_ent:+.3f}` |",
        f"| Fast OTK Rate | `{b_otk:.1f}%` | `{p_otk:.1f}%` | `{p_otk - b_otk:+.1f}%` |",
        f"| Avg Match Turns | `{b_turns:.2f}` | `{p_turns:.2f}` | `{p_turns - b_turns:+.2f}` |",
        f"| Infinite Loops | `{b_loops}` | `{p_loops}` | `{p_loops - b_loops:+d}` |",
        "",
    ]

    sb = verify_data.get("search_budget") or {}
    if sb:
        budget_parts: List[str] = []
        if sb.get("budget_tier") and sb.get("budget_tier") != "custom":
            budget_parts.append(f"tier={sb['budget_tier']}")
        if "pop_size" in sb:
            budget_parts.append(f"pop={sb['pop_size']}×{sb.get('generations', '?')}g")
        if "games" in sb:
            budget_parts.append(f"games={sb['games']}")
        if "ismcts_iters" in sb:
            budget_parts.append(f"IS-MCTS={sb['ismcts_iters']} iters")
        if "psro_rounds" in sb:
            budget_parts.append(f"PSRO={sb['psro_rounds']} rounds")
        ho_g = sb.get("holdout_games", sb.get("red_team_holdout_games"))
        if ho_g is not None:
            budget_parts.append(f"Hold-out={ho_g}g")
        if sb.get("cross_version_games"):
            budget_parts.append(f"Cross-Ver={sb['cross_version_games']}g")
        esc = verify_data.get("escalation") or {}
        esc_note = ""
        if esc.get("enabled"):
            esc_note = (
                f" | **Adaptive CI**: `{'ESCALATED (' + str(esc.get('stage1_tier')) + '→' + str(esc.get('stage2_tier')) + ')' if esc.get('escalated') else str(esc.get('decision', 'stage1'))}`"
            )
        lines.append(
            f"> **Search Budget**: `{' | '.join(budget_parts)}`{esc_note} — "
            f"_Empirical exploitability is a finite-budget Best-Response lower bound; `0.0%` does not prove zero theoretical exploitability._"
        )
        lines.append("")

    # 2. Modified Cards Table (when present)
    mod_cards = verify_data.get("modified_cards") or []
    if mod_cards:
        lines += [
            "### Modified Cards Ablation Diff",
            "",
            "| Card | Before | After | Baseline ΔWR (±SE) | Patched ΔWR (±SE) |",
            "| :--- | :--- | :--- | ---: | ---: |",
        ]
        for c in mod_cards:
            nm = _md_escape(c.get("name", ""))
            before = f"C{c.get('base_cost', 0)} {c.get('base_atk', 0)}/{c.get('base_hp', 0)}"
            after = f"C{c.get('patched_cost', 0)} {c.get('patched_atk', 0)}/{c.get('patched_hp', 0)}"
            bd = f"{float(c.get('base_delta', 0.0))*100:+.1f}% ± {float(c.get('base_se', 0.0))*100:.1f}%"
            pd = f"{float(c.get('patched_delta', 0.0))*100:+.1f}% ± {float(c.get('patched_se', 0.0))*100:.1f}%"
            lines.append(f"| **{nm}** | `{before}` | `{after}` | `{bd}` | `{pd}` |")
        lines.append("")

    # 3. Cross-Version Counterfactual & Twin Witness Replay
    cv = verify_data.get("cross_version") or {}
    if int(cv.get("games", 0)) > 0:
        cv_wr = float(cv.get("br_wr", 0.5)) * 100.0
        cv_base = float(cv.get("base_wr", 0.5)) * 100.0
        cv_delta = float(cv.get("causal_delta", 0.0)) * 100.0
        cv_z = float(cv.get("diff_z", 0.0))
        cv_ci = float(cv.get("ci_low", 0.0)) * 100.0
        cv_games = int(cv.get("games", 0))
        cv_topup = (
            f" · **Power-aware top-up**: `{int(cv.get('top_up_initial_pairs', 0))} → {int(cv.get('top_up_final_pairs', 0))}` hold-out pairs (initial 24/32-pair CI low `{float(cv.get('initial_ci_low', 0.0))*100.0:.1f}%`)"
            if cv.get("top_up_triggered") else ""
        )
        lines += [
            "### Cross-Version Meta Break (Non-Mirror CRN Counterfactual)",
            "",
            f"- **Patched Champion vs. Baseline Nash Meta**: `{cv_wr:.1f}% WR` vs. `{cv_base:.1f}%` base counterfactual (**`{cv_delta:+.1f}%` causal, `z = {cv_z:.2f}`**, 95% CI low `{cv_ci:.1f}%`, `{cv_games}` games){cv_topup}",
            f"- **Dominant Patched Build**: {_format_build_summary(cv.get('deck') or [])}",
            "",
        ]
        twin = cv.get("witness") or {}
        if twin.get("patched_replay_log"):
            flip_tag = "CAUSAL FLIP" if twin.get("causal_flip") else "TWIN REPLAY"
            t_seed = _md_escape(twin.get("seed_str", twin.get("seed", 0)))
            seat_str = "P0 (First)" if twin.get("br_first", True) else "P1 (Second)"
            b_win = _winner_label(int(twin.get("base_winner", -1)))
            p_win = _winner_label(int(twin.get("patched_winner", -1)))
            b_t = int(twin.get("base_turns", 0))
            p_t = int(twin.get("patched_turns", 0))
            b_log = [str(x).replace("```", "'''") for x in (twin.get("base_replay_log") or [])[:max_replay_lines]]
            p_log = [str(x).replace("```", "'''") for x in (twin.get("patched_replay_log") or [])[:max_replay_lines]]
            lines += [
                f"<details>",
                f"<summary><strong>Counterfactual Twin Witness [{flip_tag}]</strong> — Same Seed <code>{t_seed}</code> ({seat_str}): Baseline <code>{b_win} ({b_t}T)</code> → Patched <code>{p_win} ({p_t}T)</code></summary>",
                "",
                f"- **Champion Build**: {_format_build_summary(twin.get('br_deck') or [])}",
                f"- **Baseline Meta Opponent**: {_format_build_summary(twin.get('meta_deck') or [])}",
                "",
                f"**Baseline Engine ({b_win}, {b_t}T):**",
                "```text",
                *b_log,
                "```",
                f"**Patched Engine ({p_win}, {p_t}T):**",
                "```text",
                *p_log,
                "```",
                "</details>",
                "",
            ]

    # 4. Optional Pareto Minimal-Fix Suggestions (Balance Loss × Edit Cost × Preservation)
    pareto_pts = _extract_pareto_list(pareto_data)
    if pareto_pts:
        has_pres = any("mechanic_preservation_score" in pt for pt in pareto_pts)
        if has_pres:
            lines += [
                "### Recommended Minimal-Edit Pareto Frontier (Verified Hold-out)",
                "",
                "| # | Edit Cost | Hold-out Loss | ΔLoss | Preservation | Exploitability | Candidate Patch |",
                "| ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
            ]
            for idx, pt in enumerate(pareto_pts, start=1):
                ec = float(pt.get("edit_cost", 0.0))
                hl = float(pt.get("holdout_patched_loss", pt.get("patched_loss", 0.0)))
                hd = float(pt.get("holdout_loss_delta", pt.get("loss_delta", 0.0)))
                pr = float(pt.get("mechanic_preservation_score", 0.0))
                he = float(pt.get("holdout_exploitability", pt.get("exploitability", 0.0))) * 100.0
                lbl = _md_escape(pt.get("label", f"Candidate #{idx}"))
                lines.append(f"| {idx} | `{ec:.2f}` | `{hl:.4f}` | `{hd:+.4f}` | `{pr:.3f}` | `{he:.1f}%` | {lbl} |")
        else:
            lines += [
                "### Recommended Minimal-Edit Pareto Frontier (Verified Hold-out)",
                "",
                "| # | Edit Cost | Hold-out Loss | ΔLoss | Exploitability | Candidate Patch |",
                "| ---: | ---: | ---: | ---: | ---: | :--- |",
            ]
            for idx, pt in enumerate(pareto_pts, start=1):
                ec = float(pt.get("edit_cost", 0.0))
                hl = float(pt.get("holdout_patched_loss", pt.get("patched_loss", 0.0)))
                hd = float(pt.get("holdout_loss_delta", pt.get("loss_delta", 0.0)))
                he = float(pt.get("holdout_exploitability", pt.get("exploitability", 0.0))) * 100.0
                lbl = _md_escape(pt.get("label", f"Candidate #{idx}"))
                lines.append(f"| {idx} | `{ec:.2f}` | `{hl:.4f}` | `{hd:+.4f}` | `{he:.1f}%` | {lbl} |")
        lines.append("")

    # 5. Optional Designer Gameplay-Identity & Preservation Audit (from external_auto_balance.py)
    if isinstance(pareto_data, dict) and (
        "mechanic_preservation_score" in pareto_data or "parameter_delta_budget" in pareto_data
    ):
        mps = float(pareto_data.get("mechanic_preservation_score", 0.0))
        gld = float(pareto_data.get("game_length_delta", 0.0))
        sed = float(pareto_data.get("strategy_entropy_delta", 0.0))
        dc = pareto_data.get("designer_constraints") or {}
        lines += [
            "### Designer Gameplay-Identity & Preservation Audit",
            "",
            f"- **Mechanic Preservation Score**: `{mps:.3f}` (1.000 = untouched) | **Game Length Δ**: `{gld:+.2f}T` | **Strategy Entropy Δ**: `{sed:+.4f}` | **Constraints Satisfied**: `{'YES' if dc.get('all_constraints_satisfied', True) else 'NO'}`",
            "",
        ]
        pdb = pareto_data.get("parameter_delta_budget") or {}
        if pdb:
            lines += [
                "| Parameter | Base | Recommended | |Δ| | Relative Span | Within Budget |",
                "| :--- | ---: | ---: | ---: | ---: | :---: |",
            ]
            for pname, pinfo in pdb.items():
                lines.append(
                    f"| `{_md_escape(pname)}` | `{pinfo.get('base')}` | `{pinfo.get('recommended')}` | "
                    f"`{float(pinfo.get('abs_delta', 0.0)):.4f}` | `{float(pinfo.get('rel_range_frac', 0.0))*100:.1f}%` | "
                    f"{'✅' if pinfo.get('within_budget', True) else '❌'} |"
                )
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _run_self_test() -> int:
    sample_verify = {
        "mode": "patch_verify",
        "rules_file": r"D:\Workspace\VeriDeck\build\CppArena_v1.0",
        "patch_file": "sniper_chrono_bug",
        "seed": 36001,
        "seed_str": "36001",
        "search_budget": {
            "pop_size": 16, "generations": 5, "psro_rounds": 2,
            "holdout_games": 32, "cross_version_games": 48,
        },
        "gate_passed": False,
        "gate_reasons": [
            "Cross-Version Meta Break detected: 100.0% WR vs 0.0% base (+100.0% causal, z=10.00)"
        ],
        "base_loss": 0.2100,
        "patched_loss": 1.0287,
        "loss_delta": 0.8187,
        "baseline": {
            "first_player_wr": 0.50, "exploitability": 0.03, "norm_entropy": 0.86,
            "fast_otk_rate": 0.00, "avg_turns": 9.4, "infinite_loops": 0, "red_team_status": "ROBUST_META",
        },
        "patched": {
            "first_player_wr": 0.51, "exploitability": 0.44, "norm_entropy": 0.29,
            "fast_otk_rate": 0.12, "avg_turns": 5.2, "infinite_loops": 0, "red_team_status": "UNCOUNTERED_THREAT",
        },
        "modified_cards": [
            {"name": "Railgun|Sniper", "base_cost": 3, "patched_cost": 3, "base_atk": 31, "patched_atk": 31,
             "base_hp": 112, "patched_hp": 112, "base_delta": 0.02, "base_se": 0.03, "patched_delta": 0.31, "patched_se": 0.04}
        ],
        "cross_version": {
            "br_wr": 1.0, "base_wr": 0.0, "causal_delta": 1.0, "diff_z": 10.0, "ci_low": 1.0, "exploit": 0.5, "games": 48,
            "deck": ["Railgun Sniper", "Chrono Tactician", "Aegis Sentinel", "Pulse Ranger"],
            "witness": {
                "seed": 7642020984370319485, "seed_str": "7642020984370319485", "br_first": True, "causal_flip": True,
                "br_deck": ["Railgun Sniper", "Chrono Tactician", "Aegis Sentinel", "Pulse Ranger"],
                "meta_deck": ["Bastion Titan", "Valkyrie Lancer", "Cryo Architect", "Solar Cleric"],
                "base_winner": 1, "base_turns": 9, "base_replay_log": ["R1 P0 attack", "RESULT: P1 wins in 9 rounds"],
                "patched_winner": 0, "patched_turns": 4, "patched_replay_log": ["R1 P0 Sniper+Chrono burst", "RESULT: P0 wins in 4 rounds"],
            },
        },
    }
    sample_pareto = {
        "mechanic_preservation_score": 0.782,
        "game_length_delta": 0.45,
        "strategy_entropy_delta": 0.12,
        "designer_constraints": {"all_constraints_satisfied": True},
        "parameter_delta_budget": {
            "sniper_chrono_mult": {"base": 2.35, "recommended": 1.20, "abs_delta": 1.15, "rel_range_frac": 0.7667, "within_budget": True}
        },
        "pareto_frontier": [
            {"label": "sniper_chrono_mult=1.20", "edit_cost": 1.27, "holdout_patched_loss": 0.1850, "holdout_loss_delta": -0.8437, "holdout_exploitability": 0.031},
        ],
    }
    md = render_pr_markdown(sample_verify, sample_pareto)
    assert "Balance Regression Gate — **FAIL**" in md
    assert "Empirical Exploitability (Finite-Budget BR Lower Bound)" in md
    assert "**Search Budget**" in md
    assert "Designer Gameplay-Identity & Preservation Audit" in md
    assert "Counterfactual Twin Witness [CAUSAL FLIP]" in md
    assert "7642020984370319485" in md
    assert "Railgun\\|Sniper" in md  # table pipe properly escaped
    assert r"`D:\Workspace\VeriDeck\build\CppArena_v1.0 · sniper_chrono_bug`" in md  # Windows backslashes preserved inside inline code
    assert "Recommended Minimal-Edit Pareto Frontier" in md
    print(f"[PASS] pr_comment self-test (v{PR_COMMENT_VERSION}) | rendered={len(md)} chars | twin_flip=OK | md_escape=OK")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=f"VeriDeck v{PR_COMMENT_VERSION} GitHub PR Balance Audit Markdown Generator")
    ap.add_argument("verify_json", nargs="?", default=None, help="Path to patch_verify JSON report")
    ap.add_argument("--pareto-json", default=None, help="Optional Pareto frontier or recommended_patch JSON")
    ap.add_argument("--title", default="", help="Optional header title override")
    ap.add_argument("--out-md", default=None, help="Optional output Markdown file path")
    ap.add_argument("--append-step-summary", action="store_true", help="Append Markdown to $GITHUB_STEP_SUMMARY if set")
    ap.add_argument("--self-test", action="store_true", help="Run built-in PR Markdown renderer self-test")
    args = ap.parse_args(argv)

    if args.self_test:
        return _run_self_test()
    if not args.verify_json:
        ap.error("verify_json path is required unless --self-test is passed")

    verify_data = json.loads(Path(args.verify_json).read_text(encoding="utf-8"))
    pareto_data = json.loads(Path(args.pareto_json).read_text(encoding="utf-8")) if args.pareto_json else None
    md = render_pr_markdown(verify_data, pareto_data, title=args.title)

    if args.out_md:
        out_p = Path(args.out_md)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md, encoding="utf-8")
        print(f"[VeriDeck PR Audit v{PR_COMMENT_VERSION}] Markdown written to {out_p.resolve()} ({len(md)} chars)")
    else:
        print(md)

    if args.append_step_summary:
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
        if summary_path:
            with open(summary_path, "a", encoding="utf-8") as sf:
                sf.write("\n" + md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
