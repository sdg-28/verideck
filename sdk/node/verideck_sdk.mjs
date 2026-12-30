#!/usr/bin/env node
/**
 * VeriDeck v6.2.0 Turnkey Node.js ES-Module SDK for External Simulators (`verideck.sim.v1`).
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
 *   node sdk/node/verideck_sdk.mjs --self-test
 */
import { spawn } from "node:child_process";
import path from "node:path";
import readline from "node:readline";
import { fileURLToPath, pathToFileURL } from "node:url";

export const SDK_VERSION = "6.2.0";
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

export function validateMatchResult(res) {
  const winner = res?.winner;
  const turns = res?.turns;
  if (typeof winner !== "number" || ![-1, 0, 1].includes(winner)) throw new Error(`Invalid winner ${res?.winner} (expected -1, 0, or 1)`);
  if (typeof turns !== "number" || !Number.isInteger(turns) || turns < 1) throw new Error(`Invalid turns ${res?.turns} (expected integer >= 1)`);
  if (res?.fast_otk !== undefined && typeof res.fast_otk !== "boolean") throw new Error("fast_otk must be boolean");
  if (res?.infinite_loop !== undefined && typeof res.infinite_loop !== "boolean") throw new Error("infinite_loop must be boolean");
  if (res?.replay_log !== undefined && (!Array.isArray(res.replay_log) || res.replay_log.some((x) => typeof x !== "string"))) {
    throw new Error("replay_log must be an array of strings");
  }
  return {
    winner,
    turns,
    fast_otk: res?.fast_otk === undefined ? false : res.fast_otk,
    infinite_loop: res?.infinite_loop === undefined ? false : res.infinite_loop,
    replay_log: res?.replay_log === undefined ? [] : res.replay_log.slice(),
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
    capabilities: ["simulate_batch"],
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

// Self-contained protocol self-test (zero Python dependency).
// Spawns `--demo`, exercises info / simulate / determinism / replay / batch / error / quit over REAL stdio
// JSON-Lines, proves console.log noise never leaks into stdout frames, and runs 4 invalid-output negative checks.
async function runSelfTest() {
  const assert = (cond, msg) => {
    if (!cond) throw new Error(msg);
  };
  const scriptPath = fileURLToPath(import.meta.url);

  const startServer = (args) => {
    const child = spawn(process.execPath, args, { stdio: ["pipe", "pipe", "pipe"] });
    const queue = [];
    const waiters = [];
    const stats = { stdoutBytes: 0, stderrBytes: 0, spawnError: null };
    let buffer = "";
    child.on("error", (err) => {
      stats.spawnError = err;
      while (waiters.length) waiters.shift().reject(err);
    });
    child.stdin.on("error", () => {});
    child.stdout.setEncoding("utf8");
    child.stderr.on("data", (d) => {
      stats.stderrBytes += d.length;
    });
    child.stdout.on("data", (chunk) => {
      stats.stdoutBytes += Buffer.byteLength(chunk);
      buffer += chunk;
      let idx;
      while ((idx = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, idx).trim();
        buffer = buffer.slice(idx + 1);
        if (!line) continue;
        if (waiters.length) waiters.shift().resolve(line);
        else queue.push(line);
      }
    });
    const nextLine = (timeoutMs = 15000) =>
      new Promise((resolve, reject) => {
        if (queue.length) return resolve(queue.shift());
        const timer = setTimeout(() => reject(new Error(`RPC timeout after ${timeoutMs}ms`)), timeoutMs);
        waiters.push({
          resolve: (line) => {
            clearTimeout(timer);
            resolve(line);
          },
          reject: (err) => {
            clearTimeout(timer);
            reject(err);
          },
        });
      });
    const rpc = async (obj) => {
      child.stdin.write(JSON.stringify(obj) + "\n");
      const line = await nextLine();
      try {
        return JSON.parse(line);
      } catch {
        throw new Error(`Non-JSON stdout frame leaked: ${line.slice(0, 160)}`);
      }
    };
    const waitExit = (timeoutMs = 15000) =>
      new Promise((resolve, reject) => {
        if (child.exitCode !== null) return resolve(child.exitCode);
        const timer = setTimeout(() => reject(new Error("child exit timeout")), timeoutMs);
        const onErr = (err) => {
          clearTimeout(timer);
          reject(err);
        };
        child.once("error", onErr);
        child.once("exit", (code) => {
          clearTimeout(timer);
          child.removeListener("error", onErr);
          resolve(code);
        });
      });
    return { child, rpc, stats, waitExit };
  };

  // 1) Demo server: full JSON-Lines RPC happy path + stdout isolation + throughput
  const srv = startServer([scriptPath, "--demo"]);
  let throughput = 0;
  try {
    const info = await srv.rpc({ op: "info" });
    assert(info.protocol_version === PROTOCOL_VERSION, `protocol_version mismatch: ${info.protocol_version}`);
    assert(info.name === "NodeSDK_Demo_v1", `unexpected demo name: ${info.name}`);
    assert(info.build_size === 3, `unexpected build_size: ${info.build_size}`);
    assert(Array.isArray(info.catalog) && info.catalog.length === 6, "expected 6 catalog items");
    const ids = new Set(info.catalog.map((c) => c.id));
    assert(ids.size === info.catalog.length, "duplicate catalog ids");
    for (const c of info.catalog) {
      assert(Number.isFinite(c.ax0) && Number.isFinite(c.ax1), `non-finite axes on catalog item ${c.id}`);
      assert(Array.isArray(c.axes) && c.axes[0] === c.ax0 && c.axes[1] === c.ax1, `axes/ax0/ax1 out of sync on ${c.id}`);
    }

    // 63-bit seed: float `seed` loses precision in JS, so exact `seed_str` MUST drive the result
    const bigSeedStr = "5648426374100168515";
    const reqA = {
      op: "simulate",
      build_p0: [0, 2, 4],
      build_p1: [1, 3, 5],
      seed: 5648426374100168000, // deliberately lossy IEEE-754 approximation
      seed_str: bigSeedStr,
      record_replay: false,
    };
    const simA = await srv.rpc(reqA);
    assert([-1, 0, 1].includes(simA.winner), `invalid winner: ${simA.winner}`);
    assert(Number.isInteger(simA.turns) && simA.turns >= 1, `invalid turns: ${simA.turns}`);
    assert(typeof simA.fast_otk === "boolean" && typeof simA.infinite_loop === "boolean", "non-boolean flags");
    assert(Array.isArray(simA.replay_log) && simA.replay_log.length === 0, "silent simulate must return empty replay_log");

    // Strict determinism on identical (build, seed_str) plus BigInt precision proof:
    // seed_str 2^53+1 vs 2^53 only differ if parsed as BigInt (Number cannot represent them distinctly).
    const simA2 = await srv.rpc(reqA);
    assert(JSON.stringify(simA) === JSON.stringify(simA2), "non-deterministic simulate response");
    const seedReq = (seedStr) => ({
      op: "simulate",
      build_p0: [0, 1, 2],
      build_p1: [3, 4, 5],
      seed: Number(seedStr),
      seed_str: seedStr,
      record_replay: false,
    });
    // scan several adjacent seeds above 2^53 until a differing pair is observed (proves exact BigInt seeding)
    let bigIntPrecisionProven = false;
    for (let off = 0n; off < 8n && !bigIntPrecisionProven; off++) {
      const s0 = (9007199254740992n + off).toString();
      const s1 = (9007199254740993n + off).toString();
      const r0 = await srv.rpc(seedReq(s0));
      const r1 = await srv.rpc(seedReq(s1));
      if (r0.winner !== r1.winner || r0.turns !== r1.turns) bigIntPrecisionProven = true;
    }
    assert(bigIntPrecisionProven, "seed_str above 2^53 was not parsed with full 64-bit precision");

    // Replay witness: outcome preserved and replay_log non-empty strings
    const rep = await srv.rpc({ ...reqA, record_replay: true });
    assert(rep.winner === simA.winner && rep.turns === simA.turns, "record_replay altered match outcome");
    assert(Array.isArray(rep.replay_log) && rep.replay_log.length > 0, "record_replay returned empty replay_log");
    assert(rep.replay_log.every((x) => typeof x === "string"), "replay_log contains non-string events");

    // simulate_batch must match individual simulate results exactly (same seeds, ordered)
    const m0 = { op: "simulate", build_p0: [0, 2, 4], build_p1: [1, 3, 5], seed: 11, seed_str: "9007199254740995", record_replay: false };
    const m1 = { op: "simulate", build_p0: [5, 4, 3], build_p1: [2, 1, 0], seed: 12, seed_str: "9007199254740997", record_replay: true };
    const single0 = await srv.rpc(m0);
    const single1 = await srv.rpc(m1);
    const batch = await srv.rpc({
      op: "simulate_batch",
      matches: [
        { build_p0: m0.build_p0, build_p1: m0.build_p1, seed: m0.seed, seed_str: m0.seed_str, record_replay: false },
        { build_p0: m1.build_p0, build_p1: m1.build_p1, seed: m1.seed, seed_str: m1.seed_str, record_replay: true },
      ],
    });
    assert(Array.isArray(batch.results) && batch.results.length === 2, "simulate_batch must return 2 results");
    assert(JSON.stringify(batch.results[0]) === JSON.stringify(single0), "simulate_batch[0] differs from single simulate");
    assert(JSON.stringify(batch.results[1]) === JSON.stringify(single1), "simulate_batch[1] differs from single simulate");
    assert(batch.results[1].replay_log.length > 0, "simulate_batch replay_log missing");

    // Unknown op must return a structured error frame (never crash or corrupt the stream)
    const bad = await srv.rpc({ op: "definitely_unknown_op" });
    assert(typeof bad.error === "string" && bad.error.includes("Unknown op"), `expected structured unknown-op error, got ${JSON.stringify(bad)}`);

    // Throughput probe (30 matches)
    const t0 = performance.now();
    for (let i = 0; i < 30; i++) {
      const r = await srv.rpc({ op: "simulate", build_p0: [0, 2, 4], build_p1: [1, 3, 5], seed: 100 + i, seed_str: String(100 + i), record_replay: false });
      assert([-1, 0, 1].includes(r.winner), "throughput probe got invalid winner");
    }
    throughput = Math.round(30000 / Math.max(1e-6, performance.now() - t0));
    assert(srv.stats.stderrBytes > 0, "demo noisy console.log did not land on stderr (stdout isolation not exercised)");

    const quitAck = await srv.rpc({ op: "quit" });
    assert(quitAck.ok === true, "quit was not acknowledged");
    const exitCode = await srv.waitExit();
    assert(exitCode === 0, `demo server exited with code ${exitCode}`);
  } finally {
    if (srv.child.exitCode === null) srv.child.kill();
  }

  // 2) Negative validation checks: invalid simulate() outputs must be rejected with structured error frames
  const badServerCode = `
    import { serveVeriDeck } from ${JSON.stringify(pathToFileURL(scriptPath).href)};
    serveVeriDeck({
      name: "BadNodeServer", buildSize: 2,
      catalog: [
        { id: 0, name: "A", ax0: 0, ax1: 0 },
        { id: 1, name: "B", ax0: 1, ax1: 1 },
      ],
      simulate(b0) {
        if (b0[0] === 0) return { winner: 0, turns: 1, fast_otk: "not-a-bool" };
        if (b0[0] === 1) {
          if (b0[1] === 1) return { winner: 0, turns: 1, infinite_loop: "not-a-bool" };
          return { winner: 0, turns: 1, replay_log: "not-an-array" };
        }
        return { winner: 9, turns: 1 };
      },
    });
  `;
  const badSrv = startServer(["--input-type=module", "-e", badServerCode]);
  try {
    const info = await badSrv.rpc({ op: "info" });
    assert(info.name === "BadNodeServer", "negative server info handshake failed");
    const e1 = await badSrv.rpc({ op: "simulate", build_p0: [0, 1], build_p1: [1, 0], seed: 1 });
    assert(typeof e1.error === "string" && e1.error.includes("fast_otk"), `fast_otk type error not rejected: ${JSON.stringify(e1)}`);
    const e2 = await badSrv.rpc({ op: "simulate", build_p0: [1, 0], build_p1: [0, 1], seed: 1 });
    assert(typeof e2.error === "string" && e2.error.includes("replay_log"), `replay_log type error not rejected: ${JSON.stringify(e2)}`);
    const e3 = await badSrv.rpc({ op: "simulate", build_p0: [1, 1], build_p1: [0, 1], seed: 1 });
    assert(typeof e3.error === "string" && e3.error.includes("infinite_loop"), `infinite_loop type error not rejected: ${JSON.stringify(e3)}`);
    const e4 = await badSrv.rpc({ op: "simulate", build_p0: [2, 0], build_p1: [0, 1], seed: 1 });
    assert(typeof e4.error === "string" && e4.error.includes("Invalid winner"), `invalid winner not rejected: ${JSON.stringify(e4)}`);
    // Server must remain alive & responsive after validation errors
    const e5 = await badSrv.rpc({ op: "simulate", build_p0: [2, 0], build_p1: [0, 1], seed: 1 });
    assert(typeof e5.error === "string", "server stopped responding after validation error");
    await badSrv.rpc({ op: "quit" });
    const badExit = await badSrv.waitExit();
    assert(badExit === 0, `negative server exited with code ${badExit}`);
  } finally {
    if (badSrv.child.exitCode === null) badSrv.child.kill();
  }

  console.log(
    `[PASS] Node SDK self-test (v${SDK_VERSION}, ${PROTOCOL_VERSION}) | ` +
      `stdout_isolation=OK | warnings=0 | protocol=OK | validation_neg=4/4 | throughput=${throughput} m/s`
  );
}

// Runnable demo mode (includes intentional console.log noise to verify stdout isolation)
const isMain = process.argv[1] && path.resolve(fileURLToPath(import.meta.url)) === path.resolve(process.argv[1]);
if (isMain && process.argv.includes("--self-test")) {
  runSelfTest().then(
    () => process.exit(0),
    (err) => {
      console.error(`[FAIL] Node SDK self-test: ${err?.stack || err}`);
      process.exit(1);
    }
  );
} else if (isMain && process.argv.includes("--demo")) {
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
