#!/usr/bin/env python3
"""
VeriDeck end-to-end speedup benchmark: frozen HEAD v5.2.0 baseline vs current v6.2.0 tree.

**Baseline isolation.** The "before" phase runs the pristine `git show HEAD` copies of
`external_auto_balance.py`, `external_sim_bridge.py`, `pr_comment.py` frozen under
`build/perf_baseline/before_pkg/`, in an isolated subprocess whose `PYTHONPATH` puts that
package first. The runner pre-imports the bridge before auto_balance so the working-tree
bridge cannot shadow the baseline copy; `esb.__file__` is recorded and checked. The
"after" phase runs the current `python/` working tree the same way.

Because both phases run their own bridge, the before/after comparison captures the full
end-to-end delta (baseline serial pool spawn + v5.2.0 auto-balancer vs current parallel
pool spawn + persistent pool cache / evaluation cache + any v6 statistical-layer changes).
Statistical parity is asserted separately in `test_auto_balance_perf_parity.py`.

Usage:
  python benchmarks/run_auto_balance_speedup.py --reps 3
  python benchmarks/run_auto_balance_speedup.py --workloads mock
  python benchmarks/run_auto_balance_speedup.py --micro-pool-reps 5
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_DIR = REPO_ROOT / "python"
BASELINE_DIR = REPO_ROOT / "build" / "perf_baseline"
BEFORE_PKG = BASELINE_DIR / "before_pkg"
RUNNER = BASELINE_DIR / "phase_runner.py"

BEFORE_FILES = {
    "external_auto_balance.py": "python/external_auto_balance.py",
    "external_sim_bridge.py": "python/external_sim_bridge.py",
    "pr_comment.py": "python/pr_comment.py",
}

EXCLUDE_KEYS = frozenset({"elapsed_s"})


def ensure_before_pkg() -> None:
    """Freeze the HEAD baseline package from git if it is not already present."""
    BEFORE_PKG.mkdir(parents=True, exist_ok=True)
    missing = [name for name in BEFORE_FILES if not (BEFORE_PKG / name).exists()]
    if not missing:
        return
    for name, rel in BEFORE_FILES.items():
        out = BEFORE_PKG / name
        with out.open("w", encoding="utf-8", newline="\n") as fh:
            subprocess.run(
                ["git", "show", f"HEAD:{rel}"],
                cwd=REPO_ROOT, check=True, capture_output=True, text=True, stdout=fh,
            )
    print(f"[before_pkg] frozen HEAD baseline into {BEFORE_PKG}")


def _env(phase: str) -> Dict[str, str]:
    env = dict(os.environ)
    if phase == "before":
        env["PYTHONPATH"] = os.pathsep.join([str(BEFORE_PKG), str(PY_DIR)])
    else:
        env["PYTHONPATH"] = str(PY_DIR)
    return env


def _run_phase(
    phase: str, mode: str, workload: str, workers: int, reps: int, tag: str
) -> Dict[str, Any]:
    out_path = BASELINE_DIR / f"{tag}_{phase}.json"
    cmd = [
        sys.executable, str(RUNNER),
        "--mode", mode, "--workload", workload,
        "--out", str(out_path), "--workers", str(workers), "--reps", str(reps),
    ]
    proc = subprocess.run(cmd, env=_env(phase), capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(
            f"{phase} {mode}/{workload} failed (rc={proc.returncode})\n"
            f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
        )
    data = json.loads(out_path.read_text(encoding="utf-8"))
    expect_dir = BEFORE_PKG if phase == "before" else PY_DIR
    if not Path(data["esb_file"]).resolve().is_relative_to(expect_dir.resolve()):
        raise RuntimeError(
            f"{phase}: bridge loaded from {data['esb_file']}, expected under {expect_dir}"
        )
    return data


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
    (diagnostic threshold/scope/boolean fields), not statistical changes, and are
    recorded separately rather than counted as parity errors.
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


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="End-to-end before/after auto-balancer benchmark")
    ap.add_argument("--reps", type=int, default=3, help="E2E repetitions per phase (median)")
    ap.add_argument("--micro-pool-reps", type=int, default=5, help="Pool-construction micro reps")
    ap.add_argument("--workloads", default="mock,cpp", help="Comma-separated subset of mock,cpp")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)

    ensure_before_pkg()
    workloads = [w.strip() for w in args.workloads.split(",") if w.strip()]
    summary_path = BASELINE_DIR / "speedup_summary.json"
    summary: Dict[str, Any] = {
        "reps": args.reps, "workers": args.workers, "e2e": {}, "micro_pool": {},
    }
    if summary_path.exists():
        try:
            prev = json.loads(summary_path.read_text(encoding="utf-8"))
            summary["e2e"] = prev.get("e2e", {})
            summary["micro_pool"] = prev.get("micro_pool", {})
        except Exception:
            pass

    for wl in workloads:
        before_times: List[float] = []
        after_times: List[float] = []
        before_res: Any = None
        after_res: Any = None
        for _ in range(args.reps):
            before = _run_phase("before", "e2e", wl, args.workers, args.reps, wl)
            after = _run_phase("after", "e2e", wl, args.workers, args.reps, wl)
            before_times.append(before["elapsed_s"])
            after_times.append(after["elapsed_s"])
            before_res, after_res = before["result"], after["result"]

        before_med = statistics.median(before_times)
        after_med = statistics.median(after_times)
        speedup = round(before_med / max(1e-9, after_med), 3)
        errs, additions = _diff(_normalize(before_res), _normalize(after_res))

        (BASELINE_DIR / f"{wl}_result.json").write_text(
            json.dumps(before_res, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
        (BASELINE_DIR / f"{wl}_after_result.json").write_text(
            json.dumps(after_res, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )

        summary["e2e"][wl] = {
            "before_times_s": before_times,
            "after_times_s": after_times,
            "before_median_s": round(before_med, 3),
            "after_median_s": round(after_med, 3),
            "speedup": speedup,
            "parity_diffs": len(errs),
            "parity_errors": errs[:10],
            "schema_additions": additions,
            "before_esb": before["esb_file"],
            "after_esb": after["esb_file"],
        }
        print(
            f"[{wl}] before median={before_med:.2f}s after median={after_med:.2f}s "
            f"speedup={speedup:.2f}x parity_diffs={len(errs)} "
            f"(before={before_times}, after={after_times})"
        )

    for wl in workloads:
        mb = _run_phase("before", "micro-pool", wl, args.workers, args.micro_pool_reps, f"{wl}_micro")
        ma = _run_phase("after", "micro-pool", wl, args.workers, args.micro_pool_reps, f"{wl}_micro")
        summary["micro_pool"][wl] = {
            "before_construct_median_s": mb["construct_median_s"],
            "after_construct_median_s": ma["construct_median_s"],
            "before_construct_s": mb["construct_s"],
            "after_construct_s": ma["construct_s"],
            "construct_speedup": round(mb["construct_median_s"] / max(1e-9, ma["construct_median_s"]), 3),
            "before_close_median_s": mb["close_median_s"],
            "after_close_median_s": ma["close_median_s"],
        }
        print(
            f"[{wl} micro-pool] construct before={mb['construct_median_s']:.3f}s "
            f"after={ma['construct_median_s']:.3f}s "
            f"speedup={summary['micro_pool'][wl]['construct_speedup']:.2f}x"
        )

    (BASELINE_DIR / "speedup_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"\n[summary] written to {BASELINE_DIR / 'speedup_summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
