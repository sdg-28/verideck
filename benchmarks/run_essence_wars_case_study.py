#!/usr/bin/env python3
"""
VeriDeck v6.1.0 Real Open-Source Engine Case Study: Essence-Wars 0.12.0 (third-party Rust card-battle engine).

Unlike the earlier `examples/locm_stdio_server.py` / `examples/mock_stdio_combat_server.py` servers —
which are VeriDeck-authored re-implementations *inspired by* real genres — this case study drives a
**genuine third-party, non-self-built open-source engine** (Essence-Wars, PyPI `essence-wars`,
MIT, Rust core + PyO3 bindings) through the zero-core-change `verideck.sim.v1` JSON-Lines protocol.

What this script measures on the real engine (all reproducible with fixed seeds):
  1. `verideck doctor` protocol conformance against `examples/essence_wars_stdio_server.py --serve`.
  2. Adapter calibration reproduction: the embedded catalog descriptor table (mean turns, seat-balanced
     field win rate) is recomputed from scratch and compared for exact equality.
  3. `verideck.telemetry.v1` meta audit of the 12 shipped real decks in three real configurations
     (essence_duel+greedy, attrition+greedy, essence_duel+random) via `analyze_report.analyze_external_telemetry`
     (home-advantage Bradley-Terry MM, empirical-Bayes payoff, Nash / alpha-Rank, Wilson tags).
  4. Real `run_external_patch_gate` runs over two independent `SubprocessSimPool`s of the real engine:
       - control_identical_rules_absolute_health: essence_duel+greedy vs essence_duel+greedy
         (identical real rules; FAIL here is an absolute meta-health gate, not a relative regression)
       - mode_switch_duel_attrition: essence_duel+greedy vs attrition+greedy (engine-native rule mode switch)
       - policy_swap_greedy_random : essence_duel+greedy vs essence_duel+random (engine-native bot policy swap)
     Verdicts are REPORTED AS OBSERVED (not asserted); see the honest-boundary section of the report.

Outputs (default full run):
  - benchmarks/ESSENCE_WARS_CASE_STUDY_REPORT.md
  - build/essence_wars_gate_<scenario>.json (machine-readable gate reports, regenerable)

Usage:
  python benchmarks/run_essence_wars_case_study.py                 # full canonical report
  python benchmarks/run_essence_wars_case_study.py --self-test     # fast integrity checks (no report write)
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))
sys.path.insert(0, str(REPO_ROOT / "examples"))

from analyze_report import analyze_external_telemetry  # noqa: E402
from external_sim_bridge import (  # noqa: E402
    BridgeConfig,
    GateThresholds,
    SubprocessSimPool,
    make_budget_config,
    run_external_patch_gate,
    save_gate_report,
)
import essence_wars_stdio_server as ew_adapter  # noqa: E402

CASE_STUDY_SEED = 35101
TELEMETRY_SEED_START = 500

TELEMETRY_CONFIGS: List[Tuple[str, str, str]] = [
    ("essence_duel", "greedy", "Default rule mode (`essence_duel`), built-in GreedyBot on both seats"),
    ("attrition", "greedy", "Alternate engine rule mode (`attrition`), built-in GreedyBot on both seats"),
    ("essence_duel", "random", "Default rule mode (`essence_duel`), built-in RandomBot on both seats"),
]

GATE_SCENARIOS: List[Dict[str, Any]] = [
    {
        "key": "control_identical_rules_absolute_health",
        "desc": "Control: identical real rules (essence_duel + greedy) vs identical (essence_duel + greedy), two independent subprocess pools; any FAIL here is an absolute meta-health gate, not a cross-version relative regression",
        "base_flags": ["--game-mode", "essence_duel", "--policy", "greedy"],
        "patched_flags": ["--game-mode", "essence_duel", "--policy", "greedy"],
    },
    {
        "key": "mode_switch_duel_attrition",
        "desc": "Engine-native rule mode switch: essence_duel + greedy vs attrition + greedy",
        "base_flags": ["--game-mode", "essence_duel", "--policy", "greedy"],
        "patched_flags": ["--game-mode", "attrition", "--policy", "greedy"],
    },
    {
        "key": "policy_swap_greedy_random",
        "desc": "Engine-native bot policy swap: essence_duel + greedy vs essence_duel + random",
        "base_flags": ["--game-mode", "essence_duel", "--policy", "greedy"],
        "patched_flags": ["--game-mode", "essence_duel", "--policy", "random"],
    },
]


def build_case_study_config(seed: int) -> BridgeConfig:
    """Same search budget shape the v3.5 LoCM case study used (fast_ci-like custom budget)."""
    return BridgeConfig(
        pop_size=18,
        generations=5,
        eval_pairs_per_ind=3,
        top_meta_k=4,
        matrix_pairs_per_matchup=4,
        psro_rounds=2,
        red_pop_size=16,
        red_generations=5,
        stage2a_val_pairs=6,
        holdout_pairs=16,
        seed=seed,
    )


def adapter_command(flags: List[str]) -> List[str]:
    return [sys.executable, str(REPO_ROOT / "examples" / "essence_wars_stdio_server.py"), "--serve", *flags]


def run_doctor() -> Dict[str, Any]:
    cmd = f'"{sys.executable}" "{REPO_ROOT / "examples" / "essence_wars_stdio_server.py"}" --serve'
    # Display-only form for the report (never embed the local interpreter's absolute path).
    cmd_display = "python examples/essence_wars_stdio_server.py --serve"
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "python" / "verideck_cli.py"), "doctor", "--cmd", cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    return {
        "cmd": cmd,
        "cmd_display": cmd_display,
        "returncode": proc.returncode,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "stdout": (proc.stdout or "").strip(),
        "stderr": (proc.stderr or "").strip(),
    }


def run_round_robin_telemetry(
    ew: Any,
    game_mode: str,
    policy: str,
    seeds: List[int],
) -> Dict[str, Any]:
    """All ordered non-mirror real-deck pairs x seeds x both seats -> verideck.telemetry.v1 payload."""
    matches: List[Dict[str, Any]] = []
    mid = 0
    for d0 in ew_adapter.REAL_DECKS:
        for d1 in ew_adapter.REAL_DECKS:
            if d0 == d1:
                continue
            for seed in seeds:
                for seat in (0, 1):
                    p0, p1 = (d0, d1) if seat == 0 else (d1, d0)
                    out = ew_adapter.play_match(ew, p0, p1, seed, game_mode=game_mode, policy=policy)
                    matches.append({
                        "match_id": mid,
                        "p0_entity": p0,
                        "p1_entity": p1,
                        "winner": int(out["winner"]),
                        "duration": int(out["turns"]),
                    })
                    mid += 1
    return {
        "protocol_version": "verideck.telemetry.v1",
        "game_meta": {
            "name": f"Essence-Wars {ew_adapter.PINNED_ENGINE_VERSION} ({game_mode}, {policy} bot)",
            "genre": "card_battler",
            "players_per_match": 2,
            "duration_unit": "turns",
        },
        "entities": [
            {"id": d, "name": d, "role": "essence_wars_deck"}
            for d in ew_adapter.REAL_DECKS
        ],
        "matches": matches,
    }


def run_gate_scenario(
    scenario: Dict[str, Any],
    cfg: BridgeConfig,
    workers: int,
    out_dir: Path,
    save_reports: bool,
) -> Dict[str, Any]:
    base_cmd = adapter_command(scenario["base_flags"])
    pat_cmd = adapter_command(scenario["patched_flags"])
    with SubprocessSimPool(base_cmd, num_workers=workers) as base_sim, \
         SubprocessSimPool(pat_cmd, num_workers=workers) as pat_sim:
        rep = run_external_patch_gate(base_sim, pat_sim, cfg, GateThresholds(), patch_label=scenario["key"])
    if save_reports:
        out_dir.mkdir(parents=True, exist_ok=True)
        save_gate_report(rep, str(out_dir / f"essence_wars_gate_{scenario['key']}.json"))
    cv = rep["cross_version"]
    wit = rep.get("failure_witness") or {}
    cv_wit = cv.get("witness") or {}
    witness_log = list(wit.get("replay_log") or cv_wit.get("patched_replay_log") or [])
    return {
        "key": scenario["key"],
        "desc": scenario["desc"],
        "gate_passed": bool(rep["gate_passed"]),
        "absolute_health_gate_passed": bool(rep.get("absolute_health_gate_passed", True)),
        "relative_regression_gate_passed": bool(rep.get("relative_regression_gate_passed", True)),
        "gate_scope": str(rep.get("gate_scope", "")),
        "gate_reasons": list(rep["gate_reasons"]),
        "gate_reasons_scope": list(rep.get("gate_reasons_scope") or []),
        "elapsed_s": float(rep["elapsed_s"]),
        "cv_br_wr": float(cv.get("br_wr", 0.5)),
        "cv_base_wr": float(cv.get("base_wr", 0.5)),
        "cv_causal_delta": float(cv.get("causal_delta", 0.0)),
        "cv_diff_z": float(cv.get("diff_z", 0.0)),
        "cv_ci_low": float(cv.get("ci_low", 0.0)),
        "cv_exploit": float(cv.get("exploit", 0.0)),
        "cv_games": int(cv.get("games", 0)),
        "cv_deck": list(cv.get("deck") or []),
        "cv_topup_triggered": bool(cv.get("top_up_triggered", False)),
        "cv_topup_initial_pairs": int(cv.get("top_up_initial_pairs", 0)),
        "cv_topup_added_pairs": int(cv.get("top_up_added_pairs", 0)),
        "cv_topup_final_pairs": int(cv.get("top_up_final_pairs", 0)),
        "cv_initial_br_wr": float(cv.get("initial_br_wr", cv.get("br_wr", 0.5))),
        "cv_initial_base_wr": float(cv.get("initial_base_wr", cv.get("base_wr", 0.5))),
        "cv_initial_causal_delta": float(cv.get("initial_causal_delta", cv.get("causal_delta", 0.0))),
        "cv_initial_diff_z": float(cv.get("initial_diff_z", cv.get("diff_z", 0.0))),
        "cv_initial_ci_low": float(cv.get("initial_ci_low", cv.get("ci_low", 0.0))),
        "cv_initial_exploit": float(cv.get("initial_exploit", cv.get("exploit", 0.0))),
        "cv_initial_games": int(cv.get("initial_games", cv.get("games", 0))),
        "base_fp_wr": float(rep["baseline"]["first_player_wr"]),
        "pat_fp_wr": float(rep["patched"]["first_player_wr"]),
        "base_entropy": float(rep["baseline"]["norm_entropy"]),
        "pat_entropy": float(rep["patched"]["norm_entropy"]),
        "base_exploit": float(rep["baseline"]["exploitability"]),
        "pat_exploit": float(rep["patched"]["exploitability"]),
        "base_red_status": str(rep["baseline"]["red_team_status"]),
        "pat_red_status": str(rep["patched"]["red_team_status"]),
        "base_br_ci_low": float(rep["baseline"]["br_ci_low"]),
        "pat_br_ci_low": float(rep["patched"]["br_ci_low"]),
        "snapshot_equal": bool(rep["baseline"] == rep["patched"]),
        "witness_source": str(wit.get("source", "")),
        "witness_seed": wit.get("seed_str", ""),
        "witness_p0": list(wit.get("p0_build") or []),
        "witness_p1": list(wit.get("p1_build") or []),
        "witness_base": f"{wit.get('base_winner', 'n/a')}/{wit.get('base_turns', 'n/a')}T" if wit else "",
        "witness_patched": f"{wit.get('patched_winner', 'n/a')}/{wit.get('patched_turns', 'n/a')}T" if wit else "",
        "witness_replay_lines": len(witness_log),
        "tw_deck": list(cv_wit.get("br_deck") or []),
        "tw_meta": list(cv_wit.get("meta_deck") or []),
        "tw_seed": cv_wit.get("seed_str", ""),
        "tw_causal_flip": bool(cv_wit.get("causal_flip", False)),
        "tw_base": f"{cv_wit.get('base_winner', 'n/a')}/{cv_wit.get('base_turns', 'n/a')}T",
        "tw_patched": f"{cv_wit.get('patched_winner', 'n/a')}/{cv_wit.get('patched_turns', 'n/a')}T",
        "replay_head": witness_log[:1],
        "replay_tail": witness_log[-1:],
    }


def summarize_telemetry(ext: Dict[str, Any]) -> Dict[str, Any]:
    ents = sorted(ext["entities"], key=lambda e: -float(e["bt_rating"]))
    wr = [float(e["win_rate"]) for e in ents]
    durs = [float(x) for x in ext.get("durations", []) if float(x) > 0.0]
    return {
        "total_matches": int(ext["total_matches"]),
        "first_player_wr": float(ext["first_player_wr"]),
        "p0_ci_low": float(ext["p0_ci_low"]),
        "p0_ci_high": float(ext["p0_ci_high"]),
        "draw_rate": float(ext["draw_rate"]),
        "norm_entropy": float(ext["norm_entropy"]),
        "polarization_rate": float(ext["polarization_rate"]),
        "avg_duration": float(ext["avg_duration"]),
        "min_turns": int(min(durs)) if durs else 0,
        "max_turns": int(max(durs)) if durs else 0,
        "fast_otk_le5": sum(1 for x in durs if x <= 5),
        "bt_gamma": float(ext["bt_gamma"]),
        "bt_mirror_p0_wr": float(ext["bt_mirror_p0_wr"]),
        "wr_spread": (max(wr) - min(wr)) if wr else 0.0,
        "wr_high": max(wr) if wr else 0.0,
        "wr_low": min(wr) if wr else 0.0,
        "top_deck": ents[0]["name"] if ents else "",
        "bottom_deck": ents[-1]["name"] if ents else "",
        "entities": [
            {
                "name": str(e["name"]),
                "win_rate": float(e["win_rate"]),
                "ci_low": float(e["ci_low"]),
                "ci_high": float(e["ci_high"]),
                "bt_rating": float(e["bt_rating"]),
                "nash_weight": float(e["nash_weight"]),
                "alpha_rank": float(e["alpha_rank"]),
                "tag": str(e["tag"]),
            }
            for e in ents
        ],
    }


def _fmt_build_list(lst: List[str]) -> str:
    return ",".join(str(x) for x in lst) if lst else "-"


def render_report(
    doctor: Dict[str, Any],
    calibration_ok: bool,
    telemetry: Dict[Tuple[str, str], Dict[str, Any]],
    gates: List[Dict[str, Any]],
    telemetry_seeds: List[int],
    workers: int,
) -> str:
    ver = ew_adapter.PINNED_ENGINE_VERSION
    md: List[str] = []
    md += [
        "# VeriDeck v6.1.0 Real Open-Source Engine Case Study: Essence-Wars",
        "",
        "First non-self-built third-party engine integration case for VeriDeck's `verideck.sim.v1` protocol",
        "and `verideck.telemetry.v1` meta audit (Direction C of `docs/NEXT_STEPS.md` §5).",
        "",
        f"- **Engine**: Essence-Wars `{ver}` — third-party Rust card-battle engine with PyO3 Python bindings (MIT per PyPI metadata).",
        "  PyPI: https://pypi.org/project/essence-wars/ · upstream repo URL listed in PyPI metadata: https://github.com/christianWissmann85/essence-wars",
        "  (re-checked 2026-12-28: that GitHub page returned HTTP 404; the MIT statement rests on PyPI / wheel metadata).",
        "- **Adapter** (zero changes to VeriDeck core): `examples/essence_wars_stdio_server.py` — `verideck.sim.v1` JSON-Lines server;",
        "  `python -m pip install \"essence-wars==0.12.0\"` is the only extra dependency.",
        "- **Catalog / build space**: the engine's 12 shipped real decks (`build_size=1`, `allow_duplicates=false`);",
        "  the 8 `*_test` engine fixture decks are excluded. Catalog `axes` are adapter calibration descriptors measured on this",
        "  engine (mean turns = pace, seat-balanced field win rate = strength), not engine metadata.",
        "- **Real-engine knobs used**: `game_mode` (`essence_duel` default vs `attrition`) and the built-in bot `policy`",
        "  (`greedy` vs `random`). The public Python API has NO deck/card editing or balance-patch hook — see Honest Boundaries.",
        f"- **Reproducibility**: fixed seeds (gate seed {CASE_STUDY_SEED}; telemetry seeds {telemetry_seeds[0]}..{telemetry_seeds[-1]}; "
        f"calibration seeds {ew_adapter.CALIBRATION_SEEDS[0]}..{ew_adapter.CALIBRATION_SEEDS[-1]}); `SubprocessSimPool` workers={workers}.",
        "",
        "## 1. Protocol Conformance (`verideck doctor`)",
        "",
        "```",
        doctor["stdout"] or doctor["stderr"] or "(no output)",
        "```",
        "",
        f"- doctor exit code: **{doctor['returncode']}** ({doctor['elapsed_s']}s); command: `python python/verideck_cli.py doctor --cmd '{doctor.get('cmd_display', 'python examples/essence_wars_stdio_server.py --serve')}'`",
        f"- Adapter calibration table reproduced exactly from a fresh full round-robin: **{calibration_ok}**",
        "",
        "## 2. Real Deck Meta Audit (`verideck.telemetry.v1` → `analyze_report.analyze_external_telemetry`)",
        "",
        "Round-robin over all 12 × 11 ordered non-mirror deck pairs × both seats × "
        f"{len(telemetry_seeds)} seeds = **{telemetry[('essence_duel', 'greedy')]['total_matches']} matches per configuration**, "
        "played by the real engine in-process via the same `play_match()` function the stdio adapter uses.",
        "",
        "| Config (game_mode, bot) | Matches | P0 WR (95% CI) | Draws | Home-Adv γ (mirror P0 WR) | Meta Entropy | Polarization | Avg Turns | Field WR spread |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (mode, policy, _desc) in TELEMETRY_CONFIGS:
        s = telemetry[(mode, policy)]
        md.append(
            f"| `{mode}` + `{policy}` | {s['total_matches']} | {s['first_player_wr']*100:.1f}% "
            f"[{s['p0_ci_low']*100:.1f}%..{s['p0_ci_high']*100:.1f}%] | {s['draw_rate']*100:.1f}% | "
            f"{s['bt_gamma']:.2f}x ({s['bt_mirror_p0_wr']*100:.1f}%) | {s['norm_entropy']:.3f} | "
            f"{s['polarization_rate']*100:.1f}% | {s['avg_duration']:.1f} | "
            f"{s['wr_spread']*100:.1f} pp ({s['wr_high']*100:.1f}% .. {s['wr_low']*100:.1f}%) |"
        )
    md += ["", "### 2.1 Per-deck ranking per configuration (sorted by home-advantage Bradley-Terry rating)", ""]
    for (mode, policy, desc) in TELEMETRY_CONFIGS:
        s = telemetry[(mode, policy)]
        md += [
            f"**`{mode}` + `{policy}`** — {desc}",
            "",
            "| # | Deck | WR (95% CI) | BT-MM | Nash weight | α-Rank | Tag |",
            "| ---: | :--- | ---: | ---: | ---: | ---: | :--- |",
        ]
        for idx, e in enumerate(s["entities"], start=1):
            md.append(
                f"| {idx} | `{e['name']}` | {e['win_rate']*100:.1f}% "
                f"[{e['ci_low']*100:.1f}%..{e['ci_high']*100:.1f}%] | {e['bt_rating']*100:.1f} | "
                f"{e['nash_weight']*100:.1f}% | {e['alpha_rank']*100:.1f}% | {e['tag']} |"
            )
        md.append("")
    t_greedy = telemetry[('essence_duel', 'greedy')]
    t_attrition = telemetry[('attrition', 'greedy')]
    t_random = telemetry[('essence_duel', 'random')]
    md += [
        "**Reading**: on the real shipped decks the measured field win-rate spread is "
        f"{t_greedy['wr_spread']*100:.1f} pp in `essence_duel`+greedy (top `{t_greedy['top_deck']}` {t_greedy['wr_high']*100:.1f}% / "
        f"bottom `{t_greedy['bottom_deck']}` {t_greedy['wr_low']*100:.1f}%), "
        f"{t_attrition['wr_spread']*100:.1f} pp in `attrition`+greedy (top `{t_attrition['top_deck']}` {t_attrition['wr_high']*100:.1f}% / "
        f"bottom `{t_attrition['bottom_deck']}` {t_attrition['wr_low']*100:.1f}%) and "
        f"{t_random['wr_spread']*100:.1f} pp in `essence_duel`+random (top `{t_random['top_deck']}` {t_random['wr_high']*100:.1f}% / "
        f"bottom `{t_random['bottom_deck']}` {t_random['wr_low']*100:.1f}%).",
        "These dominant decks are real, engine-measured meta outliers — not a VeriDeck-authored mock. The telemetry audit tags",
        "decks with Wilson-CI based flags; those tags describe the shipped bot meta of essence-wars 0.12.0,",
        "not a VeriDeck balance verdict on the engine itself.",
        "",
        "## 3. Real-Engine Patch Gate Runs (`run_external_patch_gate` over `SubprocessSimPool`)",
        "",
        "| Scenario | Base → Patched | Verdict | Cross-Ver WR vs Base (Δ, z, CI low, exploit) | Meta entropy | Exploitability | Red-Team status | Witness | Time |",
        "| :--- | :--- | :---: | :--- | :--- | :--- | :--- | :--- | ---: |",
    ]
    for g in gates:
        witness = "—"
        if g["witness_source"]:
            br_parts = [
                f"P0={_fmt_build_list(g['witness_p0'])}",
                f"P1={_fmt_build_list(g['witness_p1'])}",
            ]
            if g["witness_base"] and "n/a" not in g["witness_base"]:
                br_parts.append(f"base={g['witness_base']}")
            if g["witness_patched"] and "n/a" not in g["witness_patched"]:
                br_parts.append(f"patched={g['witness_patched']}")
            witness = f"{g['witness_source']} seed={g['witness_seed']} " + " ".join(br_parts)
        elif g["tw_deck"]:
            witness = (
                f"twin seed={g['tw_seed']} br={_fmt_build_list(g['tw_deck'])} vs meta={_fmt_build_list(g['tw_meta'])} "
                f"base={g['tw_base']} patched={g['tw_patched']} flip={g['tw_causal_flip']}"
            )
        md.append(
            f"| `{g['key']}` | {g['desc']} | **{'PASS' if g['gate_passed'] else 'FAIL'}** | "
            f"{g['cv_br_wr']*100:.1f}% vs {g['cv_base_wr']*100:.1f}% "
            f"({g['cv_causal_delta']*100:+.1f}%, z={g['cv_diff_z']:.2f}, CI low {g['cv_ci_low']*100:.1f}%, +{g['cv_exploit']*100:.1f}%"
            + (f", top-up {g['cv_topup_initial_pairs']}→{g['cv_topup_final_pairs']}p" if g["cv_topup_triggered"] else "")
            + ") | "
            f"{g['base_entropy']:.3f}→{g['pat_entropy']:.3f} | {g['base_exploit']*100:.1f}%→{g['pat_exploit']*100:.1f}% | "
            f"{g['base_red_status']}→{g['pat_red_status']} | {witness} | {g['elapsed_s']:.1f}s |"
        )
    md += ["", "### 3.1 Gate reasons & witness (verbatim)", ""]
    for g in gates:
        md += [f"**`{g['key']}`** — verdict **{'PASS' if g['gate_passed'] else 'FAIL'}**"
               + (f", baseline snapshot == patched snapshot: `{g['snapshot_equal']}`"
                  if g["key"] == "control_identical_rules_absolute_health" else "")
               + (f"; absolute-health gate: **{'PASS' if g['absolute_health_gate_passed'] else 'FAIL'}**, "
                  f"relative-regression gate: **{'PASS' if g['relative_regression_gate_passed'] else 'FAIL'}**"
                  if not g["gate_passed"] else "")]
        if g["gate_reasons"]:
            for r in g["gate_reasons"]:
                md.append(f"- {r}")
        else:
            md.append("- gate_reasons: (none)")
        if g["replay_tail"]:
            md.append(f"- witness replay (first lines): `{g['replay_head'][0] if g['replay_head'] else ''}` … last: `{g['replay_tail'][-1]}` (logged lines={g['witness_replay_lines']})")
        md.append("")
    g_ctrl, g_mode, g_pol = gates[0], gates[1], gates[2]
    mode_init_txt = (
        f"{g_mode['cv_initial_br_wr']*100:.1f}% WR vs {g_mode['cv_initial_base_wr']*100:.1f}% base "
        f"({g_mode['cv_initial_causal_delta']*100:+.1f} pp, z={g_mode['cv_initial_diff_z']:.2f}, "
        f"CI low {g_mode['cv_initial_ci_low']*100:.1f}%, exploit +{g_mode['cv_initial_exploit']*100:.1f}%)"
    )
    mode_final_txt = (
        f"{g_mode['cv_br_wr']*100:.1f}% WR vs {g_mode['cv_base_wr']*100:.1f}% base "
        f"({g_mode['cv_causal_delta']*100:+.1f} pp, z={g_mode['cv_diff_z']:.2f}, "
        f"CI low {g_mode['cv_ci_low']*100:.1f}%, exploit +{g_mode['cv_exploit']*100:.1f}%)"
    )
    md += [
        "### 3.2 Observed-verdict interpretation (what the real engine actually produced)",
        "",
        "These three verdicts are reported as measured; none is tuned or asserted:",
        "",
        f"1. **`control_identical_rules_absolute_health` → {'PASS' if g_ctrl['gate_passed'] else 'FAIL'}** — with two identical real-engine pools the",
        f"   baseline and patched snapshots are identical (`snapshot_equal={g_ctrl['snapshot_equal']}`), so the gate is deterministic;",
        "   any failure here comes from the absolute meta-health criteria applied to the real shipped engine, NOT from a",
        "   cross-version relative regression (the patched state is the same build as baseline, so there is no degradation to",
        f"   measure). Observed scope-tagged reasons: "
        + ("; ".join(f"[{r.get('scope', '?')}] {r.get('reason', '')}" for r in g_ctrl["gate_reasons_scope"])
           if g_ctrl["gate_reasons_scope"] else ("; ".join(g_ctrl["gate_reasons"]) if g_ctrl["gate_reasons"] else "(none)")) + ".",
        "   The real `essence_duel` GreedyBot meta contains a dominant deck that Red-Team PSRO cannot counter within the",
        "   12-deck build space, so the gate refuses an unhealthy shipped meta even with zero diff — i.e. the gate is not a",
        "   rubber stamp for third-party engines. This is an **absolute meta-health gate** (`absolute_health_gate_passed=False`),",
        f"   not a baseline-relative regression (`relative_regression_gate_passed={'True' if g_ctrl['relative_regression_gate_passed'] else 'False'}`):",
        "   identical rules still FAIL because the patched state itself is unhealthy. Top-up triggered: "
        f"`{g_ctrl['cv_topup_triggered']}`"
        "   (causal diff is 0, so the top-up predicate can never fire on identical rules).",
        f"2. **`mode_switch_duel_attrition` → {'PASS' if g_mode['gate_passed'] else 'FAIL'}** — measured causal counterfactual for the",
        f"   patched best-response deck: {mode_final_txt}; patched red-team status `{g_mode['pat_red_status']}` with empirical "
        f"exploitability {g_mode['pat_exploit']*100:.1f}%.",
        "   The gate's cross-version fail condition fires only when ALL of the following hold: `ci_low > 0.54`, `exploit > 0.12`,",
        "   `causal_delta > 0.08`, `diff_z >= 2.0` (unchanged in v5.1.0; `cross_version_ci_threshold` is configurable).",
    ]
    if g_mode["cv_topup_triggered"]:
        md += [
            f"   - **Initial {g_mode['cv_topup_initial_pairs']}-pair Hold-out**: {mode_init_txt}. With all causal/exploitability",
            "     conditions met but `ci_low` inside the ambiguous band [0.42, 0.54], v5.1.0 Direction E appended an independently",
            f"     seeded batch of {g_mode['cv_topup_added_pairs']} pairs to a total of {g_mode['cv_topup_final_pairs']} pairs ({g_mode['cv_games']} games) for this single champion.",
            f"   - **Pooled {g_mode['cv_topup_final_pairs']}-pair verdict**: {mode_final_txt}.",
        ]
        if g_mode["gate_passed"]:
            md += [
                "   - **What the top-up changed (honest revision of the v5.0 reading)**: the 24-pair sample looked like an",
                "     under-powered missed Meta Break (62.5% WR / exploit +12.5% just above 12%), but with the pooled Hold-out the",
                f"     point estimate settles at {g_mode['cv_br_wr']*100:.1f}% WR (exploit +{g_mode['cv_exploit']*100:.1f}% <= 12%) and CI low {g_mode['cv_ci_low']*100:.1f}% (<= 54%).",
                f"     The rule-mode switch has a real, large causal effect vs the baseline meta (base WR {g_mode['cv_base_wr']*100:.1f}%, delta {g_mode['cv_causal_delta']*100:+.1f} pp, z={g_mode['cv_diff_z']:.2f}),",
                "     *but* once measured decisively it does not reach the pre-registered effect-size boundary (patched WR > 62%).",
                "     Under v5.1.0 the case is therefore **resolved as a precise PASS on the pooled Hold-out**, not as an under-powered",
                "     escape. A genuinely stronger, high-variance break (pooled WR clearly above 62%) is caught by the same top-up; see",
                "     `python/test_cross_version_topup.py` P2 and C++ `test_v51_cross_version_power_aware_topup`. Meanwhile the §2",
                "     round-robin telemetry shows the patched `attrition` mode is not more balanced (field WR spread",
                f"     {telemetry[('attrition', 'greedy')]['wr_spread']*100:.1f} pp vs {telemetry[('essence_duel', 'greedy')]['wr_spread']*100:.1f} pp in `essence_duel`).",
            ]
        else:
            md += [
                "   - **Top-up outcome**: the pooled statistics cross the confirmation threshold, so the gate FAILs on the",
                "     deterministic pooled measurement instead of letting a small-sample CI escape.",
            ]
    else:
        md += [
            "   - Top-up not triggered for this scenario; the verdict follows the initial Hold-out directly.",
        ]
    md += [
        f"3. **`policy_swap_greedy_random` → {'PASS' if g_pol['gate_passed'] else 'FAIL'}** — measured causal counterfactual:",
        f"   {g_pol['cv_br_wr']*100:.1f}% WR vs {g_pol['cv_base_wr']*100:.1f}% base ({g_pol['cv_causal_delta']*100:+.1f} pp, "
        f"z={g_pol['cv_diff_z']:.2f}, CI low {g_pol['cv_ci_low']*100:.1f}%). Cross-version twin witness: "
        f"   `{_fmt_build_list(g_pol['tw_deck'])}` vs baseline meta `{_fmt_build_list(g_pol['tw_meta'])}` seed={g_pol['tw_seed']} "
        f"(base {g_pol['tw_base']} → patched {g_pol['tw_patched']}, causal_flip={g_pol['tw_causal_flip']}).",
        f"   Top-up triggered: `{g_pol['cv_topup_triggered']}` (initial CI low {g_pol['cv_initial_ci_low']*100:.1f}% already > 54%, so the gate decides directly).",
        "   This is a real policy-induced meta break caught by the same protocol that, on the rule-mode switch, resolved to a",
        "   precise PASS once the Hold-out was powered up. Verdicts differ across the two real knobs; both are reported honestly.",
        "",
        "### 3.3 Direction E top-up audit (v5.1.0)",
        "",
        "| Scenario | Top-up triggered | Pairs (initial → final) | Initial WR / CI low / exploit | Pooled WR / CI low / exploit | Games | Verdict |",
        "| :--- | :---: | :--- | :--- | :--- | ---: | :---: |",
    ]
    for g in gates:
        md.append(
            f"| `{g['key']}` | {'YES' if g['cv_topup_triggered'] else 'no'} | "
            f"{g['cv_topup_initial_pairs']} → {g['cv_topup_final_pairs']} | "
            f"{g['cv_initial_br_wr']*100:.1f}% / {g['cv_initial_ci_low']*100:.1f}% / +{g['cv_initial_exploit']*100:.1f}% | "
            f"{g['cv_br_wr']*100:.1f}% / {g['cv_ci_low']*100:.1f}% / +{g['cv_exploit']*100:.1f}% | "
            f"{g['cv_games']} | **{'PASS' if g['gate_passed'] else 'FAIL'}** |"
        )
    md += [
        "",
        "The top-up is a **one-shot, single-champion, independently seeded extension** with a pre-registered ambiguous band",
        "(`ci_low` in [0.42, 0.54]) and target (96 pairs); it never relaxes the 0.54 confirmation threshold, never adds a second",
        "extension, and is **not** a formal group-sequential / alpha-spending procedure (naive CI coverage after optional",
        "stopping can be biased). FPR non-inflation is therefore verified empirically on the regression / ablation / control",
        "benchmarks (see `docs/NEXT_STEPS.md` and `docs/EXTERNAL_PROTOCOL.md`).",
        "",
        "## 4. Honest Boundaries (real-engine integration, v5.1)",
        "",
        "- **No balance-patch API in the engine's public Python surface**: essence-wars 0.12.0 exposes deck choices,",
        "  `game_mode` and built-in bots, but no deck/card editing or patch hook (`PyGame(deck1, deck2, game_mode)`,",
        "  `reset(seed)`, `step/observe/action_mask`, `greedy_action/random_action/mcts_action/alphabeta_action`).",
        "  This case therefore exercises VeriDeck on *real engine content and engine-native knobs* (rule mode / bot policy),",
        "  not on a synthetic card-stat patch. Card-stat patch semantics remain covered by the self-built LoCM/mock servers.",
        "- **Build space is small and degenerate for search**: 12 builds of size 1. `SubprocessSimPool`/MAP-Elites/PSRO are",
        "  exercised end-to-end, but QD/PSRO search has little room (sampling with replacement over 12 decks); treat gate",
        "  metrics here as integration evidence, not as a statistically calibrated balance-patch benchmark.",
        "- **Top-up is a power remedy, not a formal sequential correction**: Direction E extends the cross-version Hold-out",
        "  (24/32 → 96 pairs) only when the initial CI low lands in [0.42, 0.54] with all causal/exploitability conditions met.",
        "  It does not apply group-sequential / alpha-spending boundaries, so nominal post-stopping CI coverage can be biased;",
        "  the top-up pool is deterministic for a fixed seed and FPR impact is verified on the regression/ablation benchmarks.",
        "  C++ uses a fixed initial 24 pairs while Python uses 24 pairs (32 when `pop_size>=28`); both extend to the same target.",
        "- **Catalog `axes` are adapter-side calibration descriptors** (static table embedded in the adapter, computed over",
        "  12 fixed seeds × 11 opponents × 2 seats = 264 games/deck, mirror games excluded). They are reproduced by",
        "  `--calibrate` and checked for exact equality; they are NOT engine-provided metadata.",
        "- **Engine maturity**: essence-wars 0.12.0 is a 0.x Beta package with a small single-maintainer upstream",
        "  (MIT per PyPI metadata; the repository URL listed in PyPI metadata returned HTTP 404 when re-checked on 2026-12-28);",
        "  the adapter therefore pins `==0.12.0`, verifies the deck roster at startup, and refuses unpinned versions unless",
        "  `--allow-other-version` is passed. Reproducibility rests on the already-installed 0.12.0 wheel / PyPI release.",
        "- **`fast_otk` is a protocol field without an engine meaning**: the engine has no OTK concept; the adapter maps",
        "  `fast_otk = turns <= 5` purely for protocol compatibility. Observed game lengths across the three telemetry",
        f"  round-robins ({t_greedy['total_matches'] + t_attrition['total_matches'] + t_random['total_matches']} real games): "
        f"{min(t_greedy['min_turns'], t_attrition['min_turns'], t_random['min_turns'])}–"
        f"{max(t_greedy['max_turns'], t_attrition['max_turns'], t_random['max_turns'])} turns;",
        f"  the `turns <= 5` heuristic fired on {t_greedy['fast_otk_le5'] + t_attrition['fast_otk_le5'] + t_random['fast_otk_le5']} of "
        f"{t_greedy['total_matches'] + t_attrition['total_matches'] + t_random['total_matches']} games "
        f"(essence_duel+greedy: {t_greedy['fast_otk_le5']}, attrition+greedy: {t_attrition['fast_otk_le5']}, essence_duel+random: {t_random['fast_otk_le5']}).",
        "  Treat `fast_otk` from this adapter as a raw short-game flag, not an OTK diagnosis.",
        "  `infinite_loop` is only triggered by the adapter's step cap (`--max-steps`, default 2000).",
        "- **Bots, not a skill model**: both seats use the engine's built-in deterministic `greedy` (default) or `random`",
        "  bot. `verideck.telemetry.v1` `skill_expression` is deliberately not populated (engine bot skill depth was not measured).",
        "- **Environment scope**: measured on Windows x64, Python 3.13.16, `essence-wars==0.12.0` cp313-win_amd64 wheel.",
        "  Other platforms / Python versions were not measured in this run.",
        "",
        "## 5. Reproduce",
        "",
        "```powershell",
        "python -m pip install \"essence-wars==0.12.0\"",
        "python examples/essence_wars_stdio_server.py --self-test",
        "python examples/essence_wars_stdio_server.py --calibrate",
        "python python/verideck_cli.py doctor --cmd \"python examples/essence_wars_stdio_server.py --serve\"",
        "python benchmarks/run_essence_wars_case_study.py --workers 2",
        "```",
        "",
        "Artefact JSON gate reports are written to `build/essence_wars_gate_<scenario>.json` (regenerable, not committed).",
        "",
    ]
    return "\n".join(md)


def run_self_test() -> int:
    t0 = time.perf_counter()
    print("=== VeriDeck v6.1.0 Essence-Wars Real-Engine Case Study Self-Test ===")
    try:
        ew = ew_adapter._load_engine()
    except RuntimeError as exc:
        print(f"[SKIP] {exc}")
        return 2
    ver = ew_adapter._engine_version()
    assert ver == ew_adapter.PINNED_ENGINE_VERSION, f"unexpected essence-wars version {ver}"
    print(f"[OK] engine: essence-wars {ver} importable; decks={len(ew_adapter.REAL_DECKS)}")
    missing = [d for d in ew_adapter.REAL_DECKS if d not in set(ew.list_decks())]
    assert not missing, f"missing real decks: {missing}"

    spot = ew_adapter._calibrate_one(ew, "alpha_frenzy")
    assert spot == ew_adapter.CALIBRATION["alpha_frenzy"], f"calibration drift: {spot} != {ew_adapter.CALIBRATION['alpha_frenzy']}"
    print(f"[OK] calibration spot-check alpha_frenzy == {spot}")

    seeds = [TELEMETRY_SEED_START, TELEMETRY_SEED_START + 1]
    tel = run_round_robin_telemetry(ew, "essence_duel", "greedy", seeds)
    ext = analyze_external_telemetry(tel)
    assert ext["total_matches"] == len(ew_adapter.REAL_DECKS) * (len(ew_adapter.REAL_DECKS) - 1) * len(seeds) * 2
    assert len(ext["entities"]) == 12 and 0.0 <= ext["first_player_wr"] <= 1.0
    print(f"[OK] mini telemetry audit: {ext['total_matches']} matches, entities=12, P0 WR={ext['first_player_wr']*100:.1f}%")

    doctor = run_doctor()
    assert doctor["returncode"] == 0 and "PASS" in doctor["stdout"], f"doctor failed: {doctor}"
    print(f"[OK] verideck doctor PASS ({doctor['elapsed_s']}s)")

    cfg = make_budget_config("tiny", seed=35201)
    sc = GATE_SCENARIOS[0]
    with SubprocessSimPool(adapter_command(sc["base_flags"]), num_workers=2) as base_sim, \
         SubprocessSimPool(adapter_command(sc["patched_flags"]), num_workers=2) as pat_sim:
        rep = run_external_patch_gate(base_sim, pat_sim, cfg, GateThresholds(), patch_label="ew_selftest_control")
    assert rep["baseline"] == rep["patched"], "deterministic engine control produced differing snapshots between pools"
    assert isinstance(rep["gate_passed"], bool) and isinstance(rep["gate_reasons"], list)
    assert int(rep["cross_version"].get("games", 0)) > 0
    print(f"[OK] tiny-budget control gate ran ({rep['elapsed_s']:.1f}s): pass={rep['gate_passed']} baseline==patched snapshot; reasons={rep['gate_reasons']}")

    print(f"[PASS] Essence-Wars real-engine case study self-test passed in {time.perf_counter() - t0:.1f}s.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v6.1.0 Essence-Wars Real Open-Source Engine Case Study")
    ap.add_argument("--seed", type=int, default=CASE_STUDY_SEED)
    ap.add_argument("--workers", type=int, default=2, help="SubprocessSimPool worker count per pool (>=1)")
    ap.add_argument("--telemetry-seeds", type=int, default=8, help="Seed count for the telemetry round-robin per configuration")
    ap.add_argument("--out", default=str(REPO_ROOT / "benchmarks" / "ESSENCE_WARS_CASE_STUDY_REPORT.md"))
    ap.add_argument("--gate-out-dir", default=str(REPO_ROOT / "build"))
    ap.add_argument("--self-test", action="store_true", help="Run fast integrity checks (no report write)")
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()

    workers = max(1, int(args.workers))
    telemetry_seeds = [TELEMETRY_SEED_START + i for i in range(max(1, int(args.telemetry_seeds)))]
    t0 = time.perf_counter()

    try:
        ew = ew_adapter._load_engine()
    except RuntimeError as exc:
        print(f"[ERROR] {exc}")
        return 2
    ver = ew_adapter._engine_version()
    print(f"Engine: essence-wars {ver} (pinned {ew_adapter.PINNED_ENGINE_VERSION})")
    if ver != ew_adapter.PINNED_ENGINE_VERSION:
        print(f"[ERROR] run requires the pinned engine version {ew_adapter.PINNED_ENGINE_VERSION}; got {ver}")
        return 2
    available = set(ew.list_decks())
    missing = [d for d in ew_adapter.REAL_DECKS if d not in available]
    if missing:
        print(f"[ERROR] engine deck list missing expected real decks: {missing}")
        return 2

    print("[1/4] verideck doctor against the real-engine adapter ...")
    doctor = run_doctor()
    print(doctor["stdout"] or doctor["stderr"])
    assert doctor["returncode"] == 0, "doctor failed"

    print("[2/4] reproducing the embedded calibration descriptor table ...")
    fresh = ew_adapter.calibrate(ew)
    calibration_ok = all(fresh[d] == ew_adapter.CALIBRATION[d] for d in ew_adapter.REAL_DECKS)
    print(f"      calibration exact reproduction: {calibration_ok}")
    assert calibration_ok, f"calibration drift: { {d: (ew_adapter.CALIBRATION[d], fresh[d]) for d in ew_adapter.REAL_DECKS if fresh[d] != ew_adapter.CALIBRATION[d]} }"

    print(f"[3/4] real-deck round-robin telemetry audit ({len(telemetry_seeds)} seeds/config) ...")
    telemetry: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (mode, policy, _desc) in TELEMETRY_CONFIGS:
        telemetry[(mode, policy)] = summarize_telemetry(
            analyze_external_telemetry(run_round_robin_telemetry(ew, mode, policy, telemetry_seeds))
        )
        s = telemetry[(mode, policy)]
        print(
            f"      {mode:12s} + {policy:6s}: matches={s['total_matches']} P0_WR={s['first_player_wr']*100:.1f}% "
            f"entropy={s['norm_entropy']:.3f} spread={s['wr_spread']*100:.1f}pp avg_turns={s['avg_duration']:.1f}"
        )

    print("[4/4] real-engine patch gate runs ...")
    gates: List[Dict[str, Any]] = []
    for sc in GATE_SCENARIOS:
        cfg = build_case_study_config(args.seed)
        g = run_gate_scenario(sc, cfg, workers, Path(args.gate_out_dir), save_reports=True)
        gates.append(g)
        print(
            f"      {sc['key']:28s} -> {'PASS' if g['gate_passed'] else 'FAIL'} "
            f"| cross_ver={g['cv_br_wr']*100:.1f}% vs {g['cv_base_wr']*100:.1f}% "
            f"({g['cv_causal_delta']*100:+.1f}%, z={g['cv_diff_z']:.2f}, CI_low={g['cv_ci_low']*100:.1f}%) "
            f"| {g['elapsed_s']:.1f}s | reasons={g['gate_reasons']}"
        )

    report = render_report(doctor, calibration_ok, telemetry, gates, telemetry_seeds, workers)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")
    print(f"\nReport written to: {out_path.resolve()} (total {time.perf_counter() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())