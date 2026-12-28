# SDK Certification Report — verideck.sim.v1 (Example)

![verideck.sim.v1 compliant](../badges/verideck-sim-v1-compliant.svg)

> This example report was produced by real `sim_protocol.py` CLI runs against the shipped
> targets checked in this repository. Re-run with the commands in `docs/SDK_CERTIFICATION.md`
> to regenerate it. Per-check results below are captured from those runs; no output is hand-authored.

## Summary

| Target | Verdict | Command | Elapsed |
|---|---|---|---|
| Node.js SDK template | `verideck.sim.v1 compliant` | `examples/sdk_templates/node_stdio_server.mjs` | 0.224 s |
| Python SDK demo server | `verideck.sim.v1 compliant` | `sdk/python/verideck_sdk.py --demo` | 0.264 s |

---

### Target: Node.js SDK template

**Command:** `examples/sdk_templates/node_stdio_server.mjs`

**Verdict:** `verideck.sim.v1 compliant`

| Field | Value |
|---|---|
| Protocol | `verideck.sim.v1` |
| Doctor version | `6.0.0` |
| Certified at (UTC) | `2026-12-28T11:01:32+00:00` |
| Command | `node examples/sdk_templates/node_stdio_server.mjs` |
| Elapsed | `0.224 s` |
| Exit code | `0` |
| Compliant | `true` |

### Checks

| Check | Status | Detail |
|---|---|---|
| Handshake / info (`handshake_info`) | PASS | name=NodeTacticalArena_v1.0; protocol_version=verideck.sim.v1; catalog_size=12; build_size=4 |
| Simulate schema (`single_simulate`) | PASS | winner=1; turns=10 |
| Determinism (`determinism`) | PASS |  |
| Replay witness (`replay_witness`) | PASS | event_count=46 |
| Throughput probe (`throughput_probe`) | PASS | matches_per_sec=1555.2; matches=40; elapsed_s=0.0257 |
| Unknown / malformed message (`robustness`) | PASS |  |
| Lifecycle / quit (`graceful_quit`) | PASS | exit_code=0 |

### Raw result summary (JSON)

```json
{
  "doctor_version": "6.0.0",
  "protocol": "verideck.sim.v1",
  "verdict": "verideck.sim.v1 compliant",
  "compliant": true,
  "command": [
    "node",
    "examples/sdk_templates/node_stdio_server.mjs"
  ],
  "elapsed_s": 0.224,
  "checks": {
    "handshake_info": {
      "passed": true,
      "errors": []
    },
    "single_simulate": {
      "passed": true,
      "errors": []
    },
    "determinism": {
      "passed": true,
      "errors": []
    },
    "replay_witness": {
      "passed": true,
      "errors": []
    },
    "throughput_probe": {
      "passed": true,
      "errors": []
    },
    "robustness": {
      "passed": true,
      "errors": []
    },
    "graceful_quit": {
      "passed": true,
      "errors": []
    }
  },
  "errors": [],
  "warnings": []
}
```

---

### Target: Python SDK demo server

**Command:** `sdk/python/verideck_sdk.py --demo`

**Verdict:** `verideck.sim.v1 compliant`

| Field | Value |
|---|---|
| Protocol | `verideck.sim.v1` |
| Doctor version | `6.0.0` |
| Certified at (UTC) | `2026-12-28T11:01:33+00:00` |
| Command | `python sdk/python/verideck_sdk.py --demo` |
| Elapsed | `0.264 s` |
| Exit code | `0` |
| Compliant | `true` |

### Checks

| Check | Status | Detail |
|---|---|---|
| Handshake / info (`handshake_info`) | PASS | name=PythonSDK_Demo_v1; protocol_version=verideck.sim.v1; catalog_size=6; build_size=3 |
| Simulate schema (`single_simulate`) | PASS | winner=0; turns=5 |
| Determinism (`determinism`) | PASS |  |
| Replay witness (`replay_witness`) | PASS | event_count=1 |
| Throughput probe (`throughput_probe`) | PASS | matches_per_sec=4807.6; matches=40; elapsed_s=0.0083 |
| Unknown / malformed message (`robustness`) | PASS |  |
| Lifecycle / quit (`graceful_quit`) | PASS | exit_code=0 |

### Raw result summary (JSON)

```json
{
  "doctor_version": "6.0.0",
  "protocol": "verideck.sim.v1",
  "verdict": "verideck.sim.v1 compliant",
  "compliant": true,
  "command": [
    "python",
    "sdk/python/verideck_sdk.py",
    "--demo"
  ],
  "elapsed_s": 0.264,
  "checks": {
    "handshake_info": {
      "passed": true,
      "errors": []
    },
    "single_simulate": {
      "passed": true,
      "errors": []
    },
    "determinism": {
      "passed": true,
      "errors": []
    },
    "replay_witness": {
      "passed": true,
      "errors": []
    },
    "throughput_probe": {
      "passed": true,
      "errors": []
    },
    "robustness": {
      "passed": true,
      "errors": []
    },
    "graceful_quit": {
      "passed": true,
      "errors": []
    }
  },
  "errors": [],
  "warnings": []
}
```
