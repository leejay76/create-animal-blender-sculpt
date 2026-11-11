const { chromium } = require('playwright');
const path = require('path');
(async () => {
  const dir = process.argv[2];
  const tpl = process.argv[3];
  const up = process.argv[4]; // 上传用文件放在纯 ASCII 路径下（Playwright 对非 ASCII 路径的 setInputFiles 不触发 change）
  const out = { errors: [] };
  const browser = await chromium.launch({ args: ['--use-gl=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const run = async (file, tag) => {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    page.on('pageerror', (e) => out.errors.push(tag + ': ' + e.message));
    page.on('console', (m) => { if (m.type() === 'error') out.errors.push(tag + ' console: ' + m.text()); });
    await page.goto('file://' + file);
    await page.waitForTimeout(1500);
    return page;
  };
  // 1) 未注入数据的模板
  let p = await run(tpl, 'template');
  out.template = { title: await p.textContent('#title'), msg: await p.textContent('#msg'), state: await p.evaluate(() => window.__viewerState || null) };
  // 拖入等价：经文件选择加载 L2
  await p.setInputFiles('#file', up);
  await p.waitForTimeout(1000);
  out.template.afterFile = await p.evaluate(() => window.__viewerState);
  await p.close();
  // 2) 注入数据后的预览器
  p = await run(path.join(dir, 'testasset_preview.html'), 'asset');
  out.asset = { title: await p.textContent('#title'), state: await p.evaluate(() => window.__viewerState), msg: await p.textContent('#msg'),
    partCount: await p.textContent('#partCount'), clips: await p.$$eval('#clip option', (o) => o.map((x) => x.textContent)) };
  await p.screenshot({ path: path.join(dir, 'shot_final.png') });
  for (const v of ['wireframe', 'basecolor', 'normal', 'roughness', 'metallic', 'ao']) {
    await p.click('[data-view="' + v + '"]'); await p.waitForTimeout(150);
    if (v === 'wireframe' || v === 'roughness') await p.screenshot({ path: path.join(dir, 'shot_' + v + '.png') });
  }
  await p.click('[data-view="final"]');
  await p.fill('#explode', '1'); await p.dispatchEvent('#explode', 'input'); await p.waitForTimeout(300);
  out.asset.labels = await p.$$eval('.lbl', (o) => o.map((x) => x.textContent));
  out.asset.leaders = await p.$$eval('#leaders line', (o) => o.length);
  await p.screenshot({ path: path.join(dir, 'shot_explode.png') });
  await p.check('#showBones'); await p.click('#play'); await p.waitForTimeout(400);
  out.asset.playing = await p.$eval('#play', (b) => b.classList.contains('on'));
  await p.screenshot({ path: path.join(dir, 'shot_bones_anim.png') });
  // 参数微调
  await p.$eval('#params input', (i) => { i.value = 1.3; i.dispatchEvent(new Event('input')); });
  out.asset.changeCount = await p.textContent('#changeCount');
  // 导出
  const dls = []; p.on('download', (d) => dls.push(d));
  await p.click('#export'); await p.waitForTimeout(1500);
  out.asset.lastExport = await p.evaluate(() => window.__lastExport || null);
  out.asset.downloads = [];
  for (const d of dls) { const f = path.join(dir, 'export_' + d.suggestedFilename()); await d.saveAs(f); out.asset.downloads.push(d.suggestedFilename()); }
  // 切换到未加载的级别
  await p.click('#lv_L3'); out.asset.msgL3 = await p.textContent('#msg');
  await p.setInputFiles('#file', up); await p.waitForTimeout(800);
  out.asset.afterL2 = await p.evaluate(() => window.__viewerState);
  await browser.close();
  console.log(JSON.stringify(out, null, 1));
  process.exit(out.errors.length ? 1 : 0);
})();
