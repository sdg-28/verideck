#!/usr/bin/env python3
"""VeriDeck v3.4.0: Bidirectional Balance Table (CSV/TSV) <-> patch.json Mapper.

Bridges game-designer balance spreadsheets (Excel/Sheets CSV or TSV exports)
directly into VeriDeck's strict `patch.json` format and applies auto-balanced
patches back onto spreadsheet tables without losing row order or extra columns.

Subcommands:
  diff        Compare baseline.csv vs patched.csv (+ optional rules CSV) -> patch.json
  apply       Apply patch.json onto baseline.csv -> patched.csv
  extract-dsl Extract a VeriDeck .card DSL ruleset (single-line & multi-line cards) into CSV
  --self-test Run end-to-end round-trip verification (multi-line + single-line cards)
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

DEFAULT_CCG_FIELDS = ("cost", "atk", "hp")


def _detect_delimiter(path: Path) -> str:
    return "\t" if path.suffix.lower() == ".tsv" else ","


def _parse_num(raw: str) -> Optional[Any]:
    s = raw.strip()
    if not s or s.lower() in ("na", "n/a", "null", "none", "-"):
        return None
    try:
        return int(s)
    except ValueError:
        pass
    fv = float(s)
    if abs(fv - round(fv)) < 1e-9:
        return int(round(fv))
    return fv


def _read_table(path: Path) -> Tuple[List[str], List[Dict[str, str]], str]:
    delim = _detect_delimiter(path)
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=delim)
        if not reader.fieldnames:
            raise ValueError(f"Empty CSV/TSV header in {path}")
        fieldnames = [fn.strip() for fn in reader.fieldnames]
        rows: List[Dict[str, str]] = []
        for raw_row in reader:
            row = {k.strip(): (v.strip() if v is not None else "") for k, v in raw_row.items() if k is not None}
            if any(row.values()):
                rows.append(row)
    return fieldnames, rows, delim


def _write_table(path: Path, fieldnames: Sequence[str], rows: Sequence[Dict[str, str]], delim: str = ",") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(fieldnames), delimiter=delim)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in fieldnames})


def diff_tables_to_patch(
    base_csv: Path,
    patched_csv: Path,
    *,
    key_col: str = "name",
    fields: Sequence[str] = DEFAULT_CCG_FIELDS,
    base_rules_csv: Optional[Path] = None,
    patched_rules_csv: Optional[Path] = None,
    strict_ccg: bool = True,
) -> Dict[str, Any]:
    """Diff baseline and patched balance CSV/TSV tables into a VeriDeck patch.json dict."""
    base_cols, base_rows, _ = _read_table(base_csv)
    pat_cols, pat_rows, _ = _read_table(patched_csv)

    if key_col not in base_cols or key_col not in pat_cols:
        raise ValueError(f"Key column '{key_col}' must exist in both baseline and patched tables")

    base_map: Dict[str, Dict[str, str]] = {}
    for r in base_rows:
        k = r[key_col]
        if k in base_map:
            raise ValueError(f"Duplicate key '{k}' in baseline table {base_csv}")
        base_map[k] = r

    pat_map: Dict[str, Dict[str, str]] = {}
    for r in pat_rows:
        k = r[key_col]
        if k in pat_map:
            raise ValueError(f"Duplicate key '{k}' in patched table {patched_csv}")
        pat_map[k] = r

    unknown_keys = sorted(set(pat_map.keys()) - set(base_map.keys()))
    if unknown_keys:
        raise ValueError(f"Patched table introduces unknown entities not in baseline: {unknown_keys[:5]}")

    active_fields = [f for f in fields if f in base_cols and f in pat_cols]
    if not active_fields:
        raise ValueError(f"None of requested fields {list(fields)} found in both tables")

    card_patches: List[Dict[str, Any]] = []
    for r in pat_rows:
        name = r[key_col]
        br = base_map[name]
        entry: Dict[str, Any] = {"name": name}
        is_spell = str(br.get("type", "")).strip().lower() == "spell"
        for col in active_fields:
            bv = _parse_num(br.get(col, ""))
            pv = _parse_num(r.get(col, ""))
            if bv is None and pv is None:
                continue
            if bv != pv:
                if pv is None:
                    raise ValueError(f"Entity '{name}' cleared numeric field '{col}' to empty")
                if strict_ccg and is_spell and col in ("atk", "hp"):
                    raise ValueError(f"Cannot patch '{col}' on spell card '{name}'")
                entry[col] = int(round(pv)) if strict_ccg else pv
        if len(entry) > 1:
            card_patches.append(entry)

    rules_patch: Dict[str, Any] = {}
    if base_rules_csv and patched_rules_csv:
        _, br_rows, _ = _read_table(base_rules_csv)
        _, pr_rows, _ = _read_table(patched_rules_csv)
        br_map = {r["param"]: _parse_num(r["value"]) for r in br_rows if "param" in r and "value" in r}
        pr_map = {r["param"]: _parse_num(r["value"]) for r in pr_rows if "param" in r and "value" in r}
        for k in sorted(pr_map.keys()):
            if k not in br_map:
                raise ValueError(f"Unknown rule parameter in patched rules CSV: '{k}'")
            if pr_map[k] != br_map[k]:
                if pr_map[k] is None:
                    raise ValueError(f"Rule parameter '{k}' cleared to empty")
                rules_patch[k] = int(round(pr_map[k])) if strict_ccg else pr_map[k]

    return {
        "cards": card_patches,
        "rules": rules_patch,
        "meta": {
            "generated_by": "table_patch_mapper.py",
            "baseline_table": base_csv.name,
            "patched_table": patched_csv.name,
            "changed_cards": len(card_patches),
            "changed_rules": len(rules_patch),
        },
    }


def apply_patch_to_table(
    base_csv: Path,
    patch_obj: Dict[str, Any],
    out_csv: Path,
    *,
    key_col: str = "name",
    base_rules_csv: Optional[Path] = None,
    out_rules_csv: Optional[Path] = None,
) -> Tuple[int, int]:
    """Apply a VeriDeck patch.json onto baseline CSV/TSV, preserving row order and extra columns."""
    cols, rows, delim = _read_table(base_csv)
    if key_col not in cols:
        raise ValueError(f"Key column '{key_col}' not found in {base_csv}")

    patch_by_name: Dict[str, Dict[str, Any]] = {}
    for cp in patch_obj.get("cards", []):
        nm = str(cp["name"])
        if nm in patch_by_name:
            raise ValueError(f"Duplicate card '{nm}' in patch JSON")
        patch_by_name[nm] = cp

    applied_cards = 0
    seen: set[str] = set()
    updated_rows: List[Dict[str, str]] = []
    for r in rows:
        nr = dict(r)
        nm = nr[key_col]
        if nm in patch_by_name:
            seen.add(nm)
            cp = patch_by_name[nm]
            for k, v in cp.items():
                if k == "name":
                    continue
                if k not in cols:
                    raise ValueError(f"Patch field '{k}' for '{nm}' does not exist in CSV columns {cols}")
                nr[k] = str(v)
            applied_cards += 1
        updated_rows.append(nr)

    missing = sorted(set(patch_by_name.keys()) - seen)
    if missing:
        raise ValueError(f"Patch references unknown entities not in {base_csv}: {missing[:5]}")

    _write_table(out_csv, cols, updated_rows, delim=_detect_delimiter(out_csv) if out_csv.suffix else delim)

    applied_rules = 0
    rules_patch = patch_obj.get("rules") or {}
    if base_rules_csv and out_rules_csv:
        rcols, rrows, rdelim = _read_table(base_rules_csv)
        new_rrows: List[Dict[str, str]] = []
        seen_r: set[str] = set()
        for rr in rrows:
            nrr = dict(rr)
            p = nrr.get("param", "")
            if p in rules_patch:
                nrr["value"] = str(rules_patch[p])
                seen_r.add(p)
                applied_rules += 1
            new_rrows.append(nrr)
        missing_r = sorted(set(rules_patch.keys()) - seen_r)
        if missing_r:
            raise ValueError(f"Patch references unknown rules not in {base_rules_csv}: {missing_r}")
        _write_table(out_rules_csv, rcols, new_rrows, delim=rdelim)

    return applied_cards, applied_rules


def _strip_nested_braces(text: str) -> str:
    """Return only depth-0 characters (strips `{ ... }` trigger blocks inside a single-line card)."""
    out: List[str] = []
    depth = 0
    for ch in text:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def extract_dsl_to_tables(
    dsl_path: Path,
    out_cards_csv: Path,
    out_rules_csv: Optional[Path] = None,
) -> Tuple[int, int]:
    """Extract card stats and global `game { ... }` numeric rules from a VeriDeck `.card` DSL file.

    Supports both multi-line and single-line `card "Name" { type: minion, cost: 1, atk: 2, hp: 2 }` blocks.
    """
    text = dsl_path.read_text(encoding="utf-8")
    cards: List[Dict[str, str]] = []
    rules: List[Dict[str, str]] = []

    game_open_re = re.compile(r"^\s*game\s*\{(.*)$")
    rule_kv_re = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*(-?\d+)")
    card_re = re.compile(r'^\s*card\s+"([^"]+)"\s*\{(.*)$')
    inline_kv_re = re.compile(r"\b(type|cost|atk|hp|faction)\s*:\s*([a-zA-Z0-9_+-]+)")

    in_game = False
    game_depth = 0
    cur_card: Optional[Dict[str, str]] = None
    card_depth = 0

    def finalize_card(c: Dict[str, str]) -> None:
        if c["type"] == "spell":
            c["atk"] = ""
            c["hp"] = ""
        cards.append(c)

    for raw_line in text.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        if in_game:
            if game_depth == 1:
                clean = _strip_nested_braces(line.split("}", 1)[0])
                for rm in rule_kv_re.finditer(clean):
                    rules.append({"param": rm.group(1), "value": rm.group(2)})
            game_depth += line.count("{") - line.count("}")
            if game_depth <= 0:
                in_game = False
                game_depth = 0
            continue

        if cur_card is None:
            gm = game_open_re.match(line)
            if gm:
                in_game = True
                game_depth = line.count("{") - line.count("}")
                rest = gm.group(1)
                if rest.strip():
                    clean = _strip_nested_braces(rest.rsplit("}", 1)[0] if game_depth <= 0 else rest)
                    for rm in rule_kv_re.finditer(clean):
                        rules.append({"param": rm.group(1), "value": rm.group(2)})
                if game_depth <= 0:
                    in_game = False
                    game_depth = 0
                continue
            cm = card_re.match(line)
            if cm:
                cur_card = {"name": cm.group(1), "type": "minion", "faction": "neutral", "cost": "0", "atk": "", "hp": ""}
                card_depth = line.count("{") - line.count("}")
                rest = cm.group(2)
                if rest.strip():
                    body_segment = rest.rsplit("}", 1)[0] if card_depth <= 0 else rest
                    for km in inline_kv_re.finditer(_strip_nested_braces(body_segment)):
                        cur_card[km.group(1)] = km.group(2)
                if card_depth <= 0:
                    finalize_card(cur_card)
                    cur_card = None
                    card_depth = 0
                continue
        else:
            if card_depth == 1:
                body_segment = line.split("}", 1)[0] if (card_depth + line.count("{") - line.count("}") <= 0) else line
                for km in inline_kv_re.finditer(_strip_nested_braces(body_segment)):
                    cur_card[km.group(1)] = km.group(2)
            card_depth += line.count("{") - line.count("}")
            if card_depth <= 0:
                finalize_card(cur_card)
                cur_card = None
                card_depth = 0

    _write_table(out_cards_csv, ["name", "type", "faction", "cost", "atk", "hp"], cards)
    if out_rules_csv is not None:
        _write_table(out_rules_csv, ["param", "value"], rules)
    return len(cards), len(rules)


def run_self_test(repo_root: Path) -> None:
    sample_dsl = repo_root / "rules" / "core_duel.card"
    if not sample_dsl.exists():
        raise FileNotFoundError(f"Expected sample DSL not found: {sample_dsl}")

    with tempfile.TemporaryDirectory(prefix="verideck_mapper_test_") as tmp_s:
        tmp = Path(tmp_s)
        base_cards = tmp / "base_cards.csv"
        base_rules = tmp / "base_rules.csv"
        n_cards, n_rules = extract_dsl_to_tables(sample_dsl, base_cards, base_rules)
        assert n_cards >= 10, f"Expected >= 10 cards extracted, got {n_cards}"
        assert n_rules >= 5, f"Expected >= 5 rules extracted, got {n_rules}"

        # Verify single-line card DSL parsing as well
        single_line_dsl = tmp / "single_line.card"
        single_line_dsl.write_text(
            'game { hero_hp: 20, max_mana: 10 }\n'
            'card "OneLine Imp" { type: minion, cost: 1, atk: 3, hp: 2, on_play: { damage(self_hero, 2) } }\n'
            'card "OneLine Bolt" { type: spell, cost: 2, on_play: { damage(enemy_hero, 3) } }\n',
            encoding="utf-8",
        )
        sl_cards_csv = tmp / "sl_cards.csv"
        sl_rules_csv = tmp / "sl_rules.csv"
        sl_c, sl_r = extract_dsl_to_tables(single_line_dsl, sl_cards_csv, sl_rules_csv)
        assert sl_c == 2 and sl_r == 2, f"Single-line DSL parse failed: cards={sl_c}, rules={sl_r}"
        _, sl_rows, _ = _read_table(sl_cards_csv)
        assert sl_rows[0]["name"] == "OneLine Imp" and sl_rows[0]["atk"] == "3" and sl_rows[0]["hp"] == "2"
        assert sl_rows[1]["name"] == "OneLine Bolt" and sl_rows[1]["type"] == "spell" and sl_rows[1]["cost"] == "2"

        cols, rows, delim = _read_table(base_cards)
        edited_name = ""
        for r in rows:
            if r["type"] == "minion":
                edited_name = r["name"]
                r["cost"] = str(int(r["cost"]) + 1)
                r["hp"] = str(int(r["hp"]) + 1)
                break
        assert edited_name, "No minion found in core_duel.card"
        pat_cards = tmp / "pat_cards.csv"
        _write_table(pat_cards, cols, rows, delim=delim)

        rcols, rrows, rdelim = _read_table(base_rules)
        edited_rule = rrows[0]["param"]
        rrows[0]["value"] = str(int(rrows[0]["value"]) + 2)
        pat_rules = tmp / "pat_rules.csv"
        _write_table(pat_rules, rcols, rrows, delim=rdelim)

        patch_obj = diff_tables_to_patch(
            base_cards, pat_cards, base_rules_csv=base_rules, patched_rules_csv=pat_rules, strict_ccg=True
        )
        assert len(patch_obj["cards"]) == 1 and patch_obj["cards"][0]["name"] == edited_name
        assert len(patch_obj["rules"]) == 1 and edited_rule in patch_obj["rules"]

        rt_cards = tmp / "rt_cards.csv"
        rt_rules = tmp / "rt_rules.csv"
        ac, ar = apply_patch_to_table(
            base_cards, patch_obj, rt_cards, base_rules_csv=base_rules, out_rules_csv=rt_rules
        )
        assert ac == 1 and ar == 1

        zero_diff = diff_tables_to_patch(
            rt_cards, pat_cards, base_rules_csv=rt_rules, patched_rules_csv=pat_rules, strict_ccg=True
        )
        assert len(zero_diff["cards"]) == 0 and len(zero_diff["rules"]) == 0

    print(
        f"[PASS] table_patch_mapper self-test OK "
        f"(extracted {n_cards} cards / {n_rules} rules + single-line DSL verified, "
        f"round-trip diff/apply idempotent on '{edited_name}' + '{edited_rule}')"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="VeriDeck Bidirectional Balance Table (CSV/TSV) <-> patch.json Mapper")
    parser.add_argument("--self-test", action="store_true", help="Run built-in round-trip self-test")
    sub = parser.add_subparsers(dest="cmd")

    p_diff = sub.add_parser("diff", help="Diff baseline.csv vs patched.csv -> patch.json")
    p_diff.add_argument("--base", required=True, help="Baseline cards/units CSV or TSV")
    p_diff.add_argument("--patched", required=True, help="Patched cards/units CSV or TSV")
    p_diff.add_argument("--out", required=True, help="Output patch.json path")
    p_diff.add_argument("--key", default="name", help="Primary entity key column (default: name)")
    p_diff.add_argument("--fields", default="cost,atk,hp", help="Comma-separated numeric fields to diff")
    p_diff.add_argument("--base-rules", default="", help="Optional baseline rules CSV (param,value)")
    p_diff.add_argument("--patched-rules", default="", help="Optional patched rules CSV (param,value)")
    p_diff.add_argument("--non-ccg", action="store_true", help="Allow floats and arbitrary fields (for external simulators)")

    p_apply = sub.add_parser("apply", help="Apply patch.json onto baseline.csv -> patched.csv")
    p_apply.add_argument("--base", required=True, help="Baseline CSV/TSV")
    p_apply.add_argument("--patch", required=True, help="Input patch.json")
    p_apply.add_argument("--out", required=True, help="Output patched CSV/TSV")
    p_apply.add_argument("--key", default="name", help="Primary entity key column (default: name)")
    p_apply.add_argument("--base-rules", default="", help="Optional baseline rules CSV")
    p_apply.add_argument("--out-rules", default="", help="Optional output patched rules CSV")

    p_ext = sub.add_parser("extract-dsl", help="Extract .card DSL into cards.csv and optional rules.csv")
    p_ext.add_argument("--rules-dsl", required=True, help="Input .card DSL file")
    p_ext.add_argument("--out-cards", required=True, help="Output cards CSV")
    p_ext.add_argument("--out-rules", default="", help="Optional output rules CSV")

    args = parser.parse_args()
    if args.self_test:
        repo_root = Path(__file__).resolve().parent.parent
        run_self_test(repo_root)
        return

    if args.cmd == "diff":
        fields = [f.strip() for f in args.fields.split(",") if f.strip()]
        patch_obj = diff_tables_to_patch(
            Path(args.base),
            Path(args.patched),
            key_col=args.key,
            fields=fields,
            base_rules_csv=Path(args.base_rules) if args.base_rules else None,
            patched_rules_csv=Path(args.patched_rules) if args.patched_rules else None,
            strict_ccg=not args.non_ccg,
        )
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(patch_obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(
            f"[TableMapper] Wrote {out_path} "
            f"(cards={len(patch_obj['cards'])}, rules={len(patch_obj['rules'])})"
        )
    elif args.cmd == "apply":
        patch_obj = json.loads(Path(args.patch).read_text(encoding="utf-8"))
        ac, ar = apply_patch_to_table(
            Path(args.base),
            patch_obj,
            Path(args.out),
            key_col=args.key,
            base_rules_csv=Path(args.base_rules) if args.base_rules else None,
            out_rules_csv=Path(args.out_rules) if args.out_rules else None,
        )
        print(f"[TableMapper] Applied patch to {args.out} (updated cards={ac}, rules={ar})")
    elif args.cmd == "extract-dsl":
        nc, nr = extract_dsl_to_tables(
            Path(args.rules_dsl),
            Path(args.out_cards),
            Path(args.out_rules) if args.out_rules else None,
        )
        print(f"[TableMapper] Extracted {nc} cards and {nr} rules from {args.rules_dsl}")
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
