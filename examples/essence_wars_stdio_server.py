#!/usr/bin/env python3
"""
VeriDeck v6.2.0 Real Open-Source Engine Integration: Essence-Wars JSON-Stdio Adapter (`verideck.sim.v1`).

This adapter plugs a **third-party, non-self-built** open-source card-battle engine — Essence-Wars
(PyPI `essence-wars`, MIT, Rust core with PyO3 Python bindings) — into VeriDeck's
`SubprocessSimAdapter` / `SubprocessSimPool` / `verideck doctor` / `verideck gate` with ZERO changes
to VeriDeck's C++ or Python core.

Engine provenance (verified 2026-12-28):
  - Package: https://pypi.org/project/essence-wars/ (pinned here: essence-wars==0.12.0,
    cp313-win_amd64 wheel; license: MIT per PyPI metadata)
  - Upstream repo URL listed in PyPI metadata: https://github.com/christianWissmann85/essence-wars
    (re-checked 2026-12-28: the GitHub page / raw LICENSE returned HTTP 404, so the MIT license
    statement rests on the PyPI metadata and the installed wheel's metadata, not on a fetched repo)
  - Engine facts: 12 shipped real decks + 8 `*_test` decks in `list_decks()`; `PyGame(deck1, deck2,
    game_mode)` with modes ``essence_duel`` (default) and ``attrition``; `reset(seed)` seeds the
    engine RNG deterministically; built-in deterministic bots (`greedy_action`, `random_action`, ...);
    terminal reward via `get_reward(player)` in {-1.0, 0.0, +1.0}.
  - Known engine gap (honest boundary): the public Python API exposes NO deck/card editing and NO
    card-balance-patch hook. A "rule variant" can therefore only be expressed through the engine's
    own public knobs: `game_mode` (essence_duel vs attrition) or the play-driving bot policy.

Protocol mapping (verideck.sim.v1):
  - `info`: catalog = the 12 real non-test decks (`build_size=1`, `allow_duplicates=false`), so one
    build == one real deck chosen from the engine's shipped roster. `axes` are ADAPTER calibration
    descriptors measured on this engine (see CALIBRATION below), not engine metadata:
      ax0 = mean game length in engine turns over the calibration round-robin (pace);
      ax1 = seat-balanced field win rate over the calibration round-robin (strength).
  - `simulate`: `build_p0=[id]`, `build_p1=[id]` -> `PyGame(deck_p0, deck_p1, game_mode)`;
    `reset(seed)`; both seats play the configured built-in bot policy; `winner` = 0 / 1 / -1 (draw or
    capped); `turns` = `turn_number()` (floored at 1); `fast_otk` = turns <= 5 (the engine has no
    OTK concept; it only fires on rare short games, e.g. 8/2112 under greedy play in the case study); `infinite_loop` = True only
    if the step cap (`--max-steps`, default 2000) is hit without termination.

Usage:
  1) Run as persistent JSON-Lines stdio server (what SubprocessSimAdapter spawns):
       python examples/essence_wars_stdio_server.py --serve [--game-mode essence_duel|attrition] [--policy greedy|random]
  2) Recompute / verify the embedded calibration table:
       python examples/essence_wars_stdio_server.py --calibrate
  3) Fast protocol self-test (determinism, error handling, info contract):
       python examples/essence_wars_stdio_server.py --self-test
"""
from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PINNED_ENGINE_VERSION = "0.12.0"
SIM_PROTOCOL_VERSION = "verideck.sim.v1"
_SEED_STR_RE = re.compile(r"^-?[0-9]+$")


def resolve_request_seed(req: Dict[str, Any]) -> int:
    """Resolve a verideck.sim.v1 SimulateRequest seed; exact `seed_str` wins over lossy float `seed`.

    Mirrors the Python/Node SDK rule: when `seed_str` (decimal string) is present it is parsed as an
    arbitrary-precision int, guarding 63/64-bit seeds against IEEE-754 53-bit truncation in JS/Lua hosts.
    """
    raw_str = req.get("seed_str")
    if raw_str is not None:
        if not isinstance(raw_str, str) or not _SEED_STR_RE.match(raw_str.strip()):
            raise ValueError(f"seed_str must be a decimal integer string, got {raw_str!r}")
        return int(raw_str.strip())
    raw_seed = req.get("seed", 1)
    if isinstance(raw_seed, bool) or not isinstance(raw_seed, int):
        raise ValueError(f"seed must be an int, got {raw_seed!r}")
    return int(raw_seed)

# Real (non-test) decks shipped by essence-wars 0.12.0, sorted for a stable catalog id mapping.
# The 8 `*_test` decks in `list_decks()` are engine unit-test fixtures and are intentionally excluded.
REAL_DECKS: Tuple[str, ...] = (
    "alpha_frenzy",
    "archon_burst",
    "architect_fortify",
    "artificer_tokens",
    "broodmother_pack",
    "deathmaster_assassin",
    "grove_regenerate",
    "plague_volatile",
    "sanctum_healer",
    "shadow_weaver",
    "sovereign_lifesteal",
    "vex_piercing",
)

# Calibration round-robin used for the catalog `axes` descriptors.
CALIBRATION_SEEDS: Tuple[int, ...] = tuple(range(100, 112))  # 12 seeds
CALIBRATION_GAME_MODE = "essence_duel"
CALIBRATION_POLICY = "greedy"

# Adapter calibration descriptors measured on essence-wars 0.12.0 (Python 3.13.16, Windows x64).
# Reproduce / verify with:  python examples/essence_wars_stdio_server.py --calibrate
# Each entry: deck -> (mean_turns, seat_balanced_field_win_rate) over CALIBRATION_SEEDS x the 11 other real decks x 2 seats (264 games/deck; mirror games excluded).
CALIBRATION: Dict[str, Tuple[float, float]] = {
    "alpha_frenzy": (11.2273, 0.6136),
    "archon_burst": (16.3902, 0.6023),
    "architect_fortify": (18.1515, 0.3447),
    "artificer_tokens": (15.4356, 0.2159),
    "broodmother_pack": (16.0947, 0.2955),
    "deathmaster_assassin": (17.7992, 0.6667),
    "grove_regenerate": (14.2652, 0.6439),
    "plague_volatile": (21.2803, 0.5833),
    "sanctum_healer": (16.1061, 0.5152),
    "shadow_weaver": (16.1856, 0.3485),
    "sovereign_lifesteal": (15.7386, 0.6629),
    "vex_piercing": (16.4091, 0.5076),
}


def _load_engine():
    try:
        return importlib.import_module("essence_wars")
    except Exception as exc:  # pragma: no cover - depends on optional third-party package
        raise RuntimeError(
            "essence-wars is not importable in this Python environment. "
            "Install the pinned third-party engine with: python -m pip install \"essence-wars==0.12.0\" "
            f"(import error: {type(exc).__name__}: {exc})"
        ) from exc


def _engine_version() -> str:
    try:
        import importlib.metadata as md

        return md.version("essence-wars")
    except Exception:
        return "unknown"


def play_match(
    ew: Any,
    deck_p0: str,
    deck_p1: str,
    seed: int,
    game_mode: str = CALIBRATION_GAME_MODE,
    policy: str = CALIBRATION_POLICY,
    record_replay: bool = False,
    max_steps: int = 2000,
) -> Dict[str, Any]:
    """Play one real Essence-Wars match and return a `verideck.sim.v1` simulate reply."""
    if policy not in ("greedy", "random"):
        raise ValueError(f"unsupported policy {policy!r} (expected greedy|random)")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError(f"seed must be an int, got {seed!r}")
    if seed < 0:
        raise ValueError(f"seed must be >= 0 (verideck.sim.v1 seed minimum: 0), got {seed}")
    game = ew.PyGame(deck_p0, deck_p1, game_mode)
    game.reset(int(seed))
    action_fn = game.greedy_action if policy == "greedy" else game.random_action

    log: List[str] = []
    if record_replay:
        log.append(
            f"EssenceWars {_engine_version()} | mode={game_mode} | policy={policy} | "
            f"P0={deck_p0} vs P1={deck_p1} | seed={seed}"
        )

    steps = 0
    while not game.is_done() and steps < max_steps:
        action = int(action_fn())
        if record_replay:
            log.append(f"T{game.turn_number()} P{game.current_player()} action={action}")
        game.step(action)
        steps += 1

    infinite_loop = not game.is_done()
    r0 = float(game.get_reward(0))
    r1 = float(game.get_reward(1))
    if infinite_loop:
        winner = -1
    elif r0 > r1:
        winner = 0
    elif r1 > r0:
        winner = 1
    else:
        winner = -1
    turns = max(1, int(game.turn_number()))
    fast_otk = (not infinite_loop) and turns <= 5
    if record_replay:
        if winner == -1:
            log.append(f"Result: Draw/unfinished on turn {turns} (r0={r0}, r1={r1})")
        else:
            log.append(f"Result: P{winner} wins on turn {turns} (r0={r0}, r1={r1})")
    return {
        "winner": winner,
        "turns": turns,
        "fast_otk": bool(fast_otk),
        "infinite_loop": bool(infinite_loop),
        "replay_log": log if record_replay else [],
    }


def _calibrate_one(
    ew: Any,
    deck: str,
    seeds: Tuple[int, ...] = CALIBRATION_SEEDS,
    game_mode: str = CALIBRATION_GAME_MODE,
    policy: str = CALIBRATION_POLICY,
) -> Tuple[float, float]:
    """Measure one deck's descriptors against the 11 other real decks (both seats, all seeds).

    Mirror games (deck vs itself) are excluded so the win rate is a seat-balanced field win
    rate over 11 * len(seeds) * 2 = 264 non-mirror games per deck.
    """
    turns_sum = 0.0
    games = 0
    score = 0.0
    for opp in REAL_DECKS:
        if opp == deck:
            continue
        for seed in seeds:
            for seat in (0, 1):
                p0, p1 = (deck, opp) if seat == 0 else (opp, deck)
                out = play_match(ew, p0, p1, seed, game_mode=game_mode, policy=policy)
                w = out["winner"]
                turns_sum += out["turns"]
                games += 1
                if w == -1:
                    score += 0.5
                elif (w == 0) == (p0 == deck):
                    score += 1.0
    return (round(turns_sum / max(1, games), 4), round(score / max(1, games), 4))


def calibrate(
    ew: Any,
    seeds: Tuple[int, ...] = CALIBRATION_SEEDS,
    game_mode: str = CALIBRATION_GAME_MODE,
    policy: str = CALIBRATION_POLICY,
) -> Dict[str, Tuple[float, float]]:
    """Measure adapter descriptors over a full round-robin: mean turns + seat-balanced field WR."""
    return {
        d: _calibrate_one(ew, d, seeds=seeds, game_mode=game_mode, policy=policy)
        for d in REAL_DECKS
    }


def build_info_payload(engine_version: str, game_mode: str, policy: str) -> Dict[str, Any]:
    catalog = []
    for idx, deck in enumerate(REAL_DECKS):
        ax0, ax1 = CALIBRATION.get(deck, (0.0, 0.0))
        catalog.append({
            "id": idx,
            "name": deck,
            "cost": 1.0,  # unused for build_size=1 deck builds; kept for protocol uniformity
            "role": f"essence_wars_deck:{game_mode}:{policy}",
            "axes": [float(ax0), float(ax1)],
        })
    return {
        "protocol_version": SIM_PROTOCOL_VERSION,
        "capabilities": ["simulate_batch"],
        "name": f"EssenceWars_{engine_version}_{game_mode}_{policy}",
        "build_size": 1,
        "allow_duplicates": False,
        "max_copies": 1,
        "catalog": catalog,
    }


def _resolve_build(build: Any, arg_name: str) -> str:
    if not isinstance(build, list) or len(build) != 1:
        raise ValueError(f"{arg_name} must be a single-element list of catalog deck ids, got {build!r}")
    raw = build[0]
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"{arg_name}[0] must be an int deck id, got {raw!r}")
    if raw < 0 or raw >= len(REAL_DECKS):
        raise ValueError(f"{arg_name}[0]={raw} out of range 0..{len(REAL_DECKS) - 1}")
    return REAL_DECKS[raw]


def serve_stdio(game_mode: str, policy: str, max_steps: int, allow_other_version: bool) -> int:
    try:
        ew = _load_engine()
    except RuntimeError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    engine_version = _engine_version()
    if engine_version != PINNED_ENGINE_VERSION and not allow_other_version:
        sys.stderr.write(
            f"essence-wars version {engine_version!r} differs from the pinned/verified "
            f"{PINNED_ENGINE_VERSION!r}; pass --allow-other-version to proceed anyway "
            "(catalog calibration axes may be stale).\n"
        )
        return 2
    available = set(ew.list_decks())
    missing = [d for d in REAL_DECKS if d not in available]
    if missing:
        sys.stderr.write(f"essence-wars deck list is missing expected real decks: {missing}\n")
        return 2

    info_payload = build_info_payload(engine_version, game_mode, policy)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError("request must be a JSON object")
            op = req.get("op")
            if op == "info":
                reply: Dict[str, Any] = info_payload
            elif op == "simulate":
                deck_p0 = _resolve_build(req.get("build_p0"), "build_p0")
                deck_p1 = _resolve_build(req.get("build_p1"), "build_p1")
                raw_seed = resolve_request_seed(req)
                reply = play_match(
                    ew,
                    deck_p0,
                    deck_p1,
                    raw_seed,
                    game_mode=game_mode,
                    policy=policy,
                    record_replay=bool(req.get("record_replay", False)),
                    max_steps=max_steps,
                )
            elif op == "simulate_batch":
                matches = req.get("matches")
                if not isinstance(matches, list):
                    raise ValueError("simulate_batch requires a list 'matches'")
                results = []
                for m in matches:
                    if not isinstance(m, dict):
                        raise ValueError("simulate_batch matches entries must be JSON objects")
                    deck_p0 = _resolve_build(m.get("build_p0"), "build_p0")
                    deck_p1 = _resolve_build(m.get("build_p1"), "build_p1")
                    raw_seed = resolve_request_seed(m)
                    results.append(play_match(
                        ew,
                        deck_p0,
                        deck_p1,
                        raw_seed,
                        game_mode=game_mode,
                        policy=policy,
                        record_replay=bool(m.get("record_replay", False)),
                        max_steps=max_steps,
                    ))
                reply = {"results": results}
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


def run_self_test() -> int:
    try:
        ew = _load_engine()
    except RuntimeError as exc:
        print(f"[SKIP] {exc}")
        return 2
    engine_version = _engine_version()
    print(f"=== Essence-Wars {engine_version} JSON-Stdio Adapter Self-Test ===")

    if engine_version != PINNED_ENGINE_VERSION:
        print(f"[FAIL] engine version {engine_version} != pinned {PINNED_ENGINE_VERSION}")
        return 1

    # 1) Determinism: identical (decks, seed) -> identical reply, replay included.
    a = play_match(ew, "sovereign_lifesteal", "artificer_tokens", 12345, record_replay=True)
    b = play_match(ew, "sovereign_lifesteal", "artificer_tokens", 12345, record_replay=True)
    assert a == b, "non-deterministic replay for identical (decks, seed)"
    assert a["winner"] in (-1, 0, 1) and a["turns"] >= 1, f"bad outcome {a}"
    assert len(a["replay_log"]) > 4 and a["replay_log"][-1].startswith("Result:"), "missing replay log lines"
    print(f"[OK] determinism: sovereign_lifesteal vs artificer_tokens seed=12345 -> winner={a['winner']} turns={a['turns']} steps={len(a['replay_log'])}")

    # 2) Different seeds produce different games.
    c = play_match(ew, "sovereign_lifesteal", "artificer_tokens", 12346, record_replay=True)
    assert c != a, "seed had no effect"
    print(f"[OK] seed sensitivity: seed=12346 -> winner={c['winner']} turns={c['turns']}")

    # 2b) Negative seed is rejected (verideck.sim.v1 SimulateRequest.seed has minimum 0).
    try:
        play_match(ew, "sovereign_lifesteal", "artificer_tokens", -7)
        raise AssertionError("negative seed was not rejected")
    except ValueError:
        pass
    print("[OK] negative seed rejected (verideck.sim.v1 seed minimum: 0)")

    # 2c) seed_str wins over lossy float seed and preserves 63-bit precision exactly.
    big_seed_str = "5648426374100168515"
    parsed_seed = resolve_request_seed({"seed": 5648426374100168000, "seed_str": big_seed_str})
    assert parsed_seed == int(big_seed_str) and parsed_seed != 5648426374100168000, "seed_str must override float seed"
    assert resolve_request_seed({"seed": 12345}) == 12345, "int seed fallback broken"
    for bad in ({"seed_str": "12x"}, {"seed_str": 123}, {"seed": True}, {"seed": "123"}):
        try:
            resolve_request_seed(bad)
            raise AssertionError(f"invalid seed payload accepted: {bad}")
        except ValueError:
            pass
    try:
        play_match(ew, "sovereign_lifesteal", "artificer_tokens", resolve_request_seed({"seed_str": "-7"}))
        raise AssertionError("negative seed_str was not rejected by play_match")
    except ValueError:
        pass
    e_big = play_match(ew, "sovereign_lifesteal", "artificer_tokens", parsed_seed)
    e_big2 = play_match(ew, "sovereign_lifesteal", "artificer_tokens", parsed_seed)
    assert e_big == e_big2, "seed_str-resolved match non-deterministic"
    print(f"[OK] seed_str exactness: 63-bit '{big_seed_str}' parsed exactly (int seed fallback + 4 invalid payloads rejected)")

    # 2d) random policy determinism: identical (decks, seed) under --policy random is bit-identical.
    ra = play_match(ew, "sovereign_lifesteal", "artificer_tokens", 12345, policy="random", record_replay=True)
    rb = play_match(ew, "sovereign_lifesteal", "artificer_tokens", 12345, policy="random", record_replay=True)
    assert ra == rb, "random policy is non-deterministic for identical (decks, seed)"
    assert ra["winner"] in (-1, 0, 1) and ra["turns"] >= 1
    print(f"[OK] random policy determinism: seed=12345 -> winner={ra['winner']} turns={ra['turns']}")

    # 3) Both seats are playable (seat swap accepted, winner in valid domain).
    d = play_match(ew, "artificer_tokens", "sovereign_lifesteal", 12345)
    assert d["winner"] in (-1, 0, 1) and d["turns"] >= 1
    print(f"[OK] seat swap: artificer_tokens vs sovereign_lifesteal -> winner={d['winner']} turns={d['turns']}")

    # 4) Info payload contract.
    info = build_info_payload(engine_version, CALIBRATION_GAME_MODE, CALIBRATION_POLICY)
    assert info["protocol_version"] == SIM_PROTOCOL_VERSION
    assert info["build_size"] == 1 and info["allow_duplicates"] is False
    assert len(info["catalog"]) == len(REAL_DECKS) == 12
    assert [c["id"] for c in info["catalog"]] == list(range(12))
    assert all(len(c["axes"]) == 2 and all(isinstance(v, float) for v in c["axes"]) for c in info["catalog"])
    print(f"[OK] info payload: name={info['name']} catalog={len(info['catalog'])} build_size={info['build_size']}")

    # 5) game_mode is a real engine knob: essence_duel (default) vs attrition differ on a fixed probe.
    probe = ("sovereign_lifesteal", "vex_piercing", 1)
    duel = play_match(ew, probe[0], probe[1], probe[2], game_mode="essence_duel")
    attr = play_match(ew, probe[0], probe[1], probe[2], game_mode="attrition")
    assert duel != attr, "attrition mode unexpectedly identical to essence_duel on the probe"
    print(f"[OK] mode knob: essence_duel turns={duel['turns']} vs attrition turns={attr['turns']} on {probe}")

    # 6) Calibration table structure + one-deck exact reproduction (full table: run --calibrate, ~30s).
    assert len(CALIBRATION) == len(REAL_DECKS), "embedded CALIBRATION table incomplete"
    for k, (mt, wr) in CALIBRATION.items():
        assert 0.0 < mt < 40.0 and 0.0 < wr < 1.0, f"implausible calibration entry {k}: {(mt, wr)}"
    spot_deck = "alpha_frenzy"
    spot = _calibrate_one(ew, spot_deck)
    assert spot == CALIBRATION[spot_deck], f"calibration drift on {spot_deck}: embedded={CALIBRATION[spot_deck]} fresh={spot}"
    print(f"[OK] calibration spot-check {spot_deck}: embedded == fresh {spot} (full table: --calibrate)")

    print("[PASS] Essence-Wars JSON-Stdio adapter self-test passed.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="VeriDeck v6.2.0 Essence-Wars (third-party real engine) JSON-Stdio Adapter for verideck.sim.v1"
    )
    ap.add_argument("--serve", action="store_true", help="Run as persistent JSON-Lines stdin/stdout server")
    ap.add_argument(
        "--game-mode",
        choices=["essence_duel", "attrition"],
        default=CALIBRATION_GAME_MODE,
        help="Essence-Wars rule mode passed to PyGame(deck1, deck2, game_mode)",
    )
    ap.add_argument("--policy", choices=["greedy", "random"], default=CALIBRATION_POLICY, help="Built-in bot policy for both seats")
    ap.add_argument("--max-steps", type=int, default=2000, help="Step cap per match (capped match -> winner=-1, infinite_loop=true)")
    ap.add_argument("--allow-other-version", action="store_true", help="Allow a non-pinned essence-wars version")
    ap.add_argument("--calibrate", action="store_true", help="Recompute the calibration descriptor table and print it")
    ap.add_argument("--self-test", action="store_true", help="Run the fast adapter self-test")
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()
    if args.calibrate:
        ew = _load_engine()
        table = calibrate(ew)
        print(f"engine_version={_engine_version()} mode={CALIBRATION_GAME_MODE} policy={CALIBRATION_POLICY} seeds={CALIBRATION_SEEDS[0]}..{CALIBRATION_SEEDS[-1]}")
        print("CALIBRATION = {")
        for d in REAL_DECKS:
            print(f'    "{d}": ({table[d][0]:.4f}, {table[d][1]:.4f}),')
        print("}")
        drift = {k: (CALIBRATION.get(k), table[k]) for k in REAL_DECKS if CALIBRATION.get(k) != table[k]}
        print(f"embedded_table_matches_fresh={not drift}" + (f" drift={drift}" if drift else ""))
        return 0
    if args.serve:
        return serve_stdio(args.game_mode, args.policy, max(1, int(args.max_steps)), args.allow_other_version)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())