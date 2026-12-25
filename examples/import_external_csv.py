#!/usr/bin/env python3
"""
VeriDeck v2.4.1 外部对局 CSV/JSONL -> verideck.telemetry.v1 转换适配器

支持将第三方双人对战平台（如 Legends of Code and Magic / 天梯导出日志）的
CSV 或 JSONL 对局记录无损转换为 VeriDeck 标准遥测格式，并直接对接 analyze_report.py。
注：仓库内置的 examples/locm_archetype_matches.csv 为 LoCM 风格外部基准样例数据集，
用于端到端回归与报告演示，非官方比赛原始日志。

CSV 必需列：p0_entity, p1_entity, winner (0=先手胜, 1=后手胜, -1=平局)
可选列：duration, p0_role, p1_role, match_id
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


def load_rows(input_path: Path) -> list[dict]:
    if input_path.suffix.lower() == ".jsonl":
        rows = []
        for line in input_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
        return rows
    with input_path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def convert_to_telemetry(rows: list[dict], game_name: str, genre: str, duration_unit: str, skill_expr: float) -> dict:
    entities_map: dict[str, dict] = {}
    matches: list[dict] = []

    for idx, r in enumerate(rows):
        e0 = str(r["p0_entity"]).strip()
        e1 = str(r["p1_entity"]).strip()
        if e0 not in entities_map:
            entities_map[e0] = {"id": e0, "name": e0, "role": str(r.get("p0_role", "archetype")).strip() or "archetype"}
        if e1 not in entities_map:
            entities_map[e1] = {"id": e1, "name": e1, "role": str(r.get("p1_role", "archetype")).strip() or "archetype"}
        matches.append({
            "match_id": r.get("match_id", idx),
            "p0_entity": e0,
            "p1_entity": e1,
            "winner": int(r["winner"]),
            "duration": float(r.get("duration", 0.0)),
        })

    return {
        "protocol_version": "verideck.telemetry.v1",
        "game_meta": {
            "name": game_name,
            "genre": genre,
            "players_per_match": 2,
            "duration_unit": duration_unit,
            "skill_expression": skill_expr,
        },
        "entities": list(entities_map.values()),
        "matches": matches,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="将外部 CSV/JSONL 对局日志转换为 verideck.telemetry.v1")
    parser.add_argument("input_file", help="输入 CSV 或 JSONL 文件路径")
    parser.add_argument("--out", default="external_telemetry.json", help="输出 telemetry JSON 路径")
    parser.add_argument("--game-name", default="Legends of Code and Magic (External)", help="游戏名称")
    parser.add_argument("--genre", default="ccg_draft", help="游戏品类标识")
    parser.add_argument("--duration-unit", default="turns", help="对局时长单位")
    parser.add_argument("--skill-expression", type=float, default=0.88, help="外部强/弱 AI 技巧深度参考值")
    args = parser.parse_args()

    rows = load_rows(Path(args.input_file))
    payload = convert_to_telemetry(rows, args.game_name, args.genre, args.duration_unit, args.skill_expression)
    out_path = Path(args.out)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[External Adapter] Converted {len(payload['matches'])} matches across {len(payload['entities'])} entities -> {out_path.resolve()}")


if __name__ == "__main__":
    main()
