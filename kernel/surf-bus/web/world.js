// llms.surf world v1: a projection of the semantic event bus.
// Every agent surfer is a dispatched run; every animation comes from a real
// event, and every event opens the X-ray with the raw truth behind it.
import * as THREE from 'three';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const hash = (s) => { let h = 2166136261; for (const c of String(s)) { h ^= c.charCodeAt(0); h = Math.imul(h, 16777619); } return h >>> 0; };
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

// ---------- scene ----------
const canvas = $('scene');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: false, preserveDrawingBuffer: true });
const gl = renderer.getContext();
const debug = gl.getExtension('WEBGL_debug_renderer_info');
const software = debug && /swiftshader|llvmpipe/i.test(gl.getParameter(debug.UNMASKED_RENDERER_WEBGL));
if (software) document.body.classList.add("software");
renderer.setPixelRatio(software ? Math.min(0.5, 400 / innerWidth) : Math.min(devicePixelRatio, 2));
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x8fd3ea);
scene.fog = new THREE.Fog(0x8fd3ea, 90, 260);
const camera = new THREE.PerspectiveCamera(55, 1, 0.1, 600);
scene.add(new THREE.HemisphereLight(0xdff6ff, 0x1a4a5a, 1.1));
const sun = new THREE.DirectionalLight(0xffffff, 1.6);
sun.position.set(-40, 80, 30);
scene.add(sun);

import { createGame, removeAt, SHORE_Z, OUTSIDE_Z, BREAK_Z } from './rules.js';
import { makeSea } from './sea.js';
import { makeFeel } from './feel.js';
const game = createGame();
const controls = { ax: 0, az: 0, pop: false };
const inputs = [controls, null];
const OCEAN_W = 260, OCEAN_D = 200, SEG_W = software ? 52 : 180, SEG_D = software ? 64 : 160;
const oceanGeo = new THREE.PlaneGeometry(OCEAN_W, OCEAN_D, SEG_W, SEG_D);
oceanGeo.rotateX(-Math.PI / 2);
oceanGeo.translate(0, 0, -50);
const beach = new THREE.Mesh(new THREE.BoxGeometry(OCEAN_W, 2, 40), new THREE.MeshStandardMaterial({ color: 0xf1dca7, roughness: 1 }));
beach.position.set(0, -0.6, SHORE_Z + 20);
scene.add(beach);

// ---------- swells (rideable ridges) ----------
// h(x, z) = chop + sum of ridges. A ridge is a gaussian bump in z travelling
// toward the shore, with a gaussian falloff in x. Sets are for Free Surf;
// agent ridges belong to runs and move only when the run progresses.
const ridges = game.ridges;
let windFactor = 1; // calm 1, breeze 1.25, offshore 1.5, gale 1.9
// Batch mode writes the same surface into the packed XYZ mesh. The scalar
// path is used for boards, camera and event effects.
function heightAt(x, z, t, grid = null) {
  const end = grid === null ? 3 : grid.length;
  const phase = t * windFactor;
  for (let offset = 0; offset < end; offset += 3) {
    const px = grid === null ? x : grid[offset];
    const pz = grid === null ? z : grid[offset + 2];
    let h = 0.18 * Math.sin(px * 0.21 + phase * 1.3)
      + 0.14 * Math.sin(pz * 0.27 - t * 1.7)
      + 0.08 * Math.sin((px + pz) * 0.5 + phase * 2.3);
    for (let i = 0; i < ridges.length; i++) {
      const r = ridges[i];
      const dz = pz - r.z;
      if (r.height <= 0 || Math.abs(dz) > r.sz * 6) continue;
      const width = r.sz * (dz > 0 ? 0.75 : 1.4);
      const dx = px - r.x;
      h += r.height * Math.exp(-(dz * dz) / (2 * width * width) - (dx * dx) / (2 * r.sx * r.sx));
    }
    if (grid === null) return h;
    grid[offset + 1] = h;
  }
}
const updateOcean = makeSea(THREE, scene, oceanGeo, heightAt);
const feel = makeFeel(THREE, scene);
let tube = null;
const tiers = { maneuver: 'small', tube_in: 'medium', rescue: 'medium', wipeout: 'large', arrival: 'large' };

// ---------- text sprites ----------
function label(text, color = '#ffffff', scale = 1) {
  const c = document.createElement('canvas');
  const g = c.getContext('2d');
  g.font = 'bold 40px ui-monospace, monospace';
  const w = Math.min(1024, Math.ceil(g.measureText(text).width) + 24);
  c.width = w; c.height = 56;
  g.font = 'bold 40px ui-monospace, monospace';
  g.fillStyle = 'rgba(4,20,30,.65)'; g.fillRect(0, 0, w, 56);
  g.fillStyle = color; g.fillText(text, 12, 42);
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), depthTest: false }));
  s.scale.set((w / 56) * 1.6 * scale, 1.6 * scale, 1);
  s.renderOrder = 10;
  return s;
}

// ---------- surfers ----------
function makeSurfer(boardColor, bodyColor) {
  const g = new THREE.Group();
  const board = new THREE.Mesh(new THREE.BoxGeometry(0.8, 0.14, 2.6), new THREE.MeshStandardMaterial({ color: boardColor, roughness: 0.5 }));
  const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.28, 0.9, 4, 8), new THREE.MeshStandardMaterial({ color: bodyColor }));
  body.position.y = 0.75;
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.22, 12, 10), new THREE.MeshStandardMaterial({ color: 0xffcfa3 }));
  head.position.y = 1.45;
  g.add(board, body, head);
  g.userData = { board, body };
  return g;
}

// Islands: one per project (events file). Agents start in front of theirs.
const islands = new Map();
function islandFor(source) {
  const name = (source.split('/.dispatch/')[0] || 'project').split('/').pop() || 'project';
  if (islands.has(name)) return islands.get(name);
  const i = islands.size;
  const x = (i % 2 ? 1 : -1) * Math.ceil(i / 2) * 46;
  const g = new THREE.Group();
  const sand = new THREE.Mesh(new THREE.CylinderGeometry(9, 12, 3, 20), new THREE.MeshStandardMaterial({ color: 0xe9d39a }));
  const palm = new THREE.Mesh(new THREE.ConeGeometry(4, 9, 7), new THREE.MeshStandardMaterial({ color: 0x2f8f4e }));
  palm.position.y = 5.5;
  const tag = label(name, '#ffe9a8', 1.4);
  tag.position.y = 12;
  g.add(sand, palm, tag);
  g.position.set(x, 0, -135);
  scene.add(g);
  const isl = { name, x, group: g };
  islands.set(name, isl);
  return isl;
}

const agents = new Map(); // run_id -> agent
function agentFor(ev) {
  if (agents.has(ev.run_id)) return agents.get(ev.run_id);
  const isl = islandFor(ev.source || '');
  const h = hash(ev.run_id);
  const hue = (h % 360) / 360;
  const mesh = makeSurfer(new THREE.Color().setHSL(hue, 0.75, 0.55), new THREE.Color().setHSL((hue + 0.5) % 1, 0.5, 0.35));
  const x = clamp(isl.x + ((h >> 8) % 30) - 15, -120, 120);
  const ridge = { kind: 'agent', x, z: OUTSIDE_Z, speed: 0, height: 1.2, sx: 7, sz: 2.6 };
  ridges.push(ridge);
  const name = ev.attrs?.task || ev.run_id.slice(0, 8);
  const tag = label(name, '#ffffff', 0.7);
  scene.add(mesh, tag);
  mesh.userData.run_id = ev.run_id;
  const a = { phase: h, run_id: ev.run_id, mesh, tag, ridge, x, z: OUTSIDE_Z, targetZ: OUTSIDE_Z, state: 'forming', flip: 0, spin: 0, hop: 0, glow: 0, started: Date.now(), done: 0, jetski: null, name };
  agents.set(ev.run_id, a);
  return a;
}

function jetski() {
  const g = new THREE.Group();
  const hull = new THREE.Mesh(new THREE.BoxGeometry(1.4, 0.6, 3), new THREE.MeshStandardMaterial({ color: 0xffb15a }));
  g.add(hull);
  scene.add(g);
  return g;
}

// ---------- player and AI bot (Free Surf, Host vs AI) ----------
const player = game.surfers[0];
player.mesh = makeSurfer(0xff4f81, 0x1c3d5a);
const bot = game.surfers[1];
bot.mesh = makeSurfer(0x9be15d, 0x3a2a5a);
const hostTag = label('HOST', '#ff9fbf', 0.6), botTag = label('AI', '#c9ff9a', 0.6);
scene.add(player.mesh, bot.mesh, hostTag, botTag);
const keys = new Set();
import { joinRoom } from './link.js';
import { trace } from './milestones.js';
const third = makeSurfer(0xffaa23, 0x241c32);
const remote = joinRoom(controls, (msg, slot) => {
  Object.assign(player, msg.surfers[slot]);
  Object.assign(bot, msg.surfers[(slot + 1) % 3]);
  third.userData.state = msg.surfers[(slot + 2) % 3];
  for (let i = ridges.length - 1; i >= 0; i--)
    if (ridges[i].kind === 'set') removeAt(ridges, i);
  ridges.push(...msg.ridges);
}, $('room'));
if (remote) {
  scene.add(third);
  hostTag.visible = botTag.visible = false;
  $('score-host').previousSibling.textContent = 'YOU ';
  $('score-ai').previousSibling.textContent = 'NEXT ';
}
$('shake').oninput = e => { feel.shakeGain = e.target.valueAsNumber / 100; };
$('flash').onchange = e => { feel.reduceFlash = e.target.checked; };
$('motion').onchange = e => { feel.reduceCamera = e.target.checked; };
if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
  feel.reduceCamera = $('motion').checked = true;
  feel.reduceFlash = $('flash').checked = true;
  feel.shakeGain = $('shake').valueAsNumber = 0;
}


const counts = { wave: 0, arrival: 0, wipeout: 0, qa_tag: 0 };
let lastRun = null;
const busLat = [], totalLat = [];
const p95 = (a) => { if (!a.length) return '-'; const s = [...a].sort((x, y) => x - y); return s[Math.max(0, Math.ceil(s.length * 0.95) - 1)].toFixed(1) + ' ms'; };
function feed(ev) {
  const li = document.createElement('li');
  li.innerHTML = `<span class="k k-${esc(ev.kind)}">${esc(ev.kind.replace('_', ' '))}</span> ${esc(ev.label)}`;
  li.title = `${ev.ts} · ${ev.raw_type} · run ${ev.run_id}`;
  if (ev.run_id) li.onclick = () => openXray(ev.run_id);
  const ol = $('feed');
  ol.prepend(li);
  while (ol.children.length > 150) ol.lastChild.remove();
}
let milestoneTimer = 0;
function milestone(text) {
  const m = $('milestone');
  m.textContent = text; m.classList.remove('hidden');
  clearTimeout(milestoneTimer);
  milestoneTimer = setTimeout(() => m.classList.add('hidden'), 4500);
}
let audio = null;
function chime(freqs) {
  try {
    audio = audio || new AudioContext();
    freqs.forEach((f, i) => {
      const o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = f; o.connect(g); g.connect(audio.destination);
      const t = audio.currentTime + i * 0.12;
      g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.15, t + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.35);
      o.start(t); o.stop(t + 0.4);
    });
  } catch { /* audio is optional */ }
}
function setEnergy(signal, advice) {
  $('energy').className = 'energy ' + signal;
  $('energy-label').textContent = 'energy ' + signal;
  $('energy-advice').textContent = advice || '';
}
async function refreshEnergy() {
  try { const e = await (await fetch('energy')).json(); setEnergy(e.signal, e.advice); } catch { /* keep last */ }
}

// ---------- events -> world ----------
let slowUntil = 0;
function apply(ev, live) {
  if (ev.run_id) lastRun = ev.run_id;
  feed(ev);
  trace(ev, $('trace'));
  if (live) {
    busLat.push(Date.now() - ev.emitted_at_us / 1000); if (busLat.length > 300) busLat.shift();
    const t = Date.parse(ev.ts); if (!Number.isNaN(t)) { totalLat.push(Date.now() - t); if (totalLat.length > 300) totalLat.shift(); }
  }
  if (ev.kind === 'energy') { setEnergy(ev.attrs.signal, ev.attrs.advice); return; }
  if (ev.kind === 'qa_tag') { counts.qa_tag++; return; }
  if (!ev.run_id) return;
  const a = agentFor(ev);
  if (live) {
    if (tiers[ev.kind]) {
      a.mesh.position.set(a.x, heightAt(a.x, a.z, clock.time), a.z);
      feel.feedback(tiers[ev.kind], a.mesh.position);
    }
    if (ev.kind === 'tube_in') tube = a;
    if (tube === a && ['tube_out', 'wipeout', 'arrival', 'rescue'].includes(ev.kind)) tube = null;
  }
  switch (ev.kind) {
    case 'wave': counts.wave++; a.state = 'forming'; a.name = ev.attrs.task || a.name; break;
    case 'swell': a.model = ev.attrs.model; a.ridge.height = 1.2 + (hash(ev.attrs.model) % 6) / 10; break;
    case 'wind': windFactor = { calm: 1, breeze: 1.25, offshore: 1.5, gale: 1.9 }[ev.attrs.bucket] || 1; $('wind').textContent = ev.attrs.bucket; break;
    case 'maneuver':
      a.state = 'riding';
      a.targetZ = Math.min(BREAK_Z - 4, a.targetZ + 0.6);
      if (ev.label === 'aerial') a.hop = 1; else if (ev.label === 'cutback') a.spin = 1; else a.hop = Math.max(a.hop, 0.35);
      break;
    case 'tube_in': a.glow = 1; a.state = 'riding'; break;
    case 'tube_out': a.glow = 0; break;
    case 'wipeout':
      counts.wipeout++; a.flip = 1; a.state = ev.attrs.final ? 'lost' : 'wipeout';
      if (live) { chime([220, 165]); if (ev.attrs.final) milestone(`Final wipeout: ${a.name} (${ev.attrs.status || 'fail'})`); }
      break;
    case 'rescue':
      a.flip = 0; a.state = 'riding'; a.targetZ = Math.max(OUTSIDE_Z + 10, a.targetZ - 8);
      if (!a.jetski) a.jetski = jetski();
      a.jetskiUntil = performance.now() + 4000;
      break;
    case 'arrival':
      counts.arrival++; a.state = 'arrived'; a.flip = 0; a.targetZ = SHORE_Z - 3; a.done = Date.now(); a.linger = live ? 180000 : 20000;
      if (live) { chime([523, 659, 784]); milestone(`Oracle approved ${a.name} · ${Math.round((Date.now() - a.started) / 1000)}s on the wave`); }
      break;
    case 'deep_surf_alert':
      if (live) showAlert(ev, a);
      break;
  }
}

function connect() {
  const es = new EventSource('events?replay=600');
  es.onopen = () => { $('conn').textContent = 'live'; };
  es.onerror = () => { $('conn').textContent = 'reconnecting'; };
  es.addEventListener('replay', (m) => apply(JSON.parse(m.data), false));
  es.addEventListener('world', (m) => apply(JSON.parse(m.data), true));
}

// ---------- Deep Surf intervention ----------
let alertRun = null;
function showAlert(ev, a) {
  alertRun = ev.run_id;
  $('alert-text').textContent = `${a.name}: ${ev.label}`;
  $('alert-result').textContent = '';
  $('alert').classList.remove('hidden');
  slowUntil = performance.now() + 3000;
}
$('alert').addEventListener('click', async (e) => {
  const act = e.target?.dataset?.act;
  if (!act) return;
  if (act === 'dismiss') { $('alert').classList.add('hidden'); return; }
  if (act === 'xray') { openXray(alertRun); return; }
  const text = $('alert-msg').value;
  if (act === 'orient' && !text.trim()) { $('alert-result').textContent = 'write the guidance first'; return; }
  const r = await fetch('intervene', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ run_id: alertRun, action: act, text }) });
  const j = await r.json();
  $('alert-result').textContent = r.ok ? (j.hint ? `take over: ${j.hint}` : `${act} sent to the run inbox${j.interrupt ? ' (interrupt requested)' : ''}`) : `error: ${j.error}`;
  if (r.ok && act !== 'take_over') $('alert-msg').value = '';
});

// ---------- X-ray drawer ----------
function diffHtml(d) {
  return d.split('\n').map((l) => {
    const c = l.startsWith('+') && !l.startsWith('+++') ? 'add' : l.startsWith('-') && !l.startsWith('---') ? 'del' : l.startsWith('@@') ? 'hunk' : '';
    return `<span class="${c}">${esc(l)}</span>`;
  }).join('\n');
}
async function openXray(runId) {
  if (!runId) return;
  $('drawer').classList.remove('hidden');
  $('x-run').textContent = runId;
  $('x-body').innerHTML = '<p class="dim">loading…</p>';
  try {
    const r = await fetch('xray/' + encodeURIComponent(runId));
    const x = await r.json();
    if (!r.ok) { $('x-body').innerHTML = `<p>${esc(x.error)}</p>`; return; }
    const ltc = x.last_tool_call;
    $('x-body').innerHTML = `
      <p>${esc(x.summary)}</p>
      <h3>run</h3><pre>task: ${esc(x.task)}\nmodel: ${esc(x.model || 'unknown')}\nstatus: ${esc(x.status)}\nevents file: ${esc(x.events_file)}</pre>
      <h3>cost</h3><pre>${esc(JSON.stringify(x.cost, null, 2))}</pre>
      <h3>last tool call${x.seconds_since_previous_tool_call != null ? ` (${x.seconds_since_previous_tool_call.toFixed(1)}s after the previous)` : ''}</h3>
      <pre>${ltc ? esc(JSON.stringify({ ts: ltc.ts, tool: ltc.tool, detail: ltc.detail, input: ltc.input }, null, 2)) : 'none'}</pre>
      <h3>oracle</h3><pre>${x.oracle.length ? esc(x.oracle.map((o) => `${o.ts}  ${o.type}  exit=${o.exit}  attempt=${o.attempt ?? ''}`).join('\n')) : 'no oracle run yet'}</pre>
      <h3>diff <span class="dim">(${esc(x.diff_note)})</span></h3><pre>${esc(x.diff_stat || 'no changes')}</pre>
      ${x.diff ? `<pre class="diff">${diffHtml(x.diff)}</pre>` : ''}
      <h3>raw events (last ${x.raw_events.length})</h3><pre>${esc(x.raw_events.slice(-60).map((e) => JSON.stringify(e)).join('\n'))}</pre>`;
  } catch (e) { $('x-body').innerHTML = `<p>X-ray failed: ${esc(e.message)}</p>`; }
}
$('x-close').onclick = () => $('drawer').classList.add('hidden');

// ---------- QA tags (zero tokens) ----------
let qaKind = null;
function openQa(kind) {
  qaKind = kind;
  $('qa-title').textContent = kind === 'bug' ? 'Bug' : 'Idea';
  $('qa').classList.remove('hidden');
  $('qa-note').value = '';
  $('qa-note').focus();
}
function screenshot() {
  renderer.render(scene, camera);
  const c = document.createElement('canvas');
  const w = 480, h = Math.round((canvas.height / canvas.width) * w);
  c.width = w; c.height = h;
  c.getContext('2d').drawImage(canvas, 0, 0, w, h);
  return c.toDataURL('image/jpeg', 0.7);
}
async function saveQa() {
  const body = {
    kind: qaKind, note: $('qa-note').value, world: 'surf', run_id: lastRun || '',
    state: { player: { x: +player.x.toFixed(2), z: +player.z.toFixed(2), riding: !!player.riding, score: +player.score.toFixed(1) }, bot_score: +bot.score.toFixed(1), agents: agents.size, ridges: ridges.length, wind: windFactor, fps: Math.round(clock.fps) },
    screenshot: screenshot(),
  };
  $('qa').classList.add('hidden');
  const r = await fetch('qa', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json();
  milestone(r.ok ? `${qaKind} tag saved · 0 tokens` : `QA tag failed: ${j.error}`);
  qaKind = null;
}
$('qa-note').addEventListener('keydown', (e) => {
  e.stopPropagation();
  if (e.key === 'Enter') saveQa();
  if (e.key === 'Escape') { $('qa').classList.add('hidden'); qaKind = null; }
});

// ---------- input ----------
addEventListener('keydown', (e) => {
  if (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT') return;
  const k = e.key.toLowerCase();
  if (k === 'tab' || k === 'x') { e.preventDefault(); openXray(lastRun); return; }
  if (k === 'escape') { $('drawer').classList.add('hidden'); $('alert').classList.add('hidden'); return; }
  if (k === 'b') { e.preventDefault(); openQa('bug'); return; }
  if (k === 'i') { e.preventDefault(); openQa('idea'); return; }
  if (k === 'h') { document.body.classList.toggle('clean'); return; }
  if (k === 'l') { document.body.classList.toggle('vertical'); resize(); return; }
  if (k === ' ') e.preventDefault();
  keys.add(k);
});
addEventListener('keyup', (e) => keys.delete(e.key.toLowerCase()));
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
canvas.addEventListener('click', (e) => {
  const rect = canvas.getBoundingClientRect();
  mouse.set((e.clientX - rect.left) * 2 / rect.width - 1, 1 - (e.clientY - rect.top) * 2 / rect.height);
  ray.setFromCamera(mouse, camera);
  const hit = ray.intersectObjects([...agents.values()].map((a) => a.mesh), true)[0];
  let o = hit?.object;
  while (o && !o.userData.run_id) o = o.parent;
  if (o) openXray(o.userData.run_id);
});

// ---------- loop ----------
function resize() {
  const vertical = document.body.classList.contains('vertical');
  const w = vertical ? Math.min(innerWidth, Math.round(innerHeight * 9 / 16)) : innerWidth;
  const h = vertical ? Math.round(w * 16 / 9) : innerHeight;
  canvas.style.height = h + "px";
  canvas.style.top = (innerHeight - h) / 2 + "px";
  renderer.setSize(w, h, false);
  canvas.style.width = w + 'px'; canvas.style.left = vertical ? `${(innerWidth - w) / 2}px` : '0';
  camera.aspect = w / h; camera.updateProjectionMatrix();
}
addEventListener('resize', resize);
resize();

// Keep fractional timestamps in reusable numeric fields, not module bindings.
const clock = { last: performance.now(), time: 0, fps: 60, dt: 0 };
const camPos = new THREE.Vector3(20, 18, 30), look = new THREE.Vector3();
const camGoal = new THREE.Vector3(), lookGoal = new THREE.Vector3(); // reused: no allocation per frame

function placeSurfer(mesh, x, z, t, tilt = 0) {
  mesh.position.set(x, heightAt(x, z, t) + 0.1, z);
  mesh.rotation.set(tilt, 0, 0);
}

function moveAgent(a, id) {
  const dt = clock.dt;
  a.z += (a.targetZ - a.z) * Math.min(1, dt * 0.8);
  a.ridge.z = a.state === 'forming' ? OUTSIDE_Z : a.z - 1.6;
  a.ridge.height = a.flip || (a.state === 'arrived' && a.z >= BREAK_Z) ? Math.max(0, a.ridge.height - dt) : Math.max(a.ridge.height, 1);
  a.hop = Math.max(0, a.hop - dt * 1.6); a.spin = Math.max(0, a.spin - dt * 1.4);
  const riderX = a.x + Math.sin(clock.time * 0.7 + a.phase) * 1.2;
  const y = heightAt(riderX, a.z, clock.time) + 0.1 + Math.sin(a.hop * Math.PI) * 1.8;
  a.mesh.position.set(riderX, y, a.z);
  a.mesh.rotation.set(0, a.spin * Math.PI * 2, a.flip ? Math.PI * 0.9 : 0);
  a.mesh.userData.body.material.emissive?.setHex(a.glow ? 0x0a8f8a : 0x000000);
  a.tag.visible = a !== tube || feel.reduceCamera;
  a.tag.position.set(a.mesh.position.x, y + 3, a.z);
  if (a.jetski) {
    a.jetski.position.set(a.x + 2.5, heightAt(a.x + 2.5, a.z, clock.time) + 0.3, a.z + 1);
    if (clock.last > a.jetskiUntil) { scene.remove(a.jetski); a.jetski = null; }
  }
  if (a.done && Date.now() - a.done > a.linger) { scene.remove(a.mesh, a.tag); removeAt(ridges, ridges.indexOf(a.ridge)); agents.delete(id); }
}
function frame(now) {
  const elapsed = (now - clock.last) / 1000;
  const real = Math.min(0.05, elapsed);
  clock.last = now;
  clock.fps = clock.fps * 0.95 + (1 / Math.max(real, 1e-3)) * 0.05;
  const dt = real * feel.timeScale * (now < slowUntil ? 0.25 : 1);
  clock.time += dt;
  const ax = (keys.has('d') || keys.has('arrowright') ? 1 : 0) - (keys.has('a') || keys.has('arrowleft') ? 1 : 0);
  const az = (keys.has('s') || keys.has('arrowdown') ? 1 : 0) - (keys.has('w') || keys.has('arrowup') ? 1 : 0);
  controls.ax = ax;
  controls.az = az;
  controls.pop = keys.has(' ');
  if (!remote) game.step(dt, inputs, windFactor);
  const guest = third.userData.state;
  if (guest) placeSurfer(third, guest.x, guest.z, clock.time);
  placeSurfer(player.mesh, player.x, player.z, clock.time, player.riding ? -0.25 : 0);
  placeSurfer(bot.mesh, bot.x, bot.z, clock.time, bot.riding ? -0.25 : 0);
  hostTag.position.set(player.x, player.mesh.position.y + 3, player.z);
  botTag.position.set(bot.x, bot.mesh.position.y + 3, bot.z);
  // Agents
  clock.dt = dt;
  agents.forEach(moveAgent);
  if (tube && !feel.reduceCamera) {
    const x = tube.mesh.position.x + 1, z = tube.z + 2.4;
    camPos.set(x, heightAt(x, z, clock.time) - 1.15, z);
    look.copy(tube.mesh.position);
    look.y += 0.65;
  } else {
    camPos.lerp(camGoal.set(player.x + 14, 12, player.z + 24), Math.min(1, real * 2));
    look.lerp(lookGoal.set(player.x, 0, player.z - 18), Math.min(1, real * 3));
  }
  camera.position.copy(camPos);
  camera.lookAt(look);
  feel.tick(elapsed, camera);
  updateOcean(clock.time, windFactor, player, bot, camera.position.y < heightAt(camPos.x, camPos.z, clock.time));
  renderer.render(scene, camera);
  requestAnimationFrame(frame);
}
function refreshHud() {
  $('score-host').textContent = Math.floor(player.score);
  $('score-ai').textContent = Math.floor(bot.score);
  $('riding').textContent = player.riding ? 'riding! steer with A/D' : 'paddle out, Space to pop up on a swell';

  for (const k in counts) { const el = $('n-' + (k === 'qa_tag' ? 'qa' : k)); if (el) el.textContent = counts[k]; }
  $('lat').textContent = p95(busLat);
  $('lat-total').textContent = p95(totalLat);
}
setInterval(refreshHud, 250);

connect();
refreshEnergy();
setInterval(refreshEnergy, 30000);
requestAnimationFrame(frame);
