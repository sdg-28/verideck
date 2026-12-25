# VeriDeck v3.0.3 Cross-Rules Benchmark & Balance Audit Report

- **MCTS Benchmark Config**: `40` games/ruleset, `80` IS-MCTS iters, `4` threads, seed `30301`
- **Full Audit Config**: `40` games/ruleset, `20` IS-MCTS iters, Red-Team PSRO `2` rounds

## 1. Hot-Path `SmallVector` + Same-Turn Subtree Reuse Performance (`>= 60` iters Trunk-Pruned Reuse)

| Ruleset | Mechanics | OFF (games/s) | ON (games/s) | Speedup | Hit Rate | Avg Reused Visits | A/B Strength WR (ON vs OFF, 95% CI) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Core Duel** | Standard Baseline | 82.2 | 86.2 | **1.05x** | 54.9% | 8.9 | 45.0% (`[35.2%, 54.8%]`) |
| **Hearthstone** | Auras + Secrets + Hero Power | 73.2 | 70.8 | **0.97x** | 54.7% | 7.0 | 67.5% (`[52.8%, 82.2%]`) |
| **Magic: The Gathering** | Auras + Counterspell + Keywords | 129.7 | 136.1 | **1.05x** | 45.0% | 9.0 | 47.5% (`[34.2%, 60.8%]`) |
| **Shadowverse** | Evolve Points + Tempo | 145.2 | 157.8 | **1.09x** | 58.1% | 9.6 | 52.5% (`[39.2%, 65.8%]`) |
| **Legends of Runeterra** | Spell Mana Bank + Keywords | 117.8 | 117.1 | **0.99x** | 0.0% | 0.0 | 50.0% (`[50.0%, 50.0%]`) |
| **Onmyoji Card** | Faction Constraints + Synergy | 81.9 | 89.0 | **1.09x** | 59.5% | 9.1 | 55.0% (`[42.9%, 67.1%]`) |
| **Genshin TCG** | Alternating Initiative + Discard | 58.8 | 61.7 | **1.05x** | 15.3% | 7.8 | 42.5% (`[31.8%, 53.2%]`) |
| **Yu-Gi-Oh! Speed Duel** | High-Tempo Traps + Direct Burst | 134.4 | 138.4 | **1.03x** | 34.1% | 11.1 | 35.0% (`[18.9%, 51.1%]`) |
| **Pokemon TCG** | Evolve + Energy Ramp + High HP | 57.4 | 58.2 | **1.01x** | 57.5% | 8.5 | 55.0% (`[45.2%, 64.8%]`) |
| **Aura Blitz (Snap-Inspired)** | 6-Turn Short Match + Aura Synergy | 129.7 | 141.2 | **1.09x** | 48.3% | 9.5 | 45.0% (`[32.9%, 57.1%]`) |

## 2. 10-Ruleset Cross-Game Balance & Red-Team PSRO Matrix

| Ruleset | P0 First-Player WR (95% Wilson CI) | Skill Gap (MCTS vs Rand) | Meta Entropy | MAP-Elites Cov | R0 Exploit | Residual Exploit | Red-Team Status | Audit Time |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: |
| **Core Duel** | 52.5% (`[37.5%, 67.1%]`) | 98.3% | 0.316 | 83.3% | 0.0% | 0.0% | `ROBUST_META` | 21.96s |
| **Hearthstone** | 62.5% (`[47.0%, 75.8%]`) | 100.0% | 0.863 | 100.0% | 0.0% | 0.0% | `ROBUST_META` | 28.80s |
| **Magic: The Gathering** | 62.5% (`[47.0%, 75.8%]`) | 98.3% | 0.645 | 100.0% | 11.7% | 11.7% | `ROBUST_META` | 12.07s |
| **Shadowverse** | 50.0% (`[35.2%, 64.8%]`) | 100.0% | 0.783 | 75.0% | 1.7% | 1.7% | `ROBUST_META` | 14.01s |
| **Legends of Runeterra** | 40.0% (`[26.3%, 55.4%]`) | 95.0% | 0.514 | 91.7% | 0.0% | 0.0% | `ROBUST_META` | 18.31s |
| **Onmyoji Card** | 32.5% (`[20.1%, 48.0%]`) | 100.0% | 0.695 | 65.0% | 3.3% | 3.3% | `ROBUST_META` | 22.23s |
| **Genshin TCG** | 57.5% (`[42.2%, 71.5%]`) | 86.7% | 0.762 | 50.0% | 10.0% | 10.0% | `ROBUST_META` | 26.40s |
| **Yu-Gi-Oh! Speed Duel** | 57.5% (`[42.2%, 71.5%]`) | 100.0% | 0.553 | 66.7% | 0.0% | 0.0% | `ROBUST_META` | 12.11s |
| **Pokemon TCG** | 37.5% (`[24.2%, 53.0%]`) | 98.3% | 0.474 | 66.7% | 11.7% | 11.7% | `ROBUST_META` | 23.84s |
| **Aura Blitz (Snap-Inspired)** | 67.5% (`[52.0%, 79.9%]`) | 98.3% | 0.843 | 66.7% | 3.3% | 3.3% | `ROBUST_META` | 13.85s |

> **Methodology & Statistical Power Note**:
> 1. In v3.0.3, same-turn subtree reuse activates at `iterations >= 60` (shallow trees `< 60` iters bypass caching/compaction with zero overhead). During compaction, leaf/zombie nodes with `old_v < 2` are pruned, surviving trunk nodes undergo mean-preserving half-decay with `avail_count = new_v`, and up to 25% iteration credit is applied — yielding **1.01x–1.09x** speedup on 8/9 hit-eligible rulesets (`mean 1.05x`) with neutral-to-positive A/B strength (`mean 49.5%`, Hearthstone `67.5%`).
> 2. With `40` games per ruleset (`20` CRN mirror pairs), the binomial 95% CI half-width around `50%` is `±15.5%` (MDE ≈ `+16%` at 80% power). For production release gates on subtle `3%–5%` balance shifts, run with `--audit-games 400+`.
