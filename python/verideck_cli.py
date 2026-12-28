#!/usr/bin/env python3
"""
VeriDeck v5.2.0 Unified Command-Line Interface (`verideck`).

Provides a single ergonomic CLI entry point wrapping all VeriDeck CI/CD, balancing,
protocol diagnostics, unified project configuration, reporting, workbench, and benchmark workflows:

  verideck run          Execute gate / autobalance / doctor from `verideck.project.json`
  verideck init         Scaffold a starter `verideck.project.json` configuration
  verideck check-config Strictly validate a `verideck.project.json` file
  verideck doctor       Diagnose any external JSON-Stdio server against `verideck.sim.v1`
  verideck gate         Run zero-glue external JSON-Stdio CI regression gate (exit 0/2)
  verideck autobalance  Run universal external-engine preservation-aware Pareto auto-balancer
  verideck pr-comment   Generate GitHub PR Markdown audit report & Step Summary
  verideck analyze      Analyze C++/external telemetry JSON & emit offline HTML report
  verideck workbench    Launch live local Designer Web Workbench (or --self-test)
  verideck table        Bidirectional CSV/TSV <-> patch.json mapper (`diff`/`apply`/`extract-dsl`)
  verideck replay       Build / validate / replay a verideck.replay.v1 Replay Bundle (v6.0-alpha)
  verideck drill        Run end-to-end Live Combat Drills (实战演练)
  verideck blind-suite  Run 3-genre 30-scenario blind generalization suite & 5-tier budget curve
  verideck version      Print VeriDeck version & available runtime capabilities
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import List, Optional

VERIDECK_CLI_VERSION = "5.2.0"
PY_DIR = Path(__file__).resolve().parent
REPO_ROOT = PY_DIR.parent

if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))


def _print_help() -> None:
    print(f"VeriDeck v{VERIDECK_CLI_VERSION} — Automated Balance Regression Testing CLI")
    print("\nUsage: verideck <subcommand> [args...]\n")
    print("Subcommands:")
    print("  run           Execute gate / autobalance / doctor from verideck.project.json")
    print("  init          Scaffold a starter verideck.project.json file")
    print("  check-config  Strictly validate a verideck.project.json schema")
    print("  doctor        Validate any external JSON-Stdio combat server (verideck.sim.v1)")
    print("  gate          Zero-glue external JSON-Stdio CI regression gate (exit 0 PASS / 2 FAIL)")
    print("  autobalance   Universal external-engine RBF Surrogate-Assisted Pareto auto-balancer")
    print("  pr-comment    Render GitHub PR Markdown audit report & $GITHUB_STEP_SUMMARY")
    print("  analyze       Generate statistical/HTML diff & telemetry balance report")
    print("  workbench     Launch local HTTP Designer Workbench (supports --self-test / --no-cli)")
    print("  table         Bidirectional balance CSV/TSV <-> patch.json mapper")
    print("  replay        Build / validate / replay a verideck.replay.v1 Replay Bundle (v6.0-alpha)")
    print("  drill         Run end-to-end Live Combat Drills (CCG + C++20 5D + LoCM + Polyglot)")
    print("  blind-suite   Run 3-genre 30-scenario blind generalization suite & 5-tier budget curve")
    print("  version       Display VeriDeck version and local binary status")


def _dispatch_script(script_path: Path, rest: List[str]) -> int:
    if not script_path.exists():
        print(f"[VeriDeck] Subcommand script not found at {script_path} (run from repo checkout or editable install).", file=sys.stderr)
        return 1
    proc = subprocess.run([sys.executable, str(script_path)] + rest)
    return int(proc.returncode)


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        _print_help()
        return 0

    cmd, rest = args[0].lower(), args[1:]
    if cmd in ("version", "--version", "-v"):
        cli_found = any(
            (REPO_ROOT / p).exists()
            for p in ("build/verideck_cli.exe", "build/Release/verideck_cli.exe", "build/verideck_cli")
        )
        arena_found = any(
            (REPO_ROOT / p).exists()
            for p in ("build/verideck_cpp_arena_demo.exe", "build/Release/verideck_cpp_arena_demo.exe", "build/verideck_cpp_arena_demo")
        )
        print(f"VeriDeck v{VERIDECK_CLI_VERSION} | verideck_cli={'OK' if cli_found else 'NOT_BUILT'} | cpp_arena={'OK' if arena_found else 'NOT_BUILT'}")
        return 0

    if cmd == "run":
        return _dispatch_script(PY_DIR / "project_config.py", ["run"] + rest)
    if cmd == "init":
        return _dispatch_script(PY_DIR / "project_config.py", ["init"] + rest)
    if cmd in ("check-config", "check"):
        return _dispatch_script(PY_DIR / "project_config.py", ["check"] + rest)

    routes = {
        "doctor": PY_DIR / "sim_protocol.py",
        "gate": PY_DIR / "external_sim_bridge.py",
        "autobalance": PY_DIR / "external_auto_balance.py",
        "pr-comment": PY_DIR / "pr_comment.py",
        "analyze": PY_DIR / "analyze_report.py",
        "workbench": PY_DIR / "workbench.py",
        "table": PY_DIR / "table_patch_mapper.py",
        "replay": PY_DIR / "replay_bundle.py",
        "drill": REPO_ROOT / "benchmarks" / "run_live_combat_drill.py",
        "blind-suite": REPO_ROOT / "benchmarks" / "run_blind_suite_v38.py",
    }
    if cmd not in routes:
        print(f"[VeriDeck] Unknown subcommand: {cmd!r}", file=sys.stderr)
        _print_help()
        return 1
    return _dispatch_script(routes[cmd], rest)


if __name__ == "__main__":
    sys.exit(main())
