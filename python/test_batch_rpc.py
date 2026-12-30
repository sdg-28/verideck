#!/usr/bin/env python3
"""v6.2.0 batch JSON-Lines RPC contract tests.

Covers:
- capability negotiation and legacy fallback (single simulate RPCs only)
- batch request wire contract, ordering, seed_str/replay_log preservation
- sub-batch cap (64) and malformed response rejection
- pool 1-worker vs multi-worker batch dispatch and fallback
- shipped C++ arena and mock server batch == single equality
- schema declares capabilities + SimulateBatchResponse
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

from external_sim_bridge import SubprocessSimAdapter, SubprocessSimPool  # noqa: E402

SERVER_SRC = r'''
import argparse, json, sys

ap = argparse.ArgumentParser()
ap.add_argument("--log", required=True)
ap.add_argument("--caps", type=int, default=0)
ap.add_argument("--mode", default="ok")
args = ap.parse_args()

CATALOG = [{"id": i, "name": f"U{i}", "cost": 1.0, "role": "dps", "axes": [float(i), 0.0]} for i in range(4)]

def simulate(m):
    seed = int(m.get("seed_str", m.get("seed", 1)))
    if "seed" in m and int(m["seed"]) != seed:
        raise ValueError("seed/seed_str mismatch")
    return {
        "winner": (-1, 0, 1)[seed % 3],
        "turns": (seed % 7) + 1,
        "fast_otk": False,
        "infinite_loop": False,
        "replay_log": [f"seed:{seed}"] if m.get("record_replay") else [],
    }

def log(line):
    import os
    with open(args.log + "." + str(os.getpid()), "a", encoding="utf-8") as f:
        f.write(line + "\n")

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    req = json.loads(line)
    op = req.get("op")
    if op == "info":
        resp = {
            "protocol_version": "verideck.sim.v1",
            "name": "BatchTestServer",
            "build_size": 2,
            "allow_duplicates": False,
            "max_copies": 1,
            "catalog": CATALOG,
        }
        if args.caps:
            resp["capabilities"] = ["simulate_batch"]
    elif op == "simulate":
        log("single")
        resp = simulate(req)
    elif op == "simulate_batch":
        ms = req.get("matches", [])
        log(f"batch:{len(ms)}")
        results = [simulate(m) for m in ms]
        if args.mode == "wrong_len":
            resp = {"results": results[:-1]}
        elif args.mode == "error_result":
            resp = {"results": [{"error": "boom"}] + results[1:]}
        elif args.mode == "bad_winner":
            resp = {"results": [{"winner": 7, "turns": 1}] + results[1:]}
        elif args.mode == "not_list":
            resp = {"results": "nope"}
        else:
            resp = {"results": results}
    elif op == "quit":
        break
    else:
        resp = {"error": f"unknown op: {op}"}
    sys.stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
    sys.stdout.flush()
'''


def run_checks() -> tuple[int, int]:
    passed = 0
    failed = 0

    def check(cond: bool, msg: str) -> None:
        nonlocal passed, failed
        if cond:
            passed += 1
        else:
            failed += 1
            print(f"[FAIL] {msg}")

    def read_log(p: Path):
        lines = []
        for f in sorted(p.parent.glob(p.name + ".*")):
            lines.extend(ln.strip() for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip())
        if not lines and p.exists():
            lines = [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        return lines

    reqs = [((0, 1), (2, 3), 1000 + i, (i % 2 == 1)) for i in range(10)]
    with tempfile.TemporaryDirectory(prefix="vd_batch_rpc_") as td:
        td_path = Path(td)
        server = td_path / "test_server.py"

        def make_server(name: str, caps: int = 0, mode: str = "ok"):
            src = td_path / name
            src.write_text(SERVER_SRC, encoding="utf-8")
            return src

        # ---- legacy adapter (no capability): must use single RPC path, never batch
        legacy = make_server("legacy_server.py")
        log_legacy = td_path / "legacy.log"
        cmd = [sys.executable, str(legacy), "--log", str(log_legacy), "--caps", "0"]
        with SubprocessSimAdapter(cmd) as a:
            check(a.capabilities == [] and not a.supports_simulate_batch, "legacy adapter has no capabilities")
            out_legacy = a.simulate_batch(reqs)
        lines = read_log(log_legacy)
        check(len(out_legacy) == len(reqs), "legacy fallback preserves result count")
        check(lines.count("single") == len(reqs) and not any(x.startswith("batch:") for x in lines),
              "legacy adapter sends only per-match simulate RPCs")

        # ---- batch-capable adapter: one batch RPC, order/replay preserved
        srv = make_server("batch_server.py")
        log_batch = td_path / "batch.log"
        cmd = [sys.executable, str(srv), "--log", str(log_batch), "--caps", "1"]
        with SubprocessSimAdapter(cmd) as a:
            check(a.capabilities == ["simulate_batch"] and a.supports_simulate_batch, "batch capability parsed")
            out_batch = a.simulate_batch(reqs)
            check(a.simulate_batch([]) == [], "empty simulate_batch returns [] without RPC")
        lines = read_log(log_batch)
        check(lines == [f"batch:{len(reqs)}"], "capability adapter sends exactly one simulate_batch RPC")
        check([o.winner for o in out_batch] == [(-1, 0, 1)[(1000 + i) % 3] for i in range(len(reqs))],
              "batch result order matches input request order")
        check(all((o.replay_log == [f"seed:{1000 + i}"]) == (i % 2 == 1)
                  for i, o in enumerate(out_batch)), "batch replay_log flags preserved")

        # ---- sub-batch cap 64: 130 requests -> 64 + 64 + 2
        log_cap = td_path / "cap.log"
        cmd_cap = [sys.executable, str(srv), "--log", str(log_cap), "--caps", "1"]
        with SubprocessSimAdapter(cmd_cap) as a:
            big = [((0, 1), (2, 3), 5000 + i, False) for i in range(130)]
            out_big = a.simulate_batch(big)
        check(len(out_big) == 130, "130-request batch returns 130 outcomes")
        check(read_log(log_cap) == ["batch:64", "batch:64", "batch:2"],
              "batch RPC splits at BATCH_MAX_MATCHES=64")

        # ---- malformed batch responses must raise structured RuntimeError
        for mode in ("wrong_len", "error_result", "bad_winner", "not_list"):
            bad_src = make_server(f"bad_{mode}.py")
            bad_log = td_path / f"bad_{mode}.log"
            bcmd = [sys.executable, str(bad_src), "--log", str(bad_log), "--caps", "1", "--mode", mode]
            raised = False
            try:
                with SubprocessSimAdapter(bcmd) as a:
                    a.simulate_batch(reqs[:2])
            except RuntimeError:
                raised = True
            check(raised, f"malformed batch response mode={mode} raises RuntimeError")

        # ---- pool fallback (legacy): all singles
        log_pool_legacy = td_path / "pool_legacy.log"
        pcmd = [sys.executable, str(legacy), "--log", str(log_pool_legacy), "--caps", "0"]
        with SubprocessSimPool(pcmd, num_workers=2) as p:
            check(p.capabilities == [] and not p.supports_simulate_batch, "legacy pool has no batch capability")
            out_pl = p.simulate_batch(reqs[:6])
        check(len(out_pl) == 6, "legacy pool returns all outcomes")
        check(read_log(log_pool_legacy).count("single") == 6
              and not any(x.startswith("batch:") for x in read_log(log_pool_legacy)),
              "legacy pool dispatches only single RPCs")

        # ---- pool batch (2 workers): chunks are 3+3, each worker one batch RPC
        log_pool_batch = td_path / "pool_batch.log"
        bcmd = [sys.executable, str(srv), "--log", str(log_pool_batch), "--caps", "1"]
        with SubprocessSimPool(bcmd, num_workers=2) as p:
            check(p.supports_simulate_batch, "pool advertises batch capability")
            out_pb = p.simulate_batch(reqs[:6])
        check(len(out_pb) == 6, "batch pool returns all outcomes")
        check(sorted(read_log(log_pool_batch)) == ["batch:3", "batch:3"],
              "2-worker pool sends one batch RPC per worker chunk")
        with SubprocessSimAdapter(bcmd) as a:
            out_single_worker = a.simulate_batch(reqs[:6])
        check(out_single_worker == out_pb, "pool 2-worker output equals single-worker batch output")
        # ---- pool 1-worker batch path
        log_pool_1w = td_path / "pool_1w.log"
        bcmd1 = [sys.executable, str(srv), "--log", str(log_pool_1w), "--caps", "1"]
        with SubprocessSimPool(bcmd1, num_workers=1) as p:
            out_1w = p.simulate_batch(reqs[:6])
        check(read_log(log_pool_1w) == ["batch:6"], "1-worker pool uses one batch RPC")
        check(out_1w == out_pb, "1-worker pool output equals 2-worker pool output")

        # ---- m4 stress: 20 repeated pool calls must stay stable (legacy + batch)
        log_stress_legacy = td_path / "stress_legacy.log"
        scmd_legacy = [sys.executable, str(legacy), "--log", str(log_stress_legacy), "--caps", "0"]
        with SubprocessSimPool(scmd_legacy, num_workers=2) as p:
            base_l = p.simulate_batch(reqs[:6])
            stable_l = all(p.simulate_batch(reqs[:6]) == base_l for _ in range(19))
        lines_sl = read_log(log_stress_legacy)
        check(stable_l, "legacy pool 20 repeated calls stable")
        check(lines_sl.count("single") == 20 * 6 and not any(x.startswith("batch:") for x in lines_sl),
              "legacy pool 20 repeated calls use 120 single RPCs only")
        log_stress_batch = td_path / "stress_batch.log"
        scmd_batch = [sys.executable, str(srv), "--log", str(log_stress_batch), "--caps", "1"]
        with SubprocessSimPool(scmd_batch, num_workers=2) as p:
            base_b = p.simulate_batch(reqs[:6])
            stable_b = all(p.simulate_batch(reqs[:6]) == base_b for _ in range(19))
        lines_sb = read_log(log_stress_batch)
        check(stable_b and base_b == base_l, "batch pool 20 repeated calls stable and equal to legacy output")
        check(lines_sb.count("batch:3") == 20 * 2 and "single" not in lines_sb,
              "batch pool 20 repeated calls use 40 batch RPCs (2 workers x 20)")

        # ---- schema static checks
        schema = json.loads((ROOT / "docs" / "schemas" / "verideck.sim.v1.schema.json").read_text(encoding="utf-8"))
        defs = schema.get("$defs", {})
        check("SimulateBatchResponse" in defs, "schema defines SimulateBatchResponse")
        check(defs.get("SimulateBatchResponse", {}).get("properties", {}).get("results", {}).get("items", {}).get("$ref")
              == "#/$defs/SimulateResponse", "SimulateBatchResponse.results references SimulateResponse")
        info_props = defs.get("InfoResponse", {}).get("properties", {})
        check("capabilities" in info_props and info_props["capabilities"].get("type") == "array",
              "InfoResponse schema defines capabilities array")

    # ---- shipped C++ arena: single == batch and 4w == 1w
    arena = ROOT / "build" / "verideck_cpp_arena_demo.exe"
    if not arena.exists():
        arena = ROOT / "build" / "verideck_cpp_arena_demo"
    if arena.exists():
        cpp_reqs = [
            ((0, 3, 6, 11), (1, 4, 7, 12), 100 + i, i % 2 == 1) for i in range(8)
        ] + [((0, 3, 6, 11), (1, 4, 7, 12), (1 << 53) + 1, True)]
        with SubprocessSimAdapter([str(arena)]) as a:
            check(a.supports_simulate_batch, "C++ arena advertises simulate_batch")
            cpp_batch = a.simulate_batch(cpp_reqs)
            cpp_single = [a.simulate_match(b0, b1, s, record_replay=r) for b0, b1, s, r in cpp_reqs]
        check(cpp_batch == cpp_single, "C++ arena batch == single (winner/turns/replay_log exact)")
        check(cpp_batch[-1].replay_log, "C++ arena batch handles large seed + replay_log")
        with SubprocessSimPool([str(arena)], num_workers=4) as p:
            cpp_4w = p.simulate_batch(cpp_reqs[:6])
        check(cpp_4w == cpp_batch[:6], "C++ arena 4-worker pool == batch single-worker")
        # m5 raw parser robustness: empty matches, escaped quote/brace inside string, large seed, wrong type no-crash
        raw_lines = [
            json.dumps({"op": "simulate_batch", "matches": []}),
            json.dumps({"op": "simulate_batch", "matches": [
                {"build_p0": [0, 3, 6, 11], "build_p1": [1, 4, 7, 12], "seed": (1 << 53) + 1,
                 "record_replay": True, "note": 'a"b}c{ escaped'}]}, ensure_ascii=False),
            json.dumps({"op": "simulate_batch", "matches": [
                {"build_p0": [0, 1], "build_p1": [2, 3], "seed": 9, "record_replay": False}]}),
            json.dumps({"op": "quit"}),
        ]
        proc = subprocess.run(
            [str(arena)], input="\n".join(raw_lines) + "\n", text=True,
            capture_output=True, timeout=20, encoding="utf-8", errors="replace",
        )
        check(proc.returncode == 0, "C++ arena raw parser stress exits 0")
        out_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        parsed_ok = True
        try:
            r0 = json.loads(out_lines[0])
            r1 = json.loads(out_lines[1])
            r2 = json.loads(out_lines[2])
            parsed_ok = (r0.get("results") == [] and len(r1.get("results", [])) == 1
                         and r1["results"][0].get("replay_log")
                         and len(r2.get("results", [])) == 1)
        except Exception:
            parsed_ok = False
        check(parsed_ok, "C++ arena batch parser handles empty matches, escapes, large seed, wrong types")
    else:
        print("[SKIP] C++ arena binary not built; skipping C++ batch check")

    # ---- shipped mock stdio server
    mock = ROOT / "examples" / "mock_stdio_combat_server.py"
    if mock.exists():
        mock_cmd = [sys.executable, str(mock), "--serve"]
        mock_reqs = [((0, 1, 2, 3), (4, 5, 6, 7), 300 + i, i % 2 == 1) for i in range(6)]
        with SubprocessSimAdapter(mock_cmd) as a:
            check(a.supports_simulate_batch, "mock server advertises simulate_batch")
            m_batch = a.simulate_batch(mock_reqs)
            m_single = [a.simulate_match(b0, b1, s, record_replay=r) for b0, b1, s, r in mock_reqs]
        check(m_batch == m_single, "mock server batch == single")
        # w1-1/w1-3/w1-6: mock server seed_str precedence + malformed batch returns error frame and survives
        big = 5648426374100168515
        raw_mock = [
            json.dumps({"op": "simulate_batch", "matches": [{"build_p0": [0, 1, 2, 3]}]}),
            json.dumps({"op": "simulate_batch", "matches": [
                {"build_p0": [0, 1, 2, 3], "build_p1": [4, 5, 6, 7], "seed": 1,
                 "seed_str": str(big), "record_replay": True}]}),
            json.dumps({"op": "simulate_batch", "matches": [
                {"build_p0": [0, 1, 2, 3], "build_p1": [4, 5, 6, 7], "seed": big,
                 "record_replay": True}]}),
            json.dumps({"op": "info"}),
            json.dumps({"op": "quit"}),
        ]
        mp = subprocess.run(
            mock_cmd, input="\n".join(raw_mock) + "\n", text=True,
            capture_output=True, timeout=30, encoding="utf-8", errors="replace",
        )
        mo = [json.loads(ln) for ln in mp.stdout.splitlines() if ln.strip()]
        check(mp.returncode == 0 and len(mo) == 4 and "error" in mo[0],
              "mock malformed batch entry returns error frame without crashing")
        check(mo[1].get("results") == mo[2].get("results") and bool(mo[1]["results"][0].get("replay_log")),
              "mock seed_str wins over lossy numeric seed (big seed exact parity)")
        check("simulate_batch" in mo[3].get("capabilities", []),
              "mock server still serves info after malformed batch request")

    return passed, failed


def main() -> int:
    try:
        passed, failed = run_checks()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(f"[FAIL] batch rpc tests crashed: {type(exc).__name__}: {exc}")
        return 1
    if failed:
        print(f"[FAIL] batch rpc tests: {passed} checks passed, {failed} failed")
        return 1
    print(f"[PASS] batch rpc tests: {passed} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
