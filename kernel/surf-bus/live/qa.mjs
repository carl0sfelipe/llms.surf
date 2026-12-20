#!/usr/bin/env node
// qa.mjs — headless, seeded QA harness for the surf rules.
//
// Imports {createGame} from "../web/rules.js" and runs deterministic bot-only
// sessions (inputs [null, null, null] let every surfer be driven by its AI),
// checking the simulation against invariants grounded in web/world.js, the
// authority for the world geometry:
//   - rules.js: SHORE_Z = 38, OUTSIDE_Z = -70, BREAK_Z = 30
//   - rules.js (stepSurfer clamp): x in [-125, 125],
//     z in [OUTSIDE_Z - 15, SHORE_Z - 2]
//   - rules.js: windFactor ranges calm 1 .. gale 1.9
//   - rules.js: a surfer stops riding when the ridge leaves `ridges`
//     or the ridge passes BREAK_Z — so `riding` must never reference a
//     ridge that is gone, nor one beyond BREAK_Z
//   - rules.js: score only ever accumulates (monotonic non-decreasing)
//
// Each distinct failure is confirmed by replaying its session (sessions are
// seeded and therefore reproducible) and posted once to the QA endpoint as
// {kind:"bug", note, world:"surf", run_id:"", state:{seed, step}}.
// Posts that cannot be delivered (server offline) are kept locally in
// qa-failed.jsonl. With --persistent the harness loops forever, yields to the
// event loop between sessions and checkpoints progress to qa-progress.json,
// resuming from that checkpoint on restart.
//
// Usage:
//   node qa.mjs [--sessions N] [--steps N] [--seed N]
//               [--persistent] [--fresh] [--endpoint URL] [--help]
//
// Defaults: 3000 sessions, 600 steps per session, master seed 1,
// endpoint http://127.0.0.1:9940/qa.
// Exit codes: 0 = no broken invariant, 1 = failures found, 2 = bad usage.
// Requires Node >= 18 (global fetch). No dependencies.

import { createGame } from "../web/rules.js";
import fs from "node:fs";

// ---------- authoritative geometry (web/world.js) ----------
const OUTSIDE_Z = -70;
const SHORE_Z = 38;
const BREAK_Z = 30;
const X_MIN = -125, X_MAX = 125;                    // stepSurfer clamp, rules.js
const Z_MIN = OUTSIDE_Z - 15, Z_MAX = SHORE_Z - 2;  // stepSurfer clamp, rules.js
const WIND_MIN = 1, WIND_MAX = 1.9;                 // calm .. gale, rules.js
const SURFER_COUNT = 3;                             // three surfers per game

// ---------- harness constants ----------
const EPS = 1e-9;
const DEFAULT_SESSIONS = 3000;
const DEFAULT_STEPS = 600;
const DEFAULT_SEED = 1;
const DEFAULT_ENDPOINT = "http://127.0.0.1:9940/qa";
const DT_MIN = 1 / 60, DT_MAX = 1 / 30;             // dt varies between 1/30 and 1/60
const DETERMINISM_EVERY = 50;                       // replay every Nth session to compare snapshots
const POST_TIMEOUT_MS = 5000;
const NOTE_LIMIT = 2000;                            // server hard limit on note length
const PROGRESS_FILE = "qa-progress.json";
const FAILED_FILE = "qa-failed.jsonl";

// ---------- tiny deterministic PRNG (mulberry32) ----------
function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// Deterministic per-session seed derived from the master seed and index.
const sessionSeed = (master, index) => (master ^ Math.imul(index + 1, 0x9e3779b1)) >>> 0;

const yieldNow = () => new Promise((resolve) => setImmediate(resolve));
const fail = (msg) => { console.error("qa.mjs: " + msg); process.exit(2); };

function parseArgs(argv) {
  const args = {
    sessions: DEFAULT_SESSIONS, steps: DEFAULT_STEPS, seed: DEFAULT_SEED,
    persistent: false, fresh: false, endpoint: DEFAULT_ENDPOINT, help: false,
  };
  const num = (name, value) => {
    const n = Number(value);
    if (!Number.isInteger(n) || n < 1) fail(`${name} expects a positive integer, got "${value}"`);
    return n;
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--sessions") args.sessions = num(a, argv[++i]);
    else if (a === "--steps") args.steps = num(a, argv[++i]);
    else if (a === "--seed") args.seed = num(a, argv[++i]) | 0;
    else if (a === "--persistent") args.persistent = true;
    else if (a === "--fresh") args.fresh = true;
    else if (a === "--endpoint") args.endpoint = String(argv[++i] || "") || DEFAULT_ENDPOINT;
    else if (a === "--help" || a === "-h") args.help = true;
    else fail(`unknown argument "${a}" (see --help)`);
  }
  return args;
}

// ---------- one seeded session: returns its failures, ride count and a snapshot ----------
function runSession(masterSeed, sessionIndex, steps) {
  const seed = sessionSeed(masterSeed, sessionIndex);
  const paramRng = mulberry32((seed ^ 0x51ed270b) >>> 0);
  const wind = WIND_MIN + paramRng() * (WIND_MAX - WIND_MIN);
  const jitterDt = paramRng() < 0.5; // half the sessions vary dt at every step
  const baseDt = DT_MIN + paramRng() * (DT_MAX - DT_MIN);
  const jitRng = mulberry32((seed ^ 0x2545f491) >>> 0);
  const gameRng = mulberry32(seed);

  const failures = new Map();
  const record = (check, context, detail, stepNo) => {
    const sig = check + "#" + context;
    if (!failures.has(sig)) failures.set(sig, { sig, check, context, detail: String(detail), seed, step: stepNo });
  };

  let game;
  try {
    game = createGame(() => gameRng());
  } catch (e) {
    record("createGame-threw", e.name || "Error", String(e && e.message).slice(0, 300), 0);
    return { failures, rides: 0, snapshot: "", config: { wind, jitterDt, baseDt } };
  }

  // Structural invariants on the object createGame returns.
  if (!game || typeof game !== "object") {
    record("structure", "game", "createGame did not return an object", 0);
    return { failures, rides: 0, snapshot: "", config: { wind, jitterDt, baseDt } };
  }
  if (typeof game.step !== "function") record("structure", "step", "game.step is not a function", 0);
  if (!Array.isArray(game.surfers)) record("structure", "surfers", "game.surfers is not an array", 0);
  else if (game.surfers.length !== SURFER_COUNT)
    record("structure", "surfers", `expected ${SURFER_COUNT} surfers, got ${game.surfers.length}`, 0);
  if (!Array.isArray(game.ridges)) record("structure", "ridges", "game.ridges is not an array", 0);

  const surfers = Array.isArray(game.surfers) ? game.surfers : [];

  // Invariant checks over the current game state; stepNo 0 is the initial state.
  const checkState = (stepNo) => {
    if (Array.isArray(game.ridges)) {
      for (let ri = 0; ri < game.ridges.length; ri++) {
        const r = game.ridges[ri];
        if (!r || typeof r !== "object") continue;
        for (const f of ["x", "z", "height", "speed"]) {
          const v = r[f];
          if (typeof v === "number" && !Number.isFinite(v))
            record("ridge-finite", `ridge${ri}.${f}`, `ridges[${ri}].${f} = ${v}`, stepNo);
        }
      }
    }
    for (let i = 0; i < surfers.length; i++) {
      const s = surfers[i];
      if (!s || typeof s !== "object") {
        record("surfer-shape", `surfer${i}`, "surfer is not an object", stepNo);
        continue;
      }
      for (const f of ["x", "z", "vx", "vz", "score"]) {
        const v = s[f];
        if (typeof v !== "number") record("surfer-field", `surfer${i}.${f}`, `typeof ${f} is ${typeof v}`, stepNo);
        else if (!Number.isFinite(v)) record("finite", `surfer${i}.${f}`, `${f} = ${v} is not finite`, stepNo);
      }
      if (typeof s.x === "number" && Number.isFinite(s.x) && (s.x < X_MIN - EPS || s.x > X_MAX + EPS))
        record("bounds-x", `surfer${i}`, `x = ${s.x} outside [${X_MIN}, ${X_MAX}]`, stepNo);
      if (typeof s.z === "number" && Number.isFinite(s.z) && (s.z < Z_MIN - EPS || s.z > Z_MAX + EPS))
        record("bounds-z", `surfer${i}`, `z = ${s.z} outside [${Z_MIN}, ${Z_MAX}] (OUTSIDE_Z-15 .. SHORE_Z-2)`, stepNo);
      const riding = s.riding;
      if (riding !== null && riding !== undefined && typeof riding !== "object")
        record("riding-type", `surfer${i}`, `riding is ${typeof riding}, expected null or a ridge object`, stepNo);
      if (riding && typeof riding === "object") {
        if (Array.isArray(game.ridges) && !game.ridges.includes(riding))
          record("riding-stale-ridge", `surfer${i}`, "riding references a ridge no longer present in ridges", stepNo);
        if (typeof riding.z === "number" && Number.isFinite(riding.z) && riding.z > BREAK_Z + EPS)
          record("riding-past-break", `surfer${i}`, `riding ridge z = ${riding.z} beyond BREAK_Z = ${BREAK_Z}`, stepNo);
      }
    }
  };

  checkState(0);
  const prevScore = surfers.map((s) => (s && typeof s.score === "number" && Number.isFinite(s.score)) ? s.score : null);
  const wasRiding = surfers.map((s) => Boolean(s && s.riding));
  let rides = 0;
  let dt = baseDt;

  for (let k = 1; k <= steps; k++) {
    if (jitterDt) dt = DT_MIN + jitRng() * (DT_MAX - DT_MIN);
    try {
      game.step(dt, [null, null, null], wind); // null inputs: every surfer runs its AI
    } catch (e) {
      record("step-threw", e.name || "Error",
        `${String(e && e.message).slice(0, 300)} (dt=${dt.toFixed(6)}, wind=${wind.toFixed(3)})`, k);
      break;
    }
    checkState(k);
    for (let i = 0; i < surfers.length; i++) {
      const s = surfers[i];
      if (!s || typeof s !== "object") continue;
      if (typeof s.score === "number" && Number.isFinite(s.score)) {
        if (prevScore[i] !== null && s.score < prevScore[i] - EPS)
          record("score-decreased", `surfer${i}`, `score went ${prevScore[i]} -> ${s.score}`, k);
        prevScore[i] = s.score;
      }
      const riding = s.riding;
      if (riding && !wasRiding[i]) rides++; // count every transition into a ride
      wasRiding[i] = Boolean(riding);
    }
  }

  const snapshot = JSON.stringify({
    surfers: surfers.map((s) => (s && typeof s === "object") ? [s.x, s.z, s.vx, s.vz, Boolean(s.riding), s.score] : null),
    ridges: Array.isArray(game.ridges) ? game.ridges.length : -1,
  });
  return { failures, rides, snapshot, config: { wind, jitterDt, baseDt } };
}

// ---------- bug delivery ----------
async function postBug(endpoint, payload) {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), POST_TIMEOUT_MS);
  try {
    const res = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: ac.signal,
    });
    const body = (await res.text().catch(() => "")).slice(0, 200);
    return res.ok ? { ok: true, detail: body } : { ok: false, error: `HTTP ${res.status}: ${body}` };
  } catch (e) {
    return { ok: false, error: String(e && e.message || e) };
  } finally {
    clearTimeout(timer);
  }
}

function keepFailedReport(payload, error) {
  const line = JSON.stringify({ ts: new Date().toISOString(), error, payload });
  fs.appendFileSync(FAILED_FILE, line + "\n");
}

// ---------- harness driver ----------
async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help) {
    console.log(`qa.mjs — seeded headless QA for the surf rules
  --sessions N   sessions to simulate (default ${DEFAULT_SESSIONS})
  --steps N      steps per session (default ${DEFAULT_STEPS})
  --seed N       master seed (default ${DEFAULT_SEED})
  --persistent   loop forever, yielding between sessions, checkpointing to ${PROGRESS_FILE}
  --fresh        ignore an existing checkpoint
  --endpoint URL QA endpoint (default ${DEFAULT_ENDPOINT})`);
    return;
  }
  if (typeof createGame !== "function") {
    console.error('qa.mjs: ../web/rules.js does not export a callable createGame');
    process.exit(1);
  }

  console.log(`qa: ${args.sessions} sessions x ${args.steps} steps, master seed ${args.seed}, ` +
    `wind [${WIND_MIN}, ${WIND_MAX}], dt [${DT_MIN.toFixed(6)}, ${DT_MAX.toFixed(6)}], ` +
    `bounds x [${X_MIN}, ${X_MAX}] z [${Z_MIN}, ${Z_MAX}], endpoint ${args.endpoint}`);

  const known = new Set(); // distinct failure signatures already handled
  let ridesTotal = 0;
  let bugsFound = 0;
  let postsFailed = 0;
  let lastConfig = { wind: WIND_MIN, jitterDt: false, baseDt: DT_MIN };

  const reportFailure = async (failure, sessionIndex, config) => {
    if (known.has(failure.sig)) return;
    known.add(failure.sig);
    bugsFound++;

    // Confirm the failure reproduces on an immediate replay of the same seed.
    let reproStep = null;
    if (!failure.synthetic) {
      const again = runSession(args.seed, sessionIndex, args.steps);
      const r = again.failures.get(failure.sig);
      if (r) reproStep = r.step;
    } else {
      reproStep = failure.step; // determinism replays are their own reproduction
    }

    const where = `session ${sessionIndex} (seed ${failure.seed}), step ${failure.step}` +
      (reproStep !== null && reproStep !== failure.step ? `, replay hit it at step ${reproStep}` : "");
    const note = reproStep !== null
      ? `[${failure.check}] ${failure.context}: ${failure.detail}. Reproduced on replay (${where}). ` +
        `wind=${config.wind.toFixed(3)}, dt=${config.jitterDt ? "jittered 1/60..1/30" : config.baseDt.toFixed(6) + "s"}. ` +
        `Reproduce: node qa.mjs --seed ${args.seed} --sessions ${sessionIndex + 1} --steps ${args.steps}`
      : `[unreproducible:${failure.check}] ${failure.context}: ${failure.detail}. Seen at ${where} but absent on immediate ` +
        `replay — game state likely leaks across createGame calls.`;

    const payload = {
      kind: "bug",
      note: note.slice(0, NOTE_LIMIT),
      world: "surf",
      run_id: "",
      state: { seed: failure.seed, step: failure.step },
    };
    const result = await postBug(args.endpoint, payload);
    if (result.ok) {
      console.log(`qa: bug posted [${failure.check}] ${failure.context} (${where})`);
    } else {
      postsFailed++;
      keepFailedReport(payload, result.error);
      console.log(`qa: post failed (${result.error}); kept locally in ${FAILED_FILE} ` +
        `[${failure.check}] ${failure.context} (${where})`);
    }
  };

  const runOne = async (sessionIndex) => {
    const { failures, rides, snapshot, config } = runSession(args.seed, sessionIndex, args.steps);
    ridesTotal += rides;

    // Determinism: replay a sample of sessions and compare final snapshots.
    if (sessionIndex % DETERMINISM_EVERY === 0) {
      const twin = runSession(args.seed, sessionIndex, args.steps);
      if (twin.snapshot !== snapshot) {
        failures.set("non-deterministic#replay", {
          sig: "non-deterministic#replay", check: "non-deterministic", context: "replay",
          detail: `session ${sessionIndex}: same seed produced a different final state on replay`,
          seed: sessionSeed(args.seed, sessionIndex), step: args.steps, synthetic: true,
        });
      }
    }
    for (const f of failures.values()) await reportFailure(f, sessionIndex, config);
  };

  const checkpoint = (done) => {
    const tmp = PROGRESS_FILE + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify({
      masterSeed: args.seed, sessions: args.sessions, steps: args.steps,
      done, nextSession: done, ridesTotal, bugsFound,
      signatures: [...known], updatedAt: new Date().toISOString(),
    }, null, 1));
    fs.renameSync(tmp, PROGRESS_FILE);
  };

  if (args.persistent) {
    let done = 0;
    if (!args.fresh) {
      try {
        const cp = JSON.parse(fs.readFileSync(PROGRESS_FILE, "utf8"));
        if (cp.masterSeed === args.seed && cp.sessions === args.sessions && cp.steps === args.steps) {
          done = cp.done | 0;
          ridesTotal = cp.ridesTotal | 0;
          bugsFound = cp.bugsFound | 0;
          for (const s of cp.signatures || []) known.add(s);
          console.log(`qa: resumed from checkpoint at session ${done} (rides so far: ${ridesTotal})`);
        } else {
          console.log("qa: checkpoint does not match current config, starting fresh");
        }
      } catch { /* no checkpoint yet */ }
    }
    console.log("qa: persistent mode, Ctrl-C to stop");
    let warnedNoRides = known.has("no-rides#sessions");
    while (true) {
      await runOne(done);
      done++;
      if (done % 100 === 0) checkpoint(done);
      if (args.steps >= DEFAULT_STEPS && args.sessions >= 100 && done % args.sessions === 0 && ridesTotal === 0 && !warnedNoRides) {
        warnedNoRides = true;
        await reportFailure({
          sig: "no-rides#sessions", check: "no-rides", context: "sessions",
          detail: `no surfer ever entered a ride across ${args.sessions} full sessions of bot-only play`,
          seed: sessionSeed(args.seed, 0), step: args.steps, synthetic: true,
        }, 0, runSession(args.seed, 0, args.steps).config);
      }
      await yieldNow();
    }
  }

  for (let i = 0; i < args.sessions; i++) {
    await runOne(i);
    await yieldNow(); // keep the event loop responsive between sessions
  }
  if (args.steps >= DEFAULT_STEPS && args.sessions >= 100 && ridesTotal === 0) {
    await reportFailure({
      sig: "no-rides#sessions", check: "no-rides", context: "sessions",
      detail: `no surfer ever entered a ride across ${args.sessions} sessions of bot-only play`,
      seed: sessionSeed(args.seed, 0), step: args.steps, synthetic: true,
    }, 0, runSession(args.seed, 0, args.steps).config);
  }

  console.log(`qa: done — ${args.sessions} sessions, ${ridesTotal} rides, ` +
    `${bugsFound} distinct failure(s), ${postsFailed} undelivered post(s)` +
    (postsFailed ? ` kept in ${FAILED_FILE}` : ""));
  process.exit(bugsFound > 0 ? 1 : 0);
}

main().catch((e) => { console.error("qa.mjs: " + (e && e.stack || e)); process.exit(1); });
