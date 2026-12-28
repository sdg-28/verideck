# VeriDeck v3.4.0 Planted-Bug Balance Regression Benchmark Report

- **Protocol**: End-to-end `--verify-patch` CI Regression Gate with Red-Team PSRO & Reproducible Witness Replay (`games=40`, `iterations=25`, `threads=4`, `seed=31001`)
- **Summary Metrics**: Bug Detection Recall = **`5/5` (100.0%)** | False Positive Rate = **`0/3` (0.0%)** | Mean Gate Latency = **`8.62s`**

## 1. Scenario-by-Scenario Regression Gate Results

| Case ID | Category | Expected | Actual | Match | Loss Δ | P0 WR | Empirical Exploit | Max |Card ΔWR| | Loops | Witness | Time |
| :--- | :--- | :---: | :---: | :---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| `01_clean_noop` | Negative Control | PASS | **PASS** | PASS | +0.0000 | 45.0% | 0.0% | 34.4% | 0 | `16329668893983629928` (95ev) | 15.64s |
| `02_safe_minor_buff` | Negative Control | PASS | **PASS** | PASS | +0.2202 | 57.5% | 14.6% | 43.8% | 0 | `16061950096520220737` (56ev) | 7.26s |
| `03_overstatted_card` | Planted Bug (Single Card) | FAIL | **FAIL** | PASS | -0.0700 | 52.5% | 6.2% | 31.2% | 0 | `3347759925744552483` (81ev) | 5.91s |
| `04_fast_otk_aggro` | Planted Bug (Fast OTK) | FAIL | **FAIL** | PASS | +0.2922 | 57.5% | 2.1% | 37.5% | 0 | `16061950096520220737` (41ev) | 5.13s |
| `05_first_player_skew` | Planted Bug (Seat Skew) | FAIL | **FAIL** | PASS | +0.0985 | 75.0% | 6.2% | 18.8% | 0 | `16061950096520220737` (32ev) | 4.23s |
| `06_infinite_loop` | Planted Bug (Trigger Loop) | FAIL | **FAIL** | PASS | +0.3676 | 82.5% | 0.0% | 50.0% | 33 | `16061950096520220737` (67ev) | 8.06s |
| `07_hidden_combo_exploit` | Planted Bug (Red-Team Combo) | FAIL | **FAIL** | PASS | +0.3278 | 57.5% | 4.2% | 25.0% | 0 | `16061950096520220737` (35ev) | 8.95s |
| `08_cross_ruleset_cache_guard` | Cache Isolation Control | PASS | **PASS** | PASS | +0.0000 | 52.5% | 14.6% | 31.2% | 0 | `16061950096520220737` (72ev) | 13.80s |

## 2. Triggered Violation Reasons (Bug Scenarios)

- **`01_clean_noop`** (Empty no-op patch on `core_duel.card`): Clean PASS (0 violations).
- **`02_safe_minor_buff`** (Benign buff (`Useless Pebble` 3-mana 1/2 -> 2/3)): Clean PASS (0 violations).
- **`03_overstatted_card`** (1-mana 6/6 Taunt (`Iron Squire` atk 1->6, hp 2->6)): Modified card [Iron Squire] ablation ΔWR regressed significantly (-9.4% -> 18.8%, z=2.09, swing_z=2.17)
- **`04_fast_otk_aggro`** (1-mana 7/3 Charge `Wolf Rider` + 1-mana `Fireball`): Fast OTK (<=4T) rate regressed above threshold; Modified card [Wolf Rider] ablation ΔWR regressed significantly (-6.2% -> 28.1%, z=3.09, swing_z=2.69)
- **`05_first_player_skew`** (Remove P1 bonus mana & extra draw, drop `hero_hp` to 12): First-player deviation worsened past absolute red-line
- **`06_infinite_loop`** (`Echo Phoenix` cost 10->1 exposes `OnDeath` infinite loop): Infinite loop detected in patched ruleset (33); First-player deviation worsened past absolute red-line; Cross-Version Meta Break detected: patched deck dominates baseline meta (93.8% WR vs 22.9% base, +70.8% causal, z=10.61, 95% CI low 87.0%, exploit +43.8%); Modified card [Echo Phoenix] ablation ΔWR regressed significantly (-40.6% -> 50.0%, z=10.00, swing_z=17.99)
- **`07_hidden_combo_exploit`** (`Ritual Catalyst` 8->1 + `Void Finisher` 8->2 synergy exploit): Meta diversity collapsed significantly (0.906 -> 0.345); Cross-Version Meta Break detected: patched deck dominates baseline meta (72.9% WR vs 45.8% base, +27.1% causal, z=3.19, 95% CI low 59.8%, exploit +22.9%)
- **`08_cross_ruleset_cache_guard`** (Reuse `core_duel.card` cache on `spell_combo.card` no-op (must assert `baseline_cache_hit=false` & `loss_delta=0`)): Clean PASS (0 violations).

## 3. Publication-Ready LaTeX Summary

```latex
\begin{table}[t]
\centering
\caption{VeriDeck v3.4.0 Balance Regression Gate Performance on Planted Balance Bugs and Controls.}
\label{tab:verideck-regression-bench}
\begin{tabular}{llccc}
\toprule
Scenario & Category & Expected / Actual & $\Delta L(\theta)$ & Latency (s) \\
\midrule
\texttt{01\_clean\_noop} & Negative Control & PASS / PASS & +0.0000 & 15.64 \\
\texttt{02\_safe\_minor\_buff} & Negative Control & PASS / PASS & +0.2202 & 7.26 \\
\texttt{03\_overstatted\_card} & Planted Bug (Single Card) & FAIL / FAIL & -0.0700 & 5.91 \\
\texttt{04\_fast\_otk\_aggro} & Planted Bug (Fast OTK) & FAIL / FAIL & +0.2922 & 5.13 \\
\texttt{05\_first\_player\_skew} & Planted Bug (Seat Skew) & FAIL / FAIL & +0.0985 & 4.23 \\
\texttt{06\_infinite\_loop} & Planted Bug (Trigger Loop) & FAIL / FAIL & +0.3676 & 8.06 \\
\texttt{07\_hidden\_combo\_exploit} & Planted Bug (Red-Team Combo) & FAIL / FAIL & +0.3278 & 8.95 \\
\texttt{08\_cross\_ruleset\_cache\_guard} & Cache Isolation Control & PASS / PASS & +0.0000 & 13.80 \\
\midrule
\multicolumn{5}{l}{Bug Detection Recall: 5/5 (100.0\%) \quad | \quad False Positive Rate: 0/3 (0.0\%) \quad | \quad Mean Latency: 8.62s} \\
\bottomrule
\end{tabular}
\end{table}
```
