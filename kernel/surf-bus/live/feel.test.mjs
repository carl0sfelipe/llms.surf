// Tests for feel.js — run with: node --test feel.test.mjs
// Uses the local vendor Three.js build, no network, no DOM.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as THREE from '../web/vendor/three.module.js';
import { makeFeel } from '../web/feel.js';

const BASE = { x: 20, y: 18, z: 30 };
const POS = { x: 6, y: 0.5, z: 10 };

function freshWorld() {
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(55, 1, 0.1, 600);
  const feel = makeFeel(THREE, scene);
  return { scene, camera, feel };
}

// Emulates the world loop: reset the camera base transform BEFORE tick.
function resetCamera(camera) {
  camera.position.set(BASE.x, BASE.y, BASE.z);
  camera.rotation.set(0, 0, 0);
}

function visibleParticles(scene) {
  return scene.children.filter((o) => o.isMesh && o.visible);
}

function allMeshes(scene) {
  return scene.children.filter((o) => o.isMesh);
}

function flashLight(scene) {
  return scene.children.find((o) => o.isPointLight);
}

test('makeFeel returns the full API and starts at rest', () => {
  const { scene, camera, feel } = freshWorld();
  assert.equal(typeof feel.feedback, 'function');
  assert.equal(typeof feel.tick, 'function');
  assert.equal(feel.timeScale, 1);
  assert.equal(feel.trauma, 0);
  assert.equal(feel.strength, 0);
  assert.equal(feel.reduceFlash, false);
  assert.equal(feel.reduceCamera, false);
  // rest tick leaves everything alone, including the camera
  resetCamera(camera);
  feel.tick(0.016, camera);
  assert.equal(feel.trauma, 0);
  assert.equal(feel.timeScale, 1);
  assert.deepEqual([camera.position.x, camera.position.y, camera.position.z], [BASE.x, BASE.y, BASE.z]);
  // the pool must be pre-created: meshes exist in the scene but are parked
  assert.ok(allMeshes(scene).length >= 28, 'splash pool pre-allocated with at least a large tier worth of particles');
  assert.equal(visibleParticles(scene).length, 0);
});

test('tiers: small 0.15/4/no freeze, medium 0.4/10/0.05s, large 0.8/28/0.12s', () => {
  // small
  let w = freshWorld();
  w.feel.feedback('small', POS);
  assert.equal(w.feel.trauma, 0.15);
  assert.equal(visibleParticles(w.scene).length, 4);
  w.feel.tick(0.016, w.camera);
  assert.equal(w.feel.timeScale, 1, 'small never freezes');

  // medium
  w = freshWorld();
  w.feel.feedback('medium', POS);
  assert.equal(w.feel.trauma, 0.4);
  assert.equal(visibleParticles(w.scene).length, 10);
  assert.equal(w.feel.timeScale, 0, 'medium freezes immediately');
  w.feel.tick(0.02, w.camera);
  assert.equal(w.feel.timeScale, 0, 'still inside the 0.05s freeze');
  w.feel.tick(0.05, w.camera); // total 0.07s > 0.05s
  assert.ok(w.feel.timeScale > 0, 'recovered after the freeze');

  // large
  w = freshWorld();
  w.feel.feedback('large', POS);
  assert.equal(w.feel.trauma, 0.8);
  assert.equal(visibleParticles(w.scene).length, 28);
  assert.equal(w.feel.timeScale, 0);
  w.feel.tick(0.05, w.camera);
  assert.equal(w.feel.timeScale, 0, 'still inside the 0.12s freeze');
  w.feel.tick(0.08, w.camera);
  assert.ok(w.feel.timeScale > 0, 'recovered after the 0.12s freeze');
});

test('splash particles squash/stretch eased mid-flight and settle to rest scale', () => {
  const { scene, feel } = freshWorld();
  feel.feedback('large', POS);
  feel.tick(0.016);
  const flying = visibleParticles(scene);
  assert.ok(flying.length > 0);
  assert.ok(flying.some((p) => p.scale.y > 1 && p.scale.x < 1), 'stretched along the flight right after impact');
  // settle: 1.2s of real time is longer than any droplet life
  for (let i = 0; i < 60; i++) feel.tick(0.02);
  assert.equal(visibleParticles(scene).length, 0);
  for (const m of allMeshes(scene)) {
    assert.equal(m.scale.x, 1);
    assert.equal(m.scale.y, 1);
    assert.equal(m.scale.z, 1);
  }
});

test('double trigger 30ms apart accumulates trauma and clamps at 1', () => {
  // two mediums: 0.4 + 0.4 minus 30ms of decay
  let w = freshWorld();
  w.feel.feedback('medium', POS);
  w.feel.tick(0.03);
  w.feel.feedback('medium', POS);
  assert.ok(Math.abs(w.feel.trauma - 0.77) < 1e-6, `expected ~0.77, got ${w.feel.trauma}`);
  assert.equal(visibleParticles(w.scene).length, 20, 'both splashes alive 30ms apart');

  // two larges clamp at 1
  w = freshWorld();
  w.feel.feedback('large', POS);
  w.feel.tick(0.03);
  w.feel.feedback('large', POS);
  assert.equal(w.feel.trauma, 1, 'trauma clamped to 1');
});

test('flash is throttled to max 3 per second', () => {
  const { scene, feel } = freshWorld();
  const light = flashLight(scene);
  assert.ok(light, 'flash light lives in the scene');

  feel.feedback('medium', POS);
  assert.equal(light.intensity, 2.5, 'first flash fires at peak');
  feel.tick(0.03);
  const decayed = light.intensity;
  assert.ok(decayed > 0 && decayed < 2.5, 'flash decays on real time');

  feel.feedback('medium', POS); // 30ms later: inside the 1/3s window
  assert.equal(light.intensity, decayed, 'second flash suppressed by the throttle');

  feel.tick(0.4); // clear of the 1/3s window
  feel.feedback('medium', POS);
  assert.equal(light.intensity, 2.5, 'flash allowed again after the window');
});

test('trauma, timeScale and splash scale return to rest even during a freeze', () => {
  const { scene, camera, feel } = freshWorld();
  const light = flashLight(scene);

  feel.feedback('large', POS);
  feel.tick(0.03, camera); // 30ms apart
  feel.feedback('large', POS);
  assert.equal(feel.trauma, 1);
  assert.equal(feel.timeScale, 0, 'world frozen by the hit stop');

  // while frozen: trauma must still decay, because recovery runs on real time
  for (let i = 0; i < 5; i++) { resetCamera(camera); feel.tick(0.02, camera); } // 0.10s < 0.12s
  assert.equal(feel.timeScale, 0, 'freeze still active');
  assert.ok(feel.trauma > 0.5 && feel.trauma < 1, `trauma decaying during freeze, got ${feel.trauma}`);
  assert.ok(Math.abs(feel.trauma - 0.9) < 1e-9, `decay rate is one unit per real second, got ${feel.trauma}`);

  // keep ticking real time until everything settles
  for (let i = 0; i < 120; i++) { resetCamera(camera); feel.tick(0.02, camera); } // +2.4s
  assert.equal(feel.trauma, 0);
  assert.equal(feel.timeScale, 1, 'timeScale back at rest');
  assert.equal(feel.strength, 0);
  assert.equal(light.intensity, 0);
  assert.equal(visibleParticles(scene).length, 0, 'all splash droplets recycled');
  for (const m of allMeshes(scene)) {
    assert.equal(m.scale.x, 1);
    assert.equal(m.scale.y, 1);
    assert.equal(m.scale.z, 1);
  }
  // at rest the tick touches nothing: camera still equals its base transform
  resetCamera(camera);
  feel.tick(0.016, camera);
  assert.equal(camera.position.distanceTo(new THREE.Vector3(BASE.x, BASE.y, BASE.z)), 0);
});

test('camera trauma shake is squared and gentle; reduceCamera disables it', () => {
  const { camera, feel } = freshWorld();
  const base = () => new THREE.Vector3(BASE.x, BASE.y, BASE.z);

  // small trauma -> barely perceptible
  feel.feedback('small', POS);
  resetCamera(camera);
  feel.tick(0.016, camera);
  const smallShake = camera.position.distanceTo(base());
  assert.ok(smallShake > 0 && smallShake < 0.02, `small shake tiny, got ${smallShake}`);

  // large trauma -> clearly shaken but gentle (amplitude is trauma squared)
  const { camera: cam2, feel: feel2 } = freshWorld();
  feel2.feedback('large', POS);
  resetCamera(cam2);
  feel2.tick(0.016, cam2);
  const bigShake = cam2.position.distanceTo(base());
  assert.ok(bigShake > smallShake, 'large trauma shakes more');
  assert.ok(bigShake < 0.35, `shake stays gentle, got ${bigShake}`);

  // reduceCamera cuts the shake entirely
  feel2.reduceCamera = true;
  assert.equal(feel2.reduceCamera, true);
  resetCamera(cam2);
  feel2.tick(0.016, cam2);
  assert.equal(cam2.position.distanceTo(base()), 0, 'no camera movement with reduceCamera');
});

test('reduceFlash drops the flash but keeps the rest of the feedback', () => {
  const { scene, feel } = freshWorld();
  feel.reduceFlash = true;
  feel.feedback('large', POS);
  assert.equal(flashLight(scene).intensity, 0, 'no flash pulse');
  assert.equal(feel.trauma, 0.8, 'trauma still applied');
  assert.equal(visibleParticles(scene).length, 28, 'splash still applied');
});

test('robustness: unknown tier falls back to small, missing camera and pos are fine', () => {
  const { scene, feel } = freshWorld();
  feel.feedback('bogus'); // no pos either
  assert.equal(feel.trauma, 0.15);
  assert.equal(visibleParticles(scene).length, 4);
  feel.tick(0.016); // no camera
});

test('feel.js is self contained: no DOM access, nothing brought in from outside', () => {
  const src = readFileSync(new URL('../web/feel.js', import.meta.url), 'utf8');
  assert.doesNotMatch(src, /\b(?:document|window|navigator|localStorage|performance)\b/);
  assert.doesNotMatch(src, /^\s*import\b/m);
  assert.doesNotMatch(src, /\brequire\s*\(/);
  assert.match(src, /export function makeFeel/);
});
