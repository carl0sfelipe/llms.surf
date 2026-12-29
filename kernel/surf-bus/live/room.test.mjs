import { spawn } from 'node:child_process';
import { WebSocket } from 'ws';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import test from 'node:test';

test('bot takeover, capacity, tie, rejoin and restart', { timeout: 8000 }, async t => {
  const proc = spawn(process.execPath, ['room.mjs'], {
    env: { ...process.env, PORT:'19941', COUNTDOWN_SECONDS:'.1', MATCH_SECONDS:'.3', RESULTS_SECONDS:'.2' }
  });
  t.after(() => proc.kill());
  await once(proc.stdout, 'data');
  async function join(slot) {
    const ws = new WebSocket('ws://127.0.0.1:19941', {origin:'http://127.0.0.1:9940'});
    await once(ws,'open');
    ws.send(JSON.stringify({type:'hello'}));
    const msg = JSON.parse((await once(ws,'message'))[0]);
    assert.equal(msg.type, slot == null ? 'error' : 'welcome');
    assert.equal(msg.slot,slot);
    return ws;
  }
  const host = await join(0);
  async function phase(want) {
    for (;;) {
      const state = JSON.parse((await once(host,'message'))[0]);
      if(state.phase === want) return state;
    }
  }
  assert.equal((await phase('playing')).surfers.length,3);
  const viewer = await join(1);
  await join(2);
  await join();
  viewer.close();
  await once(viewer,'close');
  await join(1);
  assert.equal((await phase('over')).result.winner,null);
  await phase('playing');
});
