#!/usr/bin/env python3
"""
VeriDeck v2.6 — 6-Game Cross-Rules Benchmark & Balance Audit Suite.

Runs verideck_cli across all 6 classic CCG prototypes (Hearthstone, MTG, Shadowverse,
LoR, Onmyoji Card, Genshin TCG) + Core Duel, measuring:
  1. Hot-path SmallVector + Same-Turn Subtree Reuse speedup, hit rate & paired CRN strength A/B
  2. Full balance & Red-Team PSRO audit (First-Player WR + 95% Wilson CI, Skill Gap,
     Meta Entropy, MAP-Elites Coverage, R0 vs Residual Exploitability)

Outputs:
  - benchmarks/BENCHMARK_REPORT.md
  - benchmarks/benchmark_dashboard.html (offline, zero-CDN inline SVG dashboard)
"""

import argparse
import html
import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple


SUITE_GAMES: List[Tuple[str, str, str]] = [
    ("Core Duel", "rules/core_duel.card", "Standard Baseline"),
    ("Hearthstone", "rules/experiments/exp_hearthstone.card", "Auras + Secrets + Hero Power"),
    ("Magic: The Gathering", "rules/experiments/exp_mtg.card", "Auras + Counterspell + Keywords"),
    ("Shadowverse", "rules/experiments/exp_shadowverse.card", "Evolve Points + Tempo"),
    ("Legends of Runeterra", "rules/experiments/exp_lor.card", "Spell Mana Bank + Keywords"),
    ("Onmyoji Card", "rules/experiments/exp_onmyoji_card.card", "Faction Constraints + Synergy"),
    ("Genshin TCG", "rules/experiments/exp_genshin_tcg.card", "Alternating Initiative + Discard"),
    ("Yu-Gi-Oh! Speed Duel", "rules/experiments/exp_yugioh_speed.card", "High-Tempo Traps + Direct Burst"),
    ("Pokemon TCG", "rules/experiments/exp_pokemon_tcg.card", "Evolve + Energy Ramp + High HP"),
    ("Aura Blitz (Snap-Inspired)", "rules/experiments/exp_marvel_snap.card", "6-Turn Short Match + Aura Synergy"),
]


def wilson_ci(wins: float, n: int, z: float = 1.96) -> Tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    p = max(0.0, min(1.0, wins / n))
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def compute_norm_entropy(weights: List[float]) -> float:
    pos = [w for w in weights if w > 1e-12]
    if len(pos) <= 1:
        return 0.0
    s = sum(pos)
    probs = [w / s for w in pos]
    h = -sum(p * math.log(p) for p in probs)
    return h / math.log(len(weights))


def run_cmd(cmd: List[str], cwd: Path) -> Tuple[int, float, str]:
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)
    dt = time.perf_counter() - t0
    if proc.returncode != 0:
        sys.stderr.write(f"[ERROR] Command failed ({proc.returncode}): {' '.join(cmd)}\n")
        sys.stderr.write(proc.stderr + "\n")
    return proc.returncode, dt, proc.stdout


def extract_audit_metrics(data: Dict[str, Any], audit_sec: float) -> Dict[str, Any]:
    matches = data.get("matches", [])
    fp_games = len(matches)
    if fp_games > 0:
        p0_pts = sum(1.0 if m.get("winner") == 0 else (0.5 if m.get("winner") == -1 else 0.0) for m in matches)
        fp_wr = p0_pts / fp_games
        ci_lo, ci_hi = wilson_ci(p0_pts, fp_games)
    else:
        fp_wr, ci_lo, ci_hi = 0.5, 0.0, 1.0

    skill_wr = float(data.get("skill_expression_ismcts_vs_random", 0.5))

    mwu = data.get("mwu_nash_weights", [])
    norm_ent = compute_norm_entropy(mwu) if mwu else 0.0

    me = data.get("map_elites", {})
    me_cov = float(me.get("coverage", 0.0))

    rt = data.get("red_team_psro", {})
    rt_status = str(rt.get("status", "N/A"))
    rounds = rt.get("rounds", [])
    r0_exp = float(rounds[0].get("exploitability", 0.0)) if rounds else 0.0
    res_exp = float(rounds[-1].get("exploitability", 0.0)) if rounds else 0.0

    return {
        "audit_sec": audit_sec,
        "fp_wr": fp_wr,
        "fp_ci_lo": ci_lo,
        "fp_ci_hi": ci_hi,
        "skill_wr": skill_wr,
        "norm_entropy": norm_ent,
        "me_coverage": me_cov,
        "rt_status": rt_status,
        "r0_exploit": r0_exp,
        "res_exploit": res_exp,
    }


def render_markdown(rows: List[Dict[str, Any]], args: argparse.Namespace) -> str:
    lines: List[str] = []
    lines.append("# VeriDeck v3.0.3 Cross-Rules Benchmark & Balance Audit Report")
    lines.append("")
    lines.append(
        f"- **MCTS Benchmark Config**: `{args.bench_games}` games/ruleset, `{args.bench_iters}` IS-MCTS iters, `{args.threads}` threads, seed `{args.seed}`"
    )
    lines.append(
        f"- **Full Audit Config**: `{args.audit_games}` games/ruleset, `{args.audit_iters}` IS-MCTS iters, Red-Team PSRO `2` rounds"
    )
    lines.append("")
    lines.append("## 1. Hot-Path `SmallVector` + Same-Turn Subtree Reuse Performance")
    lines.append("")
    lines.append(
        "| Ruleset | Mechanics | OFF (games/s) | ON (games/s) | Speedup | Hit Rate | Avg Reused Visits | A/B Strength WR (ON vs OFF, 95% CI) |"
    )
    lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |")
    for r in rows:
        b = r["bench"]
        lines.append(
            f"| **{r['name']}** | {r['mechanics']} | {b['games_per_sec_off']:.1f} | "
            f"{b['games_per_sec_on']:.1f} | **{b['speedup']:.2f}x** | "
            f"{b['subtree_hit_rate']*100:.1f}% | {b['avg_reused_visits']:.1f} | "
            f"{b['ab_wr_on']*100:.1f}% (`[{b['ab_ci_low']*100:.1f}%, {b['ab_ci_high']*100:.1f}%]`) |"
        )
    lines.append("")
    lines.append("## 2. 10-Ruleset Balance & Red-Team PSRO Matrix")
    lines.append("")
    lines.append(
        "| Ruleset | P0 First-Player WR (95% Wilson CI) | Skill Gap (MCTS vs Rand) | Meta Entropy | MAP-Elites Cov | R0 Exploit | Residual Exploit | Red-Team Status | Audit Time |"
    )
    lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: |")
    for r in rows:
        a = r["audit"]
        lines.append(
            f"| **{r['name']}** | {a['fp_wr']*100:.1f}% (`[{a['fp_ci_lo']*100:.1f}%, {a['fp_ci_hi']*100:.1f}%]`) | "
            f"{a['skill_wr']*100:.1f}% | {a['norm_entropy']:.3f} | {a['me_coverage']*100:.1f}% | "
            f"{a['r0_exploit']*100:.1f}% | {a['res_exploit']*100:.1f}% | `{a['rt_status']}` | {a['audit_sec']:.2f}s |"
        )
    lines.append("")
    return "\n".join(lines)


def build_speedup_svg(rows: List[Dict[str, Any]]) -> str:
    w, h = 760, 260
    pad_l, pad_r, pad_t, pad_b = 175, 70, 28, 36
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b
    max_sp = max([1.5] + [r["bench"]["speedup"] for r in rows]) * 1.1
    bar_h = max(14, int(plot_h / max(1, len(rows)) * 0.62))
    step_y = plot_h / max(1, len(rows))

    svg = [f'<svg viewBox="0 0 {w} {h}" width="100%" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Subtree Reuse Speedup">']
    svg.append(f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#ffffff" stroke="#e2e8f0"/>')
    x1 = pad_l + (1.0 / max_sp) * plot_w
    svg.append(f'<line x1="{x1:.1f}" y1="{pad_t}" x2="{x1:.1f}" y2="{h-pad_b}" stroke="#94a3b8" stroke-dasharray="4 4"/>')
    svg.append(f'<text x="{x1:.1f}" y="{pad_t-8}" text-anchor="middle" font-size="11" fill="#64748b">1.00x</text>')

    for idx, r in enumerate(rows):
        y = pad_t + idx * step_y + (step_y - bar_h) / 2.0
        sp = r["bench"]["speedup"]
        bw = (sp / max_sp) * plot_w
        color = "#0ea5e9" if sp >= 1.05 else "#64748b"
        svg.append(f'<text x="{pad_l-10}" y="{y+bar_h*0.72:.1f}" text-anchor="end" font-size="12" fill="#1e293b" font-weight="600">{html.escape(r["name"])}</text>')
        svg.append(f'<rect x="{pad_l}" y="{y:.1f}" width="{bw:.1f}" height="{bar_h}" rx="4" fill="{color}"/>')
        svg.append(f'<text x="{pad_l+bw+8:.1f}" y="{y+bar_h*0.72:.1f}" font-size="12" fill="#0f172a" font-weight="600">{sp:.2f}x ({r["bench"]["games_per_sec_on"]:.0f} g/s)</text>')
    svg.append("</svg>")
    return "\n".join(svg)


def build_balance_svg(rows: List[Dict[str, Any]]) -> str:
    w, h = 760, 260
    pad_l, pad_r, pad_t, pad_b = 175, 50, 28, 36
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b
    step_y = plot_h / max(1, len(rows))

    def x_of(val: float) -> float:
        return pad_l + max(0.0, min(1.0, val)) * plot_w

    svg = [f'<svg viewBox="0 0 {w} {h}" width="100%" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="First-Player Win Rate with 95% Wilson CI">']
    svg.append(f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#ffffff" stroke="#e2e8f0"/>')
    x45, x50, x55 = x_of(0.45), x_of(0.50), x_of(0.55)
    svg.append(f'<rect x="{x45:.1f}" y="{pad_t}" width="{x55-x45:.1f}" height="{plot_h}" fill="#ecfdf5"/>')
    svg.append(f'<line x1="{x50:.1f}" y1="{pad_t}" x2="{x50:.1f}" y2="{h-pad_b}" stroke="#10b981" stroke-dasharray="4 4" stroke-width="1.5"/>')
    for tick in [0.0, 0.25, 0.50, 0.75, 1.0]:
        xt = x_of(tick)
        svg.append(f'<text x="{xt:.1f}" y="{h-12}" text-anchor="middle" font-size="11" fill="#64748b">{int(tick*100)}%</text>')

    for idx, r in enumerate(rows):
        a = r["audit"]
        cy = pad_t + (idx + 0.5) * step_y
        xl, xm, xh = x_of(a["fp_ci_lo"]), x_of(a["fp_wr"]), x_of(a["fp_ci_hi"])
        in_band = 0.42 <= a["fp_wr"] <= 0.58
        col = "#059669" if in_band else "#d97706"
        svg.append(f'<text x="{pad_l-10}" y="{cy+4:.1f}" text-anchor="end" font-size="12" fill="#1e293b" font-weight="600">{html.escape(r["name"])}</text>')
        svg.append(f'<line x1="{xl:.1f}" y1="{cy:.1f}" x2="{xh:.1f}" y2="{cy:.1f}" stroke="{col}" stroke-width="2.5"/>')
        svg.append(f'<circle cx="{xm:.1f}" cy="{cy:.1f}" r="5" fill="{col}"/>')
        svg.append(f'<text x="{xh+8:.1f}" y="{cy+4:.1f}" font-size="11" fill="#334155">{a["fp_wr"]*100:.1f}%</text>')
    svg.append("</svg>")
    return "\n".join(svg)


def render_html(rows: List[Dict[str, Any]], args: argparse.Namespace) -> str:
    avg_speedup = sum(r["bench"]["speedup"] for r in rows) / max(1, len(rows))
    avg_hit = sum(r["bench"]["subtree_hit_rate"] for r in rows) / max(1, len(rows))
    avg_ab = sum(r["bench"]["ab_wr_on"] for r in rows) / max(1, len(rows))
    avg_skill = sum(r["audit"]["skill_wr"] for r in rows) / max(1, len(rows))

    speed_svg = build_speedup_svg(rows)
    bal_svg = build_balance_svg(rows)

    perf_rows_html = []
    audit_rows_html = []
    for r in rows:
        b, a = r["bench"], r["audit"]
        perf_rows_html.append(
            f"<tr><td><strong>{html.escape(r['name'])}</strong><br><span class='muted'>{html.escape(r['mechanics'])}</span></td>"
            f"<td>{b['games_per_sec_off']:.1f}</td><td>{b['games_per_sec_on']:.1f}</td>"
            f"<td><strong>{b['speedup']:.2f}x</strong></td><td>{b['subtree_hit_rate']*100:.1f}%</td>"
            f"<td>{b['avg_reused_visits']:.1f}</td>"
            f"<td>{b['ab_wr_on']*100:.1f}% <span class='muted'>[{b['ab_ci_low']*100:.1f}%, {b['ab_ci_high']*100:.1f}%]</span></td></tr>"
        )
        badge_cls = "ok" if a["rt_status"] in ("ROBUST_META", "ABSORBED_BY_META") else "warn"
        audit_rows_html.append(
            f"<tr><td><strong>{html.escape(r['name'])}</strong></td>"
            f"<td>{a['fp_wr']*100:.1f}% <span class='muted'>[{a['fp_ci_lo']*100:.1f}%, {a['fp_ci_hi']*100:.1f}%]</span></td>"
            f"<td>{a['skill_wr']*100:.1f}%</td><td>{a['norm_entropy']:.3f}</td>"
            f"<td>{a['me_coverage']*100:.1f}%</td>"
            f"<td>{a['r0_exploit']*100:.1f}% &rarr; {a['res_exploit']*100:.1f}%</td>"
            f"<td><span class='badge {badge_cls}'>{html.escape(a['rt_status'])}</span></td>"
            f"<td>{a['audit_sec']:.2f}s</td></tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>VeriDeck v3.0.3 Cross-Rules Benchmark Dashboard</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f8fafc; color: #0f172a; margin: 0; padding: 28px; }}
  .wrap {{ max-width: 1120px; margin: 0 auto; }}
  h1 {{ margin: 0 0 6px; font-size: 26px; }}
  .sub {{ color: #475569; margin: 0 0 22px; font-size: 14px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 24px; }}
  .kpi {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; }}
  .kpi .lbl {{ font-size: 12px; color: #64748b; text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi .val {{ font-size: 26px; font-weight: 700; margin-top: 6px; color: #0f172a; }}
  .grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin-bottom: 24px; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 18px; margin-bottom: 20px; }}
  .card h2 {{ margin: 0 0 12px; font-size: 16px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid #e2e8f0; }}
  th {{ background: #f1f5f9; font-weight: 600; color: #334155; }}
  .muted {{ color: #64748b; font-size: 12px; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }}
  .badge.ok {{ background: #dcfce7; color: #166534; }}
  .badge.warn {{ background: #fef3c7; color: #92400e; }}
  @media (max-width: 900px) {{ .kpis, .grid2 {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<div class="wrap">
  <h1>VeriDeck v3.0.3 Cross-Rules Benchmark &amp; Balance Dashboard</h1>
  <p class="sub">{len(rows)} rulesets (9 CCG prototypes + Core Duel) &middot; Bench: {args.bench_games} games @ {args.bench_iters} iters &middot; Audit: {args.audit_games} games @ {args.audit_iters} iters (2-round Red-Team PSRO)</p>
  <div class="kpis">
    <div class="kpi"><div class="lbl">Mean Subtree Speedup</div><div class="val">{avg_speedup:.2f}x</div></div>
    <div class="kpi"><div class="lbl">Mean Subtree Hit Rate</div><div class="val">{avg_hit*100:.1f}%</div></div>
    <div class="kpi"><div class="lbl">Mean A/B Strength WR</div><div class="val">{avg_ab*100:.1f}%</div></div>
    <div class="kpi"><div class="lbl">Mean Skill Gap (MCTS vs Rand)</div><div class="val">{avg_skill*100:.1f}%</div></div>
  </div>
  <div class="grid2">
    <div class="card"><h2>Subtree Reuse Speedup &amp; Throughput</h2>{speed_svg}</div>
    <div class="card"><h2>First-Player Win Rate (95% Wilson CI)</h2>{bal_svg}</div>
  </div>
  <div class="card">
    <h2>1. Hot-Path SmallVector + Same-Turn Subtree Reuse Performance</h2>
    <table>
      <thead><tr><th>Ruleset</th><th>OFF (g/s)</th><th>ON (g/s)</th><th>Speedup</th><th>Hit Rate</th><th>Avg Reused Visits</th><th>Strength A/B (ON vs OFF)</th></tr></thead>
      <tbody>{''.join(perf_rows_html)}</tbody>
    </table>
  </div>
  <div class="card">
    <h2>2. Cross-Rules Balance &amp; Red-Team PSRO Audit Matrix</h2>
    <table>
      <thead><tr><th>Ruleset</th><th>First-Player WR (95% CI)</th><th>Skill Gap</th><th>Entropy</th><th>MAP-Elites Cov</th><th>Exploitability (R0 &rarr; Final)</th><th>Status</th><th>Time</th></tr></thead>
      <tbody>{''.join(audit_rows_html)}</tbody>
    </table>
  </div>
</div>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Run VeriDeck v3.0.3 10-ruleset cross-rules benchmark suite.")
    parser.add_argument("--cli", required=True, help="Path to verideck_cli binary")
    parser.add_argument("--repo-root", default=".", help="Path to VeriDeck repo root")
    parser.add_argument("--bench-games", type=int, default=60, help="Games per ruleset for MCTS benchmark")
    parser.add_argument("--bench-iters", type=int, default=80, help="IS-MCTS iterations for MCTS benchmark (active reuse regime >= 60)")
    parser.add_argument("--audit-games", type=int, default=60, help="Games per ruleset for full balance audit")
    parser.add_argument("--audit-iters", type=int, default=25, help="IS-MCTS iterations for full balance audit")
    parser.add_argument("--threads", type=int, default=4, help="Worker threads")
    parser.add_argument("--seed", type=int, default=26001, help="Base deterministic seed")
    parser.add_argument("--out-md", default="benchmarks/BENCHMARK_REPORT.md", help="Output Markdown path")
    parser.add_argument("--out-html", default="benchmarks/benchmark_dashboard.html", help="Output HTML dashboard path")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    cli_path = Path(args.cli).resolve()
    if not cli_path.exists():
        sys.stderr.write(f"[ERROR] CLI binary not found: {cli_path}\n")
        return 1

    rows: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="verideck_bench_") as tmpdir:
        tmp = Path(tmpdir)
        for idx, (name, rel_rules, mechanics) in enumerate(SUITE_GAMES):
            rules_file = repo_root / rel_rules
            if not rules_file.exists():
                sys.stderr.write(f"[WARN] Skipping missing ruleset: {rules_file}\n")
                continue
            seed_i = args.seed + idx * 1000
            bench_json = tmp / f"bench_{idx}.json"
            audit_json = tmp / f"audit_{idx}.json"

            print(f"[{idx+1}/{len(SUITE_GAMES)}] {name} ({rel_rules}) ...")
            rc1, _, _ = run_cmd(
                [
                    str(cli_path),
                    "--rules", str(rules_file),
                    "--benchmark-mcts",
                    "--games", str(args.bench_games),
                    "--iterations", str(args.bench_iters),
                    "--threads", str(args.threads),
                    "--seed", str(seed_i),
                    "--out", str(bench_json),
                ],
                cwd=repo_root,
            )
            if rc1 != 0 or not bench_json.exists():
                return 1
            bench_data = json.loads(bench_json.read_text(encoding="utf-8"))

            rc2, dt2, _ = run_cmd(
                [
                    str(cli_path),
                    "--rules", str(rules_file),
                    "--games", str(args.audit_games),
                    "--iterations", str(args.audit_iters),
                    "--threads", str(args.threads),
                    "--red-team",
                    "--psro-rounds", "2",
                    "--seed", str(seed_i + 500),
                    "--out", str(audit_json),
                ],
                cwd=repo_root,
            )
            if rc2 != 0 or not audit_json.exists():
                return 1
            audit_data = json.loads(audit_json.read_text(encoding="utf-8"))
            audit_metrics = extract_audit_metrics(audit_data, dt2)

            print(
                f"    Speedup={bench_data['speedup']:.2f}x ({bench_data['games_per_sec_on']:.1f} g/s, "
                f"hit={bench_data['subtree_hit_rate']*100:.1f}%, A/B WR={bench_data['ab_wr_on']*100:.1f}%) | "
                f"P0_WR={audit_metrics['fp_wr']*100:.1f}%, Skill={audit_metrics['skill_wr']*100:.1f}%, "
                f"Exploit={audit_metrics['r0_exploit']*100:.1f}%->{audit_metrics['res_exploit']*100:.1f}% [{audit_metrics['rt_status']}]"
            )
            rows.append({
                "name": name,
                "rules": rel_rules,
                "mechanics": mechanics,
                "bench": bench_data,
                "audit": audit_metrics,
            })

    out_md = repo_root / args.out_md
    out_html = repo_root / args.out_html
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(rows, args), encoding="utf-8")
    out_html.write_text(render_html(rows, args), encoding="utf-8")
    print(f"\n[Done] Wrote Markdown report to {out_md}")
    print(f"[Done] Wrote HTML dashboard  to {out_html}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
