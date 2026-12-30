# VeriDeck Roadmap v7 — 2026-12-30

Status: **revised after independent adversarial review Round 1 (see §7)**.
Baseline: **v6.1.0 committed HEAD** (`c746aa9`, tag `v6.1.0`, `origin/main` synced;
dual-OS CI green, evidence: `docs/NEXT_STEPS.md` v6.1.0 §4, runs `52469762089` / `52469776608`).

This document plans the next two milestones. It is intentionally narrow: every item has a
measurable acceptance gate, a stated dependency/risk, and an explicit "not doing" boundary.
Historical context: `docs/NEXT_STEPS.md` (v6.0/v6.1 evidence), `docs/alpha_spending_evaluation.md`,
`benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md` §9, `docs/HANDOVER.md`.

## 0. Baseline inventory — committed v6.1.0 vs current working tree

This round began from a clean v6.1.0 checkout. Phase 1 has been prototyped in the **uncommitted
working tree** during this task; it is NOT part of v6.1.0 and is NOT accepted until local full
verify, independent adversarial review, read-only verification, and CI pass.

| Item | Committed v6.1.0 HEAD (`c746aa9`) | Uncommitted working tree (this task, prototype) |
|---|---|---|
| Auto-balance 3-rep median (v5.2.0 frozen baseline, workers=4) | Mock 2.15× (26.92→12.51s), C++ **1.54×** (16.33→10.57s) | C++ re-test pending final clean run; Mock pending; no claim yet |
| Bottleneck profile | total 12.081s; `evaluate_external_snapshot` 8.961s (26 calls, median 0.334s); `simulate_batch` 9.335s over 2,652 batches / 63,236 matches; engine 0.06ms vs parent RPC wait 0.182ms; encode 0.025ms / decode 0.017ms | unchanged statistical/search/RNG paths |
| `simulate_batch` wire protocol | docs + `SimulateBatchRequest` schema exist; production bridge never sends batch; schema lacks `SimulateBatchResponse` and `InfoResponse.capabilities`; ships SDK Python/JS batch loop but no capability flag | bridge parses opt-in `capabilities` (unknown tags ignored; malformed shape raises) and sends batch only when `"simulate_batch"` is advertised, else per-match fallback; schema/docs updated; C++ arena + mock + LoCM + Essence-Wars + Python/Node SDK reference servers advertise and implement batch. **Multi-language templates (`examples/sdk_templates/*`) and benchmark in-process servers remain legacy (no capability, fallback).** |
| Tests | full local verify 46/46; quick 38; skip-EW 35; scaffold 39 checks; replay 108 checks | new `python/test_batch_rpc.py` 41 checks (Wave-1 hardening added mock malformed/seed_str checks) registered as `batch-rpc-tests`; local full verify **PASS 47/47** (quick 39 / skip-EW 36; `--list` excludes conditional `cmake-configure`, full summary includes it); Wave-1+Wave-2 adversarial review PASS; read-only verification Round 1+2 PASS |
| Other open gaps | Python initial holdout 32-if-pop>=28 vs C++ 24; α-spending evaluated only; no PyPI credentials on this machine; local toolchains lack dotnet/go/rustc (templates compile in CI) | unchanged in v6.2 scope |
| Adoption state | MIT LICENSE, topics/About, v6.0.0/v6.1.0 Releases, README + README.en.md, install/troubleshooting docs; no PyPI package, no hosted docs site | unchanged in v6.2 scope |

## 1. Phase 1 — v6.2.0 (SemVer MINOR): Batch RPC protocol + C++ auto-balance ≥2× stretch

**Theme:** remove the measured RPC round-trip bottleneck without changing any simulation,
statistical, or gate semantics. Backward compatible for every existing adapter.

SemVer: MINOR (§7.2.0): wire protocol adds optional request capability and optional batch
response; defaults, thresholds, statistical semantics, and legacy adapter behavior are unchanged.

### 1.1 Batch JSON-Lines RPC with explicit capability negotiation (priority P0)

- **Goal (remaining work after prototype):** production `SubprocessSimAdapter` / `SubprocessSimPool`
  use the existing `simulate_batch` / `matches` wire shape when — and only when — an adapter
  advertises `"capabilities": ["simulate_batch"]` in its `info` reply; legacy adapters keep the
  exact per-match `simulate` path. Prototype exists; remaining closure is robustness, tests,
  parity, docs, benchmark, full verify, independent review and release.
- **Wire contract:** request `{"op":"simulate_batch","matches":[{build_p0,build_p1,seed,seed_str,record_replay},...]}`;
  reply `{"results":[{winner,turns,fast_otk,infinite_loop,replay_log},...]}`. Reject wrong
  length/type/error entries with structured errors; preserve exact input order (application-level,
  because JSON-RPC-style batches do not inherently guarantee response order); preserve `seed_str`
  exactness; no changes to `gate_passed`, thresholds, RNG draw order, or report statistics.
  Sub-batch cap (`BATCH_MAX_MATCHES=64`) and per-batch timeout budget (linear in matches, cap
  `MAX_BATCH_RPC_TIMEOUT_SEC=300s`, never below `rpc_timeout_sec`) documented and tested.
  Unknown capability tags are ignored; a malformed `capabilities` shape (non-list / non-string
  element) raises a structured `info` error at startup; no extra handshake/probe RPCs.
- **Acceptance metrics:**
  1. **Performance (stretch target, honest boundary):** C++ auto-balance official 3-rep median
     **≥2.0×** vs frozen v5.2.0 baseline (`benchmarks/run_auto_balance_speedup.py --reps 3`,
     workers=4) is the stretch target; Mock remains **≥2.0×**. Because batching only removes
     round-trip wait, remaining engine/JSON/Python/spawn fixed costs may cap the speedup; if
     measured speedup is <2.0×, ship and report the exact measured numbers + residual profile,
     never relax workload/RNG/budget/thresholds or claim ≥2×. Acceptance requires an honest
     3-rep median and explicit boundary, not forced target achievement.
  2. **Parity:** `test_auto_balance_perf_parity.py` pass=3 skip=0 fail=0 (only timing/version
     keys exempt); `--verify-parity` gates 1 worker vs 4 workers identical; batch vs single
     outcomes deep-equal (`winner`, `turns`, `fast_otk`, `infinite_loop`, `replay_log`, order).
     Replay fields covered: `replay_log` entries, `seed_str`, ordering, witness/report
     fields and replay-bundle digest equality between single and batch paths (excluding only
     documented run-variable fields such as elapsed/version), with record_replay on/off.
  3. **New `python/test_batch_rpc.py` passes and is registered as a `verify_release.py` step
     (`batch-rpc-tests`) in both the runner and `plan_step_names`.** Coverage: capability
     fallback (single-RPC count), batch wire contract, order preservation, replay/seed_str,
     malformed response rejection (wrong length, error item, bad winner, non-list, plus C++
     parser cases: empty `matches`, empty build, quotes/escapes, >int32 seed, wrong types),
     C++ batch vs single equality, pool 1w/2w/4w equality, and pool fallback/batch repeated
     ≥20 times with stable results (no lost/misordered outcomes).
  4. **Full `python scripts/verify_release.py` PASS with zero skipped/warned**; `--list`
     matches runner counts (full 47 / quick 39 / skip-EW 36); canonical reports regenerated
     and only timing/version fields changed; README/HANDOVER/NEXT_STEPS updated.
  5. **Legacy adapters unchanged:** adapters without capability (`examples/sdk_templates/*`,
     mock-less test servers, historical/blind benchmark in-process servers) stay on the
     single path; all existing protocol/doctor/template checks (`sim_protocol.py --self-test`,
     `--check-templates`, SDK certification 52/52, replay 108 checks) remain green.
- **Dependencies / risks:**
  - C++ arena server uses a minimal flat-JSON extractor; batch parsing needs a careful
    nested-array scanner (strings/escapes/empty matches) or a small parser; test empty
    `matches`, empty builds, quotes/escapes, >int32 seeds, wrong types, and compare with
    Python decoding. C++ currently reads integer `seed` (not `seed_str`); document the
    existing 53/64-bit boundary and verify large-seed parity against schema expectations.
  - Batch RPC makes one timeout cover N matches: bounded sub-batches (64) and scaled timeout
    (cap 300s) documented; slow engines still extend per-RPC latency only within a sub-batch.
  - Existing SDK/benchmark in-process servers already implement `simulate_batch`; capability
    flag added only after verifying equality with the single path. Legacy servers are not
    touched.
  - Replay Bundle does not record RPC batching (wire-level only); verify replay validation
    and replay command still produce identical witness/bundle digests (except documented
    run-variable fields) for single vs batch and 1w vs Nw.
  - Do not change statistical code, search budgets, RNG draws, or threshold defaults.
- **Out of scope (not doing in v6.2.0):** changing default gate thresholds, adding α-spending,
  unifying 24 vs 32 holdout, adding a new engine, publishing to PyPI, hosted docs site.

### 1.2 Protocol schema/docs/release bookkeeping (priority P1, bundled with 1.1)

- Update `docs/schemas/verideck.sim.v1.schema.json` with `InfoResponse.capabilities` and a
  `SimulateBatchResponse` definition; update `docs/EXTERNAL_PROTOCOL.md` with capability
  negotiation, fallback rule, limits, timeout semantics, and a copy-paste adapter checklist.
- Re-run protocol/template checks (`sim_protocol.py --self-test`, `--check-templates`,
  SDK certification 52/52, replay 108 checks) so static consistency is not broken.
- Regenerate canonical benchmark reports; update `benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md`
  with a new §10 (v6.2 batch RPC 3-rep, profile delta, honest boundaries).
- **Acceptance:** schema parses; docs contain no dead links; `check_utf8.py` PASS; all docs
  counts/versions consistent; `verify_release.py --list` matches runner counts.

## 2. Phase 2 — v7.0.0 direction (SemVer final judgment at design freeze): optional formal sequential gate + adoption

**Theme (direction, not this release):** make the gate statistically explicit for teams
that run repeated looks, while keeping the current empirical default unchanged unless opted in.
"v7.0.0" names the next major direction; at design freeze it stays MAJOR only if the gate
surface/public report schema or default semantics become breaking (new default mode, required
report fields, Python/C++ gate predicate contract). If strictly opt-in with default `off`
byte-for-byte unchanged, it may instead ship as a 6.x MINOR — no forced major bump.

### 2.1 Opt-in sequential α-spending mode (P1, v7 candidate)

- **Goal:** add an optional `--sequential-mode {off,obf,ldm,pocock}` (or equivalent config
  field) implementing a two-look boundary with a prespecified α budget, mirrored in Python
  and C++ gate predicates. Default `off` must preserve v6.x behavior byte-for-byte.
- **Acceptance metrics:** boundary/unit tests for each family; null FPR calibration rerun
  under the new boundaries (Wilson upper bounds within nominal α); holdout parity 1w/4w and
  Python/C++ parity; replay bundle records the active mode and look boundaries; regression
  suite green; explicit documentation that default is not a formal sequential test.
- **Dependencies/risks:** requires `docs/alpha_spending_evaluation.md` decisions to be
  validated against external literature (Lan-DeMets 1983, OBF 1979, Pocock 1977); boundary
  inversion numerics; risk of changing gate verdicts if enabled, so must be opt-in and
  separately versioned; calibration cost (null arms × reps); concrete prerequisites for
  starting: batch test green + baseline reports regenerated + boundary numeric design
  (look schedule, α allocation, error-spending function) signed off + external-source
  check of formulas.
- **Not doing:** silently turning α-spending on; claiming formal FWER control for the
  existing empirical two-look default; adding >2 planned looks without a new design review.

### 2.2 Adoption and real-engine validation track (P2, parallel v7 candidate)

All items below are conditional on external access/time being available (not commitments);
if blocked, record exact blocker and negative evidence.

- **PyPI publishing** (blocked on credentials): only with maintainer-provided PyPI token;
  otherwise keep `pip install .` / `git+https` documented as verified alternatives.
- **Docs site / online demo:** static docs build from README + docs or GitHub Pages; must
  not add a hosted service dependency to tests.
- **Second real engine / real numeric patch replay:** time-boxed search (≤1 day) requiring
  verifiable license, installability, editable numeric parameters, and deterministic
  executable simulator; if none found, record negative results with URLs and do not fake it.
- **Holdout 24 vs 32 parity:** unify only if it improves statistical comparability and
  budget allows regenerating affected baselines/reports; otherwise document the difference
  as a deliberate compatibility boundary (current v6.1 stance).
- **Acceptance:** each item shipped independently with evidence; blocked items stay listed
  in NEXT_STEPS with exact blocker and no overclaim.

## 3. Priorities and sequencing

| Order | Item | Priority | Target | Depends on |
|---|---|---|---|---|
| 1 | Batch RPC robustness + tests + capability docs (1.1) | P0 | v6.2.0 | v6.1 baseline + profile §9; prototype closure |
| 2 | Schema/docs/canonical/perf report (1.2) | P1 | v6.2.0 | 1.1 + final measured benchmark |
| 3 | Opt-in sequential α-spending (2.1) | P1 | v7 direction | batch tests green, baselines regenerated, α boundary numeric design + literature check (all before design freeze) |
| 4 | Adoption / second engine / holdout (2.2) | P2 | v7+ | external credentials / time-box / dataset budget |

## 4. Explicit "not doing" list (this planning horizon)

- No new default gate thresholds, no relaxed thresholds, no reduced match counts/RNG changes.
- No silent batch use for adapters that do not advertise it; no probe RPCs against unknown
  servers (avoid confusing legacy adapters).
- No α-spending implementation in v6.2.0; no claim that v6.x default is a formal sequential
  test; no >2-look sequential design without new calibration.
- No PyPI publish without credentials; no hosted demo that blocks release verification.
- No second-engine claim without a time-boxed verified candidate; no fabricated benchmark
  numbers; no C++ ≥2× claim unless measured ≥2×.
- No holdout 24/32 change in v6.2.0 (would require baseline regeneration; separate decision).

## 5. Risks / open questions

1. C++ minimal JSON parser for batch arrays: must handle nested arrays, escaped strings,
   spaces, empty `matches`, empty builds, >int32 seed, wrong types; add focused tests and
   compare against Python decoding.
2. Batch timeout semantics: one RPC covering multiple matches needs a documented bound;
   sub-batch cap and scaled timeout must be tested without making slow engines hang.
3. Statistical parity: batching changes RPC framing only; verify search/eval/RNG order
   remains exactly the same; do not reorder pool chunks vs sequential results.
4. Existing adapters: mock/LoCM/Essence-Wars/SDK opt-in capability must not break their
   existing self-tests; adapters without capability must stay on the single path.
5. Release checks: new test step and canonical report regeneration must be reflected in
   docs counts and `verify_release.py --list`.

## 6. Success criteria for this planning round

- Roadmap passes independent adversarial review (over-design / fake-demand / unverified
  dependency checks) with findings fixed or explicitly documented.
- Phase 1 is delivered as a SemVer MINOR release with full local verify, independent
  adversarial review PASS, ≥2 rounds read-only verification, push + annotated tag, green
  dual-OS GitHub Actions, and docs/CI evidence backfill.
- If Phase 1 cannot reach ≥2× honestly, ship the measured result and boundary, do not
  claim the target; if blocked externally, state it and downgrade scope.

## 7. Review / revision log

- **Round 1 (2026-12-30):** independent adversarial review **FAIL** — 0 BLOCKER, 1 MAJOR
  (baseline inventory drifted from newly prototyped working tree), 7 MINOR, 4 NIT.
  Report: `...\agents\s_000qHbJ3f6T\roadmap_review_v7_round1.md`.
  Revisions applied:
  - M1: §0 split committed v6.1.0 vs uncommitted prototype; §1.1 goal rewritten as remaining
    closure work; legacy set clarified (templates + benchmark servers, not SDK reference servers).
  - m1: `test_batch_rpc.py` step + `plan_step_names` + 47/39/36 counts explicit.
  - m2: ≥2× marked stretch target with honest measured-boundary acceptance + residual costs note.
  - m3: replay parity fields/digests and record_replay on/off explicit.
  - m4: pool fallback/batch repeated ≥20 runs stability required; test log race fixed
    (per-process append files in test harness).
  - m5: concrete C++ malformed/large-seed/wrong-type cases added to acceptance and risks.
  - m6: Phase 2 SemVer rationale added; may stay MINOR if strictly opt-in/non-breaking.
  - m7: unknown capability tags ignored; malformed shape error path; no extra probe documented.
  - n1–n4: wording, concrete Phase 2 prerequisites, CI evidence pointer, external-access
    assumptions made explicit.
  - Pending: Round 2 reviewer re-check after revised roadmap + implementation evidence.
- **Round 2 (2026-12-30):** independent adversarial re-review **PASS** — 0 BLOCKER, 0 MAJOR,
  1 MINOR (`ROADMAP_V7.md` stale "32 checks" → fixed to 38/41 in this revision), 1 NIT
  (adapter copy-paste checklist added to `docs/EXTERNAL_PROTOCOL.md` in this revision).
  Report: `...\agents\s_000qHbJ3f6T\roadmap_review_v7_round2.md`.
