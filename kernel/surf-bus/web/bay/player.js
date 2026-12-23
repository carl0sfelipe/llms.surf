// Feet on land, board on water. One person, two ways to move, no mode switch.
import { clone } from '../vendor/utils/SkeletonUtils.js';
import { deck, ground, onBridge } from './land.js';
import { waveAt, crestZ, SPEED } from './waves.js';
import { makeBoard } from './city.js';

export function makePerson(THREE, gltf, size = 1.55) {
  const root = new THREE.Group(), body = clone(gltf.scene), mixer = new THREE.AnimationMixer(body), clips = {};
  body.scale.setScalar(size); root.add(body);
  for (const a of gltf.animations) clips[a.name] = mixer.clipAction(a);
  let now = null;
  const play = (name) => { if (now === name || !clips[name]) return; clips[name].reset().fadeIn(0.16).play(); if (now) clips[now].fadeOut(0.16); now = name; };
  play('idle');
  return { root, body, mixer, play };
}

export function makePlayer(THREE, scene, gltf, city, at) {
  const me = makePerson(THREE, gltf), board = makeBoard(THREE, 0xf7f3ea, 0xe8823a);
  board.visible = false; me.root.add(board); scene.add(me.root);
  const s = { x: at.x, z: at.z, vx: 0, vz: 0, face: 0, surfing: false, riding: false, score: 0, best: 0, speed: 0, goal: null, y: 0 };
  const wet = (x, z) => ground(x, z) < -0.35 && !onBridge(x, z);
  return {
    s, root: me.root,
    paint(hex) { board.userData.body.material.color.set(hex); },
    // ax, az: wanted direction in world space, length 0..1.
    tick(dt, t, ax, az, fast) {
      if (s.goal && !ax && !az) {
        const dx = s.goal.x - s.x, dz = s.goal.z - s.z, d = Math.hypot(dx, dz);
        if (d < 0.5) s.goal = null; else { ax = dx / d; az = dz / d; }
      } else if (ax || az) s.goal = null;
      const push = Math.min(1, Math.hypot(ax, az));
      if (!s.surfing) {
        const v = fast ? 13 : 8, k = 1 - Math.exp(-dt * 12);
        s.vx += (ax * v - s.vx) * k; s.vz += (az * v - s.vz) * k;
        const nx = s.x + s.vx * dt, nz = s.z + s.vz * dt, stuck = city.blocked(s.x, s.z);
        if (stuck || !city.blocked(nx, s.z)) s.x = nx; else { s.vx = 0; if (s.goal) s.z += Math.sign(s.goal.z - s.z || 1) * 5 * dt; }
        if (stuck || !city.blocked(s.x, nz)) s.z = nz; else { s.vz = 0; if (s.goal) s.x += Math.sign(s.goal.x - s.x || 1) * 5 * dt; }
        s.y = deck(s.x, s.z);
        me.play(push > 0.1 ? (fast ? 'sprint' : 'walk') : 'idle');
        if (wet(s.x, s.z)) { s.surfing = true; board.visible = true; s.score = 0; }
      } else {
        const w = waveAt(s.x, s.z, t), calm = Math.min(1, Math.max(0, -ground(s.x, s.z) / 1.6));
        const slope = (waveAt(s.x, s.z - 0.8, t).y - waveAt(s.x, s.z + 0.8, t).y) * calm;
        s.riding = w.swell * calm > 0.75;
        const v = s.riding ? 11 : 6.5, k = 1 - Math.exp(-dt * 2.6);
        s.vx += (ax * v - s.vx) * k; s.vz += (az * v - s.vz) * k;
        if (s.riding) {
          // The wave carries the board to shore and holds it on the face. Paddling out lets go.
          const hold = -SPEED + (crestZ(w.crest, t) - 1.1 - s.z) * 1.4;
          s.vz += (hold - s.vz) * (1 - Math.exp(-dt * 6)) * (az > 0.5 ? 0.1 : 1);
          s.score += dt * (10 + Math.abs(s.vx) * 6) * w.swell;
        } else if (s.score) { s.best = Math.max(s.best, s.score); if (w.swell < 0.2) s.score = 0; }
        s.x += s.vx * dt; s.z += s.vz * dt;
        s.x = Math.max(-190, Math.min(190, s.x)); s.z = Math.min(176, Math.max(-120, s.z));
        s.y += (w.y * calm + 0.1 - s.y) * (1 - Math.exp(-dt * 14));
        me.body.rotation.y = Math.PI / 2.6; me.body.position.y = 0.08;
        me.root.rotation.x += (Math.max(-0.5, Math.min(0.5, slope * 0.35)) - me.root.rotation.x) * 0.15;
        me.play(s.riding ? 'holding-both' : push > 0.1 ? 'crouch' : 'sit');
        if (!wet(s.x, s.z)) { s.surfing = s.riding = false; s.best = Math.max(s.best, s.score); board.visible = false; me.body.rotation.y = 0; me.body.position.y = 0; me.root.rotation.x = 0; }
      }
      s.speed = Math.hypot(s.vx, s.vz);
      if (s.speed > 0.5) { const want = Math.atan2(s.vx, s.vz); s.face += Math.atan2(Math.sin(want - s.face), Math.cos(want - s.face)) * (1 - Math.exp(-dt * (s.surfing ? 5 : 12))); }
      me.root.position.set(s.x, s.y, s.z); me.root.rotation.y = s.face;
      me.mixer.update(dt);
    },
  };
}
