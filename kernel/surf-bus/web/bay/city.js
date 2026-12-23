// Every building is one dispatched run. Placement is a pure function of the atlas, so the same
// history always grows the same city.
import { GLTFLoader } from '../vendor/loaders/GLTFLoader.js';
import { ground, ISLAND, HEAD, BRIDGE, shoreZ } from './land.js';

export const hash = (s) => { let h = 2166136261; for (const c of String(s)) { h ^= c.charCodeAt(0); h = Math.imul(h, 16777619); } h ^= h >>> 15; return Math.imul(h, 2246822519) >>> 0; };
const COLS = 11, ROWS = 6, LOT = 4.2, ROAD = 3.6, BW = LOT * 3 + ROAD, BH = LOT * 2 + ROAD;
const X0 = -(COLS * BW) / 2, Z0 = -46, BASE = 1.5;
const letters = (n) => [...'abcdefghijklmnopqrstuvwxyz'.slice(0, n)];
const LOW = [...'aceko'].map((l) => `suburban/building-type-${l}`).concat(letters(8).map((l) => `commercial/building-${l}`));
const MID = [...'ijklmn'].map((l) => `commercial/building-${l}`);
const HIGH = [...'abcde'].map((l) => `commercial/building-skyscraper-${l}`);
const WORKS = [...'abcdhjnqs'].map((l) => `industrial/building-${l}`);
const HEAVY = new Set(['gpu-ops', 'deploy-ops', 'voice-video']);

export const PLACES = {
  boards: { x: 0, z: 0, cell: [1, 4] }, university: { x: 0, z: 0, cell: [3, 1] }, operations: { x: 0, z: 0, cell: [5, 5] },
  market: { x: 0, z: 0, cell: [8, 3] }, port: { x: 98, z: -8 }, oracle: { x: HEAD.x, z: HEAD.z }, creators: { x: ISLAND.x, z: ISLAND.z },
};
const cellCentre = (c, r) => ({ x: X0 + ROAD + c * BW + (LOT * 3) / 2, z: Z0 + ROAD + r * BH + LOT });
for (const place of Object.values(PLACES)) if (place.cell) Object.assign(place, cellCentre(...place.cell));

export function plan(atlas) {
  const taken = new Set(Object.values(PLACES).filter((p) => p.cell).map((p) => p.cell.join()));
  const free = [];
  for (let r = 0; r < ROWS; r++) for (let c = 0; c < COLS; c++) if (!taken.has([c, r].join())) free.push({ c, r, ...cellCentre(c, r) });
  const lotsLeft = free.length * 6;
  const kept = new Set(atlas.runs.slice(-Math.floor(lotsLeft * 0.86)).map((r) => r.id));
  const by = new Map(atlas.projects.map((p) => [p.name, []]));
  for (const run of atlas.runs) if (kept.has(run.id)) by.get(run.project).push(run);
  const slow = atlas.runs.map((r) => r.seconds).filter(Boolean).sort((a, b) => a - b);
  const rank = (s) => (s ? slow.findIndex((v) => v >= s) / slow.length : 0);
  const districts = [], buildings = [], small = [];
  const settle = (name, runs, blocks) => {
    const lots = blocks.flatMap((b) => [0, 1, 2, 3, 4, 5].map((i) => ({ x: b.x + ((i % 3) - 1) * LOT, z: b.z + (i < 3 ? -LOT : LOT) / 2, face: i < 3 ? Math.PI : 0 })));
    runs.forEach((run, i) => {
      const lot = lots[i], h = hash(run.id), tall = rank(run.seconds);
      const works = HEAVY.has(run.domain);
      const pool = works ? WORKS : tall > 0.9 ? HIGH : tall > 0.45 ? MID : LOW;
      const ruin = run.state === 'failed' || run.state === 'abandoned';
      buildings.push({ run, x: lot.x, z: lot.z, turn: lot.face, model: ruin ? null : pool[h % pool.length], scale: works ? 1.65 : 2.05, stretch: 0.85 + tall * 0.6, h });
    });
    return lots.slice(runs.length);
  };
  const take = (at) => {
    free.sort((a, b) => Math.hypot(a.x - at.x, (a.z - at.z) * 1.25) - Math.hypot(b.x - at.x, (b.z - at.z) * 1.25));
    return free.shift();
  };
  const parks = [];
  for (const project of atlas.projects) {
    const runs = by.get(project.name);
    if (!runs.length) continue;
    if (runs.length <= 3) { small.push([project, runs]); continue; }
    const blocks = [take({ x: 8, z: -4 })];
    while (blocks.length < Math.ceil(runs.length / 6)) blocks.push(take({ x: blocks.reduce((s, b) => s + b.x, 0) / blocks.length, z: blocks.reduce((s, b) => s + b.z, 0) / blocks.length }));
    parks.push(...settle(project.name, runs, blocks));
    districts.push({ project, x: blocks.reduce((s, b) => s + b.x, 0) / blocks.length, z: blocks.reduce((s, b) => s + b.z, 0) / blocks.length, big: runs.length > 9 });
  }
  let row = null, used = 6; // one-delivery projects share a block, the way small shops share a street
  let pending = [];
  const flush = () => { if (row) parks.push(...settle('', pending, [row])); pending = []; };
  for (const [project, runs] of small) {
    if (used + runs.length > 6) { flush(); row = take({ x: 0, z: -10 }); used = 0; if (!row) break; }
    const i = used;
    pending.push(...runs); used += runs.length;
    districts.push({ project, x: row.x + ((i % 3) - 1) * LOT, z: row.z + (i < 3 ? -LOT : LOT) / 2, big: false });
  }
  flush();
  for (const block of free) for (let i = 0; i < 6; i++) parks.push({ x: block.x + ((i % 3) - 1) * LOT, z: block.z + (i < 3 ? -LOT : LOT) / 2 });
  return { districts, buildings, parks, lawns: free, specs: atlas.specs, shown: buildings.length };
}

// A static copy of the bay can carry all models in one file (bin/bay-snapshot.sh writes it and names
// it in a <meta name="bay-kit">); a server on this machine hands them out one by one.
async function openPack(meta, onStep) {
  const reader = (await fetch(meta.content)).body.getReader(), chunks = [], total = Number(meta.dataset.bytes);
  for (let got = 0; ;) { const { done, value } = await reader.read(); if (done) break; chunks.push(value); got += value.length; onStep(Math.min(0.9, (got / total) * 0.9)); }
  return JSON.parse(await new Blob(chunks).text());
}
export async function loadKit(THREE, names, onStep) {
  const loader = new GLTFLoader(), kit = new Map(), meta = document.querySelector('meta[name="bay-kit"]');
  const pack = meta && await openPack(meta, onStep), from = pack ? 0.9 : 0;
  let done = 0;
  await Promise.all(names.map(async (name) => {
    const url = new URL(`./models/${name}.glb`, import.meta.url).href;
    const gltf = pack ? await loader.parseAsync(Uint8Array.from(atob(pack[name]), (c) => c.charCodeAt(0)).buffer, url.slice(0, url.lastIndexOf('/') + 1)) : await loader.loadAsync(url);
    gltf.scene.traverse((o) => { if (o.isMesh) { o.castShadow = o.receiveShadow = true; o.material.metalness = 0; o.material.roughness = 0.85; } });
    kit.set(name, gltf);
    onStep(from + (1 - from) * (++done / names.length));
  }));
  return kit;
}
export const neededModels = (city) => [...new Set([
  ...city.buildings.map((b) => b.model).filter(Boolean),
  'roads/road-straight', 'roads/road-crossroad', 'roads/road-bridge', 'roads/construction-cone', 'roads/construction-barrier', 'roads/light-curved',
  'suburban/tree-large', 'suburban/tree-small', 'commercial/detail-parasol-a', 'commercial/detail-parasol-b', 'commercial/building-n', 'commercial/building-skyscraper-d',
  'industrial/building-l', 'industrial/chimney-large', 'pirate/palm-bend', 'pirate/palm-detailed-bend', 'pirate/palm-detailed-straight', 'pirate/rocks-a', 'pirate/rocks-sand-b', 'pirate/chest',
  'pirate/structure-platform-dock', 'pirate/flag-high', 'watercraft/ship-cargo-a', 'watercraft/ship-ocean-liner-small', 'watercraft/boat-sail-a', 'watercraft/boat-sail-b', 'watercraft/boat-tug-a', 'watercraft/boat-house-a',
  'watercraft/buoy-flag', 'watercraft/cargo-container-a', 'watercraft/cargo-container-b', 'watercraft/cargo-container-c', 'watercraft/cargo-pile-a',
])];

export function makeCity(THREE, scene, city, kit) {
  const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0), pos = new THREE.Vector3(), scl = new THREE.Vector3();
  const batches = new Map();
  const put = (model, x, y, z, turn = 0, s = 1, tag = null, sy = s) => { if (!batches.has(model)) batches.set(model, []); batches.get(model).push({ x, y, z, turn, s, sy, tag }); };

  // Streets.
  for (let r = 0; r <= ROWS; r++) for (let c = 0; c <= COLS; c++) {
    const x = X0 + ROAD / 2 + c * BW, z = Z0 + ROAD / 2 + r * BH;
    put('roads/road-crossroad', x, BASE + 0.03, z, 0, ROAD);
    if (c < COLS) for (let i = 0; i < 3; i++) put('roads/road-straight', x + ROAD / 2 + LOT * (i + 0.5), BASE + 0.03, z, 0, [LOT, ROAD]);
    if (r < ROWS) for (let i = 0; i < 2; i++) put('roads/road-straight', x, BASE + 0.03, z + ROAD / 2 + LOT * (i + 0.5), Math.PI / 2, [LOT, ROAD]);
    if ((r + c) % 2 === 0) put('roads/light-curved', x + 2.05, BASE, z + 2.05, Math.PI * 1.25, 3.4);
  }
  const paving = new THREE.InstancedMesh(new THREE.BoxGeometry(LOT * 3, 0.2, LOT * 2), new THREE.MeshStandardMaterial({ roughness: 1 }), COLS * ROWS);
  const lawns = new Set(city.lawns.map((b) => `${b.c}:${b.r}`)), lawn = new THREE.Color(0x86b86f), stoneway = new THREE.Color(0xded8ca);
  for (let r = 0; r < ROWS; r++) for (let c = 0; c < COLS; c++) { const p = cellCentre(c, r); paving.setMatrixAt(r * COLS + c, m4.makeTranslation(p.x, BASE, p.z)); paving.setColorAt(r * COLS + c, lawns.has(`${c}:${r}`) ? lawn : stoneway); }
  paving.receiveShadow = true;
  scene.add(paving);

  // Buildings, and the lots where the work fell or stopped.
  const frame = [];
  for (const b of city.buildings) {
    if (b.model) put(b.model, b.x, BASE + 0.1, b.z, b.turn, b.scale, b, b.scale * b.stretch);
    else {
      frame.push(b);
      put('roads/construction-barrier', b.x - 1.4, BASE + 0.1, b.z + (b.turn ? -1.6 : 1.6), 0, 5);
      put('roads/construction-barrier', b.x + 1.4, BASE + 0.1, b.z + (b.turn ? -1.6 : 1.6), 0, 5);
      put('roads/construction-cone', b.x + 0.1, BASE + 0.1, b.z + (b.turn ? -1.7 : 1.7), 0, 5);
    }
  }
  city.parks.forEach((p, i) => {
    const h = hash(`${p.x}:${p.z}`);
    put(h % 3 ? 'suburban/tree-large' : 'suburban/tree-small', p.x - 1 + (h % 7) * 0.2, BASE + 0.1, p.z - 0.6, h, 3.4 + (h % 5) * 0.3);
    if (i % 2) put('suburban/tree-small', p.x + 1.1, BASE + 0.1, p.z + 0.8, h * 2, 3);
  });

  // Promenade, beach and hills.
  for (let x = -98; x < 72; x += 6.5) { const h = hash(x); put(['pirate/palm-bend', 'pirate/palm-detailed-bend', 'pirate/palm-detailed-straight'][h % 3], x + (h % 9) * 0.2, ground(x, 35) - 0.05, 34.6 + (h % 5) * 0.3, h, 0.74 + (h % 6) * 0.05); }
  for (let i = 0; i < 26; i++) { const h = hash(`shade${i}`), x = -70 + (h % 1300) / 10, z = shoreZ(x) - 5.5 - ((h >> 9) % 40) / 10; put(i % 2 ? 'commercial/detail-parasol-a' : 'commercial/detail-parasol-b', x, ground(x, z), z, h, 4); }
  for (let i = 0; i < 520; i++) {
    const h = hash(`hill${i}`), x = -118 + (h % 2240) / 10, z = -58 - ((h >> 11) % 700) / 10, y = ground(x, z);
    if (y > 1.4 && y < 24) put(h % 3 ? 'suburban/tree-large' : 'suburban/tree-small', x, y - 0.15, z, h, 4 + (h % 7) * 0.5);
  }
  for (let i = 0; i < 26; i++) { const a = i * 2.4, d = 7 + (hash(`isle${i}`) % 90) / 10, x = ISLAND.x + Math.cos(a) * d, z = ISLAND.z + Math.sin(a) * d; if (ground(x, z) > 0.6) put(['pirate/palm-bend', 'pirate/palm-detailed-straight'][i % 2], x, ground(x, z) - 0.05, z, a, 0.8 + (i % 4) * 0.08); }
  for (const [x, z, s] of [[-97, 64, 1.1], [-90, 79, 1.3], [-76, 80, 1], [92, 126, 1], [64, 128, 0.8], [-70, 62, 0.7]]) put('pirate/rocks-a', x, ground(x, z) - 0.9, z, x, s);

  // The promenade: the black and white wave every carioca knows, drawn once and repeated.
  const art = document.createElement('canvas'); art.width = 256; art.height = 128;
  const pen = art.getContext('2d'); pen.fillStyle = '#f4efe4'; pen.fillRect(0, 0, 256, 128); pen.fillStyle = '#20303c';
  for (let y = -64; y < 192; y += 64) { pen.beginPath(); for (let x = 0; x <= 256; x += 4) pen.lineTo(x, y + 20 * Math.sin((x / 256) * Math.PI * 2)); for (let x = 256; x >= 0; x -= 4) pen.lineTo(x, y + 30 + 20 * Math.sin((x / 256) * Math.PI * 2)); pen.fill(); }
  const wave = new THREE.CanvasTexture(art); wave.wrapS = wave.wrapT = THREE.RepeatWrapping; wave.repeat.set(44, 1); wave.colorSpace = THREE.SRGBColorSpace; wave.anisotropy = 8;
  const walkway = new THREE.Mesh(new THREE.PlaneGeometry(176, 3.6), new THREE.MeshStandardMaterial({ map: wave, roughness: 0.9 }));
  walkway.rotation.x = -Math.PI / 2; walkway.position.set(-3, BASE + 0.05, 31.6); walkway.receiveShadow = true; scene.add(walkway);

  // Bridge to the creators' island: one arch per three metres.
  for (let z = BRIDGE.from + 1.8; z < BRIDGE.to; z += 3.6) put('roads/road-straight', BRIDGE.x, BRIDGE.y - 0.02, z, Math.PI / 2, [3.6, 3.8]);
  const pierMat = new THREE.MeshStandardMaterial({ color: 0xe4dccb, roughness: 0.9 });
  const slab = new THREE.Mesh(new THREE.BoxGeometry(3.9, 0.45, BRIDGE.to - BRIDGE.from - 4), pierMat);
  slab.position.set(BRIDGE.x, BRIDGE.y - 0.28, (BRIDGE.from + BRIDGE.to) / 2); slab.castShadow = true;
  scene.add(slab);
  for (let z = 54; z < 90; z += 7) { const pier = new THREE.Mesh(new THREE.CylinderGeometry(0.45, 0.6, 9, 10), pierMat); pier.position.set(BRIDGE.x, -2.6, z); scene.add(pier); }

  // Data port: one container for every ten runs, so the quay fills as the history does.
  const quay = new THREE.Mesh(new THREE.BoxGeometry(20, 3.4, 64), new THREE.MeshStandardMaterial({ color: 0xbdb7aa, roughness: 1 }));
  quay.position.set(107, 0.02, -8); quay.receiveShadow = true; scene.add(quay);
  const boxes = Math.min(60, Math.ceil(city.shown / 6));
  for (let i = 0; i < boxes; i++) { const c = i % 20; put(`watercraft/cargo-container-${'abc'[hash(i) % 3]}`, 107 + (c % 4) * 2.1, 1.72 + Math.floor(i / 20) * 1.45, -34 + Math.floor(c / 4) * 4.4, 0, 1.35); }
  put('watercraft/ship-cargo-a', 123, 0.1, -18, 0, 1.7); put('watercraft/boat-tug-a', 122, 0.1, 9, 0.5, 1.1);
  put('watercraft/ship-ocean-liner-small', 168, 0.1, 40, 0.5, 1.5);
  const steel = new THREE.MeshStandardMaterial({ color: 0xf2a541, roughness: 0.6 });
  const beam = (w, h, d, x, y, z, mat = steel, parent = scene) => { const b = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat); b.position.set(x, y, z); b.castShadow = true; parent.add(b); return b; };
  for (const z of [-26, -4]) { beam(0.7, 12, 0.7, 104, 7.7, z - 2.6); beam(0.7, 12, 0.7, 104, 7.7, z + 2.6); beam(0.7, 12, 0.7, 114.5, 7.7, z - 2.6); beam(0.7, 12, 0.7, 114.5, 7.7, z + 2.6); beam(27, 0.9, 1.2, 114, 13.6, z); beam(1.4, 1, 1.6, 121, 12.8, z); beam(0.12, 5, 0.12, 121, 10, z); }

  // Landmarks.
  const spin = [], P = PLACES;
  const glow = (hex, opacity = 0.9) => new THREE.MeshBasicMaterial({ color: hex, transparent: opacity < 1, opacity, side: THREE.DoubleSide, toneMapped: false });
  put('industrial/building-l', P.boards.x - 2, BASE + 0.1, P.boards.z - 1, 0, 3.1); put('industrial/chimney-large', P.boards.x + 4.3, BASE + 0.1, P.boards.z - 2.2, 0, 2.6);
  const paints = [0x173a4c, 0xf7f3ea, 0xe8823a, 0x20303c, 0xf0a35a, 0x5cc6cf];
  paints.forEach((paint, i) => { const board = makeBoard(THREE, paint, i % 2 ? 0xe8823a : 0x5cc6cf); board.rotation.set(-Math.PI / 2 + 0.12, 0, 0); board.scale.setScalar(1.9); board.position.set(P.boards.x - 5 + i * 2, BASE + 2.4, P.boards.z + 3.4); scene.add(board); });
  put('commercial/building-n', P.university.x, BASE + 0.1, P.university.z, 0, 3.2);
  const spine = new THREE.Group(); spine.position.set(P.university.x, 14, P.university.z);
  city.specs.forEach((s, i) => { const book = new THREE.Mesh(new THREE.BoxGeometry(3.4, 0.62, 2.3), s.lessons.length || s.runs ? new THREE.MeshStandardMaterial({ color: i % 2 ? 0x5cc6cf : 0xf6c667, emissive: i % 2 ? 0x1b7f8a : 0x9a6a10, roughness: 0.5 }) : new THREE.MeshStandardMaterial({ color: 0x9fb4bd, transparent: true, opacity: 0.45 })); book.position.y = i * 0.86; book.rotation.y = i * 0.35; book.castShadow = true; spine.add(book); });
  scene.add(spine); spin.push([spine, 0.25]);
  put('commercial/building-skyscraper-d', P.operations.x, BASE + 0.1, P.operations.z, 0, 3.1);
  const ring = new THREE.Mesh(new THREE.TorusGeometry(3.4, 0.16, 8, 48, 5), glow(0x5cc6cf)); ring.position.set(P.operations.x, 20.5, P.operations.z); ring.rotation.x = Math.PI / 2; scene.add(ring); spin.push([ring, 0.9, 'z']);
  for (let i = 0; i < 6; i++) { const x = P.market.x - 4.6 + (i % 3) * 4.4, z = P.market.z + (i < 3 ? -2.3 : 2.3); put(i % 2 ? 'commercial/detail-parasol-a' : 'commercial/detail-parasol-b', x, BASE + 0.1, z, i, 7); put(i % 2 ? 'watercraft/cargo-pile-a' : 'pirate/chest', x + 1.2, BASE + 0.1, z, i, i % 2 ? 0.6 : 0.8); }
  const stone = new THREE.MeshStandardMaterial({ color: 0xe9e2d2, roughness: 0.8 });
  const oy = ground(P.oracle.x, P.oracle.z), arch = new THREE.Group(); arch.position.set(P.oracle.x, oy, P.oracle.z); arch.rotation.y = 0.45;
  beam(13, 0.5, 8, 0, 0.1, 0, stone, arch); beam(11, 0.5, 6, 0, 0.6, 0, stone, arch); beam(1.7, 10, 1.9, -3.6, 5.6, 0, stone, arch); beam(1.7, 10, 1.9, 3.6, 5.6, 0, stone, arch); beam(10.6, 1.5, 2.5, 0, 11.2, 0, stone, arch); beam(8.8, 0.7, 2.1, 0, 12.3, 0, stone, arch);
  const gate = new THREE.Mesh(new THREE.PlaneGeometry(5.5, 9.7), new THREE.ShaderMaterial({ side: THREE.DoubleSide, transparent: true, depthWrite: false, uniforms: { time: { value: 0 } }, vertexShader: 'varying vec2 u;void main(){u=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}', fragmentShader: 'uniform float time;varying vec2 u;void main(){vec2 p=(u-.5)*vec2(1.,1.8);float r=length(p);float s=.5+.5*sin(r*26.-time*2.6+sin(atan(p.y,p.x)*3.+time)*1.4);vec3 c=mix(vec3(.06,.55,.62),vec3(.75,1.,.95),s*.6+.5*exp(-r*5.));gl_FragColor=vec4(c,.62+.3*exp(-r*4.));}' }));
  gate.position.y = 5.7; arch.add(gate); scene.add(arch);
  const iy = ground(P.creators.x, P.creators.z);
  const hall = new THREE.Mesh(new THREE.CylinderGeometry(6.6, 7.2, 2.2, 32), stone); hall.position.set(P.creators.x, iy + 1.1, P.creators.z); hall.castShadow = hall.receiveShadow = true;
  const dome = new THREE.Mesh(new THREE.SphereGeometry(5.4, 32, 12, 0, 7, 0, 1.2), new THREE.MeshStandardMaterial({ color: 0x4f9f9f, roughness: 0.35 })); dome.position.set(P.creators.x, iy + 0.4, P.creators.z); dome.castShadow = true;
  const halo = new THREE.Mesh(new THREE.TorusGeometry(5.7, 0.14, 8, 64), glow(0xf6c667)); halo.rotation.x = Math.PI / 2; halo.position.set(P.creators.x, iy + 2.4, P.creators.z);
  scene.add(hall, dome, halo);
  put('watercraft/boat-house-a', ISLAND.x - 21, 0.2, ISLAND.z + 4, Math.PI / 2, 1.1); put('pirate/flag-high', ISLAND.x + 9, ground(ISLAND.x + 9, ISLAND.z + 5), ISLAND.z + 5, 0, 1.6);

  // Batches → instanced meshes. Each district paints its walls in its own colour.
  const walls = [0xffd2a6, 0xf6b79b, 0xbfe3dd, 0xffe7b0, 0xe9c4c9, 0xc4d8ee, 0xd9e6b8, 0xf7f1e4, 0xe7b98f, 0xb9d4cf].map((c) => new THREE.Color(c));
  const order = new Map(city.districts.map((d, i) => [d.project.name, i])), tint = (name) => walls[(order.get(name) ?? hash(name)) % walls.length];
  const pickable = [], grown = [];
  const compose = (it, k = 1) => { const sx = Array.isArray(it.s) ? it.s[0] : it.s, sz = Array.isArray(it.s) ? it.s[1] : it.s; return m4.compose(pos.set(it.x, it.y, it.z), q.setFromAxisAngle(up, it.turn), scl.set(sx, (Array.isArray(it.sy) ? 1 : it.sy) * k, sz)); };
  const local = new THREE.Matrix4();
  for (const [model, items] of batches) {
    const root = kit.get(model).scene; root.updateMatrixWorld(true);
    root.traverse((part) => {
      if (!part.isMesh) return;
      const mesh = new THREE.InstancedMesh(part.geometry, part.material, items.length);
      items.forEach((it, i) => mesh.setMatrixAt(i, compose(it).multiply(part.matrixWorld)));
      mesh.castShadow = !model.startsWith('roads/road'); mesh.receiveShadow = true;
      scene.add(mesh);
      if (items.some((it) => it.tag)) { items.forEach((it, i) => mesh.setColorAt(i, it.tag ? tint(it.tag.run.project) : walls[7])); pickable.push(mesh); mesh.userData.items = items; grown.push([mesh, items, part.matrixWorld.clone()]); }
    });
  }

  // Scaffolds: teal frame for an abandoned run, coral crane for one that fell.
  const pole = new THREE.BoxGeometry(1, 1, 1), scaffold = [], coral = new THREE.Color(0xe8694c), grey = new THREE.Color(0x9fb0b6);
  for (const b of frame) {
    const h = 3 + (b.h % 3), color = b.run.state === 'failed' ? coral : grey, y = BASE + 0.1;
    for (const [dx, dz] of [[-1.2, -1], [1.2, -1], [-1.2, 1], [1.2, 1]]) scaffold.push([b, b.x + dx, y + h / 2, b.z + dz, 0.13, h, 0.13, color]);
    for (let l = 1; l <= h; l += 1.4) { scaffold.push([b, b.x, y + l, b.z - 1, 2.4, 0.1, 0.1, color], [b, b.x, y + l, b.z + 1, 2.4, 0.1, 0.1, color], [b, b.x - 1.2, y + l, b.z, 0.1, 0.1, 2, color], [b, b.x + 1.2, y + l, b.z, 0.1, 0.1, 2, color]); }
    if (b.h % 4 === 0 && b.run.state === 'failed') scaffold.push([b, b.x, y + 5, b.z, 0.34, 10, 0.34, steel.color], [b, b.x + 1.8, y + 9.6, b.z, 7, 0.3, 0.34, steel.color], [b, b.x + 4.6, y + 7.6, b.z, 0.06, 4, 0.06, steel.color]);
  }
  const frames = new THREE.InstancedMesh(pole, new THREE.MeshStandardMaterial({ roughness: 0.7 }), Math.max(1, scaffold.length));
  const layFrame = (k) => scaffold.forEach(([b, x, y, z, w, h, d, color], i) => { const g = k ? k(b) : 1; frames.setMatrixAt(i, m4.compose(pos.set(x, BASE + (y - BASE) * g, z), q.identity(), scl.set(w, h * g + 1e-4, d))); if (!k) frames.setColorAt(i, color); });
  layFrame(); frames.castShadow = true; scene.add(frames);
  frames.userData.items = scaffold.map(([b]) => ({ tag: b })); pickable.push(frames);

  // A gold beacon marks the deliveries an oracle verified: evidence can be seen from the sea.
  const proven = city.buildings.filter((b) => b.run.state === 'verified');
  const lamps = new THREE.InstancedMesh(new THREE.OctahedronGeometry(0.34), glow(0xffc94f), Math.max(1, proven.length));
  const roof = new THREE.Box3();
  for (const b of proven) { roof.setFromObject(kit.get(b.model).scene); b.top = BASE + 0.8 + roof.max.y * b.scale * b.stretch; }
  const layLamps = (t, k) => proven.forEach((b, i) => { const g = k ? k(b) : 1; lamps.setMatrixAt(i, m4.compose(pos.set(b.x, b.top * g + Math.sin(t * 1.6 + b.h) * 0.12, b.z), q.setFromAxisAngle(up, t + b.h), scl.setScalar(g + 1e-4))); });
  layLamps(0); scene.add(lamps);

  const solid = new Map();
  for (const b of city.buildings) solid.set(`${Math.round(b.x)}:${Math.round(b.z)}`, b);
  return {
    pickable, districts: city.districts,
    at(hit) { const it = hit.object.userData.items?.[hit.instanceId]; return it?.tag || null; },
    near(x, z, reach = 3.2) { let best = null, d = reach; for (const b of city.buildings) { const e = Math.hypot(b.x - x, b.z - z); if (e < d) { d = e; best = b; } } return best; },
    blocked(x, z) {
      for (const b of city.buildings) if (Math.abs(b.x - x) < 1.65 && Math.abs(b.z - z) < 1.45) return true;
      for (const [k, r] of [['university', 3.7], ['operations', 2.6], ['boards', 3.4], ['creators', 7.4]]) if (Math.hypot(P[k].x - x, P[k].z - z) < r) return true;
      return false;
    },
    // k(building) → 0..1, how much of it exists at the moment being replayed.
    grow(k) {
      for (const [mesh, items, offset] of grown) { items.forEach((it, i) => mesh.setMatrixAt(i, compose(it, Math.max(1e-4, k && it.tag ? k(it.tag) : 1)).multiply(offset))); mesh.instanceMatrix.needsUpdate = true; }
      layFrame(k || (() => 1)); frames.instanceMatrix.needsUpdate = true; this.k = k;
    },
    tick(t) { for (const [o, v, axis = 'y'] of spin) o.rotation[axis] = t * v; gate.material.uniforms.time.value = t; layLamps(t, this.k); lamps.instanceMatrix.needsUpdate = true; },
  };
}

export function makeBoard(THREE, paint, stripe) {
  const shape = new THREE.Shape();
  shape.moveTo(0, 1.15); shape.bezierCurveTo(0.3, 0.75, 0.33, 0.1, 0.3, -0.4); shape.bezierCurveTo(0.27, -0.8, 0.17, -1.02, 0.12, -1.06);
  shape.lineTo(0, -0.97); shape.lineTo(-0.12, -1.06); shape.bezierCurveTo(-0.17, -1.02, -0.27, -0.8, -0.3, -0.4); shape.bezierCurveTo(-0.33, 0.1, -0.3, 0.75, 0, 1.15);
  const geo = new THREE.ExtrudeGeometry(shape, { depth: 0.05, bevelEnabled: true, bevelSize: 0.03, bevelThickness: 0.03, bevelSegments: 2, curveSegments: 14 });
  geo.rotateX(Math.PI / 2); // lies flat, nose toward +z
  const g = new THREE.Group(), body = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: paint, roughness: 0.3 }));
  body.castShadow = true;
  const line = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.012, 1.9), new THREE.MeshStandardMaterial({ color: stripe, roughness: 0.4 })); line.position.set(0, 0.04, 0);
  g.add(body, line); g.userData.body = body;
  return g;
}
