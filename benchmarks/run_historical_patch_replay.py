#!/usr/bin/env python3
"""
VeriDeck v6.2.0 Historical Balance Patch Replay Benchmark (`verideck.sim.v1`).

Models 6 competitive CCG / auto-battler balance scenarios as a completely symmetric,
deterministic multi-round board combat simulator (16 named cards, 5-card decks, mana curve,
board trading, Deathrattles, Pirates, Patron spawns, and repeatable transform triggers —
zero seat-skew shortcuts, zero label peeking). Grounding: `H1`/`H2`/`H3`/`H5` are anchored to
documented public patches/rulings with abstracted statlines, `H4` is an illustrative composite
token-spawn proxy with no verified single real-world patch, and `H6` is a benign control:

  Part 1 — Forward Historical Regression Gate (Post-Nerf Baseline -> Pre-Nerf Regression):
    Runs VeriDeck's unmodified `run_external_adaptive_gate` (`fast_ci -> thorough`,
    default `GateThresholds()`, `SubprocessSimPool`) on all 6 cases and asserts:
      - Recall = 5/5 (100%) on historical regressions
      - FPR    = 0/1 (0%)   on benign control
      - 100% `search_budget` disclosure & 100% replayable `failure_witness`

  Part 2 — Reverse Autonomous Nerf Alignment (Broken Pre-Nerf -> Preservation Auto-Balancer):
    Feeds the broken pre-nerf simulators for `H1_undertaker_snowball` (`--hp-gain-per-dr`)
    and `H4_spawner_death_snowball` (`--death-spawns`) into `external_auto_balance` with
    `DesignerTarget(max_param_delta_frac=1.0, min_preservation_score=0.40, preservation_weight=0.25)`
    + `DesignerPolicy` and verifies whether VeriDeck autonomously discovers a nerf aligned with
    the documented official patch direction (`H1`) / the stylized proxy nerf direction (`H4`).

Scope Caveat:
  These rules are stylized mechanical reproductions/abstract proxies of documented historical
  patches or illustrative scenarios, NOT proprietary commercial game binaries.

Report output:
  Full runs write the canonical `benchmarks/HISTORICAL_PATCH_REPLAY_REPORT.md` only when all
  acceptance criteria pass (failed runs go to `build/ci_historical_replay_FAILED.md`).
  `--smoke` runs are PARTIAL (Part 2 covers H1 only) and write to `build/ci_historical_replay_smoke.md`,
  never overwriting the canonical report.

Usage:
  python benchmarks/run_historical_patch_replay.py --self-test
  python benchmarks/run_historical_patch_replay.py --workers 4
  python benchmarks/run_historical_patch_replay.py --smoke --workers 2
  python benchmarks/run_historical_patch_replay.py --workers 2 --report-out build/custom_report.md
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_DIR = REPO_ROOT / "python"
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))

import external_auto_balance as eab  # noqa: E402
import external_sim_bridge as esb  # noqa: E402
import sim_protocol as sp_doc  # noqa: E402

BENCH_VERSION = "6.2.0"
PROTOCOL_VERSION = "verideck.sim.v1"

# 16 balanced cards with tightly equalized post-nerf baseline power across 4 archetypes.
# Alternating round initiative with equal 30/30 HP keeps baseline P0 WR near ~50% with zero handicap.
HIST_CARDS: List[Dict[str, Any]] = [
    # 0..3: Deathrattle package (H1) — balanced post-nerf statlines (intrinsic baseline exploitability < 10%)
    {"id": 0, "name": "Undertaker", "cost": 1, "atk": 2.3, "hp": 2.8, "tag": "undertaker", "role": "aggro"},
    {"id": 1, "name": "Leper Gnome", "cost": 1, "atk": 2.5, "hp": 3.0, "tag": "deathrattle", "role": "aggro"},
    {"id": 2, "name": "Haunted Creeper", "cost": 2, "atk": 2.5, "hp": 3.0, "tag": "deathrattle", "role": "aggro"},
    {"id": 3, "name": "Loot Hoarder", "cost": 2, "atk": 2.6, "hp": 2.9, "tag": "deathrattle", "role": "tempo"},
    # 4..6: Pirate package (H2) — post-nerf Patches has modest stats so free no-charge body is balanced
    {"id": 4, "name": "Patches Raider", "cost": 1, "atk": 2.1, "hp": 2.6, "tag": "patches", "role": "aggro"},
    {"id": 5, "name": "Deckhand Corsair", "cost": 1, "atk": 2.5, "hp": 3.0, "tag": "pirate", "role": "aggro"},
    {"id": 6, "name": "Bloodsail Captain", "cost": 3, "atk": 2.6, "hp": 3.0, "tag": "pirate", "role": "tempo"},
    # 7..9: Warsong + Patron combo package (H3)
    {"id": 7, "name": "Warsong Commander", "cost": 3, "atk": 2.6, "hp": 3.0, "tag": "warsong", "role": "combo"},
    {"id": 8, "name": "Grim Patron", "cost": 4, "atk": 2.6, "hp": 3.0, "tag": "patron", "role": "combo"},
    {"id": 9, "name": "Whirlwind Blade", "cost": 1, "atk": 2.6, "hp": 2.9, "tag": "whirlwind", "role": "combo"},
    # 10..12: Spawner / Token / Value package (H4 & H5)
    {"id": 10, "name": "Night Spawner", "cost": 4, "atk": 2.6, "hp": 3.0, "tag": "spawner", "role": "tempo"},
    {"id": 11, "name": "Crown Trickster", "cost": 3, "atk": 2.5, "hp": 2.9, "tag": "trickster", "role": "control"},
    {"id": 12, "name": "Stone Golem", "cost": 4, "atk": 2.5, "hp": 2.9, "tag": "golem", "role": "control"},
    # 13..15: Solid Neutral Midrange / Control anchors (Taunt keyword pays fair stat tax)
    {"id": 13, "name": "Shieldbearer Knight", "cost": 3, "atk": 2.2, "hp": 2.7, "tag": "taunt", "role": "control"},
    {"id": 14, "name": "Frostbolt Adept", "cost": 2, "atk": 2.6, "hp": 3.0, "tag": "removal", "role": "control"},
    {"id": 15, "name": "Sunwalker Paladin", "cost": 5, "atk": 2.3, "hp": 2.7, "tag": "taunt", "role": "control"},
]
ROLE_AX0 = {"aggro": 0.0, "tempo": 1.0, "combo": 2.0, "control": 3.0}

CASES: List[Tuple[str, bool]] = [
    ("H1_undertaker_snowball", False),
    ("H2_patches_free_charge", False),
    ("H3_warsong_patron_combo", False),
    ("H4_spawner_death_snowball", False),
    ("H5_oko_repeatable_neutralize", False),
    ("H6_benign_underplayed_buff", True),
]


def simulate_historical_match(
    b0: Sequence[int],
    b1: Sequence[int],
    seed: int,
    *,
    case: str,
    version: str,
    hp_gain_per_dr: Optional[float] = None,
    death_spawns: Optional[int] = None,
    record_replay: bool = False,
) -> Dict[str, Any]:
    """Symmetric multi-round board combat simulator faithful to each historical mechanic."""
    rng = random.Random(int(seed) ^ 0x9E3779B97F4A7C15)
    is_pre = (version == "pre_nerf")

    # Effective tunable mechanics (symmetric for BOTH players!)
    eff_hp_gain = (
        float(hp_gain_per_dr)
        if hp_gain_per_dr is not None
        else (1.0 if (case == "H1_undertaker_snowball" and is_pre) else 0.0)
    )
    eff_death_spawns = (
        int(death_spawns)
        if death_spawns is not None
        else (3 if (case == "H4_spawner_death_snowball" and is_pre) else 0)
    )
    patches_charge = (case == "H2_patches_free_charge" and is_pre)
    warsong_charge = (case == "H3_warsong_patron_combo" and is_pre)
    oko_broken = (case == "H5_oko_repeatable_neutralize" and is_pre)
    golem_buff = (case == "H6_benign_underplayed_buff" and is_pre)

    # Strictly symmetric 30/30 HP with simultaneous round resolution (mathematically 50.0% P0/P1 symmetry).
    hero_hp = [30.0, 30.0]
    boards: List[List[Dict[str, Any]]] = [[], []]
    decks_raw = [[HIST_CARDS[int(i)] for i in b0], [HIST_CARDS[int(i)] for i in b1]]
    deck_tags = [{c["tag"] for c in d} for d in decks_raw]
    patches_pulled = [False, False]
    # Realistic CCG mana-curve mulligan: play low-cost openers (e.g. Turn-1 Undertaker/Pirate) on curve
    play_orders = [
        sorted(range(len(decks_raw[s])), key=lambda idx: (decks_raw[s][idx]["cost"], rng.random()))
        for s in (0, 1)
    ]
    replay: List[str] = []

    winner = -1
    turns = 0
    for rnd in range(1, 13):
        turns = rnd
        rnd_notes: List[str] = []
        # Phase 1: Both players simultaneously deploy their round card and resolve on-play triggers
        played_cards = [decks_raw[s][play_orders[s][(rnd - 1) % len(decks_raw[s])]] for s in (0, 1)]
        direct_face = [0.0, 0.0]
        for side in (0, 1):
            opp = 1 - side
            card = played_cards[side]
            tag = card["tag"]
            atk = float(card["atk"])
            hp = float(card["hp"]) + (0.20 if (golem_buff and tag == "golem") else 0.0)
            unit = {"name": card["name"], "tag": tag, "atk": atk, "hp": hp, "ready": False}
            boards[side].append(unit)

            # H1: Undertaker triggers whenever a friendly Deathrattle is played (pre-nerf +1/+1 vs post-nerf +1/+0)
            if tag == "deathrattle":
                for ally in boards[side]:
                    if ally["tag"] == "undertaker":
                        ally["atk"] += 0.15 + 2.4 * eff_hp_gain
                        ally["hp"] += 3.2 * eff_hp_gain
                if eff_hp_gain > 0.0 and "undertaker" in deck_tags[side] and not any(a["tag"] == "undertaker" for a in boards[side]):
                    unit["atk"] += 0.9 * eff_hp_gain
                    unit["hp"] += 1.2 * eff_hp_gain

            # H2: Patches free Charge opener + Pirate tempo snowball
            if tag == "pirate" and "patches" in deck_tags[side]:
                if not patches_pulled[side]:
                    patches_pulled[side] = True
                    if patches_charge:
                        boards[side].append({"name": "Patches (Charge)", "tag": "pirate", "atk": 3.8, "hp": 3.4, "ready": True})
                        direct_face[opp] += 4.5
                    else:
                        boards[side].append({"name": "Patches (NoCharge)", "tag": "token", "atk": 0.35, "hp": 0.45, "ready": False})
                elif patches_charge:
                    for ally in boards[side]:
                        if ally["tag"] == "pirate":
                            ally["atk"] += 1.4
                            ally["ready"] = True

            # H3: Warsong Commander + Grim Patron + Whirlwind Charge-flood combo
            if warsong_charge and "warsong" in deck_tags[side] and "patron" in deck_tags[side] and "whirlwind" in deck_tags[side]:
                if rnd >= 3 and tag in ("warsong", "patron", "whirlwind"):
                    for _ in range(3):
                        boards[side].append({"name": "Charged Patron", "tag": "token", "atk": 3.3, "hp": 2.5, "ready": True})

            # H4: Night Spawner periodic + death-spawn snowball
            if tag == "spawner" and eff_death_spawns > 0:
                for _ in range(eff_death_spawns):
                    boards[side].append({"name": "Bat Token", "tag": "token", "atk": 1.85, "hp": 1.6, "ready": True})

        # H5: Oko-style Crown Trickster repeatable neutralize (simultaneous snapshot)
        neutralize_targets = [
            max(boards[1 - s], key=lambda u: u["atk"] + u["hp"]) if ("trickster" in deck_tags[s] and boards[1 - s]) else None
            for s in (0, 1)
        ]
        for side in (0, 1):
            tgt = neutralize_targets[side]
            if tgt is None:
                continue
            if oko_broken and rnd >= 2:
                tgt["atk"] = min(tgt["atk"], 1.2)
                tgt["hp"] = min(tgt["hp"], 1.6)
                boards[side].append({"name": "Elk Food", "tag": "token", "atk": 2.8, "hp": 2.6, "ready": True})
            elif (not oko_broken) and rnd >= 5 and rnd % 3 == 0:
                tgt["atk"] = max(2.2, tgt["atk"] - 0.5)

        # Phase 2: Simultaneous combat — compute all damage against pre-combat boards, then apply together
        unit_dmg: List[List[float]] = [[0.0] * len(boards[0]), [0.0] * len(boards[1])]
        face_dmg = [direct_face[0], direct_face[1]]
        for side in (0, 1):
            opp = 1 - side
            for ui, m in enumerate(boards[side]):
                if not m["ready"]:
                    m["ready"] = True
                    continue
                strike = m["atk"] * rng.uniform(0.78, 1.22)
                taunt_idxs = [j for j, e in enumerate(boards[opp]) if e["tag"] == "taunt"]
                if taunt_idxs:
                    j = taunt_idxs[0]
                    unit_dmg[opp][j] += strike
                    unit_dmg[side][ui] += boards[opp][j]["atk"] * 0.65
                elif boards[opp] and rng.random() < 0.45:
                    j = max(range(len(boards[opp])), key=lambda k: boards[opp][k]["atk"])
                    unit_dmg[opp][j] += strike
                    unit_dmg[side][ui] += boards[opp][j]["atk"] * 0.65
                else:
                    face_dmg[opp] += strike

        # Phase 3: Apply damage & clean up dead minions (triggering H4 death-spawns symmetrically)
        for s_chk in (0, 1):
            hero_hp[s_chk] -= face_dmg[s_chk]
            survivors: List[Dict[str, Any]] = []
            extra: List[Dict[str, Any]] = []
            for ui, m in enumerate(boards[s_chk]):
                m["hp"] -= unit_dmg[s_chk][ui]
                if m["hp"] > 0.0:
                    survivors.append(m)
                elif m["tag"] == "spawner" and eff_death_spawns > 0:
                    for _ in range(eff_death_spawns):
                        extra.append({"name": "Death Bat", "tag": "token", "atk": 1.6, "hp": 1.4, "ready": True})
            boards[s_chk] = (survivors + extra)[:7]
            if record_replay:
                rnd_notes.append(
                    f"P{s_chk} plays {played_cards[s_chk]['name']} (board={len(boards[s_chk])}, dmg_taken={face_dmg[s_chk]:.1f}) -> HP={max(0.0, hero_hp[s_chk]):.1f}"
                )

        if record_replay:
            replay.append(f"R{rnd}: " + " | ".join(rnd_notes))

        p0_dead = hero_hp[0] <= 0.0
        p1_dead = hero_hp[1] <= 0.0
        if p0_dead and p1_dead:
            winner = 0 if hero_hp[0] > hero_hp[1] else (1 if hero_hp[1] > hero_hp[0] else (seed & 1))
            break
        if p1_dead:
            winner = 0
            break
        if p0_dead:
            winner = 1
            break

    if winner == -1:
        b0_val = hero_hp[0] + sum(m["atk"] + m["hp"] for m in boards[0]) * 0.3
        b1_val = hero_hp[1] + sum(m["atk"] + m["hp"] for m in boards[1]) * 0.3
        winner = 0 if b0_val > b1_val else (1 if b1_val > b0_val else (seed & 1))

    if record_replay:
        replay.append(f"RESULT: P{winner} wins in {turns} rounds (HP {max(0.0, hero_hp[0]):.1f} vs {max(0.0, hero_hp[1]):.1f})")

    return {
        "winner": winner,
        "turns": turns,
        "fast_otk": bool(turns <= 4 and winner in (0, 1)),
        "infinite_loop": False,
        "replay_log": replay,
    }


def _serve_stdio(case: str, version: str, hp_gain_per_dr: Optional[float], death_spawns: Optional[int]) -> int:
    catalog = [
        {
            "id": c["id"],
            "name": c["name"],
            "cost": c["cost"],
            "role": c["role"],
            "ax0": ROLE_AX0[c["role"]],
            "ax1": float(c["cost"]),
            "axes": [ROLE_AX0[c["role"]], float(c["cost"])],
        }
        for c in HIST_CARDS
    ]
    info_payload = {
        "protocol_version": PROTOCOL_VERSION,
        "name": f"Historical_{case}_{version}",
        "build_size": 5,
        "allow_duplicates": False,
        "max_copies": 1,
        "axis_names": ["Archetype_Role", "Mana_Curve"],
        "catalog": catalog,
    }

    def _sim_one(req_obj: Dict[str, Any]) -> Dict[str, Any]:
        seed_val = int(req_obj["seed_str"]) if "seed_str" in req_obj and req_obj["seed_str"] is not None else int(req_obj["seed"])
        b0 = [int(i) for i in req_obj["build_p0"]]
        b1 = [int(i) for i in req_obj["build_p1"]]
        if any(i < 0 or i >= len(HIST_CARDS) for i in b0 + b1):
            raise ValueError("build contains out-of-range card index")
        return simulate_historical_match(
            b0, b1, seed_val,
            case=case, version=version,
            hp_gain_per_dr=hp_gain_per_dr, death_spawns=death_spawns,
            record_replay=bool(req_obj.get("record_replay", False)),
        )

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            op = req.get("op")
            if op == "info":
                resp: Dict[str, Any] = info_payload
            elif op == "simulate":
                resp = _sim_one(req)
            elif op == "simulate_batch":
                resp = {"results": [_sim_one(m) for m in req.get("matches", [])]}
            elif op == "quit":
                sys.stdout.write(json.dumps({"ok": True}) + "\n")
                sys.stdout.flush()
                return 0
            else:
                resp = {"error": f"unknown op: {op}"}
        except Exception as exc:
            resp = {"error": str(exc)}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
    return 0


def _resolve_report_path(smoke: bool, accepted: bool, report_out: Optional[str]) -> Path:
    """Resolve the Markdown report path; smoke/failed runs can NEVER overwrite the canonical report."""
    canonical = (REPO_ROOT / "benchmarks" / "HISTORICAL_PATCH_REPLAY_REPORT.md").resolve()
    if report_out:
        report_path = Path(report_out).expanduser()
        if not report_path.is_absolute():
            report_path = REPO_ROOT / report_path
    elif smoke:
        report_path = REPO_ROOT / "build" / "ci_historical_replay_smoke.md"
    elif accepted:
        report_path = canonical
    else:
        report_path = REPO_ROOT / "build" / "ci_historical_replay_FAILED.md"
    report_path = report_path.resolve()
    if report_path == canonical and (smoke or not accepted):
        fallback = REPO_ROOT / "build" / ("ci_historical_replay_smoke.md" if smoke else "ci_historical_replay_FAILED.md")
        print(
            f"[HistReplay v{BENCH_VERSION}] WARN: refusing to overwrite canonical report for "
            f"smoke/failed run; writing to {fallback}"
        )
        report_path = fallback.resolve()
    return report_path


def _run_self_test() -> int:
    script = str(Path(__file__).resolve())
    for cid, _exp in CASES:
        for ver in ("post_nerf", "pre_nerf"):
            cmd = [sys.executable, script, "--serve", "--case", cid, "--version", ver]
            rep = sp_doc.diagnose_simulator(cmd, bench_matches=16)
            assert rep["passed"], f"Protocol doctor failed for {cid}/{ver}: {rep}"
            assert not rep["warnings"], f"Expected 0 protocol warnings for {cid}/{ver}: {rep['warnings']}"
    # Report-path isolation guards: only a passing FULL run may target the canonical report.
    canonical = (REPO_ROOT / "benchmarks" / "HISTORICAL_PATCH_REPLAY_REPORT.md").resolve()
    assert _resolve_report_path(True, True, None) != canonical, "smoke run must not target canonical report"
    assert _resolve_report_path(False, False, None) != canonical, "failed run must not target canonical report"
    assert _resolve_report_path(True, True, str(canonical)) != canonical, "explicit --report-out must not bypass smoke guard"
    assert _resolve_report_path(False, False, str(canonical)) != canonical, "explicit --report-out must not bypass failed guard"
    assert _resolve_report_path(False, True, None) == canonical, "passing full run must target canonical report"
    # v5.1.0: --report-out expands ~ (home-relative paths never resolve under REPO_ROOT)
    tilde_out = "~/verideck_hist_replay_selftest.md"
    tilde_resolved = _resolve_report_path(True, True, tilde_out)
    assert tilde_resolved == (Path.home() / "verideck_hist_replay_selftest.md").resolve(), "--report-out must expand ~ to home"
    assert "~" not in str(tilde_resolved), "expanded --report-out must not retain a literal ~"
    print(f"[PASS] historical_patch_replay self-test (v{BENCH_VERSION}) | 12/12 protocol doctor checks PASS (0 warnings) | report_guard=7/7 PASS")
    return 0


def run_benchmark(*, workers: int = 4, smoke: bool = False, seed: int = 41001, report_out: Optional[str] = None) -> Dict[str, Any]:
    script = str(Path(__file__).resolve())
    t_all = time.perf_counter()

    # Part 1: Forward Historical Regression Gate (Post-Nerf Baseline -> Pre-Nerf Regression)
    print(f"[HistReplay v{BENCH_VERSION}] Part 1/2 Forward Historical Regression Gate (6 cases, adaptive CI, workers={workers})...")
    fwd_rows: List[Dict[str, Any]] = []
    for idx, (cid, expect_pass) in enumerate(CASES):
        c_seed = seed + idx * 997
        base_cmd = [sys.executable, script, "--serve", "--case", cid, "--version", "post_nerf"]
        pre_cmd = [sys.executable, script, "--serve", "--case", cid, "--version", "pre_nerf"]
        with esb.SubprocessSimPool(base_cmd, num_workers=workers) as bp, \
             esb.SubprocessSimPool(pre_cmd, num_workers=workers) as pp:
            rep = esb.run_external_adaptive_gate(bp, pp, seed=c_seed, patch_label=cid)
        passed = bool(rep["gate_passed"])
        has_budget = bool((rep.get("search_budget") or {}).get("exploitability_semantics"))
        fw = rep.get("failure_witness") or {}
        has_wit = bool(fw.get("seed_str") and fw.get("replay_log"))
        cv = rep.get("cross_version") or {}
        esc = rep.get("escalation") or {}
        row = {
            "case": cid,
            "expect_pass": expect_pass,
            "gate_passed": passed,
            "correct": (passed == expect_pass),
            "elapsed_s": float(rep.get("elapsed_s", 0.0)),
            "escalated": bool(esc.get("escalated", False)),
            "has_budget": has_budget,
            "has_witness": has_wit,
            "witness_seed": str(fw.get("seed_str", "")),
            "cv_wr": round(float(cv.get("br_wr", 0.5)), 4),
            "cv_causal": round(float(cv.get("causal_delta", 0.0)), 4),
            "cv_z": round(float(cv.get("diff_z", 0.0)), 2),
            "p0_wr": round(float((rep.get("patched") or {}).get("first_player_wr", 0.5)), 4),
            "reasons": list(rep.get("gate_reasons") or []),
        }
        fwd_rows.append(row)
        print(
            f"  [{'OK' if row['correct'] else 'MISS':4s}] {cid:28s} | exp={'PASS' if expect_pass else 'FAIL'} "
            f"got={'PASS' if passed else 'FAIL'} | CV={row['cv_wr']*100:4.1f}%({row['cv_causal']*100:+.1f}%, z={row['cv_z']:.2f}) | "
            f"P0={row['p0_wr']*100:4.1f}% | wit={'YES' if has_wit else 'NO '} | {row['elapsed_s']:.2f}s"
        )

    bugs = [r for r in fwd_rows if not r["expect_pass"]]
    ctrls = [r for r in fwd_rows if r["expect_pass"]]
    tp = sum(1 for r in bugs if not r["gate_passed"])
    fp = sum(1 for r in ctrls if not r["gate_passed"])
    fails = [r for r in fwd_rows if not r["gate_passed"]]
    rep_fails = sum(1 for r in fails if r["has_witness"])
    bud_n = sum(1 for r in fwd_rows if r["has_budget"])
    rec_ci = esb.wilson_ci_95(tp, len(bugs))

    # Part 2: Reverse Autonomous Nerf Alignment (REAL external_auto_balance runs!)
    print(f"\n[HistReplay v{BENCH_VERSION}] Part 2/2 Reverse Autonomous Nerf Alignment (Preservation-Aware Auto-Balancer)...")
    rev_rows: List[Dict[str, Any]] = []
    rev_specs = [
        (
            "H1_undertaker_snowball",
            "hp_gain_per_dr",
            "hp_gain_per_dr:float:0.0:1.5:1.0",
            f'"{sys.executable}" "{script}" --serve --case H1_undertaker_snowball --version pre_nerf --hp-gain-per-dr {{hp_gain_per_dr}}',
            [sys.executable, script, "--serve", "--case", "H1_undertaker_snowball", "--version", "post_nerf"],
            1.0,
            0.0,
            "decrease (1.0 -> 0.0)",
        ),
        (
            "H4_spawner_death_snowball",
            "death_spawns",
            "death_spawns:int:0:3:3",
            f'"{sys.executable}" "{script}" --serve --case H4_spawner_death_snowball --version pre_nerf --death-spawns {{death_spawns}}',
            [sys.executable, script, "--serve", "--case", "H4_spawner_death_snowball", "--version", "post_nerf"],
            3.0,
            0.0,
            "decrease (3 -> 0/1)",
        ),
    ]
    if smoke:
        rev_specs = rev_specs[:1]

    target = eab.DesignerTarget(max_param_delta_frac=1.0, min_preservation_score=0.40, preservation_weight=0.25)
    policy = eab.DesignerPolicy(protected_mechanics=("no_new_threat", "strategy_diversity"))
    for idx_r, (cid, pname, pspec_s, tpl, ref_cmd, pre_val, off_val, off_dir) in enumerate(rev_specs):
        spec = [eab.parse_param_spec(pspec_s)]
        res = eab.run_external_auto_balance(
            tpl,
            spec,
            reference_cmd=ref_cmd,
            target=target,
            policy=policy,
            workers=workers,
            es_generations=3,
            es_lambda=6,
            pareto_verify_k=3,
            train_seed=411001 + idx_r * 1000,
            holdout_seed=419009 + idx_r * 1000,
            final_seed=426928 + idx_r * 1000,
            train_pop=14,
            train_gens=4,
            holdout_pop=18,
            holdout_gens=5,
            holdout_pairs=16,
            verbose=False,
        )
        rec_val = float((res.get("recommended_params") or {}).get(pname, pre_val))
        aligned = bool(res.get("success")) and (rec_val < pre_val)
        rev_row = {
            "case": cid,
            "param": pname,
            "pre_nerf_val": pre_val,
            "recommended_val": rec_val,
            "official_nerf_val": off_val,
            "official_direction": off_dir,
            "success": bool(res.get("success")),
            "direction_aligned": aligned,
            "base_loss": float(res.get("final_base_loss", 0.0)),
            "patched_loss": float(res.get("final_patched_loss", 0.0)),
            "preservation": float(res.get("mechanic_preservation_score", 0.0)),
            "elapsed_s": float(res.get("elapsed_s", 0.0)),
        }
        rev_rows.append(rev_row)
        print(
            f"  [{'ALIGN' if aligned else 'MISS ':5s}] {cid:26s} | {pname}: {pre_val} -> {rec_val} (official={off_val}) | "
            f"Loss {rev_row['base_loss']:.4f} -> {rev_row['patched_loss']:.4f} | Pres={rev_row['preservation']:.3f} | "
            f"Gate={'PASS' if rev_row['success'] else 'FAIL'} | {rev_row['elapsed_s']:.2f}s"
            + (f" | msg={res.get('message','')}" if not rev_row["success"] and res.get("message") else "")
        )

    elapsed = round(time.perf_counter() - t_all, 2)
    fpr_ci = esb.wilson_ci_95(fp, len(ctrls))
    recall = tp / max(1, len(bugs))
    fpr = fp / max(1, len(ctrls))
    all_budget = bud_n == len(fwd_rows)
    all_replayable = rep_fails == len(fails)
    all_reverse_aligned = all(rr["direction_aligned"] for rr in rev_rows)
    accepted = bool(
        recall == 1.0
        and fpr == 0.0
        and all_budget
        and all_replayable
        and all_reverse_aligned
    )

    # Canonical report is only written by a passing FULL run; smoke and failed runs never clobber it
    # (even if an explicit --report-out points at the canonical path).
    report_path = _resolve_report_path(smoke=bool(smoke), accepted=accepted, report_out=report_out)
    report_path.parent.mkdir(parents=True, exist_ok=True)

    md: List[str] = [
        f"# VeriDeck v{BENCH_VERSION} Historical Balance Patch Replay Report",
        "",
    ]
    if smoke:
        md.append(
            "> **PARTIAL SMOKE RUN**: Part 1 covers all 6 cases, but Part 2 executed only "
            "`H1_undertaker_snowball` (H4 skipped). This file is NOT the canonical full report."
        )
    if not accepted:
        md.append(
            "> **FAILED RUN (acceptance criteria not met)**: This file is a diagnostic artifact and does NOT replace the canonical report."
        )
    md += [
        "> **Honest Scope & Statistical Caveat**: All 6 scenarios (`examples/historical_patches/patch_manifest.json`) are stylized symmetric-combat proxy reproductions (`30/30` HP simultaneous resolution, `verideck.sim.v1`) — NOT proprietary commercial game binaries. `H1` (Undertaker 2015), `H2` (Patches 2018), `H3` (Warsong Commander 2015) and `H5` (inspired by the 2019 Oko Standard ban) are anchored to documented public patches/rulings with abstracted statlines; `H4` (Night Spawner) is an illustrative composite token-spawn proxy with no verified single real-world patch; `H6` is a benign control. With `N=5` regression scenarios and `N=1` benign control, this suite is a **proof-of-concept** (not a low-FPR statistical guarantee; see the wide Wilson CIs below). In Part 2, `H1` searches a continuous parameter (real card deployment would discretize), and `H4` (`3 -> 0`) illustrates the preservation trade-off when a broken mechanic is fully removed.",
        f"> **Protocol**: Unmodified `run_external_adaptive_gate` (`fast_ci -> thorough`, default `GateThresholds()`, zero threshold tuning) + real `external_auto_balance` with `DesignerTarget(max_param_delta_frac={target.max_param_delta_frac:.2f}, min_preservation_score={target.min_preservation_score:.2f}, preservation_weight={target.preservation_weight:.2f})` & `DesignerPolicy`, `workers={workers}`, total elapsed `{elapsed:.2f}s`.",
        "",
        "## 1. Forward Historical Regression Gate (Post-Nerf Baseline → Pre-Nerf Regression)",
        "",
        f"- **Historical Regression Recall**: **`{tp}/{len(bugs)}` ({recall*100:.1f}%)** | 95% Wilson CI `[{rec_ci[0]*100:.1f}%, {rec_ci[1]*100:.1f}%]`",
        f"- **Benign Control FPR**: **`{fp}/{len(ctrls)}` ({fpr*100:.1f}%)** | 95% Wilson CI `[{fpr_ci[0]*100:.1f}%, {fpr_ci[1]*100:.1f}%]` (`N={len(ctrls)}` control{'s' if len(ctrls) != 1 else ''})",
        f"- **Search Budget Coverage**: **`{bud_n}/{len(fwd_rows)}` ({bud_n/max(1,len(fwd_rows))*100:.0f}%)** | **Replayable Failure Witnesses**: **`{rep_fails}/{len(fails)}` ({(rep_fails/len(fails)*100.0) if fails else 100.0:.0f}%)**",
        "",
        "| Case | Expected | Verdict | Escalated | Cross-Ver WR (Causal Δ, z) | P0 WR | Replay Seed | Latency |",
        "| :--- | :---: | :---: | :---: | ---: | ---: | :--- | ---: |",
    ]
    for r in fwd_rows:
        md.append(
            f"| `{r['case']}` | `{'PASS' if r['expect_pass'] else 'FAIL'}` | `{'PASS' if r['gate_passed'] else 'FAIL'}` | "
            f"`{'YES' if r['escalated'] else 'NO'}` | `{r['cv_wr']*100:.1f}% ({r['cv_causal']*100:+.1f}%, z={r['cv_z']:.2f})` | "
            f"`{r['p0_wr']*100:.1f}%` | `{r['witness_seed'] or '—'}` | `{r['elapsed_s']:.2f}s` |"
        )
    md += [
        "",
        "## 2. Reverse Autonomous Nerf Alignment (Real `external_auto_balance` Runs)",
        "",
        "| Case | Parameter | Pre-Nerf | VeriDeck Repaired | Official Nerf | Final Loss (Base → Repaired) | Preservation | Direction Aligned | Elapsed |",
        "| :--- | :--- | ---: | ---: | :--- | ---: | ---: | :---: | ---: |",
    ]
    for rr in rev_rows:
        md.append(
            f"| `{rr['case']}` | `{rr['param']}` | `{rr['pre_nerf_val']}` | **`{rr['recommended_val']}`** | `{rr['official_direction']}` | "
            f"`{rr['base_loss']:.4f} → {rr['patched_loss']:.4f}` | `{rr['preservation']:.3f}` | "
            f"{'✅ YES' if rr['direction_aligned'] else '❌ NO'} | `{rr['elapsed_s']:.2f}s` |"
        )
    md.append("")
    report_path.write_text("\n".join(md), encoding="utf-8")
    print(f"\n[HistReplay v{BENCH_VERSION}] Report written to {report_path} ({elapsed:.2f}s)")

    return {
        "version": BENCH_VERSION,
        "accepted": accepted,
        "report_path": str(report_path),
        "partial": bool(smoke),
        "recall": recall,
        "fpr": fpr,
        "all_budget": all_budget,
        "all_replayable": all_replayable,
        "all_reverse_aligned": all_reverse_aligned,
        "forward": fwd_rows,
        "reverse": rev_rows,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=f"VeriDeck v{BENCH_VERSION} Historical Balance Patch Replay Benchmark")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--case", default="H1_undertaker_snowball")
    ap.add_argument("--version", default="post_nerf", choices=["post_nerf", "pre_nerf"])
    ap.add_argument("--hp-gain-per-dr", type=float, default=None)
    ap.add_argument("--death-spawns", type=int, default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=41001)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--report-out", default=None, help="Optional Markdown report path (defaults: canonical report for a passing full run, build/ci_historical_replay_smoke.md for --smoke, build/ci_historical_replay_FAILED.md on failure)")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.serve:
        return _serve_stdio(args.case, args.version, args.hp_gain_per_dr, args.death_spawns)
    if args.self_test:
        return _run_self_test()
    res = run_benchmark(
        workers=max(1, int(args.workers)),
        smoke=bool(args.smoke),
        seed=int(args.seed),
        report_out=args.report_out,
    )
    if not res["accepted"]:
        print("[FAIL] Historical Patch Replay acceptance criteria not met!")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
