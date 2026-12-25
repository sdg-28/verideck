# VeriDeck v3.7.0 Multi-Seed Gate Calibration & Component Ablation Report

- **Design**: Strictly paired CRN ablation across **5 independent random seeds** × **6 scenarios** (`4` planted bugs + `2` clean controls = `30` runs per variant, **`120` total gate evaluations** in `49.01s`, `workers=4`).
- **Engines Tested**: Compiled standalone C++20 2D Tactical Arena (`verideck_cpp_arena_demo`) + Two-Lane LoCM-1.2 Headless Card Server (`examples/locm_stdio_server.py`).

## 1. Overall Recall & False Positive Rate Calibration (95% Wilson CI)

| Gate Variant | Bug Recall (TPR) | 95% Wilson CI | Control FPR | 95% Wilson CI |
| :--- | ---: | :---: | ---: | :---: |
| Intra-Version Only (No Cross-Version) | 7/20 (35.0%) | `[18.1%, 56.7%]` | 0/10 (0.0%) | `[0.0%, 27.8%]` |
| Cross-Version (Mirror Allowed, No Archive) | 18/20 (90.0%) | `[69.9%, 97.2%]` | 0/10 (0.0%) | `[0.0%, 27.8%]` |
| Non-Mirror CV (Diff-Only Stage-2a, No Archive) | 18/20 (90.0%) | `[69.9%, 97.2%]` | 0/10 (0.0%) | `[0.0%, 27.8%]` |
| **VeriDeck v3.7.0 Full Gate (Non-Mirror + Conjunction + Archive)** | **19/20 (95.0%)** | `[76.4%, 99.1%]` | **0/10 (0.0%)** | `[0.0%, 27.8%]` |

## 2. Per-Scenario Flag Rate Breakdown (Flagged / Seeds)

| Scenario | Type | V0_IntraOnly | V1_CV_Mirror | V2_CV_DiffOnly | V3_VeriDeck_Full |
| :--- | :---: | ---: | ---: | ---: | ---: |
| `cpp_clean` (C++20 Arena: Clean Control) | CTRL | 0/5 | 0/5 | 0/5 | 0/5 |
| `cpp_synergy` (C++20 Arena: Mirror-Collapse Synergy (2.35x)) | BUG | 1/5 | 5/5 | 5/5 | 5/5 |
| `cpp_seat_skew` (C++20 Arena: First-Player Skew (+0.35)) | BUG | 5/5 | 5/5 | 5/5 | 5/5 |
| `locm_clean` (LoCM-1.2: Benign Minor Buff (+1 HP Guard)) | CTRL | 0/5 | 0/5 | 0/5 | 0/5 |
| `locm_item` (LoCM-1.2: Green-Item Snowball) | BUG | 1/5 | 5/5 | 5/5 | 4/5 |
| `locm_burn` (LoCM-1.2: Niche Blue-Item Burn OTK) | BUG | 0/5 | 3/5 | 3/5 | 5/5 |

## 3. Paper-Ready LaTeX Table

```latex
\begin{table}[t]
\centering
\caption{Paired multi-seed gate component ablation across 6 scenarios and 5 independent seeds (20 bug trials, 10 control trials).}
\label{tab:verideck-gate-ablation}
\begin{tabular}{lcccc}
\toprule
Gate Variant & Recall (TPR) & 95\% CI & FPR & 95\% CI \\
\midrule
Intra-Version Only (No Cross-Version) & 35.0\% (7/20) & [18.1\%, 56.7\%] & 0.0\% (0/10) & [0.0\%, 27.8\%] \\
Cross-Version (Mirror Allowed, No Archive) & 90.0\% (18/20) & [69.9\%, 97.2\%] & 0.0\% (0/10) & [0.0\%, 27.8\%] \\
Non-Mirror CV (Diff-Only Stage-2a, No Archive) & 90.0\% (18/20) & [69.9\%, 97.2\%] & 0.0\% (0/10) & [0.0\%, 27.8\%] \\
VeriDeck v3.7.0 Full Gate (Non-Mirror + Conjunction + Archive) & 95.0\% (19/20) & [76.4\%, 99.1\%] & 0.0\% (0/10) & [0.0\%, 27.8\%] \\
\bottomrule
\end{tabular}
\end{table}
```
