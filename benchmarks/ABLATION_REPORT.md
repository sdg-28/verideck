# VeriDeck v3.0.2 ISMCTS Component Ablation Report

- **Protocol**: Paired Common Random Numbers (CRN), seat-swapped A/B matches (`Full ISMCTS` vs ablated variant)
- **Budget**: `40` games per variant (`20` paired deck-seed trials), `25` ISMCTS iterations/move, `4` threads, base seed `30001` across `6` heterogeneous games
- **Interpretation**: `Full WR > 50%` indicates the removed component contributes positive playing strength; `Time Ratio > 1.00x` indicates `Full ISMCTS` is faster than the ablated variant.
- **Empirical Scope Note**: At low CCG search budgets (`25` iters/move), Tactical Rollout + 1-Ply DSL Prior is the dominant strength driver (`80.8%` mean WR, $d=+1.34$). Root-protected RAVE/GRAVE (`node_idx > 0`, `rave_bias=0.50`) and `<60` iters zero-overhead cold-start Subtree Reuse bypass (active trunk-pruned half-decay reuse activates at `>=60` iters; see `BENCHMARK_REPORT.md` Table 1) remain statistically neutral (`48.3%` and `48.8%`, all cross-game means within noise), avoiding the order-sensitivity regressions seen with naive root AMAF or low-budget deduction.

## 1. Cross-Ruleset Summary (Mean Across 6 Heterogeneous Games)

| Ablated Variant (Full vs Variant) | Mean Full WR | Mean Paired z | Mean Cohen's d | Mean Time Ratio (Var/Full) |
| :--- | ---: | ---: | ---: | ---: |
| w/o Tactical Rollout | **80.8%** | +5.97 | +1.34 | 1.05x |
| w/o RAVE/GRAVE | **48.3%** | -0.26 | -0.06 | 1.02x |
| w/o Belief Determinization | **49.2%** | -0.25 | -0.06 | 0.90x |
| w/o Subtree Reuse | **48.8%** | -0.19 | -0.04 | 1.01x |
| Vanilla ISMCTS (All 4 OFF) | **80.4%** | +5.96 | +1.33 | 0.98x |

## 2. Per-Ruleset Paired CRN Breakdown

### Core Duel (`rules/core_duel.card`)

| Variant | Full WR (95% Paired CI) | Paired SE | z-score | Cohen's d | W/D/L | Time Ratio |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: |
| w/o Tactical Rollout | 70.0% [56.9%, 83.1%] | 6.69% | +2.99 | +0.67 | 28/0/12 | 0.98x |
| w/o RAVE/GRAVE | 50.0% [39.9%, 60.1%] | 5.13% | +0.00 | +0.00 | 20/0/20 | 0.89x |
| w/o Belief Determinization | 47.5% [38.9%, 56.1%] | 4.41% | -0.57 | -0.13 | 19/0/21 | 0.96x |
| w/o Subtree Reuse | 52.5% [41.3%, 63.7%] | 5.71% | +0.44 | +0.10 | 21/0/19 | 0.98x |
| Vanilla ISMCTS (All 4 OFF) | 62.5% [50.4%, 74.6%] | 6.15% | +2.03 | +0.45 | 25/0/15 | 0.79x |

### Hearthstone (`rules/experiments/exp_hearthstone.card`)

| Variant | Full WR (95% Paired CI) | Paired SE | z-score | Cohen's d | W/D/L | Time Ratio |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: |
| w/o Tactical Rollout | 90.0% [81.0%, 99.0%] | 4.59% | +8.72 | +1.95 | 36/0/4 | 1.03x |
| w/o RAVE/GRAVE | 52.5% [37.5%, 67.5%] | 7.67% | +0.33 | +0.07 | 21/0/19 | 0.96x |
| w/o Belief Determinization | 57.5% [46.8%, 68.2%] | 5.47% | +1.37 | +0.31 | 23/0/17 | 0.95x |
| w/o Subtree Reuse | 45.0% [35.2%, 54.8%] | 5.00% | -1.00 | -0.22 | 18/0/22 | 1.02x |
| Vanilla ISMCTS (All 4 OFF) | 92.5% [84.5%, 100.0%] | 4.10% | +10.38 | +2.32 | 37/0/3 | 0.85x |

### Magic: The Gathering (`rules/experiments/exp_mtg.card`)

| Variant | Full WR (95% Paired CI) | Paired SE | z-score | Cohen's d | W/D/L | Time Ratio |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: |
| w/o Tactical Rollout | 85.0% [74.7%, 95.3%] | 5.26% | +6.66 | +1.49 | 34/0/6 | 1.22x |
| w/o RAVE/GRAVE | 52.5% [43.9%, 61.1%] | 4.41% | +0.57 | +0.13 | 21/0/19 | 0.78x |
| w/o Belief Determinization | 37.5% [27.8%, 47.2%] | 4.97% | -2.52 | -0.56 | 15/0/25 | 0.98x |
| w/o Subtree Reuse | 47.5% [36.3%, 58.7%] | 5.71% | -0.44 | -0.10 | 19/0/21 | 0.97x |
| Vanilla ISMCTS (All 4 OFF) | 82.5% [71.8%, 93.2%] | 5.47% | +5.94 | +1.33 | 33/0/7 | 1.15x |

### Yu-Gi-Oh! Speed Duel (`rules/experiments/exp_yugioh_speed.card`)

| Variant | Full WR (95% Paired CI) | Paired SE | z-score | Cohen's d | W/D/L | Time Ratio |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: |
| w/o Tactical Rollout | 72.5% [61.3%, 83.7%] | 5.71% | +3.94 | +0.88 | 29/0/11 | 0.91x |
| w/o RAVE/GRAVE | 37.5% [25.4%, 49.6%] | 6.15% | -2.03 | -0.45 | 15/0/25 | 1.00x |
| w/o Belief Determinization | 50.0% [37.7%, 62.3%] | 6.28% | +0.00 | +0.00 | 20/0/20 | 0.81x |
| w/o Subtree Reuse | 47.5% [32.5%, 62.5%] | 7.67% | -0.33 | -0.07 | 19/0/21 | 1.26x |
| Vanilla ISMCTS (All 4 OFF) | 77.5% [66.3%, 88.7%] | 5.71% | +4.82 | +1.08 | 31/0/9 | 1.14x |

### Pokemon TCG (`rules/experiments/exp_pokemon_tcg.card`)

| Variant | Full WR (95% Paired CI) | Paired SE | z-score | Cohen's d | W/D/L | Time Ratio |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: |
| w/o Tactical Rollout | 77.5% [66.3%, 88.7%] | 5.71% | +4.82 | +1.08 | 31/0/9 | 0.99x |
| w/o RAVE/GRAVE | 47.5% [36.3%, 58.7%] | 5.71% | -0.44 | -0.10 | 19/0/21 | 1.06x |
| w/o Belief Determinization | 57.5% [42.8%, 72.2%] | 7.50% | +1.00 | +0.22 | 23/0/17 | 0.90x |
| w/o Subtree Reuse | 45.0% [32.9%, 57.1%] | 6.18% | -0.81 | -0.18 | 18/0/22 | 0.96x |
| Vanilla ISMCTS (All 4 OFF) | 85.0% [74.7%, 95.3%] | 5.26% | +6.66 | +1.49 | 34/0/6 | 0.89x |

### Aura Blitz (Snap-Inspired) (`rules/experiments/exp_marvel_snap.card`)

| Variant | Full WR (95% Paired CI) | Paired SE | z-score | Cohen's d | W/D/L | Time Ratio |
| :--- | ---: | ---: | ---: | ---: | :---: | ---: |
| w/o Tactical Rollout | 90.0% [81.0%, 99.0%] | 4.59% | +8.72 | +1.95 | 36/0/4 | 1.16x |
| w/o RAVE/GRAVE | 50.0% [39.9%, 60.1%] | 5.13% | +0.00 | +0.00 | 20/0/20 | 1.42x |
| w/o Belief Determinization | 45.0% [32.9%, 57.1%] | 6.18% | -0.81 | -0.18 | 18/0/22 | 0.80x |
| w/o Subtree Reuse | 55.0% [45.2%, 64.8%] | 5.00% | +1.00 | +0.22 | 22/0/18 | 0.84x |
| Vanilla ISMCTS (All 4 OFF) | 82.5% [71.8%, 93.2%] | 5.47% | +5.94 | +1.33 | 33/0/7 | 1.06x |

## 3. Publication-Ready LaTeX Table

```latex
\begin{table}[t]
\centering
\caption{Paired CRN Component Ablation of VeriDeck v3.0.2 ISMCTS across 6 Heterogeneous Card Game Rulesets.}
\label{tab:verideck-ablation}
\begin{tabular}{lcccc}
\toprule
Ablated Variant (Full vs.\ Variant) & Mean Full WR & Mean $z$ & Mean $d$ & Time Ratio \\
\midrule
w/o Tactical Rollout & 80.8\% & +5.97 & +1.34 & 1.05$\times$ \\
w/o RAVE/GRAVE & 48.3\% & -0.26 & -0.06 & 1.02$\times$ \\
w/o Belief Determinization & 49.2\% & -0.25 & -0.06 & 0.90$\times$ \\
w/o Subtree Reuse & 48.8\% & -0.19 & -0.04 & 1.01$\times$ \\
Vanilla ISMCTS (All 4 OFF) & 80.4\% & +5.96 & +1.33 & 0.98$\times$ \\
\bottomrule
\end{tabular}
\end{table}
```
