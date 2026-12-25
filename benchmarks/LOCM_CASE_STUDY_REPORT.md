# VeriDeck v3.5.0 External Two-Lane LoCM-1.2 Case Study Benchmark

- **Protocol**: Cross-language persistent JSON-Lines `SubprocessSimPool` (`workers=4`) driving an external Two-Lane LoCM-1.2 combat server (`examples/locm_stdio_server.py`, 2 lanes, 6 keywords `B/C/D/G/L/W`, Green/Red/Blue items, 24-card pool, 10-slot decks with up to 2 copies) with **zero changes to VeriDeck's core**.
- **Summary**: Bug Recall = **3/3 (100.0%)** | Control FPR = **0/1 (0.0%)** | Total Wall Time = **`13.62s`** (`workers=4`)

| Scenario | Expected | Actual | Match | Cross-Ver WR vs Base | Causal ΔWR ($z$) | Meta Entropy | Witness Turns | Time |
| :--- | :---: | :---: | :---: | ---: | ---: | ---: | ---: | ---: |
| `clean_patch` (Control: Iron Sentinel +1 HP (2/5 -> 2/6 Guard)) | PASS | **PASS** | PASS | 58.3% vs 62.5% | -4.2% (z=-0.53) | 0.51->0.27 | 11T | 1.78s |
| `broken_item` (Bug 1: Vampiric Steel Green Item Snowball (4->1 cost, +4/+3 BCDW)) | FAIL | **FAIL** | PASS | 87.5% vs 25.0% | +62.5% (z=7.71) | 0.73->0.22 | 8T | 1.65s |
| `broken_guard` (Bug 2: Valkyrie Guard Wall Regression (4->2 cost, 4/8 DGLW)) | FAIL | **FAIL** | PASS | 97.9% vs 25.0% | +72.9% (z=12.15) | 0.22->0.37 | 9T | 1.76s |
| `broken_burn` (Bug 3: Arcane Flare Blue-Item Burn OTK (2->1 cost, -4/-6 + draw)) | FAIL | **FAIL** | PASS | 83.3% vs 50.0% | +33.3% (z=4.00) | 0.80->0.41 | 6T | 1.33s |

## Publication-Ready LaTeX Table

```latex
\begin{table}[t]
\centering
\caption{VeriDeck v3.5.0 Zero-Core-Modification External Case Study on a Two-Lane LoCM-1.2 Headless Server via JSON-Stdio.}
\label{tab:verideck-locm-case-study}
\begin{tabular}{lccccc}
\toprule
Scenario & Expected & Verdict & Cross-Ver WR & Causal $\Delta$ ($z$) & Time \\
\midrule
\texttt{clean\_patch} & PASS & PASS & 58.3\% vs 62.5\% & -4.2\% (-0.53) & 1.78s \\
\texttt{broken\_item} & FAIL & FAIL & 87.5\% vs 25.0\% & +62.5\% (7.71) & 1.65s \\
\texttt{broken\_guard} & FAIL & FAIL & 97.9\% vs 25.0\% & +72.9\% (12.15) & 1.76s \\
\texttt{broken\_burn} & FAIL & FAIL & 83.3\% vs 50.0\% & +33.3\% (4.00) & 1.33s \\
\bottomrule
\end{tabular}
\end{table}
```
