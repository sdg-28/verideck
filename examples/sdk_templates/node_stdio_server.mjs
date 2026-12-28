#!/usr/bin/env node
/**
 * VeriDeck v6.0.0 Polyglot SDK Template — Zero-Dependency Node.js JSON-Stdio Combat Server (`verideck.sim.v1`).
 *
 * Plugs directly into VeriDeck's `SubprocessSimAdapter` / `SubprocessSimPool` & `verideck gate`
 * over newline-delimited stdin/stdout JSON (diagnostics on stderr).
 * Match results are validated/sanitized by the public `validateMatchResult` helper exported from
 * `sdk/node/verideck_sdk.mjs` (relative ESM import; still zero npm dependencies).
 *
 * Usage:
 *   node examples/sdk_templates/node_stdio_server.mjs --label NodeArena_v1.0 --synergy-mult 1.05
 *   python python/verideck_cli.py gate \
 *     --base-cmd "node examples/sdk_templates/node_stdio_server.mjs --synergy-mult 1.05" \
 *     --patched-cmd "node examples/sdk_templates/node_stdio_server.mjs --synergy-mult 2.40" \
 *     --workers 4 --verify-parity
 */
import readline from "node:readline";
import { validateMatchResult } from "../../sdk/node/verideck_sdk.mjs";

const args = process.argv.slice(2);
let label = "NodeTacticalArena_v1.0";
let synergyMult = 1.05;
let p0Bonus = 0.0;
for (let i = 0; i < args.length; i++) {
  if (args[i] === "--label" && i + 1 < args.length) label = args[++i];
  else if (args[i] === "--synergy-mult" && i + 1 < args.length) synergyMult = Number(args[++i]);
  else if (args[i] === "--p0-bonus" && i + 1 < args.length) p0Bonus = Number(args[++i]);
}
if (!Number.isFinite(synergyMult) || synergyMult <= 0) {
  console.error("Invalid --synergy-mult");
  process.exit(1);
}

const ROSTER = [
  { id: 0, name: "Iron Bulwark",   cost: 3, role: "tank",    hp: 205, atk: 17, armor: 13, spd: 0.82 },
  { id: 1, name: "Aegis Knight",   cost: 2, role: "tank",    hp: 185, atk: 16, armor: 11, spd: 0.88 },
  { id: 2, name: "Titan Warden",   cost: 4, role: "tank",    hp: 225, atk: 19, armor: 14, spd: 0.78 },
  { id: 3, name: "Storm Lancer",   cost: 3, role: "bruiser", hp: 142, atk: 27, armor:  7, spd: 1.04 },
  { id: 4, name: "Shadow Striker", cost: 2, role: "dps",     hp: 122, atk: 29, armor:  4, spd: 1.12 },
  { id: 5, name: "Blaze Archer",   cost: 3, role: "dps",     hp: 116, atk: 31, armor:  3, spd: 1.08 },
  { id: 6, name: "Volt Sniper",    cost: 3, role: "dps",     hp: 112, atk: 32, armor:  3, spd: 1.09 },
  { id: 7, name: "Frost Weaver",   cost: 3, role: "mage",    hp: 118, atk: 27, armor:  4, spd: 1.03 },
  { id: 8, name: "Arcane Conduit", cost: 4, role: "mage",    hp: 124, atk: 29, armor:  4, spd: 1.05 },
  { id: 9, name: "Chrono Mage",    cost: 4, role: "mage",    hp: 124, atk: 25, armor:  5, spd: 1.11 },
  { id: 10, name: "Field Medic",   cost: 2, role: "support", hp: 136, atk: 16, armor:  6, spd: 0.96 },
  { id: 11, name: "Solar Cleric",  cost: 3, role: "support", hp: 146, atk: 17, armor:  7, spd: 0.94 },
];

// Deterministic 64-bit SplitMix64 PRNG using BigInt (exact cross-platform parity)
class SplitMix64 {
  constructor(seed) {
    let s = BigInt(seed || 0) & 0xffffffffffffffffn;
    this.state = s === 0n ? 0x9e3779b97f4a7c15n : s;
  }
  nextU64() {
    this.state = (this.state + 0x9e3779b97f4a7c15n) & 0xffffffffffffffffn;
    let z = this.state;
    z = ((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n) & 0xffffffffffffffffn;
    z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & 0xffffffffffffffffn;
    return (z ^ (z >> 31n)) & 0xffffffffffffffffn;
  }
  uniform(lo, hi) {
    const u = Number(this.nextU64() >> 11n) / 9007199254740992.0;
    return lo + u * (hi - lo);
  }
}

function simulate(b0, b1, seed, recordReplay) {
  const rng = new SplitMix64(seed);
  const log = [];
  const spawn = (ids, seat) => {
    const hasCombo = ids.includes(6) && ids.includes(9); // Volt Sniper + Chrono Mage
    const tanks = ids.filter((id) => ROSTER[id]?.role === "tank").length;
    const shield = tanks >= 2 ? 18 : 0;
    return ids.map((id) => {
      const h = ROSTER[id];
      const boosted = hasCombo && (id === 6 || id === 9);
      return {
        ...h,
        seat,
        hp: h.hp + shield,
        maxHp: h.hp + shield,
        atk: boosted ? h.atk * synergyMult : h.atk,
        spd: h.spd + (seat === 0 ? p0Bonus : 0),
        pierce: boosted && synergyMult >= 1.8,
      };
    });
  };
  const teams = [spawn(b0, 0), spawn(b1, 1)];
  if (recordReplay) {
    log.push(`P0 Squad: ${teams[0].map((u) => u.name).join(", ")}`);
    log.push(`P1 Squad: ${teams[1].map((u) => u.name).join(", ")}`);
  }

  let winner = -1;
  let turns = 16;
  let fastOtk = false;

  for (let rnd = 1; rnd <= 16; rnd++) {
    const actors = [...teams[0], ...teams[1]]
      .filter((u) => u.hp > 0)
      .map((u) => ({ u, init: u.spd + rng.uniform(-0.07, 0.07) }))
      .sort((a, b) => b.init - a.init);

    for (const { u } of actors) {
      if (u.hp <= 0) continue;
      const es = 1 - u.seat;
      const enemies = teams[es].filter((e) => e.hp > 0);
      if (!enemies.length) break;
      let tgt = enemies[0];
      if (u.role === "dps" || u.pierce) {
        tgt = enemies.reduce((a, b) => (b.hp < a.hp ? b : a));
      } else {
        const tankTargets = enemies.filter((e) => e.role === "tank");
        const pool = tankTargets.length ? tankTargets : enemies;
        tgt = pool[Number(rng.nextU64() % BigInt(pool.length))];
      }
      const armorFactor = u.pierce ? 0.1 : 0.45;
      const dmg = Math.max(5.0, u.atk * rng.uniform(0.92, 1.08) - tgt.armor * armorFactor);
      tgt.hp -= dmg;
      if (recordReplay && log.length < 45) {
        log.push(`R${rnd} P${u.seat}:${u.name} -> P${es}:${tgt.name} (-${dmg.toFixed(1)}, rem=${Math.max(0, tgt.hp).toFixed(1)})`);
      }
      if (u.role === "support") {
        const allies = teams[u.seat].filter((a) => a.hp > 0);
        if (allies.length) {
          const low = allies.reduce((a, b) => (b.hp / b.maxHp < a.hp / a.maxHp ? b : a));
          low.hp = Math.min(low.maxHp, low.hp + 15.0);
        }
      }
    }
    const a0 = teams[0].some((u) => u.hp > 0);
    const a1 = teams[1].some((u) => u.hp > 0);
    if (a0 && !a1) {
      winner = 0; turns = rnd; fastOtk = rnd <= 3;
      if (recordReplay) log.push(`RESULT: P0 wins in ${rnd} rounds`);
      break;
    }
    if (a1 && !a0) {
      winner = 1; turns = rnd; fastOtk = rnd <= 3;
      if (recordReplay) log.push(`RESULT: P1 wins in ${rnd} rounds`);
      break;
    }
    if (!a0 && !a1) {
      winner = -1; turns = rnd;
      if (recordReplay) log.push(`RESULT: Draw in ${rnd} rounds`);
      break;
    }
  }
  if (winner === -1 && turns === 16) {
    const hp0 = teams[0].reduce((s, u) => s + Math.max(0, u.hp), 0);
    const hp1 = teams[1].reduce((s, u) => s + Math.max(0, u.hp), 0);
    winner = hp0 > hp1 ? 0 : (hp1 > hp0 ? 1 : -1);
  }
  return { winner, turns, fast_otk: fastOtk, infinite_loop: false, replay_log: log };
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;
  let req;
  try {
    req = JSON.parse(trimmed);
  } catch (e) {
    process.stdout.write(JSON.stringify({ error: `Invalid JSON: ${e.message}` }) + "\n");
    return;
  }
  if (req.op === "info") {
    process.stdout.write(
      JSON.stringify({
        protocol_version: "verideck.sim.v1",
        name: label,
        build_size: 4,
        allow_duplicates: false,
        max_copies: 1,
        catalog: ROSTER.map((h) => ({
          id: h.id, name: h.name, cost: h.cost, role: h.role,
          axes: [h.cost, (h.role === "dps" || h.role === "mage") ? 1.0 : 0.0],
        })),
      }) + "\n"
    );
  } else if (req.op === "simulate") {
    const out = simulate(req.build_p0 || [], req.build_p1 || [], req.seed || 0, Boolean(req.record_replay));
    process.stdout.write(JSON.stringify(validateMatchResult(out)) + "\n");
  } else if (req.op === "quit") {
    rl.close();
    process.exit(0);
  } else {
    process.stdout.write(JSON.stringify({ error: `Unknown op: ${req.op}` }) + "\n");
  }
});
