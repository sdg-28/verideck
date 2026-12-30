#!/usr/bin/env python3
"""
VeriDeck v6.2.0 SDK certification layer tests (`verideck.sim.v1` compliant report/badge).

Run: python python/test_sim_protocol_certification.py  (exit 0 = PASS, 1 = FAIL)

Covers:
  * Compliant target (Python SDK demo server): structured `compliant` / `verdict` /
    `protocol` fields, exit code 0, Markdown report + green SVG badge + certification JSON.
  * Non-compliant fixture (incompatible protocol version): `compliant=false`,
    `verdict="verideck.sim.v1 non-compliant"`, exit code 1, red badge, no crash.
  * Unspawnable command: non-compliant, exit 1, no traceback.
  * Report/badge write failure: distinct exit code 2.
  * UTF-8 cleanliness of the files owned by this change.

Temporary artifacts live under build/certification_test/ (build/ is gitignored).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

PY_DIR = Path(__file__).resolve().parent
ROOT = PY_DIR.parent
sys.path.insert(0, str(PY_DIR))

import sim_protocol as sp  # noqa: E402

SIM_PY = PY_DIR / "sim_protocol.py"
SDK_PY = ROOT / "sdk" / "python" / "verideck_sdk.py"
TMP_DIR = ROOT / "build" / "certification_test"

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


def run_cli(args: List[str]) -> Tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, str(SIM_PY)] + args,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return int(proc.returncode), proc.stdout, proc.stderr


def write_fixture(path: Path, code: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(code, encoding="utf-8")


BAD_VERSION_FIXTURE = (
    "import json, sys\n"
    "for line in sys.stdin:\n"
    "    line = line.strip()\n"
    "    if not line:\n"
    "        continue\n"
    "    req = json.loads(line)\n"
    "    if req['op'] == 'info':\n"
    "        print(json.dumps({\n"
    "            'protocol_version': 'verideck.sim.v99',\n"
    "            'name': 'BadVersionServer',\n"
    "            'build_size': 2,\n"
    "            'catalog': [{'id': 0, 'name': 'A'}, {'id': 1, 'name': 'B'}],\n"
    "        }), flush=True)\n"
    "    elif req['op'] == 'quit':\n"
    "        break\n"
)


def _assert_compliant_artifact(rep: Dict[str, Any]) -> None:
    check(rep["passed"] is True, "compliant run reports passed=true")
    check(rep["compliant"] is True, "compliant run reports compliant=true")
    check(rep["protocol"] == sp.SIM_PROTOCOL_VERSION, "protocol field is verideck.sim.v1")
    check(rep["protocol_version"] == sp.SIM_PROTOCOL_VERSION, "legacy protocol_version field preserved")
    check(rep["verdict"] == f"{sp.SIM_PROTOCOL_VERSION} {sp.VERDICT_COMPLIANT}", "verdict is compliant string")
    check(rep["exit_code"] == sp.EXIT_OK, "compliant exit code is 0")
    check(rep["doctor_version"] == sp.DOCTOR_VERSION, "doctor_version matches runtime DOCTOR_VERSION")
    check(all(c.get("passed") for c in rep["checks"].values()), "every check passed")
    check("robustness" in rep["checks"], "robustness check is present")

    md = sp.render_markdown_report(rep)
    check(f"{sp.SIM_PROTOCOL_VERSION} {sp.VERDICT_COMPLIANT}" in md, "report markdown contains compliant verdict")
    svg = sp.render_badge_svg(rep)
    check("#4c1" in svg, "compliant badge uses green #4c1")
    check(sp.VERDICT_COMPLIANT in svg and sp.VERDICT_NONCOMPLIANT not in svg, "badge text is compliant only")


def _assert_noncompliant_artifact(rep: Dict[str, Any]) -> None:
    check(rep["passed"] is False, "non-compliant run reports passed=false")
    check(rep["compliant"] is False, "non-compliant run reports compliant=false")
    check(rep["verdict"] == f"{sp.SIM_PROTOCOL_VERSION} {sp.VERDICT_NONCOMPLIANT}", "verdict is non-compliant string")
    check(rep["exit_code"] == sp.EXIT_NONCOMPLIANT, "non-compliant exit code is 1")

    md = sp.render_markdown_report(rep)
    check(sp.VERDICT_NONCOMPLIANT in md, "report markdown contains non-compliant verdict")
    svg = sp.render_badge_svg(rep)
    check("#e05d44" in svg, "non-compliant badge uses red #e05d44")
    check(sp.VERDICT_NONCOMPLIANT in svg and "#4c1" not in svg, "badge text is non-compliant only")


def test_inprocess_compliant() -> None:
    rep = sp.diagnose_simulator([sys.executable, str(SDK_PY), "--demo"], bench_matches=30)
    _assert_compliant_artifact(rep)

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    report_out = TMP_DIR / "compliant_report.md"
    badge_out = TMP_DIR / "compliant_badge.svg"
    json_out = TMP_DIR / "compliant_report.json"
    sp.write_certification_outputs(rep, report_out=str(report_out), badge_out=str(badge_out), json_report_out=str(json_out))

    md = report_out.read_text(encoding="utf-8")
    svg = badge_out.read_text(encoding="utf-8")
    saved = json.loads(json_out.read_text(encoding="utf-8"))
    check(f"{sp.SIM_PROTOCOL_VERSION} {sp.VERDICT_COMPLIANT}" in md, "written report contains compliant verdict")
    check("#4c1" in svg and sp.VERDICT_COMPLIANT in svg, "written badge is compliant green")
    check(saved["compliant"] is True and saved["verdict"] == rep["verdict"], "written JSON matches in-process result")


def test_cli_compliant() -> None:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    report_out = TMP_DIR / "cli_compliant_report.md"
    badge_out = TMP_DIR / "cli_compliant_badge.svg"
    json_out = TMP_DIR / "cli_compliant_report.json"
    cmd = f"python {SDK_PY.relative_to(ROOT)} --demo"
    rc, out, err = run_cli(
        ["--cmd", cmd, "--report-out", str(report_out), "--badge-out", str(badge_out), "--json-report", str(json_out)]
    )
    check(rc == sp.EXIT_OK, f"CLI compliant exit code 0 (got {rc})")
    check("Traceback" not in err, "CLI compliant run has no traceback")
    check(f"{sp.SIM_PROTOCOL_VERSION} {sp.VERDICT_COMPLIANT}" in out, "console prints compliant verdict")

    saved = json.loads(json_out.read_text(encoding="utf-8"))
    check(saved["compliant"] is True, "CLI JSON compliant=true")
    check(saved["verdict"] == f"{sp.SIM_PROTOCOL_VERSION} {sp.VERDICT_COMPLIANT}", "CLI JSON verdict compliant")
    check(sp.VERDICT_COMPLIANT in report_out.read_text(encoding="utf-8"), "CLI report compliant")
    check("#4c1" in badge_out.read_text(encoding="utf-8"), "CLI badge green")


def test_inprocess_noncompliant() -> None:
    fixture = TMP_DIR / "bad_version_server.py"
    write_fixture(fixture, BAD_VERSION_FIXTURE)
    rep = sp.diagnose_simulator([sys.executable, str(fixture)], rpc_timeout_sec=3.0)
    _assert_noncompliant_artifact(rep)
    check(rep["checks"]["handshake_info"]["passed"] is False, "handshake check failed on bad version")


def test_cli_noncompliant() -> None:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    fixture = TMP_DIR / "bad_version_server.py"
    write_fixture(fixture, BAD_VERSION_FIXTURE)
    report_out = TMP_DIR / "cli_noncompliant_report.md"
    badge_out = TMP_DIR / "cli_noncompliant_badge.svg"
    json_out = TMP_DIR / "cli_noncompliant_report.json"
    rc, out, err = run_cli(
        ["--cmd", f"python {fixture}", "--report-out", str(report_out), "--badge-out", str(badge_out),
         "--json-report", str(json_out)]
    )
    check(rc == sp.EXIT_NONCOMPLIANT, f"CLI non-compliant exit code 1 (got {rc})")
    check("Traceback" not in err, "CLI non-compliant run has no traceback")
    check(sp.VERDICT_NONCOMPLIANT in out, "console prints non-compliant verdict")

    saved = json.loads(json_out.read_text(encoding="utf-8"))
    check(saved["compliant"] is False, "CLI JSON compliant=false")
    check(saved["verdict"] == f"{sp.SIM_PROTOCOL_VERSION} {sp.VERDICT_NONCOMPLIANT}", "CLI JSON verdict non-compliant")
    check(sp.VERDICT_NONCOMPLIANT in report_out.read_text(encoding="utf-8"), "CLI report non-compliant")
    check("#e05d44" in badge_out.read_text(encoding="utf-8"), "CLI badge red")


def test_cli_bad_command() -> None:
    rc, out, err = run_cli(["--cmd", "definitely_missing_binary_xyz"])
    check(rc == sp.EXIT_NONCOMPLIANT, f"unspawnable command exit 1 (got {rc})")
    check(sp.VERDICT_NONCOMPLIANT in out, "unspawnable command reports non-compliant")
    check("Traceback" not in err, "unspawnable command has no traceback")


def test_cli_report_write_failure() -> None:
    # Report-out pointing at an existing directory forces an OSError on write.
    rc, _out, err = run_cli(["--cmd", f"python {SDK_PY.relative_to(ROOT)} --demo", "--report-out", str(TMP_DIR)])
    check(rc == sp.EXIT_CERTIFICATION_IO_ERROR, f"report write failure exit 2 (got {rc})")
    check("Failed to write certification output" in err, "write failure surfaces a clear message")


def test_owned_files_utf8() -> None:
    owned = [
        SIM_PY,
        Path(__file__).resolve(),
        ROOT / "docs" / "SDK_CERTIFICATION.md",
        ROOT / "docs" / "examples" / "sdk_certification_report.md",
        ROOT / "docs" / "badges" / "verideck-sim-v1-compliant.svg",
    ]
    for f in owned:
        check(f.exists(), f"owned file present: {f.relative_to(ROOT)}")
        if not f.exists():
            continue
        raw = f.read_bytes()
        try:
            text = raw.decode("utf-8")
            check("\ufffd" not in text, f"no U+FFFD in {f.name}")
        except UnicodeDecodeError as exc:
            check(False, f"{f.name} is valid UTF-8: {exc}")


def main() -> int:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    test_inprocess_compliant()
    test_cli_compliant()
    test_inprocess_noncompliant()
    test_cli_noncompliant()
    test_cli_bad_command()
    test_cli_report_write_failure()
    test_owned_files_utf8()

    print(f"\n[PASS] Certification tests: {PASS_COUNT} checks passed" + (f", {len(FAILS)} failed" if FAILS else "."))
    if FAILS:
        for f in FAILS:
            print(f"  - {f}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
