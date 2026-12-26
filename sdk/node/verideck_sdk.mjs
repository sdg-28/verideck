#!/usr/bin/env node
/**
 * VeriDeck v4.1.0 Turnkey Node.js ES-Module SDK for External Simulators (`verideck.sim.v1`).
 *
 * Zero dependencies. Wrap any JavaScript/TypeScript combat engine in ~20 lines:
 *
 *   import { serveVeriDeck } from "./sdk/node/verideck_sdk.mjs";
 *
 *   serveVeriDeck({
 *     name: "MyNodeGame_v1.0",
 *     buildSize: 3,
 *     catalog: [
 *       { id: 0, name: "Guardian", ax0: 0, ax1: 2, role: "tank", cost: 2 },
 *       ...
 *     ],
 *     simulate(buildP0, buildP1, seed, recordReplay) {
 *       return { winner: 0, turns: 6, fast_otk: false, infinite_loop: false, replay_log: recordReplay ? ["R1..."] : [] };
 *     },
 *   });
 *
 * Safety guarantees:
 *   - Redirects `console.log` / `console.info` / `console.debug` to `stderr` while serving so
 *     accidental debug prints in game logic NEVER corrupt the JSON-Lines `stdout` RPC channel.
 *   - Explicitly negotiates `"protocol_version": "verideck.sim.v1"` with synced `ax0`/`ax1`/`axes`.
 *
 * Usage:
 *   node sdk/node/verideck_sdk.mjs --demo
 */
import path from "node:path";
import readline from "node:readline";
import { fileURLToPath } from "node:url";

export const SDK_VERSION = "4.1.0";
export const PROTOCOL_VERSION = "verideck.sim.v1";

function normalizeCatalog(catalog) {
  if (!Array.isArray(catalog) || catalog.length < 2) {
    throw new Error("catalog must contain at least 2 items");
  }
  const seen = new Set();
  return catalog.map((item, idx) => {
    const id = item.id !== undefined ? item.id : idx;
    if (typeof id !== "number" || !Number.isInteger(id) || id < 0) throw new Error(`Invalid catalog id at index ${idx}: ${item.id}`);
    if (seen.has(id)) throw new Error(`Duplicate catalog id: ${id}`);
    seen.add(id);
    if (typeof item.name !== "string" || !item.name.trim()) throw new Error(`Empty catalog name at id=${id}`);
    const cost = item.cost !== undefined ? item.cost : 1;
    if (typeof cost !== "number" || !Number.isFinite(cost)) throw new Error(`Non-finite cost on catalog item '${item.name}'`);
    const axesArr = Array.isArray(item.axes) && item.axes.length >= 2 ? item.axes : null;
    const ax0 = Number(axesArr ? axesArr[0] : (item.ax0 ?? cost));
    const ax1 = Number(axesArr ? axesArr[1] : (item.ax1 ?? 0));
    if (!Number.isFinite(ax0) || !Number.isFinite(ax1)) {
      throw new Error(`Non-finite axes on catalog item '${item.name}'`);
    }
    return {
      ...item,
      id,
      name: item.name,
      cost,
      role: String(item.role ?? ""),
      ax0,
      ax1,
      axes: [ax0, ax1],
    };
  });
}

function validateMatchResult(res) {
  const winner = res?.winner;
  const turns = res?.turns;
  if (typeof winner !== "number" || ![-1, 0, 1].includes(winner)) throw new Error(`Invalid winner ${res?.winner} (expected -1, 0, or 1)`);
  if (typeof turns !== "number" || !Number.isInteger(turns) || turns < 1) throw new Error(`Invalid turns ${res?.turns} (expected integer >= 1)`);
  return {
    winner,
    turns,
    fast_otk: Boolean(res?.fast_otk),
    infinite_loop: Boolean(res?.infinite_loop),
    replay_log: Array.isArray(res?.replay_log) ? res.replay_log.map(String) : [],
  };
}

export function serveVeriDeck({
  name = "NodeCustomGame",
  buildSize = 4,
  allowDuplicates = false,
  maxCopies = 1,
  axisNames = null,
  catalog,
  simulate,
}) {
  if (typeof simulate !== "function") throw new Error("simulate must be a function");
  const normCatalog = normalizeCatalog(catalog);
  const effMaxCopies = allowDuplicates ? Math.max(1, Number(maxCopies) || 1) : 1;
  const capacity = normCatalog.length * effMaxCopies;
  if (!Number.isInteger(buildSize) || buildSize < 1 || buildSize > capacity) {
    throw new Error(`buildSize=${buildSize} exceeds catalog capacity ${capacity}`);
  }

  // Redirect ALL stdout writes (console.log/table/dir AND process.stdout.write) to stderr
  const rawStdoutWrite = process.stdout.write.bind(process.stdout);
  const writeProto = (obj, cb) => {
    rawStdoutWrite(JSON.stringify(obj) + "\n", cb);
  };
  process.stdout.write = process.stderr.write.bind(process.stderr);
  console.log = (...args) => console.error(...args);
  console.info = (...args) => console.error(...args);
  console.debug = (...args) => console.error(...args);

  // Preserve full 63/64-bit integer seed precision (prefer exact seed_str; guard BigInt against floats/sci-notation)
  const parseExactSeed = (req, rawLine) => {
    if (typeof req.seed_str === "string" && /^-?\d+$/.test(req.seed_str.trim())) {
      return BigInt(req.seed_str.trim());
    }
    if (typeof req.seed === "number" && Number.isSafeInteger(req.seed)) {
      return BigInt(req.seed);
    }
    if (typeof rawLine === "string") {
      const m = /"seed"\s*:\s*(-?\d+)(?=\s*[,}])/.exec(rawLine);
      if (m) return BigInt(m[1]);
    }
    if (typeof req.seed === "number" && Number.isFinite(req.seed)) {
      return BigInt(Math.trunc(req.seed));
    }
    return 1n;
  };

  const infoPayload = {
    protocol_version: PROTOCOL_VERSION,
    name: String(name),
    build_size: buildSize,
    allow_duplicates: Boolean(allowDuplicates),
    max_copies: effMaxCopies,
    catalog: normCatalog,
    ...(Array.isArray(axisNames) && axisNames.length === 2 ? { axis_names: axisNames.map(String) } : {}),
  };

  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  rl.on("line", (rawLine) => {
    const line = rawLine.trim();
    if (!line) return;
    try {
      const req = JSON.parse(line);
      if (req.op === "info") {
        writeProto(infoPayload);
      } else if (req.op === "simulate") {
        const out = simulate(req.build_p0 || [], req.build_p1 || [], parseExactSeed(req, line), Boolean(req.record_replay));
        writeProto(validateMatchResult(out));
      } else if (req.op === "simulate_batch") {
        const results = (req.matches || []).map((m) =>
          validateMatchResult(simulate(m.build_p0 || [], m.build_p1 || [], parseExactSeed(m, null), Boolean(m.record_replay)))
        );
        writeProto({ results });
      } else if (req.op === "quit") {
        rl.close();
        writeProto({ ok: true }, () => process.exit(0));
      } else {
        writeProto({ error: `Unknown op: ${req.op}` });
      }
    } catch (err) {
      console.error(`[verideck_sdk.mjs] error: ${err?.stack || err}`);
      writeProto({ error: String(err?.message || err) });
    }
  });
}

// Runnable demo mode (includes intentional console.log noise to verify stdout isolation)
const isMain = process.argv[1] && path.resolve(fileURLToPath(import.meta.url)) === path.resolve(process.argv[1]);
if (isMain && process.argv.includes("--demo")) {
  serveVeriDeck({
    name: "NodeSDK_Demo_v1",
    buildSize: 3,
    allowDuplicates: false,
    maxCopies: 1,
    axisNames: ["Role", "Power"],
    catalog: [
      { id: 0, name: "Guardian", ax0: 0, ax1: 2, cost: 2, role: "tank" },
      { id: 1, name: "Sentinel", ax0: 0, ax1: 3, cost: 3, role: "tank" },
      { id: 2, name: "Striker", ax0: 1, ax1: 3, cost: 3, role: "dps" },
      { id: 3, name: "Lancer", ax0: 1, ax1: 2, cost: 2, role: "dps" },
      { id: 4, name: "Mystic", ax0: 2, ax1: 3, cost: 3, role: "support" },
      { id: 5, name: "Oracle", ax0: 2, ax1: 2, cost: 2, role: "support" },
    ],
    simulate(b0, b1, seed, recordReplay) {
      // Intentional noisy console.log: redirected safely to stderr by SDK!
      console.log(`[node sdk demo noisy log] seed=${seed}`);
      let st = (seed ^ 0x9e3779b97f4a7c15n) & 0xffffffffffffffffn;
      const nextUnit = () => {
        st = (st + 0x9e3779b97f4a7c15n) & 0xffffffffffffffffn;
        let z = st;
        z = ((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n) & 0xffffffffffffffffn;
        z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & 0xffffffffffffffffn;
        z = (z ^ (z >> 31n)) & 0xffffffffffffffffn;
        return Number(z >> 11n) / 9007199254740992;
      };
      const s0 = b0.reduce((a, id) => a + (id % 3) + 1, 0) + (nextUnit() - 0.5) * 3.0;
      const s1 = b1.reduce((a, id) => a + (id % 3) + 1, 0) + (nextUnit() - 0.5) * 3.0;
      const turns = 5 + Number(seed % 4n);
      const winner = s0 >= s1 ? 0 : 1;
      return {
        winner,
        turns,
        fast_otk: false,
        infinite_loop: false,
        replay_log: recordReplay ? [`R1..R${turns}: P0=${s0.toFixed(2)} vs P1=${s1.toFixed(2)} -> P${winner}`] : [],
      };
    },
  });
}
