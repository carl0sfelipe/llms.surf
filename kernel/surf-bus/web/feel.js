// Tier design adapted from gamedev-skills/awesome-gamedev-agent-skills (Apache-2.0, see NOTICE).
// llms.surf feel v1: impact feedback juice for the world.
// Pooled splash particles with eased squash/stretch, a squared camera trauma
// shake and a throttled flash light. This module is deliberately self
// contained: no DOM access and nothing brought in from outside — THREE and
// the scene are injected by the caller.
//
// Call shape (matches the world loop):
//   const feel = makeFeel(THREE, scene);
//   // each frame, BEFORE the simulation step and AFTER the camera base
//   // transform is reset:
//   feel.tick(real, camera);          // real = real seconds since last frame
//   const dt = real * feel.timeScale; // then simulate with dt
//
// Every recovery below runs on REAL time, never on scaled time, so trauma,
// strength and the splash always settle back to rest even while the world is
// frozen by a hit stop.

export function makeFeel(THREE, scene) {
  // ---- tuning constants (spec fixes tier numbers; these pace the recovery) ----
  const TRAUMA_DECAY = 1.0;     // trauma units per real second
  const STRENGTH_DECAY = 2.5;   // strength units per real second
  const TIME_RECOVER = 6.0;     // timeScale units per real second after a freeze
  const FLASH_DECAY = 10.0;     // flash intensity per real second
  const FLASH_INTERVAL = 1 / 3; // throttle: max 3 flashes per second
  const FLASH_PEAK = 2.5;
  const SHAKE_AMP = 0.3;        // world units of shake at full trauma (applied squared)
  const ROLL_AMP = 0.05;        // radians of camera roll at full trauma
  const GRAVITY = 14;           // droplet gravity, units per s^2
  const POOL_SIZE = 64;
  let shakeGain = 1;

  // Tier table straight from the spec:
  // small .15 trauma / 4 particles / no freeze, medium .4 / 10 / .05s,
  // large .8 / 28 / .12s.
  const TIERS = {
    small:  { trauma: 0.15, particles: 4,  freeze: 0,    strength: 0.35, spread: 1.0 },
    medium: { trauma: 0.4,  particles: 10, freeze: 0.05, strength: 0.65, spread: 1.6 },
    large:  { trauma: 0.8,  particles: 28, freeze: 0.12, strength: 1.0,  spread: 2.4 },
  };

  // ---- state ----
  let trauma = 0;     // 0..1, clamped, decays on real time
  let strength = 0;   // 0..1 eased impact intensity, rest 0
  let timeScale = 1;  // rest 1, forced to 0 while a hit stop is active
  let freezeLeft = 0; // hit stop seconds remaining, counts down on real time
  let flashI = 0;     // current flash light intensity
  let active = 0;
  let sinceFlash = 1; // real seconds since the last flash (starts armed)
  let shakeT = 0;     // shake phase clock, advanced on real time
  let cursor = 0;     // round-robin position in the particle pool
  let reduceFlash = false;  // accessibility: drop the flash pulse
  let reduceCamera = false; // accessibility: drop the camera shake

  // ---- pooled splash particles (created once, recycled forever) ----
  const dropGeo = new THREE.SphereGeometry(0.09, 6, 5);
  const dropMat = new THREE.MeshBasicMaterial({ color: 0xf4fbff, transparent: true, opacity: 0.9 });
  const pool = [];
  for (let i = 0; i < POOL_SIZE; i++) {
    const mesh = new THREE.Mesh(dropGeo, dropMat);
    mesh.visible = false;
    scene.add(mesh);
    pool.push({ mesh, active: false, age: 0, life: 0, vx: 0, vy: 0, vz: 0 });
  }

  // ---- throttled flash light, parked in the scene ----
  const flashLight = new THREE.PointLight(0xffffff, 0, 60);
  scene.add(flashLight);

  const rand = (a, b) => a + Math.random() * (b - a);
  const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);

  function spawnSplash(count, pos, spread) {
    const px = pos?.x || 0, py = pos?.y || 0, pz = pos?.z || 0;
    let spawned = 0;
    for (let i = 0; i < POOL_SIZE && spawned < count; i++) {
      const p = pool[(cursor + i) % POOL_SIZE];
      if (p.active) continue;
      p.active = true;
      p.age = 0;
      p.life = rand(0.45, 0.7);
      p.vx = rand(-1, 1) * 1.8 * spread;
      p.vy = rand(2.2, 5.6) * (0.7 + spread * 0.35);
      p.vz = rand(-1, 1) * 1.8 * spread;
      p.mesh.position.set(px + rand(-0.2, 0.2) * spread, py, pz + rand(-0.2, 0.2) * spread);
      p.mesh.scale.set(1, 1, 1);
      p.mesh.visible = true;
      active++;
      spawned++;
    }
    cursor = (cursor + count) % POOL_SIZE;
  }

  function updateSplash(real) {
    for (let i = 0; i < pool.length; i++) {
      const p = pool[i];
      if (!p.active) continue;
      p.age += real;
      if (p.age >= p.life) { // settle back to rest exactly
        active--;
        p.active = false;
        p.mesh.visible = false;
        p.mesh.scale.set(1, 1, 1);
        continue;
      }
      p.vy -= GRAVITY * real;
      p.mesh.position.x += p.vx * real;
      p.mesh.position.y += p.vy * real;
      p.mesh.position.z += p.vz * real;
      // eased squash/stretch: born stretched along the flight, easing home to scale 1
      const q = 1 - easeOutCubic(p.age / p.life);
      p.mesh.scale.set(1 - 0.3 * q, 1 + 1.1 * q, 1 - 0.3 * q);
    }
  }

  function applyShake(real, camera) {
    if (!camera || trauma <= 0) return;
    const s = trauma * trauma * shakeGain; // squared: gentle until the trauma is large
    shakeT += real;
    const a = SHAKE_AMP * s;
    camera.position.x += Math.sin(shakeT * 37.7) * a;
    camera.position.y += Math.sin(shakeT * 29.3 + 1.7) * a * 0.7;
    camera.position.z += Math.cos(shakeT * 43.1 + 0.9) * a * 0.5;
    camera.rotation.z += Math.sin(shakeT * 31.7 + 2.1) * ROLL_AMP * s;
  }

  function feedback(tier, pos) {
    const cfg = TIERS[tier] || TIERS.small;
    trauma = Math.min(1, trauma + cfg.trauma); // clamped at 1
    strength = Math.min(1, strength + cfg.strength);
    if (cfg.freeze > 0) {
      freezeLeft = Math.max(freezeLeft, cfg.freeze);
      timeScale = 0; // hit stop starts immediately
    }
    spawnSplash(cfg.particles, pos, cfg.spread);
    if (tier !== "small" && !reduceFlash && sinceFlash >= FLASH_INTERVAL) {
      sinceFlash = 0;
      flashI = FLASH_PEAK;
      flashLight.position.set(pos?.x || 0, (pos?.y || 0) + 1, pos?.z || 0);
      flashLight.intensity = flashI;
    }
  }

  function tick(real, camera) {
    const r = Math.max(0, real || 0);
    if (sinceFlash < FLASH_INTERVAL) sinceFlash += r;
    if (!active && !trauma && !strength && !flashI && timeScale === 1) return;
    // freeze timer and every recovery below run on REAL time, so the feel
    // layer settles back to rest even while the simulation is frozen.
    if (freezeLeft > 0) {
      freezeLeft = Math.max(0, freezeLeft - r);
      if (freezeLeft > 0) timeScale = 0;
    }
    if (freezeLeft === 0) timeScale = Math.min(1, timeScale + r * TIME_RECOVER);
    trauma = Math.max(0, trauma - TRAUMA_DECAY * r);
    strength = Math.max(0, strength - STRENGTH_DECAY * r);
    flashI = Math.max(0, flashI - FLASH_DECAY * r);
    flashLight.intensity = flashI;
    if (active) updateSplash(r);
    if (!reduceCamera) applyShake(r, camera);
  }

  return {
    feedback,
    tick,
    get timeScale() { return timeScale; },
    get trauma() { return trauma; },
    get strength() { return strength; },
    set shakeGain(v) { shakeGain = Math.max(0, Math.min(1, v)); },
    get reduceFlash() { return reduceFlash; },
    set reduceFlash(v) { reduceFlash = !!v; },
    get reduceCamera() { return reduceCamera; },
    set reduceCamera(v) { reduceCamera = !!v; },
  };
}
