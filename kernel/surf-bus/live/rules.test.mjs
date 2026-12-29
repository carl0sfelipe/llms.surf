import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createGame } from '../web/rules.js';

const rng = (seed) => {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
};

// Deterministic script: manual inputs mixed with bot slots (null), wind sweeping 1..1.9.
const controls = (i) => {
  const inputs = [];
  for (let j = 0; j < 3; j++) {
    if ((i + j) % 4 === 3) inputs.push(null);
    else inputs.push({ ax: Math.sin(i * 0.37 + j * 2), az: Math.cos(i * 0.13 + j) * 0.6, pop: (i + j * 7) % 11 === 0 });
  }
  return { inputs, wind: 1 + 0.9 * (((i * 7) % 10) / 9) };
};

const run = (g, n) => {
  for (let i = 0; i < n; i++) { const c = controls(i); g.step(1 / 30, c.inputs, c.wind); }
};

const snap = (g) => ({
  surfers: g.surfers.map((s) => ({ x: s.x, z: s.z, vx: s.vx, vz: s.vz, score: s.score, riding: s.riding ? [s.riding.x, s.riding.z, s.riding.height] : null })),
  ridges: g.ridges.map((r) => [r.x, r.z, r.speed, r.height]),
});

test('same seed and same controls yield identical games with bots and variable wind', () => {
  const a = createGame(rng(1337)), b = createGame(rng(1337));
  run(a, 600);
  run(b, 600);
  assert.deepEqual(snap(a), snap(b));
});

test('fixed pool of 6 set objects over long runs: no aliasing, no stale riding', () => {
  const g = createGame(rng(99));
  const pool = new Set(), inside = new Set();
  let spawns = 0;
  for (let i = 0; i < 10000; i++) {
    const c = controls(i);
    g.step(1 / 30, c.inputs, c.wind);
    const now = new Set(g.ridges);
    assert.strictEqual(now.size, g.ridges.length, 'no two active ridges are aliased');
    assert.ok(g.ridges.length <= 6 && pool.size <= 6, 'active sets always come from the fixed pool of six');
    for (const r of now) { pool.add(r); if (!inside.has(r)) spawns++; }
    for (const s of g.surfers) assert.ok(s.riding === null || now.has(s.riding), 'no stale riding reference');
    inside.clear();
    for (const r of now) inside.add(r);
  }
  assert.strictEqual(pool.size, 6, 'exactly the six pooled objects are ever used');
  assert.ok(spawns > 30, `expected more than 30 sets over the run, saw ${spawns}`);
});

test('no bot state leaks between independent games', () => {
  const ref = createGame(rng(4242)); run(ref, 40); const expected = snap(ref);
  const busy = createGame(rng(4242)); run(busy, 200);
  const fresh = createGame(rng(4242));
  for (const s of fresh.surfers) assert.ok(s.score === 0 && s.riding === null && s.decided === null, 'fresh game starts pristine');
  run(fresh, 40);
  assert.deepEqual(snap(fresh), expected);
});
