// LLMS.surf bay: the whole history of the dispatcher as an open world by the sea.
import * as THREE from 'three';
import { makeLand, ground, shoreZ, deck } from './land.js';
import { waveAt, waveGLSL, crestZ, crestHeight, SETS } from './waves.js';
import { plan, loadKit, neededModels, makeCity, makeBoard, PLACES, hash } from './city.js';
import { makePerson, makePlayer } from './player.js';
import { makePanels, paintOf, workKey } from './panels.js';
import en from './locales/en.js';
import pt from './locales/pt.js';

const $ = (id) => document.getElementById(id);
const store = { get(k, d) { try { return JSON.parse(localStorage.getItem(`bay.${k}`)) ?? d; } catch { return d; } }, set(k, v) { try { localStorage.setItem(`bay.${k}`, JSON.stringify(v)); } catch { /* private window */ } } };
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const touch = matchMedia('(pointer: coarse)').matches;
document.body.classList.add('intro');

let lang = store.get('lang', navigator.language.startsWith('pt') ? 'pt' : 'en');
let t = lang === 'pt' ? pt : en;

// ---------- renderer ----------
const renderer = new THREE.WebGLRenderer({ canvas: $('stage'), antialias: !touch, powerPreference: 'high-performance' });
const gl = renderer.getContext(), info = gl.getExtension('WEBGL_debug_renderer_info');
const lite = Boolean(info && /swiftshader|llvmpipe|software/i.test(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)));
let ratio = lite ? 0.6 : Math.min(devicePixelRatio, touch ? 1.6 : 2);
renderer.setPixelRatio(ratio);
renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.12;
renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
const scene = new THREE.Scene();
scene.fog = new THREE.Fog(0xf0d9bd, 170, 620);
const camera = new THREE.PerspectiveCamera(48, 1, 0.3, 1500);
const sunDir = new THREE.Vector3(-0.42, 0.2, 1).normalize();
scene.add(new THREE.HemisphereLight(0xcfe9f5, 0x8a7550, 1.5));
const sun = new THREE.DirectionalLight(0xffd9a0, 3.1);
sun.position.set(-70, 78, 105); sun.target.position.set(0, 0, 10);
sun.castShadow = true; sun.shadow.mapSize.setScalar(lite ? 1024 : touch ? 2048 : 4096); sun.shadow.bias = -0.0004; sun.shadow.normalBias = 0.12;
Object.assign(sun.shadow.camera, { left: -135, right: 135, top: 95, bottom: -95, near: 10, far: 330 });
scene.add(sun, sun.target);
const resize = () => { renderer.setSize(innerWidth, innerHeight, false); camera.aspect = innerWidth / innerHeight; camera.fov = camera.aspect < 0.8 ? 62 : 48; camera.updateProjectionMatrix(); };
addEventListener('resize', resize); resize();

const land = makeLand(THREE, scene, sunDir, waveGLSL, lite);

// ---------- data ----------
async function readAtlas() {
  for (const url of ['atlas.json', 'bay/atlas.json']) { try { const r = await fetch(url); if (r.ok) return await r.json(); } catch { /* next source */ } }
  throw Error('No atlas. Start the world with bin/llms-surf-world, which builds it.');
}
const atlas = await readAtlas().catch((e) => { $('intro-text').textContent = e.message; throw e; });
const lessons = atlas.specs.flatMap((s) => s.lessons.map((l) => ({ ...l, box: s })));
atlas.lessonTotal = lessons.length;
const found = new Set(store.get('found', []));
const live = await fetch('health').then((r) => r.ok && r.headers.get('content-type')?.includes('json')).catch(() => false);
let panels = makePanels(atlas, t, lang);

function words() {
  document.documentElement.lang = lang;
  for (const el of document.querySelectorAll('[data-t]')) el.textContent = t[el.dataset.t];
  $('intro-text').textContent = t.introLead(atlas);
  $('lang').textContent = lang === 'pt' ? 'EN' : 'PT';
  $('hint').textContent = t.hintKeys;
  if (ready) $('enter').textContent = t.enter;
  $('places').innerHTML = `<button data-go="overview">${t.overview}</button>` + ['surf', ...Object.keys(PLACES)].map((k) => `<button data-go="${k}">${t.places[k]}</button>`).join('');
  for (const l of labels) if (l.key) l.el.textContent = t.places[l.key];
  soundLabel(); count();
}
function count() {
  const level = t.levels[Math.min(t.levels.length - 1, Math.floor((found.size / Math.max(1, lessons.length)) * t.levels.length))];
  $('counts').innerHTML = `<span><b>${atlas.totals.runs}</b> ${t.runs}</span><span><b>${found.size}/${lessons.length}</b> ${t.found}</span><span><b>${atlas.totals.verified}</b> ${t.verified}</span><span>${level}</span>`;
}

// ---------- labels ----------
const labels = [];
function label(text, kind, at, reach, key = null) {
  const el = document.createElement('span'); el.className = kind; el.textContent = text; $('labels').append(el);
  const l = { el, at, reach, key, size: 0 }; labels.push(l); return l;
}
const ndc = new THREE.Vector3();
function layLabels() {
  const open = document.body.classList.contains('intro');
  const boxes = [];
  for (const l of labels) {
    ndc.copy(l.at); const d = ndc.distanceTo(camera.position); ndc.project(camera);
    let show = !open && d < l.reach && d > 5 && ndc.z < 1 && Math.abs(ndc.x) < 1 && ndc.y < 0.84 && ndc.y > -0.8;
    const x = (ndc.x * 0.5 + 0.5) * innerWidth, y = (0.5 - ndc.y * 0.5) * innerHeight;
    if (show) { // first come, first served: landmarks are registered first
      l.size ||= l.el.offsetWidth || l.el.textContent.length * 7.4 + 18;
      const b = [x - l.size / 2, y - 26, x + l.size / 2, y];
      if (boxes.some((o) => b[0] < o[2] + 4 && b[2] > o[0] - 4 && b[1] < o[3] + 2 && b[3] > o[1] - 2)) show = false; else boxes.push(b);
    }
    l.el.style.display = show ? '' : 'none';
    if (show) l.el.style.transform = `translate(${x}px,${y}px) translate(-50%,-100%)`;
  }
}

// ---------- world ----------
let ready = false;
let audio = null, sound = store.get('sound', true);
const soundLabel = () => { $('sound').textContent = sound ? t.soundOn : t.soundOff; $('sound').setAttribute('aria-pressed', sound); };
words();
const city = plan(atlas);
const crowdNames = ['male-a', 'female-b', 'male-c', 'female-d', 'male-e', 'female-f'].map((n) => `people/character-${n}`);
const kit = await loadKit(THREE, [...neededModels(city), ...crowdNames], (v) => { $('enter').textContent = `${t.loading} ${Math.round(v * 100)}%`; });
const town = makeCity(THREE, scene, city, kit);
const tops = { boards: 15, university: 29, operations: 24, market: 9, port: 18, oracle: 18, creators: 13 };
for (const [k, p] of Object.entries(PLACES)) label(t.places[k], 'land', new THREE.Vector3(p.x, tops[k], p.z), 420, k);
for (const d of city.districts) label(d.project.name, 'district', new THREE.Vector3(d.x, d.big ? 13 : 8, d.z), d.big ? 210 : 62);

const START = { x: 6, z: 33 };
const player = makePlayer(THREE, scene, kit.get('people/character-male-e'), town, START);
let chosen = store.get('board', null);
if (chosen) player.paint(paintOf(chosen)[0]);

// Models at work: people on the streets, and the latest runs out on the waves.
const crowd = [];
for (let i = 0; i < (lite ? 6 : touch ? 12 : 24); i++) {
  const p = makePerson(THREE, kit.get(crowdNames[i % 6]), 1.35), h = hash(`walker${i}`);
  const along = i % 2 === 0, lane = along ? -46 + 1.8 + (h % 7) * 12 + 1.35 : -89.1 + 1.8 + (h % 12) * 16.2 + 1.35;
  scene.add(p.root); p.play('walk'); crowd.push({ ...p, along, lane, phase: h % 160, v: 1.7 + (h % 10) / 12 });
}
const riders = atlas.runs.slice(-9).reverse().map((run, i) => {
  const p = makePerson(THREE, kit.get(crowdNames[i % 6]), 1.35), [a, b] = paintOf(run.family), board = makeBoard(THREE, a, b);
  p.root.add(board); p.body.rotation.y = Math.PI / 2.6; p.body.position.y = 0.08; p.play('holding-both'); scene.add(p.root);
  const at = new THREE.Vector3(); label(run.name, 'rider', at, 85);
  return { ...p, run, at, lane: -62 + ((i * 53) % 118), k: i % SETS, h: hash(run.id) };
});
const boats = [0, 1, 2, 3].map((i) => { const m = kit.get(i % 2 ? 'watercraft/boat-sail-a' : 'watercraft/boat-sail-b').scene.clone(); m.scale.setScalar(1.7); scene.add(m); return { m, r: 34 + i * 23, a: i * 1.7, x: i % 2 ? 150 : -40, z: 205 + i * 22 }; });

// Lessons are lying around the city. Finding one is learning it.
const shardGeo = new THREE.OctahedronGeometry(0.5), shardMat = new THREE.MeshBasicMaterial({ color: 0x9ff5ec, toneMapped: false });
const shards = new THREE.InstancedMesh(shardGeo, shardMat, Math.max(1, lessons.length));
const shardAt = lessons.map((l, i) => {
  const h = hash(l.id);
  if (i % 9 === 0) { const a = h % 628 / 100, r = 9 + (h % 8); return { x: PLACES.creators.x + Math.cos(a) * r, z: PLACES.creators.z + Math.sin(a) * r }; }
  if (i % 5 === 0) { const x = -78 + (h % 1450) / 10; return { x, z: shoreZ(x) - 4 - (h >> 9) % 6 }; }
  return h % 2 ? { x: -87.3 + ((h >> 4) % 12) * 16.2, z: -44 + ((h >> 9) % 720) / 10 } : { x: -87 + ((h >> 4) % 1780) / 10, z: -44.2 + ((h >> 15) % 7) * 12 };
});
shards.frustumCulled = false; scene.add(shards);
const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), v3 = new THREE.Vector3(), s3 = new THREE.Vector3();
function layShards(time) {
  shardAt.forEach((p, i) => {
    const gone = found.has(lessons[i].id);
    shards.setMatrixAt(i, m4.compose(v3.set(p.x, deck(p.x, p.z) + 1.3 + Math.sin(time * 2 + i) * 0.18, p.z), q.setFromAxisAngle(up, time * 1.4 + i), s3.set(0.62, 1, 0.62).multiplyScalar(gone ? 1e-4 : 1)));
  });
  shards.instanceMatrix.needsUpdate = true;
}

// ---------- sound: synthesized, starts with the first click ----------
function startAudio() {
  if (audio || !sound) return;
  const ctx = new (window.AudioContext || window.webkitAudioContext)(), len = ctx.sampleRate * 4, buf = ctx.createBuffer(1, len, ctx.sampleRate), d = buf.getChannelData(0);
  let b = 0; for (let i = 0; i < len; i++) { b = b * 0.985 + (Math.random() * 2 - 1) * 0.06; d[i] = b * Math.min(1, i / 9000, (len - i) / 9000); }
  const src = ctx.createBufferSource(); src.buffer = buf; src.loop = true;
  const low = ctx.createBiquadFilter(); low.type = 'lowpass'; low.frequency.value = 900;
  const gain = ctx.createGain(); gain.gain.value = 0; src.connect(low).connect(gain).connect(ctx.destination); src.start();
  audio = { ctx, gain, low };
}
function chime(notes, type = 'sine') {
  if (!audio || !sound) return;
  notes.forEach((f, i) => { const o = audio.ctx.createOscillator(), g = audio.ctx.createGain(), at = audio.ctx.currentTime + i * 0.085; o.type = type; o.frequency.value = f; g.gain.setValueAtTime(0, at); g.gain.linearRampToValueAtTime(0.13, at + 0.012); g.gain.exponentialRampToValueAtTime(0.0008, at + 0.55); o.connect(g).connect(audio.ctx.destination); o.start(at); o.stop(at + 0.6); });
}
$('sound').onclick = () => { sound = !sound; store.set('sound', sound); if (sound) startAudio(); soundLabel(); };
$('lang').onclick = () => { lang = lang === 'pt' ? 'en' : 'pt'; t = lang === 'pt' ? pt : en; store.set('lang', lang); panels = makePanels(atlas, t, lang); for (const l of labels) l.size = 0; words(); if (sheetNow) openSheet(...sheetNow); };

// ---------- camera ----------
const view = { mode: 'intro', yaw: 0, pitch: 0.36, dist: 13, look: new THREE.Vector3(0, 4, 6), from: null, blend: 1, orbit: 0 };
const eye = new THREE.Vector3(), aim = new THREE.Vector3(), fromEye = new THREE.Vector3(), fromAim = new THREE.Vector3();
const spot = new THREE.Vector3(2, 2, 6);
function setView(mode, options = {}) { fromEye.copy(camera.position); fromAim.copy(aim); view.blend = calm ? 1 : 0; view.mode = mode; Object.assign(view, options); }
function wantCamera(time) {
  if (view.mode === 'walk') {
    const s = player.s, far = view.dist * (s.surfing ? 1.35 : 1), h = 1.7;
    aim.set(s.x, s.y + h, s.z);
    eye.set(s.x + Math.sin(view.yaw) * Math.cos(view.pitch) * far, s.y + h + Math.sin(view.pitch) * far, s.z + Math.cos(view.yaw) * Math.cos(view.pitch) * far);
    eye.y = Math.max(eye.y, ground(eye.x, eye.z) + 0.8, 1.4 + (s.surfing ? waveAt(eye.x, eye.z, time).y : 0));
  } else {
    if (view.mode === 'intro') { view.yaw = -0.34 + Math.sin(time * 0.05) * 0.2; view.pitch = 0.33; view.dist = camera.aspect < 0.8 ? 205 : 150; }
    // The intro text sits on the left, so the coast is framed to its right.
    aim.copy(view.mode === 'intro' && camera.aspect > 1 ? v3.set(-24, 2, 22) : view.mode === 'intro' ? v3.set(0, -34, 22) : spot);
    eye.set(aim.x + Math.sin(view.yaw) * Math.cos(view.pitch) * view.dist, Math.max(3, aim.y + Math.sin(view.pitch) * view.dist), aim.z + Math.cos(view.yaw) * Math.cos(view.pitch) * view.dist);
  }
}
function overview(at = null, dist = null) { spot.set(at ? at.x : 0, 2, at ? at.z : 14); setView('sky', { yaw: at ? 0.25 : -0.2, pitch: at ? 0.62 : 0.52, dist: dist || (camera.aspect < 0.8 ? 230 : 165) }); }
function walk() { setView('walk', { yaw: view.mode === 'intro' ? Math.PI * 0.94 : view.yaw, pitch: 0.24, dist: 12 }); }

// ---------- input ----------
const keys = new Set(), stick = { x: 0, y: 0 };
addEventListener('keydown', (e) => {
  if (e.target.closest?.('input,textarea') || e.metaKey || e.ctrlKey) return;
  if (e.code === 'Escape') return closeSheet();
  if (e.code === 'KeyE') return $('prompt').hidden || $('prompt').firstChild.click();
  keys.add(e.code);
  if (/^(Arrow|Key[WASD]$)/.test(e.code)) { if (view.mode === 'sky') walk(); if (e.code.startsWith('Arrow')) e.preventDefault(); }
});
addEventListener('keyup', (e) => keys.delete(e.code));
addEventListener('blur', () => keys.clear());
const pointers = new Map(); let moved = 0, pinch = 0;
const canvas = $('stage');
canvas.addEventListener('pointerdown', (e) => { canvas.setPointerCapture(e.pointerId); pointers.set(e.pointerId, [e.clientX, e.clientY]); if (pointers.size === 1) moved = 0; pinch = 0; });
canvas.addEventListener('pointermove', (e) => {
  const p = pointers.get(e.pointerId); if (!p) return;
  const dx = e.clientX - p[0], dy = e.clientY - p[1]; moved += Math.abs(dx) + Math.abs(dy); p[0] = e.clientX; p[1] = e.clientY;
  if (pointers.size === 2) { const [a, b] = [...pointers.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]); if (pinch) zoom(pinch / d); pinch = d; return; }
  if (view.mode === 'intro') return;
  view.yaw -= dx * 0.0052; view.pitch = Math.max(view.mode === 'walk' ? -0.12 : 0.14, Math.min(1.35, view.pitch + dy * 0.004));
});
const release = (e) => { const had = pointers.delete(e.pointerId); if (had && !pointers.size && moved < 9 && e.type === 'pointerup' && view.mode !== 'intro') tap(e.clientX, e.clientY); };
canvas.addEventListener('pointerup', release); canvas.addEventListener('pointercancel', release);
const zoom = (k) => { const [lo, hi] = view.mode === 'walk' ? [5, 42] : [28, 260]; view.dist = Math.max(lo, Math.min(hi, view.dist * k)); };
canvas.addEventListener('wheel', (e) => { e.preventDefault(); if (view.mode !== 'intro') zoom(Math.exp(e.deltaY * 0.0011)); }, { passive: false });
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
function tap(x, y) {
  mouse.set((x / innerWidth) * 2 - 1, 1 - (y / innerHeight) * 2); ray.setFromCamera(mouse, camera);
  const hit = ray.intersectObjects(town.pickable, false)[0], floor = ray.intersectObject(land.land, false)[0];
  if (hit && (!floor || hit.distance < floor.distance + 0.5)) { const b = town.at(hit); if (b) return openSheet('building', b.run); }
  const at = floor?.point || ray.ray.intersectPlane(new THREE.Plane(up, 0), new THREE.Vector3());
  if (!at) return;
  for (const [k, p] of Object.entries(PLACES)) if (Math.hypot(p.x - at.x, p.z - at.z) < 7) return openSheet(k);
  if (view.mode === 'walk') player.s.goal = { x: at.x, z: at.z }; else if (view.mode === 'sky') { place(at.x, at.z); walk(); }
}
if (touch) {
  const base = $('stick'), knob = base.firstElementChild;
  const move = (e) => { const r = base.getBoundingClientRect(); let x = (e.clientX - r.left - r.width / 2) / 46, y = (e.clientY - r.top - r.height / 2) / 46; const d = Math.hypot(x, y); if (d > 1) { x /= d; y /= d; } stick.x = x; stick.y = y; knob.style.transform = `translate(${x * 38}px,${y * 38}px)`; };
  base.addEventListener('pointerdown', (e) => { base.setPointerCapture(e.pointerId); if (view.mode === 'sky') walk(); move(e); });
  base.addEventListener('pointermove', (e) => { if (base.hasPointerCapture(e.pointerId)) move(e); });
  const stop = () => { stick.x = stick.y = 0; knob.style.transform = ''; };
  base.addEventListener('pointerup', stop); base.addEventListener('pointercancel', stop);
}

// ---------- sheets ----------
let sheetNow = null;
function openSheet(kind, arg = null) {
  sheetNow = [kind, arg];
  const html = { building: () => panels.building(arg, live), boards: () => panels.boards(chosen), university: () => panels.university(arg, found), operations: () => panels.operations(city.shown), oracle: panels.oracle, port: panels.port, market: panels.market, creators: () => panels.creators(live) }[kind]();
  $('sheet-body').innerHTML = html; $('sheet').hidden = false; $('sheet').scrollTop = 0; $('prompt').hidden = true;
}
function closeSheet() { if (view.visit) { view.visit = false; if (view.mode === 'sky') walk(); } sheetNow = null; $('sheet').hidden = true; for (const b of $('places').children) b.classList.remove('on'); }
$('close').onclick = closeSheet;
$('sheet-body').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  const d = b.dataset;
  if (d.box) openSheet('university', d.box);
  else if (d.open) openSheet(d.open);
  else if (d.board) { chosen = d.board; store.set('board', chosen); player.paint(paintOf(chosen)[0]); chime([523, 784]); openSheet('boards'); }
  else if (d.project) { const p = city.districts.find((x) => x.project.name === d.project); if (p) { view.visit = false; if (camera.aspect < 0.8) closeSheet(); overview(p, 62); } }
  else if (d.order) { const r = atlas.runs.find((x) => x.id === d.order); navigator.clipboard?.writeText(t.order(r)).then(() => toast(t.copied, r.name), () => toast(r.name, t.order(r))); }
  else if ('replay' in d) startReplay();
  else if (d.world === '1') go('surf');
  else if (d.world === '0') closeSheet();
});
let toastEnd = 0;
function toast(title, text, seconds = 7) { const box = $('toast'); box.innerHTML = ''; const b = document.createElement('b'), p = document.createElement('p'); b.textContent = title; p.textContent = text; box.append(b, p); box.hidden = false; toastEnd = performance.now() + seconds * 1000; }

// ---------- a full surf game, when the host supplies one ----------
// <meta name="bay-surf" content="file.json"> names a file {"html": "..."}: one self-contained page. It runs in
// a sandbox and may report a finished wave with postMessage({greenroom: {total, tube}}). Without the file, or
// without WebGPU, the waves of the bay stay the place to surf.
let surfGame = null, surfFrame = null;
const surfMeta = document.querySelector('meta[name="bay-surf"]');
if (surfMeta && navigator.gpu) navigator.gpu.requestAdapter().then((a) => { if (a) surfGame = surfMeta.content; }).catch(() => {});
async function openSurf() {
  if (surfFrame) return;
  const box = document.createElement('div'), back = document.createElement('button'), frame = document.createElement('iframe');
  box.id = 'surf-game'; back.className = 'ghost'; back.textContent = t.backToCity; back.onclick = closeSurf;
  frame.setAttribute('sandbox', 'allow-scripts allow-popups'); frame.allow = 'fullscreen; autoplay; gamepad'; frame.title = t.places.surf;
  box.append(frame, back); document.body.append(box); surfFrame = frame; keys.clear();
  renderer.setAnimationLoop(null); if (audio) audio.gain.gain.value = 0;
  try {
    const reply = await fetch(surfGame); if (!reply.ok) throw Error(reply.status);
    const { html } = await reply.json(), rivals = atlas.boards.filter((b) => b.name !== 'Other').slice(0, 3).map((b) => b.name);
    if (surfFrame !== frame) return;
    frame.srcdoc = html.replace('<body>', () => `<body><script>window.RIVAIS=${JSON.stringify(rivals).replace(/</g, '\\u003c')}</script>`);
    frame.onload = () => frame.focus();
  } catch { closeSurf(); surfGame = null; go('surf'); }
}
function closeSurf() { if (!surfFrame) return; surfFrame = null; $('surf-game').remove(); renderer.setAnimationLoop(loop); }
addEventListener('message', (e) => {
  const w = e.data?.greenroom; if (!surfFrame || e.source !== surfFrame.contentWindow || !w || !Number.isFinite(w.total)) return;
  store.set('waves', store.get('waves', 0) + 1); if (w.total > store.get('wave', 0)) store.set('wave', w.total);
});

const doors = { boards: [0, 8], university: [0, 8.4], operations: [0, 7.4], market: [0, 5.6], port: [-6, 4], oracle: [4, -9], creators: [0, -11] };
function place(x, z) { const s = player.s; s.x = x; s.z = z; s.vx = s.vz = 0; s.goal = null; }
function go(k) {
  stopReplay(); view.visit = false;
  if (k === 'overview') { closeSheet(); return overview(); }
  if (k === 'surf' && surfGame) { closeSheet(); openSurf(); return; }
  if (k === 'surf') { closeSheet(); place(-12, 126); player.s.surfing = false; setView('walk', { yaw: Math.PI * 0.12, pitch: 0.16, dist: 11 }); toast(t.places.surf, t.surfHow); return; }
  const p = PLACES[k], [dx, dz] = doors[k];
  place(p.x + dx, p.z + dz); player.s.face = Math.atan2(-dx, -dz);
  spot.set(p.x, tops[k] * 0.42, p.z);
  setView('sky', { yaw: Math.atan2(dx, dz) + 0.42, pitch: 0.4, dist: (camera.aspect < 0.8 ? 40 : 30) + tops[k] });
  view.visit = true;
  openSheet(k);
  for (const b of $('places').children) b.classList.toggle('on', b.dataset.go === k);
}
$('places').onclick = (e) => { const b = e.target.closest('button'); if (b) go(b.dataset.go); };
$('brand').onclick = () => { stopReplay(); closeSheet(); document.body.classList.add('intro'); $('intro').classList.remove('gone'); $('stick').hidden = true; setView('intro'); };
function leaveIntro() { startAudio(); document.body.classList.remove('intro'); $('intro').classList.add('gone'); $('stick').hidden = !touch; }
$('enter').onclick = () => { leaveIntro(); walk(); chime([392, 523, 659]); setTimeout(() => { $('hint').style.opacity = 0; }, 14000); };
$('replay-intro').onclick = () => { leaveIntro(); startReplay(); };

// ---------- replay: the city grows again ----------
let replay = null;
const order = [...city.buildings].sort((a, b) => a.run.at.localeCompare(b.run.at));
order.forEach((b, i) => { b.order = i; });
function startReplay() { closeSheet(); overview(); view.yaw = -0.6; replay = { n: 0, last: -1, seconds: Math.max(18, Math.min(46, order.length * 0.16)) }; $('replay-bar').hidden = false; }
function stopReplay() { if (!replay) return; replay = null; town.grow(null); $('replay-bar').hidden = true; }
$('replay-stop').onclick = stopReplay;
const pop = (v) => (v <= 0 ? 0 : v >= 1 ? 1 : 1 + 2.2 * (v - 1) ** 3 + 1.2 * (v - 1) ** 2);
function tickReplay(dt) {
  if (!replay) return;
  replay.n += (dt * order.length) / replay.seconds; view.yaw += dt * 0.022;
  town.grow((b) => pop((replay.n - b.order) / 5));
  const i = Math.min(order.length - 1, Math.floor(replay.n));
  if (i !== replay.last) { replay.last = i; $('replay-date').textContent = new Date(order[i].run.at).toLocaleDateString(lang, { day: 'numeric', month: 'long', year: 'numeric' }); $('replay-count').textContent = t.replayCount(i + 1); $('replay-fill').style.width = `${((i + 1) / order.length) * 100}%`; if (i % 6 === 0) chime([330 + (i % 48) * 9], 'triangle'); }
  if (replay.n > order.length + 14) { stopReplay(); chime([523, 659, 784, 1046]); }
}

// ---------- live: when the bus is running, new events reach the bay ----------
if (live) {
  const es = new EventSource('events?replay=0');
  es.addEventListener('world', (e) => { const ev = JSON.parse(e.data); if (['wave', 'arrival', 'wipeout', 'rescue'].includes(ev.kind)) { toast(`${t.live}: ${ev.kind}`, ev.label, 5); chime(ev.kind === 'wipeout' ? [220, 165] : [440, 660]); } });
}

// ---------- loop ----------
const clock = new THREE.Timer();
let time = 0, slow = 0, frames = 0, promptFor = '';
function step(dt) {
  time += dt;
  land.tick(time); town.tick(time); layShards(time); tickReplay(dt);
  const f = Number(keys.has('KeyW') || keys.has('ArrowUp')) - Number(keys.has('KeyS') || keys.has('ArrowDown')) - stick.y;
  const r = Number(keys.has('KeyD') || keys.has('ArrowRight')) - Number(keys.has('KeyA') || keys.has('ArrowLeft')) + stick.x;
  let ax = 0, az = 0;
  if (view.mode === 'walk' && (f || r)) { const n = Math.max(1, Math.hypot(f, r)); ax = (-Math.sin(view.yaw) * f + Math.cos(view.yaw) * r) / n; az = (-Math.cos(view.yaw) * f - Math.sin(view.yaw) * r) / n; }
  player.tick(dt, time, ax, az, keys.has('ShiftLeft') || keys.has('ShiftRight') || Math.hypot(stick.x, stick.y) > 0.93);
  for (const c of crowd) { const span = c.along ? 178 : 70, d = (c.phase + time * c.v) % (span * 2), back = d > span, v = (back ? span * 2 - d : d) + (c.along ? -89 : -45); const x = c.along ? v : c.lane, z = c.along ? c.lane : v; c.root.position.set(x, 1.55, z); c.root.rotation.y = c.along ? (back ? -Math.PI / 2 : Math.PI / 2) : back ? Math.PI : 0; c.mixer.update(dt); }
  for (const s of riders) {
    const zc = crestZ(s.k, time), x = s.lane + 13 * Math.sin(time * 0.42 + s.h), up1 = crestHeight(s.k, x, zc), on = up1 > 0.6 && zc > 60, z = on ? zc - 1.5 : zc < 120 ? 128 + (s.h % 20) : zc;
    s.show = (s.show ?? 0) + ((on ? 1 : 0) - (s.show ?? 0)) * Math.min(1, dt * 4);
    s.root.visible = s.show > 0.05; s.root.scale.setScalar(Math.max(0.01, s.show));
    s.root.position.set(x, waveAt(x, z, time).y + 0.1, z); s.root.rotation.set(0.25, Math.PI + Math.cos(time * 0.42 + s.h) * -0.9, 0, 'YXZ');
    s.at.set(x, s.root.position.y + (s.root.visible ? 2.6 : -999), z); s.mixer.update(dt);
  }
  for (const b of boats) { const a = b.a + time * (1.6 / b.r); b.m.position.set(b.x + Math.cos(a) * b.r, 0.1 + 0.2 * Math.sin(time + b.a), b.z + Math.sin(a) * b.r * 0.5); b.m.rotation.set(0, Math.atan2(-Math.sin(a), Math.cos(a) * 0.5), 0.05 * Math.sin(time * 0.8 + b.a)); }
  const s = player.s;
  if (view.mode === 'walk') {
    shardAt.forEach((p, i) => { if (!found.has(lessons[i].id) && Math.hypot(p.x - s.x, p.z - s.z) < 1.7) { const l = lessons[i]; found.add(l.id); store.set('found', [...found]); count(); chime([659, 880, 1175]); toast(`${t.lessonFound} · ${t.boxTitle[l.box.id] || l.box.title}`, l.title + (l.fix ? `. ${l.fix}` : ''), 11); } });
    $('ride').hidden = !s.riding && s.score < 1;
    if (s.riding && s.score > 12) $('toast').hidden = true;
    if (!$('ride').hidden) { $('ride-score').textContent = Math.round(s.score); const best = Math.max(store.best ?? (store.best = store.get('ride', 0)), Math.round(Math.max(s.best, s.score))); if (best > store.best) { store.best = best; store.set('ride', best); } $('ride-best').textContent = t.best(best); }
    const door = Object.entries(PLACES).find(([, p]) => Math.hypot(p.x - s.x, p.z - s.z) < 10.5), b = door ? null : town.near(s.x, s.z);
    const id = !$('sheet').hidden || s.surfing ? '' : door ? `d:${door[0]}` : b ? `b:${b.run.id}` : '';
    if (id !== promptFor) { promptFor = id; $('prompt').hidden = !id; $('prompt').innerHTML = ''; if (id) { const btn = document.createElement('button'); btn.className = 'primary'; btn.textContent = door ? t.open(t.places[door[0]]) : t.inspect(b.run.name); btn.onclick = () => (door ? openSheet(door[0]) : openSheet('building', b.run)); $('prompt').append(btn); } }
  } else { $('ride').hidden = true; if (promptFor) { promptFor = ''; $('prompt').hidden = true; } }
  if (!$('toast').hidden && performance.now() > toastEnd) $('toast').hidden = true;
  if (audio) audio.gain.gain.value += ((sound ? Math.max(0.05, 0.75 - Math.abs(shoreZ(s.x) + 8 - s.z) / 95) * (s.riding ? 1.5 : 1) : 0) - audio.gain.gain.value) * 0.05;
  wantCamera(time);
  if (view.blend < 1) { view.blend = Math.min(1, view.blend + dt / 1.7); const k = view.blend * view.blend * (3 - 2 * view.blend); eye.lerpVectors(fromEye, eye, k); v3.lerpVectors(fromAim, aim, k); aim.copy(v3); }
  camera.position.copy(eye); camera.lookAt(aim);
  // The open sheet covers part of the screen, so the picture moves into what is left.
  const sheet = $('sheet').hidden ? 0 : 1, wide = innerWidth > 700;
  view.shift = (view.shift ?? 0) + (sheet - (view.shift ?? 0)) * (calm ? 1 : Math.min(1, dt * 5));
  if (view.shift > 0.002) camera.setViewOffset(innerWidth, innerHeight, wide ? 235 * view.shift : 0, wide ? 0 : innerHeight * 0.3 * view.shift, innerWidth, innerHeight); else if (camera.view?.enabled) camera.clearViewOffset();
}
function loop() {
  clock.update(); const dt = Math.min(0.05, clock.getDelta());
  step(dt); renderer.render(scene, camera); layLabels();
  // A weak phone gets fewer pixels rather than fewer frames.
  slow += clock.getDelta() > 0.03 ? 1 : 0;
  if (++frames % 90 === 0) { if (slow > 55 && ratio > 0.8 && !lite) { ratio = Math.max(0.8, ratio - 0.3); renderer.setPixelRatio(ratio); resize(); } slow = 0; }
}
ready = true;
for (const id of ['enter', 'replay-intro']) $(id).disabled = false;
words();
window.bay = { atlas, city, player, go, overview, openSheet, startReplay, step, view, workKey, info: renderer.info };
renderer.setAnimationLoop(loop);
