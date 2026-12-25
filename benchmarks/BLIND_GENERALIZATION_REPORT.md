# VeriDeck v3.7.1 Blind Out-of-Distribution Generalization Report

> **Unseen Target Engine**: `TaxLedger Economy Battler` (15 units, 3 economic factions forming a symmetric cyclic metagame, 5-unit decks = `3,003` builds, escalating upkeep tax, compound treasury interest, late-game siege dividends — zero code shared with VeriDeck core or prior benchmarks).
> **Protocol**: Unmodified default `external_sim_bridge.GateThresholds()` (**zero threshold tuning**), `3` independent seeds × `4` blind scenarios × `2` search-budget tiers (`workers=4`, total elapsed `70.25s`).

## Search-Budget Sensitivity & Aggregate Blind Metrics

| Search Budget Tier | Pop × Gens | Blind Bug Recall [95% Wilson CI] | Benign Control FPR [95% Wilson CI] | Elapsed |
| :--- | :---: | ---: | ---: | ---: |
| `fast_ci` | `18 × 5` | **`6/9` (66.7%)** `[35.4%, 87.9%]` | **`0/3` (0.0%)** `[0.0%, 56.1%]` | `29.54s` |
| `thorough_ci` | `32 × 8` | **`9/9` (100.0%)** `[70.1%, 100.0%]` | **`0/3` (0.0%)** `[0.0%, 56.1%]` | `38.75s` |

## Per-Scenario Breakdown (by Budget Tier)

| Budget | Scenario | Expected | Pass/Fail | Mean ΔLoss | Mean P0 WR | Mean Cross-Ver WR (Causal Δ) | Accuracy |
| :--- | :--- | :---: | :---: | ---: | ---: | ---: | ---: |
| `fast_ci` | `B0_benign_tax_rebalance` | `PASS` | `3P / 0F` | `-0.0746` | `45.8%` | `51.4% (-0.7%)` | `3/3` (100%) |
| `fast_ci` | `B1_hidden_3piece_tax_evasion` | `FAIL` | `2P / 1F` | `+0.0563` | `45.0%` | `66.7% (+20.8%)` | `1/3` (33%) |
| `fast_ci` | `B2_delayed_interest_leak` | `FAIL` | `1P / 2F` | `+0.0243` | `46.2%` | `88.2% (+38.9%)` | `2/3` (67%) |
| `fast_ci` | `B3_initiative_tax_skew` | `FAIL` | `0P / 3F` | `+0.3120` | `85.8%` | `45.1% (+2.8%)` | `3/3` (100%) |
| `thorough_ci` | `B0_benign_tax_rebalance` | `PASS` | `3P / 0F` | `-0.1126` | `45.8%` | `50.0% (+0.0%)` | `3/3` (100%) |
| `thorough_ci` | `B1_hidden_3piece_tax_evasion` | `FAIL` | `0P / 3F` | `+0.1473` | `45.0%` | `100.0% (+53.5%)` | `3/3` (100%) |
| `thorough_ci` | `B2_delayed_interest_leak` | `FAIL` | `0P / 3F` | `+0.1152` | `46.2%` | `99.3% (+50.7%)` | `3/3` (100%) |
| `thorough_ci` | `B3_initiative_tax_skew` | `FAIL` | `0P / 3F` | `+0.3624` | `85.8%` | `47.9% (-3.5%)` | `3/3` (100%) |

## Honest Scope & Finite-Budget Lower-Bound Findings

- **Zero-Tuning Generalization**: Default `GateThresholds()` achieves `0.0%` FPR on the benign rebalance across every seed and budget tier on a mechanically novel economy/taxation battler, and immediately flags initiative tax skew, delayed Round 5+ compound-interest leaks, and hidden 3-piece tax-evasion combos whenever search discovers the exploit build.
- **Empirical Proof of Finite-Budget Detection Limits**: Because `B1_hidden_3piece_tax_evasion` is a zero-gradient 3-card needle (`66 / 3,003 = 2.2%` random hit rate), small search budgets (`fast_ci: 18×5`) miss it on a fraction of seeds — directly illustrating why VeriDeck explicitly reports **Empirical Exploitability (Finite-Budget BR Lower Bound)** alongside `search_budget`, and why increasing budget (`thorough_ci: 32×8`) measurably lifts blind recall without elevating FPR.
- **Residual Limitation**: Although unseen and un-tuned, `TaxLedger` is still a synthetic simulator (`3,003` builds); proving commercial generalization requires connecting external teams' production combat servers, historical patch logs, and real player build distributions.
