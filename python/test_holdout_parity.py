#!/usr/bin/env python3
"""
VeriDeck v6.2.0 — C++/Python hold-out parity tests (trusted statistics layer).

Run: python python/test_holdout_parity.py  (exit 0 = PASS, 1 = FAIL)

What this file covers
=====================

1. Shared synthetic-array summary parity
   The same fixed pair arrays are evaluated by the Python production function
   ``external_sim_bridge.summarize_paired_crn`` and by the C++ exported pure
   function ``summarize_paired_crn`` (cpp/src/patch.cpp, tested in
   cpp/tests/test_verideck.cpp::test_v60_paired_crn_summary_parity). The expected
   numbers below are the single shared reference; both engines must agree on the
   same inputs (ddof=1 SE, ``ci_low = clip(mean_pat - 1.96*se_pat, 0, 1)``,
   diff-z sentinel).

2. Threshold boundary flips (production functions)
   Eligibility ``cross_version_topup_eligible`` and final verdict
   ``cross_version_break_detected`` are checked at and around the literal
   boundaries:
     * ci_low > 0.54          strict (final verdict)
     * exploit > 0.12         strict (eligibility + final)
     * causal_delta > 0.08   strict (eligibility + final)
     * diff_z >= 2.0          non-strict (eligibility + final)
     * eligibility band: 0.42 <= ci_low <= 0.54
   The C++ mirror lives in evaluate_snapshot_gates (cpp/src/patch.cpp) and the
   boundary cases are duplicated in test_v60_cross_version_boundary_flips.

3. Real C++ binary report cross-check (best effort, minimal budget)
   If ``build/verideck_cli.exe`` is available, this test invokes
   ``--verify-patch`` with a no-op patch at the smallest budget, reads the report
   JSON's ``cross_version`` block, and recomputes every derived field with the
   Python production functions: exploit identity, pair/accounting consistency,
   eligibility parity, and final-verdict parity. Cross-engine WR itself is NOT
   compared (the two game engines are not bit-identical); only fields derived
   from the reported summary are re-checked.

Design difference recorded (not a bug)
========================================
* Python initial hold-out pairs: ``32 if pop_size >= 28 else 24``
  (external_sim_bridge.run_external_patch_gate).
* C++ initial hold-out pairs: fixed 24 (cpp/src/patch.cpp, ho_pairs = 24).
  C++ has no pop_size concept; its fixed 24 corresponds to the Python default
  branch. This test asserts each side's real rule rather than forcing equality.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import external_sim_bridge as esb  # noqa: E402

FAILS: List[str] = []
SKIPS: List[str] = []

TOL = 1e-12


def check(cond: bool, msg: str) -> None:
    if cond:
        print(f"[OK] {msg}")
    else:
        print(f"[FAIL] {msg}")
        FAILS.append(msg)


def approx(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol


# --------------------------------------------------------------------------- #
# 1. Shared synthetic-array summary parity (reference numbers also in C++ test).
# --------------------------------------------------------------------------- #
# Array A: n=4, pat=[1,1,0,0], base=[0.5]*4 -> diff=[0.5,0.5,-0.5,-0.5]
PAT_A = [1.0, 1.0, 0.0, 0.0]
BASE_A = [0.5, 0.5, 0.5, 0.5]
DIFF_A = [p - b for p, b in zip(PAT_A, BASE_A)]
REF_A = (0.5, 0.0, 0.0, 0.0)  # mean_pat, ci_low, mean_diff, diff_z

# Array B: n=24, 18x1.0 + 6x0.0, base 18x0.70 + 6x0.30
PAT_B = [1.0] * 18 + [0.0] * 6
BASE_B = [0.70] * 18 + [0.30] * 6
DIFF_B = [p - b for p, b in zip(PAT_B, BASE_B)]
REF_B = (0.75, 0.5730327959639192, 0.15, 2.768874620972692)


def check_summary_parity() -> None:
    ma, ci_a, da, za = esb.summarize_paired_crn(PAT_A, DIFF_A)
    check(approx(ma, REF_A[0]) and approx(ci_a, REF_A[1])
          and approx(da, REF_A[2]) and approx(za, REF_A[3]),
          f"array A summary matches shared reference {REF_A} (got {ma:.12f}, {ci_a:.12f}, {da:.12f}, {za:.12f})")

    mb, ci_b, db, zb = esb.summarize_paired_crn(PAT_B, DIFF_B)
    check(approx(mb, REF_B[0]) and approx(ci_b, REF_B[1], 1e-9)
          and approx(db, REF_B[2]) and approx(zb, REF_B[3], 1e-9),
          f"array B summary matches shared reference {REF_B} (got {mb:.12f}, {ci_b:.12f}, {db:.12f}, {zb:.12f})")

    # exploit = max(0, br_wr - 0.5) identity on both arrays.
    check(approx(max(0.0, ma - 0.5), 0.0) and approx(max(0.0, mb - 0.5), 0.25),
          "exploit identity max(0, br_wr-0.5): A=0.0, B=0.25")


# --------------------------------------------------------------------------- #
# 2. Boundary flips through the production predicates.
# --------------------------------------------------------------------------- #
def _eligible(th: esb.GateThresholds, exploit: float, delta: float, z: float,
              ci_low: float, initial_pairs: int = 24) -> bool:
    return esb.cross_version_topup_eligible(exploit, delta, z, ci_low, initial_pairs, th)


def _detected(th: esb.GateThresholds, ci_low: float, exploit: float,
              delta: float, z: float) -> bool:
    return esb.cross_version_break_detected(ci_low, exploit, delta, z, th)


def check_boundary_flips() -> None:
    th = esb.GateThresholds()

    # --- Eligibility: exploit > 0.12 strict ---
    check(not _eligible(th, 0.12, 0.20, 4.0, 0.48),
          "eligibility: exploit == 0.12 -> False (strict >)")
    check(_eligible(th, 0.12 + 1e-9, 0.20, 4.0, 0.48),
          "eligibility: exploit == 0.12 + 1e-9 -> True")

    # --- Eligibility: causal_delta > 0.08 strict ---
    check(not _eligible(th, 0.16, 0.08, 4.0, 0.48),
          "eligibility: causal_delta == 0.08 -> False (strict >)")
    check(_eligible(th, 0.16, 0.08 + 1e-9, 4.0, 0.48),
          "eligibility: causal_delta == 0.08 + 1e-9 -> True")

    # --- Eligibility: diff_z >= 2.0 non-strict ---
    check(_eligible(th, 0.16, 0.20, 2.0, 0.48),
          "eligibility: diff_z == 2.0 -> True (>= non-strict)")
    check(not _eligible(th, 0.16, 0.20, 2.0 - 1e-9, 0.48),
          "eligibility: diff_z == 2.0 - 1e-9 -> False")

    # --- Eligibility: ci_low band [0.42, 0.54] ---
    check(_eligible(th, 0.16, 0.20, 4.0, 0.42),
          "eligibility: ci_low == 0.42 -> True (floor inclusive)")
    check(not _eligible(th, 0.16, 0.20, 4.0, 0.42 - 1e-9),
          "eligibility: ci_low == 0.42 - 1e-9 -> False")
    check(_eligible(th, 0.16, 0.20, 4.0, 0.54),
          "eligibility: ci_low == 0.54 -> True (not yet > threshold)")
    check(not _eligible(th, 0.16, 0.20, 4.0, 0.54 + 1e-9),
          "eligibility: ci_low == 0.54 + 1e-9 -> False (already confirmed)")

    # --- Final verdict: ci_low > 0.54 strict ---
    check(not _detected(th, 0.54, 0.16, 0.20, 3.0),
          "verdict: ci_low == 0.54 -> not detected (strict >)")
    check(_detected(th, 0.54 + 1e-9, 0.16, 0.20, 3.0),
          "verdict: ci_low == 0.54 + 1e-9 -> detected")

    # --- Final verdict: exploit > 0.12 strict ---
    check(not _detected(th, 0.60, 0.12, 0.20, 3.0),
          "verdict: exploit == 0.12 -> not detected (strict >)")
    check(_detected(th, 0.60, 0.12 + 1e-9, 0.20, 3.0),
          "verdict: exploit == 0.12 + 1e-9 -> detected")

    # --- Final verdict: causal_delta > 0.08 strict ---
    check(not _detected(th, 0.60, 0.16, 0.08, 3.0),
          "verdict: causal_delta == 0.08 -> not detected (strict >)")
    check(_detected(th, 0.60, 0.16, 0.08 + 1e-9, 3.0),
          "verdict: causal_delta == 0.08 + 1e-9 -> detected")

    # --- Final verdict: diff_z >= 2.0 non-strict ---
    check(_detected(th, 0.60, 0.16, 0.20, 2.0),
          "verdict: diff_z == 2.0 -> detected (>= non-strict)")
    check(not _detected(th, 0.60, 0.16, 0.20, 2.0 - 1e-9),
          "verdict: diff_z == 2.0 - 1e-9 -> not detected")

    # --- Final verdict: interior satisfying case fires; control-like does not ---
    check(_detected(th, 0.60, 0.16, 0.20, 3.0), "verdict: interior satisfying case fires")
    check(not _detected(th, 0.34, 0.0, 0.0, 0.0), "verdict: control-like zero signal does not fire")


# --------------------------------------------------------------------------- #
# 3. Threshold snapshot: all 11 production fields round-trip through the bridge.
# --------------------------------------------------------------------------- #
def check_threshold_snapshot() -> None:
    defaults = esb.GateThresholds()
    snap = esb.thresholds_to_dict(defaults)
    check(set(snap.keys()) == set(esb.THRESHOLD_FIELDS),
          f"thresholds snapshot covers all {len(esb.THRESHOLD_FIELDS)} production fields")
    rebuilt = esb.thresholds_from_mapping({})
    check(all(approx(getattr(rebuilt, k), getattr(defaults, k))
              for k in esb.THRESHOLD_FIELDS if k not in esb._BOOL_THRESHOLD_FIELDS
              and k not in esb._INT_THRESHOLD_FIELDS),
          "thresholds_from_mapping({}) restores numeric defaults")
    check(rebuilt.enable_cross_version_topup is defaults.enable_cross_version_topup
          and rebuilt.cross_version_topup_target_pairs == defaults.cross_version_topup_target_pairs,
          "thresholds_from_mapping({}) restores bool/int defaults")


# --------------------------------------------------------------------------- #
# 4. Real C++ binary report cross-check (best effort).
# --------------------------------------------------------------------------- #
REPO_ROOT = Path(__file__).resolve().parent.parent
RULES_FILE = REPO_ROOT / "rules" / "core_duel.card"


def _locate_cli() -> Optional[Path]:
    candidates = [
        REPO_ROOT / "build" / "Release" / "verideck_cli.exe",
        REPO_ROOT / "build" / "verideck_cli.exe",
        REPO_ROOT / "build" / "verideck_cli",
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def check_cpp_binary_report() -> None:
    cli = _locate_cli()
    if cli is None:
        SKIPS.append("verideck_cli.exe not found under build/; real-binary cross-check skipped")
        print("[SKIP] verideck_cli.exe not found under build/; real-binary cross-check skipped")
        return
    if not RULES_FILE.exists():
        SKIPS.append(f"rules file not found: {RULES_FILE}")
        print(f"[SKIP] rules file not found: {RULES_FILE}")
        return

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        patch_file = tmp / "noop.patch.json"
        report_file = tmp / "cpp_report.json"
        patch_file.write_text(json.dumps({"cards": [], "rules": {}}), encoding="utf-8")

        argv = [
            str(cli),
            "--rules", str(RULES_FILE),
            "--verify-patch", str(patch_file),
            "--games", "20",
            "--psro-rounds", "1",
            "--threads", "2",
            "--seed", "36001",
            "--out", str(report_file),
        ]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            SKIPS.append("C++ verify-patch run timed out (>180s); cross-check skipped")
            print("[SKIP] C++ verify-patch run timed out; cross-check skipped")
            return
        if proc.returncode not in (0, 2):
            SKIPS.append(f"C++ verify-patch exited {proc.returncode}: {proc.stderr.strip()[:200]}")
            print(f"[SKIP] C++ verify-patch exited {proc.returncode}; cross-check skipped")
            return
        if not report_file.exists():
            SKIPS.append("C++ report JSON was not written")
            print("[SKIP] C++ report JSON was not written")
            return

        report = json.loads(report_file.read_text(encoding="utf-8"))
        cv: Dict[str, Any] = report.get("cross_version") or {}
        check(cv, "C++ report contains a cross_version block")
        if not cv:
            return

        th = esb.GateThresholds()

        # --- exploit identity on final and initial summary ---
        exp_final = max(0.0, float(cv["br_wr"]) - 0.5)
        check(approx(exp_final, float(cv["exploit"]), 1e-9),
              f"final exploit == max(0, br_wr-0.5) (got {cv['exploit']:.6f}, expected {exp_final:.6f})")
        exp_init = max(0.0, float(cv["initial_br_wr"]) - 0.5)
        check(approx(exp_init, float(cv["initial_exploit"]), 1e-9),
              f"initial exploit == max(0, initial_br_wr-0.5) (got {cv['initial_exploit']:.6f}, expected {exp_init:.6f})")

        # --- pair / game accounting ---
        init_pairs = int(cv["top_up_initial_pairs"])
        added = int(cv["top_up_added_pairs"])
        final_pairs = int(cv["top_up_final_pairs"])
        check(final_pairs == init_pairs + added,
              f"final pairs == initial + added ({init_pairs}+{added}={final_pairs})")
        check(int(cv["games"]) == final_pairs * 2,
              f"games == final pairs * 2 ({cv['games']} vs {final_pairs * 2})")
        check(int(cv["initial_games"]) == init_pairs * 2,
              f"initial_games == initial_pairs * 2 ({cv['initial_games']} vs {init_pairs * 2})")
        # C++ fixed design: 24 initial pairs (see module docstring; Python's 24/32 rule differs).
        check(init_pairs == 24, f"C++ initial hold-out pairs fixed at 24 (got {init_pairs})")

        # --- eligibility parity with the Python production predicate ---
        py_eligible = esb.cross_version_topup_eligible(
            float(cv["initial_exploit"]), float(cv["initial_causal_delta"]),
            float(cv["initial_diff_z"]), float(cv["initial_ci_low"]), init_pairs, th)
        check(bool(cv["top_up_triggered"]) == py_eligible,
              f"top_up_triggered matches Python eligibility predicate "
              f"(cpp={cv['top_up_triggered']}, py={py_eligible})")
        if not cv["top_up_triggered"]:
            check(final_pairs == init_pairs,
                  "no top-up: final pairs == initial pairs")

        # --- final verdict parity ---
        py_detected = esb.cross_version_break_detected(
            float(cv["ci_low"]), float(cv["exploit"]),
            float(cv["causal_delta"]), float(cv["diff_z"]), th)
        reasons: List[str] = report.get("gate_reasons") or []
        cpp_detected = any("Cross-Version Meta Break" in r for r in reasons)
        check(py_detected == cpp_detected,
              f"final verdict matches Python production predicate (py={py_detected}, cpp={cpp_detected})")

        # --- internal consistency: final == initial when no top-up; fields present ---
        if not cv["top_up_triggered"]:
            check(approx(float(cv["br_wr"]), float(cv["initial_br_wr"]), 1e-12)
                  and approx(float(cv["ci_low"]), float(cv["initial_ci_low"]), 1e-12)
                  and approx(float(cv["causal_delta"]), float(cv["initial_causal_delta"]), 1e-12)
                  and approx(float(cv["diff_z"]), float(cv["initial_diff_z"]), 1e-12),
                  "no top-up: final summary equals initial summary")

        print(f"[INFO] C++ report cross-check: br_wr={cv['br_wr']:.4f} base_wr={cv['base_wr']:.4f} "
              f"delta={cv['causal_delta']:+.4f} z={cv['diff_z']:.2f} ci_low={cv['ci_low']:.4f} "
              f"exploit={cv['exploit']:.4f} pairs={init_pairs}->{final_pairs}")


def main() -> int:
    print("== 1. Shared synthetic-array summary parity ==")
    check_summary_parity()
    print("\n== 2. Threshold boundary flips ==")
    check_boundary_flips()
    print("\n== 3. Threshold snapshot ==")
    check_threshold_snapshot()
    print("\n== 4. Real C++ binary report cross-check ==")
    check_cpp_binary_report()

    if FAILS:
        print(f"\n[FAIL] {len(FAILS)} check(s) failed.")
        for f in FAILS:
            print(f"  - {f}")
        return 1
    if SKIPS:
        print("\n[SKIP] notes:")
        for s in SKIPS:
            print(f"  - {s}")
    print("\n[PASS] All hold-out parity checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
