#!/usr/bin/env python3
"""
VeriDeck cross-platform release verification (single execution graph).

This is the canonical one-command pre-release regression used locally on Windows/Linux
and by GitHub Actions (`ubuntu-latest` + `windows-latest`).  It ports the v5.1.0
PowerShell execution graph (`scripts/verify_release.ps1`, now a thin wrapper around
this script) to Python so both platforms run the exact same ordered steps.

Profiles:
  --quick   static checks + CMake build + 7 CTest suites + 54 C++ unit suites +
            Python/Node SDK + protocol/template checks + doctored examples + self-tests
            + init-adapter scaffold tests + replay bundle tests + UTF-8 check
            + C++ `--verify-patch` CLI smoke.
  default   everything in --quick plus the slow canonical benchmarks (workbench live,
            8-scenario regression, 5-seed gate ablation, LoCM case study, live combat
            drill, historical replay full, Essence-Wars case study full, power
            calibration) which regenerate the committed canonical reports unless
            --skip-canonical is given.

Every step's combined stdout/stderr is written to `<LogDir>/<step>.log`; a summary
table and `summary.json` are written at the end.  Exit codes: 0 = PASS, 1 = at least
one step failed, 2 = required tool missing (python/cmake).  The script never commits,
tags or pushes.

Usage:
  python scripts/verify_release.py --quick
  python scripts/verify_release.py                      # full canonical
  python scripts/verify_release.py --quick --skip-essence-wars   # CI (no optional engine)
  python scripts/verify_release.py --list               # print the planned step graph
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class StepResult:
    step: str
    status: str  # PASS | FAIL | SKIP | WARN
    seconds: float
    log: str


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def resolve_tool(name: str, explicit: str, env_var: str) -> Optional[str]:
    """Resolve cmake/ctest: explicit -> env var -> PATH -> VS/CMake/CLion fallbacks."""
    if explicit:
        return explicit
    env_val = os.environ.get(env_var)
    if env_val and Path(env_val).exists():
        return env_val
    found = shutil.which(name)
    if found:
        return found
    candidates: List[Path] = []
    if os.name == "nt":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        exe = f"{name}.exe"
        candidates += [
            Path(pf) / "CMake" / "bin" / exe,
            Path(pf86) / "Microsoft Visual Studio" / "2022" / "Community" / "Common7" / "IDE"
            / "CommonExtensions" / "Microsoft" / "CMake" / "CMake" / "bin" / exe,
            Path(pf86) / "Microsoft Visual Studio" / "2022" / "BuildTools" / "Common7" / "IDE"
            / "CommonExtensions" / "Microsoft" / "CMake" / "CMake" / "bin" / exe,
            Path(r"D:\programs\CLion\bin\cmake\win\x64\bin") / exe,
        ]
    else:
        for base in ("/usr/local/bin", "/usr/bin", "/opt/cmake/bin"):
            candidates.append(Path(base) / name)
    for c in candidates:
        if c.exists():
            return str(c)
    return None


class Runner:
    def __init__(
        self,
        args: argparse.Namespace,
        *,
        python_exe: str,
        node_exe: Optional[str],
        cmake_exe: Optional[str],
        ctest_exe: Optional[str],
        log_dir: Path,
        build_dir: Path,
    ) -> None:
        self.args = args
        self.root = REPO_ROOT
        self.python_exe = python_exe
        self.node_exe = node_exe
        self.cmake_exe = cmake_exe
        self.ctest_exe = ctest_exe
        self.log_dir = log_dir
        self.build_dir = build_dir
        self.results: List[StepResult] = []
        self.failed = 0
        self.skipped = 0
        self.warned = 0
        self.aborted = False
        self.env = os.environ.copy()
        self.env["PYTHONUTF8"] = "1"
        self.env["PYTHONIOENCODING"] = "utf-8"

    # ------------------------------------------------------------------ helpers
    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root).as_posix()
        except Exception:
            return str(path)

    def log_path(self, name: str) -> Path:
        return self.log_dir / f"{_safe_name(name)}.log"

    def scratch_path(self, rel_name: str) -> str:
        return self.rel(self.log_dir / rel_name)

    def find_built(self, base: str) -> Optional[str]:
        bd = self.build_dir
        candidates = [
            bd / "Release" / f"{base}.exe",
            bd / f"{base}.exe",
            bd / "Release" / base,
            bd / base,
            bd / "Debug" / f"{base}.exe",
            bd / "Debug" / base,
        ]
        for c in candidates:
            if c.exists():
                return str(c)
        return None

    def exec(self, argv: Sequence[str], timeout: Optional[float] = None) -> Tuple[int, str]:
        try:
            proc = subprocess.run(
                list(argv),
                cwd=str(self.root),
                env=self.env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )
            return proc.returncode, (proc.stdout or b"").decode("utf-8", errors="replace")
        except FileNotFoundError as exc:
            return 127, f"[exec error] {exc}"
        except subprocess.TimeoutExpired as exc:
            out = ""
            if exc.stdout:
                out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout)
            return 124, f"[timeout after {timeout}s]\n{out}"

    def run_cmds(self, cmds: Sequence[Sequence[str]], timeout: Optional[float] = None) -> Tuple[int, str]:
        chunks: List[str] = []
        rc = 0
        for argv in cmds:
            rc, out = self.exec(argv, timeout=timeout)
            chunks.append("$ " + " ".join(str(a) for a in argv) + "\n" + out)
            if rc != 0:
                break
        return rc, "\n".join(chunks)

    def step(
        self,
        name: str,
        cmds: Optional[Sequence[Sequence[str]]] = None,
        *,
        action: Optional[Callable[["Runner"], Tuple[int, str]]] = None,
        validate: Optional[Callable[[int, str], Tuple[bool, str]]] = None,
        skip_reason: Optional[str] = None,
        optional: bool = False,
        fatal: bool = False,
        timeout: Optional[float] = None,
    ) -> None:
        log_file = self.log_path(name)
        if skip_reason:
            self.results.append(StepResult(name, "SKIP", 0.0, str(log_file)))
            self.skipped += 1
            print(f"[SKIP] {name} ({skip_reason})", flush=True)
            return
        t0 = time.perf_counter()
        try:
            if action is not None:
                rc, text = action(self)
            else:
                assert cmds is not None
                rc, text = self.run_cmds(cmds, timeout=timeout)
            if validate is not None:
                ok, why = validate(rc, text)
                if not ok:
                    text += f"\n[verify_release] validation failed: {why}\n"
                    if rc == 0:
                        rc = 1
        except Exception as exc:  # noqa: BLE001 - a crashing step is a failing step
            rc, text = 1, f"[verify_release] step raised: {exc!r}\n"
        elapsed = time.perf_counter() - t0
        try:
            log_file.write_text(text, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] could not write log {log_file}: {exc}", flush=True)
        if rc == 0:
            status = "PASS"
            print(f"[PASS] {name} ({elapsed:.1f}s)", flush=True)
        elif optional:
            status = "WARN"
            self.warned += 1
            print(f"[WARN] {name} (optional, rc={rc}, {elapsed:.1f}s) -> see {log_file}", flush=True)
        else:
            status = "FAIL"
            self.failed += 1
            print(f"[FAIL] {name} (rc={rc}, {elapsed:.1f}s) -> see {log_file}", flush=True)
        self.results.append(StepResult(name, status, round(elapsed, 1), str(log_file)))
        if rc != 0 and fatal and not self.aborted:
            self.aborted = True
            print(f"FATAL: {name} failed; aborting remaining steps", flush=True)


# ---------------------------------------------------------------------- validators
def _val_ctest(rc: int, text: str) -> Tuple[bool, str]:
    if rc != 0:
        return False, f"ctest exited {rc}"
    # CTest 3.x prints "100% tests passed, 0 tests failed out of 7";
    # CTest 4.x (CMake 4 on GitHub runners) omits the zero-failure clause:
    # "100% tests passed out of 7". Accept both, but never a non-zero failure summary.
    m = re.search(r"100%\s+tests\s+passed(?:\s*,\s*0\s+tests\s+failed)?\s+out\s+of\s+(\d+)", text)
    if not m:
        return False, "ctest summary line '100% tests passed[, 0 tests failed] out of N' not found"
    if "The following tests FAILED" in text:
        return False, "ctest reported failed tests"
    if int(m.group(1)) != 7:
        return False, f"expected 7 CTest suites, got {m.group(1)}"
    return True, ""


def _val_cpp_all(rc: int, text: str) -> Tuple[bool, str]:
    if rc != 0:
        return False, f"verideck_tests exited {rc}"
    if "All 54 VeriDeck unit test suites passed" not in text:
        return False, "expected 'All 54 VeriDeck unit test suites passed' in output"
    return True, ""


def _val_contains(needle: str) -> Callable[[int, str], Tuple[bool, str]]:
    def _v(rc: int, text: str) -> Tuple[bool, str]:
        if rc != 0:
            return False, f"exit code {rc}"
        if needle not in text:
            return False, f"missing expected output: {needle!r}"
        return True, ""

    return _v


def _val_rc0(rc: int, text: str) -> Tuple[bool, str]:
    return (rc == 0), ("" if rc == 0 else f"exit code {rc}")


def _val_cert_json(path: str) -> Callable[[int, str], Tuple[bool, str]]:
    """Validate a `sim_protocol.py` certification JSON report (compliant verdict)."""

    def _v(rc: int, text: str) -> Tuple[bool, str]:
        if rc != 0:
            return False, f"exit code {rc}"
        try:
            obj = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            return False, f"certification report unreadable: {exc}"
        if obj.get("compliant") is not True:
            return False, "certification JSON compliant is not true"
        if obj.get("verdict") != "verideck.sim.v1 compliant":
            return False, f"unexpected verdict: {obj.get('verdict')!r}"
        return True, ""

    return _v


# ---------------------------------------------------------------------- step bodies
def build_step_utf8(r: Runner):
    code, out = r.run_cmds([
        [r.python_exe, "python/check_utf8.py"],
        [r.python_exe, "python/check_utf8.py", "--self-test"],
    ])
    ok = code == 0 and "[utf8] scanned=" in out and "utf8 self-test: 7/7" in out
    if not ok and code == 0:
        code = 1
        out += "\n[verify_release] utf8 validation output check failed\n"
    return code, out


def make_then_analyze(example_cmds: List[str], json_rel: str, html_rel: str):
    def _action(r: Runner):
        code1, out1 = r.run_cmds([[r.python_exe] + example_cmds + ["--out-json", json_rel]])
        if code1 != 0:
            return code1, out1
        code2, out2 = r.run_cmds([[r.python_exe, "python/analyze_report.py", json_rel, "--html", html_rel]])
        return code2, out1 + "\n" + out2

    return _action


def build_step_cpp_cli_smoke(r: Runner):
    """Positive (no-op patch) + negative (planted broken card) + cache-isolation CLI gate smoke."""
    cli = r.find_built("verideck_cli")
    if not cli:
        return 1, "[verify_release] verideck_cli binary not found under build/\n"
    smoke_dir = r.log_dir / "cpp_verify_smoke"
    smoke_dir.mkdir(parents=True, exist_ok=True)
    noop = smoke_dir / "noop_patch.json"
    broken = smoke_dir / "broken_patch.json"
    noop.write_text(json.dumps({"cards": [], "rules": {}}, indent=2), encoding="utf-8")
    broken.write_text(
        json.dumps({"cards": [{"name": "Iron Squire", "cost": 1, "atk": 6, "hp": 6}], "rules": {}}, indent=2),
        encoding="utf-8",
    )
    cache = str(smoke_dir / "core_cache.json")
    chunks: List[str] = []

    def _run(label: str, rules: str, patch: Path, out_json: Path, psro: int):
        argv = [
            cli,
            "--rules", rules,
            "--verify-patch", str(patch),
            "--baseline-cache", cache,
            "--games", "30",
            "--iterations", "20",
            "--threads", "2",
            "--psro-rounds", str(psro),
            "--seed", "31001",
            "--out", str(out_json),
        ]
        rc, out = r.exec(argv)
        chunks.append(f"### {label}\n$ {' '.join(argv)}\n{out}\n(exit {rc})\n")
        return rc, out_json

    problems: List[str] = []
    rc_noop, out_noop = _run("noop_patch_expect_PASS", "rules/core_duel.card", noop, smoke_dir / "noop_out.json", 2)
    if rc_noop != 0:
        problems.append(f"no-op patch expected exit 0, got {rc_noop}")
    else:
        try:
            rep = json.loads(out_noop.read_text(encoding="utf-8"))
            if rep.get("gate_passed") is not True:
                problems.append("no-op report gate_passed is not true")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"no-op report unreadable: {exc}")

    rc_broken, out_broken = _run("broken_patch_expect_FAIL_exit2", "rules/core_duel.card", broken, smoke_dir / "broken_out.json", 2)
    if rc_broken != 2:
        problems.append(f"planted broken patch expected exit 2, got {rc_broken}")
    if out_broken.exists():
        try:
            rep = json.loads(out_broken.read_text(encoding="utf-8"))
            if rep.get("gate_passed") is not False:
                problems.append("broken patch report gate_passed is not false")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"broken report unreadable: {exc}")

    rc_cache, _ = _run("cross_ruleset_cache_guard_expect_PASS", "rules/spell_combo.card", noop, smoke_dir / "cache_guard_out.json", 1)
    if rc_cache != 0:
        problems.append(f"cross-ruleset cache guard expected exit 0, got {rc_cache}")

    if problems:
        chunks.append("[verify_release] failures: " + "; ".join(problems) + "\n")
        return 1, "\n".join(chunks)
    chunks.append("[verify_release] cpp --verify-patch CLI smoke: 3/3 OK\n")
    return 0, "\n".join(chunks)


# ---------------------------------------------------------------------- registration
def register_steps(r: Runner) -> None:
    args = r.args
    py = r.python_exe
    log = lambda rel_name: r.scratch_path(rel_name)  # noqa: E731

    # ---- static checks
    r.step("utf8-validation", action=build_step_utf8)

    if r.node_exe:
        r.step(
            "node-syntax",
            cmds=[
                [r.node_exe, "--check", "sdk/node/verideck_sdk.mjs"],
                [r.node_exe, "--check", "examples/sdk_templates/node_stdio_server.mjs"],
            ],
        )
    else:
        r.step("node-syntax", skip_reason="node not found on PATH")

    r.step(
        "compileall",
        cmds=[[py, "-m", "compileall", "-q", "python", "sdk", "benchmarks", "examples", "scripts"]],
    )

    # ---- CMake configure / build / C++
    if (not (r.build_dir / "CMakeCache.txt").exists()) or args.reconfigure:
        r.step(
            "cmake-configure",
            cmds=[[r.cmake_exe, "-S", ".", "-B", r.rel(r.build_dir),
                   "-DCMAKE_BUILD_TYPE=Release", "-DVERIDECK_BUILD_TESTS=ON", "-DVERIDECK_BUILD_CAPI=ON"]],
            fatal=True,
        )
        if r.aborted:
            return
    r.step(
        "cmake-build-release",
        cmds=[[r.cmake_exe, "--build", r.rel(r.build_dir), "--config", "Release", "--parallel", str(args.parallel)]],
        fatal=True,
    )
    if r.aborted:
        return

    if r.ctest_exe:
        r.step(
            "ctest-7-suites",
            cmds=[[r.ctest_exe, "--test-dir", r.rel(r.build_dir), "-C", "Release",
                   "--output-on-failure", "--parallel", str(args.parallel)]],
            validate=_val_ctest,
        )
    else:
        r.step("ctest-7-suites", skip_reason="ctest not found")

    r.step(
        "cpp-unit-all-54",
        action=lambda rr: rr.run_cmds([[rr.find_built("verideck_tests") or "verideck_tests", "--suite", "all"]]),
        validate=_val_cpp_all,
    )

    # ---- Python / Node SDK, protocol, templates, self-tests
    r.step("python-direction-e-topup-tests", cmds=[[py, "python/test_cross_version_topup.py"]])
    r.step("python-holdout-parity-tests", cmds=[[py, "python/test_holdout_parity.py"]])
    r.step("python-sdk-selftest", cmds=[[py, "sdk/python/verideck_sdk.py", "--self-test"]])

    if r.node_exe:
        r.step("node-sdk-selftest", cmds=[[r.node_exe, "sdk/node/verideck_sdk.mjs", "--self-test"]])
        r.step(
            "node-template-doctor",
            cmds=[[py, "python/verideck_cli.py", "doctor", "--cmd", "node examples/sdk_templates/node_stdio_server.mjs --demo"]],
        )
    else:
        r.step("node-sdk-selftest", skip_reason="node not found on PATH")
        r.step("node-template-doctor", skip_reason="node not found on PATH")

    r.step("sim-protocol-selftest", cmds=[[py, "python/sim_protocol.py", "--self-test"]])
    r.step("sim-protocol-check-templates", cmds=[[py, "python/sim_protocol.py", "--check-templates"]])
    sdk_cert_json = log("sdk_certification_report.json")
    r.step(
        "sdk-certification",
        cmds=[[py, "python/sim_protocol.py", "--cmd", "python sdk/python/verideck_sdk.py --demo",
               "--report-out", log("sdk_certification_report.md"),
               "--badge-out", log("sdk_certification_badge.svg"),
               "--json-report", sdk_cert_json]],
        validate=_val_cert_json(sdk_cert_json),
    )
    if r.node_exe:
        node_cert_json = log("node_certification_report.json")
        r.step(
            "node-template-certification",
            cmds=[[py, "python/sim_protocol.py", "--cmd", "node examples/sdk_templates/node_stdio_server.mjs",
                   "--report-out", log("node_certification_report.md"),
                   "--badge-out", log("node_certification_badge.svg"),
                   "--json-report", node_cert_json]],
            validate=_val_cert_json(node_cert_json),
        )
    else:
        r.step("node-template-certification", skip_reason="node not found on PATH")
    r.step("verideck-cli-version", cmds=[[py, "python/verideck_cli.py", "version"]],
           validate=lambda rc, text: (rc == 0 and re.search(r"VeriDeck v\d+\.\d+\.\d+ \| verideck_cli=OK", text) is not None,
                                      "version banner or verideck_cli=OK missing"))
    r.step("verideck-cli-scaffold-tests", cmds=[[py, "python/test_cli_scaffold.py"]],
           validate=lambda rc, text: (rc == 0 and "checks passed" in text,
                                      "init-adapter scaffold test summary missing"))
    r.step("verideck-py-capi-selftest", cmds=[[py, "python/verideck_py.py", "--self-test", "--rules", "rules/core_duel.card"]])
    r.step("project-config-selftest", cmds=[[py, "python/project_config.py", "--self-test"]])
    r.step("autobalance-selftest", cmds=[[py, "python/external_auto_balance.py", "--self-test", "--workers", "2"]])
    r.step("autobalance-perf-parity", cmds=[[py, "python/test_auto_balance_perf_parity.py"]],
           validate=_val_contains("fail=0"))
    r.step("batch-rpc-tests", cmds=[[py, "python/test_batch_rpc.py"]],
           validate=_val_contains("checks passed"))
    r.step("table-patch-mapper-selftest", cmds=[[py, "python/table_patch_mapper.py", "--self-test"]])
    r.step("pr-comment-selftest", cmds=[[py, "python/pr_comment.py", "--self-test"]])
    r.step("workbench-generator-selftest",
           cmds=[[py, "python/workbench_generator.py", "--self-test", "--out", log("wb_selftest.html")]])
    r.step("python-sdk-doctor-demo",
           cmds=[[py, "python/verideck_cli.py", "doctor", "--cmd", "python sdk/python/verideck_sdk.py --demo"]])
    if r.node_exe:
        r.step("node-sdk-doctor-demo",
               cmds=[[py, "python/verideck_cli.py", "doctor", "--cmd", "node sdk/node/verideck_sdk.mjs --demo"]])

    # ---- v6.0.0 trusted-delivery layer: replay bundle + power calibration
    if (r.root / "python" / "replay_bundle.py").exists():
        r.step("replay-bundle-selftest", cmds=[[py, "python/replay_bundle.py", "--self-test"]])
        r.step("python-replay-bundle-tests", cmds=[[py, "python/test_replay_bundle.py"]])
    if (r.root / "benchmarks" / "run_power_calibration.py").exists():
        r.step("power-calibration-selftest", cmds=[[py, "benchmarks/run_power_calibration.py", "--self-test"]])

    # ---- example adapters (gate -> JSON -> HTML diff)
    r.step(
        "mock-stdio-selftest",
        action=make_then_analyze(
            ["examples/mock_stdio_combat_server.py", "--self-test"],
            log("mock_stdio_gate.json"),
            log("mock_stdio_diff.html"),
        ),
    )
    r.step(
        "locm-stdio-selftest",
        action=make_then_analyze(
            ["examples/locm_stdio_server.py", "--self-test"],
            log("locm_stdio_gate.json"),
            log("locm_stdio_diff.html"),
        ),
    )
    r.step(
        "custom-autobattler-adapter",
        action=make_then_analyze(
            ["examples/custom_autobattler_adapter.py"],
            log("autobattler_gate.json"),
            log("autobattler_diff.html"),
        ),
    )
    r.step("historical-replay-selftest", cmds=[[py, "benchmarks/run_historical_patch_replay.py", "--self-test"]])
    r.step("cpp-verify-patch-cli-smoke", action=build_step_cpp_cli_smoke)

    def _external_csv(rr: Runner):
        j = rr.scratch_path("external_csv_telemetry.json")
        h = rr.scratch_path("external_csv_telemetry.html")
        rc, out = rr.run_cmds([[rr.python_exe, "examples/import_external_csv.py",
                                "examples/locm_archetype_matches.csv", "--out", j]])
        if rc != 0:
            return rc, out
        rc2, out2 = rr.run_cmds([[rr.python_exe, "python/analyze_report.py", j, "--html", h]])
        ok = rc2 == 0 and (rr.root / h).exists() and (rr.root / h).stat().st_size > 1000
        if not ok:
            rc2 = rc2 or 1
            out2 += "\n[verify_release] external CSV telemetry HTML report missing or too small\n"
        return rc2, out + "\n" + out2

    r.step("external-csv-analyze-smoke", action=_external_csv)

    if not args.skip_essence_wars:
        r.step("essence-wars-adapter-selftest", cmds=[[py, "examples/essence_wars_stdio_server.py", "--self-test"]])
        r.step("essence-wars-doctor",
               cmds=[[py, "python/verideck_cli.py", "doctor", "--cmd", "python examples/essence_wars_stdio_server.py --serve"]])
        r.step("essence-wars-case-study-selftest",
               cmds=[[py, "benchmarks/run_essence_wars_case_study.py", "--self-test"]])

    if args.quick:
        return

    # ---- full canonical benchmarks
    def _wb_live(rr: Runner):
        cli = rr.find_built("verideck_cli")
        if not cli:
            return 1, "[verify_release] verideck_cli binary not found under build/\n"
        return rr.run_cmds([[rr.python_exe, "python/workbench.py", "--cli", cli, "--self-test"]])

    r.step("workbench-live-selftest", action=_wb_live)

    skip_canon = bool(args.skip_canonical)
    reg_out = log("regression_bench.md") if skip_canon else "benchmarks/REGRESSION_BENCHMARK_REPORT.md"
    r.step("regression-bench-8-scenarios",
           cmds=[[py, "benchmarks/run_regression_bench.py", "--out", reg_out]])
    abl_out = log("gate_ablation.md") if skip_canon else log("gate_ablation_check.md")
    r.step("gate-ablation-fpr-seeds5",
           cmds=[[py, "benchmarks/run_gate_ablation_bench.py", "--seeds", "5", "--workers", "2", "--out", abl_out]])
    locm_out = log("locm_case_study.md") if skip_canon else "benchmarks/LOCM_CASE_STUDY_REPORT.md"
    r.step("locm-case-study",
           cmds=[[py, "benchmarks/run_locm_case_study.py", "--workers", "2", "--out", locm_out]])
    live_out = log("live_combat_drill.md") if skip_canon else "benchmarks/LIVE_COMBAT_DRILL_REPORT.md"
    r.step("live-combat-drill",
           cmds=[[py, "benchmarks/run_live_combat_drill.py", "--workers", "2", "--out", live_out]])

    hist_out = log("historical_replay.md") if skip_canon else ""
    hist_cmd = [py, "benchmarks/run_historical_patch_replay.py", "--workers", "2"]
    if hist_out:
        hist_cmd += ["--report-out", hist_out]
    r.step("historical-replay-full", cmds=[hist_cmd])

    if not args.skip_essence_wars:
        cas_out = log("essence_wars_case_study.md") if skip_canon else ""
        cas_cmd = [py, "benchmarks/run_essence_wars_case_study.py", "--workers", "2"]
        if cas_out:
            cas_cmd += ["--out", cas_out]
        r.step("essence-wars-case-study-full", cmds=[cas_cmd])

    if (r.root / "benchmarks" / "run_power_calibration.py").exists():
        pcal_out = log("power_calibration.md") if skip_canon else "benchmarks/POWER_CALIBRATION_REPORT.md"
        r.step("power-calibration-full",
               cmds=[[py, "benchmarks/run_power_calibration.py", "--out", pcal_out]])


def plan_step_names(args: argparse.Namespace) -> List[str]:
    """Static description of the planned step graph (for --list / documentation)."""
    names = ["utf8-validation", "node-syntax", "compileall", "cmake-build-release", "ctest-7-suites",
             "cpp-unit-all-54", "python-direction-e-topup-tests", "python-holdout-parity-tests",
             "python-sdk-selftest", "node-sdk-selftest",
             "node-template-doctor", "sim-protocol-selftest", "sim-protocol-check-templates",
             "sdk-certification", "node-template-certification", "verideck-cli-version",
             "verideck-cli-scaffold-tests",
             "verideck-py-capi-selftest", "project-config-selftest", "autobalance-selftest",
             "autobalance-perf-parity", "batch-rpc-tests",
             "table-patch-mapper-selftest", "pr-comment-selftest", "workbench-generator-selftest",
             "python-sdk-doctor-demo", "node-sdk-doctor-demo", "replay-bundle-selftest", "python-replay-bundle-tests",
             "power-calibration-selftest", "mock-stdio-selftest", "locm-stdio-selftest", "custom-autobattler-adapter",
             "historical-replay-selftest", "cpp-verify-patch-cli-smoke", "external-csv-analyze-smoke"]
    if not args.skip_essence_wars:
        names += ["essence-wars-adapter-selftest", "essence-wars-doctor", "essence-wars-case-study-selftest"]
    if not args.quick:
        names += ["workbench-live-selftest", "regression-bench-8-scenarios", "gate-ablation-fpr-seeds5",
                  "locm-case-study", "live-combat-drill", "historical-replay-full"]
        if not args.skip_essence_wars:
            names += ["essence-wars-case-study-full"]
        names += ["power-calibration-full"]
    return names


def _validator_self_test() -> int:
    """Guard the text validators against CTest/CMake output format drift (3.x vs 4.x)."""
    cases = [
        (_val_ctest, 0, "100% tests passed, 0 tests failed out of 7\n", True, "ctest 3.x summary"),
        (_val_ctest, 0, "100% tests passed out of 7\nTotal Test time (real) = 36.4 sec", True, "ctest 4.x summary"),
        (_val_ctest, 0, "86% tests passed, 1 tests failed out of 7\n", False, "ctest failure summary rejected"),
        (_val_ctest, 0, "100% tests passed, 0 tests failed out of 7\nThe following tests FAILED:\n", False, "ctest FAILED block rejected"),
        (_val_ctest, 0, "100% tests passed out of 6\n", False, "wrong suite count rejected"),
        (_val_ctest, 1, "100% tests passed, 0 tests failed out of 7\n", False, "non-zero rc rejected"),
        (_val_cpp_all, 0, "All 54 VeriDeck unit test suites passed\n", True, "cpp unit summary"),
        (_val_cpp_all, 0, "All 53 VeriDeck unit test suites passed\n", False, "cpp unit summary strict"),
    ]
    ok = True
    for fn, rc, text, want, label in cases:
        got, _ = fn(rc, text)
        if bool(got) != want:
            print(f"[FAIL] validator self-test: {label} (got {got}, want {want})")
            ok = False
    print(f"[{'PASS' if ok else 'FAIL'}] verify_release validator self-test: {len(cases)} cases")
    return 0 if ok else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="VeriDeck cross-platform one-command release verification")
    ap.add_argument("--self-test", action="store_true", help="Run validator self-test (CTest 3.x/4.x summary formats) and exit")
    ap.add_argument("--quick", action="store_true", help="Skip the slow canonical benchmarks")
    ap.add_argument("--skip-canonical", action="store_true", help="In full mode, write slow benchmarks into LogDir instead of canonical reports")
    ap.add_argument("--skip-essence-wars", action="store_true", help="Skip Essence-Wars engine steps (engine not installed)")
    ap.add_argument("--reconfigure", action="store_true", help="Force a fresh CMake configure")
    ap.add_argument("--cmake", default="", help="Explicit cmake executable path")
    ap.add_argument("--ctest", default="", help="Explicit ctest executable path")
    ap.add_argument("--log-dir", default="", help="Directory for per-step logs and summary.json (default: build/release_verify)")
    ap.add_argument("--build-dir", default="build", help="CMake build directory (default: build)")
    ap.add_argument("--python", default="", help="Python interpreter used for child steps (default: this interpreter)")
    ap.add_argument("--parallel", type=int, default=4, help="Parallelism for cmake build and ctest (default: 4)")
    ap.add_argument("--list", action="store_true", help="Print the planned step names and exit")
    args = ap.parse_args(argv)

    if args.self_test:
        return _validator_self_test()

    if args.list:
        print(json.dumps({"quick": bool(args.quick), "skip_essence_wars": bool(args.skip_essence_wars),
                          "steps": plan_step_names(args),
                          "conditional_steps": ["cmake-configure"],
                          "conditional_steps_note": "cmake-configure runs only when the build dir is not yet configured (or --reconfigure is given); it is not counted in steps"}, indent=2))
        return 0

    root = REPO_ROOT
    python_exe = args.python or sys.executable
    node_exe = shutil.which("node")
    cmake_exe = resolve_tool("cmake", args.cmake, "VERIDECK_CMAKE")
    ctest_exe = resolve_tool("ctest", args.ctest, "VERIDECK_CTEST")

    log_dir = Path(args.log_dir) if args.log_dir else Path("build/release_verify")
    if not log_dir.is_absolute():
        log_dir = root / log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    build_dir = Path(args.build_dir)
    if not build_dir.is_absolute():
        build_dir = root / build_dir

    print("=== VeriDeck release verification (Python) ===", flush=True)
    print(f"root={root} python={python_exe} node={node_exe} cmake={cmake_exe} ctest={ctest_exe} quick={args.quick}", flush=True)

    if not cmake_exe:
        print("FATAL: cmake not found (pass --cmake or set VERIDECK_CMAKE)", flush=True)
        return 2
    if not ctest_exe:
        sib = Path(cmake_exe).parent / ("ctest.exe" if os.name == "nt" else "ctest")
        if sib.exists():
            ctest_exe = str(sib)
        else:
            print("[WARN] ctest not found; ctest step will be skipped", flush=True)

    r = Runner(
        args,
        python_exe=python_exe,
        node_exe=node_exe,
        cmake_exe=cmake_exe,
        ctest_exe=ctest_exe,
        log_dir=log_dir,
        build_dir=build_dir,
    )
    register_steps(r)

    # ---- summary
    print("", flush=True)
    print("=== Summary ===", flush=True)
    header = f"{'Step':<34} {'Status':<7} {'Seconds':>8}  Log"
    print(header, flush=True)
    for res in r.results:
        print(f"{res.step:<34} {res.status:<7} {res.seconds:>8.1f}  {res.log}", flush=True)

    passed = sum(1 for x in r.results if x.status == "PASS")
    summary = {
        "schema": "verideck.release_verify.v1",
        "generated_at": _utc_now(),
        "root": str(root),
        "quick": bool(args.quick),
        "skip_canonical": bool(args.skip_canonical),
        "skip_essence_wars": bool(args.skip_essence_wars),
        "python": python_exe,
        "node": node_exe,
        "cmake": cmake_exe,
        "ctest": ctest_exe,
        "steps": [asdict(x) for x in r.results],
        "passed": passed,
        "failed": r.failed,
        "skipped": r.skipped,
        "warned": r.warned,
        "result": "PASS" if (r.failed == 0 and not r.aborted) else "FAIL",
    }
    summary_path = log_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"logs: {log_dir}", flush=True)
    print(f"summary: {summary_path}", flush=True)

    if r.failed > 0 or r.aborted:
        failed_names = [x.step for x in r.results if x.status == "FAIL"]
        print(f"RESULT: FAIL ({r.failed} step(s) failed, {r.skipped} skipped) failed={failed_names}", flush=True)
        return 1
    print(f"RESULT: PASS ({passed}/{len(r.results)} steps green, {r.skipped} skipped, {r.warned} warned)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())