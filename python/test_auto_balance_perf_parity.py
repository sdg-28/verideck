#!/usr/bin/env python3
"""
Perf-parity tests for the optimized `external_auto_balance.py`.

The performance optimizations (persistent pool reuse + Stage-1 evaluation cache) must
NOT change any statistical output. These tests re-run the optimized balancer with the
same fixed seeds/parameters and compare the resulting result dictionaries against the
pristine pre-optimization outputs saved under `build/perf_baseline/` (produced by
`benchmarks/run_auto_balance_speedup.py`).

Comparison policy (bit-for-bit except explicit non-statistical fields):
  * Excluded keys (non-statistical, run/release-varying):
      - `elapsed_s`  — wall-clock seconds (top level and inside the gate report).
      - `version` / `bridge_version` / `verideck_version` — release version strings;
        the frozen v5.2.0 baseline legitimately reports 5.2.0 while the current tree reports
        6.1.0. They are not statistical outputs.
  * All other fields are compared with exact equality: numbers use `==` (exact float
    equality), types must match, list order must match (traversal/RNG order preserved).
  * Seeds (`train_seed`/`holdout_seed`/`final_seed`/`seed`/`seed_str`) are fixed inputs
    and are compared, not excluded.

Run:
  python python/test_auto_balance_perf_parity.py
  pytest python/test_auto_balance_perf_parity.py -v

If the baseline JSONs are absent (e.g. a clean checkout before the benchmark was run),
the baseline-parity tests are reported as SKIP; the determinism test always runs.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent
BASELINE_DIR = ROOT / "build" / "perf_baseline"
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))

# Keys whose value is a run-varying / release-varying, non-statistical field.
EXCLUDE_KEYS = frozenset({"elapsed_s", "version", "bridge_version", "verideck_version"})

FAILS: List[str] = []
PASS_COUNT = 0
SKIP_COUNT = 0


def check(cond: bool, msg: str) -> None:
    global PASS_COUNT
    if cond:
        PASS_COUNT += 1
    else:
        FAILS.append(msg)


def _load_after_module() -> Any:
    spec = importlib.util.spec_from_file_location("eab_parity_after", PY_DIR / "external_auto_balance.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["eab_parity_after"] = mod
    spec.loader.exec_module(mod)
    return mod


def _normalize(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _normalize(v) for k, v in node.items() if k not in EXCLUDE_KEYS}
    if isinstance(node, list):
        return [_normalize(v) for v in node]
    return node


def _diff(a: Any, b: Any, path: str = "$") -> tuple[List[str], List[str]]:
    """Return (fatal errors, expected schema additions).

    Fields present in the baseline but missing in the optimized output are fatal.
    Fields present only in the optimized output are v6 bridge report schema additions
    (diagnostic threshold/scope/boolean fields under `final_gate_report`), not statistical
    changes, and are recorded separately rather than counted as parity errors.
    """
    errs: List[str] = []
    additions: List[str] = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) - set(b)):
            errs.append(f"{path}.{k}: missing in optimized output")
        for k in sorted(set(b) - set(a)):
            additions.append(f"{path}.{k}")
        for k in sorted(set(a) & set(b)):
            e, ad = _diff(a[k], b[k], f"{path}.{k}")
            errs += e
            additions += ad
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            errs.append(f"{path}: list length {len(a)} != {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            e, ad = _diff(x, y, f"{path}[{i}]")
            errs += e
            additions += ad
    elif type(a) is not type(b):
        errs.append(f"{path}: type {type(a).__name__} != {type(b).__name__}")
    elif a != b:
        errs.append(f"{path}: {a!r} != {b!r}")
    return errs, additions


def _mock_workload(mod: Any) -> Dict[str, Any]:
    mock = str(ROOT / "examples" / "mock_stdio_combat_server.py")
    return mod.run_external_auto_balance(
        f'"{sys.executable}" "{mock}" --serve --label MockArena --chrono-mult {{chrono_mult}}',
        [mod.parse_param_spec("chrono_mult:float:0.8:2.6:2.40")],
        reference_cmd=[sys.executable, mock, "--serve", "--label", "MockArena_ref", "--chrono-mult", "1.05"],
        workers=4, es_generations=3, es_lambda=6, pareto_verify_k=3,
        train_pop=16, train_gens=5, holdout_pop=18, holdout_gens=6,
        holdout_pairs=16, verbose=False,
    )


def _cpp_workload(mod: Any) -> Dict[str, Any]:
    arena = str(ROOT / "build" / "verideck_cpp_arena_demo.exe")
    if not Path(arena).exists():
        raise FileNotFoundError(f"arena binary not found: {arena}")
    return mod.run_external_auto_balance(
        f'"{arena}" --label CppArena_Tuned '
        f'--sniper-chrono-mult {{sniper_chrono_mult}} --p0-speed-bonus {{p0_speed_bonus}}',
        [
            mod.parse_param_spec("sniper_chrono_mult:float:1.0:2.5:2.35"),
            mod.parse_param_spec("p0_speed_bonus:float:-0.2:0.5:0.35"),
        ],
        reference_cmd=[arena, "--label", "CppArena_v1.0", "--sniper-chrono-mult", "1.05", "--p0-speed-bonus", "0.0"],
        workers=4, es_generations=3, es_lambda=6, pareto_verify_k=3,
        train_pop=16, train_gens=5, holdout_pop=18, holdout_gens=6,
        holdout_pairs=16, verbose=False,
    )


def _baseline(tag: str) -> Optional[Dict[str, Any]]:
    path = BASELINE_DIR / f"{tag}_result.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def test_mock_parity_against_baseline() -> None:
    """Optimized mock workload output must match saved baseline bit-for-bit."""
    baseline = _baseline("mock")
    if baseline is None:
        global SKIP_COUNT
        SKIP_COUNT += 1
        print("[SKIP] mock baseline JSON missing; run benchmarks/run_auto_balance_speedup.py first")
        return
    mod = _load_after_module()
    res = _mock_workload(mod)
    errs, additions = _diff(_normalize(baseline), _normalize(res))
    check(not errs, "mock workload parity: " + "; ".join(errs[:10]))


def test_cpp_parity_against_baseline() -> None:
    """Optimized C++ arena workload output must match saved baseline bit-for-bit."""
    baseline = _baseline("cpp")
    if baseline is None:
        global SKIP_COUNT
        SKIP_COUNT += 1
        print("[SKIP] cpp baseline JSON missing; run benchmarks/run_auto_balance_speedup.py first")
        return
    arena = ROOT / "build" / "verideck_cpp_arena_demo.exe"
    if not arena.exists():
        SKIP_COUNT += 1
        print("[SKIP] C++ arena binary absent; skipping cpp parity")
        return
    mod = _load_after_module()
    res = _cpp_workload(mod)
    errs, additions = _diff(_normalize(baseline), _normalize(res))
    check(not errs, "cpp workload parity: " + "; ".join(errs[:10]))


def test_optimized_determinism_two_runs() -> None:
    """Two consecutive optimized runs must produce identical statistics (reproducibility)."""
    mod = _load_after_module()
    first = _mock_workload(mod)
    second = _mock_workload(mod)
    errs, _ = _diff(_normalize(first), _normalize(second))
    check(not errs, "optimized determinism: " + "; ".join(errs[:10]))


def main() -> int:
    tests = [
        test_mock_parity_against_baseline,
        test_cpp_parity_against_baseline,
        test_optimized_determinism_two_runs,
    ]
    for t in tests:
        t()
    print(f"[parity] pass={PASS_COUNT} skip={SKIP_COUNT} fail={len(FAILS)}")
    for f in FAILS:
        print(f"  [FAIL] {f}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
