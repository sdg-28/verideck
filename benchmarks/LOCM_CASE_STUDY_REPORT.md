# VeriDeck v3.5.0 External Two-Lane LoCM-1.2 Case Study Benchmark

- **Protocol**: Cross-language persistent JSON-Lines `SubprocessSimPool` (`workers=2`) driving an external Two-Lane LoCM-1.2 combat server (`examples/locm_stdio_server.py`, 2 lanes, 6 keywords `B/C/D/G/L/W`, Green/Red/Blue items, 24-card pool, 10-slot decks with up to 2 copies) with **zero changes to VeriDeck's core**.
- **Summary**: Bug Recall = **3/3 (100.0%)** | Control FPR = **0/1 (0.0%)** | Total Wall Time = **`14.11s`** (`workers=2`)

| Scenario | Expected | Actual | Match | Cross-Ver WR vs Base | Causal ΔWR ($z$) | Meta Entropy | Witness Turns | Time |
| :--- | :---: | :---: | :---: | ---: | ---: | ---: | ---: | ---: |
| `clean_patch` (Control: Iron Sentinel +1 HP (2/5 -> 2/6 Guard)) | PASS | **PASS** | PASS | 58.3% vs 52.1% | +6.2% (z=1.37) | 0.51->0.27 | 11T | 2.99s |
| `broken_item` (Bug 1: Vampiric Steel Green Item Snowball (4->1 cost, +4/+3 BCDW)) | FAIL | **FAIL** | PASS | 87.5% vs 25.0% | +62.5% (z=7.71) | 0.73->0.22 | 8T | 2.69s |
| `broken_guard` (Bug 2: Valkyrie Guard Wall Regression (4->2 cost, 4/8 DGLW)) | FAIL | **FAIL** | PASS | 95.8% vs 29.2% | +66.7% (z=9.31) | 0.22->0.37 | 9T | 2.78s |
| `broken_burn` (Bug 3: Arcane Flare Blue-Item Burn OTK (2->1 cost, -4/-6 + draw)) | FAIL | **FAIL** | PASS | 85.4% vs 39.6% | +45.8% (z=6.87) | 0.80->0.41 | 6T | 2.08s |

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
\texttt{clean\_patch} & PASS & PASS & 58.3\% vs 52.1\% & +6.2\% (1.37) & 2.99s \\
\texttt{broken\_item} & FAIL & FAIL & 87.5\% vs 25.0\% & +62.5\% (7.71) & 2.69s \\
\texttt{broken\_guard} & FAIL & FAIL & 95.8\% vs 29.2\% & +66.7\% (9.31) & 2.78s \\
\texttt{broken\_burn} & FAIL & FAIL & 85.4\% vs 39.6\% & +45.8\% (6.87) & 2.08s \\
\bottomrule
\end{tabular}
\end{table}
```
