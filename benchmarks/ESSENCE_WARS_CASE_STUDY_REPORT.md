# VeriDeck v6.2.0 Real Open-Source Engine Case Study: Essence-Wars

First non-self-built third-party engine integration case for VeriDeck's `verideck.sim.v1` protocol
and `verideck.telemetry.v1` meta audit (Direction C of `docs/NEXT_STEPS.md` §5).

- **Engine**: Essence-Wars `0.12.0` — third-party Rust card-battle engine with PyO3 Python bindings (MIT per PyPI metadata).
  PyPI: https://pypi.org/project/essence-wars/ · upstream repo URL listed in PyPI metadata: https://github.com/christianWissmann85/essence-wars
  (re-checked 2026-12-28: that GitHub page returned HTTP 404; the MIT statement rests on PyPI / wheel metadata).
- **Adapter** (zero changes to VeriDeck core): `examples/essence_wars_stdio_server.py` — `verideck.sim.v1` JSON-Lines server;
  `python -m pip install "essence-wars==0.12.0"` is the only extra dependency.
- **Catalog / build space**: the engine's 12 shipped real decks (`build_size=1`, `allow_duplicates=false`);
  the 8 `*_test` engine fixture decks are excluded. Catalog `axes` are adapter calibration descriptors measured on this
  engine (mean turns = pace, seat-balanced field win rate = strength), not engine metadata.
- **Real-engine knobs used**: `game_mode` (`essence_duel` default vs `attrition`) and the built-in bot `policy`
  (`greedy` vs `random`). The public Python API has NO deck/card editing or balance-patch hook — see Honest Boundaries.
- **Reproducibility**: fixed seeds (gate seed 35101; telemetry seeds 500..507; calibration seeds 100..111); `SubprocessSimPool` workers=2.

## 1. Protocol Conformance (`verideck doctor`)

```
[VeriDeck Protocol Doctor v6.2.0 (verideck.sim.v1)] PASS (1.50s)
  [certification] verideck.sim.v1 compliant | compliant=true
  [PASS] handshake_info | name=EssenceWars_0.12.0_essence_duel_greedy | proto=verideck.sim.v1 | catalog=12 | build_size=1
  [PASS] single_simulate
  [PASS] determinism
  [PASS] replay_witness | events=87
  [PASS] throughput_probe | 202.2 matches/sec (40 matches in 0.1978s)
  [PASS] robustness
  [PASS] graceful_quit
```

- doctor exit code: **0** (2.45s); command: `python python/verideck_cli.py doctor --cmd 'python examples/essence_wars_stdio_server.py --serve'`
- Adapter calibration table reproduced exactly from a fresh full round-robin: **True**

## 2. Real Deck Meta Audit (`verideck.telemetry.v1` → `analyze_report.analyze_external_telemetry`)

Round-robin over all 12 × 11 ordered non-mirror deck pairs × both seats × 8 seeds = **2112 matches per configuration**, played by the real engine in-process via the same `play_match()` function the stdio adapter uses.

| Config (game_mode, bot) | Matches | P0 WR (95% CI) | Draws | Home-Adv γ (mirror P0 WR) | Meta Entropy | Polarization | Avg Turns | Field WR spread |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `essence_duel` + `greedy` | 2112 | 59.4% [57.3%..61.5%] | 0.0% | 1.61x (61.7%) | 0.440 | 47.0% | 16.4 | 55.7 pp (77.8% .. 22.2%) |
| `attrition` + `greedy` | 2112 | 58.1% [56.0%..60.2%] | 0.0% | 1.54x (60.6%) | 0.418 | 57.6% | 18.0 | 56.2 pp (77.8% .. 21.6%) |
| `essence_duel` + `random` | 2112 | 60.9% [58.8%..62.9%] | 0.0% | 1.93x (65.8%) | 0.426 | 63.6% | 16.2 | 61.9 pp (74.4% .. 12.5%) |

### 2.1 Per-deck ranking per configuration (sorted by home-advantage Bradley-Terry rating)

**`essence_duel` + `greedy`** — Default rule mode (`essence_duel`), built-in GreedyBot on both seats

| # | Deck | WR (95% CI) | BT-MM | Nash weight | α-Rank | Tag |
| ---: | :--- | ---: | ---: | ---: | ---: | :--- |
| 1 | `deathmaster_assassin` | 77.8% [73.2%..81.9%] | 75.8 | 36.8% | 37.5% | OVERPOWERED |
| 2 | `sovereign_lifesteal` | 73.9% [69.0%..78.2%] | 71.7 | 28.8% | 19.3% | OVERPOWERED |
| 3 | `archon_burst` | 59.7% [54.5%..64.7%] | 56.6 | 34.4% | 26.4% | OVERPOWERED |
| 4 | `grove_regenerate` | 59.1% [53.9%..64.1%] | 56.0 | 0.0% | 6.0% | WATCH_HIGH |
| 5 | `vex_piercing` | 56.8% [51.6%..61.9%] | 53.5 | 0.0% | 6.8% | BALANCED |
| 6 | `plague_volatile` | 51.7% [46.5%..56.9%] | 48.0 | 0.0% | 1.7% | BALANCED |
| 7 | `sanctum_healer` | 48.9% [43.7%..54.1%] | 45.0 | 0.0% | 0.4% | BALANCED |
| 8 | `alpha_frenzy` | 47.2% [42.0%..52.4%] | 43.2 | 0.0% | 1.2% | BALANCED |
| 9 | `architect_fortify` | 36.9% [32.1%..42.1%] | 32.8 | 0.0% | 0.1% | UNDERPOWERED |
| 10 | `shadow_weaver` | 35.2% [30.4%..40.4%] | 31.1 | 0.0% | 0.1% | UNDERPOWERED |
| 11 | `broodmother_pack` | 30.7% [26.1%..35.7%] | 26.7 | 0.0% | 0.5% | UNDERPOWERED |
| 12 | `artificer_tokens` | 22.2% [18.1%..26.8%] | 19.1 | 0.0% | 0.1% | UNDERPOWERED |

**`attrition` + `greedy`** — Alternate engine rule mode (`attrition`), built-in GreedyBot on both seats

| # | Deck | WR (95% CI) | BT-MM | Nash weight | α-Rank | Tag |
| ---: | :--- | ---: | ---: | ---: | ---: | :--- |
| 1 | `sovereign_lifesteal` | 77.8% [73.2%..81.9%] | 75.6 | 27.9% | 36.5% | OVERPOWERED |
| 2 | `deathmaster_assassin` | 74.4% [69.6%..78.7%] | 72.1 | 49.7% | 24.5% | OVERPOWERED |
| 3 | `plague_volatile` | 61.4% [56.2%..66.3%] | 57.9 | 0.0% | 18.2% | OVERPOWERED |
| 4 | `grove_regenerate` | 60.8% [55.6%..65.8%] | 57.3 | 0.0% | 5.9% | OVERPOWERED |
| 5 | `vex_piercing` | 58.5% [53.3%..63.6%] | 54.8 | 0.0% | 2.8% | WATCH_HIGH |
| 6 | `archon_burst` | 56.8% [51.6%..61.9%] | 53.0 | 22.4% | 11.0% | BALANCED |
| 7 | `sanctum_healer` | 50.6% [45.4%..55.8%] | 46.2 | 0.0% | 0.2% | BALANCED |
| 8 | `alpha_frenzy` | 41.5% [36.4%..46.7%] | 36.6 | 0.0% | 0.7% | WATCH_LOW |
| 9 | `architect_fortify` | 39.2% [34.2%..44.4%] | 34.2 | 0.0% | 0.0% | UNDERPOWERED |
| 10 | `shadow_weaver` | 34.1% [29.3%..39.2%] | 29.1 | 0.0% | 0.1% | UNDERPOWERED |
| 11 | `broodmother_pack` | 23.3% [19.2%..28.0%] | 19.2 | 0.0% | 0.0% | UNDERPOWERED |
| 12 | `artificer_tokens` | 21.6% [17.6%..26.2%] | 17.8 | 0.0% | 0.1% | UNDERPOWERED |

**`essence_duel` + `random`** — Default rule mode (`essence_duel`), built-in RandomBot on both seats

| # | Deck | WR (95% CI) | BT-MM | Nash weight | α-Rank | Tag |
| ---: | :--- | ---: | ---: | ---: | ---: | :--- |
| 1 | `plague_volatile` | 74.4% [69.6%..78.7%] | 72.8 | 22.3% | 39.6% | OVERPOWERED |
| 2 | `deathmaster_assassin` | 70.5% [65.5%..75.0%] | 68.2 | 32.7% | 27.5% | OVERPOWERED |
| 3 | `sovereign_lifesteal` | 69.9% [64.9%..74.4%] | 67.6 | 45.0% | 16.5% | OVERPOWERED |
| 4 | `grove_regenerate` | 66.5% [61.4%..71.2%] | 63.6 | 0.0% | 4.3% | OVERPOWERED |
| 5 | `alpha_frenzy` | 65.3% [60.2%..70.1%] | 62.2 | 0.0% | 10.1% | OVERPOWERED |
| 6 | `vex_piercing` | 59.7% [54.5%..64.7%] | 55.4 | 0.0% | 0.9% | OVERPOWERED |
| 7 | `archon_burst` | 47.2% [42.0%..52.4%] | 40.4 | 0.0% | 0.3% | BALANCED |
| 8 | `sanctum_healer` | 43.8% [38.7%..49.0%] | 36.5 | 0.0% | 0.1% | BALANCED |
| 9 | `architect_fortify` | 42.0% [37.0%..47.3%] | 34.5 | 0.0% | 0.1% | WATCH_LOW |
| 10 | `broodmother_pack` | 26.1% [21.8%..31.0%] | 18.3 | 0.0% | 0.0% | UNDERPOWERED |
| 11 | `shadow_weaver` | 22.2% [18.1%..26.8%] | 14.9 | 0.0% | 0.6% | UNDERPOWERED |
| 12 | `artificer_tokens` | 12.5% [9.4%..16.4%] | 7.9 | 0.0% | 0.0% | UNDERPOWERED |

**Reading**: on the real shipped decks the measured field win-rate spread is 55.7 pp in `essence_duel`+greedy (top `deathmaster_assassin` 77.8% / bottom `artificer_tokens` 22.2%), 56.2 pp in `attrition`+greedy (top `sovereign_lifesteal` 77.8% / bottom `artificer_tokens` 21.6%) and 61.9 pp in `essence_duel`+random (top `plague_volatile` 74.4% / bottom `artificer_tokens` 12.5%).
These dominant decks are real, engine-measured meta outliers — not a VeriDeck-authored mock. The telemetry audit tags
decks with Wilson-CI based flags; those tags describe the shipped bot meta of essence-wars 0.12.0,
not a VeriDeck balance verdict on the engine itself.

## 3. Real-Engine Patch Gate Runs (`run_external_patch_gate` over `SubprocessSimPool`)

| Scenario | Base → Patched | Verdict | Cross-Ver WR vs Base (Δ, z, CI low, exploit) | Meta entropy | Exploitability | Red-Team status | Witness | Time |
| :--- | :--- | :---: | :--- | :--- | :--- | :--- | :--- | ---: |
| `control_identical_rules_absolute_health` | Control: identical real rules (essence_duel + greedy) vs identical (essence_duel + greedy), two independent subprocess pools; any FAIL here is an absolute meta-health gate, not a cross-version relative regression | **FAIL** | 75.0% vs 75.0% (+0.0%, z=0.00, CI low 61.8%, +25.0%) | 0.460→0.460 | 34.4%→34.4% | UNCOUNTERED_THREAT→UNCOUNTERED_THREAT | red_team_psro seed=5596029660178280275 P0=archon_burst P1=sovereign_lifesteal patched=0/17T | 15.6s |
| `mode_switch_duel_attrition` | Engine-native rule mode switch: essence_duel + greedy vs attrition + greedy | **PASS** | 58.9% vs 35.4% (+23.4%, z=7.93, CI low 51.3%, +8.9%, top-up 24→96p) | 0.460→0.472 | 34.4%→0.0% | UNCOUNTERED_THREAT→ABSORBED_BY_META | twin seed=1652194364861511114 br=plague_volatile vs meta=deathmaster_assassin base=1/31T patched=0/31T flip=True | 19.9s |
| `policy_swap_greedy_random` | Engine-native bot policy swap: essence_duel + greedy vs essence_duel + random | **FAIL** | 85.4% vs 29.2% (+56.2%, z=8.11, CI low 71.6%, +35.4%) | 0.460→0.320 | 34.4%→9.4% | UNCOUNTERED_THREAT→ROBUST_META | cross_version_twin seed=1652194364861511114 P0=plague_volatile P1=deathmaster_assassin base=1/31T patched=0/31T | 8.2s |

### 3.1 Gate reasons & witness (verbatim)

**`control_identical_rules_absolute_health`** — verdict **FAIL**, baseline snapshot == patched snapshot: `True`; absolute-health gate: **FAIL**, relative-regression gate: **PASS**
- Red-Team detected UNCOUNTERED_THREAT after PSRO expansion
- witness replay (first lines): `EssenceWars 0.12.0 | mode=essence_duel | policy=greedy | P0=archon_burst vs P1=sovereign_lifesteal | seed=5596029660178280275` … last: `Result: P0 wins on turn 17 (r0=1.0, r1=-1.0)` (logged lines=62)

**`mode_switch_duel_attrition`** — verdict **PASS**
- gate_reasons: (none)
- witness replay (first lines): `EssenceWars 0.12.0 | mode=attrition | policy=greedy | P0=plague_volatile vs P1=deathmaster_assassin | seed=1652194364861511114` … last: `Result: P0 wins on turn 31 (r0=1.0, r1=-1.0)` (logged lines=137)

**`policy_swap_greedy_random`** — verdict **FAIL**; absolute-health gate: **PASS**, relative-regression gate: **FAIL**
- Cross-Version Meta Break detected: patched build dominates baseline meta (85.4% WR vs 29.2% base, +56.2% causal, z=8.11, 95% CI low 71.6%, exploit +35.4%)
- witness replay (first lines): `EssenceWars 0.12.0 | mode=essence_duel | policy=random | P0=plague_volatile vs P1=deathmaster_assassin | seed=1652194364861511114` … last: `Result: P0 wins on turn 31 (r0=1.0, r1=-1.0)` (logged lines=138)

### 3.2 Observed-verdict interpretation (what the real engine actually produced)

These three verdicts are reported as measured; none is tuned or asserted:

1. **`control_identical_rules_absolute_health` → FAIL** — with two identical real-engine pools the
   baseline and patched snapshots are identical (`snapshot_equal=True`), so the gate is deterministic;
   any failure here comes from the absolute meta-health criteria applied to the real shipped engine, NOT from a
   cross-version relative regression (the patched state is the same build as baseline, so there is no degradation to
   measure). Observed scope-tagged reasons: [absolute] Red-Team detected UNCOUNTERED_THREAT after PSRO expansion.
   The real `essence_duel` GreedyBot meta contains a dominant deck that Red-Team PSRO cannot counter within the
   12-deck build space, so the gate refuses an unhealthy shipped meta even with zero diff — i.e. the gate is not a
   rubber stamp for third-party engines. This is an **absolute meta-health gate** (`absolute_health_gate_passed=False`),
   not a baseline-relative regression (`relative_regression_gate_passed=True`):
   identical rules still FAIL because the patched state itself is unhealthy. Top-up triggered: `False`   (causal diff is 0, so the top-up predicate can never fire on identical rules).
2. **`mode_switch_duel_attrition` → PASS** — measured causal counterfactual for the
   patched best-response deck: 58.9% WR vs 35.4% base (+23.4 pp, z=7.93, CI low 51.3%, exploit +8.9%); patched red-team status `ABSORBED_BY_META` with empirical exploitability 0.0%.
   The gate's cross-version fail condition fires only when ALL of the following hold: `ci_low > 0.54`, `exploit > 0.12`,
   `causal_delta > 0.08`, `diff_z >= 2.0` (unchanged in v5.1.0; `cross_version_ci_threshold` is configurable).
   - **Initial 24-pair Hold-out**: 62.5% WR vs 29.2% base (+33.3 pp, z=5.13, CI low 47.8%, exploit +12.5%). With all causal/exploitability
     conditions met but `ci_low` inside the ambiguous band [0.42, 0.54], v5.1.0 Direction E appended an independently
     seeded batch of 72 pairs to a total of 96 pairs (192 games) for this single champion.
   - **Pooled 96-pair verdict**: 58.9% WR vs 35.4% base (+23.4 pp, z=7.93, CI low 51.3%, exploit +8.9%).
   - **What the top-up changed (honest revision of the v5.0 reading)**: the 24-pair sample looked like an
     under-powered missed Meta Break (62.5% WR / exploit +12.5% just above 12%), but with the pooled Hold-out the
     point estimate settles at 58.9% WR (exploit +8.9% <= 12%) and CI low 51.3% (<= 54%).
     The rule-mode switch has a real, large causal effect vs the baseline meta (base WR 35.4%, delta +23.4 pp, z=7.93),
     *but* once measured decisively it does not reach the pre-registered effect-size boundary (patched WR > 62%).
     Under v5.1.0 the case is therefore **resolved as a precise PASS on the pooled Hold-out**, not as an under-powered
     escape. A genuinely stronger, high-variance break (pooled WR clearly above 62%) is caught by the same top-up; see
     `python/test_cross_version_topup.py` P2 and C++ `test_v51_cross_version_power_aware_topup`. Meanwhile the §2
     round-robin telemetry shows the patched `attrition` mode is not more balanced (field WR spread
     56.2 pp vs 55.7 pp in `essence_duel`).
3. **`policy_swap_greedy_random` → FAIL** — measured causal counterfactual:
   85.4% WR vs 29.2% base (+56.2 pp, z=8.11, CI low 71.6%). Cross-version twin witness:    `plague_volatile` vs baseline meta `deathmaster_assassin` seed=1652194364861511114 (base 1/31T → patched 0/31T, causal_flip=True).
   Top-up triggered: `False` (initial CI low 71.6% already > 54%, so the gate decides directly).
   This is a real policy-induced meta break caught by the same protocol that, on the rule-mode switch, resolved to a
   precise PASS once the Hold-out was powered up. Verdicts differ across the two real knobs; both are reported honestly.

### 3.3 Direction E top-up audit (v5.1.0)

| Scenario | Top-up triggered | Pairs (initial → final) | Initial WR / CI low / exploit | Pooled WR / CI low / exploit | Games | Verdict |
| :--- | :---: | :--- | :--- | :--- | ---: | :---: |
| `control_identical_rules_absolute_health` | no | 24 → 24 | 75.0% / 61.8% / +25.0% | 75.0% / 61.8% / +25.0% | 48 | **FAIL** |
| `mode_switch_duel_attrition` | YES | 24 → 96 | 62.5% / 47.8% / +12.5% | 58.9% / 51.3% / +8.9% | 192 | **PASS** |
| `policy_swap_greedy_random` | no | 24 → 24 | 85.4% / 71.6% / +35.4% | 85.4% / 71.6% / +35.4% | 48 | **FAIL** |

The top-up is a **one-shot, single-champion, independently seeded extension** with a pre-registered ambiguous band
(`ci_low` in [0.42, 0.54]) and target (96 pairs); it never relaxes the 0.54 confirmation threshold, never adds a second
extension, and is **not** a formal group-sequential / alpha-spending procedure (naive CI coverage after optional
stopping can be biased). FPR non-inflation is therefore verified empirically on the regression / ablation / control
benchmarks (see `docs/NEXT_STEPS.md` and `docs/EXTERNAL_PROTOCOL.md`).

## 4. Honest Boundaries (real-engine integration, v5.1)

- **No balance-patch API in the engine's public Python surface**: essence-wars 0.12.0 exposes deck choices,
  `game_mode` and built-in bots, but no deck/card editing or patch hook (`PyGame(deck1, deck2, game_mode)`,
  `reset(seed)`, `step/observe/action_mask`, `greedy_action/random_action/mcts_action/alphabeta_action`).
  This case therefore exercises VeriDeck on *real engine content and engine-native knobs* (rule mode / bot policy),
  not on a synthetic card-stat patch. Card-stat patch semantics remain covered by the self-built LoCM/mock servers.
- **Build space is small and degenerate for search**: 12 builds of size 1. `SubprocessSimPool`/MAP-Elites/PSRO are
  exercised end-to-end, but QD/PSRO search has little room (sampling with replacement over 12 decks); treat gate
  metrics here as integration evidence, not as a statistically calibrated balance-patch benchmark.
- **Top-up is a power remedy, not a formal sequential correction**: Direction E extends the cross-version Hold-out
  (24/32 → 96 pairs) only when the initial CI low lands in [0.42, 0.54] with all causal/exploitability conditions met.
  It does not apply group-sequential / alpha-spending boundaries, so nominal post-stopping CI coverage can be biased;
  the top-up pool is deterministic for a fixed seed and FPR impact is verified on the regression/ablation benchmarks.
  C++ uses a fixed initial 24 pairs while Python uses 24 pairs (32 when `pop_size>=28`); both extend to the same target.
- **Catalog `axes` are adapter-side calibration descriptors** (static table embedded in the adapter, computed over
  12 fixed seeds × 11 opponents × 2 seats = 264 games/deck, mirror games excluded). They are reproduced by
  `--calibrate` and checked for exact equality; they are NOT engine-provided metadata.
- **Engine maturity**: essence-wars 0.12.0 is a 0.x Beta package with a small single-maintainer upstream
  (MIT per PyPI metadata; the repository URL listed in PyPI metadata returned HTTP 404 when re-checked on 2026-12-28);
  the adapter therefore pins `==0.12.0`, verifies the deck roster at startup, and refuses unpinned versions unless
  `--allow-other-version` is passed. Reproducibility rests on the already-installed 0.12.0 wheel / PyPI release.
- **`fast_otk` is a protocol field without an engine meaning**: the engine has no OTK concept; the adapter maps
  `fast_otk = turns <= 5` purely for protocol compatibility. Observed game lengths across the three telemetry
  round-robins (6336 real games): 5–31 turns;
  the `turns <= 5` heuristic fired on 32 of 6336 games (essence_duel+greedy: 8, attrition+greedy: 8, essence_duel+random: 16).
  Treat `fast_otk` from this adapter as a raw short-game flag, not an OTK diagnosis.
  `infinite_loop` is only triggered by the adapter's step cap (`--max-steps`, default 2000).
- **Bots, not a skill model**: both seats use the engine's built-in deterministic `greedy` (default) or `random`
  bot. `verideck.telemetry.v1` `skill_expression` is deliberately not populated (engine bot skill depth was not measured).
- **Environment scope**: measured on Windows x64, Python 3.13.16, `essence-wars==0.12.0` cp313-win_amd64 wheel.
  Other platforms / Python versions were not measured in this run.

## 5. Reproduce

```powershell
python -m pip install "essence-wars==0.12.0"
python examples/essence_wars_stdio_server.py --self-test
python examples/essence_wars_stdio_server.py --calibrate
python python/verideck_cli.py doctor --cmd "python examples/essence_wars_stdio_server.py --serve"
python benchmarks/run_essence_wars_case_study.py --workers 2
```

Artefact JSON gate reports are written to `build/essence_wars_gate_<scenario>.json` (regenerable, not committed).
