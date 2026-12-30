#!/usr/bin/env python3
"""
VeriDeck v6.2.0 博弈论数值平衡全景体检报告生成器
轻工业仪器美学 (Braun / Teenage Engineering 风格)，零外部 CDN 离线单文件 HTML：
1. 单卡/实体多维体检表：IS-MCTS 消融 ΔWR / Benjamini-Hochberg FDR q-value / 95% Wilson CI
2. Home-Advantage Bradley-Terry (去先手偏差强度 pi 与全局先手乘子 gamma) + Empirical Bayes 稀疏矩阵收缩
3. 两阶段最大熵纳什均衡 + 单种群 alpha-Rank 平稳分布 + 香农多样性熵
4. 离线内嵌 SVG 可视化：帕累托散点、克制热力图、BT vs 裸胜率散点、对局时长分布直方图
"""

import argparse
import html as html_lib
import json
import math
from collections import Counter
from pathlib import Path

VERIDECK_VERSION = "6.2.0"


def wilson_interval(wins: float, total: int, z: float = 1.96) -> tuple[float, float]:
    if total == 0:
        return (0.0, 0.0)
    p = max(0.0, min(1.0, wins / total))
    denom = 1.0 + z * z / total
    center = (p + z * z / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * total)) / total)) / denom
    return (max(0.0, center - margin), min(1.0, center + margin))


def two_sided_z_pvalue(delta: float, se: float) -> float:
    if se <= 1e-12:
        return 0.0 if abs(delta) > 1e-12 else 1.0
    z = abs(delta) / se
    return max(0.0, min(1.0, math.erfc(z / math.sqrt(2.0))))


def benjamini_hochberg_fdr(p_values: list[float]) -> list[float]:
    m = len(p_values)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda idx: p_values[idx])
    q = [1.0] * m
    running_min = 1.0
    for rank_rev in range(m - 1, -1, -1):
        idx = order[rank_rev]
        rank = rank_rev + 1
        val = p_values[idx] * (m / rank)
        running_min = min(running_min, val)
        q[idx] = max(0.0, min(1.0, running_min))
    return q


def solve_home_advantage_bt_mm_py(
    heur_wr: list[float],
    p0_wins: list[list[float]],
    p0_games: list[list[int]],
    k0: float = 2.0,
    k_gamma: float = 2.0,
    iterations: int = 40,
) -> tuple[list[float], list[float], float]:
    n = len(heur_wr)
    if n == 0:
        return [], [], 1.0
    h = [min(0.95, max(0.05, float(x))) for x in heur_wr]
    pi = [x / (1.0 - x) for x in h]
    gamma = 1.0

    total_w = [0.0] * n
    total_p0_w = 0.0
    for i in range(n):
        for j in range(n):
            if i == j or p0_games[i][j] <= 0:
                continue
            wij = float(p0_wins[i][j])
            nij = float(p0_games[i][j])
            total_w[i] += wij
            total_w[j] += (nij - wij)
            total_p0_w += wij

    for _ in range(iterations):
        next_pi = [1.0] * n
        for i in range(n):
            num = total_w[i] + k0 * h[i]
            den = k0 / (pi[i] + 1.0)
            for j in range(n):
                if i == j:
                    continue
                if p0_games[i][j] > 0:
                    den += (gamma * float(p0_games[i][j])) / (gamma * pi[i] + pi[j])
                if p0_games[j][i] > 0:
                    den += float(p0_games[j][i]) / (gamma * pi[j] + pi[i])
            next_pi[i] = (num / den) if den > 1e-12 else 1.0
        pi = next_pi

        g_num = total_p0_w + 0.5 * k_gamma
        g_den = k_gamma / (gamma + 1.0)
        for i in range(n):
            for j in range(n):
                if i != j and p0_games[i][j] > 0:
                    g_den += (pi[i] * float(p0_games[i][j])) / (gamma * pi[i] + pi[j])
        gamma = min(10.0, max(0.1, g_num / g_den)) if g_den > 1e-12 else 1.0

    rating = [p / (p + 1.0) for p in pi]
    return pi, rating, gamma


def shrink_bt_ratings_james_stein_py(
    bt_pi: list[float],
    p0_games: list[list[float]],
    gamma: float,
    k0: float = 1.5,
) -> tuple[list[float], float]:
    """Parameter-free Morris/James-Stein Empirical Bayes shrinkage on BT log-strengths.

    Uses per-entity Fisher information I_i = sum_j n_ij p_ij(1-p_ij) + k0/4 to
    estimate sampling variance sigma_i^2 = 1/I_i and method-of-moments true skill
    variance tau^2 = max(0, Var(theta_hat) - mean(sigma_i^2)). Prevents small-sample
    BT logit blowup (e.g. N=7 games/player hot streaks) while leaving high-signal /
    large-sample ratings virtually untouched.
    """
    n = len(bt_pi)
    if n <= 1:
        return list(bt_pi), 1.0
    thetas = [math.log(max(1e-9, float(p))) for p in bt_pi]
    mean_t = sum(thetas) / n
    centered = [t - mean_t for t in thetas]
    g = max(1e-6, float(gamma))
    sig2: list[float] = []
    for i in range(n):
        info = max(1e-6, float(k0)) * 0.25
        for j in range(n):
            if i == j:
                continue
            nij = float(p0_games[i][j])
            if nij > 0.0:
                p = (g * bt_pi[i]) / max(1e-12, g * bt_pi[i] + bt_pi[j])
                info += nij * p * (1.0 - p)
            nji = float(p0_games[j][i])
            if nji > 0.0:
                p = (g * bt_pi[j]) / max(1e-12, g * bt_pi[j] + bt_pi[i])
                info += nji * p * (1.0 - p)
        sig2.append(1.0 / max(1e-6, info))
    sample_var = sum(t * t for t in centered) / max(1, n - 1)
    mean_sig2 = sum(sig2) / n
    tau2 = max(0.0, sample_var - mean_sig2)
    shrunk_pi: list[float] = []
    shrink_factors: list[float] = []
    for t, s2 in zip(centered, sig2):
        w = tau2 / (tau2 + s2) if (tau2 + s2) > 1e-12 else 0.0
        shrink_factors.append(w)
        shrunk_pi.append(math.exp(w * t))
    return shrunk_pi, sum(shrink_factors) / n


def shrink_payoff_matrix_eb_py(
    sym_wins: list[list[float]],
    sym_games: list[list[int]],
    bt_pi: list[float],
    kappa: float = 4.0,
) -> list[list[float]]:
    n = len(bt_pi)
    M = [[0.5] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i == j:
                M[i][j] = 0.5
                continue
            p_bt = bt_pi[i] / max(1e-12, bt_pi[i] + bt_pi[j])
            nij = float(sym_games[i][j])
            wij = float(sym_wins[i][j])
            M[i][j] = (wij + kappa * p_bt) / (nij + kappa)
    return M


def shrink_payoff_matrix_seat_balanced_eb_py(
    p0_wins: list[list[float]],
    p0_games: list[list[int]],
    bt_pi: list[float],
    gamma: float,
    kappa: float = 4.0,
) -> list[list[float]]:
    """Seat-balanced Empirical Bayes shrinkage toward neutral-seat BT prior.

    Eliminates residual P0/P1 seat skew inside observed cells via stratified
    two-way averaging (with harmonic effective sample size) or gamma-odds
    debiasing when only one seat direction was observed, while preserving
    exact skew-symmetry M[i][j] + M[j][i] = 1.
    """
    n = len(bt_pi)
    M = [[0.5] * n for _ in range(n)]
    g = max(1e-6, float(gamma))
    for i in range(n):
        for j in range(i + 1, n):
            p_bt = bt_pi[i] / max(1e-12, bt_pi[i] + bt_pi[j])
            n_ij = int(p0_games[i][j])
            n_ji = int(p0_games[j][i])
            if n_ij > 0 and n_ji > 0:
                r_p0 = float(p0_wins[i][j]) / n_ij
                r_p1 = 1.0 - (float(p0_wins[j][i]) / n_ji)
                p_hat = 0.5 * (r_p0 + r_p1)
                n_eff = (4.0 * n_ij * n_ji) / float(n_ij + n_ji)
            elif n_ij > 0:
                r = min(1.0 - 1e-6, max(1e-6, float(p0_wins[i][j]) / n_ij))
                odds_fair = (r / (1.0 - r)) / g
                p_hat = odds_fair / (1.0 + odds_fair)
                n_eff = float(n_ij)
            elif n_ji > 0:
                r = min(1.0 - 1e-6, max(1e-6, 1.0 - float(p0_wins[j][i]) / n_ji))
                odds_fair = (r / (1.0 - r)) * g
                p_hat = odds_fair / (1.0 + odds_fair)
                n_eff = float(n_ji)
            else:
                p_hat = p_bt
                n_eff = 0.0
            m_ij = (n_eff * p_hat + kappa * p_bt) / (n_eff + kappa)
            M[i][j] = m_ij
            M[j][i] = 1.0 - m_ij
    return M


def solve_alpha_rank_py(
    payoff_matrix: list[list[float]],
    alpha: float = 10.0,
    pop_m: int = 50,
    max_iters: int = 500,
) -> list[float]:
    n = len(payoff_matrix)
    if n == 0:
        return []
    if n == 1:
        return [1.0]
    C = [[0.0] * n for _ in range(n)]
    inv_n1 = 1.0 / (n - 1)
    inv_m = 1.0 / max(1, pop_m)
    for i in range(n):
        off_sum = 0.0
        for j in range(n):
            if i == j:
                continue
            diff = payoff_matrix[j][i] - payoff_matrix[i][j]
            x = alpha * diff
            rho = inv_m
            if abs(x) > 1e-8:
                if x > 0.0:
                    num = 1.0 - math.exp(-x)
                    den = 1.0 - math.exp(-pop_m * x)
                    rho = (num / den) if den > 1e-15 else num
                else:
                    y = -x
                    emy = math.exp(-pop_m * y)
                    num = math.exp(-(pop_m - 1) * y) - emy
                    den = 1.0 - emy
                    rho = (num / den) if den > 1e-15 else 0.0
            rho = min(1.0, max(1e-12, rho))
            C[i][j] = inv_n1 * rho
            off_sum += C[i][j]
        C[i][i] = max(0.0, 1.0 - off_sum)

    pi = [1.0 / n] * n
    for _ in range(max_iters):
        nxt = [0.0] * n
        for i in range(n):
            row = C[i]
            pi_i = pi[i]
            for j in range(n):
                nxt[j] += pi_i * row[j]
        s = sum(nxt)
        max_diff = 0.0
        if s > 1e-15:
            for i in range(n):
                nxt[i] /= s
                max_diff = max(max_diff, abs(nxt[i] - pi[i]))
        pi = nxt
        if max_diff < 1e-10:
            break
    return pi


def solve_zero_sum_nash(winrate_matrix):
    """两阶段最大熵零和博弈纳什均衡求解：
    Stage 1: HiGHS 线性规划求精确极小极大博弈值 v*
    Stage 2: SLSQP 在满足 M^T p >= v* - eps 的所有纳什解中最大化香农熵 H(p)，
             避免平衡/对称矩阵被单纯形法误判为 0.000 垄断。
    """
    import numpy as np
    from scipy.optimize import linprog, minimize

    M = np.array(winrate_matrix, dtype=float)
    n = M.shape[0]
    if n == 0:
        return [], 0.0, 0.0
    if n == 1:
        return [1.0], 0.0, 0.0

    # Stage 1: 求博弈值 v*
    c = np.zeros(n + 1)
    c[-1] = -1.0
    A_ub = np.hstack([-M.T, np.ones((n, 1))])
    b_ub = np.zeros(n)
    A_eq = np.ones((1, n + 1))
    A_eq[0, -1] = 0.0
    b_eq = np.array([1.0])
    bounds = [(0.0, 1.0)] * n + [(None, None)]
    res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if not res.success:
        probs = np.ones(n) / n
        entropy = math.log2(n)
        return probs.tolist(), entropy, 1.0

    v_star = float(res.x[-1])
    lp_probs = np.clip(res.x[:n], 0.0, 1.0)
    lp_probs = lp_probs / lp_probs.sum() if lp_probs.sum() > 0 else np.ones(n) / n

    # Stage 2: 最大熵纳什解
    def neg_entropy(p):
        p_safe = np.clip(p, 1e-12, 1.0)
        return float(np.sum(p_safe * np.log(p_safe)))

    def neg_entropy_grad(p):
        p_safe = np.clip(p, 1e-12, 1.0)
        return np.log(p_safe) + 1.0

    constraints = [
        {"type": "eq", "fun": lambda p: np.sum(p) - 1.0, "jac": lambda p: np.ones(n)},
        {"type": "ineq", "fun": lambda p: M.T @ p - (v_star - 1e-6), "jac": lambda p: M.T},
    ]
    x0 = np.ones(n) / n
    opt = minimize(
        neg_entropy,
        x0,
        method="SLSQP",
        jac=neg_entropy_grad,
        bounds=[(0.0, 1.0)] * n,
        constraints=constraints,
        options={"ftol": 1e-10, "maxiter": 300},
    )

    if opt.success and np.all(M.T @ opt.x >= v_star - 1e-4):
        probs = np.clip(opt.x, 0.0, 1.0)
        s = probs.sum()
        probs = probs / s if s > 0 else lp_probs
    else:
        probs = lp_probs

    entropy = max(0.0, -sum(float(p) * math.log2(float(p)) for p in probs if p > 1e-9))
    norm_entropy = min(1.0, max(0.0, entropy / math.log2(n))) if n > 1 else 0.0
    return probs.tolist(), entropy, norm_entropy


def analyze(data: dict) -> dict:
    cards = {c["id"]: c for c in data["cards"]}
    matches = data["matches"]
    total_matches = len(matches)

    p0_wins = sum(1 for m in matches if m["winner"] == 0)
    p1_wins = sum(1 for m in matches if m["winner"] == 1)
    draws = total_matches - p0_wins - p1_wins
    loops = sum(1 for m in matches if m.get("infinite_loop"))
    turns = [m["turns"] for m in matches]
    turn_hist = Counter(turns)
    fast_otk = sum(1 for t in turns if t <= 4)

    drawn_games, drawn_wins = Counter(), Counter()
    played_games, played_wins = Counter(), Counter()

    # 统一统计口径：平局 (winner == -1) 双方各计 0.5 胜
    for m in matches:
        winner = m["winner"]
        for p, d_key, p_key in ((0, "p0_drawn", "p0_played"), (1, "p1_drawn", "p1_played")):
            won = 1.0 if winner == p else (0.5 if winner == -1 else 0.0)
            for cid in set(m[d_key]):
                drawn_games[cid] += 1
                drawn_wins[cid] += won
            for cid in set(m[p_key]):
                played_games[cid] += 1
                played_wins[cid] += won

    abl_n = max(1, int(data.get("ablation_games_per_card", 80)))
    fallback_se = math.sqrt(0.25 / abl_n)

    card_stats = []
    for cid, meta in cards.items():
        dg, dw = drawn_games[cid], float(drawn_wins[cid])
        pg, pw = played_games[cid], float(played_wins[cid])
        d_wr = (dw / dg) if dg else 0.0
        p_wr = (pw / pg) if pg else 0.0
        ci_low, ci_high = wilson_interval(dw, dg)
        evo_inc = float(meta.get("evolution_inclusion", 0.0))
        ablation = float(meta.get("ablation_delta", 0.0))
        card_se = float(meta.get("ablation_se", fallback_se))
        eff_se = max(card_se, 0.025)
        sig_strong = max(0.08, 1.96 * eff_se)
        sig_watch = max(0.05, 1.28 * eff_se)

        tag = "BALANCED"
        if ablation >= sig_strong or (dg >= 40 and ci_low > 0.53 and ablation >= 0.05):
            tag = "OVERPOWERED"
        elif ablation <= -sig_strong or (dg >= 40 and ci_high < 0.47 and ablation <= -0.05):
            tag = "UNDERPOWERED"
        elif pg >= 20 and (p_wr - d_wr) >= 0.04 and abs(ablation) < sig_watch:
            tag = "FINISHER_BIAS"
        elif ablation >= sig_watch or evo_inc >= 0.85:
            tag = "WATCH_HIGH"
        elif ablation <= -sig_watch or evo_inc <= 0.15:
            tag = "WATCH_LOW"

        card_stats.append({
            "id": cid,
            "name": meta["name"],
            "type": meta["type"],
            "faction": meta.get("faction", "neutral"),
            "cost": meta["cost"],
            "atk": meta["atk"],
            "hp": meta["hp"],
            "drawn_games": dg,
            "drawn_wr": d_wr,
            "ci_low": ci_low,
            "ci_high": ci_high,
            "played_games": pg,
            "played_wr": p_wr,
            "evolution_inclusion": evo_inc,
            "ablation_delta": ablation,
            "ablation_se": card_se,
            "ablation_pairs": int(meta.get("ablation_pairs", 0)),
            "p_value": two_sided_z_pvalue(ablation, eff_se),
            "q_value": 1.0,
            "meta_ablation_status": meta.get("meta_ablation_status", "not_in_top_n"),
            "meta_ablation_delta": meta.get("meta_ablation_delta"),
            "meta_ablation_se": meta.get("meta_ablation_se"),
            "meta_ablation_copies": int(meta.get("meta_ablation_copies", 0)),
            "tag": tag,
        })

    if card_stats:
        q_vals = benjamini_hochberg_fdr([c["p_value"] for c in card_stats])
        for c, qv in zip(card_stats, q_vals):
            c["q_value"] = qv
            # BH-FDR 门控：未通过 q <= 0.10 的极端标签自动降级为 WATCH，防止多重检验假阳性
            if qv > 0.10:
                if c["tag"] == "OVERPOWERED":
                    c["tag"] = "WATCH_HIGH"
                elif c["tag"] == "UNDERPOWERED":
                    c["tag"] = "WATCH_LOW"

    card_stats.sort(key=lambda x: (x["ablation_delta"], x["drawn_wr"]), reverse=True)

    payoff = data.get("payoff_matrix", [])
    nash_probs, entropy, norm_entropy = solve_zero_sum_nash(payoff) if payoff else ([], 0.0, 0.0)
    alpha_rank = solve_alpha_rank_py(payoff) if payoff else []
    polarized_cells = 0
    total_off_diag = 0
    for i in range(len(payoff)):
        for j in range(len(payoff)):
            if i != j:
                total_off_diag += 1
                if abs(payoff[i][j] - 0.5) > 0.25:
                    polarized_cells += 1
    polarization_rate = (polarized_cells / total_off_diag) if total_off_diag else 0.0

    return {
        "total_matches": total_matches,
        "first_player_wr": ((p0_wins + 0.5 * draws) / total_matches) if total_matches else 0.0,
        "second_player_wr": ((p1_wins + 0.5 * draws) / total_matches) if total_matches else 0.0,
        "draw_rate": (draws / total_matches) if total_matches else 0.0,
        "avg_turns": (sum(turns) / total_matches) if total_matches else 0.0,
        "turn_hist": sorted(turn_hist.items()),
        "fast_otk_rate": (fast_otk / total_matches) if total_matches else 0.0,
        "infinite_loops": loops,
        "benchmark_steps_per_sec": data.get("benchmark_steps_per_sec", 0.0),
        "skill_expression": data.get("skill_expression_ismcts_vs_random", 0.0),
        "cards": card_stats,
        "top_decks": data.get("top_decks", []),
        "payoff_matrix": payoff,
        "nash_probs": nash_probs,
        "map_elites": data.get("map_elites"),
        "red_team_psro": data.get("red_team_psro"),
        "alpha_rank": alpha_rank,
        "norm_entropy": norm_entropy,
        "polarization_rate": polarization_rate,
        "cost_sweep": data.get("cost_sweep"),
        "fastest_replay": data.get("fastest_replay"),
        "turn_mode": data.get("turn_mode", "standard"),
        "discard_for_mana": data.get("discard_for_mana", 0),
        "max_discards_per_turn": data.get("max_discards_per_turn", 0),
        "max_factions": data.get("max_factions", 0),
        "max_spell_mana": data.get("max_spell_mana", 0),
        "evolve_points": data.get("evolve_points", 0),
        "has_hero_power": data.get("has_hero_power", False),
    }


def build_pareto_svg(cards: list[dict]) -> str:
    w, h = 540, 270
    pl, pr, pt, pb = 50, 24, 20, 38
    pw, ph = w - pl - pr, h - pt - pb

    min_cost = min((c["cost"] for c in cards), default=0)
    max_cost = max((c["cost"] for c in cards), default=6)
    x_min = min(0, min_cost) - 0.5
    x_max = max(max_cost, 1) + 0.5
    raw_max = max((abs(c["ablation_delta"]) for c in cards), default=0.25)
    step_pct = 10 if raw_max <= 0.35 else 20
    max_pct = max(30, int(math.ceil((raw_max * 100.0) / step_pct)) * step_pct)
    max_abs = max_pct / 100.0

    def sx(cost: float) -> float:
        return pl + ((cost - x_min) / max(1e-6, x_max - x_min)) * pw

    def sy(delta: float) -> float:
        return pt + ph * (0.5 - delta / (2.0 * max_abs))

    y_zero = sy(0.0)
    parts = [
        f'<svg viewBox="0 0 {w} {h}" class="chart-svg">',
        f'<rect x="{pl}" y="{pt}" width="{pw}" height="{ph}" fill="#FAF9F5" stroke="#D8D6CE"/>',
        f'<line x1="{pl}" y1="{y_zero:.1f}" x2="{pl+pw}" y2="{y_zero:.1f}" stroke="#181817" stroke-dasharray="4 3" stroke-width="1"/>',
    ]
    for c_tick in range(min(0, min_cost), max_cost + 1):
        x = sx(c_tick)
        parts.append(f'<line x1="{x:.1f}" y1="{pt}" x2="{x:.1f}" y2="{pt+ph}" stroke="#EAE8E0" stroke-width="1"/>')
        parts.append(f'<text x="{x:.1f}" y="{h-14}" text-anchor="middle" class="axis-lbl">{c_tick}M</text>')

    for pct in range(-max_pct, max_pct + 1, step_pct):
        val = pct / 100.0
        if abs(val) <= max_abs + 1e-9:
            y = sy(val)
            parts.append(f'<text x="{pl-8}" y="{y+3:.1f}" text-anchor="end" class="axis-lbl">{pct:+d}%</text>')

    tag_colors = {
        "OVERPOWERED": "#E54D2E",
        "UNDERPOWERED": "#1D4ED8",
        "WATCH_HIGH": "#D97706",
        "WATCH_LOW": "#6B7280",
        "FINISHER_BIAS": "#3F3F46",
        "BALANCED": "#2E6F40",
    }

    cost_totals = Counter(c["cost"] for c in cards)
    cost_seen = Counter()
    for c in cards:
        idx = cost_seen[c["cost"]]
        cost_seen[c["cost"]] += 1
        cnt = cost_totals[c["cost"]]
        spread = min(0.14, 0.7 / max(1, cnt))
        jitter = (idx - (cnt - 1) / 2.0) * spread
        x = sx(c["cost"] + jitter)
        y = sy(c["ablation_delta"])
        color = tag_colors.get(c["tag"], "#181817")
        r = 5.5 if c["tag"] in ("OVERPOWERED", "UNDERPOWERED") else 4.2
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{color}" stroke="#FAF9F5" stroke-width="1.2">'
            f'<title>{html_lib.escape(c["name"])} (Cost {c["cost"]}, Ablation {c["ablation_delta"]*100:+.1f}%)</title></circle>'
        )
        if c["tag"] in ("OVERPOWERED", "UNDERPOWERED") and abs(c["ablation_delta"]) >= 0.10:
            if x > pl + pw * 0.70:
                parts.append(
                    f'<text x="{x-7:.1f}" y="{y+3:.1f}" text-anchor="end" class="pt-lbl">{html_lib.escape(c["name"])}</text>'
                )
            else:
                parts.append(
                    f'<text x="{x+7:.1f}" y="{y+3:.1f}" text-anchor="start" class="pt-lbl">{html_lib.escape(c["name"])}</text>'
                )

    parts.append("</svg>")
    return "".join(parts)


def build_turn_hist_svg(turn_hist: list[tuple[int, int]]) -> str:
    w, h = 540, 270
    pl, pr, pt, pb = 42, 18, 20, 38
    pw, ph = w - pl - pr, h - pt - pb
    if not turn_hist:
        return ""
    counts = dict(turn_hist)
    min_t, max_t = turn_hist[0][0], turn_hist[-1][0]
    linear_bins = [(t, counts.get(t, 0)) for t in range(min_t, max_t + 1)]
    max_cnt = max(cnt for _, cnt in linear_bins)
    n = len(linear_bins)
    slot_w = pw / max(1, n)
    bar_w = max(2.0, slot_w * 0.78)
    label_step = max(1, math.ceil(n / 14))

    parts = [
        f'<svg viewBox="0 0 {w} {h}" class="chart-svg">',
        f'<rect x="{pl}" y="{pt}" width="{pw}" height="{ph}" fill="#FAF9F5" stroke="#D8D6CE"/>',
    ]
    for i, (turn, cnt) in enumerate(linear_bins):
        x = pl + i * slot_w + (slot_w - bar_w) * 0.5
        bh = (cnt / max(1, max_cnt)) * (ph - 12)
        y = pt + ph - bh
        fill = "#E54D2E" if turn <= 4 else "#181817"
        if cnt > 0:
            parts.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{fill}">'
                f'<title>Turn {turn}: {cnt} matches</title></rect>'
            )
        show_lbl = (i == n - 1) or (label_step == 1) or (i % label_step == 0 and (n - 1 - i) >= (label_step // 2 + 1))
        if show_lbl:
            parts.append(f'<text x="{x + bar_w/2:.1f}" y="{h-14}" text-anchor="middle" class="axis-lbl">T{turn}</text>')
    parts.append(f'<text x="{pl-6}" y="{pt+10}" text-anchor="end" class="axis-lbl">{max_cnt}</text>')
    parts.append(f'<text x="{pl-6}" y="{pt+ph}" text-anchor="end" class="axis-lbl">0</text>')
    parts.append("</svg>")
    return "".join(parts)


def render_html(summary: dict, output_path: Path, title_suffix: str = "") -> None:
    tag_styles = {
        "OVERPOWERED": "background:#E54D2E;color:#FFFFFF;",
        "UNDERPOWERED": "background:#1D4ED8;color:#FFFFFF;",
        "WATCH_HIGH": "background:#FEF3C7;color:#92400E;border:1px solid #F59E0B;",
        "WATCH_LOW": "background:#E7E5DE;color:#44403C;",
        "FINISHER_BIAS": "background:#181817;color:#F4F3EE;",
        "BALANCED": "background:#E6F4EA;color:#1E5631;border:1px solid #A7D7B8;",
    }

    card_rows = []
    for c in summary["cards"]:
        style = tag_styles.get(c["tag"], "")
        stat_str = f"{c['atk']}/{c['hp']}" if c["type"] == "minion" else "SPELL"
        abl = c["ablation_delta"] * 100.0
        abl_se_pct = c["ablation_se"] * 100.0
        abl_color = "#E54D2E" if abl >= 6 else ("#1D4ED8" if abl <= -6 else "#181817")
        if c["meta_ablation_status"] == "evaluated" and c["meta_ablation_delta"] is not None:
            m_d = float(c["meta_ablation_delta"]) * 100.0
            m_se = float(c["meta_ablation_se"] or 0.0) * 100.0
            m_col = "#E54D2E" if m_d >= 6 else ("#1D4ED8" if m_d <= -6 else "#181817")
            meta_cell = f"<span style='color:{m_col};font-weight:700;'>{m_d:+.1f}%</span> <span class='sub'>±{m_se:.1f}% ({c['meta_ablation_copies']}c)</span>"
        elif c["meta_ablation_status"] == "no_legal_substitute":
            meta_cell = "<span class='sub'>N/A (No Substitute)</span>"
        else:
            meta_cell = "<span class='sub'>N/A (Not in Top-N)</span>"
        qv = float(c.get("q_value", 1.0))
        q_style = "color:#E54D2E;font-weight:700;" if qv <= 0.05 else ("color:#D97706;" if qv <= 0.10 else "color:#5C5B56;")
        card_rows.append(
            f"<tr>"
            f"<td><strong>{html_lib.escape(c['name'])}</strong></td>"
            f"<td class='mono sub'>{html_lib.escape(c['faction'])}</td>"
            f"<td class='mono'>{c['cost']}</td>"
            f"<td class='mono'>{stat_str}</td>"
            f"<td class='mono' style='color:{abl_color};font-weight:700;'>{abl:+.1f}% <span class='sub'>±{abl_se_pct:.1f}%</span></td>"
            f"<td class='mono' style='{q_style}'>{qv:.3f}</td>"
            f"<td class='mono'>{meta_cell}</td>"
            f"<td class='mono'>{c['drawn_wr']*100:.1f}% <span class='sub'>[{c['ci_low']*100:.0f}%..{c['ci_high']*100:.0f}%]</span></td>"
            f"<td class='mono'>{c['played_wr']*100:.1f}%</td>"
            f"<td class='mono'>{c['evolution_inclusion']*100:.0f}%</td>"
            f"<td><span class='tag' style='{style}'>{c['tag']}</span></td>"
            f"</tr>"
        )

    matrix_html = ""
    payoff = summary["payoff_matrix"]
    if payoff:
        n = len(payoff)
        ar_list = summary.get("alpha_rank", [0.0] * n)
        header = "".join(f"<th class='mono' style='text-align:center;'>D{i+1}</th>" for i in range(n))
        m_rows = []
        for i in range(n):
            cells = []
            for j in range(n):
                v = payoff[i][j] * 100.0
                bg = "#E6F4EA" if v >= 58 else ("#FDE8E4" if v <= 42 else "#FAF9F5")
                cells.append(f"<td class='mono' style='background:{bg};text-align:center;'>{v:.0f}%</td>")
            nw = summary["nash_probs"][i] * 100.0
            aw = (ar_list[i] * 100.0) if i < len(ar_list) else 0.0
            m_rows.append(
                f"<tr><td class='mono'><strong>Deck {i+1}</strong></td>{''.join(cells)}"
                f"<td class='mono' style='font-weight:700;text-align:center;'>{nw:.1f}%</td>"
                f"<td class='mono' style='text-align:center;'>{aw:.1f}%</td></tr>"
            )
        matrix_html = f"""
        <section class="panel">
          <div class="sec-head">
            <h2>03 / 进化去重 Top-{n} 卡组克制矩阵：最大熵纳什均衡 &amp; α-Rank</h2>
            <div class="meta-bar mono">SHANNON ENTROPY {summary['norm_entropy']:.3f} / POLARIZATION {summary['polarization_rate']*100:.1f}%</div>
          </div>
          <table>
            <thead><tr><th>卡组</th>{header}<th style='text-align:center;'>纳什均衡</th><th style='text-align:center;'>α-Rank</th></tr></thead>
            <tbody>{''.join(m_rows)}</tbody>
          </table>
        </section>
        """

    map_elites_html = ""
    me = summary.get("map_elites")
    if me and me.get("cells") and me.get("axis0_labels") and me.get("axis1_labels"):
        r_labels = me["axis0_labels"]
        c_labels = me["axis1_labels"]
        grid_map = {(int(c["row"]), int(c["col"])): c for c in me["cells"]}
        me_head = "".join(f"<th class='mono' style='text-align:center;'>{html_lib.escape(str(cl))}</th>" for cl in c_labels)
        me_rows = []
        for r_idx, rl in enumerate(r_labels):
            tds = []
            for c_idx in range(len(c_labels)):
                cell = grid_map.get((r_idx, c_idx))
                if cell and cell.get("occupied"):
                    fit = float(cell.get("fitness", 0.5)) * 100.0
                    bg = "#E6F4EA" if fit >= 55 else ("#FEF3C7" if fit >= 48 else "#FDE8E4")
                    tds.append(
                        f"<td class='mono' style='background:{bg};text-align:center;'>"
                        f"<strong>{fit:.1f}%</strong><br/><span class='sub'>avg {float(cell.get('avg_cost', 0.0)):.1f}c</span></td>"
                    )
                else:
                    tds.append("<td class='mono sub' style='background:#F4F3EE;text-align:center;'>—</td>")
            me_rows.append(f"<tr><td class='mono'><strong>{html_lib.escape(str(rl))}</strong></td>{''.join(tds)}</tr>")
        map_elites_html = f"""
        <section class="panel">
          <div class="sec-head">
            <h2>04 / 自适应 2D MAP-Elites 构筑生态档案库</h2>
            <div class="meta-bar mono">AXES {html_lib.escape(str(me.get('axis0_name', '')))} × {html_lib.escape(str(me.get('axis1_name', '')))} / COVERAGE {float(me.get('coverage', 0.0))*100:.1f}% / QD {float(me.get('qd_score', 0.0)):.2f}</div>
          </div>
          <table>
            <thead><tr><th>{html_lib.escape(str(me.get('axis0_name', 'Axis 0')))}</th>{me_head}</tr></thead>
            <tbody>{''.join(me_rows)}</tbody>
          </table>
        </section>
        """

    red_team_html = ""
    rt = summary.get("red_team_psro")
    if rt and rt.get("rounds"):
        rt_status = str(rt.get("status", "ROBUST_META"))
        rt_badge_style = (
            "background:#E6F4EA;color:#1E5631;border:1px solid #A7D7B8;" if rt_status == "ROBUST_META"
            else ("background:#FEF3C7;color:#92400E;border:1px solid #F59E0B;" if rt_status in ("ABSORBED_BY_META", "EXPLOIT_FOUND_UNEXPANDED")
                  else "background:#E54D2E;color:#FFFFFF;")
        )
        id_to_name = {c["id"]: c["name"] for c in summary["cards"]}
        rt_rows = []
        for rr in rt["rounds"]:
            deck_counts: dict[str, int] = {}
            for cid in rr.get("br_deck", []):
                nm = id_to_name.get(cid, f"#{cid}")
                deck_counts[nm] = deck_counts.get(nm, 0) + 1
            top_cards = ", ".join(f"{k}×{v}" for k, v in list(deck_counts.items())[:4])
            exp_pct = float(rr.get("exploitability", 0.0)) * 100.0
            exp_col = "#E54D2E" if exp_pct >= 8.0 else ("#D97706" if exp_pct >= 3.0 else "#1E5631")
            act_lbl = "EXPANDED -> META" if rr.get("added_to_meta") else "CONVERGED / STOP"
            rt_rows.append(
                f"<tr>"
                f"<td class='mono'>R{rr.get('round', 0)}</td>"
                f"<td class='mono'>{rr.get('meta_size', 0)} <span class='sub'>(H={float(rr.get('meta_entropy', 0.0)):.2f})</span></td>"
                f"<td class='mono'>{float(rr.get('br_search_wr', 0.5))*100:.1f}%</td>"
                f"<td class='mono'><strong>{float(rr.get('br_holdout_wr', 0.5))*100:.1f}%</strong> <span class='sub'>[{float(rr.get('br_ci_low', 0.0))*100:.1f}%..{float(rr.get('br_ci_high', 1.0))*100:.1f}%]</span></td>"
                f"<td class='mono' style='color:{exp_col};font-weight:700;'>{exp_pct:+.1f}%</td>"
                f"<td class='mono'>{act_lbl}</td>"
                f"<td class='sub'>{html_lib.escape(top_cards)}</td>"
                f"</tr>"
            )
        red_team_html = f"""
        <section class="panel">
          <div class="sec-head">
            <h2>05 / Best-Response 红队反制与 PSRO 收敛审计 (Search / Hold-out 分离)</h2>
            <div class="meta-bar mono">SOLVER {html_lib.escape(str(rt.get('meta_solver', 'mwu_nash')).upper())} · <span class='tag' style='{rt_badge_style}'>{html_lib.escape(rt_status)}</span></div>
          </div>
          <table>
            <thead><tr><th>Round</th><th>Meta 规模 (熵)</th><th>Search 胜率</th><th>独立 Hold-out 胜率 [95% CI]</th><th>可利用度 Exploitability</th><th>PSRO 动作</th><th>红队核心单卡</th></tr></thead>
            <tbody>{''.join(rt_rows)}</tbody>
          </table>
        </section>
        """

    sweep_html = ""
    sweep = summary.get("cost_sweep")
    if sweep and sweep.get("points"):
        axis_lbl = str(sweep.get("axis", "cost")).upper()
        orig_val = sweep.get("original_value", sweep.get("original_cost", 0))
        best_pt = min(sweep["points"], key=lambda pt: abs(pt["ablation_delta"]))
        best_val = best_pt.get("value", best_pt.get("cost", 0))
        s_rows = []
        for pt in sweep["points"]:
            val = pt.get("value", pt.get("cost", 0))
            se_pct = float(pt.get("se", 0.0)) * 100.0
            orig = " [CURRENT]" if val == orig_val else ""
            rec = " [OPTIMAL]" if val == best_val else ""
            s_rows.append(
                f"<tr><td class='mono'>{axis_lbl} = {val}{orig}{rec}</td>"
                f"<td class='mono' style='font-weight:700;'>{pt['ablation_delta']*100:+.1f}% <span class='sub'>±{se_pct:.1f}%</span></td></tr>"
            )
        sweep_html = f"""
        <section class="panel">
          <div class="sec-head">
            <h2>06 / WHAT-IF 1D 参数灵敏度扫描 (CRN): {html_lib.escape(sweep['card_name'])}</h2>
            <div class="meta-bar mono">AXIS {axis_lbl} / ORIG {orig_val}</div>
          </div>
          <table>
            <thead><tr><th>测试档位</th><th>IS-MCTS 消融净胜率偏移 (ΔWR ± Paired SE)</th></tr></thead>
            <tbody>{''.join(s_rows)}</tbody>
          </table>
        </section>
        """

    replay_html = ""
    rep = summary.get("fastest_replay")
    if rep and rep.get("log"):
        lines = "\n".join(html_lib.escape(line) for line in rep["log"])
        winner_lbl = "DRAW" if rep["winner"] == -1 else f"P{rep['winner']}"
        replay_html = f"""
        <section class="panel">
          <div class="sec-head">
            <h2>07 / 最快斩杀对局反例回放</h2>
            <div class="meta-bar mono">TURNS {rep['turns']} / WINNER {winner_lbl} / SEED {rep['seed']}</div>
          </div>
          <pre class='replay mono'>{lines}</pre>
        </section>
        """

    pareto_svg = build_pareto_svg(summary["cards"])
    hist_svg = build_turn_hist_svg(summary["turn_hist"])

    sb = data.get("search_budget") or {}
    sb_html = ""
    if sb:
        sb_items = [f"{k}={v}" for k, v in sb.items() if k not in ("note", "exploitability_semantics")]
        sb_html = (
            f"<div class='meta' style='margin-top:6px;'><strong>Search Budget:</strong> "
            f"<code>{html_lib.escape(' | '.join(sb_items))}</code> — "
            f"<em>{html_lib.escape(str(sb.get('note', 'Empirical exploitability is a finite-budget BR lower bound.')))}</em></div>"
        )
    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>VeriDeck 数值平衡仪器报告 {html_lib.escape(title_suffix)}</title>
<style>
  :root {{
    --bg: #F4F3EE;
    --panel: #FAF9F5;
    --ink: #181817;
    --muted: #5C5B56;
    --line: #D8D6CE;
    --accent: #E54D2E;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: "Space Grotesk", "MiSans", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--ink);
    margin: 0;
    padding: 28px 20px 56px;
  }}
  .mono {{ font-family: "JetBrains Mono", "Cascadia Mono", Consolas, monospace; }}
  .container {{ max-width: 1140px; margin: 0 auto; }}
  header {{
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    border-bottom: 2px solid var(--ink);
    padding-bottom: 14px;
    margin-bottom: 22px;
    gap: 16px;
    flex-wrap: wrap;
  }}
  h1 {{ margin: 0; font-size: 26px; letter-spacing: -0.02em; }}
  .eyebrow {{ font-size: 11px; letter-spacing: 0.12em; color: var(--muted); margin-bottom: 4px; }}
  .meta-bar {{ font-size: 12px; color: var(--muted); }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 12px;
    margin-bottom: 22px;
  }}
  .kpi {{
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 6px;
    padding: 14px 16px;
  }}
  .kpi .label {{ font-size: 11px; color: var(--muted); letter-spacing: 0.06em; }}
  .kpi .val {{ font-size: 24px; font-weight: 700; margin-top: 6px; }}
  .panel {{
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 6px;
    padding: 18px 20px;
    margin-bottom: 20px;
  }}
  .sec-head {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    margin-bottom: 14px;
    gap: 12px;
    flex-wrap: wrap;
  }}
  h2 {{ margin: 0; font-size: 15px; letter-spacing: 0.03em; }}
  .charts-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
  }}
  .chart-box h3 {{ margin: 0 0 8px; font-size: 12px; color: var(--muted); }}
  .chart-svg {{ width: 100%; height: auto; display: block; }}
  .axis-lbl {{ font-size: 10px; fill: #5C5B56; font-family: "JetBrains Mono", monospace; }}
  .pt-lbl {{ font-size: 9.5px; fill: #181817; font-family: "JetBrains Mono", monospace; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ padding: 9px 10px; text-align: left; border-bottom: 1px solid var(--line); font-size: 13px; }}
  th {{ font-size: 11px; letter-spacing: 0.05em; color: var(--muted); background: #EFECE3; }}
  .sub {{ color: var(--muted); font-size: 11px; }}
  .tag {{
    padding: 2px 7px;
    border-radius: 3px;
    font-size: 11px;
    letter-spacing: 0.04em;
    display: inline-block;
    font-family: "JetBrains Mono", monospace;
  }}
  .replay {{
    background: #181817;
    color: #F4F3EE;
    padding: 14px 16px;
    border-radius: 4px;
    overflow-x: auto;
    font-size: 12px;
    line-height: 1.55;
    margin: 0;
  }}
  @media (max-width: 860px) {{
    .kpi-grid {{ grid-template-columns: repeat(2, 1fr); }}
    .charts-grid {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <div class="eyebrow mono">VERIDECK BALANCE DIAGNOSTIC INSTRUMENT / V6.2.0</div>
      <h1>回合制卡牌数值平衡全景体检报告 {html_lib.escape(title_suffix)}</h1>
    </div>
    <div class="meta-bar mono">
      MODE {summary['turn_mode'].upper()} / FACTIONS {summary['max_factions'] or 'ANY'} / SPELL_MANA {summary['max_spell_mana']} / EVOLVE {summary['evolve_points']} / TUNE {summary['discard_for_mana']} / HPWR {'ON' if summary['has_hero_power'] else 'OFF'}<br/>
      MATCHES {summary['total_matches']} / ENGINE {summary['benchmark_steps_per_sec']:,.0f} ACT/S / DRAW {summary['draw_rate']*100:.1f}% / LOOPS {summary['infinite_loops']}
    </div>
  </header>

  <div class="kpi-grid">
    <div class="kpi"><div class="label mono">FIRST PLAYER WR</div><div class="val mono">{summary['first_player_wr']*100:.1f}%</div></div>
    <div class="kpi"><div class="label mono">SKILL EXPRESSION</div><div class="val mono">{summary['skill_expression']*100:.1f}%</div></div>
    <div class="kpi"><div class="label mono">META ENTROPY</div><div class="val mono">{summary['norm_entropy']:.3f}</div></div>
    <div class="kpi"><div class="label mono">AVG TURNS</div><div class="val mono">{summary['avg_turns']:.1f}</div></div>
    <div class="kpi"><div class="label mono">FAST OTK (&le;4T)</div><div class="val mono">{summary['fast_otk_rate']*100:.1f}%</div></div>
  </div>

  <section class="panel">
    <div class="sec-head">
      <h2>01 / 费用-强度帕累托分布与对局节奏</h2>
      <div class="meta-bar mono">ORANGE = OVERPOWERED / COBALT = UNDERPOWERED / OLIVE = BALANCED</div>
    </div>
    <div class="charts-grid">
      <div class="chart-box">
        <h3 class="mono">COST vs IS-MCTS ABLATION DELTA (ΔWR)</h3>
        {pareto_svg}
      </div>
      <div class="chart-box">
        <h3 class="mono">MATCH TURN DISTRIBUTION (RED = &le;4T OTK)</h3>
        {hist_svg}
      </div>
    </div>
  </section>

  <section class="panel">
    <div class="sec-head">
      <h2>02 / 单卡多维体检表</h2>
      <div class="meta-bar mono">SORTED BY IS-MCTS ABLATION DELTA</div>
    </div>
    <table>
      <thead>
        <tr>
          <th>卡牌名称</th><th>阵营</th><th>费用</th><th>身材/类型</th><th>Random 消融 ΔWR (±SE)</th><th>FDR q</th><th>Meta 留一 ΔWR (±SE)</th><th>抽到胜率 [95% CI]</th><th>打出胜率</th><th>进化携带率</th><th>诊断标签</th>
        </tr>
      </thead>
      <tbody>{''.join(card_rows)}</tbody>
    </table>
  </section>

  {matrix_html}
  {map_elites_html}
  {red_team_html}
  {sweep_html}
  {replay_html}
</div>
</body>
</html>
"""
    output_path.write_text(html_doc, encoding="utf-8")


def solve_bradley_terry_mm_py(heur_wr: list[float], wins: list[float],
                              games_mat: list[list[int]], k0: float = 2.0,
                              iterations: int = 30) -> list[float]:
    n = len(heur_wr)
    if n == 0:
        return []
    h = [min(0.95, max(0.05, float(x))) for x in heur_wr]
    pi = [x / (1.0 - x) for x in h]
    for _ in range(iterations):
        next_pi = [1.0] * n
        for i in range(n):
            num = wins[i] + k0 * h[i]
            den = k0 / (pi[i] + 1.0)
            row = games_mat[i]
            for j in range(n):
                if i != j and row[j] > 0:
                    den += float(row[j]) / (pi[i] + pi[j])
            next_pi[i] = (num / den) if den > 1e-12 else 1.0
        pi = next_pi
    return [p / (p + 1.0) for p in pi]


def analyze_external_telemetry(data: dict) -> dict:
    meta = data.get("game_meta", {})
    entities_raw = data.get("entities", [])
    matches = data.get("matches", [])
    ablation_raw = data.get("ablation_pairs", [])

    id_to_idx = {str(e["id"]): i for i, e in enumerate(entities_raw)}
    n_ent = len(entities_raw)
    total_matches = len(matches)
    p0_wins = 0.0
    draws = 0
    total_dur = 0.0
    durations: list[float] = []

    ent_games = [0] * n_ent
    ent_wins = [0.0] * n_ent
    mu_wins = [[0.0] * n_ent for _ in range(n_ent)]
    mu_games = [[0] * n_ent for _ in range(n_ent)]
    p0_wins_mat = [[0.0] * n_ent for _ in range(n_ent)]
    p0_games_mat = [[0] * n_ent for _ in range(n_ent)]

    for m in matches:
        w = int(m.get("winner", -1))
        dur = float(m.get("duration", 0.0))
        total_dur += dur
        if dur > 0.0:
            durations.append(dur)
        if w == 0:
            p0_wins += 1.0
        elif w == -1:
            p0_wins += 0.5
            draws += 1

        e0 = str(m.get("p0_entity", ""))
        e1 = str(m.get("p1_entity", ""))
        if e0 in id_to_idx and e1 in id_to_idx:
            i, j = id_to_idx[e0], id_to_idx[e1]
            s0 = 1.0 if w == 0 else (0.5 if w == -1 else 0.0)
            s1 = 1.0 - s0
            ent_games[i] += 1
            ent_wins[i] += s0
            ent_games[j] += 1
            ent_wins[j] += s1
            if i != j:
                p0_wins_mat[i][j] += s0
                p0_games_mat[i][j] += 1
                mu_wins[i][j] += s0
                mu_games[i][j] += 1
                mu_wins[j][i] += s1
                mu_games[j][i] += 1

    first_wr = (p0_wins / total_matches) if total_matches else 0.5
    p0_ci_lo, p0_ci_hi = wilson_interval(p0_wins, total_matches)
    draw_rate = (draws / total_matches) if total_matches else 0.0
    avg_dur = (total_dur / total_matches) if total_matches else 0.0

    # 检测对称棋类模式（analysis_mode == "symmetry" 或两实体单向无互换，避免 gamma 与 pi 完全共线性）
    unidirectional_2ent = (n_ent == 2 and (p0_games_mat[0][1] == 0 or p0_games_mat[1][0] == 0))
    symmetry_mode = (str(meta.get("analysis_mode", "")).lower() == "symmetry") or unidirectional_2ent

    js_shrink_factor = 1.0
    if symmetry_mode:
        bt_pi = [1.0] * n_ent
        bt_ratings = [0.5] * n_ent
        gamma = 1.0
        payoff_eb = []
        nash_weights = [0.0] * n_ent
        alpha_rank = [0.0] * n_ent
        norm_entropy = 0.0
    elif n_ent:
        bt_pi, bt_ratings, gamma = solve_home_advantage_bt_mm_py(
            [0.5] * n_ent, p0_wins_mat, p0_games_mat, k0=2.0, k_gamma=2.0, iterations=40
        )
        bt_pi_js, js_shrink_factor = shrink_bt_ratings_james_stein_py(
            bt_pi, p0_games_mat, gamma, k0=2.0
        )
        payoff_eb = shrink_payoff_matrix_seat_balanced_eb_py(
            p0_wins_mat, p0_games_mat, bt_pi_js, gamma, kappa=4.0
        )
        if n_ent >= 2:
            nash_weights, _entropy, norm_entropy = solve_zero_sum_nash(payoff_eb)
            nash_weights = [float(x) for x in nash_weights]
            norm_entropy = float(norm_entropy)
            alpha_rank = solve_alpha_rank_py(payoff_eb, alpha=10.0, pop_m=50, max_iters=500)
        else:
            nash_weights = [1.0]
            alpha_rank = [1.0]
            norm_entropy = 0.0
    else:
        bt_pi, bt_ratings, gamma = [], [], 1.0
        payoff_eb = []
        nash_weights, alpha_rank, norm_entropy = [], [], 0.0

    polarized = 0
    pair_cnt = 0
    if not symmetry_mode and payoff_eb:
        for i in range(n_ent):
            for j in range(i + 1, n_ent):
                if mu_games[i][j] > 0:
                    pair_cnt += 1
                    if payoff_eb[i][j] >= 0.70 or payoff_eb[i][j] <= 0.30:
                        polarized += 1
    pol_rate = (polarized / pair_cnt) if pair_cnt else 0.0

    # Multi-track CRN paired ablation telemetry: key by (entity_id, track)
    abl_by_ent: dict[str, dict[str, tuple[float, float, int]]] = {}
    for ap in ablation_raw:
        eid = str(ap.get("entity_id", ""))
        track = str(ap.get("track", "default"))
        diffs = [float(x) for x in ap.get("pair_diffs", [])]
        if diffs:
            mean_d = sum(diffs) / len(diffs)
            if len(diffs) > 1:
                var = sum((x - mean_d) ** 2 for x in diffs) / (len(diffs) - 1)
                se_d = math.sqrt(var / len(diffs))
            else:
                se_d = 0.0
            abl_by_ent.setdefault(eid, {})[track] = (mean_d, se_d, len(diffs))

    ent_rows = []
    for i, e in enumerate(entities_raw):
        eid = str(e["id"])
        g = ent_games[i]
        wr = (ent_wins[i] / g) if g else 0.5
        ci_lo, ci_hi = wilson_interval(ent_wins[i], g)
        pick_rate = (g / (2.0 * total_matches)) if total_matches else 0.0

        tracks = abl_by_ent.get(eid, {})
        primary_track = "meta" if "meta" in tracks else ("default" if "default" in tracks else (next(iter(tracks)) if tracks else ""))
        abl_d, abl_se, abl_p = tracks.get(primary_track, (None, None, 0))

        if abl_d is not None and abl_se is not None:
            eff_se = max(abl_se, 0.025)
            p_val = two_sided_z_pvalue(abl_d, eff_se)
        else:
            binom_se = math.sqrt(0.25 / max(1, g))
            p_val = two_sided_z_pvalue(wr - 0.5, binom_se) if g > 0 else 1.0

        tag = "BALANCED"
        if abl_d is not None and abl_se is not None:
            eff_se = max(abl_se, 0.025)
            sig_strong = max(0.08, 1.96 * eff_se)
            sig_watch = max(0.05, 1.28 * eff_se)
            if abl_d >= sig_strong or (g >= 15 and ci_lo > 0.54):
                tag = "OVERPOWERED"
            elif abl_d <= -sig_strong or (g >= 15 and ci_hi < 0.46):
                tag = "UNDERPOWERED"
            elif abl_d >= sig_watch:
                tag = "WATCH_HIGH"
            elif abl_d <= -sig_watch:
                tag = "WATCH_LOW"
        else:
            if g >= 15 and ci_lo > 0.54:
                tag = "OVERPOWERED"
            elif g >= 15 and ci_hi < 0.46:
                tag = "UNDERPOWERED"
            elif g >= 12 and wr >= 0.57:
                tag = "WATCH_HIGH"
            elif g >= 12 and wr <= 0.43:
                tag = "WATCH_LOW"

        ent_rows.append({
            "id": eid,
            "name": str(e.get("name", eid)),
            "role": str(e.get("role", "default")),
            "games": g,
            "win_rate": wr,
            "ci_low": ci_lo,
            "ci_high": ci_hi,
            "pick_rate": pick_rate,
            "bt_rating": bt_ratings[i] if i < len(bt_ratings) else 0.5,
            "nash_weight": nash_weights[i] if i < len(nash_weights) else 0.0,
            "alpha_rank": alpha_rank[i] if i < len(alpha_rank) else 0.0,
            "ablation_track": primary_track,
            "ablation_delta": abl_d,
            "ablation_se": abl_se,
            "ablation_pairs": abl_p,
            "ablation_tracks": tracks,
            "p_value": p_val,
            "q_value": 1.0,
            "tag": tag,
        })

    if ent_rows:
        q_vals = benjamini_hochberg_fdr([r["p_value"] for r in ent_rows])
        for r, qv in zip(ent_rows, q_vals):
            r["q_value"] = qv
            if qv > 0.10:
                if r["tag"] == "OVERPOWERED":
                    r["tag"] = "WATCH_HIGH"
                elif r["tag"] == "UNDERPOWERED":
                    r["tag"] = "WATCH_LOW"

    if not symmetry_mode:
        ent_rows.sort(key=lambda x: x["bt_rating"], reverse=True)
    return {
        "game_name": str(meta.get("name", "External Game")),
        "genre": str(meta.get("genre", "duel")),
        "symmetry_mode": symmetry_mode,
        "duration_unit": str(meta.get("duration_unit", "turns")),
        "benchmark_steps_per_sec": float(meta.get("benchmark_steps_per_sec", 0.0)),
        "skill_expression": float(meta.get("skill_expression", 0.0)),
        "total_matches": total_matches,
        "first_player_wr": first_wr,
        "p0_ci_low": p0_ci_lo,
        "p0_ci_high": p0_ci_hi,
        "bt_gamma": gamma,
        "bt_mirror_p0_wr": gamma / (gamma + 1.0),
        "js_shrink_factor": js_shrink_factor,
        "draw_rate": draw_rate,
        "avg_duration": avg_dur,
        "durations": durations,
        "norm_entropy": norm_entropy,
        "polarization_rate": pol_rate,
        "entities": ent_rows,
        "entity_names_orig_order": [str(e.get("name", e["id"])) for e in entities_raw],
        "payoff_matrix": payoff_eb,
        "mu_games": mu_games,
        "nash_weights": nash_weights,
        "alpha_rank": alpha_rank,
    }


def build_ext_matchup_heatmap_svg(names: list[str], payoff: list[list[float]], mu_games: list[list[int]]) -> str:
    n = len(names)
    if n == 0:
        return ""
    cell = min(56, max(34, int(360 / max(1, n))))
    left_pad = 112
    top_pad = 44
    w = left_pad + n * cell + 16
    h = top_pad + n * cell + 24

    def cell_color(v: float, observed: bool) -> str:
        if not observed:
            return "#EFECE3"
        if v >= 0.62:
            return "#CBE8D4"
        if v >= 0.54:
            return "#E6F4EA"
        if v <= 0.38:
            return "#F9C6BC"
        if v <= 0.46:
            return "#FDE8E4"
        return "#FAF9F5"

    parts = [f'<svg viewBox="0 0 {w} {h}" class="chart-svg">']
    for j, nm in enumerate(names):
        short = nm[:8]
        cx = left_pad + j * cell + cell / 2.0
        parts.append(f'<text x="{cx:.1f}" y="{top_pad - 10}" text-anchor="middle" class="axis-lbl">{html_lib.escape(short)}</text>')
    for i, nm in enumerate(names):
        cy = top_pad + i * cell + cell / 2.0
        parts.append(f'<text x="{left_pad - 8}" y="{cy + 3:.1f}" text-anchor="end" class="axis-lbl">{html_lib.escape(nm[:14])}</text>')
        for j in range(n):
            x = left_pad + j * cell
            y = top_pad + i * cell
            v = payoff[i][j]
            g = mu_games[i][j] if i < len(mu_games) and j < len(mu_games[i]) else 0
            obs = (i == j) or (g > 0)
            fill = "#E5E2D9" if i == j else cell_color(v, obs)
            txt = "—" if i == j else (f"{v*100:.0f}%" if g > 0 else f"~{v*100:.0f}%")
            t_col = "#6B6860" if (i == j or g == 0) else "#181817"
            parts.append(
                f'<rect x="{x}" y="{y}" width="{cell-2}" height="{cell-2}" rx="3" fill="{fill}" stroke="#D8D6CE">'
                f'<title>{html_lib.escape(names[i])} vs {html_lib.escape(names[j])}: {v*100:.1f}% ({g} games)</title></rect>'
            )
            parts.append(f'<text x="{x + (cell-2)/2:.1f}" y="{y + (cell-2)/2 + 3.5:.1f}" text-anchor="middle" style="font-size:10px;fill:{t_col};font-family:monospace;">{txt}</text>')
    parts.append(f'<text x="{left_pad}" y="{h - 6}" class="axis-lbl">~ = Empirical Bayes imputed (0 direct games)</text>')
    parts.append("</svg>")
    return "".join(parts)


def build_ext_bt_scatter_svg(entities: list[dict]) -> str:
    if not entities:
        return ""
    w, h = 500, 260
    pl, pr, pt, pb = 48, 24, 20, 38
    pw, ph = w - pl - pr, h - pt - pb
    vals = [e["win_rate"] for e in entities] + [e["bt_rating"] for e in entities]
    lo = max(0.0, math.floor((min(vals) - 0.05) * 10.0) / 10.0)
    hi = min(1.0, math.ceil((max(vals) + 0.05) * 10.0) / 10.0)
    if hi - lo < 0.2:
        lo, hi = 0.3, 0.7

    def sx(v: float) -> float:
        return pl + ((v - lo) / max(1e-6, hi - lo)) * pw

    def sy(v: float) -> float:
        return pt + ph - ((v - lo) / max(1e-6, hi - lo)) * ph

    tag_colors = {
        "OVERPOWERED": "#E54D2E",
        "UNDERPOWERED": "#1D4ED8",
        "WATCH_HIGH": "#D97706",
        "WATCH_LOW": "#6B7280",
        "BALANCED": "#2E6F40",
    }
    parts = [
        f'<svg viewBox="0 0 {w} {h}" class="chart-svg">',
        f'<rect x="{pl}" y="{pt}" width="{pw}" height="{ph}" fill="#FAF9F5" stroke="#D8D6CE"/>',
        f'<line x1="{sx(lo):.1f}" y1="{sy(lo):.1f}" x2="{sx(hi):.1f}" y2="{sy(hi):.1f}" stroke="#A8A29E" stroke-dasharray="4 3" stroke-width="1"/>',
    ]
    for k in range(5):
        tick = lo + (hi - lo) * (k / 4.0)
        x = sx(tick)
        y = sy(tick)
        parts.append(f'<line x1="{x:.1f}" y1="{pt}" x2="{x:.1f}" y2="{pt+ph}" stroke="#EAE8E0"/>')
        parts.append(f'<text x="{x:.1f}" y="{h-14}" text-anchor="middle" class="axis-lbl">{tick*100:.0f}%</text>')
        parts.append(f'<text x="{pl-7}" y="{y+3:.1f}" text-anchor="end" class="axis-lbl">{tick*100:.0f}</text>')
    for e in entities:
        x = sx(e["win_rate"])
        y = sy(e["bt_rating"])
        col = tag_colors.get(e["tag"], "#181817")
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5.2" fill="{col}" stroke="#FFF" stroke-width="1.2">'
            f'<title>{html_lib.escape(e["name"])}: Raw WR {e["win_rate"]*100:.1f}%, BT {e["bt_rating"]*100:.1f}</title></circle>'
        )
        anchor = "end" if x > pl + pw * 0.72 else "start"
        dx = -7 if anchor == "end" else 7
        parts.append(f'<text x="{x+dx:.1f}" y="{y+3:.1f}" text-anchor="{anchor}" class="pt-lbl">{html_lib.escape(e["name"][:12])}</text>')
    parts.append(f'<text x="{pl + pw/2:.1f}" y="{h-2}" text-anchor="middle" class="axis-lbl">Raw Win Rate (X) vs Home-Adjusted BT Rating (Y)</text>')
    parts.append("</svg>")
    return "".join(parts)


def build_ext_duration_hist_svg(durations: list[float], unit: str) -> str:
    if not durations:
        return ""
    w, h = 500, 260
    pl, pr, pt, pb = 42, 18, 20, 38
    pw, ph = w - pl - pr, h - pt - pb
    mn, mx = min(durations), max(durations)
    bins_n = 12
    if mx <= mn + 1e-9:
        counts = [len(durations)]
        edges = [mn, mn + 1.0]
    else:
        step = (mx - mn) / bins_n
        counts = [0] * bins_n
        for d in durations:
            idx = min(bins_n - 1, max(0, int((d - mn) / step)))
            counts[idx] += 1
        edges = [mn + i * step for i in range(bins_n + 1)]
    max_c = max(counts) if counts else 1
    slot = pw / max(1, len(counts))
    bar_w = max(4.0, slot * 0.78)
    parts = [
        f'<svg viewBox="0 0 {w} {h}" class="chart-svg">',
        f'<rect x="{pl}" y="{pt}" width="{pw}" height="{ph}" fill="#FAF9F5" stroke="#D8D6CE"/>',
    ]
    for i, cnt in enumerate(counts):
        x = pl + i * slot + (slot - bar_w) * 0.5
        bh = (cnt / max(1, max_c)) * (ph - 12)
        y = pt + ph - bh
        if cnt > 0:
            parts.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="#181817">'
                f'<title>{edges[i]:.1f}–{edges[i+1]:.1f} {html_lib.escape(unit)}: {cnt} matches</title></rect>'
            )
        if i in (0, len(counts) // 2, len(counts) - 1):
            parts.append(f'<text x="{x + bar_w/2:.1f}" y="{h-14}" text-anchor="middle" class="axis-lbl">{edges[i]:.0f}</text>')
    parts.append(f'<text x="{pl-6}" y="{pt+10}" text-anchor="end" class="axis-lbl">{max_c}</text>')
    parts.append(f'<text x="{pl-6}" y="{pt+ph}" text-anchor="end" class="axis-lbl">0</text>')
    parts.append(f'<text x="{pl + pw/2:.1f}" y="{h-2}" text-anchor="middle" class="axis-lbl">Match Duration ({html_lib.escape(unit)})</text>')
    parts.append("</svg>")
    return "".join(parts)


def render_external_html(summary: dict, output_path: Path, title_suffix: str = "", search_budget: dict | None = None) -> None:
    tag_styles = {
        "OVERPOWERED": "background:#E54D2E;color:#FFFFFF;",
        "UNDERPOWERED": "background:#1D4ED8;color:#FFFFFF;",
        "WATCH_HIGH": "background:#FEF3C7;color:#92400E;border:1px solid #F59E0B;",
        "WATCH_LOW": "background:#E7E5DE;color:#44403C;",
        "BALANCED": "background:#E6F4EA;color:#1E5631;border:1px solid #A7D7B8;",
    }
    rows_html = []
    for e in summary["entities"]:
        st = tag_styles.get(e["tag"], "")
        if e["ablation_delta"] is not None:
            ad = e["ablation_delta"] * 100.0
            ase = (e["ablation_se"] or 0.0) * 100.0
            acol = "#E54D2E" if ad >= 6 else ("#1D4ED8" if ad <= -6 else "#181817")
            trk = f" [{html_lib.escape(e['ablation_track'])}]" if e.get("ablation_track") and e["ablation_track"] != "default" else ""
            abl_cell = f"<span style='color:{acol};font-weight:700;'>{ad:+.1f}%</span> <span class='sub'>±{ase:.1f}%{trk}</span>"
        else:
            abl_cell = "<span class='sub'>N/A</span>"
        qv = float(e.get("q_value", 1.0))
        q_col = "#E54D2E" if qv <= 0.05 else ("#D97706" if qv <= 0.10 else "#6B6860")
        rows_html.append(
            f"<tr>"
            f"<td><strong>{html_lib.escape(e['name'])}</strong></td>"
            f"<td class='mono sub'>{html_lib.escape(e['role'])}</td>"
            f"<td class='mono'>{e['games']}</td>"
            f"<td class='mono'>{e['win_rate']*100:.1f}% <span class='sub'>[{e['ci_low']*100:.0f}%..{e['ci_high']*100:.0f}%]</span></td>"
            f"<td class='mono'><strong>{e['bt_rating']*100:.1f}</strong></td>"
            f"<td class='mono'>{e['nash_weight']*100:.1f}%</td>"
            f"<td class='mono'>{e['alpha_rank']*100:.1f}%</td>"
            f"<td class='mono'>{abl_cell}</td>"
            f"<td class='mono' style='color:{q_col};font-weight:700;'>{qv:.3f}</td>"
            f"<td><span class='tag' style='{st}'>{e['tag']}</span></td>"
            f"</tr>"
        )

    heatmap_svg = build_ext_matchup_heatmap_svg(
        summary.get("entity_names_orig_order", []),
        summary.get("payoff_matrix", []),
        summary.get("mu_games", []),
    )
    scatter_svg = build_ext_bt_scatter_svg(summary.get("entities", []))
    dur_svg = build_ext_duration_hist_svg(summary.get("durations", []), summary.get("duration_unit", "turns"))

    title = html_lib.escape(summary["game_name"] + (f" · {title_suffix}" if title_suffix else ""))
    sb = search_budget or {}
    sb_html = ""
    if sb:
        sb_items = [f"{k}={v}" for k, v in sb.items() if k not in ("note", "exploitability_semantics")]
        sb_html = (
            f"<div class='meta' style='margin-top:6px;'><strong>Search Budget:</strong> "
            f"<code>{html_lib.escape(' | '.join(sb_items))}</code> — "
            f"<em>{html_lib.escape(str(sb.get('note', 'Empirical exploitability is a finite-budget BR lower bound.')))}</em></div>"
        )
    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>VeriDeck v{VERIDECK_VERSION} External Telemetry Audit — {title}</title>
<style>
  body {{ margin:0; background:#F4F3EE; color:#181817; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; }}
  .wrap {{ max-width:1160px; margin:0 auto; padding:28px 20px 56px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(5,1fr); gap:12px; margin:18px 0 22px; }}
  .card {{ background:#FFF; border:1px solid #E5E2D9; border-radius:10px; padding:14px 16px; }}
  .panel {{ background:#FFF; border:1px solid #E5E2D9; border-radius:10px; padding:18px 20px; margin-bottom:20px; }}
  .lbl {{ font-size:11px; color:#6B6860; text-transform:uppercase; letter-spacing:.04em; }}
  .val {{ font-size:24px; font-weight:700; margin-top:4px; }}
  .sub {{ font-size:12px; color:#6B6860; }}
  .mono {{ font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; }}
  .charts-grid {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-top:12px; }}
  .chart-svg {{ width:100%; height:auto; display:block; }}
  .axis-lbl {{ font-size:10px; fill:#5C5B56; font-family:monospace; }}
  .pt-lbl {{ font-size:9.5px; fill:#181817; font-family:monospace; }}
  table {{ width:100%; border-collapse:collapse; background:#FFF; border-radius:10px; overflow:hidden; border:1px solid #E5E2D9; }}
  th, td {{ padding:9px 10px; text-align:left; border-bottom:1px solid #EFECE4; font-size:13px; }}
  th {{ background:#FAF8F3; font-size:11px; text-transform:uppercase; color:#57534E; }}
  .tag {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; }}
  @media (max-width: 900px) {{ .kpis {{ grid-template-columns:repeat(2,1fr); }} .charts-grid {{ grid-template-columns:1fr; }} }}
</style>
</head>
<body>
<div class="wrap">
  <h1 style="margin:0 0 4px;">VeriDeck v{VERIDECK_VERSION} Balance Audit · {title}</h1>
  <div class="sub">Protocol: verideck.telemetry.v1 · Genre: {html_lib.escape(summary['genre'])}{' · Symmetry Mode (Seat-Only)' if summary.get('symmetry_mode') else ''} · {summary['total_matches']} Matches</div>
  <div class="kpis">
    <div class="card"><div class="lbl">First-Player / Side-A WR</div><div class="val">{summary['first_player_wr']*100:.1f}%</div><div class="sub">95% CI [{summary['p0_ci_low']*100:.1f}%, {summary['p0_ci_high']*100:.1f}%] · Draw {summary['draw_rate']*100:.1f}%</div></div>
    <div class="card"><div class="lbl">Home-Adv γ (Mirror P0)</div><div class="val">{'N/A' if summary.get('symmetry_mode') else f"{summary['bt_gamma']:.2f}x"}</div><div class="sub">{'Skipped (Symmetry Seat-Only)' if summary.get('symmetry_mode') else f"Implied Mirror P0 WR: {summary['bt_mirror_p0_wr']*100:.1f}%"}</div></div>
    <div class="card"><div class="lbl">Avg Match Duration</div><div class="val">{summary['avg_duration']:.1f}</div><div class="sub">{html_lib.escape(summary['duration_unit'])}</div></div>
    <div class="card"><div class="lbl">Nash Meta Entropy</div><div class="val">{'N/A' if summary.get('symmetry_mode') else f"{summary['norm_entropy']:.3f}"}</div><div class="sub">{'Symmetry Seat Mode' if summary.get('symmetry_mode') else f"Polarization: {summary['polarization_rate']*100:.1f}%"}</div></div>
    <div class="card"><div class="lbl">Skill Expression</div><div class="val">{summary['skill_expression']*100:.1f}%</div><div class="sub">External Bot / AI Signal</div></div>
  </div>
  <section class="panel">
    <h2 style="margin:0 0 8px;font-size:15px;">01 / Home-Adjusted BT vs Raw Win Rate &amp; Match Duration</h2>
    <div class="charts-grid">
      <div>{scatter_svg}</div>
      <div>{dur_svg}</div>
    </div>
    {sb_html}
  </section>
  <section class="panel">
    <h2 style="margin:0 0 10px;font-size:15px;">02 / Entity Audit Table (Home-Advantage BT · Nash · α-Rank · BH FDR)</h2>
    <table>
      <thead><tr><th>Entity</th><th>Role</th><th>Games</th><th>Win Rate (95% CI)</th><th>BT Rating</th><th>Nash</th><th>α-Rank</th><th>CRN Ablation (±SE)</th><th>FDR q</th><th>Tag</th></tr></thead>
      <tbody>{''.join(rows_html)}</tbody>
    </table>
  </section>
  <section class="panel">
    <h2 style="margin:0 0 10px;font-size:15px;">03 / Empirical Bayes Shrunk Matchup Heatmap</h2>
    {heatmap_svg}
  </section>
</div>
</body>
</html>
"""
    output_path.write_text(html_doc, encoding="utf-8")


def render_patch_verify_html(data: dict, output_path: Path, title_suffix: str = "") -> None:
    base = data["baseline"]
    patched = data["patched"]
    passed = bool(data.get("gate_passed", False))
    status_badge = (
        "<span style='background:#dcfce7;color:#166534;padding:4px 10px;border-radius:999px;font-weight:700;'>CI GATE PASS</span>"
        if passed
        else "<span style='background:#fee2e2;color:#991b1b;padding:4px 10px;border-radius:999px;font-weight:700;'>CI GATE FAIL</span>"
    )
    loss_delta = float(data.get("loss_delta", patched_loss := float(data.get("patched_loss", 0.0)) - float(data.get("base_loss", 0.0))))
    loss_color = "#166534" if loss_delta < -1e-6 else ("#991b1b" if loss_delta > 1e-6 else "#475569")

    b_init_exp = float(base.get("initial_exploitability", base["exploitability"]))
    p_init_exp = float(patched.get("initial_exploitability", patched["exploitability"]))
    metrics_rows = [
        ("Composite Loss L(θ)", f"{data['base_loss']:.4f}", f"{data['patched_loss']:.4f}", f"{loss_delta:+.4f}", loss_delta <= 0),
        ("First-Player WR", f"{base['first_player_wr']*100:.1f}%", f"{patched['first_player_wr']*100:.1f}%", f"{(patched['first_player_wr']-base['first_player_wr'])*100:+.1f}%", abs(patched['first_player_wr']-0.5) <= abs(base['first_player_wr']-0.5)),
        ("Empirical Exploitability (Finite-Budget BR Lower Bound)", f"{base['exploitability']*100:.1f}%", f"{patched['exploitability']*100:.1f}%", f"{(patched['exploitability']-base['exploitability'])*100:+.1f}%", patched['exploitability'] <= base['exploitability']),
        ("Empirical Exploitability (Initial R0)", f"{b_init_exp*100:.1f}%", f"{p_init_exp*100:.1f}%", f"{(p_init_exp-b_init_exp)*100:+.1f}%", p_init_exp <= b_init_exp),
        ("Skill Expression (IS-MCTS)", f"{base['skill_wr']*100:.1f}%", f"{patched['skill_wr']*100:.1f}%", f"{(patched['skill_wr']-base['skill_wr'])*100:+.1f}%", patched['skill_wr'] >= base['skill_wr']),
        ("Meta Entropy (Norm)", f"{base['norm_entropy']:.3f}", f"{patched['norm_entropy']:.3f}", f"{patched['norm_entropy']-base['norm_entropy']:+.3f}", patched['norm_entropy'] >= base['norm_entropy']),
        ("MAP-Elites Coverage", f"{base['map_elites_coverage']*100:.1f}%", f"{patched['map_elites_coverage']*100:.1f}%", f"{(patched['map_elites_coverage']-base['map_elites_coverage'])*100:+.1f}%", patched['map_elites_coverage'] >= base['map_elites_coverage']),
        ("Fast OTK Rate (<=4T)", f"{base['fast_otk_rate']*100:.1f}%", f"{patched['fast_otk_rate']*100:.1f}%", f"{(patched['fast_otk_rate']-base['fast_otk_rate'])*100:+.1f}%", patched['fast_otk_rate'] <= base['fast_otk_rate']),
        ("Max |Card ΔWR|", f"{base['max_abs_card_delta']*100:.1f}%", f"{patched['max_abs_card_delta']*100:.1f}%", f"{(patched['max_abs_card_delta']-base['max_abs_card_delta'])*100:+.1f}%", patched['max_abs_card_delta'] <= base['max_abs_card_delta']),
        ("Avg Turns", f"{base['avg_turns']:.2f}", f"{patched['avg_turns']:.2f}", f"{patched['avg_turns']-base['avg_turns']:+.2f}", True),
        ("Infinite Loops", f"{base['infinite_loops']}", f"{patched['infinite_loops']}", f"{patched['infinite_loops']-base['infinite_loops']:+d}", patched['infinite_loops'] == 0),
    ]
    metric_trs = []
    for label, b_str, p_str, d_str, good in metrics_rows:
        dc = "#166534" if good else "#991b1b"
        metric_trs.append(
            f"<tr><td><strong>{html_lib.escape(label)}</strong></td><td>{b_str}</td><td>{p_str}</td>"
            f"<td style='color:{dc};font-weight:600;'>{d_str}</td></tr>"
        )

    card_trs = []
    for c in data.get("modified_cards", []):
        stat_before = f"Cost {c['base_cost']} | {c['base_atk']}/{c['base_hp']}"
        stat_after = f"Cost {c['patched_cost']} | {c['patched_atk']}/{c['patched_hp']}"
        b_del = f"{c['base_delta']*100:+.1f}% ± {c['base_se']*100:.1f}%"
        p_del = f"{c['patched_delta']*100:+.1f}% ± {c['patched_se']*100:.1f}%"
        card_trs.append(
            f"<tr><td><strong>{html_lib.escape(str(c['name']))}</strong></td>"
            f"<td>{stat_before}</td><td>{stat_after}</td><td>{b_del}</td><td>{p_del}</td></tr>"
        )
    if not card_trs:
        card_trs.append("<tr><td colspan='5' style='color:#64748b;'>No card stat edits (rule-only or no-op patch).</td></tr>")

    reasons = data.get("gate_reasons", [])
    reasons_html = (
        "<ul style='margin:8px 0 0 18px;color:#991b1b;'>"
        + "".join(f"<li>{html_lib.escape(str(r))}</li>" for r in reasons)
        + "</ul>"
        if reasons
        else "<p style='margin:6px 0 0;color:#166534;'>All CI regression thresholds satisfied with zero violations.</p>"
    )

    cv = data.get("cross_version") or {}
    cv_html = ""
    if int(cv.get("games", 0)) > 0:
        cv_br = float(cv.get("br_wr", 0.5)) * 100.0
        cv_base = float(cv.get("base_wr", 0.5)) * 100.0
        cv_delta = float(cv.get("causal_delta", cv.get("br_wr", 0.5) - cv.get("base_wr", 0.5))) * 100.0
        cv_z = float(cv.get("diff_z", 0.0))
        cv_ci_lo = float(cv.get("ci_low", 0.0)) * 100.0
        cv_exp = float(cv.get("exploit", 0.0)) * 100.0
        cv_topup_html = ""
        if cv.get("top_up_triggered"):
            cv_topup_html = (
                f" · <span style='color:#b45309;font-weight:700;'>Power-aware top-up: "
                f"{int(cv.get('top_up_initial_pairs', 0))}→{int(cv.get('top_up_final_pairs', 0))} pairs "
                f"(initial CI low {float(cv.get('initial_ci_low', 0.0))*100.0:.1f}%)</span>"
            )
        cv_deck_counts = Counter(cv.get("deck") or [])
        cv_deck_str = ", ".join(f"{html_lib.escape(str(k))}×{v}" for k, v in sorted(cv_deck_counts.items()))
        cv_color = "#991b1b" if (cv_ci_lo > 54.0 and cv_delta > 8.0 and cv_z >= 2.0) else "#166534"
        twin = cv.get("witness") or {}
        twin_html = ""
        if twin.get("patched_replay_log"):
            b_log = "\n".join(html_lib.escape(str(x)) for x in (twin.get("base_replay_log") or [])[:35])
            p_log = "\n".join(html_lib.escape(str(x)) for x in (twin.get("patched_replay_log") or [])[:35])
            def _w_lbl(w_val: int) -> str:
                return "P0 Win" if w_val == 0 else ("P1 Win" if w_val == 1 else "Draw")
            flip_badge = (
                "<span style='background:#fee2e2;color:#991b1b;padding:2px 7px;border-radius:999px;font-size:11px;font-weight:700;'>CAUSAL FLIP</span>"
                if twin.get("causal_flip")
                else "<span style='background:#e2e8f0;color:#334155;padding:2px 7px;border-radius:999px;font-size:11px;font-weight:700;'>TWIN REPLAY</span>"
            )
            seat_s = "P0 (First)" if twin.get("br_first", True) else "P1 (Second)"
            twin_html = f"""
    <div style="margin-top:12px;border-top:1px solid #e2e8f0;padding-top:10px;">
      <div style="font-size:12.5px;margin-bottom:8px;">
        <strong>Counterfactual Twin Witness (Same Seed, Baseline vs. Patched):</strong> {flip_badge}
        · Seed: <code>{html_lib.escape(str(twin.get('seed_str', twin.get('seed', 0))))}</code>
        · Champion Seat: <code>{seat_s}</code>
        · Baseline: <strong>{_w_lbl(int(twin.get('base_winner', -1)))} ({int(twin.get('base_turns', 0))}T)</strong>
        → Patched: <strong>{_w_lbl(int(twin.get('patched_winner', -1)))} ({int(twin.get('patched_turns', 0))}T)</strong>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
        <div>
          <div style="font-size:11px;font-weight:700;color:#475569;margin-bottom:4px;">BASELINE ENGINE REPLAY ({int(twin.get('base_turns', 0))}T)</div>
          <pre style="background:#1e293b;color:#cbd5e1;padding:10px;border-radius:6px;font-size:11px;overflow:auto;max-height:220px;margin:0;">{b_log}</pre>
        </div>
        <div>
          <div style="font-size:11px;font-weight:700;color:#991b1b;margin-bottom:4px;">PATCHED ENGINE REPLAY ({int(twin.get('patched_turns', 0))}T)</div>
          <pre style="background:#0f172a;color:#f8fafc;padding:10px;border-radius:6px;font-size:11px;overflow:auto;max-height:220px;margin:0;">{p_log}</pre>
        </div>
      </div>
    </div>"""
        cv_html = f"""
  <section class="panel">
    <h2 style="margin:0 0 8px;font-size:15px;">04 / Cross-Version Meta Break (CRN Counterfactual)</h2>
    <div style="font-size:13.5px;margin-bottom:8px;">
      Patched Champion vs. Non-Mirror Baseline Nash Meta: <strong>{cv_br:.1f}% WR</strong> vs. <strong>{cv_base:.1f}%</strong> base counterfactual
      (<span style="color:{cv_color};font-weight:700;">{cv_delta:+.1f}% causal, z={cv_z:.2f}</span>)
      · 95% CI Low: <code>{cv_ci_lo:.1f}%</code> · Exploit: <code>+{cv_exp:.1f}%</code> · Games: <code>{int(cv.get('games', 0))}</code>{cv_topup_html}
    </div>
    <div style="font-size:12px;color:#334155;"><strong>Dominant Patched Build:</strong> {cv_deck_str or 'N/A'}</div>{twin_html}
  </section>"""

    witness = patched.get("witness") or {}
    witness_log = witness.get("replay_log") or []
    witness_html = ""
    if witness_log:
        br_counts = Counter(witness.get("br_deck") or [])
        br_summary = ", ".join(f"{html_lib.escape(str(k))}×{v}" for k, v in sorted(br_counts.items()))
        log_preview = "\n".join(html_lib.escape(str(line)) for line in witness_log[:60])
        if len(witness_log) > 60:
            log_preview += f"\n... ({len(witness_log) - 60} more events)"
        seat_lbl = "P0 (First)" if witness.get("br_first", True) else "P1 (Second)"
        w_sec = "05" if cv_html else "04"
        witness_html = f"""
  <section class="panel">
    <h2 style="margin:0 0 8px;font-size:15px;">{w_sec} / Red-Team Reproducible Counter-Strategy Witness</h2>
    <div class="meta" style="margin-bottom:8px;">Seed: <code>{witness.get('seed_str', witness.get('seed', 0))}</code> · BR Seat: <code>{seat_lbl}</code> · Turns: <code>{witness.get('turns', 0)}</code> · Budget: <code>{patched.get('red_team_holdout_games', 0)} games @ {patched.get('red_team_iters', 0)} IS-MCTS iters</code></div>
    <div style="font-size:12px;margin-bottom:8px;"><strong>Counter-Deck List:</strong> {br_summary}</div>
    <pre style="background:#0f172a;color:#e2e8f0;padding:12px;border-radius:8px;font-size:11.5px;overflow:auto;max-height:280px;margin:0;">{log_preview}</pre>
  </section>"""

    t_suffix = f" — {html_lib.escape(title_suffix)}" if title_suffix else ""

    replay_meta = data.get("replay") or {}
    replay_html = ""
    if replay_meta:
        r_cmds = replay_meta.get("commands") or {}
        r_base = " ".join(str(x) for x in (r_cmds.get("base") or []))
        r_patched = " ".join(str(x) for x in (r_cmds.get("patched") or []))
        r_replay = " ".join(str(x) for x in (replay_meta.get("replay_command") or r_cmds.get("replay") or []))
        r_env = replay_meta.get("environment") or {}
        r_digest = str(replay_meta.get("bundle_digest", ""))
        replay_html = f"""
  <section class="panel">
    <h2 style="margin:0 0 8px;font-size:15px;">06 / Replay Bundle · Trusted Replay ({html_lib.escape(str(replay_meta.get('schema', 'verideck.replay.v1')))})</h2>
    <div style="font-size:12.5px;margin-bottom:6px;">
      Bundle: <code>{html_lib.escape(r_digest[:16])}…</code> · Seed: <code>{html_lib.escape(str(replay_meta.get('seed_str', '')))}</code> · Engine: <code>{html_lib.escape(str(r_env.get('engine', '')))}</code> · Platform: <code>{html_lib.escape(str(r_env.get('platform', '')))}</code>
    </div>
    <div style="font-size:12px;margin-bottom:4px;">Baseline: <code>{html_lib.escape(r_base)}</code></div>
    <div style="font-size:12px;margin-bottom:4px;">Patched: <code>{html_lib.escape(r_patched)}</code></div>
    <div style="font-size:12px;">Replay: <code>{html_lib.escape(r_replay)}</code></div>
  </section>"""

    sb = data.get("search_budget") or {}
    sb_html = ""
    if sb:
        sb_items = [f"{k}={v}" for k, v in sb.items() if k not in ("note", "exploitability_semantics")]
        sb_html = (
            f"<div class='meta' style='margin-top:6px;'><strong>Search Budget:</strong> "
            f"<code>{html_lib.escape(' | '.join(sb_items))}</code> — "
            f"<em>{html_lib.escape(str(sb.get('note', 'Empirical exploitability is a finite-budget BR lower bound.')))}</em></div>"
        )
    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>VeriDeck v{VERIDECK_VERSION} Patch Verification{t_suffix}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background:#f8fafc; color:#0f172a; margin:0; padding:24px; }}
  .wrap {{ max-width:980px; margin:0 auto; }}
  .hero {{ background:#fff; border:1px solid #e2e8f0; border-radius:12px; padding:20px 24px; margin-bottom:16px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }}
  .panel {{ background:#fff; border:1px solid #e2e8f0; border-radius:12px; padding:18px 22px; margin-bottom:16px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ padding:9px 10px; border-bottom:1px solid #e2e8f0; text-align:left; }}
  th {{ background:#f1f5f9; font-weight:600; color:#334155; }}
  .meta {{ font-size:12px; color:#64748b; margin-top:4px; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hero">
    <div>
      <h1 style="margin:0;font-size:20px;">VeriDeck v{VERIDECK_VERSION} Patch Verification{t_suffix}</h1>
      <div class="meta">Rules: {html_lib.escape(str(data.get('rules_file', '')))} · Patch: {html_lib.escape(str(data.get('patch_file', '')))} · CRN Seed: {data.get('seed', 0)}</div>
    </div>
    <div>{status_badge}</div>
  </div>
  <section class="panel">
    <h2 style="margin:0 0 8px;font-size:15px;">01 / CI Gate Verdict</h2>
    <div style="font-size:14px;">Composite Loss: <strong>{data['base_loss']:.4f}</strong> → <strong style="color:{loss_color};">{data['patched_loss']:.4f}</strong> (<span style="color:{loss_color};font-weight:700;">{loss_delta:+.4f}</span>) · Red-Team Status: <code>{html_lib.escape(str(base.get('red_team_status', '')))}</code> → <code>{html_lib.escape(str(patched.get('red_team_status', '')))}</code></div>
    {sb_html}
    {reasons_html}
  </section>
  <section class="panel">
    <h2 style="margin:0 0 10px;font-size:15px;">02 / Paired CRN Before vs. After Metrics</h2>
    <table>
      <thead><tr><th>Metric</th><th>Baseline</th><th>Patched</th><th>Delta</th></tr></thead>
      <tbody>{''.join(metric_trs)}</tbody>
    </table>
  </section>
  <section class="panel">
    <h2 style="margin:0 0 10px;font-size:15px;">03 / Modified Cards Ablation Diff</h2>
    <table>
      <thead><tr><th>Card</th><th>Before</th><th>After</th><th>Baseline ΔWR</th><th>Patched ΔWR</th></tr></thead>
      <tbody>{''.join(card_trs)}</tbody>
    </table>
  </section>{cv_html}{witness_html}{replay_html}
</div>
</body>
</html>
"""
    output_path.write_text(html_doc, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=f"VeriDeck v{VERIDECK_VERSION} 通用博弈平衡审计与 HTML 报告生成器")
    parser.add_argument("input_json", help="C++ 引擎或外部游戏导出的 JSON 路径")
    parser.add_argument("--html", default="balance_report.html", help="输出 HTML 报告路径")
    parser.add_argument("--title", default="", help="可选报告标题后缀（如规则集名称）")
    args = parser.parse_args()

    data = json.loads(Path(args.input_json).read_text(encoding="utf-8"))
    if data.get("mode") == "patch_verify":
        verdict = "PASS" if data.get("gate_passed") else "FAIL"
        print(f"=== VeriDeck v{VERIDECK_VERSION} Patch Verification [{verdict}] (seed={data.get('seed')}) ===")
        print(f"Composite Loss   : {data['base_loss']:.4f} -> {data['patched_loss']:.4f} ({data['loss_delta']:+.4f})")
        b, p = data["baseline"], data["patched"]
        print(f"First-Player WR  : {b['first_player_wr']*100:.1f}% -> {p['first_player_wr']*100:.1f}%")
        print(f"Empirical Exploit: {b['exploitability']*100:.1f}% -> {p['exploitability']*100:.1f}% (finite-budget BR lower bound; {b['red_team_status']} -> {p['red_team_status']})")
        print(f"Skill Expression : {b['skill_wr']*100:.1f}% -> {p['skill_wr']*100:.1f}%")
        print(f"Max |Card ΔWR|   : {b['max_abs_card_delta']*100:.1f}% -> {p['max_abs_card_delta']*100:.1f}%")
        cv = data.get("cross_version") or {}
        if int(cv.get("games", 0)) > 0:
            topup_txt = (
                f", topup={int(cv.get('top_up_initial_pairs', 0))}->{int(cv.get('top_up_final_pairs', 0))}p"
                if cv.get("top_up_triggered") else ""
            )
            print(
                f"Cross-Version    : {float(cv.get('br_wr', 0.5))*100:.1f}% WR vs "
                f"{float(cv.get('base_wr', 0.5))*100:.1f}% base "
                f"({float(cv.get('causal_delta', 0.0))*100:+.1f}% causal, z={float(cv.get('diff_z', 0.0)):.2f}, "
                f"CI_lo={float(cv.get('ci_low', 0.0))*100:.1f}%{topup_txt})"
            )
        if data.get("gate_reasons"):
            print("Gate Violations  :")
            for r in data["gate_reasons"]:
                print(f"  - {r}")
        out_html = Path(args.html)
        render_patch_verify_html(data, out_html, args.title)
        print(f"\nHTML report generated: {out_html.resolve()}")
        return

    if data.get("mode") == "rule_sweep":
        print(f"=== VeriDeck v{VERIDECK_VERSION} Global Rule Sweep [{data['param_name']}] (orig={data['original_value']}, {data['games_per_value']} games/level) ===")
        for pt in data["points"]:
            print(f"  val={pt['value']:3d} | P0_WR={pt['first_player_wr']*100:5.1f}% "
                  f"[{pt['ci_low']*100:4.1f}%..{pt['ci_high']*100:4.1f}%] | "
                  f"AvgTurns={pt['avg_turns']:4.1f} | Draw={pt['draw_rate']*100:4.1f}% | "
                  f"Loops={pt['infinite_loops']} | Skill={pt['skill_wr']*100:5.1f}%")
        return

    if data.get("protocol_version") == "verideck.telemetry.v1":
        ext = analyze_external_telemetry(data)
        print(f"=== VeriDeck v{VERIDECK_VERSION} External Telemetry Audit [{ext['game_name']}] ({ext['total_matches']} matches) ===")
        print(f"First-Player WR  : {ext['first_player_wr']*100:.1f}% (95% CI [{ext['p0_ci_low']*100:.1f}%, {ext['p0_ci_high']*100:.1f}%], Draw {ext['draw_rate']*100:.1f}%)")
        if ext.get("symmetry_mode"):
            print("Mode             : Symmetry (Seat-Only) — Home-Adv BT & Nash Entropy skipped (non-identifiable)")
        else:
            print(f"Home-Adv Gamma   : {ext['bt_gamma']:.2f}x (Implied Mirror P0 WR: {ext['bt_mirror_p0_wr']*100:.1f}%)")
            print(f"Meta Entropy     : {ext['norm_entropy']:.3f} / Polarization: {ext['polarization_rate']*100:.1f}%")
        print(f"Avg Duration     : {ext['avg_duration']:.1f} {ext['duration_unit']}")
        print("\nEntities (Ranked by Home-Advantage Bradley-Terry MM):")
        for e in ext["entities"]:
            a_str = f"{e['ablation_delta']*100:+5.1f}%±{e['ablation_se']*100:3.1f}%" if e["ablation_delta"] is not None else "N/A        "
            print(f"  [{e['tag']:13s}] {e['name']:18s} Role={e['role']:10s} WR={e['win_rate']*100:5.1f}% "
                  f"BT={e['bt_rating']*100:4.1f} Nash={e['nash_weight']*100:5.1f}% aRank={e['alpha_rank']*100:5.1f}% "
                  f"CRN={a_str} q={e['q_value']:.3f}")
        out_html = Path(args.html)
        render_external_html(ext, out_html, args.title, search_budget=data.get("search_budget") or {})
        print(f"\nHTML report generated: {out_html.resolve()}")
        return

    summary = analyze(data)

    print(f"=== VeriDeck v{VERIDECK_VERSION} Balance Audit {args.title} ({summary['total_matches']} matches) ===")
    print(f"Engine Speed     : {summary['benchmark_steps_per_sec']:,.0f} actions/sec")
    print(f"First-Player WR  : {summary['first_player_wr']*100:.1f}% (Draw {summary['draw_rate']*100:.1f}%)")
    print(f"Skill Expression : {summary['skill_expression']*100:.1f}% (IS-MCTS vs Random)")
    print(f"Meta Entropy     : {summary['norm_entropy']:.3f} / Polarization: {summary['polarization_rate']*100:.1f}%")
    me = summary.get("map_elites")
    if me:
        print(f"MAP-Elites       : {me.get('axis0_name', '')} × {me.get('axis1_name', '')} | Coverage={float(me.get('coverage', 0.0))*100:.1f}% | QD={float(me.get('qd_score', 0.0)):.2f}")
    rt = summary.get("red_team_psro")
    if rt and rt.get("rounds"):
        print(f"Red-Team PSRO    : solver={rt.get('meta_solver', 'mwu_nash')} | status={rt.get('status', '')} | rounds={len(rt['rounds'])}")
        for rr in rt["rounds"]:
            print(f"  Round {rr.get('round', 0)} (Meta={rr.get('meta_size', 0)}): Holdout={float(rr.get('br_holdout_wr', 0.5))*100:.1f}% "
                  f"[{float(rr.get('br_ci_low', 0.0))*100:.1f}%..{float(rr.get('br_ci_high', 1.0))*100:.1f}%] "
                  f"Exploit={float(rr.get('exploitability', 0.0))*100:.1f}% "
                  f"{'-> EXPANDED' if rr.get('added_to_meta') else '-> STOPPED'}")

    cards = summary["cards"]
    shown = cards if len(cards) <= 8 else (cards[:4] + cards[-4:])
    print("\nTop & Bottom Cards (by IS-MCTS Ablation Delta):")
    for c in shown:
        if c['meta_ablation_status'] == 'evaluated' and c['meta_ablation_delta'] is not None:
            m_str = f"{c['meta_ablation_delta']*100:+5.1f}%±{c['meta_ablation_se']*100:3.1f}%"
        elif c['meta_ablation_status'] == 'no_legal_substitute':
            m_str = "N/A (NoSub)"
        else:
            m_str = "N/A        "
        print(f"  [{c['tag']:13s}] {c['name']:20s} Cost={c['cost']} Rand={c['ablation_delta']*100:+5.1f}%±{c['ablation_se']*100:3.1f}% "
              f"q={c['q_value']:.3f} Meta={m_str} EvoInc={c['evolution_inclusion']*100:3.0f}%")

    sweep = summary.get("cost_sweep")
    if sweep and sweep.get("points"):
        ax = str(sweep.get("axis", "cost")).upper()
        orig_v = sweep.get("original_value", sweep.get("original_cost", 0))
        print(f"\nWhat-If 1D Axis Sweep [{sweep['card_name']}] (axis={ax}, orig={orig_v}):")
        for pt in sweep["points"]:
            val = pt.get("value", pt.get("cost", 0))
            se_p = float(pt.get("se", 0.0)) * 100.0
            print(f"  {ax} {val}: Ablation Delta = {pt['ablation_delta']*100:+.1f}% (±{se_p:.1f}%)")

    out_html = Path(args.html)
    render_html(summary, out_html, args.title)
    print(f"\nHTML report generated: {out_html.resolve()}")


if __name__ == "__main__":
    main()
