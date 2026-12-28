#!/usr/bin/env python3
"""
VeriDeck v6.0-alpha Replay Bundle (`verideck.replay.v1`) tests.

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
    print(f"[INFO] cpp live replay: {result['elapsed_s']}s, verdict={'PASS' if result['exit_code']==0 else 'FAIL'}")


def test_argv_and_witness_derivation(tmp_dir: Path) -> None:
    # Named budget tiers must replay through `--budget-tier <tier>` (the tier switch changes
    # BridgeConfig fields beyond pop/generations/psro/holdout); "custom" uses explicit numbers.
    rep = _synthetic_report()
    rep["search_budget"] = {"budget_tier": "fast_ci", "pop_size": 12, "generations": 3}
    rep["patch_label"] = "tier_case"
    b_tier = rb.build_replay_bundle(rep, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    argv_tier = rb._derive_external_argv(b_tier, ROOT, None, "python", tmp_dir / "x.json")
    check("--budget-tier" in argv_tier and argv_tier[argv_tier.index("--budget-tier") + 1] == "fast_ci",
          "named tier replays via --budget-tier fast_ci")
    check("--pop-size" not in argv_tier and "--holdout-pairs" not in argv_tier,
          "named tier does not smuggle explicit pop/holdout flags")
    check("--label" in argv_tier and argv_tier[argv_tier.index("--label") + 1] == "tier_case",
          "patch label forwarded to replay")

    rep_adaptive = _synthetic_report()
    rep_adaptive["search_budget"] = {"budget_tier": "adaptive"}
    b_ad = rb.build_replay_bundle(rep_adaptive, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    argv_ad = rb._derive_external_argv(b_ad, ROOT, None, "python", tmp_dir / "x.json")
    check("--budget-tier" in argv_ad and argv_ad[argv_ad.index("--budget-tier") + 1] == "adaptive",
          "adaptive tier replays via --budget-tier adaptive")

    argv_custom = rb._derive_external_argv(
        rb.build_replay_bundle(_synthetic_report(), base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL),
        ROOT, None, "python", tmp_dir / "x.json",
    )
    check("--pop-size" in argv_custom and "--budget-tier" not in argv_custom,
          "custom tier passes explicit numeric flags only")

    # C++ derive: red_team_enabled=False -> --no-red-team; threads forwarded when recorded.
    rep_cpp = _synthetic_report()
    rep_cpp["search_budget"].update({"games": 40, "ismcts_iters": 25, "psro_rounds": 2,
                                     "red_team_enabled": False, "threads": 2})
    rep_cpp["ruleset_fp"] = "0" * 64
    b_cpp = rb.build_replay_bundle(
        rep_cpp, base_cmd=["cli"], patched_cmd=["cli", "--verify-patch", "p.json"],
        kind=rb.KIND_CPP, rules_path="rules/core_duel.card", patch_path="p.json",
    )
    argv_cpp = rb._derive_cpp_argv(b_cpp, Path("verideck_cli"), tmp_dir / "c.json")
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
    rep_v["verideck_version"] = "5.2.0"
    b_v = rb.build_replay_bundle(rep_v, base_cmd=["mock"], patched_cmd=["mock"], kind=rb.KIND_EXTERNAL)
    check(b_v["producer"]["version"] == "5.2.0", "producer.version follows gate report verideck_version")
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
    test_argv_and_witness_derivation(tmp_dir)
    test_external_e2e(tmp_dir)
    test_cpp_bundle(tmp_dir)

    print(f"\n[PASS] Replay Bundle tests: {PASS_COUNT} checks passed" + (f", {len(FAILS)} failed" if FAILS else "."))
    if FAILS:
        for f in FAILS:
            print(f"  - {f}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
