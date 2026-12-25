#!/usr/bin/env python3
"""Generate a realistic external headless-server telemetry file (verideck.telemetry.v1)
for a 6-hero 1v1 MOBA / Arena duel to demonstrate zero-code VeriDeck analysis."""

import json
import random
from pathlib import Path

ENTITIES = [
    {"id": "vanguard", "name": "Iron Vanguard", "role": "tank", "cost": 0},
    {"id": "shadow", "name": "Shadowblade", "role": "assassin", "cost": 0},
    {"id": "pyro", "name": "Pyromancer", "role": "mage", "cost": 0},
    {"id": "warden", "name": "Forest Warden", "role": "marksman", "cost": 0},
    {"id": "paladin", "name": "Sun Paladin", "role": "bruiser", "cost": 0},
    {"id": "chrono", "name": "Chrono Weaver", "role": "support", "cost": 0},
]

# True latent matchup win-rate matrix (P0 row vs P1 col), with Shadowblade slightly overtuned & Chrono weak
TRUE_MU = {
    ("vanguard", "shadow"): 0.54,
    ("vanguard", "pyro"): 0.44,
    ("vanguard", "warden"): 0.52,
    ("vanguard", "paladin"): 0.48,
    ("vanguard", "chrono"): 0.64,
    ("shadow", "pyro"): 0.66,
    ("shadow", "warden"): 0.64,
    ("shadow", "paladin"): 0.53,
    ("shadow", "chrono"): 0.72,
    ("pyro", "warden"): 0.55,
    ("pyro", "paladin"): 0.47,
    ("pyro", "chrono"): 0.63,
    ("warden", "paladin"): 0.51,
    ("warden", "chrono"): 0.60,
    ("paladin", "chrono"): 0.65,
}


def mu_prob(a: str, b: str) -> float:
    if a == b:
        return 0.52  # +2% side-A / first-pick advantage
    if (a, b) in TRUE_MU:
        return min(0.95, TRUE_MU[(a, b)] + 0.02)
    return max(0.05, 1.0 - TRUE_MU[(b, a)] + 0.02)


def main() -> None:
    rng = random.Random(20261222)
    ids = [e["id"] for e in ENTITIES]
    matches = []
    mid = 0
    for _ in range(480):
        a = rng.choice(ids)
        b = rng.choice(ids)
        p0 = mu_prob(a, b)
        r = rng.random()
        if r < 0.02:
            w = -1
        elif r < 0.02 + 0.98 * p0:
            w = 0
        else:
            w = 1
        dur = round(rng.uniform(75.0, 210.0), 1)
        matches.append({
            "match_id": mid,
            "p0_entity": a,
            "p1_entity": b,
            "winner": w,
            "duration": dur,
        })
        mid += 1

    # Simulated CRN paired ablation diffs (e.g., hero passive enabled vs disabled)
    ablation_means = {
        "vanguard": 0.02,
        "shadow": 0.16,
        "pyro": 0.04,
        "warden": 0.01,
        "paladin": 0.03,
        "chrono": -0.14,
    }
    ablation_pairs = []
    for eid, target in ablation_means.items():
        diffs = []
        for _ in range(30):
            # Each CRN pair diff in {-0.5, 0.0, +0.5}
            u = rng.random()
            p_pos = max(0.05, min(0.85, 0.35 + target))
            p_neg = max(0.05, min(0.85, 0.35 - target))
            if u < p_pos:
                diffs.append(0.5)
            elif u < p_pos + p_neg:
                diffs.append(-0.5)
            else:
                diffs.append(0.0)
        ablation_pairs.append({"entity_id": eid, "track": "meta", "pair_diffs": diffs})

    payload = {
        "protocol_version": "verideck.telemetry.v1",
        "game_meta": {
            "name": "Aether Arena 1v1 (External Headless Server)",
            "genre": "moba",
            "players_per_match": 2,
            "duration_unit": "seconds",
            "benchmark_steps_per_sec": 0,
            "skill_expression": 0.91,
        },
        "entities": ENTITIES,
        "matches": matches,
        "ablation_pairs": ablation_pairs,
    }

    out = Path(__file__).resolve().parent / "external_moba_telemetry.json"
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Wrote {len(matches)} matches to {out}")


if __name__ == "__main__":
    main()
