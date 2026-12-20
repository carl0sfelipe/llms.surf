/* RULES:BEGIN */
export const SHORE_Z = 38, OUTSIDE_Z = -70, BREAK_Z = 30;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
export function removeAt(list, index) {
  list[index] = list[list.length - 1];
  list.pop();
}

export function createGame(random = Math.random) {
  const surfers = [6, -10, 14].map((x, i) => ({
    x, z: -10 * i, vx: 0, vz: 0, riding: null, score: 0, skill: 0.8, decided: null
  }));
  const ridges = [];
  let simT = 0, nextSet = 0;
  // Even at calm speed a set crosses the whole field before the sixth spawn.
  const sets = Array.from({ length: 6 }, () => ({
    kind: 'set', x: 0, z: 0, speed: 0, height: 0, sx: 34, sz: 3.2
  }));
  let cursor = 0;
  function spawnSet() {
    const wave = sets[cursor];
    cursor = (cursor + 1) % sets.length;
    wave.x = (random() - 0.5) * 120;
    wave.z = OUTSIDE_Z - 10;
    wave.speed = 5.5 + random() * 1.5;
    wave.height = 1.6 + random() * 0.9;
    for (let i = 0; i < surfers.length; i++)
      if (surfers[i].decided === wave) surfers[i].decided = null;
    ridges.push(wave);
  }
  function tryPopUp(s) {
    for (let i = 0; i < ridges.length; i++) {
      const r = ridges[i];
      if (r.kind !== 'set') continue;
      const dz = s.z - r.z, dx = Math.abs(s.x - r.x);
      if (dz > -0.5 && dz < 3.2 && dx < r.sx * 0.9 && r.height > 1) { s.riding = r; return true; }
    }
    return false;
  }
  function stepSurfer(s, dt, ax, az, pop) {
    if (s.riding) {
      const r = s.riding;
      s.x += ax * 9 * dt;
      s.z = r.z + 1.4;
      s.score += dt * (1 + Math.abs(ax)) * r.height;
      if (!ridges.includes(r) || Math.abs(s.x - r.x) > r.sx * 1.2 || r.z > BREAK_Z) { s.riding = null; s.vz = 0; }
    } else {
      s.vx += ax * 7 * dt; s.vz += az * 7 * dt;
      const drag = 0.94 ** (60 * dt);
      s.vx *= drag; s.vz *= drag;
      s.x += s.vx * dt; s.z += s.vz * dt;
      if (pop) tryPopUp(s);
    }
    s.x = clamp(s.x, -125, 125); s.z = clamp(s.z, OUTSIDE_Z - 15, SHORE_Z - 2);
  }
  const botOut = [0, 0, false];
  const bc = (x, z, p) => { botOut[0] = x; botOut[1] = z; botOut[2] = p; return botOut; };
  function botControl(bot) {
    // Head to the nearest incoming set, wait in front of it, pop up when it arrives.
    if (bot.riding) return bc(Math.sin(simT / 0.7) * 0.6, 0, false);
    let best = null;
    for (let i = 0; i < ridges.length; i++) {
      const r = ridges[i];
      if (r.kind === 'set' && r.z < bot.z + 2 && (!best || r.z > best.z)) best = r;
    }
    if (!best) return bc(0, -0.6, false);
    const ax = clamp((best.x - bot.x) / 10, -1, 1);
    const az = bot.z > BREAK_Z - 12 ? -1 : 0;
    if (best.z > bot.z - 2.5 && bot.decided !== best) { bot.decided = best; return bc(ax, az, random() < bot.skill); }
    return bc(ax, az, false);
  }

  function step(dt, inputs, windFactor) {
    simT += dt;
    if (simT > nextSet) { spawnSet(); nextSet = simT + 6 + random() * 4; }
    for (let i = ridges.length - 1; i >= 0; i--) {
      const r = ridges[i];
      if (r.kind === 'set') { r.z += r.speed * windFactor * 0.8 * dt; if (r.z > BREAK_Z + 6) removeAt(ridges, i); else if (r.z > BREAK_Z - 6) r.height *= 1 - dt * 0.9; }
    }

    for (let i = 0; i < inputs.length; i++) {
      const s = surfers[i], input = inputs[i];
      if (input) stepSurfer(s, dt, input.ax, input.az, input.pop);
      else {
        const ai = botControl(s);
        stepSurfer(s, dt, ai[0], ai[1], ai[2]);
      }
    }
  }
  return { surfers, ridges, step };
}
/* RULES:END */
