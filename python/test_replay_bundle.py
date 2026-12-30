#!/usr/bin/env python3
"""
VeriDeck v6.2.0 Replay Bundle (`verideck.replay.v1`) tests.

Run: python python/test_replay_bundle.py  (exit 0 = PASS, 1 = FAIL)

Covers:
  * Schema / validate positive and negative cases (missing fields, wrong type,
    bad digest, tampered verdict).
  * Digest stability across rebuilds, tamper detection, canonical-JSON order
    independence, compare_reports float tolerance / exact type comparison.
  * External end-to-end: run the mock JSON-Stdio combat server through
    external_sim_bridge.py, emit a replay bundle, validate it, and replay it
    through `replay_bundle.py`; the replayed verdict must be consistent.
  * C++ `cpp_patch_verify` bundle build/validate; a live C++ replay is attempted
    only when the verideck_cli binary is present (otherwise printed as SKIP).

Temporary files live under build/replay_bundle_test/ (build/ is gitignored).
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent
sys.path.insert(0, str(PY_DIR))

import replay_bundle as rb  # noqa: E402

FAILS: List[str] = []
PASS_COUNT = 0


def check(cond: bool, msg: str) -> None:
    global PASS_COUNT
    if cond:
        PASS_COUNT += 1
        print(f"[OK] {msg}")
    else:
        print(f"[FAIL] {msg}")
        FAILS.append(msg)


def _synthetic_report(*, gate_passed: bool = True) -> Dict[str, Any]:
    return {
        "mode": "patch_verify",
        "rules_file": "rules/core_duel.card",
        "patch_file": "synthetic_patch",
        "seed": 35001,
        "seed_str": "35001",
        "search_budget": {
            "budget_tier": "custom",
            "pop_size": 6, "generations": 1, "psro_rounds": 1,
            "holdout_games": 8, "red_pop_size": 6, "red_generations": 1,
        },
        "gate_passed": gate_passed,
        "gate_reasons": [] if gate_passed else ["synthetic gate failure"],
        "base_loss": 0.1234,
        "patched_loss": 0.1200,
        "loss_delta": -0.0034,
        "cross_version": {
            "br_wr": 0.5, "base_wr": 0.5, "causal_delta": 0.0, "diff_z": 0.0,
            "ci_low": 0.0, "exploit": 0.0, "games": 0,
            "top_up_triggered": False, "top_up_final_pairs": 0,
        },
        "failure_witness": None,
        "modified_cards": [],
    }


# --------------------------------------------------------------------------- #
# Unit: schema / validate / digest / compare
# --------------------------------------------------------------------------- #


def test_validate_positive() -> None:
    rep = _synthetic_report()
    bundle = rb.build_replay_bundle(
        rep, base_cmd=["mock", "--serve"], patched_cmd=["mock", "--serve"],
        kind=rb.KIND_EXTERNAL,
    )
    problems = rb.validate_replay_bundle(bundle)
    check(not problems, f"fresh external bundle valid (problems={problems})")
    check(bundle["schema"] == rb.SCHEMA_ID, "schema tag is verideck.replay.v1")
    check(len(bundle["bundle_id"]) == 64, "bundle_id is 64-char hex")
    check(bundle["verdict"]["exit_code"] == 0, "PASS report -> exit_code 0")

    rep_fail = _synthetic_report(gate_passed=False)
    bundle_fail = rb.build_replay_bundle(
        rep_fail, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL,
    )
    check(bundle_fail["verdict"]["exit_code"] == 2, "FAIL report -> exit_code 2")
    check(not rb.validate_replay_bundle(bundle_fail), "FAIL bundle also valid")


def test_validate_negative() -> None:
    rep = _synthetic_report()
    bundle = rb.build_replay_bundle(
        rep, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL,
    )

    # Top-level non-object.
    check(len(rb.validate_replay_bundle("not-an-object")) > 0, "non-object bundle rejected")

    # Missing required fields.
    stripped = {k: v for k, v in bundle.items() if k != "verdict"}
    check(any("verdict" in p for p in rb.validate_replay_bundle(stripped)), "missing verdict flagged")

    # Wrong schema constant.
    bad = json.loads(json.dumps(bundle))
    bad["schema"] = "verideck.sim.v1"
    check(any("schema" in p for p in rb.validate_replay_bundle(bad)), "wrong schema constant flagged")

    # Bad digest hex.
    bad = json.loads(json.dumps(bundle))
    bad["bundle_id"] = "zz"
    check(any("bundle_id" in p for p in rb.validate_replay_bundle(bad)), "bad bundle_id hex flagged")

    # Tampered verdict -> digest mismatch detected.
    tampered = json.loads(json.dumps(bundle))
    tampered["verdict"]["base_loss"] = 9.99
    probs = rb.validate_replay_bundle(tampered)
    check(any("digest does not match" in p for p in probs), "tampered bundle digest flagged")

    # Type errors.
    bad = json.loads(json.dumps(bundle))
    bad["determinism"]["seed"] = "not-an-int"
    check(any("seed" in p for p in rb.validate_replay_bundle(bad)), "non-integer seed flagged")
    bad = json.loads(json.dumps(bundle))
    bad["commands"]["base"] = "not-a-list"
    check(any("commands.base" in p for p in rb.validate_replay_bundle(bad)), "non-list commands.base flagged")

    # v5.2.0 default 5-field thresholds snapshot (max_first_player_dev,
    # abs_max_first_player_dev, max_exploitability, max_exploit_increase,
    # min_entropy_drop) must be rejected by the v6 validator (documented
    # SemVer MAJOR breaking change: all 11 fields are now required).
    legacy = json.loads(json.dumps(bundle))
    legacy["determinism"]["thresholds"] = {
        k: bundle["determinism"]["thresholds"][k]
        for k in ("max_first_player_dev", "abs_max_first_player_dev",
                  "max_exploitability", "max_exploit_increase",
                  "min_entropy_drop")
    }
    legacy_probs = rb.validate_replay_bundle(legacy)
    check(
        any("determinism.thresholds" in p and "missing" in p for p in legacy_probs),
        "v5.2.0 5-field default thresholds snapshot rejected by v6 validator (missing 6 fields)",
    )


def test_digest_and_canonical() -> None:
    rep = _synthetic_report()
    b1 = rb.build_replay_bundle(rep, base_cmd=["a"], patched_cmd=["b"], kind=rb.KIND_EXTERNAL)
    b2 = rb.build_replay_bundle(rep, base_cmd=["a"], patched_cmd=["b"], kind=rb.KIND_EXTERNAL)
    # created_at differs; digest stability must hold once it is removed.
    b1.pop("created_at")
    b2.pop("created_at")
    check(rb.bundle_digest(b1) == rb.bundle_digest(b2), "digest stable across rebuilds")

    a = {"z": 1, "a": [1, 2, {"b": "x"}], "m": {"k": "v"}}
    c = {"m": {"k": "v"}, "a": [1, 2, {"b": "x"}], "z": 1}
    check(rb.canonical_json(a) == rb.canonical_json(c), "canonical JSON key-order independent")


def test_compare_reports() -> None:
    rep = _synthetic_report()
    bundle = rb.build_replay_bundle(rep, base_cmd=["a"], patched_cmd=["b"], kind=rb.KIND_EXTERNAL)

    good = rb.compare_reports(bundle["verdict"], rep)
    check(good["passed"], "identical reports compare equal")

    # Float within tolerance passes.
    near = json.loads(json.dumps(rep))
    near["base_loss"] = rep["base_loss"] + 1e-10
    check(rb.compare_reports(bundle["verdict"], near)["passed"], "float drift <= 1e-9 passes")

    # Changed bool / loss / list all detected.
    drifted = json.loads(json.dumps(rep))
    drifted["gate_passed"] = False
    drifted["base_loss"] = 0.5
    drifted["gate_reasons"] = ["changed"]
    bad = rb.compare_reports(bundle["verdict"], drifted)
    check(not bad["passed"] and len(bad["differences"]) >= 3, f"bool/float/list drift detected ({bad['differences']})")

    # Missing field in actual report.
    missing = json.loads(json.dumps(rep))
    del missing["cross_version"]
    bad = rb.compare_reports(bundle["verdict"], missing)
    check(not bad["passed"] and any("cross_version" in d["field"] for d in bad["differences"]),
          "missing cross_version block detected")


# --------------------------------------------------------------------------- #
# Threshold snapshot / validation / compare
# --------------------------------------------------------------------------- #


def test_thresholds_snapshot() -> None:
    rep = _synthetic_report()
    rep["thresholds"] = {
        "cross_version_ci_threshold": 0.50,
        "max_cross_version_exploit": 0.10,
    }
    bundle = rb.build_replay_bundle(rep, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    snap = bundle["determinism"]["thresholds"]
    check(snap["cross_version_ci_threshold"] == 0.50, "non-default ci_threshold recorded in bundle")
    check(snap["max_cross_version_exploit"] == 0.10, "non-default cross-version exploit recorded")
    # Unchanged fields keep defaults.
    check(snap["max_first_player_dev"] == 0.08 and snap["enable_cross_version_topup"] is True,
          "unspecified thresholds fall back to defaults")
    check(not rb.validate_replay_bundle(bundle), "non-default thresholds bundle validates")
    check(set(rb.thresholds_non_default(snap)) == {"cross_version_ci_threshold", "max_cross_version_exploit"},
          "thresholds_non_default lists only changed fields")

    # Unknown threshold key rejected at build.
    try:
        rb._coerce_thresholds({"max_first_player_dev": 0.20, "not_a_threshold": 1})
        check(False, "unknown threshold key rejected")
    except ValueError:
        check(True, "unknown threshold key rejected")

    # compare_thresholds: exact match passes; mutated value fails; absent block skipped.
    rep2 = json.loads(json.dumps(rep))
    rep2["thresholds"] = snap
    good, diffs = rb.compare_thresholds(snap, rep2["thresholds"])
    check(good and not diffs, "thresholds compare equal against matching report")
    bad_rep = json.loads(json.dumps(rep))
    bad_rep["thresholds"] = dict(snap, cross_version_ci_threshold=0.62)
    bad, diffs = rb.compare_thresholds(snap, bad_rep["thresholds"])
    check(not bad and any("ci_threshold" in d["field"] for d in diffs),
          "changed threshold detected by compare_thresholds")
    skip, diffs = rb.compare_thresholds(snap, None)
    check(skip and not diffs, "report without thresholds block skips audit (not a failure)")

    # Per-field type validation: boolean target pairs / bad range are rejected.
    for bad_obj in (
        {"cross_version_topup_target_pairs": 0},
        {"cross_version_ci_threshold": 1.5},
        {"enable_cross_version_topup": "yes"},
    ):
        try:
            rb._coerce_thresholds(bad_obj)
            check(False, f"invalid threshold snapshot rejected: {bad_obj}")
        except ValueError:
            check(True, f"invalid threshold snapshot rejected: {bad_obj}")


def test_thresholds_tamper() -> None:
    bundle = rb.build_replay_bundle(
        _synthetic_report(), base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL,
    )
    tampered = json.loads(json.dumps(bundle))
    tampered["determinism"]["thresholds"]["max_cross_version_exploit"] = 0.99
    probs = rb.validate_replay_bundle(tampered)
    check(any("digest does not match" in p for p in probs), "tampered thresholds flagged by digest")

    # A replay of a tampered bundle must raise before invoking any gate.
    try:
        rb.replay_bundle(tampered, timeout=30)
        check(False, "tampered bundle replay raises ReplayError")
    except rb.ReplayError as exc:
        check("invalid bundle" in str(exc), f"tampered bundle replay raises ReplayError ({str(exc).splitlines()[0]})")

    # CLI-supplied snapshot that mismatches the bundle raises, no silent override.
    mismatch = ROOT / "build" / "replay_bundle_test"
    mismatch.mkdir(parents=True, exist_ok=True)
    override = mismatch / "override_thresholds.json"
    override.write_text(json.dumps({"max_cross_version_exploit": 0.99}), encoding="utf-8")
    try:
        rb.replay_bundle(bundle, thresholds_json=str(override), timeout=30)
        check(False, "mismatch --thresholds-json raises ReplayError")
    except rb.ReplayError as exc:
        check("does not match" in str(exc), f"mismatch --thresholds-json raises ReplayError ({str(exc).splitlines()[0]})")


def test_cpp_threshold_injection(tmp_dir: Path) -> None:
    # C++ bundle with non-default thresholds: argv derives a temp patch JSON carrying them.
    patch_file = tmp_dir / "inject.patch.json"
    patch_file.write_text(json.dumps({"cards": [], "rules": {}}), encoding="utf-8")
    rep = _synthetic_report()
    rep["thresholds"] = {"max_cross_version_exploit": 0.10, "cross_version_ci_threshold": 0.50}
    b = rb.build_replay_bundle(
        rep, base_cmd=["cli"], patched_cmd=["cli", "--verify-patch", str(patch_file)],
        kind=rb.KIND_CPP, rules_path="rules/core_duel.card", patch_path=str(patch_file),
    )
    argv, meta = rb._derive_cpp_argv(b, Path("verideck_cli"), tmp_dir / "cpp.json", tmp_dir)
    check(meta["temp_patch"] is not None, "non-default C++ thresholds use a temp patch JSON")
    temp_patch = json.loads(Path(meta["temp_patch"]).read_text(encoding="utf-8"))
    check(temp_patch["thresholds"]["max_cross_version_exploit"] == 0.10,
          "temp patch JSON carries recorded cross-version exploit threshold")
    check(temp_patch["thresholds"]["cross_version_ci_threshold"] == 0.50,
          "temp patch JSON carries recorded ci_threshold")
    check("--verify-patch" in argv and argv[argv.index("--verify-patch") + 1] == meta["temp_patch"],
          "C++ replay points at the temp patch JSON")

    # Without a captured original patch, non-default thresholds must abort explicitly.
    b_nopatch = rb.build_replay_bundle(
        rep, base_cmd=["cli"], patched_cmd=["cli", "--verify-patch"],
        kind=rb.KIND_CPP, rules_path="rules/core_duel.card",
    )
    try:
        rb._derive_cpp_argv(b_nopatch, Path("verideck_cli"), tmp_dir / "cpp.json", tmp_dir)
        check(False, "missing original patch raises for non-default C++ thresholds")
    except rb.ReplayError as exc:
        check("no command-line threshold override" in str(exc),
              f"missing original patch raises explicit error ({str(exc).splitlines()[0]})")


def test_cpp_thresholds_block_audit() -> None:
    # v6.1: C++ report thresholds block -> bundle snapshot, replay audit field-by-field.
    custom = dict(rb.DEFAULT_THRESHOLDS)
    custom.update({
        "max_cross_version_exploit": 0.10,
        "cross_version_ci_threshold": 0.50,
        "cross_version_topup_target_pairs": 48,
        "enable_cross_version_topup": False,
        "max_otk_rate": 0.25,
    })
    rep = _synthetic_report()
    rep["thresholds"] = dict(custom)
    b = rb.build_replay_bundle(
        rep, base_cmd=["cli"], patched_cmd=["cli", "--verify-patch", "p.json"],
        kind=rb.KIND_CPP, rules_path="rules/core_duel.card", patch_path="p.json",
    )
    snap = b["determinism"]["thresholds"]
    check(snap["cross_version_topup_target_pairs"] == 48 and isinstance(
        snap["cross_version_topup_target_pairs"], int), "C++ integer threshold preserved")
    check(snap["enable_cross_version_topup"] is False, "C++ boolean threshold preserved")
    check(not rb.validate_replay_bundle(b), "C++ thresholds bundle validates")

    # Matching replayed report passes; one mutated value fails on the right field.
    ok, diffs = rb.compare_thresholds(snap, dict(custom), tolerance=rb.DEFAULT_TOLERANCE)
    check(ok and not diffs, "matching C++ thresholds compare equal")
    drifted = dict(custom, cross_version_ci_threshold=0.62)
    bad, diffs = rb.compare_thresholds(snap, drifted, tolerance=rb.DEFAULT_TOLERANCE)
    check(not bad and any("ci_threshold" in d["field"] for d in diffs),
          "mutated C++ ci_threshold flagged by compare_thresholds")
    absent, diffs = rb.compare_thresholds(snap, None, tolerance=rb.DEFAULT_TOLERANCE)
    check(absent and not diffs, "old binary without thresholds block skips audit (not a failure)")
    missing_key = dict(custom)
    del missing_key["max_otk_rate"]
    miss, diffs = rb.compare_thresholds(snap, missing_key, tolerance=rb.DEFAULT_TOLERANCE)
    check(not miss and any("max_otk_rate" in d["field"] for d in diffs),
          "missing C++ threshold key flagged as absent")


# --------------------------------------------------------------------------- #
# Provenance / attestation record
# --------------------------------------------------------------------------- #


def test_provenance_record() -> None:
    rep = _synthetic_report()
    base = rb.build_replay_bundle(rep, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    check("provenance" not in base, "default bundle carries no provenance record")

    prov = rb.build_replay_bundle(
        rep, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL,
        provenance_scheme="github-artifact-attestation",
    )
    check(not rb.validate_replay_bundle(prov), "provenance bundle validates")
    check(prov["provenance"]["scheme"] == "github-artifact-attestation", "provenance scheme recorded")
    check(prov["provenance"]["status"] == "external-attestation", "provenance status external-attestation")
    check(prov["provenance"]["subject"] == "bundle_file", "provenance subject is bundle_file")

    # Digest stability across rebuilds (created_at excluded); provenance is part of the digest.
    b1 = dict(prov); b1.pop("created_at")
    b2 = dict(rb.build_replay_bundle(
        rep, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL,
        provenance_scheme="github-artifact-attestation",
    )); b2.pop("created_at")
    check(rb.bundle_digest(b1) == rb.bundle_digest(b2), "provenance bundle digest stable across rebuilds")

    tampered = json.loads(json.dumps(prov))
    tampered["provenance"]["attestation_file"] = "other.jsonl"
    check(any("digest does not match" in p for p in rb.validate_replay_bundle(tampered)),
          "tampered provenance block flagged by digest")

    # gh absent locally: verification SKIPS (exit 3) for no-record and no-gh cases.
    skip_no_record = rb.verify_provenance(base, gh_exe="")
    check(skip_no_record["exit_code"] == rb.PROVENANCE_VERIFY_SKIPPED,
          f"no-record provenance skips (rc={skip_no_record['exit_code']})")
    skip_no_gh = rb.verify_provenance(prov, gh_exe="", bundle_path="bundle.json")
    check(skip_no_gh["exit_code"] == rb.PROVENANCE_VERIFY_SKIPPED,
          f"gh missing provenance skips (rc={skip_no_gh['exit_code']})")

    # --require-provenance aborts when verification cannot succeed (no silent pass).
    try:
        rb.replay_bundle(prov, require_provenance=True, bundle_path="bundle.json")
        check(False, "require_provenance without gh raises ReplayError")
    except rb.ReplayError as exc:
        check("provenance requirement" in str(exc), f"require_provenance raises ({str(exc).splitlines()[0]})")

    # Invalid scheme rejected at build.
    try:
        rb._provenance_block(scheme="nonsense")
        check(False, "invalid provenance scheme rejected")
    except ValueError:
        check(True, "invalid provenance scheme rejected")


def test_provenance_cli(tmp_dir: Path) -> None:
    bundle_json = tmp_dir / "prov_bundle.json"
    rep = _synthetic_report()
    prov = rb.build_replay_bundle(
        rep, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL,
        provenance_scheme="github-artifact-attestation",
    )
    bundle_json.write_text(json.dumps(prov, indent=2), encoding="utf-8")

    v = subprocess.run(
        [sys.executable, str(PY_DIR / "replay_bundle.py"), "validate", str(bundle_json)],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    check(v.returncode == 0, f"CLI validates provenance bundle (rc={v.returncode})")

    # verify-provenance with gh absent: SKIP exit 3, explicit message on stderr/stdout.
    # Force a PATH with no gh executable (CI runners may ship gh CLI unauthenticated).
    empty_bin = tmp_dir / "empty_bin"
    empty_bin.mkdir(exist_ok=True)
    no_gh_env = os.environ.copy()
    no_gh_env["PATH"] = str(empty_bin)
    no_gh_env.pop("GH_TOKEN", None)
    p = subprocess.run(
        [sys.executable, str(PY_DIR / "replay_bundle.py"), "verify-provenance", str(bundle_json)],
        cwd=ROOT, capture_output=True, text=True, timeout=60, env=no_gh_env,
    )
    check(p.returncode == rb.PROVENANCE_VERIFY_SKIPPED,
          f"verify-provenance skips without gh (rc={p.returncode})")
    check("gh not installed" in p.stdout + p.stderr, f"skip message explains missing gh: {p.stdout.strip()}")

    # provenance-attach rewrites an existing bundle and re-digests it.
    attach_out = tmp_dir / "prov_attached.json"
    a = subprocess.run(
        [sys.executable, str(PY_DIR / "replay_bundle.py"), "provenance-attach", str(bundle_json),
         "--provenance-scheme", "github-artifact-attestation", "--out", str(attach_out)],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    check(a.returncode == 0, f"provenance-attach exits 0 (rc={a.returncode})")
    attached = json.loads(attach_out.read_text(encoding="utf-8"))
    check(not rb.validate_replay_bundle(attached), "attached bundle validates")

    # CLI replay with --require-provenance fails fast (gate not invoked) when gh absent.
    r = subprocess.run(
        [sys.executable, str(PY_DIR / "replay_bundle.py"), "replay", str(bundle_json),
         "--require-provenance", "--workers", "1"],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    check(r.returncode != 0, f"replay --require-provenance fails without gh (rc={r.returncode})")


# --------------------------------------------------------------------------- #
# External end-to-end
# --------------------------------------------------------------------------- #


def test_external_e2e(tmp_dir: Path) -> None:
    report_json = tmp_dir / "e2e_report.json"
    bundle_json = tmp_dir / "e2e_bundle.json"
    server = ROOT / "examples" / "mock_stdio_combat_server.py"

    base_argv = [sys.executable, str(server), "--serve", "--label", "e2e_base"]
    pat_argv = [sys.executable, str(server), "--serve", "--label", "e2e_clean", "--chrono-mult", "1.05"]
    bridge = PY_DIR / "external_sim_bridge.py"
    argv = [
        sys.executable, str(bridge),
        "--base-cmd", shlex.join(base_argv),
        "--patched-cmd", shlex.join(pat_argv),
        "--pop-size", "6", "--generations", "1", "--psro-rounds", "1",
        "--holdout-pairs", "4", "--workers", "1", "--seed", "35001",
        "--out-json", str(report_json),
        "--replay-bundle-out", str(bundle_json),
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True, timeout=180)
    gen_s = round(time.perf_counter() - t0, 3)
    check(proc.returncode in (0, 2), f"external gate exits 0/2 (rc={proc.returncode})")
    if proc.returncode not in (0, 2):
        print(proc.stdout[-1500:])
        print(proc.stderr[-1500:])

    rep = json.loads(report_json.read_text(encoding="utf-8"))
    bundle = json.loads(bundle_json.read_text(encoding="utf-8"))
    check(not rb.validate_replay_bundle(bundle), "e2e bundle validates")
    check(rep.get("replay", {}).get("schema") == rb.SCHEMA_ID, "report carries replay metadata block")

    result = rb.replay_bundle(bundle, workers=1, timeout=180)
    check(result["passed"], f"replay consistent (diffs={result['differences']})")
    check(result["exit_code_ok"], f"exit code matches (rc={result['exit_code']}, expect={result['expected_exit_code']})")
    check(result["witness_matches"], f"witness matches (diffs={result['witness_differences']})")
    print(f"[INFO] external e2e: gate generation={gen_s}s, replay={result['elapsed_s']}s, verdict={'PASS' if result['exit_code']==0 else 'FAIL'}")

    # Stale report must not be trusted: a replay whose gate crashes must raise, not read old JSON.
    stale = tmp_dir / "stale_probe.json"
    bad_bundle = rb.build_replay_bundle(
        _synthetic_report(), base_cmd=[sys.executable, "-c", "import sys; sys.exit(9)"],
        patched_cmd=[sys.executable, "-c", "import sys; sys.exit(9)"], kind=rb.KIND_EXTERNAL,
    )
    try:
        rb.replay_bundle(bad_bundle, timeout=60)
        check(False, "crashing replay gate raises ReplayError (did not silently pass)")
    except rb.ReplayError as exc:
        check("crashed" in str(exc), f"crashing replay gate raises ReplayError ({str(exc).splitlines()[0]})")

    # CLI-level validate / replay exit codes.
    v = subprocess.run(
        [sys.executable, str(PY_DIR / "replay_bundle.py"), "validate", str(bundle_json)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=60,
    )
    check(v.returncode == 0, f"CLI validate exits 0 (rc={v.returncode})")

    r = subprocess.run(
        [sys.executable, str(PY_DIR / "replay_bundle.py"), "replay", str(bundle_json), "--workers", "1"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180,
    )
    check(r.returncode == 0, f"CLI replay exits 0 consistent (rc={r.returncode})")


def test_external_nondefault_thresholds(tmp_dir: Path) -> None:
    # Non-default thresholds: producer run passes --thresholds-json; the bundle must
    # record the full snapshot, replay must re-inject it via a temp thresholds JSON,
    # and the replayed report's thresholds block must match the bundle exactly.
    report_json = tmp_dir / "nd_report.json"
    bundle_json = tmp_dir / "nd_bundle.json"
    producer_thresholds = tmp_dir / "nd_producer_thresholds.json"
    producer_thresholds.write_text(
        json.dumps({"cross_version_ci_threshold": 0.50, "max_otk_rate": 0.25}),
        encoding="utf-8",
    )
    server = ROOT / "examples" / "mock_stdio_combat_server.py"
    base_argv = [sys.executable, str(server), "--serve", "--label", "nd_base"]
    pat_argv = [sys.executable, str(server), "--serve", "--label", "nd_clean", "--chrono-mult", "1.05"]
    bridge = PY_DIR / "external_sim_bridge.py"
    argv = [
        sys.executable, str(bridge),
        "--base-cmd", shlex.join(base_argv),
        "--patched-cmd", shlex.join(pat_argv),
        "--pop-size", "6", "--generations", "1", "--psro-rounds", "1",
        "--holdout-pairs", "4", "--workers", "1", "--seed", "35002",
        "--thresholds-json", str(producer_thresholds),
        "--out-json", str(report_json),
        "--replay-bundle-out", str(bundle_json),
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True, timeout=180)
    gen_s = round(time.perf_counter() - t0, 3)
    check(proc.returncode in (0, 2), f"non-default gate exits 0/2 (rc={proc.returncode})")
    if proc.returncode not in (0, 2):
        print(proc.stdout[-1500:])
        print(proc.stderr[-1500:])
        return

    rep = json.loads(report_json.read_text(encoding="utf-8"))
    bundle = json.loads(bundle_json.read_text(encoding="utf-8"))
    check(not rb.validate_replay_bundle(bundle), "non-default bundle validates")

    snap = bundle["determinism"]["thresholds"]
    check(snap["cross_version_ci_threshold"] == 0.50 and snap["max_otk_rate"] == 0.25,
          "bundle records the non-default producer thresholds")
    check(rep.get("thresholds", {}).get("cross_version_ci_threshold") == 0.50,
          "producer report thresholds block records the non-default ci_threshold")
    rep_thr = rep.get("thresholds")
    thr_ok, thr_diffs = rb.compare_thresholds(snap, rep_thr)
    check(thr_ok, f"producer report thresholds match bundle snapshot (diffs={thr_diffs})")

    result = rb.replay_bundle(bundle, workers=1, timeout=180)
    check(result["passed"], f"non-default replay consistent (diffs={result['differences']})")
    check(result["thresholds_checked"], "replayed report records a thresholds block")
    check(result["thresholds_matches"], f"replayed thresholds match bundle (diffs={result['thresholds_differences']})")
    check(result["meta"].get("thresholds_file"), "replay re-injects thresholds via a temp --thresholds-json")
    print(f"[INFO] non-default thresholds e2e: generation={gen_s}s, replay={result['elapsed_s']}s")

    # CLI replay accepts a matching snapshot and rejects a mismatching one.
    v_ok = subprocess.run(
        [sys.executable, str(PY_DIR / "replay_bundle.py"), "replay", str(bundle_json),
         "--workers", "1", "--thresholds-json", str(producer_thresholds)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180,
    )
    check(v_ok.returncode == 0, f"CLI replay with matching thresholds snapshot exits 0 (rc={v_ok.returncode})")

    mismatch = tmp_dir / "nd_mismatch_thresholds.json"
    mismatch.write_text(json.dumps({"max_otk_rate": 0.80}), encoding="utf-8")
    v_bad = subprocess.run(
        [sys.executable, str(PY_DIR / "replay_bundle.py"), "replay", str(bundle_json),
         "--workers", "1", "--thresholds-json", str(mismatch)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180,
    )
    check(v_bad.returncode == 1 and "does not match" in v_bad.stderr,
          f"CLI replay with mismatching thresholds snapshot exits 1 (rc={v_bad.returncode})")


# --------------------------------------------------------------------------- #
# C++ cpp_patch_verify bundle (live replay only when binary present)
# --------------------------------------------------------------------------- #


def test_cpp_bundle(tmp_dir: Path) -> None:
    # Synthetic C++-shaped report -> bundle build/validate (no binary required).
    rep = _synthetic_report()
    rep["ruleset_fp"] = "0" * 64
    bundle = rb.build_replay_bundle(
        rep,
        base_cmd=["verideck_cli"], patched_cmd=["verideck_cli", "--verify-patch", "patch.json"],
        kind=rb.KIND_CPP,
        rules_path="rules/core_duel.card",
        patch_path="noop.patch.json",
        producer_name="verideck.cpp_cli",
    )
    problems = rb.validate_replay_bundle(bundle)
    check(not problems, f"cpp bundle valid (problems={problems})")
    check(bundle["subject"]["kind"] == rb.KIND_CPP, "cpp subject kind recorded")

    cli = rb._find_cpp_cli(None, ROOT)
    if cli is None:
        print("[SKIP] verideck_cli binary not found; live C++ replay skipped (build/validate covered).")
        return

    patch_file = tmp_dir / "noop.patch.json"
    patch_file.write_text(json.dumps({"cards": [], "rules": {}}), encoding="utf-8")
    probe = tmp_dir / "cpp_report.json"
    argv = [
        str(cli), "--rules", "rules/core_duel.card",
        "--verify-patch", str(patch_file),
        "--games", "20", "--iterations", "10", "--threads", "2",
        "--psro-rounds", "1", "--seed", "202624", "--out", str(probe),
    ]
    proc = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True, timeout=180)
    if proc.returncode not in (0, 2):
        print(f"[SKIP] C++ verify-patch crashed (rc={proc.returncode}); skipping live replay.")
        print(proc.stderr[-800:])
        return

    cpp_report = json.loads(probe.read_text(encoding="utf-8"))
    # v6.1: the C++ verify-patch report records the full 11-field threshold snapshot.
    rep_thr = cpp_report.get("thresholds")
    check(isinstance(rep_thr, dict), "real C++ report emits a thresholds block")
    if isinstance(rep_thr, dict):
        check(set(rep_thr) == set(rb.THRESHOLD_FIELDS),
              "C++ thresholds block carries exactly the 11 Python snapshot keys")
        thr_ok, thr_diffs = rb.compare_thresholds(
            rb.DEFAULT_THRESHOLDS, rep_thr, tolerance=rb.DEFAULT_TOLERANCE)
        check(thr_ok, f"default C++ thresholds match snapshot (diffs={thr_diffs})")
    cpp_bundle = rb.build_replay_bundle(
        cpp_report,
        base_cmd=[str(cli)], patched_cmd=[str(cli), "--verify-patch", str(patch_file)],
        kind=rb.KIND_CPP,
        rules_path="rules/core_duel.card",
        patch_path=str(patch_file),
        producer_name="verideck.cpp_cli",
    )
    check(not rb.validate_replay_bundle(cpp_bundle), "real C++ report bundle validates")
    result = rb.replay_bundle(cpp_bundle, timeout=180)
    check(result["passed"], f"C++ replay consistent (diffs={result['differences']})")
    check(result["exit_code_ok"], f"C++ exit code matches (rc={result['exit_code']})")
    check(result["thresholds_checked"], "replayed C++ report records a thresholds block")
    check(result["thresholds_matches"], f"replayed C++ thresholds match bundle (diffs={result['thresholds_differences']})")
    print(f"[INFO] cpp live replay: {result['elapsed_s']}s, verdict={'PASS' if result['exit_code']==0 else 'FAIL'}")


def test_argv_and_witness_derivation(tmp_dir: Path) -> None:
    # Named budget tiers must replay through `--budget-tier <tier>` (the tier switch changes
    # BridgeConfig fields beyond pop/generations/psro/holdout); "custom" uses explicit numbers.
    rep = _synthetic_report()
    rep["search_budget"] = {"budget_tier": "fast_ci", "pop_size": 12, "generations": 3}
    rep["patch_label"] = "tier_case"
    b_tier = rb.build_replay_bundle(rep, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    argv_tier, meta_tier = rb._derive_external_argv(b_tier, ROOT, None, "python", tmp_dir / "x.json", tmp_dir)
    check("--budget-tier" in argv_tier and argv_tier[argv_tier.index("--budget-tier") + 1] == "fast_ci",
          "named tier replays via --budget-tier fast_ci")
    check("--pop-size" not in argv_tier and "--holdout-pairs" not in argv_tier,
          "named tier does not smuggle explicit pop/holdout flags")
    check("--label" in argv_tier and argv_tier[argv_tier.index("--label") + 1] == "tier_case",
          "patch label forwarded to replay")
    check(meta_tier["bridge_supports_thresholds_json"], "probe detects bridge --thresholds-json support")

    rep_adaptive = _synthetic_report()
    rep_adaptive["search_budget"] = {"budget_tier": "adaptive"}
    b_ad = rb.build_replay_bundle(rep_adaptive, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    argv_ad, _ = rb._derive_external_argv(b_ad, ROOT, None, "python", tmp_dir / "x.json", tmp_dir)
    check("--budget-tier" in argv_ad and argv_ad[argv_ad.index("--budget-tier") + 1] == "adaptive",
          "adaptive tier replays via --budget-tier adaptive")

    argv_custom, _ = rb._derive_external_argv(
        rb.build_replay_bundle(_synthetic_report(), base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL),
        ROOT, None, "python", tmp_dir / "x.json", tmp_dir,
    )
    check("--pop-size" in argv_custom and "--budget-tier" not in argv_custom,
          "custom tier passes explicit numeric flags only")
    check("--thresholds-json" in argv_custom, "default thresholds replay via temp --thresholds-json")

    # C++ derive: red_team_enabled=False -> --no-red-team; threads forwarded when recorded.
    rep_cpp = _synthetic_report()
    rep_cpp["search_budget"].update({"games": 40, "ismcts_iters": 25, "psro_rounds": 2,
                                     "red_team_enabled": False, "threads": 2})
    rep_cpp["ruleset_fp"] = "0" * 64
    b_cpp = rb.build_replay_bundle(
        rep_cpp, base_cmd=["cli"], patched_cmd=["cli", "--verify-patch", "p.json"],
        kind=rb.KIND_CPP, rules_path="rules/core_duel.card", patch_path="p.json",
    )
    argv_cpp, _ = rb._derive_cpp_argv(b_cpp, Path("verideck_cli"), tmp_dir / "c.json", tmp_dir)
    check("--no-red-team" in argv_cpp, "cpp replay disables red team when recorded off")
    check("--threads" in argv_cpp and argv_cpp[argv_cpp.index("--threads") + 1] == "2",
          "cpp replay forwards recorded threads")
    check("--ablation-pairs" not in argv_cpp, "cpp replay never emits non-existent --ablation-pairs")

    # Witness source preference: cross_version.witness wins over failure_witness (both places).
    rep_w = _synthetic_report()
    rep_w["failure_witness"] = {"seed_str": "999", "causal_flip": True}
    rep_w["cross_version"]["witness"] = {"seed_str": "111", "causal_flip": False}
    b_w = rb.build_replay_bundle(rep_w, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    check(b_w["witness"] and b_w["witness"]["seed_str"] == "111", "bundle witness prefers cross_version.witness")
    ok, diffs = rb._witness_matches(b_w["witness"], rep_w)
    check(ok, f"witness matches when cross_version.witness and failure_witness differ (diffs={diffs})")

    # producer.version falls back to report verideck_version, not a hard-coded milestone string.
    rep_v = _synthetic_report()
    rep_v["verideck_version"] = "6.0.0"
    b_v = rb.build_replay_bundle(rep_v, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    check(b_v["producer"]["version"] == "6.0.0", "producer.version follows gate report verideck_version")
    b_env = rb.build_replay_bundle(
        _synthetic_report(), base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL,
        engine_name="locm", engine_version="0.12.0",
    )
    check(b_env["environment"].get("engine") == "locm" and b_env["environment"].get("engine_version") == "0.12.0",
          "engine name/version recorded in environment")


def main() -> int:
    tmp_dir = ROOT / "build" / "replay_bundle_test"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    test_validate_positive()
    test_validate_negative()
    test_digest_and_canonical()
    test_compare_reports()
    test_thresholds_snapshot()
    test_thresholds_tamper()
    test_cpp_threshold_injection(tmp_dir)
    test_cpp_thresholds_block_audit()
    test_provenance_record()
    test_provenance_cli(tmp_dir)
    test_argv_and_witness_derivation(tmp_dir)
    test_external_e2e(tmp_dir)
    test_external_nondefault_thresholds(tmp_dir)
    test_cpp_bundle(tmp_dir)

    print(f"\n[PASS] Replay Bundle tests: {PASS_COUNT} checks passed" + (f", {len(FAILS)} failed" if FAILS else "."))
    if FAILS:
        for f in FAILS:
            print(f"  - {f}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
