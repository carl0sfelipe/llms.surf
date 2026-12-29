// Sample the entire frame subtree, including short-lived objects. V8 sampling
// estimates allocation volume. An empty sample cannot prove absence of garbage.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
  args: ['--enable-gpu', '--ignore-gpu-blocklist', '--use-angle=gl',
    '--disable-frame-rate-limit', '--disable-gpu-vsync']
});
try {
  const page = await browser.newPage({ viewport: { width: 2560, height: 1440 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  await page.addInitScript(() => {
    let seed = 42;
    Math.random = () => (seed = seed * 16807 % 2147483647) / 2147483647;
    const raf = window.requestAnimationFrame.bind(window);
    window.frameCount = 0;
    window.requestAnimationFrame = callback => {
      if (callback.name === 'frame') window.frameCount++;
      return raf(callback);
    };
  });
  await page.goto(process.env.WORLD || 'http://127.0.0.1:9940/', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(25000);
  const session = await page.context().newCDPSession(page);
  await session.send('HeapProfiler.startSampling', {
    samplingInterval: 256, includeObjectsCollectedByMajorGC: true, includeObjectsCollectedByMinorGC: true
  });
  const start = await page.evaluate(() => window.frameCount);
  await page.waitForTimeout(6000);
  const frames = await page.evaluate(() => window.frameCount) - start;
  const { profile } = await session.send('HeapProfiler.stopSampling');
  assert.deepEqual(errors, []);
  assert(frames > 0, 'No world frames rendered');
  const totals = { game: 0, vendor: 0, runtime: 0 };
  const sites = {};
  function visit(node, inside = false) {
    const { functionName, url } = node.callFrame;
    inside ||= functionName === 'frame' && url.endsWith('/world.js');
    if (inside && node.selfSize) {
      const key = url.split('/').pop() + ':' + functionName;
      sites[key] = (sites[key] || 0) + node.selfSize;
      totals[url.includes('/vendor/') ? 'vendor' : url ? 'game' : 'runtime'] += node.selfSize;
    }
    for (const child of node.children) visit(child, inside);
  }
  visit(profile.head);
  assert(Object.keys(sites).length, 'Empty profile, check frame attribution');
  const bytesPerFrame = {};
  for (const key in totals) bytesPerFrame[key] = totals[key] / frames;
  console.log(JSON.stringify({ frames, bytesPerFrame, sites }, null, 2));
} finally {
  await browser.close();
}
