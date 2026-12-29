// Run with a local world and Playwright on NODE_PATH.
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
import assert from 'node:assert/strict';
const { chromium } = createRequire(import.meta.url)('playwright');
const soft = process.argv.includes('--software');
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
  args: soft ? ['--enable-unsafe-swiftshader', '--use-angle=swiftshader'] :
    ['--enable-gpu', '--ignore-gpu-blocklist', '--use-angle=gl', '--disable-frame-rate-limit', '--disable-gpu-vsync']
});
try {
  const errors = [];
  const page = await browser.newPage({ viewport: soft ? {width: 800,height:450} : {width:2560,height:1440} });
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  const url = process.env.WORLD || 'http://127.0.0.1:9940/';
  await page.goto(url, { waitUntil:'domcontentloaded' });
  await page.waitForTimeout(1500);
  assert.deepEqual(errors, []);
  const stats = await page.evaluate(async duration => {
    const gl = document.querySelector('canvas').getContext('webgl2');
    const gpu = gl.getParameter(gl.getExtension('WEBGL_debug_renderer_info').UNMASKED_RENDERER_WEBGL);
    const pixel = new Uint8Array(4);
    const start = performance.now(), frames = [];
    let last = start;
    while (last - start < duration) {
      await new Promise(requestAnimationFrame);
      gl.readPixels(0,0,1,1,gl.RGBA,gl.UNSIGNED_BYTE,pixel);
      const now = performance.now();
      frames.push(now - last);
      last = now;
    }
    frames.sort((a,b) => a-b);
    return {gpu, fps:frames.length*1000/(last-start), p95:frames[Math.ceil(.95*frames.length)-1],
      events:document.querySelectorAll('#feed li').length};
  }, Number(process.env.DURATION || 60000));
  console.log(stats);
  await page.screenshot({path:'world.png'});
  assert.deepEqual(errors, []);
  // Isolate the render oracle from wall clocks and live events.
  await page.route('**/world.js', async route => {
    const res = await route.fetch();
    const body = (await res.text()).split('\nconnect();')[0] + `
      ridges.push({kind:'set',x:0,z:0,sx:34,sz:3.2,height:2.5,speed:6});
      camera.position.set(0,32,0);
      camera.up.set(0,0,-1);
      camera.lookAt(0,0,0);
      updateOcean(4,1,player,bot,false);
      const samples = oceanGeo.attributes.position;
      for (let i = 0; i < samples.count; i++) {
        const expected = Math.fround(heightAt(samples.getX(i), samples.getZ(i), 4));
        if (samples.getY(i) !== expected) throw Error('Surface and physics differ at vertex ' + i);
      }
      renderer.render(scene,camera);
      window.ready = true;`;
    await route.fulfill({response:res,body});
  });
  await page.addInitScript(() => { let seed=42; Math.random=()=> (seed=seed*16807%2147483647)/2147483647; });
  let hash;
  for (let i=0;i<2;i++) {
    await page.reload({waitUntil:'domcontentloaded'});
    await page.waitForFunction(()=>window.ready);
    const [crest,trough] = await page.evaluate(()=>{
      const c=document.querySelector('canvas'),gl=c.getContext('webgl2');
      function band(y) {
        const w=Math.floor(c.height*.22), a=new Uint8Array(w*4*4);
        gl.readPixels((c.width-w)>>1,c.height*y, w,4,gl.RGBA,gl.UNSIGNED_BYTE,a);
        let sum=0;
        for(let i=0;i<a.length;i+=4) sum+=a[i]+a[i+1]+a[i+2];
        return sum/(w*12);
      }
      return [band(.5),band(.2)];
    });
    const digest=createHash('sha256').update(await page.evaluate(()=>document.querySelector('#scene').toDataURL())).digest('hex');
    console.log({crest,trough,digest});
    assert(crest>trough);
    if (i) assert.equal(hash,digest);
    hash=digest;
  }
  assert.deepEqual(errors, []);
  assert(soft ? stats.fps>=30 : stats.gpu.includes('3090') && stats.p95<=16.7);
} finally { await browser.close(); }
