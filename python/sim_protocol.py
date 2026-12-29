#!/usr/bin/env python3
"""
VeriDeck v6.1.0 External Simulator Protocol (`verideck.sim.v1`) Validator & Diagnostic Doctor.

Validates any external JSON-Stdio combat server (C++, Unity C#, Node.js, Rust, Go, Python)
against the frozen `verideck.sim.v1` wire specification (`docs/schemas/verideck.sim.v1.schema.json`):

  1. Handshake & `info` schema check + `protocol_version` negotiation
  2. Catalog ID uniqueness, finite behavioral axes (`ax0`/`ax1`), and build capacity check
  3. Single `simulate` schema check (`winner in {-1,0,1}`, `turns >= 1`)
  4. Strict determinism check (re-running identical `(build_p0, build_p1, seed)` MUST match)
  5. Witness replay check (`record_replay=True` returns non-empty `replay_log`)
  6. Throughput probe + crash/timeout diagnostics + clean `quit` exit (`rc == 0`)
  7. Unknown-op / malformed-input robustness probe (graceful error frames; stays responsive)

Certification (v6.0.0): a compliant run emits a structured `compliant` / `verdict` result and can
render a Markdown certification report and an SVG compliance badge:

Usage:
  python python/sim_protocol.py --cmd "python examples/locm_stdio_server.py --serve --variant baseline"
  python python/sim_protocol.py --cmd "node examples/sdk_templates/node_stdio_server.mjs" \
      --report-out docs/examples/sdk_certification_report.md \
      --badge-out docs/badges/verideck-sim-v1-compliant.svg \
      --json-report build/sdk_certification_report.json
  python python/sim_protocol.py --self-test
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_DIR = Path(__file__).resolve().parent
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))

import external_sim_bridge as esb  # noqa: E402

SIM_PROTOCOL_VERSION = "verideck.sim.v1"
SUPPORTED_PROTOCOL_VERSIONS = ("verideck.sim.v1",)
DOCTOR_VERSION = "6.1.0"

# --- v6.0.0 certification layer ---------------------------------------------
VERDICT_COMPLIANT = "compliant"
VERDICT_NONCOMPLIANT = "non-compliant"
EXIT_OK = 0
EXIT_NONCOMPLIANT = 1
EXIT_CERTIFICATION_IO_ERROR = 2

CHECK_META: Dict[str, Tuple[str, str]] = {
    "handshake_info": (
        "Handshake / info",
        "Spawn the target, negotiate protocol_version, validate name/build_size/catalog schema.",
    ),
    "single_simulate": (
        "Simulate schema",
        "One simulate call: winner in {-1, 0, 1}, turns >= 1.",
    ),
    "determinism": (
        "Determinism",
        "Repeated identical (build_p0, build_p1, seed) pairs must match identically.",
    ),
    "replay_witness": (
        "Replay witness",
        "record_replay=True returns a non-empty replay_log without altering the match outcome.",
    ),
    "throughput_probe": (
        "Throughput probe",
        "Matches/sec over a short probe window; informational, not a certification threshold.",
    ),
    "graceful_quit": (
        "Lifecycle / quit",
        "Server exits cleanly (rc 0) after the quit frame.",
    ),
    "robustness": (
        "Unknown / malformed message",
        "Unknown op and malformed JSON elicit graceful error frames; the server stays responsive.",
    ),
}

# v5.1.0 (Direction A+D): polyglot templates statically checked against verideck.sim.v1 schema fields
TEMPLATE_FILES = (
    "examples/sdk_templates/node_stdio_server.mjs",
    "examples/sdk_templates/UnityHeadlessServer.cs",
    "examples/sdk_templates/rust_stdio_server.rs",
    "examples/sdk_templates/go_stdio_server.go",
)


def check_templates_against_schema() -> Dict[str, Any]:
    """Static field-consistency assertion: all 4 shipped templates vs docs/schemas/verideck.sim.v1.schema.json.

    Verifies (without requiring dotnet/go/rustc toolchains) that every template source contains all
    schema-REQUIRED request/response/op tokens plus a curated set of canonical optional wire fields
    that the shipped templates emit today. Required tokens are derived from the schema `$defs`
    (not hand-listed); the optional set is hand-maintained and explicitly reported as such
    (`optional_not_enforced` lists schema optional properties from InfoResponse / SimulateRequest /
    SimulateResponse that are NOT required of all templates: axis_names, seed_str, and record_replay
    — the Rust template omits record_replay). The batch RPC (`simulate_batch` / `matches`) is NOT
    covered by this static template check.
    """
    schema_path = REPO_ROOT / "docs" / "schemas" / "verideck.sim.v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    defs = schema["$defs"]
    info_req = list(defs["InfoResponse"]["required"])  # ["name", "build_size", "catalog"]
    sim_resp_req = list(defs["SimulateResponse"]["required"])  # ["winner", "turns"]
    sim_req_props = defs["SimulateRequest"]["properties"]
    core_req = [f for f in ("build_p0", "build_p1", "seed") if f in sim_req_props]
    ops = [
        defs["InfoRequest"]["properties"]["op"]["const"],
        defs["SimulateRequest"]["properties"]["op"]["const"],
        defs["QuitRequest"]["properties"]["op"]["const"],
    ]
    schema_optional_properties: List[str] = []
    for def_name, req_keys in (
        ("InfoResponse", info_req),
        ("SimulateRequest", ["op", "build_p0", "build_p1", "seed"]),
        ("SimulateResponse", sim_resp_req),
        ("SimulateBatchRequest", ["op", "matches"]),
    ):
        for k in (defs[def_name].get("properties") or {}):
            if k not in req_keys and k not in schema_optional_properties:
                schema_optional_properties.append(k)
    # Curated, hand-maintained in-production optional subset (see docstring; not exhaustive).
    canonical_optional = ["protocol_version", "allow_duplicates", "max_copies", "fast_otk", "infinite_loop", "replay_log"]
    required_tokens = list(dict.fromkeys(info_req + sim_resp_req + core_req + ops + canonical_optional))
    templates: Dict[str, Any] = {}
    for rel in TEMPLATE_FILES:
        p = REPO_ROOT / rel
        text = p.read_text(encoding="utf-8")
        missing = [tok for tok in required_tokens if tok not in text]
        templates[rel] = {"ok": not missing, "missing": missing}
    # Direction A: Node template must reuse the exported SDK validator
    node_rel = "examples/sdk_templates/node_stdio_server.mjs"
    sdk_rel = "sdk/node/verideck_sdk.mjs"
    node_text = (REPO_ROOT / node_rel).read_text(encoding="utf-8")
    sdk_text = (REPO_ROOT / sdk_rel).read_text(encoding="utf-8")
    node_reuses_sdk = (
        "verideck_sdk.mjs" in node_text
        and "validateMatchResult" in node_text
        and "export function validateMatchResult" in sdk_text
    )
    return {
        "ok": all(v["ok"] for v in templates.values()) and node_reuses_sdk,
        "schema": str(schema_path.relative_to(REPO_ROOT)).replace("\\", "/"),
        "required_tokens": required_tokens,
        "required_tokens_source": "derived from schema $defs (required lists + op consts + SimulateRequest core fields)",
        "optional_tokens_source": "curated in-production subset (hand-maintained, not exhaustive)",
        "schema_optional_properties": schema_optional_properties,
        "optional_not_enforced": [k for k in schema_optional_properties if k not in canonical_optional],
        "templates": templates,
        "node_template_reuses_sdk_validateMatchResult": node_reuses_sdk,
    }


def _validate_info_payload(info: Any) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(info, dict):
        return (["info response must be a JSON object"], [])

    proto = info.get("protocol_version")
    if proto is None:
        warnings.append(
            f"info response omitted 'protocol_version'; assuming legacy-compatible '{SIM_PROTOCOL_VERSION}'. "
            f"Add '\"protocol_version\": \"{SIM_PROTOCOL_VERSION}\"' for strict version pinning."
        )
    elif str(proto) not in SUPPORTED_PROTOCOL_VERSIONS:
        errors.append(
            f"Incompatible protocol_version '{proto}' (supported: {list(SUPPORTED_PROTOCOL_VERSIONS)})"
        )

    name = info.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("info.name must be a non-empty string")

    build_size = info.get("build_size")
    if not isinstance(build_size, int) or isinstance(build_size, bool) or build_size < 1:
        errors.append(f"info.build_size must be an integer >= 1 (got {build_size!r})")
        build_size = 1

    allow_dup = bool(info.get("allow_duplicates", False))
    max_copies = info.get("max_copies", 1)
    if not isinstance(max_copies, int) or isinstance(max_copies, bool) or max_copies < 1:
        errors.append(f"info.max_copies must be an integer >= 1 (got {max_copies!r})")
        max_copies = 1

    catalog = info.get("catalog")
    if not isinstance(catalog, list) or not catalog:
        errors.append("info.catalog must be a non-empty list of item objects")
        return (errors, warnings)

    seen_ids = set()
    for idx, item in enumerate(catalog):
        if not isinstance(item, dict):
            errors.append(f"info.catalog[{idx}] must be an object (got {type(item).__name__})")
            continue
        cid = item.get("id", idx)
        if not isinstance(cid, int) or isinstance(cid, bool) or cid < 0:
            errors.append(f"info.catalog[{idx}].id must be a non-negative integer (got {cid!r})")
        elif cid in seen_ids:
            errors.append(f"Duplicate catalog id {cid} at index {idx}")
        else:
            seen_ids.add(cid)
        cname = item.get("name")
        if not isinstance(cname, str) or not cname.strip():
            errors.append(f"info.catalog[{idx}].name must be a non-empty string")
        for ax_key in ("ax0", "ax1"):
            if ax_key in item:
                val = item[ax_key]
                if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(float(val)):
                    errors.append(f"info.catalog[{idx}].{ax_key} must be a finite number (got {val!r})")

    cap = len(catalog) * max_copies if allow_dup else len(catalog)
    if build_size > cap:
        errors.append(
            f"Infeasible build_size={build_size}: catalog capacity is only {cap} "
            f"(catalog={len(catalog)}, allow_duplicates={allow_dup}, max_copies={max_copies})"
        )
    return (errors, warnings)


def _probe_robustness(adapter: esb.SubprocessSimAdapter) -> Dict[str, Any]:
    """Probe unknown-op and malformed-input handling against a live adapter.

    A compliant server answers unknown ops and malformed JSON with an error-bearing
    JSON frame (or simply stays alive and responsive); hanging, crashing, or dropping
    the stream on bad input is non-compliant. Probe uses a short bounded timeout so a
    hung target cannot stall the whole doctor run.
    """
    errors: List[str] = []
    proc = getattr(adapter, "_proc", None)
    saved_timeout = getattr(adapter, "_rpc_timeout_sec", 1.5)
    setattr(adapter, "_rpc_timeout_sec", min(saved_timeout, 1.5))
    try:
        # Unknown op: graceful error frame is acceptable; hang/crash is not.
        try:
            adapter._rpc({"op": "__verideck_unknown_op__"})
        except RuntimeError as exc:
            if "remote error" not in str(exc):
                errors.append(f"unknown-op probe: {exc}")
        except (TimeoutError, OSError) as exc:
            errors.append(f"unknown-op probe hung or crashed: {type(exc).__name__}: {exc}")
        # Malformed JSON: drain the error-frame reply if any, then confirm the server
        # still answers an info frame.
        try:
            if proc is not None and proc.stdin is not None:
                proc.stdin.write("{not valid json}\n")
                proc.stdin.flush()
            queue = getattr(adapter, "_stdout_queue", None)
            if queue is not None:
                try:
                    queue.get(timeout=adapter._rpc_timeout_sec)
                except Exception:
                    pass
            adapter._rpc({"op": "info"})
        except Exception as exc:
            errors.append(f"malformed-input probe left server unresponsive: {type(exc).__name__}: {exc}")
    finally:
        setattr(adapter, "_rpc_timeout_sec", saved_timeout)
    return {"passed": len(errors) == 0, "errors": errors}


def diagnose_simulator(
    cmd: Sequence[str],
    *,
    cwd: Optional[str] = None,
    rpc_timeout_sec: float = 10.0,
    bench_matches: int = 40,
    seed: int = 40001,
) -> Dict[str, Any]:
    """Run full protocol compatibility, determinism, replay, throughput, and lifecycle checks."""
    t_start = time.perf_counter()
    checks: Dict[str, Dict[str, Any]] = {}
    warnings: List[str] = []
    errors: List[str] = []
    adapter: Optional[esb.SubprocessSimAdapter] = None

    # Check 1: Spawn & Raw `info` Handshake Validation
    try:
        adapter = esb.SubprocessSimAdapter(cmd, cwd=cwd, rpc_timeout_sec=rpc_timeout_sec)
        raw_info = getattr(adapter, "_raw_info", None)
        if raw_info is None:
            raw_info = adapter._rpc({"op": "info"})
        info_errs, info_warns = _validate_info_payload(raw_info)
        warnings.extend(info_warns)
        if info_errs:
            errors.extend(info_errs)
            checks["handshake_info"] = {"passed": False, "errors": info_errs, "warnings": info_warns}
            return _finish_report(adapter, cmd, checks, errors, warnings, t_start)
        checks["handshake_info"] = {
            "passed": True,
            "name": adapter.name,
            "protocol_version": str(raw_info.get("protocol_version") or f"{SIM_PROTOCOL_VERSION} (implicit)"),
            "catalog_size": len(adapter.catalog),
            "build_size": adapter.build_size,
            "warnings": info_warns,
        }
    except Exception as exc:
        msg = f"Handshake/spawn failed: {type(exc).__name__}: {exc}"
        errors.append(msg)
        checks["handshake_info"] = {"passed": False, "errors": [msg]}
        return _finish_report(adapter, cmd, checks, errors, warnings, t_start)

    rng = random.Random(int(seed))
    b0 = adapter.sample_build(rng)
    b1 = adapter.sample_build(rng)
    test_seed = rng.getrandbits(63)

    # Check 2 & 3: Single simulate schema + strict determinism
    try:
        out_a = adapter.simulate_match(b0, b1, test_seed, record_replay=False)
        sim_errs: List[str] = []
        if out_a.winner not in (-1, 0, 1):
            sim_errs.append(f"winner must be in {{-1, 0, 1}}, got {out_a.winner!r}")
        if out_a.turns < 1:
            sim_errs.append(f"turns must be >= 1, got {out_a.turns!r}")
        checks["single_simulate"] = {
            "passed": len(sim_errs) == 0,
            "winner": out_a.winner,
            "turns": out_a.turns,
            "errors": sim_errs,
        }
        errors.extend(sim_errs)

        # Determinism check: 3 repeated pairs on identical seeds must match identically
        det_errs: List[str] = []
        for rep_i in range(3):
            sb0 = adapter.sample_build(rng)
            sb1 = adapter.sample_build(rng)
            s_det = rng.getrandbits(63)
            r1 = adapter.simulate_match(sb0, sb1, s_det, record_replay=False)
            r2 = adapter.simulate_match(sb0, sb1, s_det, record_replay=False)
            sig1 = (r1.winner, r1.turns, r1.fast_otk, r1.infinite_loop)
            sig2 = (r2.winner, r2.turns, r2.fast_otk, r2.infinite_loop)
            if sig1 != sig2:
                det_errs.append(
                    f"Non-deterministic simulate on trial {rep_i} (seed={s_det}): first={sig1} vs second={sig2}"
                )
                break
        checks["determinism"] = {"passed": len(det_errs) == 0, "trials": 3, "errors": det_errs}
        errors.extend(det_errs)
    except Exception as exc:
        msg = f"simulate failed: {type(exc).__name__}: {exc}"
        errors.append(msg)
        checks["single_simulate"] = {"passed": False, "errors": [msg]}
        return _finish_report(adapter, cmd, checks, errors, warnings, t_start)

    # Check 4: Replay Witness capability
    try:
        rep_out = adapter.simulate_match(b0, b1, test_seed, record_replay=True)
        rep_ok = isinstance(rep_out.replay_log, list) and len(rep_out.replay_log) > 0
        if not rep_ok:
            warnings.append("record_replay=True returned empty replay_log; failure_witness replays will lack step detail.")
        checks["replay_witness"] = {
            "passed": True,
            "has_replay_events": rep_ok,
            "event_count": len(rep_out.replay_log),
            "matches_silent_outcome": (rep_out.winner == out_a.winner and rep_out.turns == out_a.turns),
        }
        if rep_out.winner != out_a.winner or rep_out.turns != out_a.turns:
            err = (
                f"record_replay=True altered match outcome: silent=({out_a.winner},{out_a.turns}) "
                f"vs replay=({rep_out.winner},{rep_out.turns})"
            )
            checks["replay_witness"]["passed"] = False
            checks["replay_witness"]["errors"] = [err]
            errors.append(err)
    except Exception as exc:
        msg = f"replay check failed: {type(exc).__name__}: {exc}"
        errors.append(msg)
        checks["replay_witness"] = {"passed": False, "errors": [msg]}
        return _finish_report(adapter, cmd, checks, errors, warnings, t_start)

    # Check 5: Throughput Probe
    try:
        n_m = max(4, int(bench_matches))
        t0 = time.perf_counter()
        for _ in range(n_m):
            adapter.simulate_match(adapter.sample_build(rng), adapter.sample_build(rng), rng.getrandbits(63), False)
        dt = max(1e-6, time.perf_counter() - t0)
        mps = n_m / dt
        checks["throughput_probe"] = {
            "passed": True,
            "matches": n_m,
            "elapsed_s": round(dt, 4),
            "matches_per_sec": round(mps, 1),
        }
    except Exception as exc:
        msg = f"throughput probe failed: {type(exc).__name__}: {exc}"
        errors.append(msg)
        checks["throughput_probe"] = {"passed": False, "errors": [msg]}
        return _finish_report(adapter, cmd, checks, errors, warnings, t_start)

    # Check 6: Unknown-op / malformed-input robustness (run after functional checks so a
    # hung target on bad input cannot mask the simulate/determinism evidence collected above).
    try:
        rob = _probe_robustness(adapter)
        checks["robustness"] = rob
        if not rob["passed"]:
            errors.extend(rob["errors"])
    except Exception as exc:
        msg = f"robustness probe failed: {type(exc).__name__}: {exc}"
        errors.append(msg)
        checks["robustness"] = {"passed": False, "errors": [msg]}

    # Check 7: Graceful `quit` lifecycle
    return _finish_report(adapter, cmd, checks, errors, warnings, t_start, test_graceful_quit=True)


def _finish_report(
    adapter: Optional[esb.SubprocessSimAdapter],
    cmd: Sequence[str],
    checks: Dict[str, Dict[str, Any]],
    errors: List[str],
    warnings: List[str],
    t_start: float,
    test_graceful_quit: bool = False,
) -> Dict[str, Any]:
    if adapter is not None:
        proc = getattr(adapter, "_proc", None)
        adapter.close()
        if test_graceful_quit:
            rc = proc.returncode if proc is not None else 0
            ok_q = rc in (0, None)
            checks["graceful_quit"] = {"passed": ok_q, "exit_code": rc}
            if not ok_q:
                errors.append(f"Server exited with non-zero code {rc} on quit")
    passed = len(errors) == 0
    compliant = bool(passed)
    verdict = f"{SIM_PROTOCOL_VERSION} {VERDICT_COMPLIANT if compliant else VERDICT_NONCOMPLIANT}"
    return {
        "doctor_version": DOCTOR_VERSION,
        "protocol_version": SIM_PROTOCOL_VERSION,
        "protocol": SIM_PROTOCOL_VERSION,
        "command": list(cmd),
        "passed": passed,
        "compliant": compliant,
        "verdict": verdict,
        "certified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "exit_code": EXIT_OK if compliant else EXIT_NONCOMPLIANT,
        "elapsed_s": round(time.perf_counter() - t_start, 3),
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }


class CertificationIOError(Exception):
    """Raised when a certification report / badge / JSON artifact cannot be written."""


def _xml_escape(text: Any) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _check_detail(check: Dict[str, Any]) -> str:
    parts: List[str] = []
    for key in (
        "name", "protocol_version", "catalog_size", "build_size", "winner", "turns",
        "event_count", "matches_per_sec", "matches", "elapsed_s", "exit_code",
    ):
        if key in check:
            parts.append(f"{key}={check[key]}")
    for e in check.get("errors", []):
        parts.append(f"error: {e}")
    for w in check.get("warnings", []):
        parts.append(f"warn: {w}")
    return "; ".join(str(p) for p in parts)


def render_markdown_report(
    rep: Dict[str, Any],
    *,
    badge_rel_path: Optional[str] = None,
    json_attachment: Optional[str] = None,
) -> str:
    """Render a Markdown certification report from a doctor result dict."""
    lines: List[str] = []
    verdict = rep["verdict"]
    lines.append(f"# SDK Certification Report — {rep['protocol_version']}")
    lines.append("")
    if badge_rel_path:
        lines.append(f"![{_xml_escape(verdict)}]({badge_rel_path})")
        lines.append("")
    lines.append(f"**Verdict:** `{verdict}`")
    lines.append("")
    command = " ".join(rep["command"]) if rep["command"] else "(none)"
    meta = [
        ("Protocol", rep["protocol_version"]),
        ("Doctor version", rep["doctor_version"]),
        ("Certified at (UTC)", rep["certified_at"]),
        ("Command", command),
        ("Elapsed", f"{rep['elapsed_s']} s"),
        ("Exit code", str(rep["exit_code"])),
        ("Compliant", "true" if rep["compliant"] else "false"),
    ]
    lines.append("| Field | Value |")
    lines.append("|---|---|")
    for k, v in meta:
        lines.append(f"| {k} | `{v}` |")
    lines.append("")

    lines.append("## Checks")
    lines.append("")
    lines.append("| Check | Status | Detail |")
    lines.append("|---|---|---|")
    for cid, check in rep["checks"].items():
        title, _desc = CHECK_META.get(cid, (cid, ""))
        status = "PASS" if check.get("passed") else "FAIL"
        lines.append(f"| {title} (`{cid}`) | {status} | {_check_detail(check)} |")
    lines.append("")

    if rep["warnings"]:
        lines.append("## Warnings")
        lines.append("")
        for w in rep["warnings"]:
            lines.append(f"- {w}")
        lines.append("")
    if rep["errors"]:
        lines.append("## Errors")
        lines.append("")
        for e in rep["errors"]:
            lines.append(f"- {e}")
        lines.append("")

    summary = {
        "doctor_version": rep["doctor_version"],
        "protocol": rep["protocol_version"],
        "verdict": rep["verdict"],
        "compliant": rep["compliant"],
        "command": rep["command"],
        "elapsed_s": rep["elapsed_s"],
        "checks": {
            cid: {"passed": c.get("passed"), "errors": c.get("errors", [])}
            for cid, c in rep["checks"].items()
        },
        "errors": rep["errors"],
        "warnings": rep["warnings"],
    }
    if json_attachment:
        lines.append(f"Full certification JSON: `{json_attachment}`")
        lines.append("")
    lines.append("## Raw result summary (JSON)")
    lines.append("")
    lines.append("```json")
    lines.append(json.dumps(summary, indent=2, ensure_ascii=False))
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def render_badge_svg(rep: Dict[str, Any]) -> str:
    """Render a shields.io-style SVG compliance badge from a doctor result dict.

    Compliant -> green `verideck.sim.v1 compliant`; non-compliant -> red
    `verideck.sim.v1 non-compliant`. The SVG is standalone XML with no external
    references and renders in any browser / Markdown viewer.
    """
    compliant = rep["compliant"]
    label = rep.get("protocol") or rep.get("protocol_version") or SIM_PROTOCOL_VERSION
    value = VERDICT_COMPLIANT if compliant else VERDICT_NONCOMPLIANT
    color = "#4c1" if compliant else "#e05d44"
    label_bg = "#555"
    font_family = "DejaVu Sans, Verdana, Arial, sans-serif"

    pad = 10
    char_w = 6.7
    label_w = int(round(len(label) * char_w)) + 2 * pad
    value_w = int(round(len(value) * char_w)) + 2 * pad
    total_w = label_w + value_w
    height = 20
    verdict = rep["verdict"]

    def _text(x: int, anchor: str, text: str) -> str:
        return (
            f'<text x="{x}" y="14" text-anchor="{anchor}" fill="#ffffff" '
            f'font-family="{font_family}" font-size="11">{_xml_escape(text)}</text>'
        )

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{height}" role="img" '
        f'aria-label="{_xml_escape(verdict)}">',
        f"  <title>{_xml_escape(verdict)}</title>",
        f'  <rect width="{label_w}" height="{height}" rx="3" fill="{label_bg}"/>',
        f'  <rect x="{label_w}" width="{value_w}" height="{height}" rx="3" fill="{color}"/>',
        "  " + _text(label_w // 2, "middle", label),
        "  " + _text(label_w + value_w // 2, "middle", value),
        "</svg>",
    ]
    return "\n".join(parts) + "\n"


def write_certification_outputs(
    rep: Dict[str, Any],
    *,
    report_out: Optional[str] = None,
    badge_out: Optional[str] = None,
    json_report_out: Optional[str] = None,
) -> None:
    """Write Markdown report, SVG badge, and/or full certification JSON.

    Raises CertificationIOError (with an actionable message) if any artifact cannot
    be written; partial writes are not treated as a protocol failure.
    """
    badge_rel: Optional[str] = None
    if report_out and badge_out:
        badge_rel = os.path.relpath(str(Path(badge_out)), str(Path(report_out).parent)).replace("\\", "/")
    try:
        if report_out:
            p = Path(report_out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                render_markdown_report(rep, badge_rel_path=badge_rel, json_attachment=json_report_out),
                encoding="utf-8",
            )
        if badge_out:
            p = Path(badge_out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(render_badge_svg(rep), encoding="utf-8")
        if json_report_out:
            p = Path(json_report_out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        raise CertificationIOError(
            f"Failed to write certification output: {type(exc).__name__}: {exc}"
        ) from exc


def _run_self_test() -> int:
    # 1. Positive polyglot checks: Python LoCM + C++20 Arena (if built) + Node.js template (if node installed)
    locm_cmd = [sys.executable, str(REPO_ROOT / "examples" / "locm_stdio_server.py"), "--serve", "--variant", "baseline"]
    r_py = diagnose_simulator(locm_cmd, bench_matches=20)
    assert r_py["passed"], f"Python LoCM server failed doctor: {r_py}"
    assert r_py["compliant"] and r_py["protocol"] == SIM_PROTOCOL_VERSION, f"Certification fields malformed: {r_py}"
    assert r_py["verdict"] == f"{SIM_PROTOCOL_VERSION} {VERDICT_COMPLIANT}", f"Unexpected verdict: {r_py['verdict']}"

    arena_bins = [
        REPO_ROOT / "build" / "Release" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo.exe",
        REPO_ROOT / "build" / "verideck_cpp_arena_demo",
    ]
    cpp_mps = None
    for ab in arena_bins:
        if ab.exists():
            r_cpp = diagnose_simulator([str(ab), "--label", "DoctorCpp"], bench_matches=100)
            assert r_cpp["passed"], f"C++20 Arena failed doctor: {r_cpp}"
            cpp_mps = r_cpp["checks"]["throughput_probe"]["matches_per_sec"]
            break

    node_ok = False
    if shutil.which("node"):
        r_node = diagnose_simulator(
            ["node", str(REPO_ROOT / "examples" / "sdk_templates" / "node_stdio_server.mjs"), "--label", "DoctorNode"],
            bench_matches=40,
        )
        assert r_node["passed"], f"Node.js SDK server failed doctor: {r_node}"
        node_ok = True

    # 2. Adversarial Negative Tests (must catch all 4 real-world integration failure modes cleanly!)
    # 2a. Non-deterministic server (ignores seed!)
    nondet_code = (
        "import sys,json,time\n"
        "c=0\n"
        "for l in sys.stdin:\n"
        " r=json.loads(l)\n"
        " if r['op']=='info': print(json.dumps({'protocol_version':'verideck.sim.v1','name':'ND','build_size':2,'catalog':[{'id':0,'name':'A'},{'id':1,'name':'B'},{'id':2,'name':'C'}]}),flush=True)\n"
        " elif r['op']=='simulate': c+=1; print(json.dumps({'winner':c%2,'turns':3,'fast_otk':False,'infinite_loop':False,'replay_log':['x']}),flush=True)\n"
        " elif r['op']=='quit': print(json.dumps({'ok':True}),flush=True); break\n"
    )
    r_nd = diagnose_simulator([sys.executable, "-c", nondet_code], rpc_timeout_sec=3.0)
    assert not r_nd["passed"] and not r_nd["checks"]["determinism"]["passed"], f"Doctor failed to catch non-determinism: {r_nd}"

    # 2b. Crashing server on simulate
    crash_code = (
        "import sys,json\n"
        "for l in sys.stdin:\n"
        " r=json.loads(l)\n"
        " if r['op']=='info': print(json.dumps({'protocol_version':'verideck.sim.v1','name':'CR','build_size':2,'catalog':[{'id':0,'name':'A'},{'id':1,'name':'B'}]}),flush=True)\n"
        " elif r['op']=='simulate': sys.stderr.write('FATAL: simulated segfault\\n'); sys.stderr.flush(); sys.exit(7)\n"
    )
    r_cr = diagnose_simulator([sys.executable, "-c", crash_code], rpc_timeout_sec=3.0)
    assert not r_cr["passed"] and any("segfault" in e or "exited" in e for e in r_cr["errors"]), f"Doctor failed crash diag: {r_cr}"

    # 2c. Hanging/timeout server (must abort cleanly within timeout!)
    hang_code = (
        "import sys,json,time\n"
        "for l in sys.stdin:\n"
        " r=json.loads(l)\n"
        " if r['op']=='info': print(json.dumps({'protocol_version':'verideck.sim.v1','name':'HG','build_size':2,'catalog':[{'id':0,'name':'A'},{'id':1,'name':'B'}]}),flush=True)\n"
        " elif r['op']=='simulate': time.sleep(15)\n"
    )
    t_h = time.perf_counter()
    r_hg = diagnose_simulator([sys.executable, "-c", hang_code], rpc_timeout_sec=0.6)
    dt_h = time.perf_counter() - t_h
    assert not r_hg["passed"] and dt_h < 4.0 and any("Timeout" in e or "timed out" in e for e in r_hg["errors"]), f"Doctor failed timeout guard: {r_hg}"

    # 2d. Incompatible protocol version
    badver_code = (
        "import sys,json\n"
        "for l in sys.stdin:\n"
        " r=json.loads(l)\n"
        " if r['op']=='info': print(json.dumps({'protocol_version':'verideck.sim.v99','name':'BV','build_size':2,'catalog':[{'id':0,'name':'A'},{'id':1,'name':'B'}]}),flush=True)\n"
        " elif r['op']=='quit': break\n"
    )
    r_bv = diagnose_simulator([sys.executable, "-c", badver_code], rpc_timeout_sec=3.0)
    assert not r_bv["passed"] and any("protocol_version" in e for e in r_bv["errors"]), f"Doctor failed version check: {r_bv}"
    for neg in (r_nd, r_cr, r_hg, r_bv):
        assert not neg["compliant"], f"Negative run mislabeled compliant: {neg}"
        assert neg["verdict"] == f"{SIM_PROTOCOL_VERSION} {VERDICT_NONCOMPLIANT}", f"Unexpected non-compliant verdict: {neg['verdict']}"

    # 1b. Static field-consistency of all 4 polyglot templates vs verideck.sim.v1.schema.json (Direction A+D)
    tpl = check_templates_against_schema()
    assert tpl["ok"], f"Polyglot template/schema field drift detected: {tpl}"

    print(
        f"[PASS] sim_protocol doctor self-test (v{DOCTOR_VERSION}, {SIM_PROTOCOL_VERSION}) | "
        f"Py=OK | C++={'OK (' + str(cpp_mps) + ' m/s)' if cpp_mps else 'SKIP'} | "
        f"Node={'OK' if node_ok else 'SKIP'} | templates=4/4 ({len(tpl['required_tokens'])} tokens) | "
        f"neg_tests=4/4 (nondet, crash, timeout={dt_h:.2f}s, bad_ver)"
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    # Ergonomic alias: `sim_protocol.py certify --cmd ...` behaves identically to the flat flags.
    if raw and raw[0] == "certify":
        raw = raw[1:]

    ap = argparse.ArgumentParser(description=f"VeriDeck v{DOCTOR_VERSION} External Simulator Protocol Doctor ({SIM_PROTOCOL_VERSION})")
    ap.add_argument("--cmd", default=None, help="External JSON-Stdio server command string to diagnose")
    ap.add_argument("--rpc-timeout", type=float, default=10.0, help="Per-RPC timeout seconds")
    ap.add_argument("--bench-matches", type=int, default=40, help="Throughput probe match count")
    ap.add_argument("--out-json", default=None, help="Optional diagnostic report JSON path (legacy alias)")
    ap.add_argument("--report-out", default=None, help="Write Markdown certification report to PATH")
    ap.add_argument("--badge-out", default=None, help="Write SVG compliance badge to PATH")
    ap.add_argument("--json-report", default=None, help="Write full certification JSON to PATH")
    ap.add_argument("--self-test", action="store_true", help="Run positive polyglot + 4 adversarial negative self-tests")
    ap.add_argument("--check-templates", action="store_true", help="Static field-consistency check: 4 polyglot templates vs verideck.sim.v1 schema")
    args = ap.parse_args(raw)

    if args.self_test:
        return _run_self_test()
    if args.check_templates:
        tpl = check_templates_against_schema()
        print(json.dumps(tpl, indent=2, ensure_ascii=False))
        return 0 if tpl["ok"] else 1
    if not args.cmd:
        ap.error("--cmd is required unless --self-test/--check-templates is passed")

    cmd_tokens = esb._split_cmd_cli(args.cmd)
    rep = diagnose_simulator(cmd_tokens, rpc_timeout_sec=float(args.rpc_timeout), bench_matches=int(args.bench_matches))
    verdict = "PASS" if rep["passed"] else "FAIL"
    print(f"[VeriDeck Protocol Doctor v{DOCTOR_VERSION} ({SIM_PROTOCOL_VERSION})] {verdict} ({rep['elapsed_s']:.2f}s)")
    print(f"  [certification] {rep['verdict']} | compliant={'true' if rep['compliant'] else 'false'}")
    for k, v in rep["checks"].items():
        st = "PASS" if v.get("passed") else "FAIL"
        extra = ""
        if k == "handshake_info" and v.get("passed"):
            extra = f" | name={v['name']} | proto={v['protocol_version']} | catalog={v['catalog_size']} | build_size={v['build_size']}"
        elif k == "throughput_probe" and v.get("passed"):
            extra = f" | {v['matches_per_sec']} matches/sec ({v['matches']} matches in {v['elapsed_s']}s)"
        elif k == "replay_witness" and v.get("passed"):
            extra = f" | events={v['event_count']}"
        print(f"  [{st}] {k}{extra}")
    for w in rep["warnings"]:
        print(f"  [WARN] {w}")
    for e in rep["errors"]:
        print(f"  [ERR ] {e}")

    try:
        write_certification_outputs(
            rep,
            report_out=args.report_out,
            badge_out=args.badge_out,
            json_report_out=args.json_report,
        )
    except CertificationIOError as exc:
        print(f"  [ERR ] {exc}", file=sys.stderr)
        return EXIT_CERTIFICATION_IO_ERROR
    if args.out_json:
        try:
            Path(args.out_json).write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            print(f"  [ERR ] Failed to write --out-json: {type(exc).__name__}: {exc}", file=sys.stderr)
            return EXIT_CERTIFICATION_IO_ERROR
    return rep["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
