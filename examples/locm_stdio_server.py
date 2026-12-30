#!/usr/bin/env python3
"""
VeriDeck v3.7.1 Real-Genre External Case Study: Two-Lane LoCM-1.2 Headless Combat Server.

Implements a deterministic, two-lane tactical card battler inspired by Legends of
Code and Magic (LoCM 1.2 — IEEE CoG / CodinGame Strategy Card Game AI benchmark):
  - 2 independent lanes (Left=0, Right=1), max 3 creatures/lane/player
  - All 6 LoCM keywords: Breakthrough (B), Charge (C), Drain (D), Guard (G, lane-local),
    Lethal (L), Ward (W)
  - 4 card types: Creature, Green Item (ally buff/keywords), Red Item (enemy debuff/strip),
    Blue Item (direct damage/heal)
  - 30 HP, 1..12 Mana ramp, 10-card constructed deck (up to 2 copies/card) from a 24-card pool

Plugs directly into VeriDeck's `SubprocessSimAdapter` JSON-Lines stdin/stdout protocol
with ZERO changes to VeriDeck's C++ or Python core.

Usage:
  1) Run as persistent JSON-Lines stdin/stdout combat server:
       python examples/locm_stdio_server.py --serve [--variant baseline|clean_patch|broken_item]

  2) Run end-to-end case study (Clean Minor Patch PASS + Broken Green-Item Synergy FAIL):
       python examples/locm_stdio_server.py --self-test [--out-json build/locm_case_study.json]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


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
    return int(req.get("seed", 1))


@dataclass(frozen=True)
class LoCMCard:
    cid: int
    name: str
    ctype: str  # "creature", "green", "red", "blue"
    cost: int
    atk: int
    hp: int
    keywords: str  # subset of "BCDGLW"
    my_hp: int = 0
    opp_hp: int = 0
    draw: int = 0
    role: str = "midrange"


# 24-card balanced LoCM-1.2-style competitive pool spanning Aggro, Guard/Ward, Lethal, Drain, Items
BASE_POOL: List[LoCMCard] = [
    LoCMCard(0,  "Swift Scout",       "creature", 1, 2, 1, "C",  role="aggro"),
    LoCMCard(1,  "Shield Bearer",     "creature", 1, 1, 3, "G",  role="guard"),
    LoCMCard(2,  "Venom Fang",        "creature", 2, 1, 2, "L",  role="lethal"),
    LoCMCard(3,  "Aegis Squire",      "creature", 2, 2, 2, "W",  role="ward"),
    LoCMCard(4,  "Blood Hound",       "creature", 2, 2, 2, "D",  role="drain"),
    LoCMCard(5,  "Charging Lancer",   "creature", 3, 4, 2, "C",  role="aggro"),
    LoCMCard(6,  "Iron Sentinel",     "creature", 3, 2, 5, "G",  role="guard"),
    LoCMCard(7,  "Runic Paladin",     "creature", 3, 3, 3, "W",  role="ward"),
    LoCMCard(8,  "Night Assassin",    "creature", 3, 2, 2, "CL", role="lethal"),
    LoCMCard(9,  "Crimson Bat",       "creature", 3, 3, 3, "D",  role="drain"),
    LoCMCard(10, "Siege Ram",         "creature", 4, 5, 4, "B",  role="aggro"),
    LoCMCard(11, "Bastion Warden",    "creature", 4, 3, 6, "G",  role="guard"),
    LoCMCard(12, "Valkyrie Guard",    "creature", 4, 3, 4, "GW", role="ward"),
    LoCMCard(13, "Soul Leech",        "creature", 4, 4, 4, "D",  role="drain"),
    LoCMCard(14, "Dread Knight",      "creature", 5, 6, 4, "BC", role="aggro"),
    LoCMCard(15, "Obsidian Titan",    "creature", 6, 5, 7, "BG", role="guard"),
    LoCMCard(16, "Dawn Champion",     "creature", 5, 4, 5, "DW", role="drain"),
    LoCMCard(17, "Arcane Scribe",     "creature", 2, 2, 2, "",   draw=1, role="midrange"),
    LoCMCard(18, "Battle Elixir",     "green",    2, 2, 2, "",   role="item"),
    LoCMCard(19, "Vampiric Steel",    "green",    4, 2, 2, "DW", role="item"),
    LoCMCard(20, "Frost Shackles",    "red",      2, -2, -2, "G", role="removal"),
    LoCMCard(21, "Purge Bolt",        "red",      3, 0, -4, "W", role="removal"),
    LoCMCard(22, "Arcane Flare",      "blue",     2, 0, -2, "",  opp_hp=-2, role="burn"),
    LoCMCard(23, "Solar Mend",        "blue",     3, 0, -2, "",  my_hp=4, draw=1, role="midrange"),
]


def build_variant_pool(variant: str) -> List[LoCMCard]:
    pool = list(BASE_POOL)
    if variant == "clean_patch":
        # Safe minor buff: Iron Sentinel 3-cost 2/5 Guard -> 2/6 Guard
        pool[6] = LoCMCard(6, "Iron Sentinel", "creature", 3, 2, 6, "G", role="guard")
    elif variant == "broken_item":
        # Classic LoCM item snowball regression: Vampiric Steel cost 4->1, +4/+3 + Charge+Drain+Ward+Breakthrough
        pool[19] = LoCMCard(19, "Vampiric Steel", "green", 1, 4, 3, "BCDW", my_hp=3, draw=1, role="item")
    elif variant == "broken_guard":
        # Unkillable 2-cost Drain+Guard+Lethal+Ward wall: Valkyrie Guard cost 4->2, 4/8 DGLW, heal 2
        pool[12] = LoCMCard(12, "Valkyrie Guard", "creature", 2, 4, 8, "DGLW", my_hp=2, role="guard")
    elif variant == "broken_burn":
        # 1-cost face-burn engine: Arcane Flare cost 2->1, -4 hp, -6 opp_hp, draw 1
        pool[22] = LoCMCard(22, "Arcane Flare", "blue", 1, 0, -4, "", opp_hp=-6, draw=1, role="burn")
    return pool


@dataclass
class BoardCreature:
    name: str
    atk: int
    hp: int
    keywords: set[str]
    can_attack: bool


def _resolve_combat(att: BoardCreature, dfd: BoardCreature) -> Tuple[int, int]:
    """Resolves LoCM creature-vs-creature combat. Returns (attacker_heal, breakthrough_dmg)."""
    heal = 0
    trample = 0

    # Attacker strikes Defender
    if att.atk > 0:
        if "W" in dfd.keywords:
            dfd.keywords.discard("W")
        else:
            excess = max(0, att.atk - dfd.hp)
            if "L" in att.keywords:
                dfd.hp = 0
            else:
                dfd.hp -= att.atk
            if "D" in att.keywords:
                heal += att.atk
            if "B" in att.keywords and excess > 0:
                trample += excess

    # Defender counter-strikes Attacker
    if dfd.atk > 0:
        if "W" in att.keywords:
            att.keywords.discard("W")
        else:
            if "L" in dfd.keywords:
                att.hp = 0
            else:
                att.hp -= dfd.atk
    return heal, trample


def simulate_locm_match(
    pool: List[LoCMCard],
    deck_p0: List[int],
    deck_p1: List[int],
    seed: int,
    record_replay: bool = False,
) -> Dict[str, Any]:
    rng = random.Random(seed)
    log: List[str] = []

    decks = [list(deck_p0) * 2, list(deck_p1) * 2]  # 20-card decks (2x of 10-slot build)
    rng.shuffle(decks[0])
    rng.shuffle(decks[1])

    hands: List[List[int]] = [[], []]
    for _ in range(4):
        if decks[0]:
            hands[0].append(decks[0].pop())
    for _ in range(5):
        if decks[1]:
            hands[1].append(decks[1].pop())

    hp = [30, 30]
    lanes: List[List[List[BoardCreature]]] = [[[], []], [[], []]]  # lanes[player][lane_idx]

    if record_replay:
        log.append("P0 Build: " + ", ".join(pool[i].name for i in deck_p0))
        log.append("P1 Build: " + ", ".join(pool[i].name for i in deck_p1))

    winner = -1
    turns_played = 0

    for turn in range(1, 25):
        turns_played = turn
        for p in (0, 1):
            opp = 1 - p
            mana = min(12, turn)
            # Draw 1 card
            if decks[p] and len(hands[p]) < 8:
                hands[p].append(decks[p].pop())
            elif not decks[p]:
                hp[p] -= 2  # fatigue

            if hp[p] <= 0:
                winner = opp
                break

            for ln in (0, 1):
                for cr in lanes[p][ln]:
                    cr.can_attack = True

            # Greedy tactical play phase: sort playable cards by impact-per-mana
            played_any = True
            guard_limit = 0
            while played_any and guard_limit < 10:
                guard_limit += 1
                played_any = False
                best_idx = -1
                best_score = -1e9
                best_plan: Tuple[str, int, int] = ("", 0, -1)

                for hi, cid in enumerate(hands[p]):
                    c = pool[cid]
                    if c.cost > mana:
                        continue
                    if c.ctype == "creature":
                        # Pick lane with space; prefer blocking enemy threats or pushing open lane
                        for ln in (0, 1):
                            if len(lanes[p][ln]) >= 3:
                                continue
                            enemy_threat = sum(e.atk for e in lanes[opp][ln])
                            my_power = sum(a.atk for a in lanes[p][ln])
                            kw_val = (
                                (2.2 if "G" in c.keywords else 0.0)
                                + (2.0 if "W" in c.keywords else 0.0)
                                + (2.2 if "L" in c.keywords else 0.0)
                                + (1.8 if "D" in c.keywords else 0.0)
                                + (1.5 if "C" in c.keywords else 0.0)
                                + (1.0 if "B" in c.keywords else 0.0)
                            )
                            lane_bonus = (enemy_threat * 0.45 if "G" in c.keywords else (2.0 if enemy_threat == 0 else 0.5)) - my_power * 0.1
                            score = c.atk * 1.15 + c.hp * 0.85 + kw_val + c.draw * 2.0 + lane_bonus + c.cost * 0.3
                            if score > best_score:
                                best_score = score
                                best_idx = hi
                                best_plan = ("creature", ln, -1)
                    elif c.ctype == "green":
                        for ln in (0, 1):
                            for ti, ally in enumerate(lanes[p][ln]):
                                can_act_bonus = 2.5 if (ally.can_attack or "C" in c.keywords) else 0.5
                                score = (c.atk * 1.4 + c.hp * 0.9 + len(c.keywords) * 2.2 + c.my_hp * 0.5 + c.draw * 2.0) + can_act_bonus + ally.atk * 0.3
                                if score > best_score:
                                    best_score = score
                                    best_idx = hi
                                    best_plan = ("green", ln, ti)
                    elif c.ctype == "red":
                        for ln in (0, 1):
                            for ti, enemy in enumerate(lanes[opp][ln]):
                                kill_bonus = 5.0 if (enemy.hp + c.hp <= 0) else 0.0
                                strip_bonus = 2.5 if (set(c.keywords) & enemy.keywords) else 0.0
                                score = enemy.atk * 1.1 + kill_bonus + strip_bonus - c.cost * 0.4
                                if score > best_score:
                                    best_score = score
                                    best_idx = hi
                                    best_plan = ("red", ln, ti)
                    elif c.ctype == "blue":
                        # Target highest-value killable enemy or face
                        base_val = abs(c.opp_hp) * 1.1 + c.my_hp * 0.7 + c.draw * 2.2
                        if base_val > best_score:
                            best_score = base_val
                            best_idx = hi
                            best_plan = ("blue", -1, -1)
                        if c.hp < 0:
                            for ln in (0, 1):
                                for ti, enemy in enumerate(lanes[opp][ln]):
                                    if "W" not in enemy.keywords and enemy.hp + c.hp <= 0:
                                        score = base_val + enemy.atk * 1.3 + 3.0
                                        if score > best_score:
                                            best_score = score
                                            best_idx = hi
                                            best_plan = ("blue", ln, ti)

                if best_idx < 0:
                    break

                cid = hands[p].pop(best_idx)
                c = pool[cid]
                mana -= c.cost
                played_any = True
                hp[p] = min(35, hp[p] + c.my_hp)
                hp[opp] += c.opp_hp
                for _ in range(c.draw):
                    if decks[p] and len(hands[p]) < 8:
                        hands[p].append(decks[p].pop())

                kind, ln, ti = best_plan
                if kind == "creature":
                    cr = BoardCreature(
                        name=c.name,
                        atk=c.atk,
                        hp=c.hp,
                        keywords=set(c.keywords),
                        can_attack=("C" in c.keywords),
                    )
                    lanes[p][ln].append(cr)
                    if record_replay:
                        log.append(f"T{turn} P{p} summon {c.name} ({c.atk}/{c.hp} {c.keywords or '-'}) -> Lane {ln}")
                elif kind == "green":
                    ally = lanes[p][ln][ti]
                    ally.atk += c.atk
                    ally.hp += c.hp
                    ally.keywords |= set(c.keywords)
                    if "C" in c.keywords:
                        ally.can_attack = True
                    if record_replay:
                        log.append(f"T{turn} P{p} buff {ally.name} with {c.name} -> ({ally.atk}/{ally.hp} {''.join(sorted(ally.keywords))}) in Lane {ln}")
                elif kind == "red":
                    enemy = lanes[opp][ln][ti]
                    enemy.atk = max(0, enemy.atk + c.atk)
                    enemy.keywords -= set(c.keywords)
                    enemy.hp += c.hp
                    if record_replay:
                        log.append(f"T{turn} P{p} debuff {enemy.name} with {c.name} in Lane {ln}")
                    if enemy.hp <= 0:
                        lanes[opp][ln].pop(ti)
                elif kind == "blue":
                    if ln >= 0 and ti >= 0 and ti < len(lanes[opp][ln]):
                        enemy = lanes[opp][ln][ti]
                        if "W" in enemy.keywords and c.hp < 0:
                            enemy.keywords.discard("W")
                        else:
                            enemy.hp += c.hp
                        if record_replay:
                            log.append(f"T{turn} P{p} cast {c.name} on {enemy.name} (Lane {ln})")
                        if enemy.hp <= 0:
                            lanes[opp][ln].pop(ti)
                    else:
                        # Face-targeted Blue Item: apply negative c.hp directly to opponent face
                        if c.hp < 0:
                            hp[opp] += c.hp
                        if record_replay:
                            log.append(f"T{turn} P{p} cast {c.name} -> Face (P{p} HP={hp[p]}, P{opp} HP={hp[opp]})")

                if hp[opp] <= 0:
                    winner = p
                    break
            if winner != -1:
                break

            # Combat phase: resolve each lane independently with lane-local Guard enforcement
            for ln in (0, 1):
                attackers = [cr for cr in lanes[p][ln] if cr.can_attack and cr.atk > 0]
                for att in attackers:
                    if att.hp <= 0:
                        continue
                    att.can_attack = False
                    guards = [e for e in lanes[opp][ln] if e.hp > 0 and "G" in e.keywords]
                    if guards:
                        # Attack guard we can kill or highest-attack guard
                        target = max(guards, key=lambda e: (1 if ("L" in att.keywords or att.atk >= e.hp) else 0, e.atk))
                        heal, trample = _resolve_combat(att, target)
                        hp[p] = min(35, hp[p] + heal)
                        hp[opp] -= trample
                        if record_replay:
                            log.append(f"T{turn} P{p} Lane {ln}: {att.name} attacks Guard {target.name} (P{opp} HP={hp[opp]})")
                    else:
                        # Trade into lethal/high-threat enemy if favorable, else hit face
                        enemies = [e for e in lanes[opp][ln] if e.hp > 0]
                        favorable = [
                            e for e in enemies
                            if ("W" not in e.keywords and (att.atk >= e.hp or "L" in att.keywords))
                            and (e.atk >= 4 or "D" in e.keywords or "L" in e.keywords)
                            and (hp[opp] > att.atk)
                        ]
                        target = max(favorable, key=lambda e: e.atk) if favorable else None
                        if target is not None and ("W" in att.keywords or att.hp > target.atk):
                            heal, trample = _resolve_combat(att, target)
                            hp[p] = min(35, hp[p] + heal)
                            hp[opp] -= trample
                            if record_replay:
                                log.append(f"T{turn} P{p} Lane {ln}: {att.name} trades into {target.name}")
                        else:
                            hp[opp] -= att.atk
                            if "D" in att.keywords:
                                hp[p] = min(35, hp[p] + att.atk)
                            if record_replay:
                                log.append(f"T{turn} P{p} Lane {ln}: {att.name} hits P{opp} for {att.atk} (HP={hp[opp]})")

                    lanes[p][ln] = [c_ for c_ in lanes[p][ln] if c_.hp > 0]
                    lanes[opp][ln] = [c_ for c_ in lanes[opp][ln] if c_.hp > 0]
                    if hp[opp] <= 0:
                        winner = p
                        break
                if winner != -1:
                    break
            if winner != -1:
                break
        if winner != -1:
            break

    if winner == -1:
        winner = 0 if hp[0] > hp[1] else (1 if hp[1] > hp[0] else -1)

    if record_replay:
        w_str = f"P{winner}" if winner in (0, 1) else "Draw"
        log.append(f"Result: {w_str} wins on Turn {turns_played} (P0 HP={hp[0]}, P1 HP={hp[1]})")

    return {
        "winner": winner,
        "turns": turns_played,
        "fast_otk": turns_played <= 5,
        "infinite_loop": False,
        "replay_log": log if record_replay else [],
    }


def serve_stdio(variant: str) -> int:
    pool = build_variant_pool(variant)
    catalog = [
        {
            "id": c.cid,
            "name": c.name,
            "cost": c.cost,
            "role": c.role,
            "axes": [
                float(c.cost),
                1.0 if c.role in ("aggro", "burn", "item") else (0.5 if c.role in ("drain", "lethal") else 0.0),
            ],
        }
        for c in pool
    ]
    info_payload = {
        "protocol_version": "verideck.sim.v1",
        "capabilities": ["simulate_batch"],
        "name": f"LoCM_TwoLane_{variant}",
        "build_size": 10,
        "allow_duplicates": True,
        "max_copies": 2,
        "catalog": catalog,
    }

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            op = req.get("op")
            if op == "info":
                reply: Dict[str, Any] = info_payload
            elif op == "simulate":
                reply = simulate_locm_match(
                    pool=pool,
                    deck_p0=[int(x) for x in req["build_p0"]],
                    deck_p1=[int(x) for x in req["build_p1"]],
                    seed=resolve_request_seed(req),
                    record_replay=bool(req.get("record_replay", False)),
                )
            elif op == "simulate_batch":
                matches = req.get("matches")
                if not isinstance(matches, list):
                    raise ValueError("simulate_batch requires a list 'matches'")
                reply = {
                    "results": [
                        simulate_locm_match(
                            pool=pool,
                            deck_p0=[int(x) for x in m["build_p0"]],
                            deck_p1=[int(x) for x in m["build_p1"]],
                            seed=resolve_request_seed(m),
                            record_replay=bool(m.get("record_replay", False)),
                        )
                        for m in matches
                    ]
                }
            elif op == "quit":
                sys.stdout.write('{"ok":true}\n')
                sys.stdout.flush()
                return 0
            else:
                reply = {"error": f"unknown op: {op!r}"}
        except Exception as exc:
            reply = {"error": f"{type(exc).__name__}: {exc}"}
        sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


def run_self_test(out_json: str | None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(repo_root / "python"))
    from external_sim_bridge import (  # noqa: E402
        BridgeConfig,
        GateThresholds,
        SubprocessSimAdapter,
        run_external_patch_gate,
        save_gate_report,
    )

    script = str(Path(__file__).resolve())
    cfg = BridgeConfig(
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
        seed=34001,
    )
    th = GateThresholds()

    print("=== VeriDeck v3.7.1 Real-Genre Case Study: Two-Lane LoCM-1.2 via JSON-Stdio ===")

    with SubprocessSimAdapter([sys.executable, script, "--serve", "--variant", "baseline"]) as base_sim, \
         SubprocessSimAdapter([sys.executable, script, "--serve", "--variant", "clean_patch"]) as clean_sim:
        rep_clean = run_external_patch_gate(base_sim, clean_sim, cfg, th, patch_label="locm_clean_guard_hp_5to6")
        cv_c = rep_clean["cross_version"]
        print(
            f"[Control: Clean Guard +1 HP] Gate={'PASS' if rep_clean['gate_passed'] else 'FAIL'} | "
            f"CrossVer={cv_c['br_wr']*100:.1f}% vs {cv_c['base_wr']*100:.1f}% base "
            f"({cv_c['causal_delta']*100:+.1f}%, z={cv_c['diff_z']:.2f}) | {rep_clean['elapsed_s']:.2f}s"
        )
        assert rep_clean["gate_passed"], f"Clean LoCM patch unexpectedly failed: {rep_clean['gate_reasons']}"

    with SubprocessSimAdapter([sys.executable, script, "--serve", "--variant", "baseline"]) as base_sim, \
         SubprocessSimAdapter([sys.executable, script, "--serve", "--variant", "broken_item"]) as broken_sim:
        rep_broken = run_external_patch_gate(base_sim, broken_sim, cfg, th, patch_label="locm_broken_vampiric_steel_1cost")
        cv_b = rep_broken["cross_version"]
        print(
            f"[Planted: Broken Vampiric Steel 1-Cost] Gate={'PASS' if rep_broken['gate_passed'] else 'FAIL'} | "
            f"CrossVer={cv_b['br_wr']*100:.1f}% vs {cv_b['base_wr']*100:.1f}% base "
            f"({cv_b['causal_delta']*100:+.1f}%, z={cv_b['diff_z']:.2f}) | "
            f"Witness lines={len(rep_broken['patched']['witness']['replay_log'])} | {rep_broken['elapsed_s']:.2f}s"
        )
        for reason in rep_broken["gate_reasons"]:
            print(f"  - {reason}")
        assert not rep_broken["gate_passed"], "Broken LoCM Vampiric Steel patch was NOT caught!"
        if out_json:
            save_gate_report(rep_broken, out_json)
            print(f"Case-study gate JSON saved to: {Path(out_json).resolve()}")

    print("[PASS] Two-Lane LoCM-1.2 JSON-Stdio case study verified end-to-end.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.7.1 Two-Lane LoCM-1.2 External Combat Server & Case Study")
    ap.add_argument("--serve", action="store_true", help="Run as persistent JSON-Lines stdin/stdout server")
    ap.add_argument("--variant", choices=["baseline", "clean_patch", "broken_item", "broken_guard", "broken_burn"], default="baseline")
    ap.add_argument("--self-test", action="store_true", help="Run end-to-end Clean PASS + Broken FAIL case study")
    ap.add_argument("--out-json", default=None, help="Optional output path for broken-patch gate JSON")
    args = ap.parse_args()

    if args.serve:
        return serve_stdio(args.variant)
    if args.self_test:
        return run_self_test(args.out_json)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
