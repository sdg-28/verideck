#!/usr/bin/env python3
"""
VeriDeck v4.2.0 Local Designer Web Workbench (Decision-First, Zero External Dependencies).

Pure Python stdlib (`http.server`) interactive UI for game designers:
  1. Browse any `.card` ruleset and edit card stats (cost/atk/hp) or global rules
     in a live spreadsheet view (powered by `table_patch_mapper.py`).
  2. One-click CI Balance Regression Gate (`--verify-patch` with automatic
     per-ruleset `--baseline-cache` reuse) displaying Gate Verdict, CRN Before/After
     metrics, Cross-Version Counterfactual Meta Break, and Reproducible Witness Replay.
  3. One-click Multi-Objective Pareto Auto-Balancer (`auto_balance.py`) rendering an
     interactive clickable 2D SVG Pareto Frontier (Balance Loss x Edit Cost) with
     instant `patch.json` download.
  4. Built-in `--self-test` mode for automated CI verification on an ephemeral port.

Usage:
  python python/workbench.py --cli ./build/verideck_cli --port 8765
  python python/workbench.py --cli ./build/verideck_cli --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import socketserver
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))

import external_auto_balance as eab  # noqa: E402
import external_sim_bridge as esb  # noqa: E402
import project_config as pcfg  # noqa: E402
import table_patch_mapper as tpm  # noqa: E402
import workbench_generator as wg  # noqa: E402

WORKBENCH_VERSION = "4.2.0"
MAX_BODY_BYTES = 1024 * 1024  # 1 MiB request cap


def find_cli(explicit: Optional[str]) -> Optional[Path]:
    if explicit:
        p = Path(explicit)
        if p.exists():
            return p.resolve()
        raise FileNotFoundError(f"CLI binary not found: {explicit}")
    for c in (
        REPO_ROOT / "build" / "Release" / "verideck_cli.exe",
        REPO_ROOT / "build" / "verideck_cli.exe",
        REPO_ROOT / "build" / "verideck_cli",
    ):
        if c.exists():
            return c.resolve()
    return None


def list_rulesets() -> List[str]:
    found: List[str] = []
    for base in (REPO_ROOT / "rules", REPO_ROOT / "benchmarks" / "regression_cases"):
        if base.exists():
            for p in sorted(base.rglob("*.card")):
                found.append(p.relative_to(REPO_ROOT).as_posix())
    return found


def _find_cpp_arena_bin() -> Optional[Path]:
    for c in (
        REPO_ROOT / "build" / "Release" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo",
    ):
        if c.exists():
            return c.resolve()
    return None


def list_project_configs() -> Dict[str, Dict[str, Any]]:
    """Strict server-side allowlist of vetted `verideck.project.json` configs (no blind repo globbing)."""
    found: Dict[str, Dict[str, Any]] = {}
    allowlisted = [REPO_ROOT / "examples" / "verideck.project.example.json"]
    for p in allowlisted:
        if not p.is_file():
            continue
        try:
            cfg, _ = pcfg.load_project_config(p)
            rel = p.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
            found[rel] = {
                "path": rel,
                "abs_path": p.resolve(),
                "project_name": str(cfg.get("project_name", rel)),
                "engine": str(cfg.get("engine", "external_stdio")),
                "mode": str(cfg.get("mode", "gate")),
                "budget_tier": str(cfg.get("budget_tier", "adaptive")),
            }
        except Exception:
            continue
    return found


def build_external_presets() -> Dict[str, Dict[str, Any]]:
    """Strictly allowlisted external JSON-Stdio engine presets (zero arbitrary shell execution)."""
    locm_script = REPO_ROOT / "examples" / "locm_stdio_server.py"
    locm_ok = locm_script.exists()
    arena_bin = _find_cpp_arena_bin()
    arena_ok = arena_bin is not None
    presets: Dict[str, Dict[str, Any]] = {
        "locm_clean": {
            "id": "locm_clean",
            "label": "Two-Lane LoCM-1.2 — Clean Control (Iron Sentinel +1 HP, Expected PASS)",
            "engine": "Python JSON-Stdio (examples/locm_stdio_server.py)",
            "expected": "PASS",
            "available": locm_ok,
            "base_cmd": [sys.executable, str(locm_script), "--serve", "--variant", "baseline"],
            "pat_cmd": [sys.executable, str(locm_script), "--serve", "--variant", "clean_patch"],
        },
        "locm_broken_item": {
            "id": "locm_broken_item",
            "label": "Two-Lane LoCM-1.2 — Bug: Vampiric Steel Green Item Snowball (Expected FAIL)",
            "engine": "Python JSON-Stdio (examples/locm_stdio_server.py)",
            "expected": "FAIL",
            "available": locm_ok,
            "base_cmd": [sys.executable, str(locm_script), "--serve", "--variant", "baseline"],
            "pat_cmd": [sys.executable, str(locm_script), "--serve", "--variant", "broken_item"],
        },
        "locm_broken_guard": {
            "id": "locm_broken_guard",
            "label": "Two-Lane LoCM-1.2 — Bug: Valkyrie Guard Wall Regression (Expected FAIL)",
            "engine": "Python JSON-Stdio (examples/locm_stdio_server.py)",
            "expected": "FAIL",
            "available": locm_ok,
            "base_cmd": [sys.executable, str(locm_script), "--serve", "--variant", "baseline"],
            "pat_cmd": [sys.executable, str(locm_script), "--serve", "--variant", "broken_guard"],
        },
        "locm_broken_burn": {
            "id": "locm_broken_burn",
            "label": "Two-Lane LoCM-1.2 — Bug: Arcane Flare Blue-Item Burn OTK (Expected FAIL)",
            "engine": "Python JSON-Stdio (examples/locm_stdio_server.py)",
            "expected": "FAIL",
            "available": locm_ok,
            "base_cmd": [sys.executable, str(locm_script), "--serve", "--variant", "baseline"],
            "pat_cmd": [sys.executable, str(locm_script), "--serve", "--variant", "broken_burn"],
        },
        "cpp_arena_clean": {
            "id": "cpp_arena_clean",
            "label": "C++20 2D Tactical Arena — Clean No-Op (Expected PASS)",
            "engine": "Standalone C++20 Binary (verideck_cpp_arena_demo)",
            "expected": "PASS",
            "available": arena_ok,
            "base_cmd": [str(arena_bin), "--label", "CppArena_v1.0", "--sniper-chrono-mult", "1.05"] if arena_bin else [],
            "pat_cmd": [str(arena_bin), "--label", "CppArena_v1.0_noop", "--sniper-chrono-mult", "1.05"] if arena_bin else [],
        },
        "cpp_arena_exploit": {
            "id": "cpp_arena_exploit",
            "label": "C++20 2D Tactical Arena — Bug: Sniper+Chrono Synergy Exploit (Expected FAIL)",
            "engine": "Standalone C++20 Binary (verideck_cpp_arena_demo)",
            "expected": "FAIL",
            "available": arena_ok,
            "base_cmd": [str(arena_bin), "--label", "CppArena_v1.0", "--sniper-chrono-mult", "1.05"] if arena_bin else [],
            "pat_cmd": [str(arena_bin), "--label", "CppArena_v1.1_exploit", "--sniper-chrono-mult", "2.35"] if arena_bin else [],
        },
    }
    return presets


def resolve_safe_rules_path(rel_path: str) -> Path:
    candidate = (REPO_ROOT / rel_path).resolve()
    try:
        candidate.relative_to(REPO_ROOT.resolve())
    except ValueError as exc:
        raise ValueError(f"Path escapes repository root: {rel_path}") from exc
    if not candidate.exists() or candidate.suffix != ".card":
        raise FileNotFoundError(f"Ruleset not found: {rel_path}")
    return candidate


def load_ruleset_payload(rel_path: str) -> Dict[str, Any]:
    path = resolve_safe_rules_path(rel_path)
    cards_out: List[Dict[str, Any]] = []
    rules_out: Dict[str, int] = {}
    with tempfile.TemporaryDirectory(prefix="vd_wb_parse_") as td:
        c_csv = Path(td) / "cards.csv"
        r_csv = Path(td) / "rules.csv"
        tpm.extract_dsl_to_tables(path, c_csv, r_csv)
        import csv as _csv
        with c_csv.open("r", encoding="utf-8-sig", newline="") as f:
            for r in _csv.DictReader(f):
                cards_out.append({
                    "name": (r.get("name") or "").strip(),
                    "type": (r.get("type") or "minion").strip().lower(),
                    "cost": int(float(r.get("cost") or 0)),
                    "atk": int(float(r.get("atk") or 0)),
                    "hp": int(float(r.get("hp") or 0)),
                })
        if r_csv.exists():
            with r_csv.open("r", encoding="utf-8-sig", newline="") as f:
                for r in _csv.DictReader(f):
                    k = (r.get("param") or r.get("rule") or "").strip()
                    v = (r.get("value") or "").strip()
                    if k and v:
                        try:
                            rules_out[k] = int(float(v))
                        except ValueError:
                            pass
    return {
        "path": rel_path,
        "cards": cards_out,
        "rules": rules_out,
    }


def _build_workbench_html() -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>VeriDeck v{WORKBENCH_VERSION} Designer Workbench</title>
<style>
  :root {{
    --bg: #f6f7f9; --card: #ffffff; --ink: #0f172a; --muted: #64748b;
    --line: #e2e8f0; --accent: #ea580c; --pass: #166534; --fail: #991b1b;
  }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
         background: var(--bg); color: var(--ink); margin: 0; padding: 20px; }}
  .wrap {{ max-width: 1240px; margin: 0 auto; }}
  header {{ display: flex; justify-content: space-between; align-items: center; gap: 12px;
            background: var(--card); border: 1px solid var(--line); border-radius: 12px;
            padding: 16px 20px; margin-bottom: 16px; flex-wrap: wrap; }}
  h1 {{ margin: 0; font-size: 19px; letter-spacing: -0.01em; }}
  .sub {{ font-size: 12px; color: var(--muted); margin-top: 3px; }}
  .controls {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
  select, input[type=number], button {{
    font: inherit; font-size: 13px; padding: 7px 11px; border-radius: 8px; border: 1px solid var(--line);
    background: #fff; color: var(--ink);
  }}
  button {{ cursor: pointer; font-weight: 600; }}
  button.primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  button.secondary {{ background: #0f172a; color: #fff; border-color: #0f172a; }}
  button:disabled {{ opacity: 0.5; cursor: wait; }}
  .grid {{ display: grid; grid-template-columns: 1.15fr 1fr; gap: 16px; align-items: start; }}
  @media (max-width: 960px) {{ .grid {{ grid-template-columns: 1fr; }} }}
  .panel {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 16px 18px; margin-bottom: 16px; }}
  .panel h2 {{ margin: 0 0 10px; font-size: 14px; text-transform: uppercase; letter-spacing: 0.04em; color: #334155; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th, td {{ padding: 6px 8px; border-bottom: 1px solid var(--line); text-align: left; }}
  th {{ background: #f8fafc; font-weight: 600; color: #475569; }}
  td input {{ width: 62px; padding: 4px 6px; font-size: 12px; }}
  tr.dirty td {{ background: #fff7ed; }}
  .badge {{ display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
  .badge.pass {{ background: #dcfce7; color: var(--pass); }}
  .badge.fail {{ background: #fee2e2; color: var(--fail); }}
  .rules-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(185px, 1fr)); gap: 8px; margin-top: 8px; }}
  .rule-box {{ border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; font-size: 12px; display: flex; justify-content: space-between; align-items: center; }}
  pre {{ background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 8px; font-size: 11.5px; overflow: auto; max-height: 240px; margin: 8px 0 0; }}
  .status {{ font-size: 12.5px; color: var(--muted); }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>VeriDeck v{WORKBENCH_VERSION} — Balance Regression &amp; Pareto Workbench</h1>
      <div class="sub">Edit cards/rules in-place · CRN Counterfactual CI Gate · Witness Replay · Loss × EditCost Pareto Frontier</div>
    </div>
    <div class="controls">
      <select id="rulesetSelect"></select>
      <label class="status">Games <input id="gamesInput" type="number" value="40" min="20" max="200" style="width:66px;" /></label>
      <label class="status">Iters <input id="itersInput" type="number" value="25" min="15" max="80" style="width:60px;" /></label>
      <button id="verifyBtn" class="primary">Run CI Gate</button>
      <button id="paretoBtn" class="secondary">Run Pareto Balancer</button>
      <button id="resetBtn">Reset Edits</button>
      <button id="exportBtn">Export patch.json</button>
      <button id="exportHtmlBtn">Export Offline HTML</button>
    </div>
  </header>

  <div class="grid">
    <div>
      <section class="panel">
        <h2>01 / Editable Card Balance Table</h2>
        <div id="editSummary" class="status" style="margin-bottom:8px;">Loading ruleset...</div>
        <div style="max-height:460px;overflow:auto;">
          <table>
            <thead><tr><th>Card</th><th>Type</th><th>Cost</th><th>Atk</th><th>HP</th></tr></thead>
            <tbody id="cardsBody"></tbody>
          </table>
        </div>
      </section>
      <section class="panel">
        <h2>02 / Global Rules</h2>
        <div id="rulesGrid" class="rules-grid"></div>
      </section>
    </div>

    <div>
      <section class="panel">
        <h2>03 / CI Regression Gate &amp; Counterfactual Verdict</h2>
        <div id="gateBox" class="status">Edit any card/rule (or leave unchanged for no-op) and click <strong>Run CI Gate</strong>.</div>
      </section>
      <section class="panel">
        <h2>04 / Interactive Pareto Frontier (Balance Loss × Edit Cost)</h2>
        <div id="paretoBox" class="status">Click <strong>Run Pareto Balancer</strong> to explore non-dominated minimal-edit patches.</div>
      </section>
    </div>
  </div>

  <section class="panel">
    <h2>05 / External JSON-Stdio Engine Gate &amp; Witness Replay (SubprocessSimPool)</h2>
    <div class="controls" style="margin-bottom:10px;">
      <select id="extPresetSelect" style="min-width:340px;"></select>
      <label class="status">Workers <input id="extWorkersInput" type="number" value="4" min="1" max="8" style="width:56px;" /></label>
      <button id="extVerifyBtn" class="primary">Run External Engine Gate</button>
      <button id="extRepairBtn" class="secondary">Auto-Repair C++20 Arena (RBF ES)</button>
    </div>
    <div id="extGateBox" class="status">Select an allowlisted external JSON-Stdio simulator preset (LoCM-1.2 or C++20 Arena) and click <strong>Run External Engine Gate</strong>, or click <strong>Auto-Repair C++20 Arena</strong> to run 3-seed RBF Surrogate-Assisted ES repair.</div>
  </section>

  <section class="panel">
    <h2>06 / Unified Project Config Runner (<code>verideck.project.v1</code>)</h2>
    <div class="controls" style="margin-bottom:10px;">
      <select id="projConfigSelect" style="min-width:340px;"></select>
      <select id="projModeSelect">
        <option value="doctor">Protocol Doctor (verideck.sim.v1)</option>
        <option value="gate">Adaptive CI Gate</option>
      </select>
      <button id="projRunBtn" class="primary">Run Project Config</button>
    </div>
    <div id="projResultBox" class="status">Select an allowlisted <code>verideck.project.json</code> configuration to run protocol diagnostics or adaptive CI gate directly from one file.</div>
  </section>
</div>

<script>
let baseState = {{ path: "", cards: [], rules: {{}} }};
let curCards = [];
let curRules = {{}};
let lastVerifyResult = null;
let lastParetoData = null;

function esc(s) {{
  return String(s ?? "").replace(/[&<>"']/g, ch => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}})[ch]);
}}

function computePatch() {{
  const cards = [];
  let editCost = 0.0;
  for (let i = 0; i < curCards.length; i++) {{
    const b = baseState.cards[i], c = curCards[i];
    const diff = {{}};
    let dc = 0, da = 0, dh = 0;
    if (c.cost !== b.cost) {{ diff.cost = c.cost; dc = Math.abs(c.cost - b.cost); }}
    if (c.type === "minion" && c.atk !== b.atk) {{ diff.atk = c.atk; da = Math.abs(c.atk - b.atk); }}
    if (c.type === "minion" && c.hp !== b.hp) {{ diff.hp = c.hp; dh = Math.abs(c.hp - b.hp); }}
    if (Object.keys(diff).length > 0) {{
      cards.push(Object.assign({{ name: c.name }}, diff));
      editCost += 1.0 + 0.5 * dc + 0.25 * (da + dh);
    }}
  }}
  const rules = {{}};
  for (const [k, v] of Object.entries(curRules)) {{
    if (v !== baseState.rules[k]) {{
      rules[k] = v;
      const stepScale = k === "hero_hp" ? 0.10 : 0.25;
      editCost += 2.0 + stepScale * Math.abs(v - baseState.rules[k]);
    }}
  }}
  return {{ cards, rules, editCost }};
}}

function refreshSummary() {{
  const p = computePatch();
  const n = p.cards.length + Object.keys(p.rules).length;
  document.getElementById("editSummary").textContent =
    n === 0 ? `Ruleset ${{baseState.path}} (${{curCards.length}} cards) · 0 pending edits (clean no-op)`
            : `Ruleset ${{baseState.path}} · ${{p.cards.length}} card edit(s), ${{Object.keys(p.rules).length}} rule edit(s) · L1 EditCost = ${{p.editCost.toFixed(1)}}`;
}}

function renderTables() {{
  const tbody = document.getElementById("cardsBody");
  tbody.innerHTML = "";
  curCards.forEach((c, idx) => {{
    const b = baseState.cards[idx];
    const tr = document.createElement("tr");
    const dirty = c.cost !== b.cost || c.atk !== b.atk || c.hp !== b.hp;
    if (dirty) tr.className = "dirty";
    const dis = c.type !== "minion" ? "disabled" : "";
    tr.innerHTML = `<td><strong>${{esc(c.name)}}</strong></td><td>${{esc(c.type)}}</td>
      <td><input type="number" min="0" max="20" value="${{c.cost}}" data-i="${{idx}}" data-f="cost" /></td>
      <td><input type="number" min="0" max="30" value="${{c.atk}}" data-i="${{idx}}" data-f="atk" ${{dis}} /></td>
      <td><input type="number" min="1" max="50" value="${{c.hp}}" data-i="${{idx}}" data-f="hp" ${{dis}} /></td>`;
    tbody.appendChild(tr);
  }});
  tbody.querySelectorAll("input").forEach(inp => {{
    inp.addEventListener("change", () => {{
      const i = Number(inp.dataset.i), f = inp.dataset.f;
      const parsed = parseInt(inp.value, 10);
      const minVal = f === "hp" ? 1 : 0;
      const maxVal = f === "cost" ? 20 : (f === "atk" ? 30 : 50);
      curCards[i][f] = Number.isFinite(parsed) ? Math.min(maxVal, Math.max(minVal, parsed)) : baseState.cards[i][f];
      renderTables();
    }});
  }});

  const rgrid = document.getElementById("rulesGrid");
  rgrid.innerHTML = "";
  Object.entries(curRules).forEach(([k, v]) => {{
    const div = document.createElement("div");
    div.className = "rule-box";
    if (v !== baseState.rules[k]) div.style.background = "#fff7ed";
    div.innerHTML = `<span>${{esc(k)}}</span><input type="number" value="${{v}}" style="width:62px;" />`;
    div.querySelector("input").addEventListener("change", (ev) => {{
      const parsed = parseInt(ev.target.value, 10);
      curRules[k] = Number.isFinite(parsed) ? parsed : baseState.rules[k];
      renderTables();
    }});
    rgrid.appendChild(div);
  }});
  refreshSummary();
}}

async function loadRuleset(path) {{
  const res = await fetch("/api/ruleset?path=" + encodeURIComponent(path));
  const data = await res.json();
  baseState = data;
  curCards = data.cards.map(x => ({{ ...x }}));
  curRules = {{ ...data.rules }};
  renderTables();
}}

function winLbl(w) {{
  return w === 0 ? "P0 Win" : (w === 1 ? "P1 Win" : "Draw");
}}

function renderDecisionBriefHtml(d) {{
  const cv = d.cross_version || {{}};
  const fw = d.failure_witness || {{}};
  const patWit = (d.patched && d.patched.witness) || {{}};
  const sb = d.search_budget || {{}};
  const escInfo = d.escalation || {{}};
  const culprit = (cv.deck && cv.deck.length)
    ? cv.deck.slice(0, 6).join(", ")
    : ((d.modified_cards && d.modified_cards.length) ? d.modified_cards.map(c => c.name).join(", ") : "None flagged");
  const wSeed = fw.seed_str || (cv.witness && (cv.witness.seed_str || cv.witness.seed)) || patWit.seed_str || patWit.seed || d.seed_str || d.seed || 0;
  const wSrc = fw.source || (cv.witness && cv.witness.patched_replay_log && cv.witness.patched_replay_log.length ? "cross_version_twin" : "red_team_psro");
  const why = (d.gate_reasons && d.gate_reasons.length) ? d.gate_reasons[0] : "Zero violations (PASS)";
  const bud = [
    sb.budget_tier && sb.budget_tier !== "custom" ? "tier=" + sb.budget_tier : "",
    sb.pop_size ? "pop=" + sb.pop_size + "×" + (sb.generations || "?") + "g" : "",
    sb.games ? "games=" + sb.games : "",
    sb.psro_rounds ? "PSRO=" + sb.psro_rounds : "",
    escInfo.enabled ? (escInfo.escalated ? "Adaptive=ESCALATED" : "Adaptive=" + (escInfo.decision || "stage1")) : "",
  ].filter(Boolean).join(" | ") || "default";
  return `<div style="margin:8px 0;padding:10px 12px;background:#f8fafc;border:1px solid #cbd5e1;border-left:4px solid ${{d.gate_passed ? '#15803d' : '#b91c1c'}};border-radius:8px;font-size:12px;">
    <div><strong>Decision Brief:</strong> ${{esc(why)}}</div>
    <div style="margin-top:4px;"><strong>Culprit:</strong> ${{esc(culprit)}} · <strong>Replay Seed:</strong> <code>${{esc(wSeed)}}</code> (${{esc(wSrc)}})</div>
    <div style="margin-top:4px;color:#475569;"><strong>Search Budget:</strong> <code>${{esc(bud)}}</code> — <em>Empirical Exploitability is a finite-budget BR lower bound.</em></div>
  </div>`;
}}

function renderTwinWitnessHtml(cv) {{
  const twin = (cv && cv.witness) || {{}};
  if (!twin.patched_replay_log || !twin.patched_replay_log.length) return "";
  return `<div style="margin-top:8px;font-size:12px;"><strong>Counterfactual Twin Witness</strong> (${{twin.causal_flip ? 'CAUSAL FLIP · ' : ''}}seed <code>${{esc(twin.seed_str || twin.seed)}}</code> · Base: ${{winLbl(twin.base_winner)}} (${{esc(Number(twin.base_turns||0))}}T) → Patched: ${{winLbl(twin.patched_winner)}} (${{esc(Number(twin.patched_turns||0))}}T))</div>
       <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:4px;">
         <pre style="max-height:170px;">[BASELINE ${{esc(Number(twin.base_turns||0))}}T]\\n${{esc((twin.base_replay_log||[]).slice(0,20).join("\\n"))}}</pre>
         <pre style="max-height:170px;">[PATCHED ${{esc(Number(twin.patched_turns||0))}}T]\\n${{esc((twin.patched_replay_log||[]).slice(0,20).join("\\n"))}}</pre>
       </div>`;
}}

function renderGateResult(d) {{
  lastVerifyResult = d;
  const box = document.getElementById("gateBox");
  const badge = d.gate_passed ? '<span class="badge pass">CI GATE PASS</span>' : '<span class="badge fail">CI GATE FAIL</span>';
  const cv = d.cross_version || {{}};
  const cvLine = cv.games > 0
    ? `<div style="margin-top:8px;font-size:12.5px;"><strong>Cross-Version Counterfactual:</strong> ${{(cv.br_wr*100).toFixed(1)}}% WR vs ${{(cv.base_wr*100).toFixed(1)}}% base (${{(cv.causal_delta*100)>=0?'+':''}}${{(cv.causal_delta*100).toFixed(1)}}%, z=${{cv.diff_z.toFixed(2)}}, CI low ${{(cv.ci_low*100).toFixed(1)}}%)</div>`
    : "";
  const twinHtml = renderTwinWitnessHtml(cv);
  const reasons = (d.gate_reasons || []).length
    ? `<ul style="margin:6px 0 0 18px;color:#991b1b;font-size:12.5px;">${{d.gate_reasons.map(r => `<li>${{esc(r)}}</li>`).join("")}}</ul>`
    : `<div style="margin-top:6px;color:#166534;font-size:12.5px;">Zero gate violations.</div>`;
  const wit = (d.patched && d.patched.witness) || {{}};
  const fw = d.failure_witness || {{}};
  const briefHtml = renderDecisionBriefHtml(d);
  const witHtml = (fw.replay_log && fw.replay_log.length && fw.source !== "cross_version_twin")
    ? `<div style="margin-top:10px;font-size:12px;"><strong>Failure Witness Replay</strong> (${{esc(fw.source)}} · seed <code>${{esc(fw.seed_str || fw.seed)}}</code>):</div><pre>${{esc(fw.replay_log.slice(0, 35).join("\\n"))}}</pre>`
    : ((wit.replay_log && wit.replay_log.length)
      ? `<div style="margin-top:10px;font-size:12px;"><strong>Red-Team Witness Replay</strong> (seed <code>${{esc(wit.seed_str || wit.seed)}}</code>, ${{wit.turns}}T):</div><pre>${{esc(wit.replay_log.slice(0, 35).join("\\n"))}}</pre>`
      : "");
  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <div>${{badge}} <span class="status" style="margin-left:8px;">cache=${{d.baseline_cache_hit ? "HIT" : "MISS"}}</span></div>
      <div style="font-size:13px;">Loss: <strong>${{d.base_loss.toFixed(4)}}</strong> → <strong>${{d.patched_loss.toFixed(4)}}</strong> (${{d.loss_delta>=0?'+':''}}${{d.loss_delta.toFixed(4)}})</div>
    </div>
    ${{briefHtml}}${{reasons}}${{cvLine}}
    <table style="margin-top:10px;">
      <thead><tr><th>Metric</th><th>Baseline</th><th>Patched</th></tr></thead>
      <tbody>
        <tr><td>First-Player WR</td><td>${{(d.baseline.first_player_wr*100).toFixed(1)}}%</td><td>${{(d.patched.first_player_wr*100).toFixed(1)}}%</td></tr>
        <tr><td>Meta Entropy (Norm)</td><td>${{d.baseline.norm_entropy.toFixed(3)}}</td><td>${{d.patched.norm_entropy.toFixed(3)}}</td></tr>
        <tr><td>Empirical Exploit (BR Lower Bound)</td><td>${{(d.baseline.exploitability*100).toFixed(1)}}%</td><td>${{(d.patched.exploitability*100).toFixed(1)}}% (${{esc(d.patched.red_team_status)}})</td></tr>
        <tr><td>Max |Card ΔWR|</td><td>${{(d.baseline.max_abs_card_delta*100).toFixed(1)}}%</td><td>${{(d.patched.max_abs_card_delta*100).toFixed(1)}}%</td></tr>
      </tbody>
    </table>${{twinHtml}}${{witHtml}}`;
}}

function renderPareto(d) {{
  lastParetoData = d;
  const box = document.getElementById("paretoBox");
  const pts = d.pareto_frontier || [];
  if (!pts.length) {{
    box.innerHTML = `<div class="status">${{esc(d.message || "No Hold-out verified Pareto improvements found.")}}</div>`;
    return;
  }}
  const maxC = Math.max(...pts.map(p => p.edit_cost), 2.0) * 1.15;
  const maxL = Math.max(...pts.map(p => p.holdout_patched_loss), 0.5) * 1.15;
  const minL = Math.min(...pts.map(p => p.holdout_patched_loss)) * 0.85;
  const W = 440, H = 200, pad = 36;
  const sx = c => pad + (c / maxC) * (W - 2 * pad);
  const sy = l => H - pad - ((l - minL) / Math.max(0.05, maxL - minL)) * (H - 2 * pad);
  const poly = pts.map(p => `${{sx(p.edit_cost).toFixed(1)}},${{sy(p.holdout_patched_loss).toFixed(1)}}`).join(" ");
  const circles = pts.map((p, i) =>
    `<circle cx="${{sx(p.edit_cost).toFixed(1)}}" cy="${{sy(p.holdout_patched_loss).toFixed(1)}}" r="6" fill="#ea580c" stroke="#fff" stroke-width="2" style="cursor:pointer;" onclick="applyPareto(${{i}})"><title>${{esc(p.label)}} (Cost ${{p.edit_cost}}, Loss ${{p.holdout_patched_loss}})</title></circle>`
  ).join("");
  window._lastPareto = pts;
  box.innerHTML = `
    <svg viewBox="0 0 ${{W}} ${{H}}" style="width:100%;max-width:${{W}}px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;">
      <line x1="${{pad}}" y1="${{H-pad}}" x2="${{W-pad}}" y2="${{H-pad}}" stroke="#94a3b8"/>
      <line x1="${{pad}}" y1="${{pad}}" x2="${{pad}}" y2="${{H-pad}}" stroke="#94a3b8"/>
      <polyline fill="none" stroke="#ea580c" stroke-width="2" points="${{poly}}"/>
      ${{circles}}
      <text x="${{W/2}}" y="${{H-8}}" text-anchor="middle" font-size="11" fill="#475569">Edit Cost (L1 Perturbation) →</text>
      <text x="12" y="${{H/2}}" transform="rotate(-90 12 ${{H/2}})" text-anchor="middle" font-size="11" fill="#475569">Hold-out Loss ↓</text>
    </svg>
    <div style="margin-top:8px;font-size:12px;">Click a point or row to load it into the editor:</div>
    <table style="margin-top:6px;">
      <thead><tr><th>Patch</th><th>EditCost</th><th>Hold-out Loss</th><th>Δ</th></tr></thead>
      <tbody>${{pts.map((p, i) => `<tr style="cursor:pointer;" onclick="applyPareto(${{i}})"><td><strong>${{esc(p.label)}}</strong></td><td>${{p.edit_cost}}</td><td>${{p.holdout_patched_loss}}</td><td style="color:#166534;">${{p.holdout_loss_delta}}</td></tr>`).join("")}}</tbody>
    </table>`;
}}

window.applyPareto = function(i) {{
  const p = (window._lastPareto || [])[i];
  if (!p) return;
  curCards = baseState.cards.map(x => ({{ ...x }}));
  curRules = {{ ...baseState.rules }};
  (p.cards || []).forEach(cp => {{
    const target = curCards.find(c => c.name === cp.name);
    if (target) Object.assign(target, cp);
  }});
  Object.assign(curRules, p.rules || {{}});
  renderTables();
}};

document.getElementById("verifyBtn").addEventListener("click", async () => {{
  const btn = document.getElementById("verifyBtn");
  btn.disabled = true;
  document.getElementById("gateBox").textContent = "Running C++20 CRN CI Regression Gate + Red-Team PSRO...";
  try {{
    const p = computePatch();
    const res = await fetch("/api/verify", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        rules_path: baseState.path,
        cards: p.cards,
        rules: p.rules,
        games: parseInt(document.getElementById("gamesInput").value, 10) || 40,
        iterations: parseInt(document.getElementById("itersInput").value, 10) || 25,
      }}),
    }});
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    renderGateResult(data);
  }} catch (err) {{
    document.getElementById("gateBox").innerHTML = `<span style="color:#991b1b;">Error: ${{esc(err.message)}}</span>`;
  }} finally {{ btn.disabled = false; }}
}});

document.getElementById("paretoBtn").addEventListener("click", async () => {{
  const btn = document.getElementById("paretoBtn");
  btn.disabled = true;
  document.getElementById("paretoBox").textContent = "Running Multi-Objective Pareto Auto-Balancer (Train -> Hold-out -> Final Confirm)...";
  try {{
    const res = await fetch("/api/autobalance", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        rules_path: baseState.path,
        games: Math.min(40, parseInt(document.getElementById("gamesInput").value, 10) || 20),
        iterations: Math.min(25, parseInt(document.getElementById("itersInput").value, 10) || 20),
      }}),
    }});
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    renderPareto(data);
  }} catch (err) {{
    document.getElementById("paretoBox").innerHTML = `<span style="color:#991b1b;">Error: ${{esc(err.message)}}</span>`;
  }} finally {{ btn.disabled = false; }}
}});

document.getElementById("resetBtn").addEventListener("click", () => {{
  curCards = baseState.cards.map(x => ({{ ...x }}));
  curRules = {{ ...baseState.rules }};
  renderTables();
}});

document.getElementById("exportBtn").addEventListener("click", () => {{
  const p = computePatch();
  const blob = new Blob([JSON.stringify({{ cards: p.cards, rules: p.rules }}, null, 2)], {{ type: "application/json" }});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "verideck_patch.json";
  a.click();
}});

document.getElementById("exportHtmlBtn").addEventListener("click", async () => {{
  try {{
    const res = await fetch("/api/export_static", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        rules_path: baseState.path,
        verify: lastVerifyResult || {{}},
        pareto: lastParetoData || {{}},
      }}),
    }});
    if (!res.ok) throw new Error("Export failed (HTTP " + res.status + ")");
    const htmlText = await res.text();
    const blob = new Blob([htmlText], {{ type: "text/html;charset=utf-8" }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "verideck_offline_workbench.html";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }} catch (err) {{
    alert("Offline HTML export failed: " + err.message);
  }}
}});

function renderExternalGateResult(d) {{
  const box = document.getElementById("extGateBox");
  const badge = d.gate_passed ? '<span class="badge pass">EXTERNAL GATE PASS</span>' : '<span class="badge fail">EXTERNAL GATE FAIL</span>';
  const cv = d.cross_version || {{}};
  const cvLine = cv.games > 0
    ? `<div style="margin-top:8px;font-size:12.5px;"><strong>Cross-Version Counterfactual:</strong> ${{(cv.br_wr*100).toFixed(1)}}% WR vs ${{(cv.base_wr*100).toFixed(1)}}% base (${{(cv.causal_delta*100)>=0?'+':''}}${{(cv.causal_delta*100).toFixed(1)}}%, z=${{cv.diff_z.toFixed(2)}}, CI low ${{(cv.ci_low*100).toFixed(1)}}%)</div>`
    : "";
  const twinHtml = renderTwinWitnessHtml(cv);
  const reasons = (d.gate_reasons || []).length
    ? `<ul style="margin:6px 0 0 18px;color:#991b1b;font-size:12.5px;">${{d.gate_reasons.map(r => `<li>${{esc(r)}}</li>`).join("")}}</ul>`
    : `<div style="margin-top:6px;color:#166534;font-size:12.5px;">Zero external gate violations.</div>`;
  const wit = (d.patched && d.patched.witness) || {{}};
  const fw = d.failure_witness || {{}};
  const briefHtml = renderDecisionBriefHtml(d);
  const witHtml = (fw.replay_log && fw.replay_log.length && fw.source !== "cross_version_twin")
    ? `<div style="margin-top:10px;font-size:12px;"><strong>Failure Witness Replay</strong> (${{esc(fw.source)}} · seed <code>${{esc(fw.seed_str || fw.seed)}}</code>):</div><pre>${{esc(fw.replay_log.slice(0, 35).join("\\n"))}}</pre>`
    : ((wit.replay_log && wit.replay_log.length)
      ? `<div style="margin-top:10px;font-size:12px;"><strong>Red-Team Witness Replay</strong> (seed <code>${{esc(wit.seed_str || wit.seed)}}</code>, ${{wit.turns}}T):</div><pre>${{esc(wit.replay_log.slice(0, 35).join("\\n"))}}</pre>`
      : "");
  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <div>${{badge}} <span class="status" style="margin-left:8px;">workers=${{esc(d.workers)}} · ${{esc(d.elapsed_s)}}s</span></div>
      <div style="font-size:13px;">Loss: <strong>${{d.base_loss.toFixed(4)}}</strong> → <strong>${{d.patched_loss.toFixed(4)}}</strong> (${{d.loss_delta>=0?'+':''}}${{d.loss_delta.toFixed(4)}})</div>
    </div>
    ${{briefHtml}}${{reasons}}${{cvLine}}${{twinHtml}}${{witHtml}}`;
}}

document.getElementById("extVerifyBtn").addEventListener("click", async () => {{
  const btn = document.getElementById("extVerifyBtn");
  const preset = document.getElementById("extPresetSelect").value;
  const workers = parseInt(document.getElementById("extWorkersInput").value, 10) || 4;
  btn.disabled = true;
  document.getElementById("extGateBox").innerHTML = `<span class="status">Running SubprocessSimPool (${{workers}} workers) on ${{esc(preset)}}...</span>`;
  try {{
    const res = await fetch("/api/external_verify", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ preset_id: preset, workers }}),
    }});
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    renderExternalGateResult(data);
  }} catch (err) {{
    document.getElementById("extGateBox").innerHTML = `<span style="color:#991b1b;">Error: ${{esc(err.message)}}</span>`;
  }} finally {{ btn.disabled = false; }}
}});

document.getElementById("extRepairBtn").addEventListener("click", async () => {{
  const btn = document.getElementById("extRepairBtn");
  const workers = parseInt(document.getElementById("extWorkersInput").value, 10) || 4;
  btn.disabled = true;
  document.getElementById("extGateBox").innerHTML = `<span class="status">Running 3-Seed RBF Surrogate-Assisted Auto-Repair (${{workers}} workers) on broken C++20 Arena (2.35x synergy + 0.35 seat skew)...</span>`;
  try {{
    const res = await fetch("/api/external_autobalance", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ preset_id: "cpp_arena_2d_broken", workers }}),
    }});
    const data = await res.json();
    if (data.error) throw new Error(data.error);
    const badge = data.success ? '<span class="badge pass">AUTO-REPAIR CONFIRMED</span>' : '<span class="badge fail">REPAIR FAILED</span>';
    const rec = data.recommended_label ? `<code>${{esc(data.recommended_label)}}</code>` : "N/A";
    document.getElementById("extGateBox").innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <div>${{badge}} <span class="status" style="margin-left:8px;">${{esc(data.elapsed_s)}}s · Pareto=${{(data.pareto_frontier||[]).length}} pts</span></div>
        <div style="font-size:13px;">Final Loss: <strong>${{Number(data.final_base_loss||0).toFixed(4)}}</strong> → <strong>${{Number(data.final_patched_loss||0).toFixed(4)}}</strong> (${{Number(data.final_loss_delta||0)>=0?'+':''}}${{Number(data.final_loss_delta||0).toFixed(4)}})</div>
      </div>
      <div style="margin-top:8px;font-size:12.5px;"><strong>Repaired Parameters:</strong> ${{rec}}</div>`;
  }} catch (err) {{
    document.getElementById("extGateBox").innerHTML = `<span style="color:#991b1b;">Error: ${{esc(err.message)}}</span>`;
  }} finally {{ btn.disabled = false; }}
}});

(async () => {{
  const res = await fetch("/api/rules");
  const data = await res.json();
  const sel = document.getElementById("rulesetSelect");
  data.rulesets.forEach(r => {{
    const opt = document.createElement("option");
    opt.value = r; opt.textContent = r;
    sel.appendChild(opt);
  }});
  sel.addEventListener("change", () => loadRuleset(sel.value));
  if (data.rulesets.length) loadRuleset(data.rulesets[0]);

  const extRes = await fetch("/api/external_presets");
  const extData = await extRes.json();
  const extSel = document.getElementById("extPresetSelect");
  (extData.presets || []).forEach(p => {{
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = p.available ? p.label : `[Unavailable: build binary] ${{p.label}}`;
    opt.disabled = !p.available;
    extSel.appendChild(opt);
  }});

  const projRes = await fetch("/api/project_configs");
  const projData = await projRes.json();
  const projSel = document.getElementById("projConfigSelect");
  (projData.configs || []).forEach(c => {{
    const opt = document.createElement("option");
    opt.value = c.path;
    opt.textContent = `${{c.project_name}} (${{c.path}} · tier=${{c.budget_tier}})`;
    projSel.appendChild(opt);
  }});
  document.getElementById("projRunBtn").addEventListener("click", async () => {{
    const btn = document.getElementById("projRunBtn");
    const cfgPath = projSel.value;
    const mode = document.getElementById("projModeSelect").value;
    if (!cfgPath) return;
    btn.disabled = true;
    document.getElementById("projResultBox").innerHTML = `<span class="status">Running ${{esc(mode)}} on ${{esc(cfgPath)}}...</span>`;
    try {{
      const r = await fetch("/api/project_run", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{ config_path: cfgPath, mode }}),
      }});
      const d = await r.json();
      if (d.error) throw new Error(d.error);
      if (mode === "doctor") {{
        const badge = d.passed ? '<span class="badge pass">PROTOCOL DOCTOR PASS</span>' : '<span class="badge fail">PROTOCOL DOCTOR FAIL</span>';
        const rows = Object.entries(d.checks || {{}}).map(([k, v]) => `<li><code>${{esc(k)}}</code>: <strong>${{v.passed ? 'PASS' : 'FAIL'}}</strong></li>`).join("");
        document.getElementById("projResultBox").innerHTML = `${{badge}} <span class="status" style="margin-left:8px;">${{esc(d.protocol_version)}} · ${{esc(d.elapsed_s)}}s</span><ul style="margin:6px 0 0 18px;font-size:12.5px;">${{rows}}</ul>`;
      }} else {{
        const badge = d.gate_passed ? '<span class="badge pass">PROJECT GATE PASS</span>' : '<span class="badge fail">PROJECT GATE FAIL</span>';
        document.getElementById("projResultBox").innerHTML = `${{badge}} <span class="status" style="margin-left:8px;">${{esc(d.elapsed_s)}}s</span>${{renderDecisionBriefHtml(d)}}`;
      }}
    }} catch (err) {{
      document.getElementById("projResultBox").innerHTML = `<span style="color:#991b1b;">Error: ${{esc(err.message)}}</span>`;
    }} finally {{ btn.disabled = false; }}
  }});
}})();
</script>
</body>
</html>"""


class WorkbenchServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler_cls, cli_bin: Optional[Path], cache_dir: Path):
        self.cli_bin = cli_bin
        self.cache_dir = cache_dir
        self._cache_locks_guard = threading.Lock()
        self._cache_locks: Dict[str, threading.Lock] = {}
        self._heavy_sem = threading.Semaphore(2)
        super().__init__(server_address, handler_cls)

    def get_cache_lock(self, key: str) -> threading.Lock:
        with self._cache_locks_guard:
            lk = self._cache_locks.get(key)
            if lk is None:
                lk = threading.Lock()
                self._cache_locks[key] = lk
            return lk


class WorkbenchHandler(http.server.BaseHTTPRequestHandler):
    server: WorkbenchServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        return  # Keep terminal clean unless explicit errors occur

    def _check_localhost_security(self, is_post: bool = False) -> bool:
        server_port = int(self.server.server_address[1])
        host = (self.headers.get("Host") or "").strip()
        if host:
            try:
                parsed_host = urllib.parse.urlsplit(f"http://{host}")
                host_port = parsed_host.port
            except ValueError:
                self._send_json({"error": f"Malformed Host header: {host}"}, code=403)
                return False
            if parsed_host.hostname not in ("127.0.0.1", "localhost", "::1"):
                self._send_json({"error": f"Forbidden Host header: {host}"}, code=403)
                return False
            if host_port is not None and host_port != server_port:
                self._send_json({"error": f"Forbidden Host port: {host}"}, code=403)
                return False
        if is_post:
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                try:
                    parsed_org = urllib.parse.urlsplit(origin)
                    org_port = parsed_org.port
                except ValueError:
                    self._send_json({"error": f"Malformed Origin header: {origin}"}, code=403)
                    return False
                eff_org_port = org_port if org_port is not None else (443 if parsed_org.scheme == "https" else 80)
                if (
                    parsed_org.scheme not in ("http", "https")
                    or parsed_org.hostname not in ("127.0.0.1", "localhost", "::1")
                    or eff_org_port != server_port
                ):
                    self._send_json({"error": f"Forbidden cross-origin POST: {origin}"}, code=403)
                    return False
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._send_json({"error": "POST requests require Content-Type: application/json"}, code=415)
                return False
        return True

    def _send_json(self, payload: Dict[str, Any], code: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html_text: str, attachment_name: Optional[str] = None) -> None:
        body = html_text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        if attachment_name:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment_name}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if not self._check_localhost_security(is_post=False):
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self._send_html(_build_workbench_html())
            return
        if parsed.path == "/api/rules":
            self._send_json({
                "version": WORKBENCH_VERSION,
                "cli_available": self.server.cli_bin is not None,
                "rulesets": list_rulesets(),
            })
            return
        if parsed.path == "/api/ruleset":
            qs = urllib.parse.parse_qs(parsed.query)
            rel = (qs.get("path") or [""])[0]
            try:
                self._send_json(load_ruleset_payload(rel))
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)
            return
        if parsed.path == "/api/external_presets":
            presets = build_external_presets()
            public_list = [
                {
                    "id": p["id"],
                    "label": p["label"],
                    "engine": p["engine"],
                    "expected": p["expected"],
                    "available": p["available"],
                }
                for p in presets.values()
            ]
            self._send_json({"version": WORKBENCH_VERSION, "presets": public_list})
            return
        if parsed.path == "/api/project_configs":
            cfgs = list_project_configs()
            public_cfgs = [
                {k: v for k, v in item.items() if k != "abs_path"}
                for item in cfgs.values()
            ]
            self._send_json({"version": WORKBENCH_VERSION, "configs": public_cfgs})
            return
        self._send_json({"error": f"Not found: {parsed.path}"}, code=404)

    def do_POST(self) -> None:
        if not self._check_localhost_security(is_post=True):
            return
        parsed = urllib.parse.urlparse(self.path)
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            self._send_json({"error": "Chunked Transfer-Encoding not supported; provide Content-Length"}, code=411)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json({"error": "Invalid Content-Length header"}, code=400)
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self._send_json({"error": f"Request body exceeds {MAX_BODY_BYTES} byte limit"}, code=413)
            return
        self.request.settimeout(15.0)
        try:
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        except (UnicodeDecodeError, OSError) as exc:
            self._send_json({"error": f"Invalid UTF-8 or timed-out request body: {exc}"}, code=400)
            return
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            self._send_json({"error": f"Invalid JSON body: {exc}"}, code=400)
            return
        if not isinstance(body, dict):
            self._send_json({"error": "JSON body must be an object"}, code=400)
            return

        heavy_routes = {
            "/api/verify",
            "/api/autobalance",
            "/api/external_verify",
            "/api/external_autobalance",
            "/api/project_run",
        }
        acquired = False
        if parsed.path in heavy_routes:
            acquired = self.server._heavy_sem.acquire(blocking=False)
            if not acquired:
                self._send_json(
                    {"error": "Server busy: maximum concurrent simulation jobs (2) already running"},
                    code=429,
                )
                return
        try:
            self._dispatch_post(parsed.path, body)
        finally:
            if acquired:
                self.server._heavy_sem.release()

    def _dispatch_post(self, path: str, body: Dict[str, Any]) -> None:
        if path == "/api/verify":
            if self.server.cli_bin is None:
                self._send_json({"error": "verideck_cli binary not configured; pass --cli <path>"}, code=503)
                return
            try:
                rules_path = resolve_safe_rules_path(str(body.get("rules_path", "rules/core_duel.card")))
                games = max(20, min(200, int(body.get("games", 40))))
                iters = max(15, min(80, int(body.get("iterations", 25))))
                seed = int(body.get("seed", 34001))
                psro = max(1, min(3, int(body.get("psro_rounds", 2))))
                threads = max(1, min(8, int(body.get("threads", 4))))
                cards_patch = body.get("cards", [])
                rules_patch = body.get("rules", {})
                if not isinstance(cards_patch, list) or not isinstance(rules_patch, dict):
                    raise ValueError("'cards' must be a list and 'rules' must be an object")
                patch_obj = {"cards": cards_patch, "rules": rules_patch}
                key_hash = hashlib.sha256(f"{rules_path}:{games}:{iters}:{seed}:{psro}".encode()).hexdigest()[:12]
                cache_file = self.server.cache_dir / f"cache_{key_hash}.json"
                with self.server.get_cache_lock(key_hash):
                    with tempfile.TemporaryDirectory(prefix="vd_wb_ver_") as td:
                        pfile = Path(td) / "patch.json"
                        ofile = Path(td) / "out.json"
                        pfile.write_text(json.dumps(patch_obj, indent=2), encoding="utf-8")
                        cmd = [
                            str(self.server.cli_bin),
                            "--rules", str(rules_path),
                            "--verify-patch", str(pfile),
                            "--baseline-cache", str(cache_file),
                            "--games", str(games),
                            "--iterations", str(iters),
                            "--threads", str(threads),
                            "--psro-rounds", str(psro),
                            "--seed", str(seed),
                            "--out", str(ofile),
                        ]
                        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=180)
                        if proc.returncode not in (0, 2) or not ofile.exists():
                            raise RuntimeError(f"CLI failed (rc={proc.returncode}): {proc.stderr or proc.stdout}")
                        result = json.loads(ofile.read_text(encoding="utf-8"))
                self._send_json(result)
            except subprocess.TimeoutExpired:
                self._send_json({"error": "CLI verification timed out after 180s"}, code=504)
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)
            return

        if path == "/api/autobalance":
            if self.server.cli_bin is None:
                self._send_json({"error": "verideck_cli binary not configured; pass --cli <path>"}, code=503)
                return
            try:
                rules_path = resolve_safe_rules_path(str(body.get("rules_path", "rules/core_duel.card")))
                games = max(20, min(60, int(body.get("games", 20))))
                iters = max(15, min(30, int(body.get("iterations", 20))))
                with tempfile.TemporaryDirectory(prefix="vd_wb_ab_") as td:
                    out_patch = Path(td) / "rec.json"
                    out_pareto = Path(td) / "pareto.json"
                    out_html = Path(td) / "rec.html"
                    cmd = [
                        sys.executable,
                        str(REPO_ROOT / "python" / "auto_balance.py"),
                        "--cli", str(self.server.cli_bin),
                        "--rules", str(rules_path),
                        "--top-cards", "2",
                        "--pareto-verify-k", "3",
                        "--games", str(games),
                        "--iterations", str(iters),
                        "--threads", "4",
                        "--out-patch", str(out_patch),
                        "--out-pareto", str(out_pareto),
                        "--out-html", str(out_html),
                    ]
                    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=600)
                    pareto_data: Dict[str, Any] = {"pareto_frontier": []}
                    if out_pareto.exists():
                        pareto_data = json.loads(out_pareto.read_text(encoding="utf-8"))
                    if out_patch.exists():
                        pareto_data["recommended_patch"] = json.loads(out_patch.read_text(encoding="utf-8"))
                    pareto_data["exit_code"] = proc.returncode
                    if not pareto_data.get("pareto_frontier"):
                        pareto_data["message"] = "No candidate cleared Hold-out CI Gate improvement threshold."
                self._send_json(pareto_data)
            except subprocess.TimeoutExpired:
                self._send_json({"error": "Pareto auto-balancer timed out after 600s"}, code=504)
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)
            return

        if path == "/api/external_verify":
            try:
                preset_id = str(body.get("preset_id", "")).strip()
                presets = build_external_presets()
                if preset_id not in presets:
                    raise ValueError(f"Unknown or non-allowlisted external preset: {preset_id}")
                preset = presets[preset_id]
                if not preset["available"]:
                    raise RuntimeError(f"External preset '{preset_id}' is unavailable (binary/script missing)")
                workers = max(1, min(8, int(body.get("workers", 4))))
                pop_size = max(8, min(24, int(body.get("pop_size", 14))))
                generations = max(2, min(8, int(body.get("generations", 4))))
                holdout_pairs = max(6, min(24, int(body.get("holdout_pairs", 12))))
                seed = int(body.get("seed", 35001))
                cfg = esb.BridgeConfig(
                    pop_size=pop_size,
                    generations=generations,
                    eval_pairs_per_ind=3,
                    top_meta_k=5,
                    matrix_pairs_per_matchup=4,
                    psro_rounds=2,
                    red_pop_size=max(8, pop_size - 2),
                    red_generations=generations,
                    stage2a_val_pairs=4,
                    holdout_pairs=holdout_pairs,
                    seed=seed,
                )
                with esb.SubprocessSimPool(preset["base_cmd"], num_workers=workers) as base_sim, \
                     esb.SubprocessSimPool(preset["pat_cmd"], num_workers=workers) as pat_sim:
                    rep = esb.run_external_patch_gate(base_sim, pat_sim, cfg=cfg, patch_label=preset_id)
                rep["preset_id"] = preset_id
                rep["workers"] = workers
                self._send_json(rep)
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)
            return

        if path == "/api/external_autobalance":
            try:
                preset_id = str(body.get("preset_id", "cpp_arena_2d_broken")).strip()
                if preset_id not in ("cpp_arena_2d_broken", "cpp_arena_exploit"):
                    raise ValueError(f"Unknown or non-allowlisted external repair preset: {preset_id}")
                arena_bin = _find_cpp_arena_bin()
                if arena_bin is None:
                    raise RuntimeError("verideck_cpp_arena_demo binary not built; compile with CMake first.")
                workers = max(1, min(8, int(body.get("workers", 4))))
                if preset_id == "cpp_arena_2d_broken":
                    cmd_tpl = (
                        f'"{arena_bin}" --label CppArena_WebTuned '
                        f'--sniper-chrono-mult {{sniper_chrono_mult}} --p0-speed-bonus {{p0_speed_bonus}}'
                    )
                    specs = [
                        eab.parse_param_spec("sniper_chrono_mult:float:1.0:2.5:2.35"),
                        eab.parse_param_spec("p0_speed_bonus:float:-0.2:0.5:0.35"),
                    ]
                else:
                    cmd_tpl = f'"{arena_bin}" --label CppArena_WebTuned --sniper-chrono-mult {{sniper_chrono_mult}}'
                    specs = [eab.parse_param_spec("sniper_chrono_mult:float:1.0:2.5:2.35")]
                ref_cmd = [str(arena_bin), "--label", "CppArena_v1.0", "--sniper-chrono-mult", "1.05", "--p0-speed-bonus", "0.0"]
                res = eab.run_external_auto_balance(
                    cmd_tpl,
                    specs,
                    reference_cmd=ref_cmd,
                    workers=workers,
                    es_generations=3,
                    es_lambda=6,
                    pareto_verify_k=3,
                    train_pop=16,
                    train_gens=5,
                    holdout_pop=18,
                    holdout_gens=6,
                    holdout_pairs=16,
                    use_surrogate=True,
                    verbose=False,
                )
                res.pop("final_gate_report", None)
                self._send_json(res)
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)
            return

        if path == "/api/project_run":
            try:
                rel_cfg = str(body.get("config_path", "")).strip()
                mode = str(body.get("mode", "doctor")).strip().lower()
                if mode not in ("doctor", "gate"):
                    raise ValueError(f"Unsupported workbench project mode: {mode!r} (allowed: doctor, gate)")
                cfgs = list_project_configs()
                if rel_cfg not in cfgs:
                    raise ValueError(f"Non-allowlisted project config path: {rel_cfg!r}")
                with tempfile.TemporaryDirectory(prefix="vd_wb_proj_") as td:
                    rc, rep = pcfg.run_project(
                        cfgs[rel_cfg]["abs_path"],
                        mode_override=mode,
                        output_dir_override=Path(td),
                    )
                rep["exit_code"] = rc
                rep["config_path"] = rel_cfg
                self._send_json(rep)
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)
            return

        if path == "/api/export_static":
            try:
                rules_path = resolve_safe_rules_path(str(body.get("rules_path", "rules/core_duel.card")))
                verify_data = body.get("verify") if isinstance(body.get("verify"), dict) else {}
                pareto_raw = body.get("pareto") if isinstance(body.get("pareto"), dict) else None
                pareto_pts = wg._extract_pareto_points(pareto_raw)
                cards_table = wg._load_cards_from_rules(rules_path, verify_data)
                html_out = wg.build_workbench_html(
                    verify_data, pareto_pts, cards_table, title=f"VeriDeck Snapshot ({rules_path.name})"
                )
                self._send_html(html_out, attachment_name="verideck_offline_workbench.html")
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)
            return

        self._send_json({"error": f"Unknown endpoint: {path}"}, code=404)


def run_self_test(cli_bin: Optional[Path]) -> int:
    with tempfile.TemporaryDirectory(prefix="vd_wb_cache_") as cdir:
        srv = WorkbenchServer(("127.0.0.1", 0), WorkbenchHandler, cli_bin, Path(cdir))
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            base = f"http://127.0.0.1:{port}"
            # 1. GET /
            html = urllib.request.urlopen(f"{base}/", timeout=5).read().decode("utf-8")
            assert "VeriDeck" in html and "Pareto" in html
            # 2. GET /api/rules
            rules_resp = json.loads(urllib.request.urlopen(f"{base}/api/rules", timeout=5).read().decode("utf-8"))
            assert "rules/core_duel.card" in rules_resp["rulesets"]
            # 3. GET /api/ruleset
            rs = json.loads(
                urllib.request.urlopen(f"{base}/api/ruleset?path=rules/core_duel.card", timeout=5).read().decode("utf-8")
            )
            assert len(rs["cards"]) >= 16 and "hero_hp" in rs["rules"]
            # 4. Path-traversal guard MUST reject ../
            try:
                urllib.request.urlopen(f"{base}/api/ruleset?path=../secret.card", timeout=5)
                raise AssertionError("Expected HTTP 400 on path traversal")
            except urllib.error.HTTPError as e:
                assert e.code == 400
            # 5. Live POST /api/verify if CLI binary is available
            verify_msg = "skipped (no --cli)"
            vres_obj: Dict[str, Any] = {}
            if cli_bin is not None:
                req = urllib.request.Request(
                    f"{base}/api/verify",
                    data=json.dumps({
                        "rules_path": "rules/core_duel.card",
                        "cards": [],
                        "rules": {},
                        "games": 20,
                        "iterations": 20,
                        "psro_rounds": 1,
                        "seed": 34001,
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    vres_obj = json.loads(urllib.request.urlopen(req, timeout=60).read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    detail = e.read().decode("utf-8", errors="replace")
                    raise RuntimeError(f"POST /api/verify failed (HTTP {e.code}): {detail}") from e
                assert vres_obj["gate_passed"] is True and abs(float(vres_obj["loss_delta"])) < 1e-9
                verify_msg = f"PASS (loss_delta={vres_obj['loss_delta']:+.4f}, cache_hit={vres_obj['baseline_cache_hit']})"
            # 6. POST /api/export_static -> single-file offline HTML workbench bridge
            exp_req = urllib.request.Request(
                f"{base}/api/export_static",
                data=json.dumps({"rules_path": "rules/core_duel.card", "verify": vres_obj, "pareto": {}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            exp_html = urllib.request.urlopen(exp_req, timeout=15).read().decode("utf-8")
            assert "04 / Live Card Stat Patch Builder" in exp_html and len(exp_html) > 5000
            # 7. GET /api/external_presets + allowlist guard + POST /api/external_verify (SubprocessSimPool 2w)
            ext_presets = json.loads(
                urllib.request.urlopen(f"{base}/api/external_presets", timeout=5).read().decode("utf-8")
            )
            preset_ids = {p["id"] for p in ext_presets["presets"]}
            assert "locm_clean" in preset_ids and "locm_broken_item" in preset_ids
            try:
                bad_req = urllib.request.Request(
                    f"{base}/api/external_verify",
                    data=json.dumps({"preset_id": "rm -rf /"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(bad_req, timeout=5)
                raise AssertionError("Expected HTTP 400 on non-allowlisted external preset")
            except urllib.error.HTTPError as e:
                assert e.code == 400
            try:
                bad_ab = urllib.request.Request(
                    f"{base}/api/external_autobalance",
                    data=json.dumps({"preset_id": "$(whoami)"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(bad_ab, timeout=5)
                raise AssertionError("Expected HTTP 400 on non-allowlisted external repair preset")
            except urllib.error.HTTPError as e:
                assert e.code == 400
            ext_req = urllib.request.Request(
                f"{base}/api/external_verify",
                data=json.dumps({
                    "preset_id": "locm_clean",
                    "workers": 2,
                    "pop_size": 8,
                    "generations": 2,
                    "holdout_pairs": 6,
                    "seed": 35001,
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            ext_res = json.loads(urllib.request.urlopen(ext_req, timeout=60).read().decode("utf-8"))
            assert ext_res["preset_id"] == "locm_clean" and ext_res["workers"] == 2
            # Verify Panel 06 allowlisted project config API + traversal rejection
            pcfg_list = json.loads(urllib.request.urlopen(f"{base}/api/project_configs", timeout=5).read().decode("utf-8"))
            assert len(pcfg_list["configs"]) >= 1
            try:
                bad_proj = urllib.request.Request(
                    f"{base}/api/project_run",
                    data=json.dumps({"config_path": "../../evil.json", "mode": "doctor"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(bad_proj, timeout=5)
                raise AssertionError("Expected HTTP 400 on non-allowlisted project config")
            except urllib.error.HTTPError as e:
                assert e.code == 400
            # Verify clean 404 fallback on unknown GET/POST + spoofed Origin & bad Content-Type guards
            try:
                urllib.request.urlopen(f"{base}/favicon.ico", timeout=5)
                raise AssertionError("Expected HTTP 404 on unknown GET")
            except urllib.error.HTTPError as e:
                assert e.code == 404, f"Expected 404 on unknown GET, got {e.code}"
            try:
                bad_ep = urllib.request.Request(
                    f"{base}/api/does_not_exist",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(bad_ep, timeout=5)
                raise AssertionError("Expected HTTP 404 on unknown POST")
            except urllib.error.HTTPError as e:
                assert e.code == 404, f"Expected 404 on unknown POST, got {e.code}"
            try:
                spoof_req = urllib.request.Request(
                    f"{base}/api/project_run",
                    data=json.dumps({"config_path": pcfg_list["configs"][0]["path"], "mode": "doctor"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": "http://localhost.attacker.example"},
                    method="POST",
                )
                urllib.request.urlopen(spoof_req, timeout=5)
                raise AssertionError("Expected HTTP 403 on spoofed localhost Origin")
            except urllib.error.HTTPError as e:
                assert e.code == 403, f"Expected 403 on spoofed Origin, got {e.code}"
            try:
                bad_ct = urllib.request.Request(
                    f"{base}/api/project_run",
                    data=b"{}",
                    headers={"Content-Type": "text/plain"},
                    method="POST",
                )
                urllib.request.urlopen(bad_ct, timeout=5)
                raise AssertionError("Expected HTTP 415 on non-JSON Content-Type")
            except urllib.error.HTTPError as e:
                assert e.code == 415, f"Expected 415 on text/plain POST, got {e.code}"
            proj_req = urllib.request.Request(
                f"{base}/api/project_run",
                data=json.dumps({"config_path": pcfg_list["configs"][0]["path"], "mode": "doctor"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            proj_res = json.loads(urllib.request.urlopen(proj_req, timeout=30).read().decode("utf-8"))
            assert proj_res["passed"] is True, f"Project doctor via workbench failed: {proj_res}"
            import re as _re, shutil as _shutil
            if _shutil.which("node"):
                scripts = _re.findall(r"<script[^>]*>(.*?)</script>", _build_workbench_html(), flags=_re.S)
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as jf:
                    jf.write("\n".join(scripts))
                    jp = Path(jf.name)
                try:
                    chk = subprocess.run(["node", "--check", str(jp)], capture_output=True, text=True)
                    assert chk.returncode == 0, f"Live Workbench JS syntax error:\n{chk.stderr}"
                finally:
                    jp.unlink(missing_ok=True)
            print(
                f"[PASS] workbench self-test (v{WORKBENCH_VERSION}) | "
                f"rulesets={len(rules_resp['rulesets'])} | core_duel={len(rs['cards'])} cards | "
                f"path_guard=OK | js_syntax=OK | export_static={len(exp_html)}B | live_verify={verify_msg} | "
                f"external_pool_2w=OK (gate_passed={ext_res['gate_passed']})"
            )
            return 0
        finally:
            srv.shutdown()
            srv.server_close()


def main() -> int:
    ap = argparse.ArgumentParser(description=f"VeriDeck v{WORKBENCH_VERSION} Zero-Dependency Designer Web Workbench")
    ap.add_argument("--cli", default=None, help="Path to verideck_cli binary")
    ap.add_argument("--no-cli", action="store_true", help="Disable auto-discovery of verideck_cli (pure Python + external bridge mode)")
    ap.add_argument("--port", type=int, default=8765, help="Local HTTP port (bound strictly to 127.0.0.1)")
    ap.add_argument("--self-test", action="store_true", help="Run automated API & live gate smoke test")
    args = ap.parse_args()

    cli_bin = None if args.no_cli else find_cli(args.cli)
    if args.self_test:
        return run_self_test(cli_bin)

    with tempfile.TemporaryDirectory(prefix="vd_wb_cache_") as cdir:
        srv = WorkbenchServer(("127.0.0.1", args.port), WorkbenchHandler, cli_bin, Path(cdir))
        print(f"[VeriDeck Workbench v{WORKBENCH_VERSION}] Serving at http://127.0.0.1:{args.port} (cli={cli_bin or 'NOT FOUND'})")
        print("Press Ctrl+C to stop.")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
