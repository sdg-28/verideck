# Replay Bundle Provenance — `verideck.replay.v1`

**Status:** Optional out-of-band build-provenance record. The bundle never embeds
a cryptographic signature; attestations are produced by CI and verified
separately. Local `validate`/`replay` never require an attestation.

## 1. What the provenance block records

A bundle may carry an optional top-level `provenance` object:

```jsonc
"provenance": {
  "scheme": "github-artifact-attestation",   // or "unsigned"
  "status": "external-attestation",          // or "unsigned"
  "subject": "bundle_file",
  "subject_digest": "",                       // reserved; digest verified against the file
  "attestation_file": "",                    // expected .jsonl when captured; empty otherwise
  "verify_command": "gh attestation verify <bundle.json> -R sdg-28/verideck",
  "note": "GitHub OIDC build provenance; attestation is not embedded in the bundle; local validate/replay does not require it"
}
```

- `scheme = "unsigned"` records an intentional absence of attestation. A bundle
  must never claim a signature that was not produced.
- `subject_digest` is intentionally empty. The attestation digest is verified
  against the on-disk bundle file; embedding `bundle_id` here would create a
  self-referential digest cycle.
- The block is part of the bundle digest (`bundle_id`), so editing it after the
  fact is detected by the validator's digest check.

## 2. Threat model

### What an attestation proves

When the bundle file is attested by the GitHub Actions workflow that built it, a
successful `gh attestation verify` establishes that:

- the bundle bytes correspond to an attestation issued by a workflow run in the
  recorded repository (`sdg-28/verideck`);
- the attestation was signed via GitHub OIDC (keyless; no long-lived signing
  material on a developer machine);
- any post-build edit to the bundle changes the file digest and fails
  verification.

### What it does **not** prove

- that the replay verdict, test logic, or balance rules are correct;
- that the engine binary, rules file, or patch file are untampered (their
  fingerprints are recorded, but equality between runs is not provenance);
- that no secret leaked into the report;
- that an attestation exists when the bundle was produced locally or outside
  CI. An attestation absent from the block is a `skipped` verification, not a
  verified one.

### Keyless hosting constraints

- GitHub artifact attestations use OIDC identity tokens; no persistent signing
  key is stored by this project.
- Public repositories on GitHub Free are supported; the verify step requires
  the `gh` CLI (or an equivalent in-toto verifier) and network access to
  GitHub's attestation API.

## 3. CLI

| Command | Exit code | Meaning |
|---|---|---|
| `replay_bundle.py verify-provenance bundle.json` | `0` | Attestation verified. |
| `replay_bundle.py verify-provenance bundle.json` | `3` | Skipped: no provenance record, or `gh` is not installed. Not a failure. |
| `replay_bundle.py verify-provenance bundle.json` | `1` | Verification failed (invalid, tampered, unverifiable). |

`replay_bundle.py replay bundle.json --require-provenance` aborts before invoking
the gate when provenance verification cannot succeed (exit `1`); without the
flag, a missing attestation never blocks a consistent replay.

`build --provenance-scheme github-artifact-attestation` records the scheme in
the bundle; `provenance-attach` attaches the same record to an existing bundle
and recomputes `bundle_id`.

## 4. Relationship to SLSA and in-toto

- GitHub artifact attestations build on the **in-toto attestation** format and
  record a build-provenance predicate describing the workflow, inputs, and
  materials (see references below).
- This project adopts GitHub artifact attestation as a lightweight build
  provenance signal. It is **not** an SLSA Level 2 or Level 3 certification:
  hermetic builds, isolated builders, and reproducibility guarantees are out
  of scope here. The bundle's own determinism contract (same platform/engine/
  seed/budget/thresholds) is the local reproducibility guarantee.

## 5. Verification command

```bash
# gh CLI required
gh attestation verify bundle.json -R sdg-28/verideck
# If an attestation bundle was saved locally:
gh attestation verify bundle.json -R sdg-28/verideck --bundle replay_bundle.json.attestation.jsonl
```

The verifier checks the attestation signature and claims against the recorded
repository. A missing `gh` or offline machine cannot verify; that is reported
as skip (`3`), never as a fabricated success.

## 6. CI integration (for the CI agent)

1. The gate produces the bundle through `external_sim_bridge.py
   --replay-bundle-out` or through `replay_bundle.py build --gate-json ...`.
2. The workflow attests the bundle file with
   [`actions/attest-build-provenance`](https://github.com/actions/attest-build-provenance)
   (`subject-path` pointing at the bundle JSON).
3. A bundle produced without the attestation step can carry the record later:
   `replay_bundle.py provenance-attach bundle.json --provenance-scheme
   github-artifact-attestation --attestation-file <expected.jsonl>`.
4. Replay in CI runs `verify-provenance` only when the workflow identity is
   trusted; local replay stays attestation-optional.

## 7. References

| Reference | Trust level | Notes |
|---|---|---|
| GitHub Docs — Using artifact attestations to establish provenance for your builds | High (official) | https://docs.github.com/en/actions/security-for-github-actions/using-artifact-attestations/using-artifact-attestations-to-establish-provenance-for-your-builds |
| `actions/attest-build-provenance` (GitHub Action) | High (official action) | https://github.com/actions/attest-build-provenance |
| `gh attestation verify` manual | High (official CLI manual) | https://cli.github.com/manual/gh_attestation_verify |
| SLSA — Supply-chain Levels for Software Artifacts | High (community standard) | https://slsa.dev/ |
| in-toto — attestation framework | High (community standard) | https://in-toto.io/ |
