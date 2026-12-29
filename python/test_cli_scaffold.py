#!/usr/bin/env python3
"""
VeriDeck v6.1.0 `verideck init-adapter` scaffold tests.

Run: python python/test_cli_scaffold.py  (exit 0 = PASS, 1 = FAIL)

Covers:
  * `init-adapter` generates a self-contained Python (and Node, when `node` is
    on PATH) `verideck.sim.v1` starter server into the requested directory.
  * The generated Python starter passes the full `verideck.sim.v1` doctor
    (handshake, schema, determinism, replay witness, robustness, graceful quit).
  * Existing `version` / `--help` behavior is not regressed.
  * Argument validation returns exit code 2 on bad/missing arguments.
  * Overwrite guard (`--force` required), `--out` existing-file rejection and
    null/invalid seed tolerance in the generated starter.

Temporary artifacts live under build/scaffold_test/ (build/ is gitignored).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent
sys.path.insert(0, str(PY_DIR))

import sim_protocol as sp  # noqa: E402
import verideck_cli  # noqa: E402

TMP_DIR = ROOT / "build" / "scaffold_test"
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


def run_cli(argv: List[str]) -> Tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, str(PY_DIR / "verideck_cli.py")] + argv,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return int(proc.returncode), proc.stdout, proc.stderr


def _assert_doctor_compliant(rep: Dict[str, Any], label: str) -> None:
    check(rep["passed"] is True, f"{label}: doctor passed=true")
    check(rep["compliant"] is True, f"{label}: doctor compliant=true")
    check(rep["exit_code"] == sp.EXIT_OK, f"{label}: exit code 0")
    check(rep["protocol"] == sp.SIM_PROTOCOL_VERSION, f"{label}: protocol is verideck.sim.v1")
    check(rep["verdict"] == f"{sp.SIM_PROTOCOL_VERSION} {sp.VERDICT_COMPLIANT}", f"{label}: verdict compliant")
    failed_checks = [k for k, v in rep["checks"].items() if not v.get("passed")]
    check(not failed_checks, f"{label}: every check passed (failed: {failed_checks})")


def test_existing_cli_commands_intact() -> None:
    rc, _out, _err = run_cli(["version"])
    check(rc == 0, f"existing `verideck version` still exits 0 (got {rc})")
    rc, out, _err = run_cli(["--help"])
    check(rc == 0, f"existing `verideck --help` still exits 0 (got {rc})")
    check("init-adapter" in out, "help text lists the init-adapter subcommand")


def test_scaffold_python_and_doctor() -> None:
    out_dir = TMP_DIR / "py"
    rc, out, err = run_cli([
        "init-adapter", "--lang", "python", "--out", str(out_dir), "--name", "DemoAdapter",
    ])
    check(rc == 0, f"python init-adapter exits 0 (got {rc}; stderr={err.strip()})")
    starter = out_dir / "adapter_server.py"
    check(starter.exists(), "python starter file written")
    if not starter.exists():
        return
    text = starter.read_text(encoding="utf-8")
    check("DemoAdapter" in text, "starter embeds the requested adapter name")
    check("verideck.sim.v1" in text, "starter pins protocol_version")
    check("CATALOG" in text and "simulate" in text, "starter defines catalog and simulate")

    rep = sp.diagnose_simulator([sys.executable, str(starter)], bench_matches=20)
    _assert_doctor_compliant(rep, "python starter")

    raw = starter.read_bytes()
    try:
        raw.decode("utf-8", errors="strict")
        check("\ufffd" not in raw.decode("utf-8"), "python starter is valid UTF-8 without U+FFFD")
    except UnicodeDecodeError as exc:
        check(False, f"python starter is valid UTF-8: {exc}")

    # Starter must not crash on a null/absent seed (structured JSON reply instead).
    proc = subprocess.run(
        [sys.executable, str(starter)],
        input='{"op":"simulate","build_p0":[0,1],"build_p1":[0,1],"seed":null,"record_replay":false}\n{"op":"quit"}\n',
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
    )
    reply_ok = False
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("winner") in (0, 1) and "error" not in obj:
            reply_ok = True
    check(reply_ok, "python starter tolerates seed=null with a structured simulate reply")


def test_scaffold_node_and_doctor() -> None:
    node = shutil.which("node")
    if node is None:
        check(True, "node not on PATH: Node scaffold doctor check skipped")
        return
    out_dir = TMP_DIR / "node"
    rc, out, err = run_cli([
        "init-adapter", "--lang", "node", "--out", str(out_dir), "--name", "DemoNodeAdapter",
    ])
    check(rc == 0, f"node init-adapter exits 0 (got {rc}; stderr={err.strip()})")
    starter = out_dir / "adapter_server.js"
    check(starter.exists(), "node starter file written")
    if not starter.exists():
        return
    text = starter.read_text(encoding="utf-8")
    check("DemoNodeAdapter" in text, "node starter embeds the requested adapter name")
    rep = sp.diagnose_simulator([node, str(starter)], bench_matches=20)
    _assert_doctor_compliant(rep, "node starter")


def test_argument_validation() -> None:
    rc, _out, err = run_cli(["init-adapter", "--out", str(TMP_DIR / "bad1")])
    check(rc == 2, f"missing --lang exits 2 (got {rc})")

    rc, _out, err = run_cli(["init-adapter", "--lang", "rust", "--out", str(TMP_DIR / "bad2")])
    check(rc == 2, f"unsupported --lang exits 2 (got {rc})")

    rc, _out, err = run_cli(["init-adapter", "--lang", "python"])
    check(rc == 2, f"missing --out exits 2 (got {rc})")

    rc, _out, err = run_cli([
        "init-adapter", "--lang", "python", "--out", str(TMP_DIR / "bad3"), "--name", "Bad Name!",
    ])
    check(rc == 2, f"invalid --name exits 2 (got {rc})")

    rc, _out, err = run_cli(["init-adapter", "--bogus"])
    check(rc == 2, f"unknown argument exits 2 (got {rc})")

    rc, _out, err = run_cli([
        "init-adapter", "--lang", "python", "--out", str(TMP_DIR / "bad4"), "--name", "Bad Name!",
    ])
    check("Bad Name" not in err or "must" in err, "invalid --name error message is structured")


def test_scaffold_overwrite_guard_and_out_file() -> None:
    out_dir = TMP_DIR / "guard"
    rc, out, err = run_cli([
        "init-adapter", "--lang", "python", "--out", str(out_dir), "--name", "GuardedAdapter",
    ])
    check(rc == 0, f"guard: first scaffold exits 0 (got {rc}; stderr={err.strip()})")
    starter = out_dir / "adapter_server.py"
    before = starter.read_text(encoding="utf-8") if starter.exists() else ""

    rc, out, err = run_cli([
        "init-adapter", "--lang", "python", "--out", str(out_dir), "--name", "OverwriteAttempt",
    ])
    check(rc == 2, f"guard: second scaffold without --force exits 2 (got {rc})")
    check("--force" in err, "guard: refusal explains --force")
    after = starter.read_text(encoding="utf-8") if starter.exists() else ""
    check(before == after and "OverwriteAttempt" not in after, "guard: existing starter left unchanged")

    rc, out, err = run_cli([
        "init-adapter", "--lang", "python", "--out", str(out_dir), "--name", "ForcedAdapter", "--force",
    ])
    check(rc == 0, f"guard: scaffold --force exits 0 (got {rc}; stderr={err.strip()})")
    forced = starter.read_text(encoding="utf-8") if starter.exists() else ""
    check("ForcedAdapter" in forced, "guard: --force overwrites starter with new name")

    blocker = TMP_DIR / "out_is_a_file"
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("not a dir", encoding="utf-8")
    rc, out, err = run_cli(["init-adapter", "--lang", "python", "--out", str(blocker)])
    check(rc == 2, f"guard: --out existing file exits 2 (got {rc})")
    check("Traceback" not in err and "not a directory" in err, "guard: --out file error is structured (no traceback)")


def main() -> int:
    shutil.rmtree(TMP_DIR, ignore_errors=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    test_existing_cli_commands_intact()
    test_scaffold_python_and_doctor()
    test_scaffold_node_and_doctor()
    test_argument_validation()
    test_scaffold_overwrite_guard_and_out_file()

    print(f"\n[PASS] CLI scaffold tests: {PASS_COUNT} checks passed" + (f", {len(FAILS)} failed" if FAILS else "."))
    if FAILS:
        for f in FAILS:
            print(f"  - {f}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
