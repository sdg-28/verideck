# VeriDeck v3.8.0 Multi-Genre 30-Scenario Blind Generalization & Budget-Curve Report

> **Independent Unseen Game Genres (`3`)**: `TaxLedger` (Economy/Taxation, `3,003` builds), `HexDraft` (Tactical Squad Skirmisher, `1,820` builds), `BidCraft` (Sealed-Bid Trick-Taking Auction, `8,568` builds).
> **Blindness Protocol**: `30` opaque scenarios (`24` bugs across `8` distinct mechanisms + `6` benign controls), zero label exposure to VeriDeck, unmodified default `GateThresholds()` (**zero threshold tuning**), `workers=4`, total elapsed `163.10s`.

## 1. Aggregate 30-Scenario Blind Matrix (`fast_ci` vs `adaptive` vs `thorough`)

| Mode / Tier | Blind Bug Recall [95% Wilson CI] | Benign FPR [95% Wilson CI] | Mean Latency | Escalation Rate | Budget Metadata | Replayable Fails |
| :--- | ---: | ---: | ---: | ---: | :---: | :---: |
| **`fast_ci`** | **`23/24` (95.8%)** `[79.8%, 99.3%]` | **`0/6` (0.0%)** `[0.0%, 39.0%]` | `0.45s` | — | `30/30` | `23/23` |
| **`adaptive`** | **`24/24` (100.0%)** `[86.2%, 100.0%]` | **`0/6` (0.0%)** `[0.0%, 39.0%]` | `0.65s` | `5/30` (17%) | `30/30` | `24/24` |
| **`thorough`** | **`23/24` (95.8%)** `[79.8%, 99.3%]` | **`0/6` (0.0%)** `[0.0%, 39.0%]` | `1.09s` | — | `30/30` | `23/23` |

## 2. Per-Genre Breakdown (`adaptive` 2-Stage CI Gate)

| Genre | Mechanics | Bug Recall | Benign FPR | Mean Latency | Escalations |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `taxledger` | Upkeep tax + compound interest (`3,003` builds) | `8/8` (100.0%) | `0/2` (0.0%) | `0.61s` | `2/10` |
| `hexdraft` | 4-role tactical squad skirmisher (`1,820` builds) | `8/8` (100.0%) | `0/2` (0.0%) | `0.92s` | `3/10` |
| `bidcraft` | Sealed-bid trump auction (`8,568` builds) | `8/8` (100.0%) | `0/2` (0.0%) | `0.42s` | `0/10` |

## 3. 5-Tier Search-Budget Curve (12-Case Cross-Genre Stratified Panel)

| Budget Tier | Pop × Gens | Hold-out Games | Scout Builds | Recall (`9` bugs) | FPR (`3` controls) | Mean Latency |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: |
| `tiny` | `12 × 3` | `16` | `12` | `8/9` (88.9%) | `0/3` (0.0%) | `0.18s` |
| `fast_ci` | `18 × 5` | `32` | `48` | `8/9` (88.9%) | `0/3` (0.0%) | `0.45s` |
| `standard` | `24 × 6` | `32` | `72` | `8/9` (88.9%) | `0/3` (0.0%) | `0.69s` |
| `thorough` | `32 × 8` | `32` | `112` | `9/9` (100.0%) | `0/3` (0.0%) | `1.13s` |
| `research` | `44 × 10` | `48` | `160` | `9/9` (100.0%) | `0/3` (0.0%) | `2.07s` |

## 4. Per-Scenario Miss Audit (`fast_ci` / `adaptive` / `thorough`)

| Case | Genre | Imbalance Mechanism | Expected | `fast_ci` | `adaptive` | `thorough` |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `BLIND_01` | `taxledger` | `clean_noop` | `PASS` | ✅ `PASS` | ✅ `PASS` (ESC) | ✅ `PASS` |
| `BLIND_02` | `taxledger` | `benign_rebalance` | `PASS` | ✅ `PASS` | ✅ `PASS` (ESC) | ✅ `PASS` |
| `BLIND_03` | `taxledger` | `single_unit_op` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_04` | `taxledger` | `hidden_combo_2piece` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ❌ `PASS` |
| `BLIND_05` | `taxledger` | `low_freq_combo_3piece` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_06` | `taxledger` | `delayed_lategame_leak` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_07` | `taxledger` | `initiative_seat_skew` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_08` | `taxledger` | `counterfactual_meta_break` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_09` | `taxledger` | `fast_otk_collapse` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_10` | `taxledger` | `non_transitive_collapse` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_11` | `hexdraft` | `clean_noop` | `PASS` | ✅ `PASS` | ✅ `PASS` (ESC) | ✅ `PASS` |
| `BLIND_12` | `hexdraft` | `benign_rebalance` | `PASS` | ✅ `PASS` | ✅ `PASS` (ESC) | ✅ `PASS` |
| `BLIND_13` | `hexdraft` | `single_unit_op` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_14` | `hexdraft` | `hidden_combo_2piece` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_15` | `hexdraft` | `low_freq_combo_3piece` | `FAIL` | ❌ `PASS` | ✅ `FAIL` (ESC) | ✅ `FAIL` |
| `BLIND_16` | `hexdraft` | `delayed_lategame_leak` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_17` | `hexdraft` | `initiative_seat_skew` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_18` | `hexdraft` | `counterfactual_meta_break` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_19` | `hexdraft` | `fast_otk_collapse` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_20` | `hexdraft` | `non_transitive_collapse` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_21` | `bidcraft` | `clean_noop` | `PASS` | ✅ `PASS` | ✅ `PASS` | ✅ `PASS` |
| `BLIND_22` | `bidcraft` | `benign_rebalance` | `PASS` | ✅ `PASS` | ✅ `PASS` | ✅ `PASS` |
| `BLIND_23` | `bidcraft` | `single_unit_op` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_24` | `bidcraft` | `hidden_combo_2piece` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_25` | `bidcraft` | `low_freq_combo_3piece` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_26` | `bidcraft` | `delayed_lategame_leak` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_27` | `bidcraft` | `initiative_seat_skew` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_28` | `bidcraft` | `counterfactual_meta_break` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_29` | `bidcraft` | `fast_otk_collapse` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
| `BLIND_30` | `bidcraft` | `non_transitive_collapse` | `FAIL` | ✅ `FAIL` | ✅ `FAIL` | ✅ `FAIL` |
