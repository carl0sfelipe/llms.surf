// Requires the local room, world and Playwright. Synthetic events stay in this page.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
const {chromium} = createRequire(import.meta.url)('playwright');
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
  args:['--enable-gpu','--ignore-gpu-blocklist','--use-angle=gl']
});
try {
  const errors = [];
  for (let i=1;i<=3;i++) {
    const page = await browser.newPage({viewport:{width:900,height:720}});
    page.on('console', m => { if(m.type()==='error') errors.push(m.text()); });
    page.on('pageerror', e => errors.push(e.message));
    await page.addInitScript(() => {
      window.EventSource = class extends EventTarget {
        constructor(){super();window.bus=this;}
      };
    });
    await page.goto('http://127.0.0.1:9940/?server=ws://127.0.0.1:9941');
    await page.waitForFunction(id=>document.querySelector('#room').textContent.startsWith(id),'P'+i);
  }
  const host=browser.contexts()[0].pages()[0];
  await host.bringToFront();
  await host.waitForFunction(()=>document.querySelector('#room').textContent.includes('playing'));
  await host.keyboard.press('l');
  for (const kind of ['qa_tag','wave','maneuver','tube_in','tube_out','rescue','wipeout','arrival']) {
    await host.evaluate(kind => {
      const data=JSON.stringify({kind,run_id:'test-run',attrs:{},label:kind,source:'test',ts:new Date().toISOString(),emitted_at_us:Date.now()*1000});
      window.bus.dispatchEvent(new MessageEvent('world',{data}));
    },kind);
    await host.waitForTimeout(350);
    if(kind==='tube_in') await host.screenshot({path:'tube.png'});
  }
  assert.match(await host.locator('#trace').innerText(),/^1 ✓ +QA → Wave → Arrival/);
  assert.equal(await host.locator('#hud').isVisible(),false);
  await host.screenshot({path:'short.png',clip:{x:248,y:0,width:405,height:720}});
  assert.deepEqual(errors,[]);
  console.log('Three players, tube and vertical trace passed');
} finally {await browser.close();}
