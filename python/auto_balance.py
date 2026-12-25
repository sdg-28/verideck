#!/usr/bin/env python3
"""
VeriDeck v3.4.0 多目标 Pareto 自动数值平衡器 (Multi-Objective Pareto Auto-Balancer)

采用严格防过拟合的三阶段闭环，并显式输出 (Balance Loss × Edit Cost) 非支配 Pareto 前沿：
  Step 1 (Train Seed): 诊断基线最失衡 Top-K 单卡 + 先手偏差全局规则候选（传入 --seed）。
  Step 2 (Train Seed + Baseline Cache): 坐标邻域搜索（单卡 + 全局规则 + 2/3 项贪心联合组合），
                        复用 --baseline-cache 提速 ~2x，计算透明 L1 改动成本 (edit_cost)，
                        提取 Train Pareto 非支配前沿并挑选覆盖最小改动到最低失衡的代表解。
  Step 3 (Hold-out + Independent Final Confirm): 在独立 --holdout-seed + --psro-rounds 2
                        （同样启用基线缓存）复验 Pareto 前沿代表解，选出满足 CI 门禁与
                        --max-edit-cost 约束的冠军，再过独立最终种子 --final-seed 彻底消除
                        多选一向下偏置，输出 recommended_patch.json、可选 Pareto 前沿 JSON 与 HTML 报告。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def run_cli(cli_bin: Path, args: list[str], allow_gate_fail: bool = False) -> subprocess.CompletedProcess:
    cmd = [str(cli_bin)] + args
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode not in (0, 2) or (proc.returncode == 2 and not allow_gate_fail):
        raise RuntimeError(f"CLI failed (rc={proc.returncode}): {' '.join(cmd)}\n{proc.stderr}\n{proc.stdout}")
    return proc


def compute_baseline_p0_wr(base_data: dict) -> float:
    matches = base_data.get("matches", [])
    if not matches:
        return 0.5
    pts = 0.0
    for m in matches:
        w = m.get("winner", -1)
        if w == 0:
            pts += 1.0
        elif w == -1:
            pts += 0.5
    return pts / len(matches)


def build_candidate_moves(base_data: dict, top_k: int) -> list[dict]:
    """根据基线单卡消融 ΔWR 与先手偏差，生成有界整数邻域候选（单卡 + 全局规则）。"""
    cards = base_data.get("cards", [])
    ranked = sorted(cards, key=lambda c: abs(float(c.get("ablation_delta", 0.0))), reverse=True)
    cands: list[dict] = []
    for card in ranked[:top_k]:
        name = card["name"]
        ctype = card["type"]
        cost = int(card["cost"])
        atk = int(card["atk"])
        hp = int(card["hp"])
        delta = float(card.get("ablation_delta", 0.0))

        if delta > 0.04:
            if cost < 10:
                cands.append({"key": f"card:{name}", "label": f"{name} cost {cost}->{cost+1}", "cards": [{"name": name, "cost": cost + 1}], "rules": {}})
            if ctype == "minion":
                if atk > 1:
                    cands.append({"key": f"card:{name}", "label": f"{name} atk {atk}->{atk-1}", "cards": [{"name": name, "atk": atk - 1}], "rules": {}})
                if hp > 1:
                    cands.append({"key": f"card:{name}", "label": f"{name} hp {hp}->{hp-1}", "cards": [{"name": name, "hp": hp - 1}], "rules": {}})
        elif delta < -0.04:
            if cost > 1:
                cands.append({"key": f"card:{name}", "label": f"{name} cost {cost}->{cost-1}", "cards": [{"name": name, "cost": cost - 1}], "rules": {}})
            if ctype == "minion":
                cands.append({"key": f"card:{name}", "label": f"{name} atk {atk}->{atk+1}", "cards": [{"name": name, "atk": atk + 1}], "rules": {}})
                cands.append({"key": f"card:{name}", "label": f"{name} hp {hp}->{hp+1}", "cards": [{"name": name, "hp": hp + 1}], "rules": {}})

    # 当基线先手胜率明显偏离 50% (|P0_WR - 0.5| > 0.05) 时，自动加入全局规则候选
    p0_wr = compute_baseline_p0_wr(base_data)
    if abs(p0_wr - 0.5) > 0.05:
        ex_draw = int(base_data.get("second_player_extra_draw", 1))
        ex_mana = int(base_data.get("second_player_bonus_mana", 0))
        hero_hp = int(base_data.get("hero_hp", 20))
        evo_pts = int(base_data.get("evolve_points", 0))
        evo_turn = int(base_data.get("evolve_unlock_turn", 4))
        if p0_wr > 0.55:
            if ex_draw < 3:
                cands.append({"key": "rule:second_player_extra_draw", "label": f"rule extra_draw {ex_draw}->{ex_draw+1}", "cards": [], "rules": {"second_player_extra_draw": ex_draw + 1}})
            if ex_mana < 2:
                cands.append({"key": "rule:second_player_bonus_mana", "label": f"rule bonus_mana {ex_mana}->{ex_mana+1}", "cards": [], "rules": {"second_player_bonus_mana": ex_mana + 1}})
            if hero_hp <= 40:
                cands.append({"key": "rule:hero_hp", "label": f"rule hero_hp {hero_hp}->{hero_hp+5}", "cards": [], "rules": {"hero_hp": hero_hp + 5}})
            if evo_pts > 0 and evo_turn > 2:
                cands.append({"key": "rule:evolve_unlock_turn", "label": f"rule evolve_turn {evo_turn}->{evo_turn-1}", "cards": [], "rules": {"evolve_unlock_turn": evo_turn - 1}})
        elif p0_wr < 0.45:
            if ex_draw > 0:
                cands.append({"key": "rule:second_player_extra_draw", "label": f"rule extra_draw {ex_draw}->{ex_draw-1}", "cards": [], "rules": {"second_player_extra_draw": ex_draw - 1}})
            if ex_mana > 0:
                cands.append({"key": "rule:second_player_bonus_mana", "label": f"rule bonus_mana {ex_mana}->{ex_mana-1}", "cards": [], "rules": {"second_player_bonus_mana": ex_mana - 1}})
    return cands


def merge_patches(patches: list[dict]) -> tuple[list[dict], dict[str, int]]:
    merged_cards: dict[str, dict] = {}
    merged_rules: dict[str, int] = {}
    for p in patches:
        for cp in p.get("cards", []):
            nm = cp["name"]
            if nm not in merged_cards:
                merged_cards[nm] = dict(cp)
            else:
                merged_cards[nm].update(cp)
        for rk, rv in p.get("rules", {}).items():
            merged_rules[rk] = rv
    return list(merged_cards.values()), merged_rules


def compute_edit_cost(cards_patch: list[dict], rules_patch: dict[str, int], base_data: dict) -> float:
    """计算策划可解释的补丁改动成本（单卡扰动 + 属性 L1 偏移 + 全局规则高权重扰动）。"""
    base_cards = {c["name"]: c for c in base_data.get("cards", [])}
    cost = 0.0
    for cp in cards_patch:
        base = base_cards.get(cp["name"], {})
        cost += 1.0  # 每张被修改卡牌的基础版本理解/公告成本
        if "cost" in cp and "cost" in base:
            cost += 0.50 * abs(int(cp["cost"]) - int(base["cost"]))
        if "atk" in cp and "atk" in base:
            cost += 0.25 * abs(int(cp["atk"]) - int(base["atk"]))
        if "hp" in cp and "hp" in base:
            cost += 0.25 * abs(int(cp["hp"]) - int(base["hp"]))
    for rk, rv in rules_patch.items():
        base_val = int(base_data.get(rk, rv))
        step_weight = 0.10 if rk == "hero_hp" else 0.25
        cost += 2.0 + step_weight * abs(int(rv) - base_val)
    return round(cost, 4)


def extract_pareto_front(candidates: list[dict], loss_getter) -> list[dict]:
    """提取 (loss, edit_cost) 双目标最小化的非支配 Pareto 前沿，按 edit_cost 升序排列。"""
    ordered = sorted(candidates, key=lambda c: (float(c["edit_cost"]), float(loss_getter(c))))
    front: list[dict] = []
    best_loss = float("inf")
    for c in ordered:
        loss = float(loss_getter(c))
        if loss < best_loss - 1e-9:
            front.append(c)
            best_loss = loss
    return front


def select_pareto_representatives(evaluated: list[dict], k: int, max_edit_cost: float = 0.0) -> list[dict]:
    """优先从 Train 门禁通过（且满足 max_edit_cost）的合规池中提取非支配前沿代表解，避免 FAIL 候选支配踢掉 PASS 候选。"""
    def _within_cost(item: dict) -> bool:
        return (max_edit_cost <= 0.0) or (float(item["edit_cost"]) <= max_edit_cost + 1e-9)

    tier1 = [e for e in evaluated if e["train_res"].get("gate_passed", False) and _within_cost(e)]
    tier2 = [e for e in evaluated if e["train_res"].get("gate_passed", False)]
    tier3 = [e for e in evaluated if _within_cost(e)]
    tiers = [tier1, tier2, tier3, evaluated]

    picked: list[dict] = []
    seen_labels: set[str] = set()

    def _pick_from_front(pool: list[dict]) -> None:
        if not pool or len(picked) >= k:
            return
        front = extract_pareto_front(pool, lambda e: e["train_res"]["patched_loss"])
        rem = k - len(picked)
        if len(front) <= rem:
            chosen = front
        else:
            idxs = sorted({0, len(front) - 1} | {int(round(i * (len(front) - 1) / max(1, rem - 1))) for i in range(rem)})
            chosen = [front[idx] for idx in idxs[:rem]]
        for item in chosen:
            if item["label"] not in seen_labels:
                picked.append(item)
                seen_labels.add(item["label"])
            if len(picked) >= k:
                return

    primary_pool = next((t for t in tiers if t), evaluated)
    _pick_from_front(primary_pool)

    for pool in tiers:
        if len(picked) >= k:
            break
        for item in sorted(pool, key=lambda e: (e["train_res"]["patched_loss"], e["edit_cost"])):
            if item["label"] not in seen_labels:
                picked.append(item)
                seen_labels.add(item["label"])
            if len(picked) >= k:
                break
    return picked


def write_patch_json(path: Path, cards: list[dict], rules: dict[str, int], meta: dict | None = None) -> None:
    payload: dict = {}
    if cards:
        payload["cards"] = cards
    if rules:
        payload["rules"] = rules
    if not payload:
        payload["cards"] = []
    if meta is not None:
        payload["meta"] = meta
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="VeriDeck v3.4.0 多目标 Pareto 自动数值平衡器（Loss × Edit Cost 前沿 + 独立 Hold-out 复验 + 交互式工作台）")
    parser.add_argument("--cli", required=True, help="verideck_cli 可执行文件路径")
    parser.add_argument("--rules", required=True, help="待调平的 .card 规则文件路径")
    parser.add_argument("--out-patch", default="recommended_patch.json", help="推荐补丁 JSON 输出路径")
    parser.add_argument("--out-html", default="patch_comparison.html", help="前后对比 HTML 报告输出路径")
    parser.add_argument("--out-pareto", default="", help="可选：导出完整 Pareto 前沿 JSON 路径")
    parser.add_argument("--out-workbench", default="", help="可选：一键生成单文件交互式平衡工作台 HTML 路径")
    parser.add_argument("--top-cards", type=int, default=3, help="参与邻域搜索的最失衡单卡数量")
    parser.add_argument("--pareto-verify-k", type=int, default=4, help="送入独立 Hold-out 复验的 Pareto 前沿代表解数量")
    parser.add_argument("--max-edit-cost", type=float, default=0.0, help="可选：推荐冠军的最大允许改动成本上限（0 表示不限制）")
    parser.add_argument("--games", type=int, default=60, help="每次评估对局数")
    parser.add_argument("--iterations", type=int, default=30, help="IS-MCTS 迭代次数")
    parser.add_argument("--threads", type=int, default=4, help="并发线程数")
    parser.add_argument("--train-seed", type=int, default=241001, help="Stage 1/2 搜索阶段固定 CRN 种子")
    parser.add_argument("--holdout-seed", type=int, default=249009, help="Stage 3a 独立 Hold-out 选优种子（必须与 train-seed 不同）")
    parser.add_argument("--final-seed", type=int, default=0, help="Stage 3b 最终单冠军无偏确认种子（0 表示自动取 holdout_seed+7919）")
    parser.add_argument("--min-improvement", type=float, default=0.02, help="Hold-out 最小 Loss 改善安全余量")
    args = parser.parse_args()

    if args.train_seed == args.holdout_seed:
        raise ValueError("--train-seed and --holdout-seed must be distinct to prevent overfitting")
    final_seed = args.final_seed if args.final_seed != 0 else (args.holdout_seed + 7919)
    if final_seed in (args.train_seed, args.holdout_seed):
        raise ValueError("--final-seed must be distinct from --train-seed and --holdout-seed")

    cli_bin = Path(args.cli).resolve()
    rules_path = Path(args.rules).resolve()
    analyze_script = Path(__file__).resolve().parent / "analyze_report.py"

    with tempfile.TemporaryDirectory(prefix="verideck_autobal_") as tmpdir:
        tmp = Path(tmpdir)
        base_json = tmp / "baseline.json"
        train_cache = tmp / "train_baseline_cache.json"
        holdout_cache = tmp / "holdout_baseline_cache.json"

        print(f"[Auto-Balance] Step 1/3: Baseline diagnosis on {rules_path.name} (train_seed={args.train_seed})...")
        run_cli(cli_bin, [
            "--rules", str(rules_path),
            "--games", str(args.games),
            "--iterations", str(args.iterations),
            "--threads", str(args.threads),
            "--seed", str(args.train_seed),
            "--out", str(base_json),
        ])
        base_data = json.loads(base_json.read_text(encoding="utf-8"))
        moves = build_candidate_moves(base_data, args.top_cards)
        if not moves:
            print("[Auto-Balance] No offending cards (|delta|>4%) or seat bias (|P0_WR-50%|>5%). Ruleset already well-balanced.")
            return

        print(f"[Auto-Balance] Step 2/3: Coordinate search across {len(moves)} candidates (train_seed={args.train_seed}, baseline-cache=ON)...")
        evaluated: list[dict] = []
        for idx, mv in enumerate(moves):
            pfile = tmp / f"cand_{idx}.json"
            ofile = tmp / f"cand_{idx}_out.json"
            write_patch_json(pfile, mv["cards"], mv["rules"])
            run_cli(cli_bin, [
                "--rules", str(rules_path),
                "--verify-patch", str(pfile),
                "--baseline-cache", str(train_cache),
                "--games", str(args.games),
                "--iterations", str(args.iterations),
                "--threads", str(args.threads),
                "--seed", str(args.train_seed),
                "--psro-rounds", "1",
                "--out", str(ofile),
            ], allow_gate_fail=True)
            res = json.loads(ofile.read_text(encoding="utf-8"))
            loss_delta = float(res["loss_delta"])
            ecost = compute_edit_cost(mv["cards"], mv["rules"], base_data)
            print(f"  [{idx+1:2d}/{len(moves)}] {mv['label']:34s} | EditCost={ecost:4.2f} | Loss {res['base_loss']:.4f} -> {res['patched_loss']:.4f} "
                  f"({loss_delta:+.4f}) | Gate={'PASS' if res['gate_passed'] else 'FAIL'}")
            evaluated.append({
                "key": mv["key"], "label": mv["label"], "cards": mv["cards"],
                "rules": mv["rules"], "edit_cost": ecost, "train_res": res,
            })

        # 贪心分层组合（2 项 + 3 项）：优先使用 Gate=PASS 改善单步构建不同改动成本档位的联合补丁，支撑多目标 Pareto 前沿
        improving = [e for e in evaluated if e["train_res"]["loss_delta"] < -0.005]
        improving.sort(key=lambda e: (0 if e["train_res"].get("gate_passed", False) else 1, e["train_res"]["loss_delta"]))
        picked_by_key: list[dict] = []
        seen_keys: set[str] = set()
        for e in improving:
            if e["key"] not in seen_keys:
                picked_by_key.append(e)
                seen_keys.add(e["key"])
            if len(picked_by_key) >= 3:
                break
        for combo_n in (2, 3):
            if len(picked_by_key) >= combo_n:
                sub = picked_by_key[:combo_n]
                combo_cards, combo_rules = merge_patches(sub)
                combo_label = " + ".join(e["label"] for e in sub)
                ecost = compute_edit_cost(combo_cards, combo_rules, base_data)
                pfile = tmp / f"cand_combo_{combo_n}.json"
                ofile = tmp / f"cand_combo_{combo_n}_out.json"
                write_patch_json(pfile, combo_cards, combo_rules)
                run_cli(cli_bin, [
                    "--rules", str(rules_path),
                    "--verify-patch", str(pfile),
                    "--baseline-cache", str(train_cache),
                    "--games", str(args.games),
                    "--iterations", str(args.iterations),
                    "--threads", str(args.threads),
                    "--seed", str(args.train_seed),
                    "--psro-rounds", "1",
                    "--out", str(ofile),
                ], allow_gate_fail=True)
                res = json.loads(ofile.read_text(encoding="utf-8"))
                print(f"  [COMBO-{combo_n}] {combo_label} | EditCost={ecost:4.2f} | Loss {res['base_loss']:.4f} -> {res['patched_loss']:.4f} ({res['loss_delta']:+.4f}) | Gate={'PASS' if res['gate_passed'] else 'FAIL'}")
                evaluated.append({
                    "key": f"combo_{combo_n}", "label": combo_label, "cards": combo_cards,
                    "rules": combo_rules, "edit_cost": ecost, "train_res": res,
                })

        pass_pool = [e for e in evaluated if e["train_res"].get("gate_passed", False)]
        pf_source = pass_pool if pass_pool else evaluated
        pf_tag = "Gate=PASS pool" if pass_pool else "all candidates (no Train PASS)"
        train_front = extract_pareto_front(pf_source, lambda e: e["train_res"]["patched_loss"])
        print(f"\n[Auto-Balance] Train Pareto Frontier ({pf_tag}, {len(train_front)} non-dominated):")
        for idx, pf in enumerate(train_front):
            tr = pf["train_res"]
            g_str = "PASS" if tr.get("gate_passed", False) else "FAIL"
            print(f"  [PF #{idx+1}] EditCost={pf['edit_cost']:4.2f} | Train Loss={tr['patched_loss']:.4f} ({tr['loss_delta']:+.4f}) | Gate={g_str} | {pf['label']}")

        verify_k = max(2, int(args.pareto_verify_k))
        shortlist = select_pareto_representatives(evaluated, verify_k, max_edit_cost=args.max_edit_cost)

        print(f"\n[Auto-Balance] Step 3a/3: Independent Hold-out + Red-Team PSRO verification on {len(shortlist)} Pareto representatives (holdout_seed={args.holdout_seed}, baseline-cache=ON)...")
        verified_pool: list[dict] = []
        best_verified = None
        for rank, cand in enumerate(shortlist):
            pfile = tmp / f"ho_{rank}.json"
            ofile = tmp / f"ho_{rank}_out.json"
            write_patch_json(pfile, cand["cards"], cand["rules"])
            run_cli(cli_bin, [
                "--rules", str(rules_path),
                "--verify-patch", str(pfile),
                "--baseline-cache", str(holdout_cache),
                "--games", str(args.games),
                "--iterations", str(args.iterations),
                "--threads", str(args.threads),
                "--seed", str(args.holdout_seed),
                "--psro-rounds", "2",
                "--out", str(ofile),
            ], allow_gate_fail=True)
            ho = json.loads(ofile.read_text(encoding="utf-8"))
            print(f"  [Hold-out #{rank+1}] EditCost={cand['edit_cost']:4.2f} | {cand['label']} | Loss {ho['base_loss']:.4f} -> {ho['patched_loss']:.4f} "
                  f"({ho['loss_delta']:+.4f}) | Exploit {ho['baseline']['exploitability']*100:.1f}%->{ho['patched']['exploitability']*100:.1f}% "
                  f"| Status={ho['patched']['red_team_status']} | Gate={'PASS' if ho['gate_passed'] else 'FAIL'}")
            entry = {"cand": cand, "ho": ho, "ofile": ofile, "edit_cost": cand["edit_cost"]}
            within_cost = (args.max_edit_cost <= 0.0) or (cand["edit_cost"] <= args.max_edit_cost + 1e-9)
            if ho["gate_passed"] and ho["loss_delta"] <= -args.min_improvement:
                verified_pool.append(entry)
                if within_cost:
                    if best_verified is None or ho["patched_loss"] < best_verified["ho"]["patched_loss"]:
                        best_verified = entry

        ho_pareto = extract_pareto_front(verified_pool, lambda e: e["ho"]["patched_loss"])
        pareto_summary = [
            {
                "label": e["cand"]["label"],
                "edit_cost": e["edit_cost"],
                "holdout_base_loss": round(float(e["ho"]["base_loss"]), 4),
                "holdout_patched_loss": round(float(e["ho"]["patched_loss"]), 4),
                "holdout_loss_delta": round(float(e["ho"]["loss_delta"]), 4),
                "holdout_exploitability": round(float(e["ho"]["patched"]["exploitability"]), 4),
                "cards": e["cand"]["cards"],
                "rules": e["cand"]["rules"],
            }
            for e in ho_pareto
        ]
        if args.out_pareto:
            pareto_path = Path(args.out_pareto)
            pareto_path.write_text(
                json.dumps({
                    "rules_file": str(rules_path.name),
                    "train_seed": args.train_seed,
                    "holdout_seed": args.holdout_seed,
                    "pareto_frontier": pareto_summary,
                }, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            print(f"\n[Auto-Balance] Verified Hold-out Pareto frontier ({len(pareto_summary)} points) written to {pareto_path.resolve()}")

        if best_verified is None:
            print(f"\n[Auto-Balance] No candidate passed CI Gate with Hold-out improvement <= -{args.min_improvement:.3f} (max_edit_cost={args.max_edit_cost}). No patch emitted.")
            sys.exit(1)

        # Step 3b (v3.1.0): 始终对唯一冠军执行全新无重叠种子的独立最终复测，确保输出元数据中的 final_seed 真实执行且结果无选择偏置
        print(f"\n[Auto-Balance] Step 3b/3: Unbiased Final Confirmation on champion '{best_verified['cand']['label']}' (EditCost={best_verified['edit_cost']:.2f}, final_seed={final_seed})...")
        pfile = tmp / "final_champ.json"
        final_ofile = tmp / "final_champ_out.json"
        write_patch_json(pfile, best_verified["cand"]["cards"], best_verified["cand"]["rules"])
        run_cli(cli_bin, [
            "--rules", str(rules_path),
            "--verify-patch", str(pfile),
            "--games", str(args.games),
            "--iterations", str(args.iterations),
            "--threads", str(args.threads),
            "--seed", str(final_seed),
            "--psro-rounds", "2",
            "--out", str(final_ofile),
        ], allow_gate_fail=True)
        final_res = json.loads(final_ofile.read_text(encoding="utf-8"))
        print(f"  [Final Confirm] Loss {final_res['base_loss']:.4f} -> {final_res['patched_loss']:.4f} "
              f"({final_res['loss_delta']:+.4f}) | Empirical Exploit {final_res['baseline']['exploitability']*100:.1f}%->{final_res['patched']['exploitability']*100:.1f}% "
              f"| Gate={'PASS' if final_res['gate_passed'] else 'FAIL'}")
        if not (final_res["gate_passed"] and final_res["loss_delta"] < 0.0):
            print("\n[Auto-Balance] Champion failed unbiased Final Confirmation. No patch emitted.")
            sys.exit(1)

        out_patch = Path(args.out_patch)
        meta = {
            "rules_file": str(rules_path.name),
            "train_seed": args.train_seed,
            "holdout_seed": args.holdout_seed,
            "final_seed": final_seed,
            "final_confirmation_executed": True,
            "edit_cost": best_verified["edit_cost"],
            "final_base_loss": round(final_res["base_loss"], 4),
            "final_patched_loss": round(final_res["patched_loss"], 4),
            "verified_pareto_frontier": pareto_summary,
        }
        write_patch_json(out_patch, best_verified["cand"]["cards"], best_verified["cand"]["rules"], meta=meta)
        print(f"\n[Auto-Balance] Recommended patch written to {out_patch.resolve()}")

        if analyze_script.exists():
            subprocess.run(
                [sys.executable, str(analyze_script), str(final_ofile), "--html", args.out_html,
                 "--title", f"Auto-Balance Final ({rules_path.name})"],
                check=True,
            )
        workbench_script = Path(__file__).resolve().parent / "workbench_generator.py"
        if args.out_workbench and workbench_script.exists():
            subprocess.run(
                [
                    sys.executable, str(workbench_script),
                    "--verify-json", str(final_ofile),
                    "--pareto-json", str(out_patch),
                    "--rules", str(rules_path),
                    "--title", f"Auto-Balance Workbench ({rules_path.name})",
                    "--out", args.out_workbench,
                ],
                check=True,
            )


if __name__ == "__main__":
    main()
