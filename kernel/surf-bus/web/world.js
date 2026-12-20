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
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x8fd3ea);
scene.fog = new THREE.Fog(0x8fd3ea, 90, 260);
const camera = new THREE.PerspectiveCamera(55, 1, 0.1, 600);
scene.add(new THREE.HemisphereLight(0xdff6ff, 0x1a4a5a, 1.1));
const sun = new THREE.DirectionalLight(0xffffff, 1.6);
sun.position.set(-40, 80, 30);
scene.add(sun);

const SHORE_Z = 38, OUTSIDE_Z = -70, BREAK_Z = 30;
const OCEAN_W = 260, OCEAN_D = 200, SEG_W = 140, SEG_D = 110;
const oceanGeo = new THREE.PlaneGeometry(OCEAN_W, OCEAN_D, SEG_W, SEG_D);
oceanGeo.rotateX(-Math.PI / 2);
oceanGeo.translate(0, 0, -50);
const oceanColors = new Float32Array(oceanGeo.attributes.position.count * 3);
oceanGeo.setAttribute('color', new THREE.BufferAttribute(oceanColors, 3));
const ocean = new THREE.Mesh(oceanGeo, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.35, metalness: 0.05, flatShading: true }));
scene.add(ocean);

const beach = new THREE.Mesh(new THREE.BoxGeometry(OCEAN_W, 2, 40), new THREE.MeshStandardMaterial({ color: 0xf1dca7, roughness: 1 }));
beach.position.set(0, -0.6, SHORE_Z + 20);
scene.add(beach);

// ---------- swells (rideable ridges) ----------
// h(x, z) = chop + sum of ridges. A ridge is a gaussian bump in z travelling
// toward the shore, with a gaussian falloff in x. Sets are for Free Surf;
// agent ridges belong to runs and move only when the run progresses.
const ridges = [];
let windFactor = 1; // calm 1, breeze 1.25, offshore 1.5, gale 1.9
function spawnSet() {
  ridges.push({ kind: 'set', x: (Math.random() - 0.5) * 120, z: OUTSIDE_Z - 10, speed: 5.5 + Math.random() * 1.5, height: 1.6 + Math.random() * 0.9, sx: 34, sz: 3.2 });
}
function heightAt(x, z, t) {
  let h = 0.18 * Math.sin(x * 0.21 + t * 1.3 * windFactor) + 0.14 * Math.sin(z * 0.27 - t * 1.7) + 0.08 * Math.sin((x + z) * 0.5 + t * 2.3 * windFactor);
  for (const r of ridges) {
    const dz = z - r.z, dx = x - r.x;
    const steep = dz > 0 ? 0.75 : 1.4; // steeper face toward the shore
    h += r.height * Math.exp(-(dz * dz) / (2 * (r.sz * steep) ** 2) - (dx * dx) / (2 * r.sx * r.sx));
  }
  return h;
}
const deep = new THREE.Color(0x0e5a78), shallow = new THREE.Color(0x3ec2d6), foam = new THREE.Color(0xf4fbff), tmp = new THREE.Color();
function updateOcean(t) {
  const p = oceanGeo.attributes.position;
  for (let i = 0; i < p.count; i++) {
    const x = p.getX(i), z = p.getZ(i);
    const h = heightAt(x, z, t);
    p.setY(i, h);
    const near = clamp((z - OUTSIDE_Z) / (SHORE_Z - OUTSIDE_Z), 0, 1);
    tmp.copy(deep).lerp(shallow, near * 0.8);
    if (h > 1.1) tmp.lerp(foam, clamp((h - 1.1) / 1.2, 0, 1));
    oceanColors[i * 3] = tmp.r; oceanColors[i * 3 + 1] = tmp.g; oceanColors[i * 3 + 2] = tmp.b;
  }
  p.needsUpdate = true;
  oceanGeo.attributes.color.needsUpdate = true;
  oceanGeo.computeVertexNormals();
}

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
  const a = { run_id: ev.run_id, mesh, tag, ridge, x, z: OUTSIDE_Z, targetZ: OUTSIDE_Z, state: 'forming', flip: 0, spin: 0, hop: 0, glow: 0, started: Date.now(), done: 0, jetski: null, name };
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
const player = { mesh: makeSurfer(0xff4f81, 0x1c3d5a), x: 6, z: 0, vx: 0, vz: 0, riding: null, score: 0, name: 'HOST' };
const bot = { mesh: makeSurfer(0x9be15d, 0x3a2a5a), x: -10, z: -10, vx: 0, vz: 0, riding: null, score: 0, name: 'AI', skill: 0.8, decided: null };
const hostTag = label('HOST', '#ff9fbf', 0.6), botTag = label('AI', '#c9ff9a', 0.6);
scene.add(player.mesh, bot.mesh, hostTag, botTag);
const keys = new Set();

function tryPopUp(s) {
  for (const r of ridges) {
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
    s.vx *= 0.94; s.vz *= 0.94;
    s.x += s.vx * dt; s.z += s.vz * dt;
    if (pop) tryPopUp(s);
  }
  s.x = clamp(s.x, -125, 125); s.z = clamp(s.z, OUTSIDE_Z - 15, SHORE_Z - 2);
}
const botOut = [0, 0, false];
const bc = (x, z, p) => { botOut[0] = x; botOut[1] = z; botOut[2] = p; return botOut; };
function botControl(dt) {
  // Head to the nearest incoming set, wait in front of it, pop up when it arrives.
  if (bot.riding) return bc(Math.sin(performance.now() / 700) * 0.6, 0, false);
  let best = null;
  for (const r of ridges) if (r.kind === 'set' && r.z < bot.z + 2 && (!best || r.z > best.z)) best = r;
  if (!best) return bc(0, -0.6, false);
  const ax = clamp((best.x - bot.x) / 10, -1, 1);
  const az = bot.z > BREAK_Z - 12 ? -1 : 0;
  if (best.z > bot.z - 2.5 && bot.decided !== best) { bot.decided = best; return bc(ax, az, Math.random() < bot.skill); }
  return bc(ax, az, false);
}

// ---------- HUD ----------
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
  if (live) {
    busLat.push(Date.now() - ev.emitted_at_us / 1000); if (busLat.length > 300) busLat.shift();
    const t = Date.parse(ev.ts); if (!Number.isNaN(t)) { totalLat.push(Date.now() - t); if (totalLat.length > 300) totalLat.shift(); }
  }
  if (ev.kind === 'energy') { setEnergy(ev.attrs.signal, ev.attrs.advice); return; }
  if (ev.kind === 'qa_tag') { counts.qa_tag++; return; }
  if (!ev.run_id) return;
  const a = agentFor(ev);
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
    state: { player: { x: +player.x.toFixed(2), z: +player.z.toFixed(2), riding: !!player.riding, score: +player.score.toFixed(1) }, bot_score: +bot.score.toFixed(1), agents: agents.size, ridges: ridges.length, wind: windFactor, fps: Math.round(fps) },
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
  mouse.set((e.clientX / innerWidth) * 2 - 1, -(e.clientY / innerHeight) * 2 + 1);
  ray.setFromCamera(mouse, camera);
  const hit = ray.intersectObjects([...agents.values()].map((a) => a.mesh), true)[0];
  let o = hit?.object;
  while (o && !o.userData.run_id) o = o.parent;
  if (o) openXray(o.userData.run_id);
});

// ---------- loop ----------
function resize() {
  const vertical = document.body.classList.contains('vertical');
  const w = vertical ? Math.round(innerHeight * 9 / 16) : innerWidth, h = innerHeight;
  renderer.setSize(w, h, false);
  canvas.style.width = w + 'px'; canvas.style.left = vertical ? `${(innerWidth - w) / 2}px` : '0';
  camera.aspect = w / h; camera.updateProjectionMatrix();
}
addEventListener('resize', resize);
resize();

let last = performance.now(), simT = 0, nextSet = 0, fps = 60;
const camPos = new THREE.Vector3(20, 18, 30), look = new THREE.Vector3();
const camGoal = new THREE.Vector3(), lookGoal = new THREE.Vector3(); // reused: no allocation per frame
let hudAt = 0;
function placeSurfer(mesh, x, z, t, tilt = 0) {
  mesh.position.set(x, heightAt(x, z, t) + 0.1, z);
  mesh.rotation.set(tilt, 0, 0);
}
function frame(now) {
  const real = Math.min(0.05, (now - last) / 1000);
  last = now;
  fps = fps * 0.95 + (1 / Math.max(real, 1e-3)) * 0.05;
  const dt = now < slowUntil ? real * 0.25 : real;
  simT += dt;
  if (simT > nextSet) { spawnSet(); nextSet = simT + 6 + Math.random() * 4; }
  for (let i = ridges.length - 1; i >= 0; i--) {
    const r = ridges[i];
    if (r.kind === 'set') { r.z += r.speed * windFactor * 0.8 * dt; if (r.z > BREAK_Z + 6) ridges.splice(i, 1); else if (r.z > BREAK_Z - 6) r.height *= 1 - dt * 0.9; }
  }
  // Player and bot
  const ax = (keys.has('d') || keys.has('arrowright') ? 1 : 0) - (keys.has('a') || keys.has('arrowleft') ? 1 : 0);
  const az = (keys.has('s') || keys.has('arrowdown') ? 1 : 0) - (keys.has('w') || keys.has('arrowup') ? 1 : 0);
  stepSurfer(player, dt, ax, az, keys.has(' '));
  const [bx, bz, bp] = botControl(dt);
  stepSurfer(bot, dt, bx, bz, bp);
  placeSurfer(player.mesh, player.x, player.z, simT, player.riding ? -0.25 : 0);
  placeSurfer(bot.mesh, bot.x, bot.z, simT, bot.riding ? -0.25 : 0);
  hostTag.position.set(player.x, player.mesh.position.y + 3, player.z);
  botTag.position.set(bot.x, bot.mesh.position.y + 3, bot.z);
  $('score-host').textContent = Math.floor(player.score);
  $('score-ai').textContent = Math.floor(bot.score);
  $('riding').textContent = player.riding ? 'riding! steer with A/D' : 'paddle out, Space to pop up on a swell';
  // Agents
  for (const [id, a] of agents) {
    a.z += (a.targetZ - a.z) * Math.min(1, dt * 0.8);
    a.ridge.z = a.state === 'forming' ? OUTSIDE_Z : a.z - 1.6;
    a.ridge.height = a.state === 'lost' || a.state === 'arrived' ? Math.max(0, a.ridge.height - dt) : Math.max(a.ridge.height, 1);
    a.hop = Math.max(0, a.hop - dt * 1.6); a.spin = Math.max(0, a.spin - dt * 1.4);
    const y = heightAt(a.x, a.z, simT) + 0.1 + Math.sin(a.hop * Math.PI) * 1.8;
    a.mesh.position.set(a.x + Math.sin(simT * 0.7 + hash(id)) * 1.2, y, a.z);
    a.mesh.rotation.set(0, a.spin * Math.PI * 2, a.flip ? Math.PI * 0.9 : 0);
    a.mesh.userData.body.material.emissive?.setHex(a.glow ? 0x0a8f8a : 0x000000);
    a.tag.position.set(a.mesh.position.x, y + 3, a.z);
    if (a.jetski) {
      a.jetski.position.set(a.x + 2.5, heightAt(a.x + 2.5, a.z, simT) + 0.3, a.z + 1);
      if (now > a.jetskiUntil) { scene.remove(a.jetski); a.jetski = null; }
    }
    if (a.done && Date.now() - a.done > a.linger) { scene.remove(a.mesh, a.tag); ridges.splice(ridges.indexOf(a.ridge), 1); agents.delete(id); }
  }
  updateOcean(simT);
  // Camera follows the host from the shore side, a little above.
  camPos.lerp(camGoal.set(player.x + 14, 14, player.z + 24), Math.min(1, real * 2));
  camera.position.copy(camPos);
  look.lerp(lookGoal.set(player.x, 0, player.z - 18), Math.min(1, real * 3));
  camera.lookAt(look);
  renderer.render(scene, camera);
  if (now - hudAt > 250) { // HUD text and percentiles 4x per second, not every frame
    hudAt = now;
    for (const k in counts) { const el = $('n-' + (k === 'qa_tag' ? 'qa' : k)); if (el) el.textContent = counts[k]; }
    $('lat').textContent = p95(busLat);
    $('lat-total').textContent = p95(totalLat);
  }
  requestAnimationFrame(frame);
}
connect();
refreshEnergy();
setInterval(refreshEnergy, 30000);
requestAnimationFrame(frame);
