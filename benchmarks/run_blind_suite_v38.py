#!/usr/bin/env python3
"""
VeriDeck v3.8.0 Multi-Genre 30-Scenario Independent Blind Generalization Suite
& 5-Tier Search-Budget Sensitivity Benchmark (`tiny` -> `fast_ci` -> `standard` -> `thorough` -> `research` + `adaptive`).

Directly validates all v3.8 acceptance criteria across 3 mechanically independent,
unseen game categories with ZERO threshold tuning (unmodified default `GateThresholds()`):

  1. TaxLedger  (Economy / Upkeep Taxation & Compound-Interest Battler; 15 units, 5-deck = 3,003 builds)
  2. HexDraft   (Turn-Based Asymmetric Tactical Squad Skirmisher; 16 heroes, 4-squad = 1,820 builds)
  3. BidCraft   (Simultaneous Sealed-Bid Trick-Taking Auction Card Game; 18 cards, 5-hand = 8,568 builds)

Strict Blindness Protocol:
  An independent scenario generator creates 30 blind cases (10 per genre: 2 benign controls
  + 8 distinct imbalance mechanisms) keyed only by opaque IDs `BLIND_01..BLIND_30`. The
  evaluator receives ONLY `(base_pool, pat_pool, budget_tier, seed, opaque_id)` — never
  scenario labels, bug classes, or expected verdicts.

Usage:
  python benchmarks/run_blind_suite_v38.py --workers 4
  python benchmarks/run_blind_suite_v38.py --smoke --workers 2 --out build/ci_blind_v38.md
  python benchmarks/run_blind_suite_v38.py --serve --genre hexdraft --variant baseline
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_DIR = REPO_ROOT / "python"
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))

import external_sim_bridge as esb  # noqa: E402

SUITE_VERSION = "3.8.0"


# ==============================================================================
# GENRE 1: TaxLedger — Economy / Escalating Upkeep Tax & Compound-Interest Battler
# ==============================================================================
TAX_CATALOG: List[Dict[str, Any]] = [
    # Guild (0..4)
    {"id": 0, "name": "Charter Mason", "faction": "Guild", "income": 3.7, "upkeep": 1.3, "raid": 3.1, "shield": 3.4, "interest": 0.015},
    {"id": 1, "name": "Toll Gatekeeper", "faction": "Guild", "income": 3.6, "upkeep": 1.2, "raid": 3.0, "shield": 3.5, "interest": 0.015},
    {"id": 2, "name": "Apprentice Weaver", "faction": "Guild", "income": 3.8, "upkeep": 1.4, "raid": 3.2, "shield": 3.3, "interest": 0.015},
    {"id": 3, "name": "Granary Steward", "faction": "Guild", "income": 3.7, "upkeep": 1.3, "raid": 3.0, "shield": 3.5, "interest": 0.020},
    {"id": 4, "name": "Civic Bailiff", "faction": "Guild", "income": 3.7, "upkeep": 1.3, "raid": 3.3, "shield": 3.2, "interest": 0.010},
    # Syndicate (5..9)
    {"id": 5, "name": "Smuggler Broker", "faction": "Syndicate", "income": 3.7, "upkeep": 1.3, "raid": 3.4, "shield": 3.1, "interest": 0.012},
    {"id": 6, "name": "Ledger Forger", "faction": "Syndicate", "income": 3.7, "upkeep": 1.3, "raid": 3.3, "shield": 3.2, "interest": 0.014},
    {"id": 7, "name": "Tariff Corsair", "faction": "Syndicate", "income": 3.6, "upkeep": 1.2, "raid": 3.5, "shield": 3.0, "interest": 0.010},
    {"id": 8, "name": "Blackmail Envoy", "faction": "Syndicate", "income": 3.8, "upkeep": 1.4, "raid": 3.3, "shield": 3.2, "interest": 0.014},
    {"id": 9, "name": "Night Siphon", "faction": "Syndicate", "income": 3.7, "upkeep": 1.3, "raid": 3.4, "shield": 3.1, "interest": 0.012},
    # Treasury (10..14)
    {"id": 10, "name": "Offshore Vault", "faction": "Treasury", "income": 3.6, "upkeep": 1.3, "raid": 3.1, "shield": 3.3, "interest": 0.024},
    {"id": 11, "name": "Compound Mint", "faction": "Treasury", "income": 3.6, "upkeep": 1.3, "raid": 3.1, "shield": 3.3, "interest": 0.026},
    {"id": 12, "name": "Sovereign Bond", "faction": "Treasury", "income": 3.6, "upkeep": 1.3, "raid": 3.1, "shield": 3.3, "interest": 0.026},
    {"id": 13, "name": "Bullion Factor", "faction": "Treasury", "income": 3.7, "upkeep": 1.3, "raid": 3.2, "shield": 3.2, "interest": 0.020},
    {"id": 14, "name": "Audit Chancellor", "faction": "Treasury", "income": 3.7, "upkeep": 1.3, "raid": 3.2, "shield": 3.2, "interest": 0.022},
]


def simulate_taxledger(
    b0: Sequence[int], b1: Sequence[int], seed: int, variant: str, record_replay: bool = False
) -> Dict[str, Any]:
    rng = random.Random(int(seed) ^ 0xA5A5F0F01337C0DE)
    u0 = [TAX_CATALOG[int(i)] for i in b0]
    u1 = [TAX_CATALOG[int(i)] for i in b1]
    hp = [50.0, 51.4]
    gold = [6.0, 6.2]
    replay: List[str] = []

    def _prof(units: List[Dict[str, Any]]) -> Dict[str, Any]:
        names = {u["name"] for u in units}
        inc = sum(u["income"] for u in units)
        upk = sum(u["upkeep"] for u in units)
        raid = sum(u["raid"] for u in units)
        shd = sum(u["shield"] for u in units)
        intr = 0.06 + sum(u["interest"] for u in units)
        factions = [u["faction"] for u in units]
        if variant == "benign_rebalance":
            inc += 0.5
            upk += 0.45
            if "Charter Mason" in names:
                shd += 0.2
                raid -= 0.15
        elif variant == "single_unit_op" and "Tariff Corsair" in names:
            raid += 6.5
            inc += 3.5
        elif variant == "counterfactual_meta_break" and "Charter Mason" in names and "Granary Steward" in names:
            shd += 5.5
            raid += 4.2
        return {
            "inc": inc, "upk": upk, "raid": raid, "shd": shd, "intr": intr,
            "guild": factions.count("Guild"), "syn": factions.count("Syndicate"),
            "tre": factions.count("Treasury"), "names": names,
        }

    p = [_prof(u0), _prof(u1)]

    def _rps(a: Dict[str, Any], d: Dict[str, Any]) -> float:
        if variant == "non_transitive_collapse":
            # Syndicate becomes immune to Guild counter and crushes both Guild & Treasury
            if a["syn"] >= 3:
                return 1.32
            if d["syn"] >= 3:
                return 0.78
        adv = (
            (a["guild"] * d["syn"] - a["syn"] * d["guild"])
            + (a["syn"] * d["tre"] - a["tre"] * d["syn"])
            + (a["tre"] * d["guild"] - a["guild"] * d["tre"])
        )
        return max(0.95, min(1.05, 1.0 + 0.0016 * adv))

    winner = -1
    turns = 0
    for rnd in range(1, 16):
        turns = rnd
        tax_mult = 1.0 + 0.18 * (rnd - 1)
        notes: List[str] = []
        for side in (0, 1):
            opp = 1 - side
            pr, opr = p[side], p[opp]
            eff_intr = pr["intr"]
            if variant == "delayed_lategame_leak" and rnd >= 5 and "Compound Mint" in pr["names"] and "Sovereign Bond" in pr["names"]:
                eff_intr = 0.85
            upkeep_due = pr["upk"] * tax_mult
            if variant == "initiative_seat_skew" and side == 0 and rnd <= 3:
                upkeep_due = 0.0
            bonus_dmg = 0.0
            if variant == "hidden_combo_2piece" and "Blackmail Envoy" in pr["names"] and "Audit Chancellor" in pr["names"]:
                bonus_dmg += 6.2
            if (
                variant == "low_freq_combo_3piece"
                and "Offshore Vault" in pr["names"]
                and "Smuggler Broker" in pr["names"]
                and "Ledger Forger" in pr["names"]
            ):
                bonus_dmg += upkeep_due * 1.55
                upkeep_due = 0.0
            net_gold = gold[side] + pr["inc"] + gold[side] * eff_intr - upkeep_due
            bankrupt_pen = 0.0
            if net_gold < 0.0:
                bankrupt_pen = min(4.0, -net_gold * 0.5)
                net_gold = 0.0
            gold[side] = min(180.0, net_gold)
            spent = gold[side] * (0.45 if pr["tre"] >= 3 and rnd < 5 else 0.50)
            gold[side] -= spent
            noise = rng.uniform(0.62, 1.38)
            raw_atk = (0.34 * pr["raid"] + 0.36 * spent) * _rps(pr, opr) * noise + bonus_dmg
            if variant == "fast_otk_collapse" and rnd <= 3:
                raw_atk *= 2.45
            mit = 0.28 * opr["shd"] + 0.05 * gold[opp]
            dmg = max(1.0, raw_atk - mit) + bankrupt_pen
            hp[opp] -= dmg
            if record_replay:
                notes.append(f"P{side}(g={gold[side]:.1f},d={dmg:.1f})->P{opp}={max(0.0, hp[opp]):.1f}")
            if hp[opp] <= 0.0:
                winner = side
                break
        if record_replay:
            replay.append(f"R{rnd}: " + " | ".join(notes))
        if winner != -1:
            break
    if winner == -1:
        s0, s1 = hp[0] + 0.25 * gold[0], hp[1] + 0.25 * gold[1]
        winner = -1 if abs(s0 - s1) < 1e-6 else (0 if s0 > s1 else 1)
    if record_replay:
        w = "P0" if winner == 0 else ("P1" if winner == 1 else "Draw")
        replay.append(f"RESULT: {w} wins in {turns} rounds")
    return {"winner": winner, "turns": turns, "fast_otk": bool(turns <= 4 and winner in (0, 1)), "infinite_loop": False, "replay_log": replay}


# ==============================================================================
# GENRE 2: HexDraft — Turn-Based Asymmetric Tactical Squad Skirmisher (16 heroes, 4-squad)
# ==============================================================================
HEX_CATALOG: List[Dict[str, Any]] = [
    # Vanguard (0..3): Frontline armor/taunt (soft-counters Skirmisher)
    {"id": 0, "name": "Iron Bulwark", "role": "Vanguard", "hp": 110, "atk": 20, "arm": 7, "spd": 5, "cd": 3},
    {"id": 1, "name": "Aegis Warden", "role": "Vanguard", "hp": 112, "atk": 19, "arm": 8, "spd": 5, "cd": 3},
    {"id": 2, "name": "Shield Sentinel", "role": "Vanguard", "hp": 108, "atk": 21, "arm": 7, "spd": 6, "cd": 3},
    {"id": 3, "name": "Bastion Guard", "role": "Vanguard", "hp": 111, "atk": 20, "arm": 7, "spd": 5, "cd": 3},
    # Skirmisher (4..7): High speed flanking melee (soft-counters Artillery)
    {"id": 4, "name": "Blink Striker", "role": "Skirmisher", "hp": 102, "atk": 21, "arm": 5, "spd": 8, "cd": 3},
    {"id": 5, "name": "Shadow Duelist", "role": "Skirmisher", "hp": 100, "atk": 22, "arm": 5, "spd": 8, "cd": 3},
    {"id": 6, "name": "Viper Flanker", "role": "Skirmisher", "hp": 104, "atk": 20, "arm": 6, "spd": 7, "cd": 3},
    {"id": 7, "name": "Gale Assassin", "role": "Skirmisher", "hp": 101, "atk": 21, "arm": 5, "spd": 8, "cd": 3},
    # Controller (8..11): Stun/armor-shred/regen utility (soft-counters Vanguard)
    {"id": 8, "name": "Frost Weaver", "role": "Controller", "hp": 106, "atk": 20, "arm": 6, "spd": 6, "cd": 3},
    {"id": 9, "name": "Hex Arbiter", "role": "Controller", "hp": 104, "atk": 21, "arm": 6, "spd": 7, "cd": 3},
    {"id": 10, "name": "Pulse Medic", "role": "Controller", "hp": 108, "atk": 19, "arm": 6, "spd": 6, "cd": 3},
    {"id": 11, "name": "Stasis Oracle", "role": "Controller", "hp": 105, "atk": 20, "arm": 6, "spd": 7, "cd": 3},
    # Artillery (12..15): Long-range splash damage (soft-counters Controller)
    {"id": 12, "name": "Siege Mortar", "role": "Artillery", "hp": 100, "atk": 22, "arm": 4, "spd": 6, "cd": 3},
    {"id": 13, "name": "Arc Sniper", "role": "Artillery", "hp": 98, "atk": 23, "arm": 4, "spd": 6, "cd": 3},
    {"id": 14, "name": "Plasma Cannon", "role": "Artillery", "hp": 101, "atk": 21, "arm": 5, "spd": 6, "cd": 3},
    {"id": 15, "name": "Rail Bombard", "role": "Artillery", "hp": 99, "atk": 22, "arm": 4, "spd": 6, "cd": 3},
]
HEX_ROLE_IDX = {"Vanguard": 0, "Skirmisher": 1, "Controller": 2, "Artillery": 3}


def simulate_hexdraft(
    b0: Sequence[int], b1: Sequence[int], seed: int, variant: str, record_replay: bool = False
) -> Dict[str, Any]:
    rng = random.Random(int(seed) ^ 0x71E2C9B4D5012A3F)
    replay: List[str] = []

    def _spawn(build: Sequence[int], side: int) -> Tuple[List[Dict[str, Any]], set[str]]:
        units: List[Dict[str, Any]] = []
        names: set[str] = set()
        for uid in build:
            tpl = HEX_CATALOG[int(uid)]
            names.add(tpl["name"])
            hp = float(tpl["hp"]) + (0.6 if side == 1 else 0.0)  # tiny P1 defensive buffer balances speed ties
            atk = float(tpl["atk"])
            arm = float(tpl["arm"])
            spd = float(tpl["spd"])
            if variant == "benign_rebalance":
                if tpl["name"] == "Iron Bulwark":
                    hp += 3.0
                    atk -= 0.6
                elif tpl["name"] == "Arc Sniper":
                    atk += 0.5
                    hp -= 2.0
            elif variant == "single_unit_op" and tpl["name"] == "Plasma Cannon":
                atk += 16.0
                hp += 30.0
            units.append({
                "side": side, "name": tpl["name"], "role": tpl["role"],
                "hp": hp, "max_hp": hp, "atk": atk, "arm": arm, "spd": spd, "cd": tpl["cd"],
            })
        if variant == "counterfactual_meta_break" and "Shield Sentinel" in names and "Pulse Medic" in names:
            for u in units:
                u["arm"] += 5.5
                u["atk"] += 5.0
        return units, names

    t0, n0 = _spawn(b0, 0)
    t1, n1 = _spawn(b1, 1)
    teams = [t0, t1]
    tnames = [n0, n1]

    # Soft 4-role tactical cycle: Vanguard > Skirmisher > Artillery > Controller > Vanguard
    def _role_mult(r_atk: str, r_def: str) -> float:
        if variant == "non_transitive_collapse":
            if r_atk == "Artillery":
                return 1.34
            if r_def == "Artillery":
                return 0.78
        if (
            (r_atk == "Vanguard" and r_def == "Skirmisher")
            or (r_atk == "Skirmisher" and r_def == "Artillery")
            or (r_atk == "Artillery" and r_def == "Controller")
            or (r_atk == "Controller" and r_def == "Vanguard")
        ):
            return 1.08
        if (
            (r_def == "Vanguard" and r_atk == "Skirmisher")
            or (r_def == "Skirmisher" and r_atk == "Artillery")
            or (r_def == "Artillery" and r_atk == "Controller")
            or (r_def == "Controller" and r_atk == "Vanguard")
        ):
            return 0.93
        return 1.0

    winner = -1
    turns = 0
    for rnd in range(1, 13):
        turns = rnd
        all_alive = [u for u in (teams[0] + teams[1]) if u["hp"] > 0.0]
        # Deterministic speed order with tiny jitter (P0 breaks strict ties unless initiative skew)
        order = sorted(
            all_alive,
            key=lambda u: (u["spd"] + (4.5 if (variant == "initiative_seat_skew" and u["side"] == 0) else 0.0) + rng.uniform(-0.8, 0.8), rng.random()),
            reverse=True,
        )
        rnd_events: List[str] = []
        for actor in order:
            if actor["hp"] <= 0.0:
                continue
            side = actor["side"]
            opp = 1 - side
            foes = [e for e in teams[opp] if e["hp"] > 0.0]
            if not foes:
                winner = side
                break
            # Target frontline Vanguard first if alive, else lowest-HP foe
            vanguards = [e for e in foes if e["role"] == "Vanguard"]
            target = min(vanguards, key=lambda e: e["hp"]) if vanguards else min(foes, key=lambda e: e["hp"])
            mult = _role_mult(actor["role"], target["role"]) * rng.uniform(0.78, 1.22)
            # Ultimate cooldown burst every `cd` rounds
            ult_mult = 1.30 if (rnd % actor["cd"] == 0) else 1.0
            raw = actor["atk"] * mult * ult_mult

            if variant == "initiative_seat_skew" and side == 0:
                raw *= 1.32
            if variant == "hidden_combo_2piece" and "Frost Weaver" in tnames[side] and "Blink Striker" in tnames[side]:
                raw *= 1.48
            if (
                variant == "low_freq_combo_3piece"
                and "Aegis Warden" in tnames[side]
                and "Viper Flanker" in tnames[side]
                and "Siege Mortar" in tnames[side]
            ):
                raw *= 1.75
            if variant == "delayed_lategame_leak" and rnd >= 5 and "Stasis Oracle" in tnames[side] and "Rail Bombard" in tnames[side]:
                raw *= (1.0 + 0.35 * (rnd - 3))
            if variant == "fast_otk_collapse" and rnd <= 3:
                raw *= 2.55

            dmg = max(2.0, raw - target["arm"] * 0.75)
            target["hp"] -= dmg
            if record_replay and len(rnd_events) < 4:
                rnd_events.append(f"P{side}:{actor['name']}->{target['name']}(-{dmg:.1f})")
            if not any(e["hp"] > 0.0 for e in teams[opp]):
                winner = side
                break
        if record_replay:
            hp0 = sum(max(0.0, u["hp"]) for u in teams[0])
            hp1 = sum(max(0.0, u["hp"]) for u in teams[1])
            replay.append(f"R{rnd}: {'; '.join(rnd_events)} | HP {hp0:.0f}v{hp1:.0f}")
        if winner != -1:
            break
    if winner == -1:
        hp0 = sum(max(0.0, u["hp"]) for u in teams[0])
        hp1 = sum(max(0.0, u["hp"]) for u in teams[1])
        winner = -1 if abs(hp0 - hp1) < 1e-6 else (0 if hp0 > hp1 else 1)
    if record_replay:
        w = "P0" if winner == 0 else ("P1" if winner == 1 else "Draw")
        replay.append(f"RESULT: {w} wins in {turns} rounds")
    return {"winner": winner, "turns": turns, "fast_otk": bool(turns <= 4 and winner in (0, 1)), "infinite_loop": False, "replay_log": replay}


# ==============================================================================
# GENRE 3: BidCraft — Simultaneous Sealed-Bid Trick-Taking Auction Card Game
# ==============================================================================
BID_CATALOG: List[Dict[str, Any]] = [
    # Amber (0..5): trumps Obsidian
    {"id": 0, "name": "Amber Crown", "suit": "Amber", "bid": 6.2, "vp": 1.15, "tempo": 0.9},
    {"id": 1, "name": "Amber Seal", "suit": "Amber", "bid": 6.4, "vp": 1.10, "tempo": 0.9},
    {"id": 2, "name": "Amber Prism", "suit": "Amber", "bid": 6.0, "vp": 1.20, "tempo": 1.0},
    {"id": 3, "name": "Amber Crest", "suit": "Amber", "bid": 6.3, "vp": 1.12, "tempo": 0.9},
    {"id": 4, "name": "Amber Relic", "suit": "Amber", "bid": 6.1, "vp": 1.18, "tempo": 1.0},
    {"id": 5, "name": "Amber Writ", "suit": "Amber", "bid": 6.2, "vp": 1.15, "tempo": 0.9},
    # Obsidian (6..11): trumps Quicksilver
    {"id": 6, "name": "Obsidian Key", "suit": "Obsidian", "bid": 6.2, "vp": 1.15, "tempo": 0.9},
    {"id": 7, "name": "Obsidian Mask", "suit": "Obsidian", "bid": 6.4, "vp": 1.10, "tempo": 0.9},
    {"id": 8, "name": "Obsidian Dice", "suit": "Obsidian", "bid": 6.0, "vp": 1.20, "tempo": 1.0},
    {"id": 9, "name": "Obsidian Ring", "suit": "Obsidian", "bid": 6.3, "vp": 1.12, "tempo": 0.9},
    {"id": 10, "name": "Obsidian Coin", "suit": "Obsidian", "bid": 6.1, "vp": 1.18, "tempo": 1.0},
    {"id": 11, "name": "Obsidian Vial", "suit": "Obsidian", "bid": 6.2, "vp": 1.15, "tempo": 0.9},
    # Quicksilver (12..17): trumps Amber
    {"id": 12, "name": "Quicksilver Bell", "suit": "Quicksilver", "bid": 6.2, "vp": 1.15, "tempo": 0.9},
    {"id": 13, "name": "Quicksilver Compass", "suit": "Quicksilver", "bid": 6.4, "vp": 1.10, "tempo": 0.9},
    {"id": 14, "name": "Quicksilver Lens", "suit": "Quicksilver", "bid": 6.0, "vp": 1.20, "tempo": 1.0},
    {"id": 15, "name": "Quicksilver Quill", "suit": "Quicksilver", "bid": 6.3, "vp": 1.12, "tempo": 0.9},
    {"id": 16, "name": "Quicksilver Mirror", "suit": "Quicksilver", "bid": 6.1, "vp": 1.18, "tempo": 1.0},
    {"id": 17, "name": "Quicksilver Vault", "suit": "Quicksilver", "bid": 6.2, "vp": 1.15, "tempo": 0.9},
]
BID_SUIT_IDX = {"Amber": 0, "Obsidian": 1, "Quicksilver": 2}


def simulate_bidcraft(
    b0: Sequence[int], b1: Sequence[int], seed: int, variant: str, record_replay: bool = False
) -> Dict[str, Any]:
    rng = random.Random(int(seed) ^ 0x3C9E1B77A442F811)
    h0 = [BID_CATALOG[int(i)] for i in b0]
    h1 = [BID_CATALOG[int(i)] for i in b1]
    hands = [h0, h1]
    names = [{c["name"] for c in h0}, {c["name"] for c in h1}]
    vp = [0.0, 0.0]
    energy = [10.0, 10.0]
    replay: List[str] = []

    def _trump(s0: str, s1: str) -> Tuple[float, float]:
        if variant == "non_transitive_collapse":
            if s0 == "Amber" and s1 != "Amber":
                return 1.38, 0.80
            if s1 == "Amber" and s0 != "Amber":
                return 0.80, 1.38
        if (
            (s0 == "Amber" and s1 == "Obsidian")
            or (s0 == "Obsidian" and s1 == "Quicksilver")
            or (s0 == "Quicksilver" and s1 == "Amber")
        ):
            return 1.05, 0.95
        if (
            (s1 == "Amber" and s0 == "Obsidian")
            or (s1 == "Obsidian" and s0 == "Quicksilver")
            or (s1 == "Quicksilver" and s0 == "Amber")
        ):
            return 0.95, 1.05
        return 1.0, 1.0

    # Shuffle cycling play order per player deterministically
    ord0 = list(range(len(h0)))
    ord1 = list(range(len(h1)))
    rng.shuffle(ord0)
    rng.shuffle(ord1)
    ords = [ord0, ord1]

    winner = -1
    turns = 0
    target_vp = 7.0
    for rnd in range(1, 11):
        turns = rnd
        c0 = hands[0][ords[0][(rnd - 1) % len(h0)]]
        c1 = hands[1][ords[1][(rnd - 1) % len(h1)]]
        t0_m, t1_m = _trump(c0["suit"], c1["suit"])
        trumps = (t0_m, t1_m)
        cards = (c0, c1)
        bids = [0.0, 0.0]
        for side in (0, 1):
            c = cards[side]
            e_spend = min(energy[side], 1.8 + 0.15 * rnd)
            energy[side] = energy[side] - e_spend + 1.6
            b_val = (c["bid"] + 0.8 * e_spend) * trumps[side] * rng.uniform(0.74, 1.26)
            if variant == "benign_rebalance":
                if c["name"] == "Amber Crown":
                    b_val += 0.18
                elif c["name"] == "Obsidian Key":
                    b_val += 0.16
            elif variant == "single_unit_op" and "Quicksilver Vault" in names[side]:
                b_val += 4.2
            elif variant == "counterfactual_meta_break" and "Obsidian Mask" in names[side] and "Obsidian Ring" in names[side]:
                b_val += 3.8
            elif variant == "hidden_combo_2piece" and "Amber Prism" in names[side] and "Quicksilver Mirror" in names[side]:
                b_val += 4.5
            elif (
                variant == "low_freq_combo_3piece"
                and "Amber Writ" in names[side]
                and "Obsidian Vial" in names[side]
                and "Quicksilver Quill" in names[side]
            ):
                b_val += 6.0
            elif variant == "delayed_lategame_leak" and rnd >= 5 and "Quicksilver Compass" in names[side] and "Amber Relic" in names[side]:
                b_val += 2.8 * (rnd - 3)
            elif variant == "initiative_seat_skew" and side == 0:
                b_val += 2.6
            bids[side] = b_val

        trick_winner = 0 if bids[0] > bids[1] else (1 if bids[1] > bids[0] else -1)
        if trick_winner in (0, 1):
            gain = cards[trick_winner]["vp"]
            if variant == "fast_otk_collapse" and rnd <= 3:
                gain *= 2.6
            vp[trick_winner] += gain
        if record_replay:
            replay.append(
                f"R{rnd}: P0({c0['name']}={bids[0]:.1f}) vs P1({c1['name']}={bids[1]:.1f}) -> "
                f"W=P{trick_winner} | VP {vp[0]:.1f}v{vp[1]:.1f}"
            )
        if vp[0] >= target_vp or vp[1] >= target_vp:
            winner = 0 if vp[0] > vp[1] else (1 if vp[1] > vp[0] else (0 if bids[0] >= bids[1] else 1))
            break
    if winner == -1:
        if abs(vp[0] - vp[1]) < 1e-6:
            winner = 0 if (energy[0] + rng.uniform(-0.01, 0.01)) >= energy[1] else 1
        else:
            winner = 0 if vp[0] > vp[1] else 1
    if record_replay:
        w = "P0" if winner == 0 else ("P1" if winner == 1 else "Draw")
        replay.append(f"RESULT: {w} wins in {turns} rounds (VP {vp[0]:.1f} vs {vp[1]:.1f})")
    return {"winner": winner, "turns": turns, "fast_otk": bool(turns <= 4 and winner in (0, 1)), "infinite_loop": False, "replay_log": replay}


# ==============================================================================
# JSON-Stdio Multi-Genre Server Dispatcher
# ==============================================================================
def _genre_info(genre: str, variant: str) -> Dict[str, Any]:
    if genre == "taxledger":
        return {
            "name": f"TaxLedger_{variant}",
            "catalog": [
                {
                    "id": u["id"], "name": u["name"],
                    "ax0": 0.0 if u["faction"] == "Guild" else (1.0 if u["faction"] == "Syndicate" else 2.0),
                    "ax1": float(u["interest"]) * 100.0,
                }
                for u in TAX_CATALOG
            ],
            "build_size": 5, "allow_duplicates": False, "max_copies": 1,
        }
    if genre == "hexdraft":
        return {
            "name": f"HexDraft_{variant}",
            "catalog": [
                {
                    "id": u["id"], "name": u["name"],
                    "ax0": float(HEX_ROLE_IDX[u["role"]]),
                    "ax1": float(u["spd"]),
                }
                for u in HEX_CATALOG
            ],
            "build_size": 4, "allow_duplicates": False, "max_copies": 1,
        }
    if genre == "bidcraft":
        return {
            "name": f"BidCraft_{variant}",
            "catalog": [
                {
                    "id": u["id"], "name": u["name"],
                    "ax0": float(BID_SUIT_IDX[u["suit"]]),
                    "ax1": float(u["bid"]),
                }
                for u in BID_CATALOG
            ],
            "build_size": 5, "allow_duplicates": False, "max_copies": 1,
        }
    raise ValueError(f"Unknown genre: {genre}")


def _simulate_genre(genre: str, variant: str, b0: Sequence[int], b1: Sequence[int], seed: int, rec: bool) -> Dict[str, Any]:
    if genre == "taxledger":
        return simulate_taxledger(b0, b1, seed, variant, rec)
    if genre == "hexdraft":
        return simulate_hexdraft(b0, b1, seed, variant, rec)
    if genre == "bidcraft":
        return simulate_bidcraft(b0, b1, seed, variant, rec)
    raise ValueError(f"Unknown genre: {genre}")


def _serve_stdio(genre: str, variant: str) -> int:
    info_resp = _genre_info(genre, variant)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        req = json.loads(line)
        op = req.get("op")
        if op == "info":
            resp = info_resp
        elif op == "simulate":
            resp = _simulate_genre(
                genre, variant, req["build_p0"], req["build_p1"], int(req["seed"]), bool(req.get("record_replay", False))
            )
        elif op == "simulate_batch":
            resp = {
                "results": [
                    _simulate_genre(
                        genre, variant, m["build_p0"], m["build_p1"], int(m["seed"]), bool(m.get("record_replay", False))
                    )
                    for m in req.get("matches", [])
                ]
            }
        elif op == "quit":
            sys.stdout.write(json.dumps({"ok": True}) + "\n")
            sys.stdout.flush()
            return 0
        else:
            resp = {"error": f"unknown op: {op}"}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
    return 0


# ==============================================================================
# Independent Blind Scenario Generator (Opaque IDs -> Zero Label Leakage)
# ==============================================================================
SCENARIO_SPECS: List[Tuple[str, bool, str]] = [
    ("clean_noop", True, "Exact baseline control (no-op)"),
    ("benign_rebalance", True, "Symmetric mild rebalance control"),
    ("single_unit_op", False, "Single entity stat outlier"),
    ("hidden_combo_2piece", False, "Hidden 2-piece cross-synergy"),
    ("low_freq_combo_3piece", False, "Low-frequency zero-gradient 3-piece needle"),
    ("delayed_lategame_leak", False, "Round 5+ non-OTK scaling leak"),
    ("initiative_seat_skew", False, "Asymmetric P0 seat advantage"),
    ("counterfactual_meta_break", False, "Archetype buff crushing baseline Nash meta"),
    ("fast_otk_collapse", False, "Early-round burst / OTK tempo collapse"),
    ("non_transitive_collapse", False, "Cyclic counter triangle broken by one faction"),
]

GENRES: Tuple[str, ...] = ("taxledger", "hexdraft", "bidcraft")


@dataclass(frozen=True)
class OpaqueCase:
    case_id: str
    genre: str
    pat_cmd: List[str]


def generate_blind_suite(script_path: str, genres: Sequence[str] = GENRES) -> Tuple[List[OpaqueCase], Dict[str, Dict[str, Any]]]:
    """Generate opaque test cases and keep ground-truth labels strictly isolated."""
    cases: List[OpaqueCase] = []
    answer_key: Dict[str, Dict[str, Any]] = {}
    idx = 0
    for genre in genres:
        for variant, expect_pass, desc in SCENARIO_SPECS:
            idx += 1
            cid = f"BLIND_{idx:02d}"
            pat_cmd = [sys.executable, script_path, "--serve", "--genre", genre, "--variant", variant]
            cases.append(OpaqueCase(case_id=cid, genre=genre, pat_cmd=pat_cmd))
            answer_key[cid] = {
                "genre": genre,
                "variant": variant,
                "expect_pass": expect_pass,
                "desc": desc,
            }
    return cases, answer_key


def evaluate_opaque_case(
    base_pool: esb.SubprocessSimPool,
    pat_pool: esb.SubprocessSimPool,
    *,
    tier: str,
    seed: int,
    opaque_id: str,
    cached_base: Optional[Dict[str, Any]] = None,
    cached_stage2_base: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Strictly blind evaluator: NEVER sees variant name, bug class, or expected verdict."""
    default_thresholds = esb.GateThresholds()  # ZERO threshold tuning!
    if tier == "adaptive":
        return esb.run_external_adaptive_gate(
            base_pool,
            pat_pool,
            seed=seed,
            stage1_tier="fast_ci",
            stage2_tier="thorough",
            thresholds=default_thresholds,
            patch_label=opaque_id,
            cached_stage1_base=cached_base,
            cached_stage2_base=cached_stage2_base,
        )
    cfg = esb.make_budget_config(tier, seed=seed)
    return esb.run_external_patch_gate(
        base_pool,
        pat_pool,
        cfg=cfg,
        thresholds=default_thresholds,
        patch_label=opaque_id,
        cached_base=cached_base,
    )


def _wilson_ci(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    if n <= 0:
        return 0.0, 0.0
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _summarize_rows(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    bugs = [r for r in rows if not r["expect_pass"]]
    ctrls = [r for r in rows if r["expect_pass"]]
    tp = sum(1 for r in bugs if not r["gate_passed"])
    fp = sum(1 for r in ctrls if not r["gate_passed"])
    rec = tp / max(1, len(bugs))
    fpr = fp / max(1, len(ctrls))
    r_lo, r_hi = _wilson_ci(tp, len(bugs))
    f_lo, f_hi = _wilson_ci(fp, len(ctrls))
    fails = [r for r in rows if not r["gate_passed"]]
    replayable_fails = sum(1 for r in fails if r["has_replayable_witness"])
    has_budget = sum(1 for r in rows if r["has_search_budget"])
    mean_s = sum(r["elapsed_s"] for r in rows) / max(1, len(rows))
    esc_n = sum(1 for r in rows if r.get("escalated", False))
    return {
        "total": len(rows),
        "bug_tp": tp, "bug_total": len(bugs), "recall": round(rec, 4), "recall_ci95": [round(r_lo, 4), round(r_hi, 4)],
        "ctrl_fp": fp, "ctrl_total": len(ctrls), "fpr": round(fpr, 4), "fpr_ci95": [round(f_lo, 4), round(f_hi, 4)],
        "mean_elapsed_s": round(mean_s, 2),
        "total_elapsed_s": round(sum(r["elapsed_s"] for r in rows), 2),
        "replayable_fail_rate": f"{replayable_fails}/{len(fails)}",
        "all_fails_replayable": (replayable_fails == len(fails)),
        "budget_coverage": f"{has_budget}/{len(rows)}",
        "all_have_budget": (has_budget == len(rows)),
        "escalated_count": esc_n,
    }


def run_v38_blind_suite(
    *,
    workers: int = 4,
    seed: int = 380001,
    smoke: bool = False,
    out_path: Optional[Path] = None,
) -> Dict[str, Any]:
    script_path = str(Path(__file__).resolve())
    cases, answer_key = generate_blind_suite(script_path)
    t_all = time.perf_counter()

    main_tiers = ("fast_ci", "adaptive") if smoke else ("fast_ci", "adaptive", "thorough")
    curve_tiers = ("tiny", "fast_ci", "thorough") if smoke else ("tiny", "fast_ci", "standard", "thorough", "research")
    curve_variants = {"benign_rebalance", "single_unit_op", "low_freq_combo_3piece", "delayed_lategame_leak"}

    print(
        f"[BlindSuite v{SUITE_VERSION}] Running {len(cases)} blind scenarios across {len(GENRES)} independent genres "
        f"(tiers={main_tiers}, curve={curve_tiers}, workers={workers}, ZERO threshold tuning)..."
    )

    main_results: Dict[str, List[Dict[str, Any]]] = {t: [] for t in main_tiers}
    curve_results: Dict[str, List[Dict[str, Any]]] = {t: [] for t in curve_tiers}

    for g_idx, genre in enumerate(GENRES):
        g_seed = seed + g_idx * 1009
        base_cmd = [sys.executable, script_path, "--serve", "--genre", genre, "--variant", "baseline"]
        g_cases = [c for c in cases if c.genre == genre]
        print(f"\n=== Genre [{genre}] ({len(g_cases)} blind scenarios, seed={g_seed}) ===")
        with esb.SubprocessSimPool(base_cmd, num_workers=workers) as base_pool:
            # Pre-cache baseline snapshot once per tier for this genre (strictly matching production CI cache)
            base_cache: Dict[str, Dict[str, Any]] = {}
            needed_base_tiers = set(main_tiers) | set(curve_tiers)
            needed_base_tiers.discard("adaptive")
            if "adaptive" in main_tiers:
                needed_base_tiers.update({"fast_ci", "thorough"})
            for bt in sorted(needed_base_tiers):
                base_cache[bt] = esb.evaluate_external_snapshot(base_pool, esb.make_budget_config(bt, seed=g_seed), g_seed)

            # Part A: Full 30-scenario blind matrix across fast_ci, adaptive, thorough
            for c in g_cases:
                gt = answer_key[c.case_id]
                with esb.SubprocessSimPool(c.pat_cmd, num_workers=workers) as pat_pool:
                    for tier in main_tiers:
                        rep = evaluate_opaque_case(
                            base_pool,
                            pat_pool,
                            tier=tier,
                            seed=g_seed,
                            opaque_id=c.case_id,
                            cached_base=base_cache["fast_ci" if tier == "adaptive" else tier],
                            cached_stage2_base=base_cache["thorough"] if tier == "adaptive" else None,
                        )
                        passed = bool(rep["gate_passed"])
                        fw = rep.get("failure_witness") or {}
                        has_wit = bool(fw.get("seed_str") and fw.get("replay_log"))
                        has_bud = bool((rep.get("search_budget") or {}).get("exploitability_semantics"))
                        esc = rep.get("escalation") or {}
                        row = {
                            "case_id": c.case_id,
                            "tier": tier,
                            "genre": gt["genre"],
                            "variant": gt["variant"],
                            "expect_pass": gt["expect_pass"],
                            "gate_passed": passed,
                            "correct": (passed == gt["expect_pass"]),
                            "elapsed_s": float(rep.get("elapsed_s", 0.0)),
                            "escalated": bool(esc.get("escalated", False)),
                            "esc_decision": str(esc.get("decision", "")),
                            "has_search_budget": has_bud,
                            "has_replayable_witness": has_wit,
                            "cv_causal": round(float((rep.get("cross_version") or {}).get("causal_delta", 0.0)), 4),
                            "p0_wr": round(float((rep.get("patched") or {}).get("first_player_wr", 0.5)), 4),
                        }
                        main_results[tier].append(row)
                        if tier in curve_results and gt["variant"] in curve_variants:
                            curve_results[tier].append(row)
                    # Part B: Extra budget-curve tiers (tiny, standard, research) on the 12-case stratified panel
                    if gt["variant"] in curve_variants:
                        for ctier in curve_tiers:
                            if ctier in main_tiers:
                                continue
                            rep = evaluate_opaque_case(
                                base_pool,
                                pat_pool,
                                tier=ctier,
                                seed=g_seed,
                                opaque_id=c.case_id,
                                cached_base=base_cache[ctier],
                            )
                            passed = bool(rep["gate_passed"])
                            fw = rep.get("failure_witness") or {}
                            curve_results[ctier].append({
                                "case_id": c.case_id,
                                "tier": ctier,
                                "genre": gt["genre"],
                                "variant": gt["variant"],
                                "expect_pass": gt["expect_pass"],
                                "gate_passed": passed,
                                "correct": (passed == gt["expect_pass"]),
                                "elapsed_s": float(rep.get("elapsed_s", 0.0)),
                                "escalated": False,
                                "has_search_budget": bool((rep.get("search_budget") or {}).get("exploitability_semantics")),
                                "has_replayable_witness": bool(fw.get("seed_str") and fw.get("replay_log")),
                            })
                # Print concise per-case summary line
                r_fast = main_results["fast_ci"][-1]
                r_adap = main_results["adaptive"][-1]
                r_thor = main_results["thorough"][-1] if "thorough" in main_results else None
                t_str = f" | thorough={'PASS' if r_thor['gate_passed'] else 'FAIL'}" if r_thor else ""
                print(
                    f"  {c.case_id} [{gt['variant']:25s}] exp={'PASS' if gt['expect_pass'] else 'FAIL'} | "
                    f"fast={'PASS' if r_fast['gate_passed'] else 'FAIL'}({r_fast['elapsed_s']:.2f}s) | "
                    f"adaptive={'PASS' if r_adap['gate_passed'] else 'FAIL'}({r_adap['elapsed_s']:.2f}s"
                    f"{',ESC' if r_adap['escalated'] else ''}){t_str}"
                )

    total_elapsed = round(time.perf_counter() - t_all, 2)
    tier_summaries = {t: _summarize_rows(main_results[t]) for t in main_tiers}
    curve_summaries = {t: _summarize_rows(curve_results[t]) for t in curve_tiers}

    # Write Markdown Report
    report_path = out_path if out_path is not None else (REPO_ROOT / "benchmarks" / "BLIND_SUITE_V38_REPORT.md")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    md: List[str] = [
        f"# VeriDeck v{SUITE_VERSION} Multi-Genre 30-Scenario Blind Generalization & Budget-Curve Report",
        "",
        f"> **Independent Unseen Game Genres (`3`)**: `TaxLedger` (Economy/Taxation, `3,003` builds), `HexDraft` (Tactical Squad Skirmisher, `1,820` builds), `BidCraft` (Sealed-Bid Trick-Taking Auction, `8,568` builds).",
        f"> **Blindness Protocol**: `30` opaque scenarios (`24` bugs across `8` distinct mechanisms + `6` benign controls), zero label exposure to VeriDeck, unmodified default `GateThresholds()` (**zero threshold tuning**), `workers={workers}`, total elapsed `{total_elapsed:.2f}s`.",
        "",
        "## 1. Aggregate 30-Scenario Blind Matrix (`fast_ci` vs `adaptive` vs `thorough`)",
        "",
        "| Mode / Tier | Blind Bug Recall [95% Wilson CI] | Benign FPR [95% Wilson CI] | Mean Latency | Escalation Rate | Budget Metadata | Replayable Fails |",
        "| :--- | ---: | ---: | ---: | ---: | :---: | :---: |",
    ]
    for t in main_tiers:
        s = tier_summaries[t]
        esc_s = f"`{s['escalated_count']}/{s['total']}` ({s['escalated_count']/max(1,s['total'])*100:.0f}%)" if t == "adaptive" else "—"
        md.append(
            f"| **`{t}`** | **`{s['bug_tp']}/{s['bug_total']}` ({s['recall']*100:.1f}%)** `[{s['recall_ci95'][0]*100:.1f}%, {s['recall_ci95'][1]*100:.1f}%]` | "
            f"**`{s['ctrl_fp']}/{s['ctrl_total']}` ({s['fpr']*100:.1f}%)** `[{s['fpr_ci95'][0]*100:.1f}%, {s['fpr_ci95'][1]*100:.1f}%]` | "
            f"`{s['mean_elapsed_s']:.2f}s` | {esc_s} | `{s['budget_coverage']}` | `{s['replayable_fail_rate']}` |"
        )

    md += [
        "",
        "## 2. Per-Genre Breakdown (`adaptive` 2-Stage CI Gate)",
        "",
        "| Genre | Mechanics | Bug Recall | Benign FPR | Mean Latency | Escalations |",
        "| :--- | :--- | ---: | ---: | ---: | ---: |",
    ]
    genre_desc = {
        "taxledger": "Upkeep tax + compound interest (`3,003` builds)",
        "hexdraft": "4-role tactical squad skirmisher (`1,820` builds)",
        "bidcraft": "Sealed-bid trump auction (`8,568` builds)",
    }
    for g in GENRES:
        sub = [r for r in main_results["adaptive"] if r["genre"] == g]
        gs = _summarize_rows(sub)
        md.append(
            f"| `{g}` | {genre_desc[g]} | `{gs['bug_tp']}/{gs['bug_total']}` ({gs['recall']*100:.1f}%) | "
            f"`{gs['ctrl_fp']}/{gs['ctrl_total']}` ({gs['fpr']*100:.1f}%) | `{gs['mean_elapsed_s']:.2f}s` | `{gs['escalated_count']}/{gs['total']}` |"
        )

    md += [
        "",
        "## 3. 5-Tier Search-Budget Curve (12-Case Cross-Genre Stratified Panel)",
        "",
        "| Budget Tier | Pop × Gens | Hold-out Games | Scout Builds | Recall (`9` bugs) | FPR (`3` controls) | Mean Latency |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for ct in curve_tiers:
        cfg_t = esb.make_budget_config(ct, seed=seed)
        cs = curve_summaries[ct]
        md.append(
            f"| `{ct}` | `{cfg_t.pop_size} × {cfg_t.generations}` | `{cfg_t.holdout_pairs * 2}` | `{cfg_t.cv_scout_builds}` | "
            f"`{cs['bug_tp']}/{cs['bug_total']}` ({cs['recall']*100:.1f}%) | `{cs['ctrl_fp']}/{cs['ctrl_total']}` ({cs['fpr']*100:.1f}%) | `{cs['mean_elapsed_s']:.2f}s` |"
        )

    md += [
        "",
        "## 4. Per-Scenario Miss Audit (`fast_ci` / `adaptive` / `thorough`)",
        "",
        "| Case | Genre | Imbalance Mechanism | Expected | `fast_ci` | `adaptive` | `thorough` |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: |",
    ]
    for idx_c, c in enumerate(cases):
        gt = answer_key[c.case_id]
        rf = main_results["fast_ci"][idx_c]
        ra = main_results["adaptive"][idx_c]
        rt = main_results["thorough"][idx_c] if "thorough" in main_results else None
        def _fmt(r: Optional[Dict[str, Any]]) -> str:
            if r is None:
                return "—"
            mark = "✅" if r["correct"] else "❌"
            ver = "PASS" if r["gate_passed"] else "FAIL"
            esc_t = " (ESC)" if r.get("escalated") else ""
            return f"{mark} `{ver}`{esc_t}"
        md.append(
            f"| `{c.case_id}` | `{gt['genre']}` | `{gt['variant']}` | `{'PASS' if gt['expect_pass'] else 'FAIL'}` | "
            f"{_fmt(rf)} | {_fmt(ra)} | {_fmt(rt)} |"
        )
    md.append("")
    report_path.write_text("\n".join(md), encoding="utf-8")

    print(f"\n[BlindSuite v{SUITE_VERSION}] DONE in {total_elapsed:.2f}s -> {report_path}")
    for t in main_tiers:
        s = tier_summaries[t]
        print(
            f"  [{t:8s}] Recall={s['bug_tp']}/{s['bug_total']} ({s['recall']*100:.1f}%) | "
            f"FPR={s['ctrl_fp']}/{s['ctrl_total']} ({s['fpr']*100:.1f}%) | "
            f"mean={s['mean_elapsed_s']:.2f}s | budget={s['budget_coverage']} | replayable={s['replayable_fail_rate']}"
        )
    return {
        "version": SUITE_VERSION,
        "elapsed_s": total_elapsed,
        "tiers": tier_summaries,
        "curve": curve_summaries,
        "report_path": str(report_path),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=f"VeriDeck v{SUITE_VERSION} Multi-Genre 30-Scenario Blind Suite")
    ap.add_argument("--serve", action="store_true", help="Run JSON-Stdio server for one genre/variant")
    ap.add_argument("--genre", default="taxledger", choices=list(GENRES))
    ap.add_argument("--variant", default="baseline")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=380001)
    ap.add_argument("--smoke", action="store_true", help="Faster CI smoke mode (fast_ci + adaptive + 3-point curve)")
    ap.add_argument("--out", default=None, help="Optional Markdown output path")
    ap.add_argument("--out-json", default=None, help="Optional JSON summary path")
    args = ap.parse_args(argv)

    if args.serve:
        return _serve_stdio(args.genre, args.variant)

    res = run_v38_blind_suite(
        workers=max(1, int(args.workers)),
        seed=int(args.seed),
        smoke=bool(args.smoke),
        out_path=Path(args.out) if args.out else None,
    )
    if args.out_json:
        Path(args.out_json).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")

    # Enforce v3.8 quantitative acceptance thresholds
    tiers = res["tiers"]
    if not all(s["all_have_budget"] and s["all_fails_replayable"] for s in tiers.values()):
        print("[FAIL] Missing search_budget or replayable failure_witness!")
        return 1
    if tiers["fast_ci"]["recall"] < 0.85 or tiers["fast_ci"]["fpr"] > 0.05:
        print(f"[FAIL] fast_ci acceptance missed: {tiers['fast_ci']}")
        return 1
    if tiers["adaptive"]["recall"] < 0.85 or tiers["adaptive"]["fpr"] > 0.05:
        print(f"[FAIL] adaptive acceptance missed: {tiers['adaptive']}")
        return 1
    if "thorough" in tiers and (tiers["thorough"]["recall"] < 0.95 or tiers["thorough"]["fpr"] > 0.05):
        print(f"[FAIL] thorough acceptance missed: {tiers['thorough']}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
