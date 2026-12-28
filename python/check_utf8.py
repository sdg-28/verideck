#!/usr/bin/env python3
"""
VeriDeck UTF-8 text integrity check (`verideck` release tooling).

Scans the repository's committed text surface (docs, source, schemas, configs,
templates) and fails if any file is not valid UTF-8 or contains the Unicode
replacement character U+FFFD (the typical signature of mis-decoded text /
mojibake).  JSON files are additionally parsed to guarantee syntactic validity.

Checks per file (extensions: .md .py .json .yml .yaml .cpp .hpp .h .mjs .js .toml
.ps1 .cs .go .rs .txt .card .csv .html, plus .gitignore):
  1. strict UTF-8 decode (no replacement, no locale fallback);
  2. zero U+FFFD (``\\ufffd``) characters in the decoded text;
  3. UTF-8 BOM (EF BB BF) is reported as an issue (files must be BOM-less UTF-8);
  4. ``.json`` files must parse with ``json.loads``.

Directories skipped: .git, build, dist, __pycache__, .pytest_cache, .venv,
node_modules, .egg-info, any ``cmake-build-*`` directory.

Usage:
  python python/check_utf8.py                 # scan repo root
  python python/check_utf8.py --root . --json # machine readable summary
  python python/check_utf8.py --self-test     # built-in negative-control test

Exit codes: 0 = clean, 1 = issues found (or self-test failure).
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

TEXT_EXTENSIONS = (
    ".md",
    ".py",
    ".json",
    ".yml",
    ".yaml",
    ".cpp",
    ".hpp",
    ".h",
    ".mjs",
    ".js",
    ".toml",
    ".ps1",
    ".cs",
    ".go",
    ".rs",
    ".txt",
    ".card",
    ".csv",
    ".html",
)
EXTRA_NAMES = {".gitignore"}
SKIP_DIR_NAMES = {
    ".git",
    "build",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "node_modules",
    "cmake-build-debug",
}
BOM = b"\xef\xbb\xbf"
U_FFFD = "\ufffd"


def _iter_text_files(root: Path) -> List[Path]:
    files: List[Path] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in SKIP_DIR_NAMES or part.startswith("cmake-build-") or part.endswith(".egg-info") for part in rel_parts[:-1]):
            continue
        if p.suffix.lower() not in TEXT_EXTENSIONS and p.name not in EXTRA_NAMES:
            continue
        files.append(p)
    return files


def check_file(path: Path) -> List[str]:
    """Return a list of human-readable issues for one file (empty = clean)."""
    issues: List[str] = []
    raw = path.read_bytes()
    if raw.startswith(BOM):
        issues.append("utf8-bom: file starts with UTF-8 BOM (EF BB BF)")
        raw = raw[len(BOM):]
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        issues.append(f"utf8-decode: {exc}")
        return issues
    count = text.count(U_FFFD)
    if count:
        issues.append(f"replacement-char: {count} occurrence(s) of U+FFFD")
    if path.suffix.lower() == ".json":
        try:
            json.loads(text)
        except Exception as exc:  # noqa: BLE001 - report any JSON syntax error
            issues.append(f"json-parse: {exc}")
    return issues


def scan(root: Path) -> Dict[str, object]:
    root = root.resolve()
    files = _iter_text_files(root)
    problems: List[Dict[str, object]] = []
    for f in files:
        issues = check_file(f)
        if issues:
            problems.append({"file": f.relative_to(root).as_posix(), "issues": issues})
    return {
        "root": str(root),
        "scanned": len(files),
        "json_checked": sum(1 for f in files if f.suffix.lower() == ".json"),
        "errors": len(problems),
        "problems": problems,
        "ok": len(problems) == 0,
    }


def _self_test() -> int:
    passed = 0
    total = 0

    def check(cond: bool, label: str) -> None:
        nonlocal passed, total
        total += 1
        if cond:
            passed += 1
            print(f"[PASS] {label}")
        else:
            print(f"[FAIL] {label}")

    with tempfile.TemporaryDirectory(prefix="verideck_utf8_") as td:
        root = Path(td)
        (root / "good.md").write_bytes("VeriDeck 中文 UTF-8 ✓\n".encode("utf-8"))
        (root / "good.json").write_text('{"ok": true, "name": "规则"}\n', encoding="utf-8")
        (root / "bad_decode.py").write_bytes(b"x = '\xff'\n")  # invalid UTF-8 byte
        (root / "bad_fffd.md").write_text("broken \ufffd text\n", encoding="utf-8")
        (root / "bad_bom.json").write_bytes(BOM + b'{"a": 1}\n')
        (root / "bad_json.json").write_text("{not json}\n", encoding="utf-8")
        sub = root / "build"
        sub.mkdir()
        (sub / "ignored.md").write_bytes(b"\xff\xfe")  # skipped dir must not count
        res = scan(root)
        flagged = {p["file"]: p["issues"] for p in res["problems"]}
        check(res["scanned"] == 6, f"scanned 6 text files (got {res['scanned']})")
        check("good.md" not in flagged and "good.json" not in flagged, "clean files accepted")
        check("bad_decode.py" in flagged and any("utf8-decode" in i for i in flagged["bad_decode.py"]), "invalid UTF-8 detected")
        check("bad_fffd.md" in flagged and any("replacement-char" in i for i in flagged["bad_fffd.md"]), "U+FFFD detected")
        check("bad_bom.json" in flagged and any("utf8-bom" in i for i in flagged["bad_bom.json"]), "BOM detected")
        check("bad_json.json" in flagged and any("json-parse" in i for i in flagged["bad_json.json"]), "invalid JSON detected")
        check(all("build/" not in k for k in flagged), "build/ directory skipped")

    print(f"[{'PASS' if passed == total else 'FAIL'}] utf8 self-test: {passed}/{total}")
    return 0 if passed == total else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="VeriDeck UTF-8 text integrity check")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent), help="Repository root (default: repo root)")
    ap.add_argument("--json", action="store_true", help="Print the scan result as JSON")
    ap.add_argument("--self-test", action="store_true", help="Run built-in negative-control self-test")
    args = ap.parse_args(argv)

    if args.self_test:
        return _self_test()

    res = scan(Path(args.root))
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        for p in res["problems"]:
            print(f"[FAIL] {p['file']}: {'; '.join(p['issues'])}")
        print(
            f"[utf8] scanned={res['scanned']} files (json={res['json_checked']}) "
            f"errors={res['errors']} -> {'PASS' if res['ok'] else 'FAIL'}"
        )
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())