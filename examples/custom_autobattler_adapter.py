#!/usr/bin/env python3
"""
VeriDeck v3.7.1 Example: Custom Auto-Battler Squad Simulator Adapter (Zero `.card` DSL).

Demonstrates plugging a completely non-card game (a 4v4 tactical auto-battler
with 12 heroes, roles, mana-ultimates, and trait synergies) into VeriDeck's
External Battle Simulator Bridge (`python/external_sim_bridge.py`) to run:
  1. Clean no-op patch -> MUST PASS (exit 0)
  2. Planted hidden synergy bug ("Shadow Blade" + "Chrono Weaver" combo
     multiplier 1.05 -> 2.40x instant burst) -> MUST FAIL (exit 2) with
     reproducible Witness Replay log and HTML diff report.
"""
from __future__ import annotations

import argparse
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))

from external_sim_bridge import (  # noqa: E402
    BridgeConfig,
    ExternalGameAdapter,
    SimOutcome,
    run_external_patch_gate,
    save_gate_report,
)


@dataclass(frozen=True)
class HeroSpec:
    name: str
    cost: int
    role: str
    hp: float
    atk: float
    speed: float
    armor: float


BASE_ROSTER: List[HeroSpec] = [
    HeroSpec("Iron Vanguard", 2, "tank",     150.0, 16.0, 0.85, 10.0),
    HeroSpec("Stone Warden",  3, "tank",     175.0, 15.0, 0.80, 12.0),
    HeroSpec("Flame Archer",  2, "dps",       95.0, 28.0, 1.05,  3.0),
    HeroSpec("Frost Mage",    3, "dps",      100.0, 30.0, 1.00,  3.0),
    HeroSpec("Storm Gunner",  4, "dps",      110.0, 34.0, 1.05,  4.0),
    HeroSpec("Shadow Blade",  3, "assassin",  92.0, 31.0, 1.15,  2.0),
    HeroSpec("Night Stalker", 2, "assassin",  88.0, 27.0, 1.12,  2.0),
    HeroSpec("Holy Cleric",   2, "support",  110.0, 16.0, 0.95,  5.0),
    HeroSpec("Bard Oracle",   3, "support",  115.0, 18.0, 1.00,  5.0),
    HeroSpec("Chrono Weaver", 4, "chrono",   105.0, 24.0, 1.10,  4.0),
    HeroSpec("War Golem",     4, "tank",     190.0, 19.0, 0.78, 13.0),
    HeroSpec("Solar Knight",  3, "tank",     155.0, 21.0, 0.92,  8.0),
]


class AutoBattlerAdapter(ExternalGameAdapter):
    """4-hero squad tactical auto-battler with role synergy and initiative combat."""

    def __init__(
        self,
        label: str = "AutoBattler_Base",
        chrono_assassin_mult: float = 1.05,
        seat0_initiative_bonus: float = 0.0,
        hero_atk_overrides: Dict[str, float] | None = None,
    ) -> None:
        self._label = label
        self.chrono_assassin_mult = chrono_assassin_mult
        self.seat0_initiative_bonus = seat0_initiative_bonus
        overrides = hero_atk_overrides or {}
        self.roster: List[HeroSpec] = [
            HeroSpec(
                h.name, h.cost, h.role, h.hp,
                overrides.get(h.name, h.atk), h.speed, h.armor,
            )
            for h in BASE_ROSTER
        ]

    @property
    def name(self) -> str:
        return self._label

    def sample_build(self, rng: random.Random) -> Tuple[int, ...]:
        return tuple(sorted(rng.sample(range(len(self.roster)), 4)))

    def mutate_build(self, build: Tuple[int, ...], rng: random.Random) -> Tuple[int, ...]:
        squad = list(build)
        present = set(squad)
        pool = [i for i in range(len(self.roster)) if i not in present]
        if pool:
            idx = rng.randrange(len(squad))
            squad[idx] = rng.choice(pool)
        return tuple(sorted(squad))

    def crossover_builds(
        self, parent_a: Tuple[int, ...], parent_b: Tuple[int, ...], rng: random.Random
    ) -> Tuple[int, ...]:
        union = list(dict.fromkeys(list(parent_a) + list(parent_b)))
        rng.shuffle(union)
        return tuple(sorted(union[:4]))

    def build_key(self, build: Tuple[int, ...]) -> Tuple[int, ...]:
        return build

    def format_build(self, build: Tuple[int, ...]) -> List[str]:
        return [self.roster[i].name for i in build]

    def behavior_descriptor(self, build: Tuple[int, ...]) -> Tuple[float, float]:
        avg_cost = sum(self.roster[i].cost for i in build) / 4.0
        aggro = sum(1.0 for i in build if self.roster[i].role in ("dps", "assassin")) / 4.0
        return (avg_cost, aggro)

    def _has_chrono_assassin(self, build: Tuple[int, ...]) -> bool:
        names = {self.roster[i].name for i in build}
        return ("Shadow Blade" in names) and ("Chrono Weaver" in names)

    def simulate_match(
        self,
        build_p0: Tuple[int, ...],
        build_p1: Tuple[int, ...],
        seed: int,
        record_replay: bool = False,
    ) -> SimOutcome:
        rng = random.Random(seed)
        log: List[str] = []

        def spawn_team(build: Tuple[int, ...], seat: int) -> List[Dict[str, float | str | int]]:
            roles = [self.roster[i].role for i in build]
            tank_bonus = 18.0 if roles.count("tank") >= 2 else 0.0
            support_heal = 10.0 if "support" in roles else 0.0
            has_combo = self._has_chrono_assassin(build)
            units = []
            for idx in build:
                h = self.roster[idx]
                atk = h.atk
                if has_combo and h.role in ("assassin", "chrono"):
                    atk *= self.chrono_assassin_mult
                units.append({
                    "name": h.name,
                    "role": h.role,
                    "hp": h.hp + tank_bonus,
                    "max_hp": h.hp + tank_bonus,
                    "atk": atk,
                    "speed": h.speed + (self.seat0_initiative_bonus if seat == 0 else 0.0),
                    "armor": h.armor,
                    "support_heal": support_heal,
                    "seat": seat,
                })
            return units

        teams = [spawn_team(build_p0, 0), spawn_team(build_p1, 1)]
        if record_replay:
            log.append(f"P0 Squad: {', '.join(self.format_build(build_p0))}")
            log.append(f"P1 Squad: {', '.join(self.format_build(build_p1))}")

        max_rounds = 18
        for rnd in range(1, max_rounds + 1):
            alive_all = [u for t in teams for u in t if float(u["hp"]) > 0.0]
            alive_all.sort(key=lambda u: float(u["speed"]) + rng.uniform(-0.08, 0.08), reverse=True)
            for u in alive_all:
                if float(u["hp"]) <= 0.0:
                    continue
                enemy_seat = 1 - int(u["seat"])
                enemies = [e for e in teams[enemy_seat] if float(e["hp"]) > 0.0]
                if not enemies:
                    break
                if u["role"] == "assassin":
                    target = min(enemies, key=lambda e: float(e["hp"]))
                else:
                    tanks = [e for e in enemies if e["role"] == "tank"]
                    target = rng.choice(tanks) if tanks else rng.choice(enemies)

                dmg = max(4.0, float(u["atk"]) * rng.uniform(0.90, 1.10) - float(target["armor"]) * 0.45)
                target["hp"] = float(target["hp"]) - dmg
                if record_replay and len(log) < 55:
                    log.append(
                        f"R{rnd} P{u['seat']}:{u['name']} -> P{enemy_seat}:{target['name']} "
                        f"(-{dmg:.1f} dmg, rem={max(0.0, float(target['hp'])):.1f})"
                    )
                if float(u["support_heal"]) > 0.0 and u["role"] == "support":
                    allies = [a for a in teams[int(u["seat"])] if float(a["hp"]) > 0.0]
                    if allies:
                        wounded = min(allies, key=lambda a: float(a["hp"]) / float(a["max_hp"]))
                        wounded["hp"] = min(float(wounded["max_hp"]), float(wounded["hp"]) + float(u["support_heal"]))

            alive0 = any(float(u["hp"]) > 0.0 for u in teams[0])
            alive1 = any(float(u["hp"]) > 0.0 for u in teams[1])
            if alive0 and not alive1:
                if record_replay:
                    log.append(f"RESULT: P0 wins in {rnd} rounds")
                return SimOutcome(winner=0, turns=rnd, fast_otk=(rnd <= 3), replay_log=log)
            if alive1 and not alive0:
                if record_replay:
                    log.append(f"RESULT: P1 wins in {rnd} rounds")
                return SimOutcome(winner=1, turns=rnd, fast_otk=(rnd <= 3), replay_log=log)
            if not alive0 and not alive1:
                return SimOutcome(winner=-1, turns=rnd, replay_log=log)

        hp0 = sum(max(0.0, float(u["hp"])) for u in teams[0])
        hp1 = sum(max(0.0, float(u["hp"])) for u in teams[1])
        winner = 0 if hp0 > hp1 else (1 if hp1 > hp0 else -1)
        return SimOutcome(winner=winner, turns=max_rounds, replay_log=log)


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.7.1 Custom Auto-Battler Adapter Demo")
    ap.add_argument("--seed", type=int, default=32001)
    ap.add_argument("--out-json", default=None, help="Optional path to save broken-patch JSON report")
    args = ap.parse_args()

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
        seed=args.seed,
    )

    base = AutoBattlerAdapter(label="AutoBattler_v1.0", chrono_assassin_mult=1.05)

    clean = AutoBattlerAdapter(label="AutoBattler_v1.0_noop", chrono_assassin_mult=1.05)
    r_clean = run_external_patch_gate(base, clean, cfg=cfg, patch_label="noop_patch")
    print(
        f"[1/2 Clean No-Op] gate_passed={r_clean['gate_passed']} | "
        f"loss_delta={r_clean['loss_delta']:+.4f} | "
        f"exploit={r_clean['patched']['exploitability']*100:.1f}% | "
        f"elapsed={r_clean['elapsed_s']:.2f}s"
    )
    if not r_clean["gate_passed"]:
        print("[FAIL] Clean no-op patch unexpectedly failed!")
        return 1

    broken = AutoBattlerAdapter(label="AutoBattler_v1.1_combo_bug", chrono_assassin_mult=2.40)
    r_broken = run_external_patch_gate(base, broken, cfg=cfg, patch_label="chrono_assassin_bug")
    wit = r_broken["patched"]["witness"]
    print(
        f"[2/2 Planted Synergy Bug] gate_passed={r_broken['gate_passed']} | "
        f"loss_delta={r_broken['loss_delta']:+.4f} | "
        f"otk={r_broken['baseline']['fast_otk_rate']*100:.1f}%->{r_broken['patched']['fast_otk_rate']*100:.1f}% | "
        f"entropy={r_broken['baseline']['norm_entropy']:.3f}->{r_broken['patched']['norm_entropy']:.3f} | "
        f"exploit={r_broken['patched']['exploitability']*100:.1f}% | "
        f"reasons={r_broken['gate_reasons']}"
    )
    print(
        f"    Witness Squad={wit['br_deck']} | seed={wit['seed']} | "
        f"turns={wit['turns']} | events={len(wit['replay_log'])}"
    )

    if args.out_json:
        save_gate_report(r_broken, args.out_json)
        print(f"    Saved patch_verify JSON report to {args.out_json}")

    if r_broken["gate_passed"]:
        print("[FAIL] Planted synergy bug was NOT caught!")
        return 1
    print("[PASS] External Auto-Battler Adapter Bridge verified end-to-end!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
