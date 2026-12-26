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

---

## 3. Other Languages (C++20, Unity C#, Go, Rust)

Ready-to-compile zero-dependency templates implementing `verideck.sim.v1` ([JSON Schema](schemas/verideck.sim.v1.schema.json)):
- **C++20**: `examples/cpp_stdio_arena/arena_server.cpp` (`~4,000+ matches/sec`)
- **Unity / .NET C#**: `examples/sdk_templates/UnityHeadlessServer.cs`
- **Go (stdlib)**: `examples/sdk_templates/go_stdio_server.go`
- **Rust (zero-crate)**: `examples/sdk_templates/rust_stdio_server.rs`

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
