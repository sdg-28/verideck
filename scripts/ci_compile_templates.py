#!/usr/bin/env python3
"""
CI helper: compile the C# / Go / Rust polyglot SDK templates and run the
`verideck.sim.v1` protocol doctor against each compiled binary.

The Node.js template is already exercised by `scripts/verify_release.py`
(`node-template-doctor`); this script covers the three natively compiled
templates under `examples/sdk_templates/`:

  - UnityHeadlessServer.cs  (.NET 8 console app, System.Text.Json only, no UnityEngine)
  - go_stdio_server.go      (Go stdlib only)
  - rust_stdio_server.rs    (rustc, zero external crates)

Per-language outcome:
  PASS  : template compiled and the protocol doctor reported `passed: true`
  FAIL  : compilation failed, or the doctor failed / reported `passed: false`
  SKIP  : the required toolchain (SDK/compiler) is absent on this runner

The script never writes outside its work/log directories and never modifies
the tracked template sources.  It does NOT modify `python/sim_protocol.py`;
the doctor is invoked through its existing public CLI (`--cmd`, `--out-json`).

Usage:
  python scripts/ci_compile_templates.py
  python scripts/ci_compile_templates.py --log-dir build/release_verify/template_compile \
      --work-dir build/template_binaries
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = REPO_ROOT / "examples" / "sdk_templates"
SIM_PROTOCOL = REPO_ROOT / "python" / "sim_protocol.py"

CSHARP_SOURCE = "UnityHeadlessServer.cs"
GO_SOURCE = "go_stdio_server.go"
RUST_SOURCE = "rust_stdio_server.rs"

CSHARP_CSPROJ = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <OutputType>Exe</OutputType>
    <Nullable>enable</Nullable>
    <ImplicitUsings>disable</ImplicitUsings>
    <RootNamespace>VeriDeckSdkTemplate</RootNamespace>
    <AssemblyName>UnityHeadlessServer</AssemblyName>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <DebugType>none</DebugType>
    <DebugSymbols>false</DebugSymbols>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="UnityHeadlessServer.cs" />
  </ItemGroup>
</Project>
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(argv: Sequence[str], cwd: Optional[Path] = None,
         timeout: Optional[float] = None) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            list(argv),
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            env=os.environ.copy(),
        )
        return proc.returncode, (proc.stdout or b"").decode("utf-8", errors="replace")
    except FileNotFoundError as exc:
        return 127, f"[exec error] {exc}"
    except subprocess.TimeoutExpired as exc:
        out = ""
        if exc.stdout:
            out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout)
        return 124, f"[timeout after {timeout}s]\n{out}"


def _exe_suffix() -> str:
    return ".exe" if os.name == "nt" else ""


def run_doctor(adapter_argv: List[str], report_path: Path) -> tuple[int, Dict[str, object]]:
    """Invoke `python python/sim_protocol.py --cmd <adapter> --out-json <report>."""
    cmd_str = " ".join(_quote(a) for a in adapter_argv)
    argv = [sys.executable, str(SIM_PROTOCOL), "--cmd", cmd_str, "--out-json", str(report_path)]
    rc, out = _run(argv, timeout=60.0)
    report: Dict[str, object] = {}
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            report = {"parse_error": f"{exc!r}"}
    report["_cli_stdout_tail"] = out[-2000:]
    return rc, report


def _quote(arg: str) -> str:
    if " " in arg or "\t" in arg:
        return f'"{arg}"'
    return arg


def check_dotnet_sdk(dotnet: str) -> tuple[bool, str]:
    rc, out = _run([dotnet, "--list-sdks"], timeout=30.0)
    sdks = [line.strip() for line in out.splitlines() if line.strip()]
    if rc == 0 and sdks:
        return True, "; ".join(sdks)
    return False, f"no .NET SDK installed (runtime-only?): {out.strip()[:200]}"


def compile_csharp(work: Path, log_dir: Path) -> Dict[str, object]:
    result: Dict[str, object] = {"language": "csharp", "source": CSHARP_SOURCE}
    dotnet = shutil.which("dotnet")
    if not dotnet:
        result.update(status="SKIP", notes=["dotnet not found on PATH"])
        return result
    sdk_ok, sdk_info = check_dotnet_sdk(dotnet)
    result["toolchain"] = sdk_info
    if not sdk_ok:
        result.update(status="SKIP", notes=[".NET SDK missing; cannot `dotnet build`"])
        return result

    csharp_dir = work / "csharp"
    bin_dir = csharp_dir / "bin"
    csharp_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(TEMPLATES / CSHARP_SOURCE, csharp_dir / CSHARP_SOURCE)
    (csharp_dir / "VerideckTemplate.csproj").write_text(CSHARP_CSPROJ, encoding="utf-8")

    rc, out = _run(
        [dotnet, "build", str(csharp_dir / "VerideckTemplate.csproj"),
         "-c", "Release", "-o", str(bin_dir), "--nologo", "--verbosity", "minimal"],
        timeout=180.0,
    )
    (log_dir / "csharp-compile.log").write_text(out, encoding="utf-8")
    result["compile_rc"] = rc
    if rc != 0:
        result.update(status="FAIL", notes=["dotnet build failed; see csharp-compile.log"])
        return result

    dll = bin_dir / "UnityHeadlessServer.dll"
    if not dll.exists():
        result.update(status="FAIL", notes=[f"expected {dll.name} not produced by dotnet build"])
        return result

    report_path = log_dir / "csharp-doctor.json"
    doctor_rc, report = run_doctor([dotnet, str(dll)], report_path)
    passed = bool(report.get("passed"))
    result.update(
        status="PASS" if (doctor_rc == 0 and passed) else "FAIL",
        artifact=str(dll.relative_to(REPO_ROOT)),
        doctor_rc=doctor_rc,
        doctor_report=str(report_path.relative_to(REPO_ROOT)),
        doctor_passed=passed,
        notes=["doctor errors: " + "; ".join(report.get("errors", []))] if report.get("errors") else [],
    )
    return result


def compile_go(work: Path, log_dir: Path) -> Dict[str, object]:
    result: Dict[str, object] = {"language": "go", "source": GO_SOURCE}
    go = shutil.which("go")
    if not go:
        result.update(status="SKIP", notes=["go not found on PATH"])
        return result
    rc, out = _run([go, "version"], timeout=30.0)
    result["toolchain"] = out.strip().splitlines()[0] if out.strip() else "go"

    binary = work / ("go_arena" + _exe_suffix())
    go_rc, go_out = _run([go, "build", "-o", str(binary), str(TEMPLATES / GO_SOURCE)], timeout=180.0)
    (log_dir / "go-compile.log").write_text(go_out, encoding="utf-8")
    result["compile_rc"] = go_rc
    if go_rc != 0 or not binary.exists():
        result.update(status="FAIL", notes=["go build failed; see go-compile.log"])
        return result

    report_path = log_dir / "go-doctor.json"
    doctor_rc, report = run_doctor([str(binary)], report_path)
    passed = bool(report.get("passed"))
    result.update(
        status="PASS" if (doctor_rc == 0 and passed) else "FAIL",
        artifact=str(binary.relative_to(REPO_ROOT)),
        doctor_rc=doctor_rc,
        doctor_report=str(report_path.relative_to(REPO_ROOT)),
        doctor_passed=passed,
        notes=["doctor errors: " + "; ".join(report.get("errors", []))] if report.get("errors") else [],
    )
    return result


def compile_rust(work: Path, log_dir: Path) -> Dict[str, object]:
    result: Dict[str, object] = {"language": "rust", "source": RUST_SOURCE}
    rustc = shutil.which("rustc")
    if not rustc:
        result.update(status="SKIP", notes=["rustc not found on PATH"])
        return result
    rc, out = _run([rustc, "--version"], timeout=30.0)
    result["toolchain"] = out.strip().splitlines()[0] if out.strip() else "rustc"

    binary = work / ("rust_arena" + _exe_suffix())
    rs_rc, rs_out = _run([rustc, "-O", str(TEMPLATES / RUST_SOURCE), "-o", str(binary)], timeout=180.0)
    (log_dir / "rust-compile.log").write_text(rs_out, encoding="utf-8")
    result["compile_rc"] = rs_rc
    if rs_rc != 0 or not binary.exists():
        result.update(status="FAIL", notes=["rustc compile failed; see rust-compile.log"])
        return result

    report_path = log_dir / "rust-doctor.json"
    doctor_rc, report = run_doctor([str(binary)], report_path)
    passed = bool(report.get("passed"))
    result.update(
        status="PASS" if (doctor_rc == 0 and passed) else "FAIL",
        artifact=str(binary.relative_to(REPO_ROOT)),
        doctor_rc=doctor_rc,
        doctor_report=str(report_path.relative_to(REPO_ROOT)),
        doctor_passed=passed,
        notes=["doctor errors: " + "; ".join(report.get("errors", []))] if report.get("errors") else [],
    )
    return result


def static_template_check(log_dir: Path) -> Dict[str, object]:
    """Static schema-field consistency check over all 4 shipped templates."""
    argv = [sys.executable, str(SIM_PROTOCOL), "--check-templates"]
    rc, out = _run(argv, timeout=30.0)
    (log_dir / "check-templates.log").write_text(out, encoding="utf-8")
    ok = rc == 0
    return {"status": "PASS" if ok else "FAIL", "rc": rc,
            "log": str((log_dir / "check-templates.log").relative_to(REPO_ROOT))}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile and doctor C#/Go/Rust VeriDeck SDK templates")
    ap.add_argument("--log-dir", default="build/release_verify/template_compile",
                    help="Per-step logs and doctor JSON reports")
    ap.add_argument("--work-dir", default="build/template_binaries",
                    help="Intermediate compiled binaries and C# project")
    args = ap.parse_args(argv)

    log_dir = Path(args.log_dir)
    work_dir = Path(args.work_dir)
    if not log_dir.is_absolute():
        log_dir = REPO_ROOT / log_dir
    if not work_dir.is_absolute():
        work_dir = REPO_ROOT / work_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    results: Dict[str, object] = {}
    results["csharp"] = compile_csharp(work_dir, log_dir)
    results["go"] = compile_go(work_dir, log_dir)
    results["rust"] = compile_rust(work_dir, log_dir)
    static = static_template_check(log_dir)

    statuses = [r["status"] for r in results.values()]
    failed = [k for k, r in results.items() if r["status"] == "FAIL"]
    skipped = [k for k, r in results.items() if r["status"] == "SKIP"]
    overall = "FAIL" if failed or static["status"] == "FAIL" else "PASS"

    summary = {
        "schema": "verideck.template_compile.v1",
        "generated_at": _utc_now(),
        "root": str(REPO_ROOT),
        "platform": sys.platform,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "static_check_templates": static,
        "results": results,
        "failed": failed,
        "skipped": skipped,
        "result": overall,
    }
    summary_path = log_dir / "template_compile_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=== VeriDeck template compile & doctor ===", flush=True)
    for lang, r in results.items():
        print(f"  [{r['status']}] {lang} ({r.get('artifact', '-')})", flush=True)
        for note in r.get("notes", []):
            if note:
                print(f"        {note}", flush=True)
    print(f"  [{static['status']}] static check-templates", flush=True)
    print(f"RESULT: {overall} (failed={failed}, skipped={skipped})", flush=True)
    print(f"summary: {summary_path}", flush=True)
    return 1 if overall == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
