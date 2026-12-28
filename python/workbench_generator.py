#!/usr/bin/env python3
"""
VeriDeck v6.0.0 Interactive Local Balance Workbench Generator (Decision-First, Zero-CDN, Single-File HTML).

Combines VeriDeck's JSON/CSV artifacts into a self-contained interactive HTML/JS
workbench for game designers and balance engineers:
  1. CI Gate & Cross-Version Counterfactual Summary
  2. Interactive Pareto Frontier Explorer (Edit Cost x Balance Loss scatter plot,
     click any frontier node to inspect exact diffs & download patch.json)
  3. Interactive Turn-by-Turn Witness Replay Scrubber (slider, Play/Pause, keyword
     filter, BR vs Meta build viewer, one-click seed copy)
  4. Live Card Stat Patch Builder (edit Cost/Atk/HP with real-time L1 Edit Cost
     computation matching auto_balance.py and one-click patch.json export)

Usage:
  python python/workbench_generator.py --verify-json gate.json [--pareto-json pareto.json] [--cards-csv cards.csv] --out workbench.html
  python python/workbench_generator.py --self-test --out build/workbench_selftest.html
"""
from __future__ import annotations

import argparse
import csv
import html as html_lib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

WORKBENCH_VERSION = "6.0.0"


def _safe_int(raw: Any, default: int = 0) -> int:
    s = str(raw if raw is not None else "").strip()
    if not s or s.lower() in ("na", "n/a", "null", "none", "-"):
        return default
    return int(float(s))


def _load_cards_csv(csv_path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            name = (r.get("name") or "").strip()
            if not name:
                continue
            rows.append({
                "name": name,
                "type": (r.get("type") or "minion").strip().lower(),
                "cost": _safe_int(r.get("cost"), 1),
                "atk": _safe_int(r.get("atk"), 0),
                "hp": _safe_int(r.get("hp"), 0),
                "ablation_delta": float((r.get("ablation_delta") or "").strip() or 0.0),
            })
    return rows


def _extract_pareto_points(pareto_data: Dict[str, Any] | None) -> List[Dict[str, Any]]:
    if not pareto_data:
        return []
    if isinstance(pareto_data.get("pareto_frontier"), list):
        return list(pareto_data["pareto_frontier"])
    meta = pareto_data.get("meta")
    if isinstance(meta, dict) and isinstance(meta.get("verified_pareto_frontier"), list):
        return list(meta["verified_pareto_frontier"])
    return []


def _extract_cards_fallback(verify_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    cards: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for mc in verify_data.get("modified_cards") or []:
        nm = str(mc.get("name", ""))
        if nm and nm not in seen:
            seen.add(nm)
            cards.append({
                "name": nm,
                "type": "minion" if (int(mc.get("base_atk", 0)) > 0 or int(mc.get("base_hp", 0)) > 0) else "spell",
                "cost": int(mc.get("base_cost", 1)),
                "atk": int(mc.get("base_atk", 0)),
                "hp": int(mc.get("base_hp", 0)),
                "ablation_delta": float(mc.get("patched_delta", 0.0)),
            })
    return cards


def _load_cards_from_rules(rules_path: Path, verify_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    py_dir = str(Path(__file__).resolve().parent)
    if py_dir not in sys.path:
        sys.path.insert(0, py_dir)
    import table_patch_mapper  # type: ignore

    delta_map: Dict[str, float] = {}
    for mc in verify_data.get("modified_cards") or []:
        nm = str(mc.get("name", "")).strip()
        if nm:
            delta_map[nm] = float(mc.get("patched_delta", 0.0) or 0.0)
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        c_csv = td_p / "cards.csv"
        r_csv = td_p / "rules.csv"
        table_patch_mapper.extract_dsl_to_tables(rules_path, c_csv, r_csv)
        rows = _load_cards_csv(c_csv)
    for row in rows:
        if row["name"] in delta_map:
            row["ablation_delta"] = delta_map[row["name"]]
    return rows


def build_workbench_html(
    verify_data: Dict[str, Any],
    pareto_points: List[Dict[str, Any]],
    cards_table: List[Dict[str, Any]],
    title: str = "",
) -> str:
    payload = {
        "version": WORKBENCH_VERSION,
        "title": title or str(verify_data.get("rules_file") or "VeriDeck Balance Workbench"),
        "verify": verify_data,
        "pareto": pareto_points,
        "cards": cards_table,
    }
    # Escape </script> and JS line separators safely for inline JSON embedding
    embedded_json = (
        json.dumps(payload, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    safe_title = html_lib.escape(payload["title"])

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>VeriDeck v{WORKBENCH_VERSION} Workbench — {safe_title}</title>
<style>
  :root {{
    --bg: #f6f7f9;
    --surface: #ffffff;
    --ink: #0f172a;
    --muted: #475569;
    --line: #e2e8f0;
    --accent: #0f766e;
    --accent-soft: #ccfbf1;
    --pass: #15803d;
    --pass-bg: #dcfce7;
    --fail: #b91c1c;
    --fail-bg: #fee2e2;
    --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 24px; background: var(--bg); color: var(--ink); font-family: var(--sans); line-height: 1.45; }}
  .wrap {{ max-width: 1180px; margin: 0 auto; }}
  .topbar {{
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;
    background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 18px 22px; margin-bottom: 16px;
  }}
  .topbar h1 {{ margin: 0; font-size: 19px; letter-spacing: -0.01em; }}
  .sub {{ font-size: 12px; color: var(--muted); margin-top: 4px; font-family: var(--mono); }}
  .badge {{ padding: 5px 12px; border-radius: 999px; font-weight: 700; font-size: 12px; font-family: var(--mono); }}
  .badge.pass {{ background: var(--pass-bg); color: var(--pass); }}
  .badge.fail {{ background: var(--fail-bg); color: var(--fail); }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(195px, 1fr)); gap: 12px; margin-bottom: 16px; }}
  .kpi {{ background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }}
  .kpi-lbl {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }}
  .kpi-val {{ font-size: 20px; font-weight: 700; font-family: var(--mono); margin-top: 4px; }}
  .kpi-sub {{ font-size: 11.5px; color: var(--muted); margin-top: 2px; font-family: var(--mono); }}
  .grid-2 {{ display: grid; grid-template-columns: 1.15fr 1fr; gap: 16px; margin-bottom: 16px; }}
  @media (max-width: 900px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
  .panel {{ background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 18px 20px; margin-bottom: 16px; }}
  .panel h2 {{ margin: 0 0 10px; font-size: 14px; text-transform: uppercase; letter-spacing: 0.04em; color: #334155; }}
  .reasons {{ margin: 8px 0 0 18px; color: var(--fail); font-size: 13px; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }}
  button {{
    border: 1px solid var(--line); background: #fff; color: var(--ink); border-radius: 6px;
    padding: 6px 11px; font-size: 12px; font-weight: 600; cursor: pointer;
  }}
  button:hover {{ background: #f1f5f9; }}
  button.primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  button.primary:hover {{ opacity: 0.92; }}
  input[type="text"], input[type="number"] {{
    border: 1px solid var(--line); border-radius: 6px; padding: 5px 8px; font-size: 12px; font-family: var(--mono);
  }}
  input[type="number"] {{ width: 62px; text-align: right; }}
  input[type="range"] {{ flex: 1; min-width: 140px; accent-color: var(--accent); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th, td {{ padding: 7px 8px; border-bottom: 1px solid var(--line); text-align: left; }}
  th {{ background: #f8fafc; font-weight: 600; color: #334155; }}
  .mono {{ font-family: var(--mono); }}
  .log-box {{
    background: #0f172a; color: #e2e8f0; border-radius: 8px; padding: 12px;
    font-family: var(--mono); font-size: 11.5px; height: 270px; overflow-y: auto;
  }}
  .log-line {{ padding: 2px 6px; border-radius: 4px; white-space: pre-wrap; }}
  .log-line.active {{ background: #1e293b; border-left: 3px solid #2dd4bf; color: #f8fafc; }}
  .log-line.dim {{ opacity: 0.42; }}
  .pill {{ display: inline-block; background: #f1f5f9; border: 1px solid var(--line); border-radius: 5px; padding: 2px 7px; font-size: 11px; font-family: var(--mono); margin: 2px 4px 2px 0; }}
  .detail-box {{ background: #f8fafc; border: 1px solid var(--line); border-radius: 8px; padding: 12px; font-size: 12.5px; }}
  svg.pareto {{ width: 100%; height: 250px; background: #fcfcfd; border: 1px solid var(--line); border-radius: 8px; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div>
      <h1 id="wb-title">VeriDeck Balance Workbench</h1>
      <div class="sub" id="wb-meta"></div>
    </div>
    <div id="wb-badge"></div>
  </div>

  <div class="panel" id="decision-panel" style="border-left:4px solid var(--accent);">
    <h2>00 / Designer Decision Brief (Actionable Triage)</h2>
    <div id="decision-brief" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;font-size:12.5px;"></div>
  </div>

  <div class="kpis" id="kpi-row"></div>

  <div class="panel" id="reasons-panel">
    <h2>01 / CI Regression Gate &amp; Cross-Version Counterfactual Verdict</h2>
    <div id="cv-summary" style="font-size:13px;margin-bottom:6px;"></div>
    <div id="gate-reasons"></div>
  </div>

  <div class="grid-2">
    <div class="panel" style="margin-bottom:0;">
      <h2>02 / Multi-Objective Pareto Frontier (Edit Cost × Balance Loss)</h2>
      <svg class="pareto" id="pareto-svg" viewBox="0 0 520 250"></svg>
      <div class="detail-box" id="pareto-detail" style="margin-top:10px;">Click any frontier point to inspect card/rule edits and export <code>patch.json</code>.</div>
    </div>

    <div class="panel" style="margin-bottom:0;">
      <h2>03 / Interactive Witness Replay Scrubber</h2>
      <div class="toolbar">
        <button id="btn-prev">Prev</button>
        <button id="btn-play" class="primary">Play</button>
        <button id="btn-next">Next</button>
        <input type="range" id="replay-slider" min="0" max="0" value="0" />
        <span class="mono" id="replay-step" style="font-size:11.5px;">0/0</span>
      </div>
      <div class="toolbar">
        <input type="text" id="replay-filter" placeholder="Filter events (e.g. Lane 0, Guard, Attack)..." style="flex:1;" />
        <button id="btn-copy-seed">Copy Seed</button>
      </div>
      <div id="witness-decks" style="margin-bottom:8px;font-size:11.5px;"></div>
      <div class="log-box" id="replay-log"></div>
    </div>
  </div>

  <div class="panel">
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
      <h2 style="margin:0;">04 / Live Card Stat Patch Builder</h2>
      <div class="toolbar" style="margin:0;">
        <span class="mono" id="live-edit-cost" style="font-size:12.5px;font-weight:700;color:var(--accent);">EditCost: 0.00</span>
        <button id="btn-reset-patch">Reset</button>
        <button id="btn-export-patch" class="primary">Download patch.json</button>
      </div>
    </div>
    <div style="overflow-x:auto;">
      <table>
        <thead><tr><th>Card</th><th>Type</th><th>Base Stats</th><th>Cost</th><th>Atk</th><th>HP</th><th>Ablation ΔWR</th><th>Status</th></tr></thead>
        <tbody id="patch-tbody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const DATA = {embedded_json};

function esc(s) {{
  return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}}
function downloadJson(filename, obj) {{
  const blob = new Blob([JSON.stringify(obj, null, 2)], {{type: "application/json"}});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 500);
}}

(function initWorkbench() {{
  const v = DATA.verify || {{}};
  const base = v.baseline || {{}};
  const pat = v.patched || {{}};
  const cv = v.cross_version || {{}};
  const passed = Boolean(v.gate_passed);

  document.getElementById("wb-title").textContent = "VeriDeck v" + DATA.version + " Workbench — " + DATA.title;
  document.getElementById("wb-meta").textContent =
    "Rules: " + (v.rules_file || "external") + "  |  Patch: " + (v.patch_file || "N/A") +
    "  |  Seed: " + (v.seed_str || v.seed || 0);
  document.getElementById("wb-badge").innerHTML =
    '<span class="badge ' + (passed ? "pass" : "fail") + '">' + (passed ? "CI GATE PASS" : "CI GATE FAIL") + '</span>';

  const lossDelta = Number(v.loss_delta ?? ((v.patched_loss || 0) - (v.base_loss || 0)));
  // --- 00 / Decision-First Executive Brief ---
  const fw = v.failure_witness || {{}};
  const cvWit = cv.witness || {{}};
  const patWit = pat.witness || {{}};
  const activeWitness = (fw.replay_log && fw.replay_log.length)
    ? {{ seed_str: fw.seed_str || fw.seed, source: fw.source || "failure_witness", replay_log: fw.replay_log, br_deck: fw.p0_build || cv.deck || [] }}
    : ((cvWit.patched_replay_log && cvWit.patched_replay_log.length)
      ? {{ seed_str: cvWit.seed_str || cvWit.seed, source: "cross_version_twin", replay_log: cvWit.patched_replay_log, br_deck: cvWit.br_deck || cv.deck || [] }}
      : {{ seed_str: patWit.seed_str || patWit.seed || v.seed_str || v.seed, source: "red_team_psro", replay_log: patWit.replay_log || [], br_deck: patWit.br_deck || [] }});
  const culpritList = (cv.deck && cv.deck.length)
    ? cv.deck.slice(0, 6).join(", ")
    : ((v.modified_cards && v.modified_cards.length)
      ? v.modified_cards.map(c => c.name).join(", ")
      : ((activeWitness.br_deck && activeWitness.br_deck.length) ? activeWitness.br_deck.slice(0, 6).join(", ") : "None flagged"));
  const topFix = (DATA.pareto || []).slice().sort((a, b) => Number(a.holdout_patched_loss) - Number(b.holdout_patched_loss))[0];
  const fixSummary = topFix
    ? esc(topFix.label) + ' (Cost ' + Number(topFix.edit_cost).toFixed(2) + ', ΔLoss ' + Number(topFix.holdout_loss_delta || 0).toFixed(4) +
      (topFix.mechanic_preservation_score !== undefined ? ', Pres ' + Number(topFix.mechanic_preservation_score).toFixed(3) : '') + ')'
    : 'Run `verideck autobalance` to compute preservation-aware Pareto fixes.';
  const sb = v.search_budget || {{}};
  const escInfo = v.escalation || {{}};
  const budgetSummary = Object.keys(sb).length
    ? [sb.budget_tier && sb.budget_tier !== "custom" ? "tier=" + sb.budget_tier : "",
       sb.pop_size ? "pop=" + sb.pop_size + "×" + (sb.generations || "?") + "g" : "",
       sb.games ? "games=" + sb.games : "",
       sb.psro_rounds ? "PSRO=" + sb.psro_rounds : "",
       (sb.holdout_games || sb.red_team_holdout_games) ? "Hold-out=" + (sb.holdout_games || sb.red_team_holdout_games) + "g" : "",
       escInfo.enabled ? (escInfo.escalated ? "Adaptive=ESCALATED" : "Adaptive=" + (escInfo.decision || "stage1")) : ""].filter(Boolean).join(" | ")
    : "Default search budget";
  const decisionCards = [
    ["1. Why Gate " + (passed ? "Passed" : "Failed"),
      (v.gate_reasons && v.gate_reasons.length) ? esc(v.gate_reasons[0]) : "Zero balance regression violations."],
    ["2. Culprit Build / Edits", esc(culpritList)],
    ["3. Reproducible Replay Seed", "<code>" + esc(activeWitness.seed_str || 0) + "</code> (" + esc(activeWitness.source) + ", " + activeWitness.replay_log.length + " events)"],
    ["4. Recommended Fix", fixSummary],
    ["5. Residual Risk & Search Budget", "<code>" + esc(budgetSummary) + "</code> — Empirical Exploitability is a finite-budget BR lower bound."],
  ];
  document.getElementById("decision-brief").innerHTML = decisionCards.map(([h, b]) =>
    '<div class="detail-box"><div style="font-size:11px;font-weight:700;text-transform:uppercase;color:var(--muted);margin-bottom:4px;">' + esc(h) + '</div><div>' + b + '</div></div>'
  ).join("");

  const kpis = [
    ["Composite Loss", (v.patched_loss ?? 0).toFixed(4), "Base " + (v.base_loss ?? 0).toFixed(4) + " (" + (lossDelta >= 0 ? "+" : "") + lossDelta.toFixed(4) + ")"],
    ["Empirical Exploit (BR LB)", ((pat.exploitability || 0) * 100).toFixed(1) + "%", "Base " + ((base.exploitability || 0) * 100).toFixed(1) + "% | " + (pat.red_team_status || "N/A")],
    ["Cross-Ver Causal Δ", cv.games > 0 ? ((cv.causal_delta || 0) * 100 >= 0 ? "+" : "") + ((cv.causal_delta || 0) * 100).toFixed(1) + "%" : "N/A",
      cv.games > 0 ? ((cv.br_wr || 0.5) * 100).toFixed(1) + "% vs " + ((cv.base_wr || 0.5) * 100).toFixed(1) + "% (z=" + (cv.diff_z || 0).toFixed(2) + ")" : "No cross-version games"],
    ["Meta Entropy", (pat.norm_entropy || 0).toFixed(3), "Base " + (base.norm_entropy || 0).toFixed(3)],
    ["First-Player WR", ((pat.first_player_wr || 0.5) * 100).toFixed(1) + "%", "Base " + ((base.first_player_wr || 0.5) * 100).toFixed(1) + "% | Loops=" + (pat.infinite_loops || 0)],
  ];
  document.getElementById("kpi-row").innerHTML = kpis.map(([l, val, sub]) =>
    '<div class="kpi"><div class="kpi-lbl">' + esc(l) + '</div><div class="kpi-val">' + esc(val) + '</div><div class="kpi-sub">' + esc(sub) + '</div></div>'
  ).join("");

  if (cv.games > 0) {{
    const twin = cv.witness || {{}};
    const wLbl = w => w === 0 ? "P0 Win" : (w === 1 ? "P1 Win" : "Draw");
    const twinBlock = (twin.patched_replay_log && twin.patched_replay_log.length)
      ? '<div style="margin-top:8px;padding-top:8px;border-top:1px solid #e2e8f0;font-size:12px;">' +
        '<strong>Counterfactual Twin Witness</strong> (' + (twin.causal_flip ? '<span style="color:var(--fail);font-weight:700;">CAUSAL FLIP</span> · ' : '') +
        'Seed <code>' + esc(twin.seed_str || twin.seed) + '</code> · Baseline: <strong>' + wLbl(twin.base_winner) + ' (' + esc(Number(twin.base_turns || 0)) + 'T)</strong> → Patched: <strong>' + wLbl(twin.patched_winner) + ' (' + esc(Number(twin.patched_turns || 0)) + 'T)</strong>)' +
        '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:6px;">' +
        '<pre class="mono" style="background:#1e293b;color:#cbd5e1;padding:8px;border-radius:6px;font-size:11px;max-height:150px;overflow:auto;margin:0;">[BASELINE ' + esc(Number(twin.base_turns || 0)) + 'T]\\n' + esc((twin.base_replay_log || []).slice(0, 18).join('\\n')) + '</pre>' +
        '<pre class="mono" style="background:#0f172a;color:#f8fafc;padding:8px;border-radius:6px;font-size:11px;max-height:150px;overflow:auto;margin:0;">[PATCHED ' + esc(Number(twin.patched_turns || 0)) + 'T]\\n' + esc((twin.patched_replay_log || []).slice(0, 18).join('\\n')) + '</pre>' +
        '</div></div>'
      : '';
    document.getElementById("cv-summary").innerHTML =
      "<strong>Cross-Version Meta Break (CRN Counterfactual):</strong> " +
      ((cv.br_wr || 0.5) * 100).toFixed(1) + "% WR vs " + ((cv.base_wr || 0.5) * 100).toFixed(1) +
      "% baseline counterfactual (<code>" + (((cv.causal_delta || 0) * 100) >= 0 ? "+" : "") + ((cv.causal_delta || 0) * 100).toFixed(1) +
      "%</code>, <code>z=" + (cv.diff_z || 0).toFixed(2) + "</code>, 95% CI low <code>" + ((cv.ci_low || 0) * 100).toFixed(1) + "%</code>, " + cv.games + " games)" + twinBlock;
  }} else {{
    document.getElementById("cv-summary").textContent = "Cross-version counterfactual telemetry not present in this report.";
  }}

  const reasons = v.gate_reasons || [];
  document.getElementById("gate-reasons").innerHTML = reasons.length
    ? '<ul class="reasons">' + reasons.map(r => '<li>' + esc(r) + '</li>').join("") + '</ul>'
    : '<div style="color:var(--pass);font-size:13px;font-weight:600;">All CI regression thresholds satisfied with zero violations.</div>';

  // --- 02 / Interactive Pareto Frontier ---
  const svg = document.getElementById("pareto-svg");
  const detailBox = document.getElementById("pareto-detail");
  const pts = (DATA.pareto || []).slice().sort((a, b) => a.edit_cost - b.edit_cost);
  if (!pts.length) {{
    svg.innerHTML = '<text x="260" y="128" text-anchor="middle" fill="#64748b" font-size="13">No Pareto frontier JSON provided (pass --pareto-json to enable interactive frontier).</text>';
  }} else {{
    const padL = 56, padR = 24, padT = 22, padB = 38;
    const W = 520, H = 250;
    const xs = pts.map(p => Number(p.edit_cost));
    const ys = pts.map(p => Number(p.holdout_patched_loss));
    const minX = Math.min(0, Math.min(...xs)), maxX = Math.max(1, Math.max(...xs) * 1.15);
    const minY = Math.min(...ys) * 0.92, maxY = Math.max(...ys) * 1.08 + 0.01;
    const sx = x => padL + ((x - minX) / (maxX - minX || 1)) * (W - padL - padR);
    const sy = y => H - padB - ((y - minY) / (maxY - minY || 1)) * (H - padT - padB);

    let g = '<line x1="'+padL+'" y1="'+(H-padB)+'" x2="'+(W-padR)+'" y2="'+(H-padB)+'" stroke="#cbd5e1"/>';
    g += '<line x1="'+padL+'" y1="'+padT+'" x2="'+padL+'" y2="'+(H-padB)+'" stroke="#cbd5e1"/>';
    [0, 0.5, 1].forEach(t => {{
      const xv = minX + t * (maxX - minX), xp = sx(xv).toFixed(1);
      g += '<line x1="'+xp+'" y1="'+(H-padB)+'" x2="'+xp+'" y2="'+(H-padB+4)+'" stroke="#94a3b8"/>';
      g += '<text x="'+xp+'" y="'+(H-padB+15)+'" text-anchor="middle" fill="#64748b" font-size="9.5" font-family="monospace">'+xv.toFixed(1)+'</text>';
      const yv = minY + t * (maxY - minY), yp = sy(yv).toFixed(1);
      g += '<line x1="'+(padL-4)+'" y1="'+yp+'" x2="'+padL+'" y2="'+yp+'" stroke="#94a3b8"/>';
      g += '<text x="'+(padL-7)+'" y="'+(Number(yp)+3)+'" text-anchor="end" fill="#64748b" font-size="9.5" font-family="monospace">'+yv.toFixed(2)+'</text>';
    }});
    g += '<text x="'+(W/2)+'" y="'+(H-6)+'" text-anchor="middle" fill="#475569" font-size="11">Edit Cost (L1 Disruption)</text>';
    g += '<text x="14" y="'+(H/2)+'" text-anchor="middle" fill="#475569" font-size="11" transform="rotate(-90 14 '+(H/2)+')">Hold-out Loss</text>';
    const poly = pts.map(p => sx(p.edit_cost).toFixed(1) + "," + sy(p.holdout_patched_loss).toFixed(1)).join(" ");
    g += '<polyline fill="none" stroke="#0f766e" stroke-width="2" stroke-dasharray="4 3" points="' + poly + '"/>';
    pts.forEach((p, i) => {{
      const cx = sx(p.edit_cost).toFixed(1), cy = sy(p.holdout_patched_loss).toFixed(1);
      g += '<circle class="pf-dot" data-idx="'+i+'" cx="'+cx+'" cy="'+cy+'" r="7" fill="#0f766e" stroke="#fff" stroke-width="2" style="cursor:pointer;"/>';
      g += '<text x="'+cx+'" y="'+(Number(cy)-11)+'" text-anchor="middle" fill="#0f172a" font-size="10.5" font-family="monospace">#'+(i+1)+'</text>';
    }});
    svg.innerHTML = g;

    function selectPoint(idx) {{
      const p = pts[idx];
      svg.querySelectorAll(".pf-dot").forEach((el, j) => {{
        el.setAttribute("fill", j === idx ? "#b91c1c" : "#0f766e");
        el.setAttribute("r", j === idx ? "9" : "7");
      }});
      const presTxt = (p.mechanic_preservation_score !== undefined)
        ? ' | Preservation=' + Number(p.mechanic_preservation_score).toFixed(3) : '';
      detailBox.innerHTML =
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
        '<div><strong>Pareto #' + (idx + 1) + ':</strong> ' + esc(p.label) + '</div>' +
        '<button class="primary" id="btn-dl-pf">Download patch.json</button></div>' +
        '<div class="mono" style="font-size:11.5px;color:#475569;margin-top:6px;">' +
        'EditCost=' + Number(p.edit_cost).toFixed(2) + ' | Hold-out Loss=' + Number(p.holdout_patched_loss).toFixed(4) +
        ' (' + (Number(p.holdout_loss_delta) >= 0 ? "+" : "") + Number(p.holdout_loss_delta).toFixed(4) + ')' +
        presTxt + ' | Exploit=' + (Number(p.holdout_exploitability || 0) * 100).toFixed(1) + '%</div>';
      document.getElementById("btn-dl-pf").onclick = () => downloadJson("pareto_" + (idx + 1) + "_patch.json", {{
        cards: p.cards || [], rules: p.rules || {{}}, meta: {{ label: p.label, edit_cost: p.edit_cost }}
      }});
    }}
    svg.querySelectorAll(".pf-dot").forEach(el => {{
      el.addEventListener("click", () => selectPoint(Number(el.getAttribute("data-idx"))));
    }});
    selectPoint(0);
  }}

  // --- 03 / Interactive Witness Replay Scrubber (100% fallback across failure_witness / CV twin / PSRO) ---
  const witness = activeWitness;
  const lines = witness.replay_log || [];
  const slider = document.getElementById("replay-slider");
  const stepLbl = document.getElementById("replay-step");
  const logBox = document.getElementById("replay-log");
  const filterInp = document.getElementById("replay-filter");
  const decksEl = document.getElementById("witness-decks");
  let curStep = Math.max(0, lines.length - 1);
  let playTimer = null;

  if (witness.br_deck && witness.br_deck.length) {{
    const cnt = {{}};
    witness.br_deck.forEach(c => cnt[c] = (cnt[c] || 0) + 1);
    decksEl.innerHTML = '<strong>Counter-Build:</strong> ' +
      Object.entries(cnt).sort().map(([k, n]) => '<span class="pill">' + esc(k) + '×' + n + '</span>').join("");
  }} else {{
    decksEl.textContent = "No counter-build witness recorded.";
  }}

  slider.max = Math.max(0, lines.length - 1);
  slider.value = curStep;

  function renderReplay() {{
    const q = (filterInp.value || "").trim().toLowerCase();
    stepLbl.textContent = lines.length ? (curStep + 1) + "/" + lines.length : "0/0";
    if (!lines.length) {{
      logBox.innerHTML = '<div class="log-line dim">No replay log available for this verification run.</div>';
      return;
    }}
    logBox.innerHTML = lines.map((ln, idx) => {{
      if (q && !String(ln).toLowerCase().includes(q)) return "";
      const cls = idx === curStep ? "log-line active" : (idx > curStep ? "log-line dim" : "log-line");
      return '<div class="' + cls + '" data-i="' + idx + '">' + esc(ln) + '</div>';
    }}).join("");
    const activeEl = logBox.querySelector(".log-line.active");
    if (activeEl) activeEl.scrollIntoView({{ block: "nearest" }});
  }}
  slider.oninput = () => {{ curStep = Number(slider.value); renderReplay(); }};
  filterInp.oninput = renderReplay;
  document.getElementById("btn-prev").onclick = () => {{ curStep = Math.max(0, curStep - 1); slider.value = curStep; renderReplay(); }};
  document.getElementById("btn-next").onclick = () => {{ curStep = Math.min(Math.max(0, lines.length - 1), curStep + 1); slider.value = curStep; renderReplay(); }};
  document.getElementById("btn-play").onclick = function() {{
    if (playTimer) {{
      clearInterval(playTimer); playTimer = null; this.textContent = "Play"; return;
    }}
    if (curStep >= lines.length - 1) curStep = 0;
    this.textContent = "Pause";
    playTimer = setInterval(() => {{
      if (curStep >= lines.length - 1) {{ clearInterval(playTimer); playTimer = null; document.getElementById("btn-play").textContent = "Play"; return; }}
      curStep += 1; slider.value = curStep; renderReplay();
    }}, 350);
  }};
  document.getElementById("btn-copy-seed").onclick = () => {{
    const s = String(witness.seed_str || witness.seed || v.seed_str || v.seed || 0);
    if (navigator.clipboard) navigator.clipboard.writeText(s);
    document.getElementById("btn-copy-seed").textContent = "Copied: " + s.slice(0, 12);
    setTimeout(() => document.getElementById("btn-copy-seed").textContent = "Copy Seed", 1600);
  }};
  renderReplay();

  // --- 04 / Live Card Stat Patch Builder ---
  const cards = (DATA.cards || []).map(c => ({{ ...c }}));
  const edits = cards.map(c => ({{ cost: c.cost, atk: c.atk, hp: c.hp }}));
  const tbody = document.getElementById("patch-tbody");
  const costLbl = document.getElementById("live-edit-cost");

  function calcPatchAndCost() {{
    const patchCards = [];
    let totalCost = 0.0;
    cards.forEach((c, i) => {{
      const e = edits[i];
      const dc = e.cost - c.cost, da = e.atk - c.atk, dh = e.hp - c.hp;
      const isSpell = c.type === "spell";
      const diffObj = {{ name: c.name }};
      let changed = false;
      if (dc !== 0) {{ diffObj.cost = e.cost; changed = true; }}
      if (!isSpell && da !== 0) {{ diffObj.atk = e.atk; changed = true; }}
      if (!isSpell && dh !== 0) {{ diffObj.hp = e.hp; changed = true; }}
      if (changed) {{
        patchCards.push(diffObj);
        totalCost += 1.0 + 0.5 * Math.abs(dc) + 0.25 * (Math.abs(isSpell ? 0 : da) + Math.abs(isSpell ? 0 : dh));
      }}
      const stEl = document.getElementById("st-" + i);
      if (stEl) stEl.innerHTML = changed ? '<span class="badge fail">EDITED</span>' : '<span style="color:#94a3b8;">unchanged</span>';
    }});
    costLbl.textContent = "EditCost: " + totalCost.toFixed(2) + " (" + patchCards.length + " cards)";
    return {{ cards: patchCards, rules: {{}} }};
  }}

  if (!cards.length) {{
    tbody.innerHTML = '<tr><td colspan="8" style="color:#64748b;">No card table loaded (pass --cards-csv from table_patch_mapper.py export).</td></tr>';
  }} else {{
    tbody.innerHTML = cards.map((c, i) => {{
      const dis = c.type === "spell" ? "disabled" : "";
      const dwr = (Number(c.ablation_delta || 0) * 100);
      return '<tr>' +
        '<td><strong>' + esc(c.name) + '</strong></td>' +
        '<td class="mono">' + esc(c.type) + '</td>' +
        '<td class="mono">C' + c.cost + ' ' + c.atk + '/' + c.hp + '</td>' +
        '<td><input type="number" min="0" max="15" value="' + c.cost + '" data-i="' + i + '" data-f="cost" /></td>' +
        '<td><input type="number" min="0" max="30" value="' + c.atk + '" data-i="' + i + '" data-f="atk" ' + dis + ' /></td>' +
        '<td><input type="number" min="0" max="30" value="' + c.hp + '" data-i="' + i + '" data-f="hp" ' + dis + ' /></td>' +
        '<td class="mono">' + (dwr >= 0 ? "+" : "") + dwr.toFixed(1) + '%</td>' +
        '<td id="st-' + i + '"></td></tr>';
    }}).join("");
    tbody.querySelectorAll("input[type='number']").forEach(inp => {{
      inp.addEventListener("input", () => {{
        const i = Number(inp.getAttribute("data-i"));
        const f = inp.getAttribute("data-f");
        const parsed = parseInt(inp.value, 10);
        const minVal = (f === "hp") ? 1 : 0;
        const maxVal = (f === "cost") ? 20 : ((f === "atk") ? 30 : 50);
        edits[i][f] = Number.isFinite(parsed) ? Math.min(maxVal, Math.max(minVal, parsed)) : cards[i][f];
        calcPatchAndCost();
      }});
    }});
    calcPatchAndCost();
  }}
  document.getElementById("btn-reset-patch").onclick = () => {{
    cards.forEach((c, i) => {{ edits[i] = {{ cost: c.cost, atk: c.atk, hp: c.hp }}; }});
    tbody.querySelectorAll("input[type='number']").forEach(inp => {{
      const i = Number(inp.getAttribute("data-i"));
      const f = inp.getAttribute("data-f");
      inp.value = cards[i][f];
    }});
    calcPatchAndCost();
  }};
  document.getElementById("btn-export-patch").onclick = () => downloadJson("edited_patch.json", calcPatchAndCost());
}})();
</script>
</body>
</html>
"""


def _run_self_test(out_path: Path | None) -> int:
    sample_verify = {
        "mode": "patch_verify",
        "rules_file": "LoCM_TwoLane_baseline",
        "patch_file": "locm_broken_vampiric_steel_1cost",
        "seed": 34001,
        "seed_str": "34001",
        "gate_passed": False,
        "gate_reasons": [
            "Cross-Version Meta Break detected: patched build dominates baseline meta (91.7% WR vs 47.9% base, +43.8% causal, z=5.12)"
        ],
        "base_loss": 0.6420,
        "patched_loss": 1.1840,
        "loss_delta": 0.5420,
        "cross_version": {
            "br_wr": 0.917, "base_wr": 0.479, "causal_delta": 0.438,
            "diff_z": 5.12, "ci_low": 0.805, "exploit": 0.417, "games": 48,
            "deck": ["Swift Scout", "Vampiric Steel", "Aegis Squire"],
            "witness": {
                "seed": 9988776655, "seed_str": "9988776655", "br_first": True, "causal_flip": True,
                "base_winner": 1, "base_turns": 8, "base_replay_log": ["T1 P0 Swift Scout", "RESULT: P1 wins in 8T"],
                "patched_winner": 0, "patched_turns": 4, "patched_replay_log": ["T1 P0 Swift Scout + Vampiric Steel", "RESULT: P0 wins in 4T"],
            },
        },
        "baseline": {"first_player_wr": 0.51, "exploitability": 0.04, "norm_entropy": 0.89, "infinite_loops": 0, "red_team_status": "ROBUST_META"},
        "patched": {
            "first_player_wr": 0.52, "exploitability": 0.31, "norm_entropy": 0.32, "infinite_loops": 0,
            "red_team_status": "UNCOUNTERED_THREAT",
            "witness": {
                "seed": 16329668893983629928,
                "seed_str": "16329668893983629928",
                "br_first": True,
                "turns": 5,
                "br_deck": ["Swift Scout", "Vampiric Steel", "Aegis Squire", "Vampiric Steel"],
                "replay_log": [
                    "P0 Build: Swift Scout, Vampiric Steel, Aegis Squire",
                    "T1 P0 summon Swift Scout (2/1 C) -> Lane 0",
                    "T2 P0 buff Swift Scout with Vampiric Steel -> (6/4 BCDW) in Lane 0",
                    "T2 P0 Lane 0: Swift Scout hits P1 for 6 (HP=24)",
                ],
            },
        },
        "modified_cards": [
            {"name": "Vampiric Steel", "base_cost": 4, "base_atk": 2, "base_hp": 2, "patched_delta": 0.29},
            {"name": "Iron Sentinel", "base_cost": 3, "base_atk": 2, "base_hp": 5, "patched_delta": -0.04},
        ],
    }
    sample_pareto = [
        {"label": "Vampiric Steel cost 1->2", "edit_cost": 1.5, "holdout_patched_loss": 0.812, "holdout_loss_delta": -0.372, "holdout_exploitability": 0.14, "cards": [{"name": "Vampiric Steel", "cost": 2}], "rules": {}},
        {"label": "Vampiric Steel cost 1->3 + Iron Sentinel hp 5->6", "edit_cost": 3.25, "holdout_patched_loss": 0.618, "holdout_loss_delta": -0.566, "holdout_exploitability": 0.05, "cards": [{"name": "Vampiric Steel", "cost": 3}, {"name": "Iron Sentinel", "hp": 6}], "rules": {}},
    ]
    # Regression-check real DSL extraction including spell cards (blank atk/hp CSV cells)
    core_duel = Path(__file__).resolve().parent.parent / "rules" / "core_duel.card"
    cards_for_test = _load_cards_from_rules(core_duel, sample_verify) if core_duel.exists() else _extract_cards_fallback(sample_verify)
    if core_duel.exists():
        assert any(c["type"] == "spell" for c in cards_for_test), "Expected spell cards from core_duel.card"
    html_str = build_workbench_html(sample_verify, sample_pareto, cards_for_test, title="Self-Test")
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html_str, encoding="utf-8")
        dest_desc = str(out_path.resolve())
    else:
        dest_desc = "<memory>"
    assert "00 / Designer Decision Brief" in html_str
    assert "02 / Multi-Objective Pareto Frontier" in html_str
    assert "03 / Interactive Witness Replay Scrubber" in html_str
    assert "04 / Live Card Stat Patch Builder" in html_str
    assert "16329668893983629928" in html_str
    assert "9988776655" in html_str and "Counterfactual Twin Witness" in html_str
    import re as _re, shutil as _shutil, subprocess as _sp, tempfile as _tf
    if _shutil.which("node"):
        scripts = _re.findall(r"<script[^>]*>(.*?)</script>", html_str, flags=_re.S)
        with _tf.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as jf:
            jf.write("\n".join(scripts))
            jp = Path(jf.name)
        try:
            chk = _sp.run(["node", "--check", str(jp)], capture_output=True, text=True)
            assert chk.returncode == 0, f"Generated Workbench HTML JS syntax error:\n{chk.stderr}"
        finally:
            jp.unlink(missing_ok=True)
    print(f"[PASS] workbench_generator self-test (v{WORKBENCH_VERSION}) -> {dest_desc} ({len(html_str)} bytes, {len(cards_for_test)} cards, js_syntax=OK)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=f"VeriDeck v{WORKBENCH_VERSION} Interactive Local Balance Workbench Generator")
    ap.add_argument("--verify-json", default=None, help="Path to patch_verify JSON (C++ CLI or external_sim_bridge)")
    ap.add_argument("--pareto-json", default=None, help="Optional path to pareto_frontier.json or recommended_patch.json")
    ap.add_argument("--cards-csv", default=None, help="Optional path to cards.csv from table_patch_mapper.py export")
    ap.add_argument("--rules", default=None, help="Optional .card DSL path to populate full card table when --cards-csv is omitted")
    ap.add_argument("--title", default="", help="Optional workbench title")
    ap.add_argument("--out", default=None, help="Output single-file HTML workbench path (default: verideck_workbench.html)")
    ap.add_argument("--self-test", action="store_true", help="Run built-in self-test and emit sample workbench HTML")
    args = ap.parse_args()

    if args.self_test:
        return _run_self_test(Path(args.out) if args.out else None)
    out_path = Path(args.out or "verideck_workbench.html")
    if not args.verify_json:
        ap.error("--verify-json is required unless --self-test is specified")

    verify_data = json.loads(Path(args.verify_json).read_text(encoding="utf-8"))
    pareto_data = json.loads(Path(args.pareto_json).read_text(encoding="utf-8")) if args.pareto_json else None
    pareto_pts = _extract_pareto_points(pareto_data)
    if args.cards_csv:
        cards_table = _load_cards_csv(Path(args.cards_csv))
    elif args.rules:
        cards_table = _load_cards_from_rules(Path(args.rules), verify_data)
    else:
        cards_table = _extract_cards_fallback(verify_data)

    html_str = build_workbench_html(verify_data, pareto_pts, cards_table, title=args.title)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_str, encoding="utf-8")
    print(f"Interactive Balance Workbench generated: {out_path.resolve()} ({len(html_str)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
