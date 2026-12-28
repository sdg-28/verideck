# VeriDeck External Engine SDK Quickstart (`verideck.sim.v1`)

Connect any external game simulator (Python, Node.js, C++20, Unity C#, Rust, Go) to VeriDeck's **2-Stage Adaptive CI Gate**, **Decision-First Workbench**, and **Preservation-Aware Auto-Balancer** in under 5 minutes without touching VeriDeck's C++ core or `.card` DSL.

---

## 1. Python SDK (`sdk/python/verideck_sdk.py`)

Zero external dependencies. Automatic thread-safe `stdout -> stderr` redirection prevents accidental `print()` logs from corrupting the JSON-Lines RPC stream.

```python
from sdk.python.verideck_sdk import CatalogItem, MatchResult, VeriDeckServer

class MyBattleServer(VeriDeckServer):
    name = "MyGame_v1.0"
    build_size = 3

    def catalog(self):
        return [
            CatalogItem(id=0, name="Guardian", ax0=0.0, ax1=2.0, cost=2, role="tank"),
            CatalogItem(id=1, name="Striker",  ax0=1.0, ax1=3.0, cost=3, role="dps"),
            CatalogItem(id=2, name="Mystic",   ax0=2.0, ax1=3.0, cost=3, role="support"),
            # ... at least build_size items
        ]

    def simulate(self, build_p0, build_p1, seed, record_replay=False):
        # MUST be 100% deterministic in (build_p0, build_p1, seed)
        ...
        return MatchResult(winner=0, turns=6, replay_log=["R1: ..."] if record_replay else [])

if __name__ == "__main__":
    MyBattleServer().serve_stdio()
```

Built-in checks (no third-party dependencies):

```bash
python sdk/python/verideck_sdk.py --self-test
python sdk/python/verideck_sdk.py --demo        # verbose demo server with intentional print() noise
```

`--self-test` runs 9 in-process negative validation cases (invalid `winner`/`turns`/`fast_otk`/`replay_log`/catalog fields must raise `ValueError`) and then drives the demo server through the full `verideck.sim.v1` doctor (handshake, determinism, replay witness, throughput, graceful quit) with a **zero-warning** gate.

`MatchResult` wire validation is strict: `winner` must be an `int` in `{-1, 0, 1}` (bool rejected), `turns` an `int >= 1`, `fast_otk`/`infinite_loop` must be `bool`, and `replay_log` must be a `list[str]`.

> **Upgrade note (v4.1.0 → v4.2.0 strict validation)**: v4.1.0 silently coerced non-boolean flags and non-string `replay_log` elements; v4.2.0 raises `ValueError`. Simulators that emitted schema-compliant values are unaffected; update any adapter that relied on coercion (the same change applies to the Node.js SDK below).

---

## 2. Node.js ES-Module SDK (`sdk/node/verideck_sdk.mjs`)

Zero dependencies. Automatically redirects `console.log`/`info`/`debug` to `stderr` and enforces `verideck.sim.v1` schema compliance.

```js
import { serveVeriDeck } from "./sdk/node/verideck_sdk.mjs";

serveVeriDeck({
  name: "MyNodeGame_v1.0",
  buildSize: 3,
  catalog: [
    { id: 0, name: "Guardian", ax0: 0, ax1: 2, role: "tank", cost: 2 },
    { id: 1, name: "Striker",  ax0: 1, ax1: 3, role: "dps",  cost: 3 },
    { id: 2, name: "Mystic",   ax0: 2, ax1: 3, role: "support", cost: 3 },
  ],
  simulate(buildP0, buildP1, seed, recordReplay) {
    return {
      winner: 0, turns: 6, fast_otk: false, infinite_loop: false,
      replay_log: recordReplay ? ["R1: ..."] : [],
    };
  },
});
```

Built-in checks (zero Python dependency, pure Node.js >= 18):

```bash
node sdk/node/verideck_sdk.mjs --self-test
node sdk/node/verideck_sdk.mjs --demo          # verbose demo server with intentional console.log noise
```

`--self-test` spawns `--demo` over real stdio JSON-Lines and verifies: `info` handshake (`protocol_version`/`catalog`/`axes`), 64-bit `seed_str` BigInt precision above 2^53, strict determinism, replay witness, ordered `simulate_batch` parity with single `simulate`, structured unknown-op error, `quit` exit code 0, stdout isolation (noisy `console.log` lands on `stderr`), plus 4 negative validation cases (`fast_otk`, `infinite_loop`, `replay_log`, `winner`). As with the Python SDK, `MatchResult` validation rejects non-boolean flags, non-string `replay_log` elements, and out-of-range `winner`.

> **v5.1.0**: `validateMatchResult` is now a named export of `sdk/node/verideck_sdk.mjs`, so custom Node servers can reuse the SDK's strict result validation directly (`import { validateMatchResult } from "../../sdk/node/verideck_sdk.mjs"`). The reference template `examples/sdk_templates/node_stdio_server.mjs` does exactly that (still zero npm dependencies) and passes `verideck doctor`.

> **Upgrade note (v4.1.0 → v4.2.0 strict validation)**: v4.1.0 silently coerced non-boolean `fast_otk`/`infinite_loop` flags and non-string `replay_log` elements; v4.2.0 rejects them with `ValueError` (Python) / a structured `{"error": ...}` frame (Node). Simulators that emitted schema-compliant values are unaffected; update any adapter that relied on coercion.

---

## 3. Other Languages (C++20, Unity C#, Go, Rust)

Ready-to-compile zero-dependency templates implementing `verideck.sim.v1` ([JSON Schema](schemas/verideck.sim.v1.schema.json)):
- **C++20**: `examples/cpp_stdio_arena/arena_server.cpp` (`~4,000+ matches/sec`)
- **Unity / .NET C#**: `examples/sdk_templates/UnityHeadlessServer.cs`
- **Go (stdlib)**: `examples/sdk_templates/go_stdio_server.go`
- **Rust (zero-crate)**: `examples/sdk_templates/rust_stdio_server.rs`
- **Node.js ES module**: `examples/sdk_templates/node_stdio_server.mjs` (reuses `validateMatchResult` from the Node SDK)

Static template ↔ schema consistency check (no `dotnet`/`go`/`rustc` needed; v5.1.0):

```bash
python python/sim_protocol.py --check-templates        # 4 templates must each contain the schema-required verideck.sim.v1 tokens
python python/verideck_cli.py doctor --cmd "node examples/sdk_templates/node_stdio_server.mjs --demo"
```

The **required** `--check-templates` tokens are derived from `docs/schemas/verideck.sim.v1.schema.json` (`$defs`), so C#/Go/Rust/Node templates cannot silently drop a required protocol field; the check runs in `sim_protocol.py --self-test` and in CI. The optional-token subset is a curated in-production list (hand-maintained, not exhaustive): schema optional properties not enforced on every template (`axis_names`, `seed_str`, `record_replay` — the Rust template omits `record_replay`) are reported verbatim under `optional_not_enforced`. The C#/Go/Rust templates are still **not compiled** on this machine (no `dotnet`/`go`/`rustc` installed) — the static check is not a substitute for compiling them in an environment that has those toolchains.

---

## 4. Validate Your Server with `verideck doctor`

Always verify handshake version, determinism, replay witnesses, throughput, and clean shutdown before enabling CI:

```bash
python python/verideck_cli.py doctor --cmd "python sdk/python/verideck_sdk.py --demo"
python python/verideck_cli.py doctor --cmd "node sdk/node/verideck_sdk.mjs --demo"
```

Common pitfalls caught automatically by `verideck doctor`:
- **Non-deterministic RNG**: Using `Math.random()` or unseeded `random` instead of deriving RNG solely from `seed`.
- **Noisy stdout**: Printing logs to `stdout` instead of `stderr` (handled automatically by the Python & Node.js SDKs; note that on Windows, native DLLs caching `STD_OUTPUT_HANDLE` or Node.js native addons calling `fs.writeSync(1)` bypass runtime redirection and must log to `stderr` directly; VeriDeck's host bridge drains `stderr` asynchronously to prevent pipe deadlocks).
- **Empty replay logs**: Always return step-by-step events when `record_replay=true` so every CI failure produces an actionable witness.

---

## 5. Run Everything via One `verideck.project.json`

```bash
python python/verideck_cli.py init verideck.project.json --name MyGame
python python/verideck_cli.py check-config verideck.project.json
python python/verideck_cli.py run verideck.project.json
```

See [examples/verideck.project.example.json](../examples/verideck.project.example.json) and [verideck.project.v1.schema.json](schemas/verideck.project.v1.schema.json).
