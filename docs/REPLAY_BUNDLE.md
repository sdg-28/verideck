# Replay Bundle — `verideck.replay.v1` (v6.0-alpha 可信交付层)

**Milestone:** VeriDeck v6.0-alpha · Trusted Delivery Layer — shipped in the backward-compatible
release **v5.2.0** (MINOR per SemVer §7; v6.0-alpha is a product milestone name, not a SemVer tag).

A **Replay Bundle** is a self-describing, content-addressed record of every input
needed to rebuild one VeriDeck balance gate call and reproduce its verdict: the
master seed, resolved search budget, threshold snapshot, base/patched engine
commands, the normalized deterministic witness, and the expected verdict block.

The bundle is produced by the gate itself (Python bridge or C++ `verify-patch`
report), validated by a hand-written stdlib-only checker, and replayed by
re-running the same gate through the recorded commands and comparing the verdict
field-by-field.

> **Honesty boundary (read first).** A bundle guarantees **replayability** and a
> **content digest**. It is **NOT** a signed provenance container: it carries
> no cryptographic signature, no identity attestation, and does not claim to
> detect or resist tampering after the fact. Anyone can edit a bundle and
> recompute its digest; the digest only proves that two copies of a bundle match
> each other. It does **not** prove the underlying run was honest, nor that the
> engine binary is untampered.

---

## 1. Schema

JSON Schema: [`docs/schemas/verideck.replay.v1.schema.json`](schemas/verideck.replay.v1.schema.json)
(schema constant `verideck.replay.v1`).

### Top-level fields

| Field | Type | Semantics |
|---|---|---|
| `schema` | const string | Always `"verideck.replay.v1"`. |
| `bundle_id` | string (64-hex) | Content-addressable sha256 of the canonical JSON of every bundle field except `bundle_id`. |
| `created_at` | string (ISO-8601 UTC) | Timestamp the bundle was produced. |
| `producer` | object | `{name, version, generator}` — producing component and entry point. |
| `environment` | object | Platform / OS / arch / Python version / engine; compiler info optional for C++ bundles. |
| `subject` | object | What was gated: kind, rules file, patch file/label, modified cards, fingerprints. |
| `determinism` | object | Seed, resolved `search_budget`, `thresholds` snapshot, `budget_tier`. |
| `commands` | object | `base` / `patched` / `replay` argv lists. |
| `witness` | object \| null | Normalized deterministic witness from the source report, or `null`. |
| `verdict` | object | Expected gate outcome: `gate_passed`, `gate_reasons`, `exit_code`, losses, `cross_version`. |
| `source_report` | object | Source report `mode`, `sha256`, optional `path`. |
| `replay_contract` | object | `compare_fields`, `tolerance`, `expect_exit_code`, `notes`. |

### `subject`

| Field | Semantics |
|---|---|
| `kind` | `"external_patch_gate"` (Python JSON-Stdio bridge) or `"cpp_patch_verify"` (C++ `verideck_cli --verify-patch`). |
| `rules_file` | Ruleset file path or adapter name recorded in the source report. |
| `rules_fingerprint` | sha256 of the rules file bytes when a readable path was available; empty string otherwise. |
| `patch_file` | Patch JSON file path, or `null`. |
| `patch_label` | Human patch label from the source report. |
| `patch_sha256` | sha256 of the patch file bytes when available; `null` otherwise. |
| `modified_cards` | Modified-card entries copied verbatim from the source report. |

### `determinism`

| Field | Semantics |
|---|---|
| `seed` / `seed_str` | Master seed; `seed_str` is the exact decimal string (avoids 53-bit float truncation). |
| `search_budget` | Resolved budget snapshot. External gate: `pop_size`, `generations`, `psro_rounds`, `holdout_games` (pairs = `holdout_games / 2`), `red_pop_size`, `red_generations`, `budget_tier`. C++ verify-patch: `games`, `skill_games`, `ismcts_iters`, `ablation_pairs`, `psro_rounds`, `red_team_enabled`, `red_team_holdout_games`, `cross_version_games` (the current C++ report does not record a `threads` field; if a future report adds one, replay forwards it as `--threads`). Named tiers / `adaptive` are recorded as-is and replay via `--budget-tier <tier>` so the bridge reconstructs the identical config; only `custom` replays via explicit numeric flags (`--pop-size`, `--generations`, `--psro-rounds`, `--holdout-pairs`, derived as `holdout_games / 2`). |
| `thresholds` | Full `GateThresholds` snapshot: `max_first_player_dev`, `abs_max_first_player_dev`, `max_exploitability`, `max_exploit_increase`, `max_cross_version_exploit`, `cross_version_ci_threshold`, `cross_version_topup_ci_floor`, `cross_version_topup_target_pairs`, `enable_cross_version_topup`, `max_otk_rate`, `min_entropy_drop`. |
| `budget_tier` | Named tier (`tiny`/`fast_ci`/`standard`/`thorough`/`research`), `custom`, `adaptive`, or the source report's own tier label. |

### `verdict`

| Field | Semantics |
|---|---|
| `gate_passed` | Boolean gate outcome. |
| `gate_reasons` | List of human-readable gate violation strings (empty on PASS). |
| `exit_code` | Process exit code the gate produced: `0` PASS, `2` FAIL. |
| `base_loss` / `patched_loss` / `loss_delta` | Composite balance losses and patched-minus-base delta. |
| `cross_version` | Cross-version block copied verbatim from the source report. |

### `replay_contract`

| Field | Semantics |
|---|---|
| `compare_fields` | Dotted paths compared on replay (e.g. `gate_passed`, `base_loss`, `cross_version.ci_low`, `cross_version.top_up_final_pairs`). |
| `tolerance` | Float absolute tolerance, default `1e-9`. Booleans, strings, lists, and dicts are compared exactly. |
| `expect_exit_code` | Expected replay process exit code (`0` or `2`). |
| `notes` | Human-readable determinism notes. |

---

## 2. Commands

The CLI wraps `python/replay_bundle.py` (also reachable as `verideck replay ...`).

```bash
# Build a bundle from an existing gate report
python python/replay_bundle.py build --gate-json report.json \
    --base-cmd "python examples/mock_stdio_combat_server.py --serve" \
    --patched-cmd "python examples/mock_stdio_combat_server.py --serve" \
    --out bundle.json

# Validate a bundle (schema + digest consistency); exit 0 valid, 2 invalid
python python/replay_bundle.py validate bundle.json

# Rebuild the recorded gate and compare the verdict; exit 0 consistent,
# 2 inconsistent, 1 environment/invocation error
python python/replay_bundle.py replay bundle.json --out replay_result.json --workers 1

# In-process self-test (<10s)
python python/replay_bundle.py --self-test
```

C++ `cpp_patch_verify` bundles:

```bash
python python/replay_bundle.py build --gate-json cpp_report.json --kind cpp_patch_verify \
    --cli build/verideck_cli.exe --rules-file rules/core_duel.card \
    --patch-file patch.json --out cpp_bundle.json
python python/replay_bundle.py replay cpp_bundle.json
```

The C++ binary is auto-discovered at `build/Release/verideck_cli.exe`,
`build/verideck_cli.exe`, or `build/verideck_cli`; `--cli PATH` overrides. If no
binary is present, `build`/`validate` still work; `replay` exits `1` with a
clear message.

### Producing a bundle during a gate run

The Python bridge writes a bundle alongside its report:

```bash
python python/external_sim_bridge.py \
    --base-cmd "python examples/mock_stdio_combat_server.py --serve --label base" \
    --patched-cmd "python examples/mock_stdio_combat_server.py --serve --label clean" \
    --seed 35001 --pop-size 6 --generations 1 --psro-rounds 1 --holdout-pairs 4 \
    --out-json report.json --replay-bundle-out bundle.json
```

---

## 3. Determinism contract

- **Float tolerance.** Numeric verdict fields are compared with absolute
  tolerance `1e-9`. `gate_passed`, strings, reason lists, witness logs, and
  nested dicts/lists are compared **exactly**.
- **Bit-for-bit parity** is only guaranteed on the **same platform, the same
  engine/binary version, and the same floating-point behavior** (same CPU ISA,
  same compiler/standard-lib math, same thread count where it affects RNG
  ordering). Cross-platform or cross-version runs may legitimately produce small
  float drift; on mismatch the replayer lists every differing field with its
  expected and actual value.
- The bundle records the **resolved** search budget and threshold snapshot, so
  replay reconstructs the same gate call. Named tiers (`tiny`/`fast_ci`/
  `standard`/`thorough`/`research`) and `adaptive` replay via
  `--budget-tier <tier>`; `custom` replays via explicit numeric flags; the patch
  label is forwarded as `--label`; top-up settings map to `--no-cv-topup` /
  `--cv-topup-target-pairs`.
- `seed_str` is preserved verbatim so 63/64-bit seeds are not truncated by
  JavaScript/53-bit hosts.

### Replay procedure

1. Validate the bundle (schema + digest).
2. Rebuild the gate command from `commands.base` / `commands.patched` plus the
   `determinism` snapshot (external bridge) or the C++ `verify-patch` argv
   (`--rules`, `--verify-patch`, `--games`, `--iterations`, `--psro-rounds`,
   `--no-red-team` when `red_team_enabled` is false, `--seed`, `--out`;
   `skill_games`/`ablation_pairs`/red-team holdout counts are derived inside
   the binary and are not CLI flags).
3. Delete any stale temporary report, run the gate to a per-process temporary
   report under `build/replay_bundle_test/` (removed before each run; a crash
   exit code other than 0/2 raises an error instead of reading stale output),
   then compare. UTF-8 is forced for the child process.
4. Compare `bundle.verdict` against the replayed report along
   `replay_contract.compare_fields`; verify the exit code and the witness.
5. Report `CONSISTENT` (exit 0) / `INCONSISTENT` (exit 2) / error (exit 1),
   with a field-by-field difference list.

---

## 4. Witness replay definition

**Witness replay = re-run the same gate and check that the deterministic witness
entry recorded in the bundle matches the replayed report.** It is **not** a
standalone single-match replay engine run.

The bundle's `witness` is normalized with `cross_version.witness` taking
precedence and `failure_witness` used as fallback (the same precedence is used
when checking the replayed report). Recorded fields include `seed_str`,
`causal_flip`, `replay_log`, and any
available build/seat/winner/turns fields (`p0_build`/`p1_build` or
`br_deck`/`meta_deck`, `base_winner`/`base_turns`,
`patched_winner`/`patched_turns`, `br_first`).

On replay:

- If the bundle recorded no witness, the replayed report must also produce none.
- Otherwise the witness `seed_str` must match; `causal_flip` and `replay_log`
  equality are checked when present in the bundle.
- A missing witness or a field mismatch is reported as a difference and fails
  the replay.

The witness replay cross-check is a determinism signal, not a guarantee that the
logged event history is tamper-proof.

---

## 5. Environment / compiler information

`environment` records:

- `platform` (`sys.platform`: `win32`/`linux`/`darwin`),
- `os` (`platform.platform()` release string),
- `arch` / `machine` (`platform.machine()`, `platform.node()`),
- `python_version`,
- `engine` (adapter/engine identifier from the source report, or `--engine-name`),
- optional `engine_version` (`--engine-name` / `--engine-version` on the bridge
  and `replay_bundle.py build`),
- optional `compiler` / `compiler_version`: for C++ bundles, auto-detected from
  `build/CMakeCache.txt` (`CMAKE_CXX_COMPILER` / `CMAKE_CXX_COMPILER_VERSION`)
  when present; otherwise `null`.

This metadata is descriptive: it helps explain why a replay drifted on another
machine, but it is not itself signed or attested.

---

## 6. Integration with gate JSON and HTML reports

### Gate JSON

When `--replay-bundle-out` is given, the bridge writes the bundle and attaches a
lightweight `replay` metadata block to the report written via `--out-json`
(when the flag is omitted the report is not modified and no pointer block is
added, so a report never references a bundle that was not persisted):

```jsonc
"replay": {
  "schema": "verideck.replay.v1",
  "bundle_file": "path/to/bundle.json",
  "bundle_digest": "<bundle_id>",
  "commands": { "base": [...], "patched": [...], "replay": [...] },
  "seed_str": "35001",
  "environment": { ... },
  "thresholds": { ... },
  "witness_seed_str": "...",
  "replay_command": [...]
}
```

**Source report digest.** `source_report.sha256` is the sha256 of the canonical
JSON of the source report **with any `replay` block removed**. The bundle is
built before the `replay` metadata block is attached, so the hash matches the
pre-augmentation report; the saved `--out-json` report intentionally carries the
`replay` pointer on top of that hashed base.

### HTML report

`python/analyze_report.py` renders a compact **"Replay Bundle · Trusted Replay"**
section in the patch-verify HTML when the report carries a `replay` block:
schema, bundle digest (first 16 hex chars), seed, base/patched commands, and the
replay command. Reports without a `replay` block render unchanged.

---

## 7. Scope and limitations

- External gate replay re-invokes the Python bridge CLI. Thresholds other than
  the top-up target/enable flag are CLI-defaulted at replay time; the bundle
  records the snapshot for audit, but the bridge CLI does not expose every
  threshold as a flag.
- C++ replay reconstructs `--games` / `--iterations` / `--psro-rounds` /
  `--no-red-team` / `--seed` (and `--threads` only if a report records it) from
  the report budget; `skill_games`, `ablation_pairs`, and red-team holdout
  counts are derived inside the binary and are not CLI flags. The binary's
  default thread count is used at replay; the C++ verify-patch result is
  deterministic per seed regardless of thread count.
- Missing tools, unreachable external servers, or a missing C++ binary produce
  an exit-1 replay error, not an inconsistent verdict.
- The bundle does not sign engine binaries, rules files, or patch files beyond
  recording their sha256 fingerprints; fingerprint equality between two runs
  does not establish provenance.
