# Surf live

From this directory run `npm ci --ignore-scripts` then `npm start` with Node 24+.
Start the world separately. Open
<http://127.0.0.1:9940/?server=ws://127.0.0.1:9941> in up to three tabs.
First arrival hosts. Bots fill vacancies and viewers inherit their scores.
The first pink board is always yours. Room physics use calm wind and server time.
The local room accepts only the loopback world origin. No tunnel is configured.

Press L for the vertical shot. The counter requires a QA tag, wave and arrival
in that order on the same nonempty run ID. Motion controls live in the score panel.

Run `node --test *.test.mjs`. For visual tests install Playwright separately,
set CHROMIUM to the browser executable and run `node visual.mjs` and
`node visual.mjs --software` from a scratch directory using the absolute script
path. The test saves world.png. WORLD selects a running bus with a replay.

The server adapts Edgegap's Lantern Drift Room (MIT, LICENSE).
https://github.com/edgegap/netcode-sample-astra-lantern-drift
WebSocket transport uses ws (MIT, LICENSE.ws).
Impact tuning follows gamedev-skills/awesome-gamedev-agent-skills,
game-feel (Apache-2.0, ../web/LICENSE and ../web/NOTICE).

With both services up, run browser.mjs as above to exercise three browser
clients and synthetic events without writing to the bus.

Run `node qa.mjs` for a bounded batch or `node qa.mjs --persistent` to
checkpoint every 100 sessions in the current working directory. Use a separate
writable directory per worker. Failures post to the local QA queue. Undelivered
reports stay in qa-failed.jsonl. Ctrl-C stops the worker.

Run `node allocations.mjs` with the same Playwright setup to profile a
running world. For comparable runs, use an empty event root on each side
and the same GPU and browser. After a 25-second warmup the script samples
six seconds of frame callbacks, including collected objects. The JSON
separates application, vendor and native samples and reports estimated
bytes per frame. Sampling can miss small allocations.
