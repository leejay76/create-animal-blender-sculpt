// 用 Blender 实际导出的 glb 生成的预览器，在无头 Chromium（软件渲染）里打开并操作。
const { chromium } = require('playwright');
const path = require('path'); const fs = require('fs');
(async () => {
  const html = process.argv[2], outDir = process.argv[3];
  const out = { errors: [] };
  const browser = await chromium.launch({ args: ['--use-gl=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const p = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  p.on('pageerror', (e) => out.errors.push('pageerror: ' + e.message));
  p.on('console', (m) => { if (m.type() === 'error') out.errors.push('console: ' + m.text()); });
  await p.goto('file://' + html); await p.waitForTimeout(3000);
  out.title = await p.textContent('#title'); out.msg = await p.textContent('#msg');
  out.state = await p.evaluate(() => window.__viewerState || null);
  out.partCount = await p.textContent('#partCount');
  out.clips = await p.$$eval('#clip option', (o) => o.map((x) => x.textContent));
  await p.screenshot({ path: path.join(outDir, 'real_final.png') });
  for (const v of ['wireframe', 'basecolor', 'normal', 'roughness', 'metallic', 'ao']) {
    await p.click('[data-view="' + v + '"]'); await p.waitForTimeout(200);
    if (v === 'wireframe' || v === 'basecolor') await p.screenshot({ path: path.join(outDir, 'real_' + v + '.png') });
  }
  await p.click('[data-view="final"]');
  await p.fill('#explode', '1'); await p.dispatchEvent('#explode', 'input'); await p.waitForTimeout(300);
  out.labels = await p.$$eval('.lbl', (o) => o.map((x) => x.textContent));
  await p.screenshot({ path: path.join(outDir, 'real_explode.png') });
  await p.fill('#explode', '0'); await p.dispatchEvent('#explode', 'input');
  await p.check('#showBones'); await p.click('#play'); await p.waitForTimeout(700);
  out.playing = await p.$eval('#play', (b) => b.classList.contains('on'));
  await p.screenshot({ path: path.join(outDir, 'real_bones_anim.png') });
  out.stateAfter = await p.evaluate(() => window.__viewerState || null);
  fs.writeFileSync(path.join(outDir, 'preview_real.json'), JSON.stringify(out, null, 1));
  console.log(JSON.stringify(out));
  await browser.close();
})();
