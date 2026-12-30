#!/usr/bin/env python3
"""
VeriDeck v3.7.1 Example: Cross-Language JSON-Stdio External Combat Server & Bridge Demo.

Demonstrates how ANY external headless combat binary (Unity/C#, Unreal/C++,
Rust, Go, Java, Node, etc.) integrates with VeriDeck's MAP-Elites + Red-Team
PSRO + Cross-Version Counterfactual CI Gate over persistent stdin/stdout
newline-delimited JSON — with ZERO Python adapter boilerplate.

Usage:
  1) Run as a pure external JSON-Lines stdin/stdout combat server:
       python examples/mock_stdio_combat_server.py --serve [--chrono-mult 2.4]

  2) Run end-to-end subprocess pipe self-test (Clean No-Op PASS + Planted Bug FAIL):
       python examples/mock_stdio_combat_server.py --self-test [--out-json gate.json]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List

ROSTER: List[Dict[str, Any]] = [
    {"id": 0,  "name": "Iron Vanguard", "cost": 2, "role": "tank",     "hp": 150.0, "atk": 16.0, "speed": 0.85, "armor": 10.0},
    {"id": 1,  "name": "Stone Warden",  "cost": 3, "role": "tank",     "hp": 175.0, "atk": 15.0, "speed": 0.80, "armor": 12.0},
    {"id": 2,  "name": "Flame Archer",  "cost": 2, "role": "dps",      "hp":  95.0, "atk": 28.0, "speed": 1.05, "armor":  3.0},
    {"id": 3,  "name": "Frost Mage",    "cost": 3, "role": "dps",      "hp": 100.0, "atk": 30.0, "speed": 1.00, "armor":  3.0},
    {"id": 4,  "name": "Storm Gunner",  "cost": 4, "role": "dps",      "hp": 110.0, "atk": 34.0, "speed": 1.05, "armor":  4.0},
    {"id": 5,  "name": "Shadow Blade",  "cost": 3, "role": "assassin", "hp":  92.0, "atk": 31.0, "speed": 1.15, "armor":  2.0},
    {"id": 6,  "name": "Night Stalker", "cost": 2, "role": "assassin", "hp":  88.0, "atk": 27.0, "speed": 1.12, "armor":  2.0},
    {"id": 7,  "name": "Holy Cleric",   "cost": 2, "role": "support",  "hp": 110.0, "atk": 16.0, "speed": 0.95, "armor":  5.0},
    {"id": 8,  "name": "Bard Oracle",   "cost": 3, "role": "support",  "hp": 115.0, "atk": 18.0, "speed": 1.00, "armor":  5.0},
    {"id": 9,  "name": "Chrono Weaver", "cost": 4, "role": "chrono",   "hp": 105.0, "atk": 24.0, "speed": 1.10, "armor":  4.0},
    {"id": 10, "name": "War Golem",     "cost": 4, "role": "tank",     "hp": 190.0, "atk": 19.0, "speed": 0.78, "armor": 13.0},
    {"id": 11, "name": "Solar Knight",  "cost": 3, "role": "tank",     "hp": 155.0, "atk": 21.0, "speed": 0.92, "armor":  8.0},
]


def simulate_combat(
    build_p0: List[int],
    build_p1: List[int],
    seed: int,
    chrono_mult: float,
    record_replay: bool,
) -> Dict[str, Any]:
    rng = random.Random(seed)
    log: List[str] = []

    def spawn(build: List[int], seat: int) -> List[Dict[str, Any]]:
        roles = [ROSTER[i]["role"] for i in build]
        names = {ROSTER[i]["name"] for i in build}
        tank_hp = 18.0 if roles.count("tank") >= 2 else 0.0
        sup_heal = 10.0 if "support" in roles else 0.0
        has_combo = ("Shadow Blade" in names) and ("Chrono Weaver" in names)
        units = []
        for idx in build:
            h = ROSTER[idx]
            atk = float(h["atk"])
            if has_combo and h["role"] in ("assassin", "chrono"):
                atk *= chrono_mult
            units.append({
                "name": h["name"],
                "role": h["role"],
                "hp": float(h["hp"]) + tank_hp,
                "max_hp": float(h["hp"]) + tank_hp,
                "atk": atk,
                "speed": float(h["speed"]),
                "armor": float(h["armor"]),
                "heal": sup_heal,
                "seat": seat,
            })
        return units

    teams = [spawn(build_p0, 0), spawn(build_p1, 1)]
    if record_replay:
        log.append("P0 Squad: " + ", ".join(ROSTER[i]["name"] for i in build_p0))
        log.append("P1 Squad: " + ", ".join(ROSTER[i]["name"] for i in build_p1))

    for rnd in range(1, 19):
        alive_all = [u for t in teams for u in t if u["hp"] > 0.0]
        alive_all.sort(key=lambda u: u["speed"] + rng.uniform(-0.08, 0.08), reverse=True)
        for u in alive_all:
            if u["hp"] <= 0.0:
                continue
            es = 1 - u["seat"]
            enemies = [e for e in teams[es] if e["hp"] > 0.0]
            if not enemies:
                break
            if u["role"] == "assassin":
                tgt = min(enemies, key=lambda e: e["hp"])
            else:
                tanks = [e for e in enemies if e["role"] == "tank"]
                tgt = rng.choice(tanks) if tanks else rng.choice(enemies)
            dmg = max(4.0, u["atk"] * rng.uniform(0.90, 1.10) - tgt["armor"] * 0.45)
            tgt["hp"] -= dmg
            if record_replay and len(log) < 55:
                log.append(
                    f"R{rnd} P{u['seat']}:{u['name']} -> P{es}:{tgt['name']} "
                    f"(-{dmg:.1f} dmg, rem={max(0.0, tgt['hp']):.1f})"
                )
            if u["heal"] > 0.0 and u["role"] == "support":
                allies = [a for a in teams[u["seat"]] if a["hp"] > 0.0]
                if allies:
                    w = min(allies, key=lambda a: a["hp"] / a["max_hp"])
                    w["hp"] = min(w["max_hp"], w["hp"] + u["heal"])

        a0 = any(u["hp"] > 0.0 for u in teams[0])
        a1 = any(u["hp"] > 0.0 for u in teams[1])
        if a0 and not a1:
            if record_replay:
                log.append(f"RESULT: P0 wins in {rnd} rounds")
            return {"winner": 0, "turns": rnd, "fast_otk": rnd <= 3, "infinite_loop": False, "replay_log": log}
        if a1 and not a0:
            if record_replay:
                log.append(f"RESULT: P1 wins in {rnd} rounds")
            return {"winner": 1, "turns": rnd, "fast_otk": rnd <= 3, "infinite_loop": False, "replay_log": log}
        if not a0 and not a1:
            return {"winner": -1, "turns": rnd, "fast_otk": False, "infinite_loop": False, "replay_log": log}

    hp0 = sum(max(0.0, u["hp"]) for u in teams[0])
    hp1 = sum(max(0.0, u["hp"]) for u in teams[1])
    winner = 0 if hp0 > hp1 else (1 if hp1 > hp0 else -1)
    return {"winner": winner, "turns": 18, "fast_otk": False, "infinite_loop": False, "replay_log": log}


def resolve_request_seed(req: Dict[str, Any]) -> int:
    """Exact `seed_str` wins over potentially lossy JSON number `seed` (v6.2.0)."""
    raw_str = req.get("seed_str")
    if raw_str is not None:
        if not isinstance(raw_str, str):
            raise ValueError(f"seed_str must be a decimal integer string, got {raw_str!r}")
        s = raw_str.strip()
        body = s[1:] if s.startswith("-") else s
        if not body.isdigit():
            raise ValueError(f"seed_str must be a decimal integer string, got {raw_str!r}")
        return int(s)
    return int(req["seed"])


def serve_stdio(label: str, chrono_mult: float) -> int:
    catalog = [
        {
            "id": h["id"],
            "name": h["name"],
            "cost": h["cost"],
            "role": h["role"],
            "axes": [float(h["cost"]), 1.0 if h["role"] in ("dps", "assassin") else 0.0],
        }
        for h in ROSTER
    ]
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        req = json.loads(line)
        op = req.get("op")
        if op == "info":
            resp = {
                "protocol_version": "verideck.sim.v1",
                "capabilities": ["simulate_batch"],
                "name": label,
                "build_size": 4,
                "allow_duplicates": False,
                "max_copies": 1,
                "catalog": catalog,
            }
        elif op == "simulate":
            resp = simulate_combat(
                build_p0=req["build_p0"],
                build_p1=req["build_p1"],
                seed=resolve_request_seed(req),
                chrono_mult=chrono_mult,
                record_replay=bool(req.get("record_replay", False)),
            )
        elif op == "simulate_batch":
            if not isinstance(req.get("matches"), list):
                resp = {"error": "simulate_batch requires a list 'matches'"}
            else:
                try:
                    resp = {
                        "results": [
                            simulate_combat(
                                build_p0=m["build_p0"],
                                build_p1=m["build_p1"],
                                seed=resolve_request_seed(m),
                                chrono_mult=chrono_mult,
                                record_replay=bool(m.get("record_replay", False)),
                            )
                            for m in req["matches"]
                        ]
                    }
                except Exception as exc:
                    resp = {"error": f"simulate_batch failed: {type(exc).__name__}: {exc}"}
        elif op == "quit":
            break
        else:
            resp = {"error": f"Unknown op: {op}"}
        sys.stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


def run_self_test(seed: int, out_json: str | None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(repo_root / "python"))
    from external_sim_bridge import (  # noqa: E402
        BridgeConfig,
        SubprocessSimAdapter,
        run_external_patch_gate,
        save_gate_report,
    )

    cfg = BridgeConfig(
        pop_size=18,
        generations=6,
        eval_pairs_per_ind=3,
        top_meta_k=5,
        matrix_pairs_per_matchup=6,
        psro_rounds=2,
        red_pop_size=18,
        red_generations=6,
        red_top_k_verify=3,
        stage2a_val_pairs=6,
        holdout_pairs=16,
        seed=seed,
    )

    script = str(Path(__file__).resolve())
    base_cmd = [sys.executable, script, "--serve", "--label", "StdioCombat_v1.0", "--chrono-mult", "1.05"]
    clean_cmd = [sys.executable, script, "--serve", "--label", "StdioCombat_v1.0_noop", "--chrono-mult", "1.05"]
    bug_cmd = [sys.executable, script, "--serve", "--label", "StdioCombat_v1.1_bug", "--chrono-mult", "2.40"]

    with SubprocessSimAdapter(base_cmd) as base_sim, SubprocessSimAdapter(clean_cmd) as clean_sim:
        r_clean = run_external_patch_gate(base_sim, clean_sim, cfg=cfg, patch_label="stdio_noop_patch")
    print(
        f"[1/2 Stdio Clean No-Op] gate_passed={r_clean['gate_passed']} | "
        f"loss_delta={r_clean['loss_delta']:+.4f} | "
        f"exploit={r_clean['patched']['exploitability']*100:.1f}% | "
        f"elapsed={r_clean['elapsed_s']:.2f}s"
    )
    if not r_clean["gate_passed"]:
        print("[FAIL] Clean stdio no-op patch unexpectedly failed!")
        return 1

    with SubprocessSimAdapter(base_cmd) as base_sim, SubprocessSimAdapter(bug_cmd) as bug_sim:
        r_bug = run_external_patch_gate(base_sim, bug_sim, cfg=cfg, patch_label="stdio_chrono_bug")
    cv = r_bug["cross_version"]
    wit = r_bug["patched"]["witness"]
    print(
        f"[2/2 Stdio Planted Bug] gate_passed={r_bug['gate_passed']} | "
        f"loss_delta={r_bug['loss_delta']:+.4f} | "
        f"cross_ver={cv['br_wr']*100:.1f}% vs {cv['base_wr']*100:.1f}% base "
        f"(+{cv['causal_delta']*100:.1f}%, z={cv['diff_z']:.2f}) | "
        f"elapsed={r_bug['elapsed_s']:.2f}s"
    )
    print(f"    Reasons={r_bug['gate_reasons']}")
    print(f"    Witness Squad={wit['br_deck']} | seed={wit['seed_str']} | turns={wit['turns']} | events={len(wit['replay_log'])}")
    if r_bug["gate_passed"]:
        print("[FAIL] Planted stdio synergy bug escaped the gate!")
        return 1

    if out_json:
        save_gate_report(r_bug, out_json)
        print(f"[Output] Saved stdio bridge gate report to {out_json}")
    print("[PASS] SubprocessSimAdapter JSON-Stdio end-to-end self-test succeeded.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.7.1 JSON-Stdio External Combat Server & Self-Test")
    ap.add_argument("--serve", action="store_true", help="Run as persistent JSON-Lines stdin/stdout combat server")
    ap.add_argument("--self-test", action="store_true", help="Run end-to-end SubprocessSimAdapter gate test")
    ap.add_argument("--label", default="StdioCombat_v1.0")
    ap.add_argument("--chrono-mult", type=float, default=1.05)
    ap.add_argument("--seed", type=int, default=33001)
    ap.add_argument("--out-json", default=None)
    args = ap.parse_args()
    if args.serve:
        return serve_stdio(args.label, args.chrono_mult)
    return run_self_test(args.seed, args.out_json)


if __name__ == "__main__":
    sys.exit(main())
