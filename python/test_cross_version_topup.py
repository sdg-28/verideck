#!/usr/bin/env python3
"""
VeriDeck v6.0.0 Direction E focused tests: Sequential Power-Aware Cross-Version Hold-out Top-up.

Run: python python/test_cross_version_topup.py  (exit 0 = PASS, 1 = FAIL)

Covers:
  Positive cases
    P1. mode_switch-like 24-pair summary lands in the ambiguous band -> top-up eligible
    P2. Synthetic paired-CRN arrays: initial 24 pairs PASS unconfirmed (ci_low in band);
        pooling an independently seeded 72-pair batch to 96 pairs crosses ci_low > 0.54
        and the gate fires -> demonstrates the fixed false-negative on a true break.
  Negative / FPR-guard cases
    N1. identical-rules control-like stats (diff == 0, z == 0) -> never eligible
    N2. policy_swap-like confirmed stats (ci_low 0.716 > 0.54) -> not eligible (top-up unnecessary)
    N3. exploit <= max_cross_version_exploit -> not eligible
    N4. ci_low below the ambiguous-band floor (0.42) -> not eligible
    N5. ci_low exactly at threshold 0.54 -> eligible (strict > is the confirmation rule);
        ci_low slightly above -> not eligible
    N6. initial_pairs already >= target -> not eligible
    N7. enable_cross_version_topup=False -> not eligible, initial gate does not fire
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import external_sim_bridge as esb  # noqa: E402
import project_config as pc  # noqa: E402

FAILS = []


def check(cond: bool, msg: str) -> None:
    if cond:
        print(f"[OK] {msg}")
    else:
        print(f"[FAIL] {msg}")
        FAILS.append(msg)


def approx(a: float, b: float, tol: float = 1e-9) -> bool:
    return abs(a - b) <= tol


def gate_fires(mean_pat: float, ci_low: float, mean_diff: float, diff_z: float,
               th: esb.GateThresholds) -> bool:
    exploit = max(0.0, mean_pat - 0.5)
    return bool(
        ci_low > th.cross_version_ci_threshold
        and exploit > th.max_cross_version_exploit
        and mean_diff > 0.08
        and diff_z >= 2.0
    )


def main() -> int:
    th = esb.GateThresholds()
    check(th.cross_version_ci_threshold == 0.54 and th.cross_version_topup_ci_floor == 0.42
          and th.cross_version_topup_target_pairs == 96 and th.enable_cross_version_topup,
          "defaults: ci_threshold=0.54, floor=0.42, target=96, top-up enabled")

    # --- P1: exact v5.0 Essence-Wars mode_switch_duel_attrition 24-pair summary ---
    check(
        esb.cross_version_topup_eligible(0.125, 0.3333, 5.127, 0.4775, 24, th),
        "P1 mode_switch-like initial summary (wr=62.5%, ci_low=47.8%, delta=+33.3pp, z=5.13, exploit=12.5%) is top-up eligible",
    )

    # --- P2: synthetic paired-CRN batches (deterministic, no engine needed) ---
    # initial 24 pairs: 12x1.0, 6x0.5, 6x0.0 -> mean 0.625, ci_low ~0.456 (ambiguous band)
    pat_init = [1.0] * 12 + [0.5] * 6 + [0.0] * 6
    base_init = [0.25] * 8 + [0.0] * 4 + [0.5] * 2 + [0.0] * 4 + [0.0] * 3 + [0.25] * 3
    diff_init = [p - b for p, b in zip(pat_init, base_init)]
    m0, ci0, d0, z0 = esb.summarize_paired_crn(pat_init, diff_init)
    check(approx(m0, 0.625), f"P2 initial mean 0.625 (got {m0:.4f})")
    check(0.42 <= ci0 <= 0.54, f"P2 initial ci_low in ambiguous band [0.42,0.54] (got {ci0:.4f})")
    check(d0 > 0.08 and z0 >= 2.0, f"P2 initial causal_delta={d0:.3f}>0.08, z={z0:.2f}>=2.0")
    check(not gate_fires(m0, ci0, d0, z0, th), "P2 initial 24-pair Hold-out does NOT fire the gate (the pre-fix false negative)")
    check(esb.cross_version_topup_eligible(max(0.0, m0 - 0.5), d0, z0, ci0, 24, th),
          "P2 initial summary is eligible for top-up")

    # independently seeded extra 72 pairs: 40x1.0, 24x0.5, 8x0.0 -> pooled 96 pairs mean 67/96
    pat_extra = [1.0] * 40 + [0.5] * 24 + [0.0] * 8
    base_extra = [0.25] * 30 + [0.0] * 42
    diff_extra = [p - b for p, b in zip(pat_extra, base_extra)]
    pat_pool = pat_init + pat_extra
    diff_pool = diff_init + diff_extra
    m1, ci1, d1, z1 = esb.summarize_paired_crn(pat_pool, diff_pool)
    check(approx(m1, 67.0 / 96.0), f"P2 pooled mean equals weighted pool 67/96={67/96:.4f} (got {m1:.4f})")
    check(ci1 > 0.54, f"P2 pooled 96-pair ci_low > 0.54 (got {ci1:.4f}, initial {ci0:.4f})")
    check(gate_fires(m1, ci1, d1, z1, th),
          f"P2 pooled 96-pair stats fire the gate (wr={m1*100:.1f}%, ci_low={ci1*100:.1f}%, delta={d1*100:+.1f}pp, z={z1:.2f})")
    # manual reference for pooled summary
    ref_se = math.sqrt(sum((x - m1) ** 2 for x in pat_pool) / (len(pat_pool) - 1) / len(pat_pool))
    check(approx(ci1, max(0.0, min(1.0, m1 - 1.96 * ref_se)), 1e-9),
          "P2 summarize_paired_crn matches manual (ddof=1, z=1.96) reference")
    check(ci1 > ci0, "P2 top-up sharpens CI lower bound (no threshold relaxation)")

    # --- N1: control-like identical outcomes -> diff=0, never fires / never eligible ---
    pat_n = [0.75] * 10 + [0.5] * 8 + [0.25] * 6
    base_n = list(pat_n)
    diff_n = [p - b for p, b in zip(pat_n, base_n)]
    mn, cn, dn, zn = esb.summarize_paired_crn(pat_n, diff_n)
    check(not esb.cross_version_topup_eligible(max(0.0, mn - 0.5), dn, zn, cn, 24, th),
          "N1 identical-rules control (causal_delta=0, z=0) is NOT top-up eligible")
    check(not gate_fires(mn, cn, dn, zn, th), "N1 identical-rules control does NOT fire the gate")

    # --- N2: policy_swap-like already-confirmed break ---
    check(not esb.cross_version_topup_eligible(0.354, 0.562, 8.11, 0.716, 24, th),
          "N2 policy_swap-like (ci_low 0.716 > 0.54) NOT eligible (already confirmed)")

    # --- N3..N6: boundary guards on the trigger predicate ---
    check(not esb.cross_version_topup_eligible(0.12, 0.20, 4.0, 0.48, 24, th),
          "N3 exploit == max_cross_version_exploit (0.12) NOT eligible (strict >)")
    check(not esb.cross_version_topup_eligible(0.15, 0.20, 4.0, 0.419, 24, th),
          "N4 ci_low 0.419 below floor 0.42 NOT eligible")
    check(esb.cross_version_topup_eligible(0.15, 0.20, 4.0, 0.42, 24, th),
          "N5a ci_low exactly at floor 0.42 IS eligible")
    check(esb.cross_version_topup_eligible(0.15, 0.20, 4.0, 0.54, 24, th),
          "N5b ci_low exactly at threshold 0.54 IS eligible (not yet > 0.54)")
    check(not esb.cross_version_topup_eligible(0.15, 0.20, 4.0, 0.5401, 24, th),
          "N5c ci_low 0.5401 already > 0.54 -> NOT eligible (gate decides directly)")
    check(not esb.cross_version_topup_eligible(0.15, 0.20, 4.0, 0.48, 96, th),
          "N6 initial_pairs 96 already at target -> NOT eligible (at most one top-up)")
    check(not esb.cross_version_topup_eligible(0.15, 0.20, 4.0, 0.48, 32, th) is False,
          "N6b 32 initial pairs < 96 target IS eligible when all conditions hold")

    # --- N7: explicit disable switch ---
    th_off = esb.GateThresholds(enable_cross_version_topup=False)
    check(not esb.cross_version_topup_eligible(0.125, 0.333, 5.127, 0.4775, 24, th_off),
          "N7 enable_cross_version_topup=False disables top-up")
    check(not gate_fires(m0, ci0, d0, z0, th_off),
          "N7 disabled: 24-pair Hold-out stays unconfirmed (PASS), proving top-up was the deciding change")

    # --- Threshold plumbing through project_config ---
    th_cfg = pc._build_thresholds({
        "thresholds": {
            "cross_version_ci_threshold": 0.60,
            "cross_version_topup_ci_floor": 0.44,
            "cross_version_topup_target_pairs": 80,
        }
    })
    check(approx(th_cfg.cross_version_ci_threshold, 0.60) and approx(th_cfg.cross_version_topup_ci_floor, 0.44)
          and int(th_cfg.cross_version_topup_target_pairs) == 80,
          "project_config._build_thresholds accepts the three new numeric threshold keys")
    check({"cross_version_ci_threshold", "cross_version_topup_ci_floor",
           "cross_version_topup_target_pairs", "enable_cross_version_topup"} <= pc.ALLOWED_THRESHOLD_KEYS,
          "ALLOWED_THRESHOLD_KEYS whitelist includes the new numeric keys AND enable_cross_version_topup")

    # --- v5.1.0 review hardening: bounds / type validation + bool switch plumbing ---
    def _raises(fn) -> bool:
        try:
            fn()
        except ValueError:
            return True
        return False

    check(_raises(lambda: esb.GateThresholds(cross_version_topup_target_pairs=0)),
          "validation: target_pairs=0 rejected (use enable_cross_version_topup=False to disable)")
    check(_raises(lambda: esb.GateThresholds(cross_version_topup_target_pairs=-8)),
          "validation: negative target_pairs rejected")
    check(_raises(lambda: esb.GateThresholds(cross_version_topup_target_pairs=esb.MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS + 1)),
          f"validation: target_pairs={esb.MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS + 1} rejected (hard cap {esb.MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS})")
    check(not _raises(lambda: esb.GateThresholds(cross_version_topup_target_pairs=esb.MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS)),
          f"validation: target_pairs at cap {esb.MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS} accepted")
    check(_raises(lambda: esb.GateThresholds(cross_version_topup_ci_floor=0.60)),
          "validation: floor 0.60 > default threshold 0.54 rejected")
    check(_raises(lambda: esb.GateThresholds(cross_version_ci_threshold=1.5)),
          "validation: ci_threshold 1.5 outside (0, 1] rejected")
    th_bool = pc._build_thresholds({"thresholds": {"enable_cross_version_topup": False, "cross_version_topup_target_pairs": 80.0}})
    check(th_bool.enable_cross_version_topup is False and int(th_bool.cross_version_topup_target_pairs) == 80,
          "project_config._build_thresholds parses bool enable_cross_version_topup and integer target_pairs")
    errs = pc.validate_project_config({"thresholds": {"enable_cross_version_topup": "no"}})
    check(any("enable_cross_version_topup" in e for e in errs),
          "project_config validation rejects non-boolean enable_cross_version_topup")
    errs = pc.validate_project_config({"thresholds": {"cross_version_topup_target_pairs": 5000}})
    check(any("cross_version_topup_target_pairs" in e for e in errs),
          "project_config validation rejects target_pairs above hard cap")
    errs = pc.validate_project_config({"thresholds": {"cross_version_topup_ci_floor": 0.7, "cross_version_ci_threshold": 0.54}})
    check(any("cross_version_topup_ci_floor" in e for e in errs),
          "project_config validation rejects floor > threshold")

    # --- v6.0.0: absolute/relative gate split fields + thresholds snapshot in the bridge report ---
    bridge_src = Path(__file__).resolve().parent.joinpath("external_sim_bridge.py").read_text(encoding="utf-8")
    for field in ("absolute_health_gate_passed", "relative_regression_gate_passed",
                  "gate_scope", "gate_reasons_scope", '"thresholds"'):
        check(field in bridge_src, f"bridge report schema retains {field}")

    snap = esb.thresholds_to_dict(esb.GateThresholds())
    check(set(snap.keys()) == set(esb.THRESHOLD_FIELDS),
          f"thresholds snapshot covers all {len(esb.THRESHOLD_FIELDS)} production fields")
    rebuilt = esb.thresholds_from_mapping({"max_cross_version_exploit": 0.15})
    check(approx(rebuilt.max_cross_version_exploit, 0.15)
          and rebuilt.enable_cross_version_topup is True
          and rebuilt.cross_version_topup_target_pairs == 96,
          "thresholds_from_mapping partial override keeps other defaults")

    # Final verdict predicate shares the same strict/non-strict boundaries as the eligibility predicate.
    check(esb.cross_version_break_detected(0.56, 0.16, 0.20, 3.0, th)
          and not esb.cross_version_break_detected(0.54, 0.16, 0.20, 3.0, th)
          and not esb.cross_version_break_detected(0.60, 0.12, 0.20, 3.0, th)
          and not esb.cross_version_break_detected(0.60, 0.16, 0.08, 3.0, th)
          and esb.cross_version_break_detected(0.60, 0.16, 0.20, 2.0, th),
          "cross_version_break_detected: strict on ci_low/exploit/delta, non-strict on z>=2.0")

    if FAILS:
        print(f"\n[FAIL] {len(FAILS)} check(s) failed.")
        return 1
    print("\n[PASS] All Direction E cross-version top-up checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())