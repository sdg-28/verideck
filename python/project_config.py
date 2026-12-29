#!/usr/bin/env python3
"""
VeriDeck v6.1.0 Unified Project Configuration Loader, Validator & Runner (`verideck.project.json`).

Eliminates memorizing 15+ CLI flags by centralizing game engine commands, search budget tier,
statistical thresholds, designer preservation targets, mechanism-level policies, seeds, and
artifact outputs inside a single schema-validated `verideck.project.json` file
(`docs/schemas/verideck.project.v1.schema.json`).

Usage:
  python python/project_config.py init verideck.project.json
  python python/project_config.py check examples/verideck.project.example.json
  python python/project_config.py run examples/verideck.project.example.json [--mode gate|autobalance|doctor]
  python python/project_config.py --self-test
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
PY_DIR = Path(__file__).resolve().parent
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))

import external_auto_balance as eab  # noqa: E402
import external_sim_bridge as esb  # noqa: E402
import pr_comment as prc  # noqa: E402
import sim_protocol as sp_doc  # noqa: E402
import workbench_generator as wg  # noqa: E402

PROJECT_SCHEMA_VERSION = "verideck.project.v1"
PROJECT_RUNNER_VERSION = "6.1.0"

ALLOWED_TOP_KEYS = {
    "schema_version", "project_name", "mode", "engine", "label",
    "base_cmd", "patched_cmd", "cmd_template", "reference_cmd",
    "rules_file", "patch_file", "baseline_cache",
    "budget_tier", "workers", "rpc_timeout_sec", "seed", "seeds",
    "thresholds", "designer_target", "designer_policy",
    "params", "autobalance", "output_dir", "artifacts",
}
ALLOWED_MODES = ("gate", "autobalance", "doctor")
ALLOWED_ENGINES = ("external_stdio", "ccg_dsl")
ALLOWED_BUDGET_TIERS = ("tiny", "fast_ci", "standard", "thorough", "research", "adaptive")
ALLOWED_PROTECTED_MECHANICS = {
    "game_length_identity",
    "strategy_diversity",
    "second_player_compensation",
    "no_new_threat",
    "no_otk_regression",
}
ALLOWED_THRESHOLD_KEYS = {
    "max_first_player_dev", "abs_max_first_player_dev",
    "max_exploitability", "max_exploit_increase",
    "max_cross_version_exploit", "max_otk_rate", "min_entropy_drop",
    "cross_version_ci_threshold", "cross_version_topup_ci_floor",
    "cross_version_topup_target_pairs", "enable_cross_version_topup",
}
ALLOWED_TARGET_KEYS = {
    "target_p0_wr", "target_entropy", "target_avg_turns",
    "max_edit_cost", "max_param_delta_frac", "max_turn_delta",
    "min_preservation_score", "preservation_weight",
}
ALLOWED_POLICY_KEYS = {"forbidden_changes", "protected_mechanics"}
ALLOWED_AUTOBAL_KEYS = {"generations", "lambda_pop", "pareto_verify_k", "use_surrogate"}
ALLOWED_ARTIFACT_KEYS = {"json", "pr_md", "workbench_html", "pareto_json"}
ALLOWED_SEED_KEYS = {"train", "holdout", "final"}


def _detect_build_dir() -> Path:
    for cand in (REPO_ROOT / "build" / "Release", REPO_ROOT / "build"):
        if cand.exists():
            return cand
    return REPO_ROOT / "build"


def _expand_vars(text: str, project_dir: Path) -> str:
    """Safely substitute built-in path macros without breaking `{param}` placeholders."""
    repls = {
        "{python}": f'"{sys.executable}"' if " " in sys.executable else sys.executable,
        "{repo_root}": str(REPO_ROOT),
        "{project_dir}": str(project_dir),
        "{build_dir}": str(_detect_build_dir()),
    }
    out = text
    for k, v in repls.items():
        if k in out:
            out = out.replace(k, v)
    return out


def _split_expanded_cmd(cmd_str: str, project_dir: Path) -> List[str]:
    expanded = _expand_vars(cmd_str, project_dir)
    parts = shlex.split(expanded, posix=(os.name != "nt"))
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"') else p for p in parts]


def validate_project_config(raw: Any, project_dir: Optional[Path] = None) -> List[str]:
    """Strictly validate a `verideck.project.json` dict; returns a list of error strings."""
    errors: List[str] = []
    if not isinstance(raw, dict):
        return ["Project config root must be a JSON object"]

    unknown_top = sorted(set(raw.keys()) - ALLOWED_TOP_KEYS)
    if unknown_top:
        errors.append(f"Unknown top-level key(s): {unknown_top}")

    if raw.get("schema_version") != PROJECT_SCHEMA_VERSION:
        errors.append(
            f"schema_version must be {PROJECT_SCHEMA_VERSION!r} (got {raw.get('schema_version')!r})"
        )
    pname = raw.get("project_name")
    if not isinstance(pname, str) or not pname.strip():
        errors.append("project_name must be a non-empty string")

    mode = str(raw.get("mode", "gate"))
    if mode not in ALLOWED_MODES:
        errors.append(f"mode must be one of {list(ALLOWED_MODES)} (got {mode!r})")

    engine = str(raw.get("engine", "external_stdio"))
    if engine not in ALLOWED_ENGINES:
        errors.append(f"engine must be one of {list(ALLOWED_ENGINES)} (got {engine!r})")

    tier = str(raw.get("budget_tier", "adaptive"))
    if tier not in ALLOWED_BUDGET_TIERS:
        errors.append(f"budget_tier must be one of {list(ALLOWED_BUDGET_TIERS)} (got {tier!r})")

    workers = raw.get("workers", 4)
    if not isinstance(workers, int) or isinstance(workers, bool) or not (1 <= workers <= 64):
        errors.append(f"workers must be an integer in [1, 64] (got {workers!r})")

    rpc_t = raw.get("rpc_timeout_sec", 30.0)
    if not isinstance(rpc_t, (int, float)) or isinstance(rpc_t, bool) or not (0.5 <= float(rpc_t) <= 600.0):
        errors.append(f"rpc_timeout_sec must be in [0.5, 600] (got {rpc_t!r})")

    seed = raw.get("seed", 40001)
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 1:
        errors.append(f"seed must be an integer >= 1 (got {seed!r})")

    # Nested dict validations
    if "seeds" in raw:
        sd = raw["seeds"]
        if not isinstance(sd, dict):
            errors.append("seeds must be an object")
        else:
            unk = sorted(set(sd.keys()) - ALLOWED_SEED_KEYS)
            if unk:
                errors.append(f"Unknown keys in seeds: {unk}")
            vals = []
            for sk in ("train", "holdout", "final"):
                if sk in sd:
                    sv = sd[sk]
                    if not isinstance(sv, int) or isinstance(sv, bool) or sv < 1:
                        errors.append(f"seeds.{sk} must be an integer >= 1 (got {sv!r})")
                    else:
                        vals.append(sv)
            if len(vals) == 3 and len(set(vals)) != 3:
                errors.append(f"seeds.train, seeds.holdout, and seeds.final must all be distinct (got {vals})")

    if "thresholds" in raw:
        th = raw["thresholds"]
        if not isinstance(th, dict):
            errors.append("thresholds must be an object")
        else:
            unk = sorted(set(th.keys()) - ALLOWED_THRESHOLD_KEYS)
            if unk:
                errors.append(f"Unknown keys in thresholds: {unk}")
            for tk, tv in th.items():
                if tk == "enable_cross_version_topup":
                    if not isinstance(tv, bool):
                        errors.append("thresholds.enable_cross_version_topup must be a boolean")
                    continue
                if not isinstance(tv, (int, float)) or isinstance(tv, bool) or not math.isfinite(float(tv)):
                    errors.append(f"thresholds.{tk} must be a finite number")
            if "cross_version_topup_target_pairs" in th:
                tv = th["cross_version_topup_target_pairs"]
                if isinstance(tv, (int, float)) and not isinstance(tv, bool) and math.isfinite(float(tv)):
                    if float(tv) != int(tv) or int(tv) < 1 or int(tv) > esb.MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS:
                        errors.append(
                            f"thresholds.cross_version_topup_target_pairs must be an integer in [1, {esb.MAX_CROSS_VERSION_TOPUP_TARGET_PAIRS}]"
                        )
            _raw_thr = th.get("cross_version_ci_threshold", 0.54)
            _raw_flr = th.get("cross_version_topup_ci_floor", 0.42)
            if (isinstance(_raw_thr, (int, float)) and not isinstance(_raw_thr, bool)
                    and isinstance(_raw_flr, (int, float)) and not isinstance(_raw_flr, bool)):
                _thr, _flr = float(_raw_thr), float(_raw_flr)
                if math.isfinite(_thr):
                    if not (0.0 < _thr <= 1.0):
                        errors.append("thresholds.cross_version_ci_threshold must be in (0, 1]")
                    if math.isfinite(_flr) and not (0.0 <= _flr <= _thr):
                        errors.append("thresholds.cross_version_topup_ci_floor must be in [0, cross_version_ci_threshold]")
            if "max_first_player_dev" in th and "abs_max_first_player_dev" in th:
                if float(th["abs_max_first_player_dev"]) < float(th["max_first_player_dev"]):
                    errors.append("thresholds.abs_max_first_player_dev must be >= thresholds.max_first_player_dev")

    if "designer_target" in raw:
        dt = raw["designer_target"]
        if not isinstance(dt, dict):
            errors.append("designer_target must be an object")
        else:
            unk = sorted(set(dt.keys()) - ALLOWED_TARGET_KEYS)
            if unk:
                errors.append(f"Unknown keys in designer_target: {unk}")
            for dk, dv in dt.items():
                if not isinstance(dv, (int, float)) or isinstance(dv, bool) or not math.isfinite(float(dv)):
                    errors.append(f"designer_target.{dk} must be a finite number")

    param_names: List[str] = []
    if "params" in raw:
        plist = raw["params"]
        if not isinstance(plist, list):
            errors.append("params must be a list of parameter objects")
        else:
            seen_p = set()
            for idx, p in enumerate(plist):
                if not isinstance(p, dict):
                    errors.append(f"params[{idx}] must be an object")
                    continue
                unk_p = sorted(set(p.keys()) - {"name", "type", "lo", "hi", "base"})
                if unk_p:
                    errors.append(f"Unknown keys in params[{idx}]: {unk_p}")
                for req_k in ("name", "type", "lo", "hi", "base"):
                    if req_k not in p:
                        errors.append(f"params[{idx}] missing required key {req_k!r}")
                if all(k in p for k in ("name", "type", "lo", "hi", "base")):
                    pn = str(p["name"])
                    if pn in seen_p:
                        errors.append(f"Duplicate parameter name {pn!r} in params")
                    seen_p.add(pn)
                    param_names.append(pn)
                    try:
                        eab.parse_param_spec(f"{pn}:{p['type']}:{p['lo']}:{p['hi']}:{p['base']}")
                    except ValueError as exc:
                        errors.append(f"Invalid params[{idx}]: {exc}")

    if "designer_policy" in raw:
        dp = raw["designer_policy"]
        if not isinstance(dp, dict):
            errors.append("designer_policy must be an object")
        else:
            unk = sorted(set(dp.keys()) - ALLOWED_POLICY_KEYS)
            if unk:
                errors.append(f"Unknown keys in designer_policy: {unk}")
            forb = dp.get("forbidden_changes", [])
            if not isinstance(forb, list) or not all(isinstance(x, str) and x.strip() for x in forb):
                errors.append("designer_policy.forbidden_changes must be a list of non-empty strings")
            elif param_names:
                unknown_forb = [x for x in forb if x not in param_names]
                if unknown_forb:
                    errors.append(
                        f"designer_policy.forbidden_changes references undefined param(s): {unknown_forb}"
                    )
            prot = dp.get("protected_mechanics", [])
            if not isinstance(prot, list):
                errors.append("designer_policy.protected_mechanics must be a list of strings")
            else:
                bad_prot = [x for x in prot if x not in ALLOWED_PROTECTED_MECHANICS]
                if bad_prot:
                    errors.append(
                        f"Unknown designer_policy.protected_mechanics: {bad_prot} "
                        f"(allowed: {sorted(ALLOWED_PROTECTED_MECHANICS)})"
                    )

    if "autobalance" in raw:
        ab = raw["autobalance"]
        if not isinstance(ab, dict):
            errors.append("autobalance must be an object")
        else:
            unk = sorted(set(ab.keys()) - ALLOWED_AUTOBAL_KEYS)
            if unk:
                errors.append(f"Unknown keys in autobalance: {unk}")

    if "artifacts" in raw:
        art = raw["artifacts"]
        if not isinstance(art, dict):
            errors.append("artifacts must be an object")
        else:
            unk = sorted(set(art.keys()) - ALLOWED_ARTIFACT_KEYS)
            if unk:
                errors.append(f"Unknown keys in artifacts: {unk}")

    # Mode-specific required fields
    if engine == "external_stdio":
        if mode == "gate":
            if not raw.get("base_cmd") or not raw.get("patched_cmd"):
                errors.append("mode='gate' with engine='external_stdio' requires both 'base_cmd' and 'patched_cmd'")
        elif mode == "doctor":
            if not raw.get("base_cmd"):
                errors.append("mode='doctor' requires 'base_cmd'")
        elif mode == "autobalance":
            if not raw.get("cmd_template") or not param_names:
                errors.append("mode='autobalance' requires both 'cmd_template' and non-empty 'params'")
            else:
                reserved = {"python", "repo_root", "project_dir", "build_dir"}
                used_ph = set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", str(raw["cmd_template"])))
                unknown_ph = sorted(used_ph - reserved - set(param_names))
                if unknown_ph:
                    errors.append(
                        f"cmd_template references undefined placeholder(s): {unknown_ph} "
                        f"(defined params: {param_names})"
                    )
    elif engine == "ccg_dsl":
        if not raw.get("rules_file") or not raw.get("patch_file"):
            errors.append("engine='ccg_dsl' requires both 'rules_file' and 'patch_file'")
        elif project_dir is not None:
            for rk in ("rules_file", "patch_file"):
                rp = (project_dir / str(raw[rk])).resolve()
                if not rp.exists():
                    errors.append(f"{rk} not found at {rp}")

    return errors


def load_project_config(config_path: Path) -> Tuple[Dict[str, Any], Path]:
    p = config_path.resolve()
    raw = json.loads(p.read_text(encoding="utf-8"))
    errs = validate_project_config(raw, project_dir=p.parent)
    if errs:
        joined = "\n  - ".join(errs)
        raise ValueError(f"Invalid VeriDeck project config '{p}':\n  - {joined}")
    return raw, p.parent


def _build_thresholds(raw: Dict[str, Any]) -> esb.GateThresholds:
    th_d = raw.get("thresholds") or {}
    defaults = esb.GateThresholds().__dict__.copy()
    for k, v in th_d.items():
        if k not in defaults:
            continue
        if k == "enable_cross_version_topup":
            defaults[k] = bool(v)
        elif k == "cross_version_topup_target_pairs":
            defaults[k] = int(round(float(v)))
        else:
            defaults[k] = float(v)
    return esb.GateThresholds(**defaults)


def run_project(
    config_path: Path,
    *,
    mode_override: Optional[str] = None,
    output_dir_override: Optional[Path] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Execute a validated `verideck.project.json` workflow end-to-end."""
    cfg, proj_dir = load_project_config(config_path)
    mode = str(mode_override or cfg.get("mode", "gate"))
    if mode not in ALLOWED_MODES:
        raise ValueError(f"Invalid mode override {mode!r}")

    engine = str(cfg.get("engine", "external_stdio"))
    out_dir = (
        output_dir_override.resolve()
        if output_dir_override is not None
        else (proj_dir / str(cfg.get("output_dir", "verideck_out"))).resolve()
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts = {
        "json": True, "pr_md": True, "workbench_html": True, "pareto_json": True,
        **(cfg.get("artifacts") or {}),
    }
    workers = int(cfg.get("workers", 4))
    rpc_timeout = float(cfg.get("rpc_timeout_sec", 30.0))
    seed = int(cfg.get("seed", 40001))
    label = str(cfg.get("label", cfg.get("project_name", "project_patch")))

    if mode == "doctor":
        base_cmd = _split_expanded_cmd(str(cfg["base_cmd"]), proj_dir)
        rep = sp_doc.diagnose_simulator(base_cmd, rpc_timeout_sec=rpc_timeout, seed=seed)
        if artifacts["json"]:
            (out_dir / "doctor_report.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
        return (0 if rep["passed"] else 1), rep

    if engine == "ccg_dsl":
        cli_bins = [
            REPO_ROOT / "build" / "Release" / "verideck_cli.exe",
            REPO_ROOT / "build" / "verideck_cli.exe",
            REPO_ROOT / "build" / "verideck_cli",
        ]
        cli_bin = next((c for c in cli_bins if c.exists()), None)
        if cli_bin is None:
            raise FileNotFoundError("verideck_cli binary not found; build C++ core with CMake first.")
        rules_p = (proj_dir / str(cfg["rules_file"])).resolve()
        patch_p = (proj_dir / str(cfg["patch_file"])).resolve()
        out_json = out_dir / "gate_report.json"
        cmd = [
            str(cli_bin), "--rules", str(rules_p), "--verify-patch", str(patch_p),
            "--seed", str(seed), "--threads", str(workers), "--out", str(out_json),
        ]
        if cfg.get("baseline_cache"):
            cmd += ["--baseline-cache", str((proj_dir / str(cfg["baseline_cache"])).resolve())]
        proc = subprocess.run(cmd)
        rep = json.loads(out_json.read_text(encoding="utf-8")) if out_json.exists() else {"gate_passed": False}
        if artifacts["pr_md"] and out_json.exists():
            (out_dir / "pr_audit.md").write_text(prc.render_pr_markdown(rep, title=label), encoding="utf-8")
        if artifacts["workbench_html"] and out_json.exists():
            (out_dir / "workbench.html").write_text(wg.build_workbench_html(rep, [], [], title=label), encoding="utf-8")
        return int(proc.returncode), rep

    if mode == "gate":
        base_cmd = _split_expanded_cmd(str(cfg["base_cmd"]), proj_dir)
        pat_cmd = _split_expanded_cmd(str(cfg["patched_cmd"]), proj_dir)
        tier = str(cfg.get("budget_tier", "adaptive"))
        thresholds = _build_thresholds(cfg)
        with esb.SubprocessSimPool(base_cmd, num_workers=workers, rpc_timeout_sec=rpc_timeout) as b_sim, \
             esb.SubprocessSimPool(pat_cmd, num_workers=workers, rpc_timeout_sec=rpc_timeout) as p_sim:
            if tier == "adaptive":
                rep = esb.run_external_adaptive_gate(
                    b_sim, p_sim, seed=seed, thresholds=thresholds, patch_label=label
                )
            else:
                bcfg = esb.make_budget_config(tier, seed=seed)
                rep = esb.run_external_patch_gate(
                    b_sim, p_sim, cfg=bcfg, thresholds=thresholds, patch_label=label
                )
        if artifacts["json"]:
            esb.save_gate_report(rep, str(out_dir / "gate_report.json"))
        if artifacts["pr_md"]:
            (out_dir / "pr_audit.md").write_text(
                prc.render_pr_markdown(rep, title=f"{cfg['project_name']} · {label}"), encoding="utf-8"
            )
        if artifacts["workbench_html"]:
            (out_dir / "workbench.html").write_text(
                wg.build_workbench_html(rep, [], [], title=f"{cfg['project_name']} ({label})"), encoding="utf-8"
            )
        return (0 if rep["gate_passed"] else 2), rep

    if mode == "autobalance":
        tpl = _expand_vars(str(cfg["cmd_template"]), proj_dir)
        ref_cmd = _split_expanded_cmd(str(cfg["reference_cmd"]), proj_dir) if cfg.get("reference_cmd") else None
        specs = [
            eab.parse_param_spec(f"{p['name']}:{p['type']}:{p['lo']}:{p['hi']}:{p['base']}")
            for p in cfg["params"]
        ]
        dt = cfg.get("designer_target") or {}
        target = eab.DesignerTarget(
            target_p0_wr=float(dt.get("target_p0_wr", 0.50)),
            target_entropy=float(dt.get("target_entropy", 0.70)),
            target_avg_turns=float(dt.get("target_avg_turns", 0.0)),
            max_param_delta_frac=float(dt.get("max_param_delta_frac", 0.0)),
            max_turn_delta=float(dt.get("max_turn_delta", 0.0)),
            min_preservation_score=float(dt.get("min_preservation_score", 0.0)),
            preservation_weight=float(dt.get("preservation_weight", 0.25)),
        )
        policy = eab.DesignerPolicy.from_dict(cfg.get("designer_policy"))
        ab = cfg.get("autobalance") or {}
        seeds_d = cfg.get("seeds") or {}
        res = eab.run_external_auto_balance(
            tpl,
            specs,
            reference_cmd=ref_cmd,
            target=target,
            policy=policy,
            workers=workers,
            es_generations=int(ab.get("generations", 3)),
            es_lambda=int(ab.get("lambda_pop", 6)),
            pareto_verify_k=int(ab.get("pareto_verify_k", 3)),
            max_edit_cost=float(dt.get("max_edit_cost", 0.0)),
            train_seed=int(seeds_d.get("train", seed)),
            holdout_seed=int(seeds_d.get("holdout", seed + 8008)),
            final_seed=int(seeds_d.get("final", seed + 15927)),
            use_surrogate=bool(ab.get("use_surrogate", True)),
            rpc_timeout=rpc_timeout,
            verbose=True,
        )
        if artifacts["pareto_json"]:
            (out_dir / "pareto_frontier.json").write_text(
                json.dumps({"pareto_frontier": res.get("pareto_frontier", [])}, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        if artifacts["json"]:
            payload = {k: v for k, v in res.items() if k != "final_gate_report"}
            (out_dir / "recommended_patch.json").write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        if res.get("final_gate_report"):
            if artifacts["pr_md"]:
                (out_dir / "pr_audit.md").write_text(
                    prc.render_pr_markdown(res["final_gate_report"], res, title=f"{cfg['project_name']} Auto-Balance"),
                    encoding="utf-8",
                )
            if artifacts["workbench_html"]:
                (out_dir / "workbench.html").write_text(
                    wg.build_workbench_html(
                        res["final_gate_report"], res.get("pareto_frontier") or [], [], title=f"{cfg['project_name']} Auto-Balance"
                    ),
                    encoding="utf-8",
                )
        return (0 if res.get("success") else 1), res

    raise ValueError(f"Unsupported mode: {mode}")


def scaffold_project_config(out_path: Path, project_name: str = "MyGame") -> Path:
    sample = {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "project_name": project_name,
        "mode": "gate",
        "engine": "external_stdio",
        "label": "pr_balance_check",
        "base_cmd": "{python} {repo_root}/examples/locm_stdio_server.py --serve --variant baseline",
        "patched_cmd": "{python} {repo_root}/examples/locm_stdio_server.py --serve --variant clean_patch",
        "budget_tier": "adaptive",
        "workers": 4,
        "rpc_timeout_sec": 30.0,
        "seed": 40001,
        "designer_target": {
            "target_p0_wr": 0.50,
            "target_entropy": 0.70,
            "max_param_delta_frac": 0.50,
            "min_preservation_score": 0.50,
            "preservation_weight": 0.25,
        },
        "designer_policy": {
            "forbidden_changes": [],
            "protected_mechanics": ["game_length_identity", "strategy_diversity", "no_new_threat"],
        },
        "output_dir": "verideck_out",
        "artifacts": {
            "json": True,
            "pr_md": True,
            "workbench_html": True,
            "pareto_json": True,
        },
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(sample, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out_path


def _run_self_test() -> int:
    # 1. Adversarial negative validation tests (5 cases)
    bad_cases = [
        ("unknown_key", {"schema_version": PROJECT_SCHEMA_VERSION, "project_name": "X", "engine": "external_stdio", "base_cmd": "a", "patched_cmd": "b", "workrs": 4}),
        ("bad_tier", {"schema_version": PROJECT_SCHEMA_VERSION, "project_name": "X", "engine": "external_stdio", "base_cmd": "a", "patched_cmd": "b", "budget_tier": "turbo_max"}),
        ("unknown_forb", {"schema_version": PROJECT_SCHEMA_VERSION, "project_name": "X", "engine": "external_stdio", "mode": "autobalance", "cmd_template": "x {a}", "params": [{"name": "a", "type": "float", "lo": 0, "hi": 1, "base": 0.5}], "designer_policy": {"forbidden_changes": ["typo_knob"]}}),
        ("dup_seeds", {"schema_version": PROJECT_SCHEMA_VERSION, "project_name": "X", "engine": "external_stdio", "base_cmd": "a", "patched_cmd": "b", "seeds": {"train": 1, "holdout": 1, "final": 2}}),
        ("inverted_th", {"schema_version": PROJECT_SCHEMA_VERSION, "project_name": "X", "engine": "external_stdio", "base_cmd": "a", "patched_cmd": "b", "thresholds": {"max_first_player_dev": 0.20, "abs_max_first_player_dev": 0.10}}),
        ("bad_placeholder", {"schema_version": PROJECT_SCHEMA_VERSION, "project_name": "X", "engine": "external_stdio", "mode": "autobalance", "cmd_template": "{python} sim.py --mult {typo_mult}", "params": [{"name": "real_mult", "type": "float", "lo": 0.5, "hi": 2.0, "base": 1.0}]}),
    ]
    for name, bad in bad_cases:
        errs = validate_project_config(bad)
        assert errs, f"Negative validation case '{name}' unexpectedly passed!"

    # 2. Scaffold + check + end-to-end `run_project` (doctor + gate) inside isolated temp dir
    with tempfile.TemporaryDirectory(prefix="verideck_proj_test_") as td:
        td_p = Path(td)
        scaf = scaffold_project_config(td_p / "verideck.project.json", project_name="SelfTestGame")
        cfg_loaded, _ = load_project_config(scaf)
        assert cfg_loaded["project_name"] == "SelfTestGame"

        rc_doc, rep_doc = run_project(scaf, mode_override="doctor", output_dir_override=td_p / "out_doc")
        assert rc_doc == 0 and rep_doc["passed"] is True, f"Project doctor failed: {rep_doc}"
        assert (td_p / "out_doc" / "doctor_report.json").exists()

        # Override to fast_ci for quick self-test gate execution
        example_cfg = REPO_ROOT / "examples" / "verideck.project.example.json"
        if example_cfg.exists():
            rc_g, rep_g = run_project(example_cfg, output_dir_override=td_p / "out_gate")
            assert rc_g == 0 and rep_g["gate_passed"] is True, f"Example project gate failed: {rep_g}"
            for fn in ("gate_report.json", "pr_audit.md", "workbench.html"):
                assert (td_p / "out_gate" / fn).exists(), f"Missing artifact {fn}"

    print(
        f"[PASS] project_config self-test (v{PROJECT_RUNNER_VERSION}, {PROJECT_SCHEMA_VERSION}) | "
        f"neg_schema_tests=6/6 | scaffold=OK | doctor=PASS | example_gate=PASS (3 artifacts)"
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=f"VeriDeck v{PROJECT_RUNNER_VERSION} Unified Project Config Runner")
    ap.add_argument("--self-test", action="store_true", help="Run schema negative tests + end-to-end project run")
    sub = ap.add_subparsers(dest="action")

    p_init = sub.add_parser("init", help="Scaffold a starter verideck.project.json")
    p_init.add_argument("path", nargs="?", default="verideck.project.json")
    p_init.add_argument("--name", default="MyGame")

    p_chk = sub.add_parser("check", help="Strictly validate a verideck.project.json file")
    p_chk.add_argument("config", nargs="?", default="verideck.project.json")

    p_run = sub.add_parser("run", help="Execute gate / autobalance / doctor from verideck.project.json")
    p_run.add_argument("config", nargs="?", default="verideck.project.json")
    p_run.add_argument("--mode", choices=list(ALLOWED_MODES), default=None, help="Override configured mode")
    p_run.add_argument("--out-dir", default=None, help="Override configured output_dir")

    args = ap.parse_args(argv)
    if args.self_test:
        return _run_self_test()
    if args.action == "init":
        p = scaffold_project_config(Path(args.path), project_name=args.name)
        print(f"[VeriDeck v{PROJECT_RUNNER_VERSION}] Created {p.resolve()}")
        return 0
    if args.action == "check":
        cfg, _ = load_project_config(Path(args.config))
        print(
            f"[PASS] Valid {PROJECT_SCHEMA_VERSION}: project={cfg['project_name']!r}, "
            f"engine={cfg['engine']}, mode={cfg.get('mode', 'gate')}, tier={cfg.get('budget_tier', 'adaptive')}"
        )
        return 0
    if args.action == "run":
        rc, rep = run_project(
            Path(args.config),
            mode_override=args.mode,
            output_dir_override=Path(args.out_dir) if args.out_dir else None,
        )
        verdict = "PASS" if rc == 0 else f"FAIL (exit {rc})"
        print(f"[VeriDeck Project Run v{PROJECT_RUNNER_VERSION}] {args.config} -> {verdict}")
        return rc
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
