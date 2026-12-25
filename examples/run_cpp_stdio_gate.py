#!/usr/bin/env python3
"""
VeriDeck v3.7.1 Cross-Language C++20 External Game Engine Integration Demo & Multi-Worker IPC Benchmark.

Spawns the standalone compiled C++20 2D-lane tactical arena binary
(`examples/cpp_stdio_arena/arena_server.cpp`, compiled with ZERO VeriDeck headers)
via `SubprocessSimAdapter` / `SubprocessSimPool` (persistent JSON-Lines stdin/stdout pipes), and verifies:
  1. Single-worker vs. Multi-worker (`--workers`) JSON-Lines IPC throughput AND bit-for-bit determinism parity
  2. Clean no-op patch -> MUST PASS (exit 0, loss_delta=0)
  3. Planted backline synergy bug (Railgun Sniper + Chrono Tactician cooldown/armor-shred
     exploit) -> MUST FAIL (exit 2) with CRN Counterfactual Cross-Version Meta Break + Witness Replay
  4. Optional HTML diff report export compatible with `python/analyze_report.py`
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))

from external_sim_bridge import (  # noqa: E402
    BridgeConfig,
    SubprocessSimAdapter,
    SubprocessSimPool,
    run_external_patch_gate,
    save_gate_report,
)


def find_arena_binary(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit)
        if p.exists():
            return p.resolve()
        raise FileNotFoundError(f"Arena binary not found: {explicit}")
    candidates = [
        REPO_ROOT / "build" / "Release" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo",
    ]
    for c in candidates:
        if c.exists():
            return c.resolve()
    raise FileNotFoundError(
        "Could not find verideck_cpp_arena_demo binary; build with CMake or pass --bin <path>."
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v3.7.1 Cross-Language C++20 Arena Bridge Demo")
    ap.add_argument("--bin", default=None, help="Path to compiled verideck_cpp_arena_demo binary")
    ap.add_argument("--seed", type=int, default=34001)
    ap.add_argument("--workers", type=int, default=4, help="SubprocessSimPool worker count (>=1)")
    ap.add_argument("--ipc-bench-matches", type=int, default=1000)
    ap.add_argument("--out-json", default=None, help="Optional output JSON for broken-patch report")
    args = ap.parse_args()
    workers = max(1, int(args.workers))

    binary = str(find_arena_binary(args.bin))
    base_cmd = [binary, "--label", "CppArena_v1.0", "--sniper-chrono-mult", "1.05"]
    clean_cmd = [binary, "--label", "CppArena_v1.0_noop", "--sniper-chrono-mult", "1.05"]
    bug_cmd = [binary, "--label", "CppArena_v1.1_exploit", "--sniper-chrono-mult", "2.35"]

    # 1. Measure raw 1-worker vs N-worker persistent JSON-Lines IPC throughput + bit-for-bit parity
    with SubprocessSimAdapter(base_cmd, rpc_timeout_sec=15.0) as bench_sim:
        rng = random.Random(args.seed)
        reqs = [
            (bench_sim.sample_build(rng), bench_sim.sample_build(rng), args.seed + i, False)
            for i in range(args.ipc_bench_matches)
        ]
        t0 = time.perf_counter()
        outs_1w = bench_sim.simulate_batch(reqs)
        dt_1w = max(1e-6, time.perf_counter() - t0)
        mps_1w = args.ipc_bench_matches / dt_1w
    for out in outs_1w:
        assert out.winner in (-1, 0, 1)

    if workers > 1:
        with SubprocessSimPool(base_cmd, num_workers=workers, rpc_timeout_sec=15.0) as pool_sim:
            t0 = time.perf_counter()
            outs_nw = pool_sim.simulate_batch(reqs)
            dt_nw = max(1e-6, time.perf_counter() - t0)
            mps_nw = args.ipc_bench_matches / dt_nw
        assert [(o.winner, o.turns, o.fast_otk, o.infinite_loop) for o in outs_1w] == [
            (o.winner, o.turns, o.fast_otk, o.infinite_loop) for o in outs_nw
        ], "Determinism mismatch between 1-worker SubprocessSimAdapter and SubprocessSimPool!"
        print(
            f"[1/3 C++20 JSON-Lines IPC Throughput] 1w={mps_1w:,.0f} m/s ({dt_1w:.3f}s) | "
            f"{workers}w={mps_nw:,.0f} m/s ({dt_nw:.3f}s, {dt_1w/dt_nw:.2f}x) | parity=100% EXACT"
        )
    else:
        print(
            f"[1/3 C++20 JSON-Lines IPC Throughput] {args.ipc_bench_matches} matches in "
            f"{dt_1w:.3f}s ({mps_1w:,.0f} matches/sec)"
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
        adaptive_stage2a=True,
        holdout_pairs=16,
        seed=args.seed,
    )

    # 2. Clean No-Op Patch -> MUST PASS
    with SubprocessSimPool(base_cmd, num_workers=workers) as base_sim, SubprocessSimPool(clean_cmd, num_workers=workers) as clean_sim:
        r_clean = run_external_patch_gate(base_sim, clean_sim, cfg=cfg, patch_label="cpp_arena_noop")
    print(
        f"[2/3 C++20 Arena Clean No-Op] gate_passed={r_clean['gate_passed']} | "
        f"loss_delta={r_clean['loss_delta']:+.4f} | "
        f"exploit={r_clean['patched']['exploitability']*100:.1f}% | "
        f"elapsed={r_clean['elapsed_s']:.2f}s (workers={workers})"
    )
    if not r_clean["gate_passed"] or abs(r_clean["loss_delta"]) > 1e-9:
        print("[FAIL] Clean no-op patch failed or drifted!")
        return 1

    # 3. Planted Backline Synergy Exploit -> MUST FAIL with Cross-Version Counterfactual & Witness
    with SubprocessSimPool(base_cmd, num_workers=workers) as base_sim, SubprocessSimPool(bug_cmd, num_workers=workers) as bug_sim:
        r_bug = run_external_patch_gate(base_sim, bug_sim, cfg=cfg, patch_label="cpp_arena_sniper_chrono_bug")
    cv = r_bug["cross_version"]
    wit = r_bug["patched"]["witness"]
    print(
        f"[3/3 C++20 Arena Planted Exploit] gate_passed={r_bug['gate_passed']} | "
        f"loss_delta={r_bug['loss_delta']:+.4f} | "
        f"cross_ver={cv['br_wr']*100:.1f}% vs {cv['base_wr']*100:.1f}% base "
        f"({cv['causal_delta']*100:+.1f}% causal, z={cv['diff_z']:.2f}) | "
        f"elapsed={r_bug['elapsed_s']:.2f}s"
    )
    print(f"    Reasons={r_bug['gate_reasons']}")
    print(
        f"    Dominant Build={cv['deck']} | Witness seed={wit['seed_str']} "
        f"| turns={wit['turns']} | events={len(wit['replay_log'])}"
    )
    if r_bug["gate_passed"]:
        print("[FAIL] Planted C++20 arena synergy exploit escaped the gate!")
        return 1

    if args.out_json:
        save_gate_report(r_bug, args.out_json)
        print(f"[Output] Saved C++20 arena gate report to {args.out_json}")
    print("[PASS] Cross-language compiled C++20 arena <-> VeriDeck SubprocessSimAdapter verified!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
