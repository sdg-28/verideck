# Auto-Balancer Performance Optimization Report

**Scope:** `python/external_auto_balance.py` (Universal External-Engine Multi-Objective Auto-Balancer)
**Repository:** `D:\Workspace\VeriDeck` · **HEAD:** `9b93130` (frozen v5.2.0 baseline) · **After:** working tree as measured for v6.0.0
**Runtime:** Python 3.13.16 · Windows 11 10.0.26300 · AMD Ryzen 9 8945HX (16C/32T) · **workers=4** · machine idle during measurement

> **Historical note:** Sections §1–§6 record the v6.0.0 on-site measurements as originally run
> (Mock 2.44×, C++ 1.35×) and the v6.0 preliminary reading. They are retained for traceability
> and do **not** reflect the latest v6.1 re-measurement. **v6.1 re-measurement & corrected
> bottleneck: see §9** (latest 3-rep: Mock 2.15×, C++ 1.54×; the v6.0 "child-compute-bound"
> claim is corrected in §9.3 to a sync per-match RPC round-trip bottleneck).
**Owned deliverables (only writable files under this task):**
- `python/external_auto_balance.py`
- `benchmarks/run_auto_balance_speedup.py` (reproducible isolated before/after benchmark)
- `python/test_auto_balance_perf_parity.py` (bit-for-bit parity + determinism suite)
- `benchmarks/AUTO_BALANCE_PERFORMANCE_REPORT.md` (this report)

`external_sim_bridge.py`, `sim_protocol.py`, `replay_bundle.py`, CI workflows, docs and
release scripts were **not modified by this task**. The bridge was changed in parallel by
another subtask (parallel worker spawn in `SubprocessSimPool.__init__`, plus a
`simulate_batch` chunk-dispatch path: one thread per worker loops `simulate_match` over its
chunk and writes results back by global index, with exception join-and-rethrow that leaves
the pool open). The benchmark below therefore compares the frozen HEAD bridge against the
current bridge in isolation, so the reported end-to-end v6.0.0 delta **combines**:
(i) bridge parallel spawn, (ii) bridge chunk dispatch, and (iii) this task's auto-balancer
persistent pool reuse / evaluation cache. The bridge-side items (i)/(ii) are **not**
attributed to `external_auto_balance.py`; §4 lists only the changes made in that file.

---

## 1. Bottom line

> **v6.1 re-measurement & corrected bottleneck: see §9** (latest 3-rep: Mock 2.15×, C++
> 1.54×; the v6.0 "child-compute-bound" characterization below is superseded by the §9.3
> corrected analysis). The numbers in this §1 are the v6.0.0 on-site run.

End-to-end, isolated baseline (frozen HEAD `9b93130`, v5.2.0) vs working tree as measured
for v6.0.0, 3 repetitions each, median reported:

| Workload | Before median | After median | Speedup | Target (mock ≥2×) |
|---|---:|---:|---:|:---:|
| Mock Python stdio arena (1-D, reference ON) | 25.50 s | 10.45 s | **2.44×** | **Yes (within 2–4×)** |
| C++20 arena binary (2-D, reference ON) | 15.88 s | 11.75 s | **1.35×** | Secondary, not targeted (v6.0 preliminary reading; bottleneck re-attributed in §9.3) |

Raw per-rep times (s):

| Workload | Before reps | After reps |
|---|---|---|
| Mock | 25.377, 25.664, 25.499 | 10.446, 10.363, 10.672 |
| C++ | 15.743, 15.878, 19.236 | 10.449, 12.036, 11.753 |

**Assessment (v6.0 preliminary reading, superseded by §9.3).** On the Python stdio fixture the
optimized path ran at **2.44× the frozen baseline**, meeting the 2–4× target. The C++ binary
was provisionally described as child-compute-bound, reaching **1.35×**; the v6.1 profile
(§9.2–§9.3) shows the standalone demo engine runs a match in ~0.06 ms and the residual is the
per-match sync RPC round-trip, not child compute. The pool spawn/dispatch overhead avoided is a
small share of the C++ wall time.
Per the task contract, results are reported honestly: no match was removed, no
statistical口径 was changed, and the residual bottlenecks are documented in §6 (with the §6.3
C++ attribution corrected in §9.3).

Statistical output is **bit-for-bit identical** before vs after (§5): the parity suite
reports 0 fatal diffs on both fixtures, and two consecutive optimized runs are identical.
Both bundled self-tests (`--self-test`, `--self-test-3d`) pass.

### Micro control: 4-worker pool construction in isolation

Separate subprocess benchmark that constructs/closes one 4-worker pool N times, isolating
bridge spawn behavior from the e2e search:

| Workload | Before construct median | After construct median | Construct speedup | Close (before/after) |
|---|---:|---:|---:|---:|
| Mock | 0.804 s | 0.279 s | **2.88×** | 0.054 s / 0.056 s |
| C++ | 0.243 s | 0.063 s | **3.87×** | 0.020 s / 0.016 s |

This control isolates the bridge parallel worker-spawn construction (frozen HEAD = serial
for-loop) from the e2e search. Close/teardown time is unchanged. This control is why the
e2e baseline must be run against the frozen HEAD bridge: a shared-bridge measurement would
let the parallel spawn accelerate both phases and compress the visible end-to-end ratio.

---

## 2. Representative workloads

Both phases run the same fixed seeds (`train=361001`, `holdout=369009`, `final=376928`),
`es_generations=3`, `es_lambda=6`, `pareto_verify_k=3`, `train_pop=16/train_gens=5`,
`holdout_pop=18/holdout_gens=6`, `holdout_pairs=16`, `workers=4`.

1. **Mock (Python stdio server)** — `examples/mock_stdio_combat_server.py`, one knob
   `chrono_mult ∈ [0.8, 2.6]`, broken base `2.40`, healthy reference `1.05`. Child combat is
   trivial Python; the parent RPC/serialization path dominates.
2. **C++ arena (binary)** — `build/verideck_cpp_arena_demo.exe`, two knobs
   `sniper_chrono_mult ∈ [1.0, 2.5]` / `p0_speed_bonus ∈ [-0.2, 0.5]`, broken base
   `(2.35, 0.35)`, healthy reference `(1.05, 0.0)`. Child C++ combat dominates.

The bundled `--self-test` / `--self-test-3d` flows drive the C++ arena binary with the same
search budget as the 2D/3D repair cases.

## 3. Isolated baseline methodology

- **Frozen package.** `build/perf_baseline/before_pkg/` holds pristine `git show HEAD:…`
  copies of `external_auto_balance.py`, `external_sim_bridge.py`, `pr_comment.py`
  (SHA-256 verified equal to `HEAD:python/…`). The harness regenerates it from git if missing.
- **Subprocess isolation.** The before phase runs an isolated subprocess with
  `PYTHONPATH=<before_pkg>;<python_dir>`; the after phase runs with `PYTHONPATH=<python_dir>`.
  A small runner (`build/perf_baseline/phase_runner.py`, temporary, gitignored) pre-imports
  the bridge **before** `external_auto_balance`, so `sys.modules` wins over the auto-balancer's
  own `sys.path.insert(0, …)` and the working-tree bridge cannot shadow the baseline copy.
- **Import verification.** Each phase records `esb.__file__` / `eab.__file__`; the harness
  asserts the baseline bridge resolves under `before_pkg` and the after bridge under `python/`.
  Recorded paths are persisted in `speedup_summary.json`.
- **Comparison.** Before and after result dictionaries are deep-compared after stripping
  non-statistical fields (§5.1). Added-only fields (v6 bridge report schema) are recorded as
  schema additions, not parity errors; fields missing in the optimized output remain fatal.

## 4. Optimizations implemented (all in `external_auto_balance.py`)

### 4.1 Persistent, command-keyed pool cache (`_PersistentPoolCache`)
- A registry maps a rendered command tuple to a live `SubprocessSimPool` instance.
  `get(cmd)` returns the cached pool on a hit, otherwise constructs one; `close_all()` shuts
  every pool down at the terminal returns.
- The bridge pool/adapter holds **no per-match state** between `evaluate_external_snapshot`
  / `run_external_patch_gate` calls: every RNG seed derives from `cfg.seed` inside the bridge,
  and the simulator is deterministic in `(build_p0, build_p1, seed)`. Reusing a fixed-command
  pool across snapshots and stages therefore cannot change outcomes.
- **Cross-stage reuse (this round).** Pools are now kept alive through Stage 2 and Stage 3
  instead of being torn down after Stage 1. The shared **reference**, **broken/base** and
  recurring candidate pools are reused across Stage 1 → 2 → 3. Previously the Stage-1
  `finally` closed the fleet, so Stage 2/3 rebuilt every baseline/broken/candidate pool.
- The original one-off `with esb.SubprocessSimPool(...)` construction remains only as the
  fallback path when no cache is supplied.

### 4.2 Stage-1 evaluation cache
- A `(train_seed, params-tuple, reference-cmd-tuple, target fingerprint, policy
  fingerprint, max_edit_cost)` key gates each Stage-1 candidate evaluation. A hit returns
  the previously computed result without re-spawning engines or re-running games.
- The key covers every input that can affect the snapshot; different rules, seeds, targets
  or policies can never collide. `seen_keys` still prevents duplicate proposals from being
  appended twice; the cache mainly adds defensive cross-reuse protection (its extra hits
  are marginal because `seen_keys` already dedupes identical params within Stage 1).

### 4.3 What was deliberately NOT changed
- No change to proposal generation, RNG consumption order, traversal order, thresholds,
  loss formula, preservation/rollback audit, Pareto selection, or output fields.
- No reduction in match count, no early exit, no relaxed gate.
- No modification to the bridge or any other read-only file.

### 4.4 Bridge-side v6 contributions (parallel subtask, NOT in `external_auto_balance.py`)
The measured after-side also benefits from two bridge optimizations owned by another
subtask in `external_sim_bridge.py`; they are listed here only to make the e2e delta
attributable, and are **not** changes to this task's balancer:
- **Parallel worker spawn** — `SubprocessSimPool.__init__` constructs its `num_workers`
  adapters on a temporary thread pool instead of a serial for-loop.
- **Chunk dispatch in `simulate_batch`** — one thread per worker loops `simulate_match` over
  its assigned chunk and writes outcomes back by global index; errors are joined and
  re-raised without closing the pool. 1-worker / 4-worker / single-adapter triple check
  reports 0 mismatch.

## 5. Bit-for-bit parity evidence

### 5.1 Comparator policy
`python/test_auto_balance_perf_parity.py` deep-compares the optimized result against the
saved frozen-baseline JSON with exact equality: numbers use `==` (exact float equality),
types must match, and list order must match.

**Excluded (non-statistical, run/release-varying) fields:**

| Excluded key | Reason |
|---|---|
| `elapsed_s` (top-level and inside `final_gate_report`) | Wall-clock seconds; a timing measurement, not a statistic. |
| `version`, `bridge_version`, `verideck_version` | Release version strings: the frozen v5.2.0 baseline reports `5.2.0` while the v6.0.0 working tree reports `6.0.0`. Not statistical outputs. |

**Recorded v6 schema additions (non-statistical, present only in the optimized report):**
`final_gate_report.absolute_health_gate_passed`, `final_gate_report.relative_regression_gate_passed`,
`final_gate_report.gate_scope`, `final_gate_report.gate_reasons_scope`,
`final_gate_report.thresholds` (and its threshold sub-keys). These are diagnostic
threshold/scope/boolean fields emitted by the v6 bridge report; they do not alter any
baseline statistic. The comparator lists them separately and does not count them as errors.

**Not excluded (compared as fixed inputs/statistics):** `train_seed`/`holdout_seed`/
`final_seed`/`seed`/`seed_str`; `first_player_wr`, exploitability, entropy, OTK/loop rates,
losses, deltas, preservation scores, Pareto frontier, gate reasons, cross-version metrics,
witness replay logs, and deterministic labels.

### 5.2 Test results
- `test_mock_parity_against_baseline` — **PASS** (0 fatal field diffs)
- `test_cpp_parity_against_baseline` — **PASS** (0 fatal field diffs)
- `test_optimized_determinism_two_runs` — **PASS** (two consecutive optimized runs identical)

```
[parity] pass=3 skip=0 fail=0
```

The benchmark harness independently reports `parity_diffs=0` for both fixtures against the
frozen HEAD baseline JSONs.

## 6. Residual bottlenecks

1. **Parent RPC/serialization still leaves residual cost on the Python fixture.** Each match
   is a process round trip: JSON encode/decode + queue handoff + thread locks + future wait.
   The bridge chunk dispatch removes the per-request future/queue hop in the common path,
   but JSON encode/decode and per-match parent work remain; this lives in the read-only
   bridge and cannot be reduced from the auto-balancer.
2. **Distinct candidate commands still need their own child pool.** A bridge pool binds its
   command at construction; every new parameter vector needs a fresh engine child. The cache
   only deduplicates repeated/shared commands. Reducing per-child spawn cost further would
   require bridge-side changes (e.g. a relaunching persistent fleet), out of scope here.
3. **The C++ binary is not child-compute-bound (corrected in v6.1, see §9.2–§9.3).** The
   standalone demo engine runs a match in ~0.06 ms; the residual is the per-match sync
   RPC round-trip over ~63 k matches. Pool spawn and dispatch overhead are a small share;
   reuse/dispatch optimization moves wall time only modestly (1.54× in the v6.1 re-measure).
4. **Evaluation cache is largely redundant with `seen_keys`** within Stage 1; Stage 2/3 use
   disjoint seeds and cannot reuse Stage-1 snapshots.
5. **Timing noise.** The C++ after series includes one 12.04 s rep; the C++ before series
   one 19.24 s rep, so its median carries some scheduling variance. The mock before series
   is tight (25.38–25.66 s) in this run.

## 7. Reproduction commands

```powershell
# From repo root D:\Workspace\VeriDeck

# 1. Isolated before/after benchmark (3 reps each, median; writes build/perf_baseline/)
python benchmarks/run_auto_balance_speedup.py --reps 3 --workloads mock,cpp --micro-pool-reps 5

# 2. Bit-for-bit parity + determinism suite
python python/test_auto_balance_perf_parity.py

# 3. Bundled self-tests (acceptance)
python python/external_auto_balance.py --self-test --workers 4
python python/external_auto_balance.py --self-test-3d --workers 4

# 4. UTF-8 integrity (owned files clean; other parallel edits may be flagged separately)
python python/check_utf8.py
```

Artifacts land under `build/perf_baseline/` (gitignored, temporary):
`<tag>_result.json` (frozen-baseline before output), `<tag>_after_result.json`,
`<tag>_before.json` / `<tag>_after.json` (raw per-phase runs), `<tag>_micro_*.json`,
`speedup_summary.json` (raw reps + medians + speedup + schema additions + import paths),
`phase_runner.py`, and selftest/parity logs.

## 8. Boundaries, risks and notes

- **Determinism:** pool reuse does not alter RNG seeds or order; the bridge guarantees
  1-worker vs N-worker bit-for-bit parity. The evaluator cache returns an already-built
  result dict; entries are read-only after append, so no shared-mutation hazard exists.
- **Process count:** distinct candidate pools stay alive until `close_all()` at run end.
  Memory is bounded by the number of unique commands, not by the number of matches. On an
  early exception, pools are reclaimed by adapter/pool `__del__` finalizers.
- **Baseline freshness:** the frozen `before_pkg` is captured from `HEAD`; if the bridge or
  balancer later changes snapshot statistics, refresh the baseline JSONs by re-running
  `run_auto_balance_speedup.py` before re-checking parity.
- **Scope of measured speedup:** the e2e ratio combines (a) this task's auto-balancer pool
  reuse / eval cache, (b) the bridge parallel worker-spawn, and (c) the bridge chunk
  dispatch; the micro-pool control isolates the bridge spawn contribution. (b)/(c) are
  parallel-subtask bridge changes, not part of `external_auto_balance.py`.
- **Release state:** the numbers in this report were measured before the repository-wide
  v6.0.0 version bump; the frozen baseline package remains v5.2.0 by design. After the bump
  the working tree reports `6.0.0`; version strings are excluded from parity by the
  comparator (see §5.1), and `[parity] pass=3 skip=0 fail=0` was re-confirmed. No
  git commit/tag/push is performed by the benchmark task itself.

---

## 9. v6.1.0 re-measurement and residual profile

### 9.1 Re-measured isolated baseline (3 reps, median, workers=4)

Re-run after the v6.1 thresholds-block change (C++ `verify-patch` report snapshot; no
statistical/RNG/dispatch change). Frozen baseline is still `HEAD` v5.2.0; after is the
current working tree.

| Workload | Before median | After median | Speedup | Reps (before / after, s) |
|---|---:|---:|---:|---|
| Mock Python stdio arena | 26.92 s | 12.51 s | **2.15×** | 26.918, 27.726, 26.281 / 12.511, 12.113, 12.535 |
| C++20 arena binary | 16.33 s | 10.57 s | **1.54×** | 16.328, 16.754, 16.293 / 10.569, 10.996, 10.116 |

Micro-pool construction control:

| Workload | Before construct | After construct | Construct speedup |
|---|---:|---:|---:|
| Mock | 0.776 s | 0.276 s | **2.81×** |
| C++ | 0.176 s | 0.055 s | **3.20×** |

The harness reports `parity_diffs=3` on both fixtures; those three are the version-string
fields (`version`, `bridge_version`, `verideck_version`: `5.2.0` vs current), which the
dedicated parity suite excludes as non-statistical. `test_auto_balance_perf_parity.py`
reports `[parity] pass=3 skip=0 fail=0`.

### 9.2 After-phase decomposition (C++ arena, one instrumented run)

Instrumented the after-phase `run_external_auto_balance` (same fixed seeds/kwargs as the
harness; `workers=4`). Wall-time split:

| Stage | Time | Notes |
|---|---:|---|
| Total e2e | 12.081 s | one instrumented sample |
| `evaluate_external_snapshot` calls | 8.961 s | 26 snapshots, median 0.334 s |
| `simulate_batch` wall (inside snapshots) | 9.335 s | 2652 batches, **63,236 matches**, 23.8 matches/batch avg |
| Fresh pool spawns | 1.020 s | 18 distinct commands, median 0.056 s |
| Other (balancer Python / numpy / audit / report) | 2.100 s | residual |

Single-match micro-breakdown on the C++ arena (60–80 match samples):

| Component | Per match |
|---|---:|
| Engine compute (raw binary, pre-built lines) | **0.06 ms** |
| Parent RPC wait (pipe round-trip + reader wakeup) | 0.182 ms |
| JSON encode (`dumps`, compact separators) | 0.025 ms |
| JSON decode (`loads`) | 0.017 ms |
| Pure Python serialization micro-bench | dumps 0.006 ms / loads 0.003 ms |

### 9.3 Corrected residual analysis

The v6.0 note §6.3 described the C++ fixture as "child-compute-bound". The v6.1 profile
corrects that: **the standalone C++ demo engine per match is ~0.06 ms and is not the
bottleneck.** The C++ arena binary is a dependency-free demo (`examples/cpp_stdio_arena/
arena_server.cpp`, links no `verideck_core`); the harness does not exercise the verideck
MCTS core in this workload.

The residual after-phase cost is the **sync JSON-Lines per-match process round-trip** over
~63 k matches: one request line written + flushed, one reply line read through the
background reader thread, per match, per adapter. JSON encode/decode and object churn are
measured at microseconds; the ~0.18 ms per-match wait is Windows pipe round-trip latency
plus thread/queue scheduling, which cannot be removed in the bridge alone.

### 9.4 What was and was not changed for v6.1 perf

- **No additional bridge/balancer dispatch change landed this round.** The v6.0 persistent
  pool cache, Stage-1 evaluation cache, parallel worker spawn, and chunk dispatch remain
  the owned-code optimizations; the v6.1 change set was the C++ threshold-snapshot block
  (statistically inert).
- **Why the C++ fixture does not reach 2× from the owned side.** The remaining lever is a
  batch wire protocol (several requests per write, several replies per read), which would
  have to be implemented on both the bridge and every engine backend (the demo arena and
  the Python mock), and would touch the replay JSON-Lines contract. That is outside this
  subtask's writable scope and the frozen replay format; it is listed as a future option,
  not implemented here.
- **Honest status:** C++ e2e **1.54×** (target 2× not met in this scope); mock **2.15×**;
  pool construction **3.20×** on C++. No match was removed, no search budget, RNG order,
  threshold, or output field was relaxed to gain time; parity stays `pass=3 fail=0`.

---

## 10. v6.2.0 batch JSON-Lines RPC (target: eliminate per-match RPC round-trip)

### 10.1 Final clean 3-rep run (median, workers=4, frozen HEAD v5.2.0 baseline)

| Workload | Before median | After median | Speedup | Reps (before / after, s) |
|---|---:|---:|---:|---|
| Mock Python stdio arena | 38.37 s | 12.20 s | **3.15×** | 38.243, 38.369, 39.217 / 12.197, 10.536, 12.241 |
| C++20 arena binary | 23.64 s | 8.29 s | **2.85×** | 23.638, 24.363, 22.697 / 8.288, 7.864, 8.434 |

Micro-pool construction control (median): Mock 1.093 s → 0.333 s (**3.28×**); C++ 0.254 s →
0.082 s (**3.11×**). This resolves the §9.4 "remaining lever": the C++ e2e target of ≥2× is
met on this clean run (2.85×); Mock reaches 3.15×.

`parity_diffs=3` on both fixtures are the version-string fields only (`version`,
`bridge_version`, `verideck_version`: `5.2.0` vs `6.2.0`). Outcome/report/witness payloads
are identical; `test_auto_balance_perf_parity.py` reports `[parity] pass=3 skip=0 fail=0`.

Machine-load disclosure: the same host was concurrently running other applications
(~60% CPU busy in one sample). Two earlier runs of the same 3-rep harness were:
- clean-ish first run: C++ 27.11 s → 9.35 s (**2.90×**), Mock 35.81 s → 11.59 s (**3.09×**);
- concurrent with reviewer tests (noisy): C++ 31.50 s → 17.72 s (**1.78×**), Mock 52.69 s →
  17.87 s (**2.95×**).

The final clean run above is the reported headline; the 1.78× noisy C++ sample is kept here
to bound expected variance on a loaded Windows host. No workload, RNG, search budget or
threshold was changed; only RPC framing/negotiation changed (capability opt-in,
`BATCH_MAX_MATCHES=64`, scaled timeout capped at 300 s, strict response validation).

### 10.2 Scope and compatibility

- `info.capabilities:["simulate_batch"]` is opt-in; adapters not advertising it keep the
  legacy one-`simulate`-per-match path (verified by legacy adapter/pool tests).
- Shipped reference servers (C++ arena, mock, LoCM, Essence-Wars, Python/Node SDK) advertise
  the capability and implement ordered `{"results":[...]}` replies.
- Replay/seed semantics unchanged; batch outcome equality is asserted for C++ arena, mock,
  and pool modes, and the frozen-baseline parity suite covers report/witness equality.
