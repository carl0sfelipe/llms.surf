// One surf room for Node: three surfers, the first human is the host and the
// other two slots are AI bots that viewers take over live. Adapted from the
// MIT Room class in Edgegap Lantern Drift (see LICENSE) with Edgegap removed;
// the game itself comes from ../web/rules.js via createGame().
//
// createGame() returns { surfers, ridges, step(dt, inputs, wind) } where
// surfers is three objects with x, z, vx, vz, riding, score and inputs is an
// array of { ax, az, pop } (or null for an AI-driven slot). The room always
// passes wind = 1 (calm sea, free surf only).
//
// Wire protocol, JSON text frames:
//   client -> server  {type:"hello", name?}        {type:"input", ax, az, pop}
//   server -> client  {type:"welcome", slot, host} {type:"state", phase, timer, surfers, ridges, result}
//                     {type:"error", message}
//   slot is zero-based; slot 0 is the host.
//
// Phases: waiting -> countdown -> playing -> over -> (reset) waiting.
//   waiting   nobody in the water yet; a fresh game sits ready.
//   countdown COUNTDOWN_SECONDS after the first human joins.
//   playing   game.step(dt, inputs, wind) at TICK_HZ until MATCH_SECONDS runs out.
//   over      final scores stay on screen RESULTS_SECONDS, then the room resets
//             to waiting with a fresh game so the group can surf again.

import { WebSocketServer } from "ws";
import { createGame } from "../web/rules.js";

const env = process.env;
const num = (v, d) => (v !== undefined && v !== "" && Number.isFinite(Number(v)) ? Number(v) : d);

const HOST = "127.0.0.1"; // loopback only: the room serves the local world page
const PORT = num(env.PORT, 9941);
const ORIGIN = "http://127.0.0.1:9940"; // the only Origin allowed to connect
const SLOTS = 3; // three surfers: host plus two bots viewers replace live

const TICK_HZ = num(env.TICK_HZ, 30);
const SEND_HZ = num(env.SEND_HZ, 20);
const COUNTDOWN_SECONDS = num(env.COUNTDOWN_SECONDS, 3);
const RESULTS_SECONDS = num(env.RESULTS_SECONDS, 12);
const MATCH_SECONDS = num(env.MATCH_SECONDS, 180);
// A human that sent nothing for this long while playing is dropped even though
// its socket is open (suspended tab, lost network). 0 turns it off.
const IDLE_TIMEOUT = num(env.IDLE_TIMEOUT_S, 30);

const WIND = 1;

const log = (...args) => console.log(new Date().toISOString(), "-", ...args);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const OPEN = 1; // WebSocket.readyState === OPEN

// Turns whatever arrived into {ax, az, pop} within game ranges, or null when
// the message is not a usable input.
function readInput(msg) {
  const { ax, az } = msg;
  if (typeof msg.pop !== "boolean") return null;
  if (!Number.isFinite(ax) || !Number.isFinite(az)) return null;
  return { ax: clamp(ax, -1, 1), az: clamp(az, -1, 1), pop: Boolean(msg.pop) };
}

class Room {
  constructor() {
    this.game = createGame(); // fresh { surfers, ridges, step }
    this.slots = new Array(SLOTS).fill(null); // slot -> player | null (null = AI surfs it)
    this.phase = "waiting";
    this.phaseEnds = 0; // ms timestamp, 0 = open-ended
    this.phaseStartedAt = 0;
    this.result = null;
    this.lastTick = Date.now();

    this.wss = new WebSocketServer({
      host: HOST,
      port: PORT,
      maxPayload: 256, // hello and input are tiny; anything bigger is junk
      verifyClient: (info) =>
        String(info.req.headers.origin ?? "").toLowerCase() === ORIGIN,
    });
    this.wss.on("connection", (ws) => this.accept(ws));
    this.wss.on("error", (err) => log(`server error: ${err.message}`));

    setInterval(() => this.tick(), 1000 / TICK_HZ);
    setInterval(() => this.broadcastState(), 1000 / SEND_HZ);
    setInterval(() => this.watchdog(), 1000);
    // WebSocket ping every 10 s: a connection that misses a pong (network gone,
    // tab killed) is dropped within about 20 s. Browsers answer pings
    // themselves, background tabs included.
    setInterval(() => {
      for (const p of this.humans()) {
        const ws = p.ws;
        if (!ws || ws.readyState !== OPEN) continue;
        if (ws.pongMissed) {
          log(`no pong from "${p.name}" (slot ${p.slot}), dropping`);
          ws.terminate();
        } else {
          ws.pongMissed = true;
          ws.ping();
        }
      }
    }, 10000);

    this.wss.once("listening", () => log(`room listening on ws://${HOST}:${PORT} (origin ${ORIGIN})`));
  }

  // ---- connections -------------------------------------------------------------------------

  accept(ws) {
    let player = null;
    ws.on("pong", () => {
      ws.pongMissed = false;

    });
    ws.on("error", (err) => log(`socket error: ${err.message}`));
    ws.on("message", (data) => {
      let msg;
      try {
        msg = JSON.parse(data);
      } catch {
        return;
      }
      if (!msg || typeof msg !== "object") return;
      if (!player) {
        if (msg.type !== "hello") return;
        player = this.join(ws, msg);
        return;
      }
      player.seenAt = Date.now();
      if (msg.type === "input") {
        const input = readInput(msg);
        if (input) player.input = input; // invalid shapes are ignored
      }
    });
    ws.on("close", () => player && this.leave(player));
  }

  join(ws, hello) {
    const reject = (message) => {
      this.send(ws, { type: "error", message });
      ws.close(4001, message);
      return null;
    };
    // Overflow: every slot already has a human in it.
    const slot = this.slots.findIndex((p) => p === null);
    if (slot === -1) return reject("Room full: three surfers already in the water");
    if (this.phase === "over") return reject("Match already finished");

    const name = String(hello.name ?? "").trim().slice(0, 16) || `Surfer ${slot + 1}`;
    const player = { slot, name, ws, input: { ax: 0, az: 0, pop: false }, seenAt: Date.now() };
    this.slots[slot] = player;
    log(`join "${name}" -> slot ${slot}${slot === 0 ? " (host)" : ", took over a bot"}`);

    // The first surfer opens the match; the other two slots stay AI until
    // viewers join and replace them live.
    if (this.phase === "waiting") this.setPhase("countdown", COUNTDOWN_SECONDS);
    this.send(ws, { type: "welcome", slot, host: slot === 0 });
    return player;
  }

  leave(player) {
    if (this.slots[player.slot] !== player) return;
    this.slots[player.slot] = null; // the AI takes the slot back
    log(`leave "${player.name}" (slot ${player.slot})`);
    if (!this.humans().length && (this.phase === "countdown" || this.phase === "playing")) {
      this.reset(); // nobody left to watch, back to waiting with a fresh game
    }
  }

  humans() {
    return this.slots.filter(Boolean);
  }

  send(ws, obj) {
    if (ws.readyState === OPEN) ws.send(JSON.stringify(obj));
  }

  // ---- phases ------------------------------------------------------------------------------

  setPhase(phase, seconds = 0) {
    this.phase = phase;
    this.phaseStartedAt = Date.now();
    this.phaseEnds = seconds ? Date.now() + seconds * 1000 : 0;
    log(`phase ${phase}${seconds ? ` (${seconds}s)` : ""}`);
  }

  tick() {
    const now = Date.now();
    const dt = Math.min(0.1, (now - this.lastTick) / 1000);
    this.lastTick = now;

    switch (this.phase) {
      case "countdown":
        if (now >= this.phaseEnds) this.setPhase("playing", MATCH_SECONDS);
        break;
      case "playing": {
        const inputs = this.slots.map((p) => p?.input ?? null); // null = AI slot
        this.game.step(dt, inputs, WIND);
        if (now >= this.phaseEnds) this.finish();
        break;
      }
      case "over":
        if (now >= this.phaseEnds) this.reset();
        break;
    }
  }

  finish() {
    const ranking = this.game.surfers
      .map((s, slot) => ({ slot, score: s.score }))
      .sort((a, b) => b.score - a.score);
    this.result = { winner: ranking[0].score > ranking[1].score ? ranking[0].slot : null, score: ranking[0].score };
    log(this.result.winner === null ? "No winner" : `match over: slot ${this.result.winner} wins with ${Math.floor(this.result.score)}`);
    this.setPhase("over", RESULTS_SECONDS);
  }

  reset() {
    this.result = null;
    this.game = createGame(); // fresh ocean and surfers for the next match
    this.setPhase("waiting");
    if (this.humans().length) this.setPhase("countdown", COUNTDOWN_SECONDS);
  }

  watchdog() {
    if (!IDLE_TIMEOUT || this.phase !== "playing") return;
    const now = Date.now();
    for (const p of this.humans()) {
      // Count from the start of play: nobody sends input during the countdown.
      const since = Math.max(p.seenAt, this.phaseStartedAt);
      if (now - since > IDLE_TIMEOUT * 1000) {
        log(`idle "${p.name}" (slot ${p.slot}): nothing for ${IDLE_TIMEOUT}s, disconnecting`);
        p.ws?.close(4000, "idle");
      }
    }
  }

  // ---- state -------------------------------------------------------------------------------

  broadcastState() {
    const humans = this.humans();
    if (!humans.length) return; // nobody watching
    const msg = JSON.stringify({
      type: "state",
      phase: this.phase,
      timer: this.phaseEnds ? Math.max(0, Math.ceil((this.phaseEnds - Date.now()) / 1000)) : null,
      surfers: this.game.surfers.map((s) => ({
        x: s.x, z: s.z, vx: s.vx, vz: s.vz, riding: Boolean(s.riding), score: s.score,
      })),
      ridges: this.game.ridges,
      result: this.result,
    });
    for (const p of humans) if (p.ws.readyState === OPEN && !p.ws.bufferedAmount) p.ws.send(msg);
  }
}

new Room();
