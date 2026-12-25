# VeriDeck v3.0.2 External Telemetry & Statistical Estimator Benchmark

> **Solver Provenance**: All metrics below are computed directly by VeriDeck's production solvers in `python/analyze_report.py` (`solve_home_advantage_bt_mm_py`, `shrink_payoff_matrix_seat_balanced_eb_py`, and `solve_alpha_rank_py`).

## 1. Synthetic LoCM-Style Telemetry (`examples/locm_archetype_matches.csv` — Synthetic Benchmark Sample, Not Official Competition Logs)

- **Matches Analyzed**: `180`
- **Raw First-Player Win Rate**: `61.7%`
- **Deconfounded BT-MM First-Player Odds**: $\hat{\gamma} = 1.930\times$ (implied mirror P0 WR `65.9%`)

| Archetype | Games | Naive WR | Seat-Balanced EB Matrix Mean | BT-MM $\hat{\pi}$ | BT-MM Implied WR | $\alpha$-Rank |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Lethal_Tempo | 68 | 83.8% | 85.1% | 5.107 | 83.6% | 100.0% |
| Aggro_Charge | 70 | 57.1% | 60.4% | 1.541 | 60.6% | 0.0% |
| Midrange_Drain | 62 | 50.0% | 53.6% | 1.179 | 54.1% | 0.0% |
| Ramp_Breakthrough | 56 | 37.5% | 45.9% | 0.884 | 46.9% | 0.0% |
| Control_Guard | 68 | 41.2% | 44.8% | 0.817 | 45.0% | 0.0% |
| Ward_Value | 36 | 8.3% | 10.1% | 0.149 | 13.0% | 0.0% |

## 2. Controlled Seat-Confounding Stress Benchmark (20 Monte Carlo Trials, 160 Matches/Trial)

True latent strengths $\theta^* \in [-1.2, +1.2]$, true first-player odds $\gamma^* = 2.117\times$ (`67.9%` mirror P0 WR), with severe seat confounding (weaker archetypes assigned P0 78% of the time).

| Estimator (Real `analyze_report.py` Solvers) | Round-Robin WR RMSE (Lower is Better) | Pairwise Matrix RMSE (Lower is Better) | Rank Recovery Spearman $\rho$ (Higher is Better) |
| :--- | ---: | ---: | ---: |
| Naive Raw Win Rate / Empirical Matrix | 9.01% | 23.21% | 0.845 |
| Seat-Balanced Empirical Bayes (`shrink_payoff_matrix_seat_balanced_eb_py`) | 6.67% | 12.58% | 0.930 |
| **Home-Advantage Bradley-Terry MM (`solve_home_advantage_bt_mm_py`)** | **6.20%** | **8.42%** | **0.935** |

- **BT-MM Mirror First-Player WR Recovery MAE**: `3.07%`
- **RMSE Reduction vs Naive WR (BT-MM)**: `31.2%`
