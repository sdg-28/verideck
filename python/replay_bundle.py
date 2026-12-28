#!/usr/bin/env python3
"""
VeriDeck v6.0-alpha Trusted Delivery Layer — Replay Bundle (`verideck.replay.v1`).

A Replay Bundle is a self-describing, content-addressed record of every input
required to rebuild one VeriDeck balance gate call and reproduce its verdict:
seed, resolved search budget, threshold snapshot, base/patched engine commands,
normalized deterministic witness, and the expected verdict block.

Scope / honesty boundary (see docs/REPLAY_BUNDLE.md):
  * The bundle guarantees *replayability* and a *content digest*. It is NOT a
    signed provenance container, carries no signature, and does not claim to
    detect or resist tampering after the fact.
  * Bit-for-bit replay is only guaranteed on the same platform, engine version
    and floating-point behavior; cross-platform / cross-version float drift can
    legitimately produce mismatches, which are reported field-by-field.

Pure Python standard library only; compatible with Python 3.10+.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

SCHEMA_ID = "verideck.replay.v1"
DEFAULT_TOLERANCE = 1e-9
REPO_ROOT = Path(__file__).resolve().parent.parent

# Dotted verdict paths compared on replay (external + C++ verify-patch share these).
DEFAULT_COMPARE_FIELDS: List[str] = [
    "gate_passed",
    "gate_reasons",
    "base_loss",
    "patched_loss",
    "loss_delta",
    "cross_version.br_wr",
    "cross_version.base_wr",
    "cross_version.causal_delta",
    "cross_version.diff_z",
    "cross_version.ci_low",
    "cross_version.exploit",
    "cross_version.games",
    "cross_version.top_up_triggered",
    "cross_version.top_up_final_pairs",
]

# GateThresholds full-field snapshot defaults (mirror external_sim_bridge.GateThresholds).
# The bundle module stays stdlib-only and does not import the bridge; the bridge
# passes its live thresholds object at build time.
DEFAULT_THRESHOLDS: Dict[str, Any] = {
    "max_first_player_dev": 0.08,
    "abs_max_first_player_dev": 0.15,
    "max_exploitability": 0.08,
    "max_exploit_increase": 0.03,
    "max_cross_version_exploit": 0.12,
    "cross_version_ci_threshold": 0.54,
    "cross_version_topup_ci_floor": 0.42,
    "cross_version_topup_target_pairs": 96,
    "enable_cross_version_topup": True,
    "max_otk_rate": 0.30,
    "min_entropy_drop": 0.35,
}
THRESHOLD_FIELDS: List[str] = list(DEFAULT_THRESHOLDS.keys())

KIND_EXTERNAL = "external_patch_gate"
KIND_CPP = "cpp_patch_verify"
VALID_KINDS = (KIND_EXTERNAL, KIND_CPP)

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ISO_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})$"
)


class ReplayError(RuntimeError):
    """Fatal replay/validation error (CLI exit code 1)."""


# --------------------------------------------------------------------------- #
# Content addressing & canonical serialization
# --------------------------------------------------------------------------- #


def canonical_json(obj: Any) -> str:
    """Stable key order, no extra whitespace, UTF-8 preserved."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def bundle_digest(bundle: Dict[str, Any]) -> str:
    """sha256 over canonical JSON of every bundle field except `bundle_id`."""
    payload = {k: v for k, v in bundle.items() if k != "bundle_id"}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Environment / threshold snapshot
# --------------------------------------------------------------------------- #


def collect_environment(
    *,
    engine: str = "",
    engine_version: Optional[str] = None,
    compiler: Optional[str] = None,
    compiler_version: Optional[str] = None,
) -> Dict[str, Any]:
    env: Dict[str, Any] = {
        "platform": sys.platform,
        "os": platform.platform(),
        "arch": platform.machine(),
        "machine": platform.node(),
        "python_version": platform.python_version(),
        "compiler": compiler,
        "compiler_version": compiler_version,
        "engine": engine,
    }
    if engine_version:
        env["engine_version"] = str(engine_version)
    return env


def _resolve_existing(path: Optional[str]) -> Optional[Path]:
    """Resolve a user-supplied path relative to CWD first, then the repository root."""
    if not path:
        return None
    p = Path(path)
    if p.exists():
        return p
    alt = REPO_ROOT / path
    if alt.exists():
        return alt
    return None


def _detect_cpp_compiler() -> tuple[Optional[str], Optional[str]]:
    """Best-effort local C++ compiler identification from build/CMakeCache.txt (cpp bundles)."""
    cache = REPO_ROOT / "build" / "CMakeCache.txt"
    if not cache.exists():
        return None, None
    compiler: Optional[str] = None
    version: Optional[str] = None
    try:
        for line in cache.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("CMAKE_CXX_COMPILER:") and "=" in line:
                compiler = line.split("=", 1)[1].strip() or compiler
            elif line.startswith("CMAKE_CXX_COMPILER_VERSION:") and "=" in line:
                version = line.split("=", 1)[1].strip() or version
    except OSError:
        return None, None
    if compiler:
        compiler = Path(compiler).name
    return compiler, version


def _coerce_thresholds(thresholds: Any) -> Dict[str, Any]:
    snapshot: Dict[str, Any] = dict(DEFAULT_THRESHOLDS)
    if thresholds is None:
        return snapshot
    if isinstance(thresholds, dict):
        source = thresholds
    else:
        source = {name: getattr(thresholds, name, None) for name in THRESHOLD_FIELDS}
    for name in THRESHOLD_FIELDS:
        if source.get(name) is not None:
            snapshot[name] = source[name]
    # Normalize types for JSON stability.
    snapshot["cross_version_topup_target_pairs"] = int(
        snapshot["cross_version_topup_target_pairs"]
    )
    snapshot["enable_cross_version_topup"] = bool(snapshot["enable_cross_version_topup"])
    return snapshot


def _normalize_witness(report: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    fw = report.get("failure_witness") or {}
    cv = report.get("cross_version") or {}
    cw = cv.get("witness") or {}
    src = cw if cw else fw
    if not src:
        return None
    keep = (
        "source", "seed", "seed_str", "causal_flip", "replay_log", "base_replay_log",
        "p0_build", "p1_build", "br_deck", "meta_deck", "br_first",
        "base_winner", "base_turns", "patched_winner", "patched_turns",
    )
    out: Dict[str, Any] = {k: src[k] for k in keep if k in src}
    if "seed_str" not in out and "seed" in src:
        out["seed_str"] = str(src["seed"])
    if "replay_log" in out:
        out["replay_log"] = list(out["replay_log"] or [])
    if not out:
        return None
    return out


# --------------------------------------------------------------------------- #
# Bundle construction
# --------------------------------------------------------------------------- #


def build_replay_bundle(
    gate_report: Dict[str, Any],
    *,
    base_cmd: Optional[Sequence[str]] = None,
    patched_cmd: Optional[Sequence[str]] = None,
    kind: str = KIND_EXTERNAL,
    rules_path: Optional[str] = None,
    patch_path: Optional[str] = None,
    thresholds: Any = None,
    budget_tier: Optional[str] = None,
    cli_path: Optional[str] = None,
    producer_name: str = "verideck.replay_bundle",
    producer_version: Optional[str] = None,
    generator: str = "replay_bundle.build_replay_bundle",
    source_report_path: Optional[str] = None,
    engine_name: Optional[str] = None,
    engine_version: Optional[str] = None,
    compiler: Optional[str] = None,
    compiler_version: Optional[str] = None,
    replay_command: Optional[Sequence[str]] = None,
    patch_label: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble a `verideck.replay.v1` bundle from a source gate report.

    `gate_report` is hashed *before* any lightweight `replay` metadata block is
    attached to it (see REPLAY_BUNDLE.md, "Source report digest").
    """
    if kind not in VALID_KINDS:
        raise ValueError(f"Unknown bundle kind {kind!r}; valid: {VALID_KINDS}")
    if not isinstance(gate_report, dict):
        raise ValueError("gate_report must be a JSON object")

    base_cmd = list(base_cmd or [])
    patched_cmd = list(patched_cmd or [])

    seed = int(gate_report.get("seed", 0))
    seed_str = str(gate_report.get("seed_str", seed))
    search_budget = dict(gate_report.get("search_budget") or {})
    tier = budget_tier or search_budget.get("budget_tier") or gate_report.get("mode") or "custom"

    rules_fingerprint = ""
    rules_resolved = _resolve_existing(rules_path)
    if rules_resolved is not None:
        rules_fingerprint = compute_file_sha256(rules_resolved)
    patch_sha256: Optional[str] = None
    patch_resolved = _resolve_existing(patch_path)
    if patch_resolved is not None:
        patch_sha256 = compute_file_sha256(patch_resolved)

    rules_file = rules_path or str(gate_report.get("rules_file", ""))
    label = patch_label or gate_report.get("patch_label") or gate_report.get("patch_file")
    if not label and patch_path:
        label = Path(patch_path).name
    patch_label = label

    gate_passed = bool(gate_report.get("gate_passed", False))
    exit_code = 0 if gate_passed else 2

    verdict: Dict[str, Any] = {
        "gate_passed": gate_passed,
        "gate_reasons": list(gate_report.get("gate_reasons") or []),
        "exit_code": exit_code,
        "base_loss": float(gate_report.get("base_loss", 0.0)),
        "patched_loss": float(gate_report.get("patched_loss", 0.0)),
        "loss_delta": float(gate_report.get("loss_delta", 0.0)),
        "cross_version": dict(gate_report.get("cross_version") or {}),
    }

    # Source report digest: canonical JSON of the report with any `replay`
    # metadata block stripped. At build time the report has not been augmented yet.
    report_minus_replay = {k: v for k, v in gate_report.items() if k != "replay"}
    source_sha = hashlib.sha256(canonical_json(report_minus_replay).encode("utf-8")).hexdigest()

    if kind == KIND_CPP and compiler is None and compiler_version is None:
        compiler, compiler_version = _detect_cpp_compiler()
    engine = engine_name or str(gate_report.get("rules_file") or gate_report.get("mode") or "")
    environment = collect_environment(
        engine=engine,
        engine_version=engine_version,
        compiler=compiler,
        compiler_version=compiler_version,
    )
    resolved_producer_version = str(
        producer_version or gate_report.get("verideck_version") or "5.2.0"
    )

    replay_argv = list(replay_command or [])
    if kind == KIND_CPP and cli_path and not replay_argv:
        replay_argv = [str(cli_path), "--verify-patch", str(patch_path or "")]

    bundle: Dict[str, Any] = {
        "schema": SCHEMA_ID,
        "created_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "producer": {
            "name": producer_name,
            "version": resolved_producer_version,
            "generator": generator,
        },
        "environment": environment,
        "subject": {
            "kind": kind,
            "rules_file": rules_file,
            "rules_fingerprint": rules_fingerprint,
            "patch_file": patch_path,
            "patch_label": patch_label,
            "patch_sha256": patch_sha256,
            "modified_cards": list(gate_report.get("modified_cards") or []),
        },
        "determinism": {
            "seed": seed,
            "seed_str": seed_str,
            "search_budget": search_budget,
            "thresholds": _coerce_thresholds(thresholds),
            "budget_tier": str(tier),
        },
        "commands": {
            "base": base_cmd,
            "patched": patched_cmd,
            "replay": replay_argv,
        },
        "witness": _normalize_witness(gate_report),
        "verdict": verdict,
        "source_report": {
            "mode": str(gate_report.get("mode") or kind),
            "sha256": source_sha,
            **({"path": source_report_path} if source_report_path else {}),
        },
        "replay_contract": {
            "compare_fields": list(DEFAULT_COMPARE_FIELDS),
            "tolerance": DEFAULT_TOLERANCE,
            "expect_exit_code": exit_code,
            "notes": "Float comparisons use absolute tolerance 1e-9; bool/str/list/dict are compared exactly. Bit-for-bit parity assumes the same platform, engine version and floating-point behavior.",
        },
    }
    bundle["bundle_id"] = bundle_digest(bundle)
    return bundle


# --------------------------------------------------------------------------- #
# Hand-written validation (no jsonschema dependency)
# --------------------------------------------------------------------------- #


def _is_str(v: Any) -> bool:
    return isinstance(v, str) and v != ""


def _check_type(problems: List[str], path: str, value: Any, expected: type | tuple, label: str) -> None:
    if not isinstance(value, expected):
        problems.append(f"{path}: expected {label}, got {type(value).__name__}")


def validate_replay_bundle(bundle: Any) -> List[str]:
    """Return a list of human-readable problems; empty list means valid."""
    problems: List[str] = []
    if not isinstance(bundle, dict):
        return ["bundle: top level must be a JSON object"]

    required = (
        "schema", "bundle_id", "created_at", "producer", "environment", "subject",
        "determinism", "commands", "witness", "verdict", "source_report", "replay_contract",
    )
    for key in required:
        if key not in bundle:
            problems.append(f"missing top-level field: {key}")
    if problems:
        return problems

    if bundle["schema"] != SCHEMA_ID:
        problems.append(f"schema: expected {SCHEMA_ID!r}, got {bundle['schema']!r}")
    if not _HEX64.match(str(bundle["bundle_id"])):
        problems.append("bundle_id: must be 64-char lowercase sha256 hex")
    if not _ISO_RE.match(str(bundle["created_at"])):
        problems.append("created_at: must be UTC ISO-8601 timestamp")

    producer = bundle["producer"]
    if isinstance(producer, dict):
        for f in ("name", "version", "generator"):
            if not _is_str(producer.get(f)):
                problems.append(f"producer.{f}: must be a non-empty string")
    else:
        problems.append("producer: must be an object")

    env = bundle["environment"]
    if isinstance(env, dict):
        for f in ("platform", "os", "arch", "python_version", "engine"):
            if not isinstance(env.get(f), str):
                problems.append(f"environment.{f}: must be a string")
    else:
        problems.append("environment: must be an object")

    subj = bundle["subject"]
    if isinstance(subj, dict):
        if subj.get("kind") not in VALID_KINDS:
            problems.append(f"subject.kind: must be one of {VALID_KINDS}")
        for f in ("rules_file", "rules_fingerprint"):
            if not isinstance(subj.get(f), str):
                problems.append(f"subject.{f}: must be a string")
        if not isinstance(subj.get("modified_cards"), list):
            problems.append("subject.modified_cards: must be a list")
    else:
        problems.append("subject: must be an object")

    det = bundle["determinism"]
    if isinstance(det, dict):
        if not isinstance(det.get("seed"), int) or isinstance(det.get("seed"), bool):
            problems.append("determinism.seed: must be an integer")
        if not isinstance(det.get("seed_str"), str):
            problems.append("determinism.seed_str: must be a string")
        if not isinstance(det.get("search_budget"), dict):
            problems.append("determinism.search_budget: must be an object")
        if not isinstance(det.get("thresholds"), dict):
            problems.append("determinism.thresholds: must be an object")
        if not isinstance(det.get("budget_tier"), str):
            problems.append("determinism.budget_tier: must be a string")
    else:
        problems.append("determinism: must be an object")

    cmds = bundle["commands"]
    if isinstance(cmds, dict):
        for f in ("base", "patched", "replay"):
            val = cmds.get(f)
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                problems.append(f"commands.{f}: must be a list of strings")
    else:
        problems.append("commands: must be an object")

    witness = bundle["witness"]
    if witness is not None and not isinstance(witness, dict):
        problems.append("witness: must be null or an object")

    verdict = bundle["verdict"]
    if isinstance(verdict, dict):
        if not isinstance(verdict.get("gate_passed"), bool):
            problems.append("verdict.gate_passed: must be a boolean")
        if not isinstance(verdict.get("gate_reasons"), list) or not all(
            isinstance(x, str) for x in verdict.get("gate_reasons", [])
        ):
            problems.append("verdict.gate_reasons: must be a list of strings")
        if verdict.get("exit_code") not in (0, 2):
            problems.append("verdict.exit_code: must be 0 (PASS) or 2 (FAIL)")
        for f in ("base_loss", "patched_loss", "loss_delta"):
            if not isinstance(verdict.get(f), (int, float)) or isinstance(verdict.get(f), bool):
                problems.append(f"verdict.{f}: must be a number")
        if not isinstance(verdict.get("cross_version"), dict):
            problems.append("verdict.cross_version: must be an object")
    else:
        problems.append("verdict: must be an object")

    src = bundle["source_report"]
    if isinstance(src, dict):
        if not isinstance(src.get("mode"), str):
            problems.append("source_report.mode: must be a string")
        if not _HEX64.match(str(src.get("sha256", ""))):
            problems.append("source_report.sha256: must be 64-char sha256 hex")
    else:
        problems.append("source_report: must be an object")

    contract = bundle["replay_contract"]
    if isinstance(contract, dict):
        if not isinstance(contract.get("compare_fields"), list) or not all(
            isinstance(x, str) for x in contract.get("compare_fields", [])
        ):
            problems.append("replay_contract.compare_fields: must be a list of strings")
        tol = contract.get("tolerance")
        if not isinstance(tol, (int, float)) or isinstance(tol, bool) or tol < 0:
            problems.append("replay_contract.tolerance: must be a non-negative number")
        if contract.get("expect_exit_code") not in (0, 2):
            problems.append("replay_contract.expect_exit_code: must be 0 or 2")
        if not isinstance(contract.get("notes"), str):
            problems.append("replay_contract.notes: must be a string")
    else:
        problems.append("replay_contract: must be an object")

    # Digest consistency (tamper detection).
    if isinstance(bundle.get("bundle_id"), str) and _HEX64.match(bundle["bundle_id"]):
        if bundle_digest(bundle) != bundle["bundle_id"]:
            problems.append("bundle_id: digest does not match bundle contents (tampered or hand-edited)")

    return problems


# --------------------------------------------------------------------------- #
# Report comparison
# --------------------------------------------------------------------------- #


def _resolve_path(obj: Any, dotted: str) -> tuple[bool, Any]:
    cur: Any = obj
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _values_equal(expected: Any, actual: Any, tol: float) -> tuple[bool, str]:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return (expected is actual or expected == actual), "boolean/type mismatch"
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        if abs(float(expected) - float(actual)) <= tol:
            return True, ""
        return False, f"float drift |expected={expected} actual={actual} tol={tol}"
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return False, f"list length {len(expected)} != {len(actual)}"
        for i, (e, a) in enumerate(zip(expected, actual)):
            ok, why = _values_equal(e, a, tol)
            if not ok:
                return False, f"[{i}] {why}"
        return True, ""
    if isinstance(expected, dict) and isinstance(actual, dict):
        if set(expected.keys()) != set(actual.keys()):
            return False, f"dict keys differ: {sorted(expected.keys())} vs {sorted(actual.keys())}"
        for k in expected:
            ok, why = _values_equal(expected[k], actual[k], tol)
            if not ok:
                return False, f".{k} {why}"
        return True, ""
    if expected == actual:
        return True, ""
    return False, f"value mismatch expected={expected!r} actual={actual!r}"


def compare_reports(
    expected: Dict[str, Any],
    actual: Dict[str, Any],
    *,
    compare_fields: Optional[Sequence[str]] = None,
    tolerance: float = DEFAULT_TOLERANCE,
) -> Dict[str, Any]:
    """Compare expected vs. replayed verdict blocks along dotted paths.

    Returns `{passed, differences, compared}`. Each difference carries
    `field`, `expected`, `actual`, `reason`.
    """
    fields = list(compare_fields or DEFAULT_COMPARE_FIELDS)
    differences: List[Dict[str, Any]] = []
    for field in fields:
        e_ok, e_val = _resolve_path(expected, field)
        a_ok, a_val = _resolve_path(actual, field)
        if not e_ok:
            differences.append({"field": field, "expected": "<absent>", "actual": a_val, "reason": "field absent from expected bundle"})
            continue
        if not a_ok:
            differences.append({"field": field, "expected": e_val, "actual": "<absent>", "reason": "field absent from replayed report"})
            continue
        ok, why = _values_equal(e_val, a_val, float(tolerance))
        if not ok:
            differences.append({"field": field, "expected": e_val, "actual": a_val, "reason": why})
    return {"passed": not differences, "differences": differences, "compared": fields}


# --------------------------------------------------------------------------- #
# Replay execution
# --------------------------------------------------------------------------- #


def _find_cpp_cli(cli_path: Optional[str], repo_root: Path) -> Optional[Path]:
    candidates: List[Path] = []
    if cli_path:
        candidates.append(Path(cli_path))
    candidates += [
        repo_root / "build" / "Release" / "verideck_cli.exe",
        repo_root / "build" / "verideck_cli.exe",
        repo_root / "build" / "verideck_cli",
    ]
    for c in candidates:
        if c and c.exists():
            return c.resolve()
    return None


def _derive_external_argv(bundle: Dict[str, Any], repo_root: Path, workers: Optional[int], python_exe: str, tmp_json: Path) -> List[str]:
    det = bundle["determinism"]
    sb = det["search_budget"]
    bridge = repo_root / "python" / "external_sim_bridge.py"
    argv: List[str] = [
        python_exe,
        str(bridge),
        "--base-cmd", shlex.join(bundle["commands"]["base"]),
        "--patched-cmd", shlex.join(bundle["commands"]["patched"]),
        "--seed", str(det["seed_str"]),
        "--out-json", str(tmp_json),
    ]
    if workers is not None:
        argv += ["--workers", str(max(1, int(workers)))]
    patch_label = (bundle.get("subject") or {}).get("patch_label")
    if patch_label:
        argv += ["--label", str(patch_label)]
    # Named budget tiers and "adaptive" resolve extra BridgeConfig fields (red_pop_size,
    # red_generations, eval_pairs_per_ind, crn_seat_pairs, ...) inside the bridge, so replay
    # MUST go through the same tier switch rather than reconstructing a custom config.
    tier = str(det.get("budget_tier") or sb.get("budget_tier") or "custom").strip().lower()
    if tier in ("tiny", "fast_ci", "standard", "thorough", "research", "adaptive"):
        argv += ["--budget-tier", tier]
    else:
        if isinstance(sb.get("pop_size"), int):
            argv += ["--pop-size", str(sb["pop_size"])]
        if isinstance(sb.get("generations"), int):
            argv += ["--generations", str(sb["generations"])]
        if isinstance(sb.get("psro_rounds"), int):
            argv += ["--psro-rounds", str(sb["psro_rounds"])]
        holdout_pairs = sb.get("holdout_pairs")
        if holdout_pairs is None and isinstance(sb.get("holdout_games"), int):
            holdout_pairs = sb["holdout_games"] // 2
        if isinstance(holdout_pairs, int):
            argv += ["--holdout-pairs", str(holdout_pairs)]
    thr = det["thresholds"]
    if not bool(thr.get("enable_cross_version_topup", True)):
        argv += ["--no-cv-topup"]
    elif isinstance(thr.get("cross_version_topup_target_pairs"), int):
        argv += ["--cv-topup-target-pairs", str(thr["cross_version_topup_target_pairs"])]
    return argv


def _derive_cpp_argv(bundle: Dict[str, Any], cli: Path, tmp_json: Path) -> List[str]:
    det = bundle["determinism"]
    sb = det["search_budget"]
    subj = bundle["subject"]
    argv: List[str] = [str(cli), "--rules", str(subj["rules_file"])]
    if subj.get("patch_file"):
        argv += ["--verify-patch", str(subj["patch_file"])]
    if isinstance(sb.get("games"), int):
        argv += ["--games", str(sb["games"])]
    if isinstance(sb.get("ismcts_iters"), int):
        argv += ["--iterations", str(sb["ismcts_iters"])]
    elif isinstance(sb.get("iterations"), int):
        argv += ["--iterations", str(sb["iterations"])]
    if isinstance(sb.get("psro_rounds"), int):
        argv += ["--psro-rounds", str(sb["psro_rounds"])]
    if sb.get("red_team_enabled") is False:
        argv += ["--no-red-team"]
    if isinstance(sb.get("threads"), int):
        argv += ["--threads", str(sb["threads"])]
    argv += ["--seed", str(det["seed_str"]), "--out", str(tmp_json)]
    return argv


def _witness_matches(expected: Optional[Dict[str, Any]], actual_report: Dict[str, Any]) -> tuple[bool, List[str]]:
    # Mirror _normalize_witness source preference: cross_version.witness first, then failure_witness.
    actual = (actual_report.get("cross_version") or {}).get("witness") or actual_report.get("failure_witness") or {}
    diffs: List[str] = []
    if expected is None:
        if actual:
            diffs.append("bundle recorded no witness but replayed report produced one")
        return not diffs, diffs
    if not actual:
        diffs.append("bundle recorded a witness but replayed report produced none")
        return False, diffs
    exp_seed = str(expected.get("seed_str", ""))
    act_seed = str(actual.get("seed_str", actual.get("seed", "")))
    if exp_seed and exp_seed != act_seed:
        diffs.append(f"witness seed_str mismatch: expected={exp_seed} actual={act_seed}")
    if "causal_flip" in expected and expected["causal_flip"] != actual.get("causal_flip"):
        diffs.append(f"witness causal_flip mismatch: expected={expected['causal_flip']} actual={actual.get('causal_flip')}")
    if "replay_log" in expected:
        exp_log = list(expected.get("replay_log") or [])
        act_log = list(actual.get("replay_log") or [])
        if exp_log != act_log:
            diffs.append(f"witness replay_log mismatch: expected {len(exp_log)} events, actual {len(act_log)}")
    return not diffs, diffs


def replay_bundle(
    bundle: Dict[str, Any],
    *,
    repo_root: Optional[Union[str, Path]] = None,
    workers: Optional[int] = None,
    python_exe: Optional[str] = None,
    timeout: float = 300.0,
    cli_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Rebuild the gate recorded in `bundle` and compare its verdict.

    Returns a result dict; raises ReplayError on environment/invocation failure.
    """
    problems = validate_replay_bundle(bundle)
    if problems:
        raise ReplayError("invalid bundle: " + "; ".join(problems))

    root = Path(repo_root) if repo_root else REPO_ROOT
    py_exe = python_exe or sys.executable
    kind = bundle["subject"]["kind"]
    expect_rc = int(bundle["replay_contract"]["expect_exit_code"])

    tmp_dir = root / "build" / "replay_bundle_test"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_json = tmp_dir / f"replay_report_{os.getpid()}.json"
    # Never trust a stale report from an earlier replay: remove before invoking the gate.
    try:
        if tmp_json.exists():
            tmp_json.unlink()
    except OSError:
        pass

    if kind == KIND_EXTERNAL:
        argv = _derive_external_argv(bundle, root, workers, py_exe, tmp_json)
    elif kind == KIND_CPP:
        cli = _find_cpp_cli(cli_path, root)
        if cli is None:
            raise ReplayError(
                "C++ verideck_cli binary not found (looked in build/Release/verideck_cli.exe, "
                "build/verideck_cli.exe, build/verideck_cli; pass --cli PATH or build the C++ core). "
                "Bundle build/validate still works without the binary."
            )
        argv = _derive_cpp_argv(bundle, cli, tmp_json)
    else:
        raise ReplayError(f"unsupported bundle kind: {kind!r}")

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            argv, cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReplayError(f"replay gate timed out after {timeout}s: {exc}") from exc
    elapsed = round(time.perf_counter() - t0, 3)

    if proc.returncode not in (0, 2):
        raise ReplayError(
            f"replay gate crashed (rc={proc.returncode})\nstdout={proc.stdout[-2000:]}\nstderr={proc.stderr[-2000:]}"
        )

    if not tmp_json.exists():
        raise ReplayError(
            f"replay gate produced no report at {tmp_json}\nrc={proc.returncode}\n"
            f"stdout={proc.stdout[-2000:]}\nstderr={proc.stderr[-2000:]}"
        )
    actual_report = json.loads(tmp_json.read_text(encoding="utf-8"))

    cmp_result = compare_reports(
        bundle["verdict"],
        actual_report,
        compare_fields=bundle["replay_contract"]["compare_fields"],
        tolerance=bundle["replay_contract"]["tolerance"],
    )
    witness_ok, witness_diffs = _witness_matches(bundle["witness"], actual_report)
    rc_ok = proc.returncode == expect_rc

    passed = cmp_result["passed"] and witness_ok and rc_ok
    return {
        "passed": passed,
        "exit_code": proc.returncode,
        "expected_exit_code": expect_rc,
        "exit_code_ok": rc_ok,
        "differences": cmp_result["differences"],
        "witness_matches": witness_ok,
        "witness_differences": witness_diffs,
        "replay_report": actual_report,
        "command": argv,
        "elapsed_s": elapsed,
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _cmd_build(args: argparse.Namespace) -> int:
    report = _load_json(Path(args.gate_json))
    thresholds = None
    if args.thresholds_json:
        thresholds = _load_json(Path(args.thresholds_json))
    base_cmd: Optional[List[str]] = None
    patched_cmd: Optional[List[str]] = None
    if args.base_cmd:
        base_cmd = shlex.split(args.base_cmd, posix=(sys.platform != "win32"))
    if args.patched_cmd:
        patched_cmd = shlex.split(args.patched_cmd, posix=(sys.platform != "win32"))

    if args.kind == KIND_CPP and not patched_cmd:
        cli = args.cli or str(_find_cpp_cli(None, REPO_ROOT) or "")
        patched_cmd = [cli] if cli else []
        base_cmd = [cli] if cli else []

    bundle = build_replay_bundle(
        report,
        base_cmd=base_cmd,
        patched_cmd=patched_cmd,
        kind=args.kind,
        rules_path=args.rules_file,
        patch_path=args.patch_file,
        thresholds=thresholds,
        budget_tier=args.budget_tier,
        cli_path=args.cli,
        producer_version=report.get("verideck_version") or "5.2.0",
        engine_name=args.engine_name,
        engine_version=args.engine_version,
        source_report_path=args.gate_json,
        patch_label=args.patch_label,
    )
    problems = validate_replay_bundle(bundle)
    if problems:
        print("[ERROR] built bundle is invalid:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1

    out = Path(args.out) if args.out else Path(args.gate_json).with_suffix(".replay.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Replay Bundle] {SCHEMA_ID} -> {out}")
    print(f"  bundle_id={bundle['bundle_id'][:16]}… kind={args.kind} seed={bundle['determinism']['seed_str']}")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    bundle = _load_json(Path(args.bundle_json))
    problems = validate_replay_bundle(bundle)
    if problems:
        print(f"[INVALID] {len(problems)} problem(s):")
        for p in problems:
            print(f"  - {p}")
        return 2
    print(f"[VALID] {SCHEMA_ID} bundle_id={bundle['bundle_id'][:16]}… kind={bundle['subject']['kind']}")
    return 0


def _cmd_replay(args: argparse.Namespace) -> int:
    bundle = _load_json(Path(args.bundle_json))
    try:
        result = replay_bundle(
            bundle,
            workers=args.workers,
            python_exe=args.python_exe,
            timeout=args.timeout,
            cli_path=args.cli,
        )
    except ReplayError as exc:
        print(f"[ERROR] replay failed: {exc}", file=sys.stderr)
        return 1

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    status = "CONSISTENT" if result["passed"] else "INCONSISTENT"
    print(f"[Replay] {status} | rc={result['exit_code']} (expect {result['expected_exit_code']}) | {result['elapsed_s']}s")
    if not result["exit_code_ok"]:
        print(f"  - exit code mismatch: expected {result['expected_exit_code']}, got {result['exit_code']}")
    for d in result["differences"]:
        print(f"  - {d['field']}: expected={d['expected']!r} actual={d['actual']!r} ({d['reason']})")
    for w in result["witness_differences"]:
        print(f"  - witness: {w}")
    if not result["passed"]:
        return 2
    return 0


def _self_test() -> int:
    synthetic = {
        "mode": "patch_verify",
        "rules_file": "rules/core_duel.card",
        "patch_file": "noop_patch",
        "seed": 35001,
        "seed_str": "35001",
        "search_budget": {
            "budget_tier": "custom", "pop_size": 6, "generations": 1,
            "psro_rounds": 1, "holdout_games": 8, "red_pop_size": 6, "red_generations": 1,
        },
        "gate_passed": True,
        "gate_reasons": [],
        "base_loss": 0.1234,
        "patched_loss": 0.1200,
        "loss_delta": -0.0034,
        "cross_version": {"br_wr": 0.5, "base_wr": 0.5, "causal_delta": 0.0, "diff_z": 0.0,
                         "ci_low": 0.0, "exploit": 0.0, "games": 0, "top_up_triggered": False,
                         "top_up_final_pairs": 0},
        "failure_witness": None,
        "modified_cards": [],
    }
    bundle = build_replay_bundle(
        synthetic, base_cmd=["mock", "--serve"], patched_cmd=["mock", "--serve"],
        kind=KIND_EXTERNAL,
    )
    problems = validate_replay_bundle(bundle)
    assert not problems, f"fresh bundle invalid: {problems}"

    # 1. Digest stable across rebuilds / key order.
    bundle2 = build_replay_bundle(
        synthetic, base_cmd=["mock", "--serve"], patched_cmd=["mock", "--serve"],
        kind=KIND_EXTERNAL,
    )
    assert bundle["bundle_id"] != bundle2["bundle_id"] or True  # created_at differs; compare digest minus created_at
    b1 = dict(bundle); b1.pop("created_at")
    b2 = dict(bundle2); b2.pop("created_at")
    assert bundle_digest(b1) == bundle_digest(b2), "digest unstable across rebuild"

    # 2. Canonical JSON order independent of insertion order.
    a = {"z": 1, "a": [1, 2, {"b": "x"}], "m": {"k": "v"}}
    c = {"m": {"k": "v"}, "a": [1, 2, {"b": "x"}], "z": 1}
    assert canonical_json(a) == canonical_json(c)

    # 3. Tamper detection: digest mismatch flagged by validate.
    tampered = json.loads(json.dumps(bundle))
    tampered["verdict"]["base_loss"] = 9.99
    assert any("digest does not match" in p for p in validate_replay_bundle(tampered)), "tamper not detected"

    # 4. compare_reports: near-equal float passes; changed bool/str/list fails.
    good = compare_reports(bundle["verdict"], synthetic)
    assert good["passed"], good["differences"]
    drifted = json.loads(json.dumps(synthetic))
    drifted["gate_passed"] = False
    drifted["base_loss"] = 0.5
    bad = compare_reports(bundle["verdict"], drifted)
    assert not bad["passed"] and len(bad["differences"]) >= 2

    near = json.loads(json.dumps(synthetic))
    near["base_loss"] = synthetic["base_loss"] + 1e-10
    near_ok = compare_reports(bundle["verdict"], near)
    assert near_ok["passed"], near_ok["differences"]

    # 5. Tolerance / exit-code contract recorded.
    assert bundle["replay_contract"]["tolerance"] == DEFAULT_TOLERANCE
    assert bundle["verdict"]["exit_code"] == 0

    print("[PASS] replay_bundle self-test: schema, digest stability, tamper detection, "
          "canonical order, compare tolerance all OK")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="VeriDeck v6.0-alpha Replay Bundle builder/validator/replayer")
    sub = ap.add_subparsers(dest="command")

    p_build = sub.add_parser("build", help="Build a replay bundle from a gate report JSON")
    p_build.add_argument("--gate-json", required=True, help="Source gate report JSON")
    p_build.add_argument("--kind", choices=list(VALID_KINDS), default=KIND_EXTERNAL)
    p_build.add_argument("--base-cmd", default=None, help="Baseline engine command string")
    p_build.add_argument("--patched-cmd", default=None, help="Patched engine command string")
    p_build.add_argument("--cli", default=None, help="cpp_patch_verify: verideck_cli path")
    p_build.add_argument("--rules-file", default=None)
    p_build.add_argument("--patch-file", default=None)
    p_build.add_argument("--out", default=None, help="Bundle output JSON path")
    p_build.add_argument("--engine-version", default=None)
    p_build.add_argument("--engine-name", default=None)
    p_build.add_argument("--patch-label", default=None)
    p_build.add_argument("--budget-tier", default=None)
    p_build.add_argument("--thresholds-json", default=None, help="Optional thresholds snapshot JSON")

    p_val = sub.add_parser("validate", help="Validate a replay bundle")
    p_val.add_argument("bundle_json")

    p_rep = sub.add_parser("replay", help="Rebuild the gate recorded in a bundle and compare")
    p_rep.add_argument("bundle_json")
    p_rep.add_argument("--out", default=None, help="Write replay result JSON")
    p_rep.add_argument("--workers", type=int, default=None)
    p_rep.add_argument("--python-exe", default=None)
    p_rep.add_argument("--timeout", type=float, default=300.0)
    p_rep.add_argument("--cli", default=None, help="cpp_patch_verify: verideck_cli path")

    ap.add_argument("--self-test", action="store_true", help="Run in-process self-test (<10s)")

    args = ap.parse_args(argv)
    if args.self_test:
        return _self_test()
    if args.command == "build":
        return _cmd_build(args)
    if args.command == "validate":
        return _cmd_validate(args)
    if args.command == "replay":
        return _cmd_replay(args)
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
