// 在无头 Chromium（软件渲染）里调用预览器页面的 window.__parityCapture，按对照参数逐机位保存 PNG。
const { chromium } = require('playwright');
const fs = require('fs'); const path = require('path');
(async () => {
  const html = process.argv[2], specPath = process.argv[3], outDir = process.argv[4];
  const spec = JSON.parse(fs.readFileSync(specPath, 'utf8'));
  const browser = await chromium.launch({ args: ['--use-gl=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const p = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  const errors = [];
  p.on('pageerror', (e) => errors.push(e.message));
  await p.goto('file://' + html); await p.waitForTimeout(3000);
  const out = [];
  for (const v of spec.views) {
    const url = await p.evaluate(([s, vv]) => window.__parityCapture(s, vv), [spec, v]);
    const f = path.join(outDir, v.id + '_viewer.png');
    fs.writeFileSync(f, Buffer.from(url.split(',')[1], 'base64'));
    out.push(f);
  }
  const state = await p.evaluate(() => window.__viewerState);
  console.log(JSON.stringify({ files: out, errors, state }));
  await browser.close();
})();
