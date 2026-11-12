/* 预览器应用代码（固定模板的一部分）。每个资产只注入 window.__ASSET_DATA__，不改本代码。 */
(function () {
  'use strict';
  const { THREE, OrbitControls, GLTFLoader, GLTFExporter, RoomEnvironment } = window.ABS3;
  const DATA = window.__ASSET_DATA__ || null;
  const LEVELS = ['L0', 'L1', 'L2', 'L3'];
  const GROUP_ZH = { skin: '主体皮肤', eye: '眼', teeth: '牙', tongue: '舌', keratin: '角质件', membrane: '薄膜', cover: '覆盖层', prop: '穿戴物' };
  // 爆炸拆解的固定规则：分组的展开次序与间距系数（融合后的主体皮肤不动）
  const GROUP_RING = { skin: 0, eye: 1, teeth: 1, tongue: 1, keratin: 2, membrane: 2, cover: 3, prop: 4 };
  const EXPLODE_BASE = 0.35, EXPLODE_RING_STEP = 0.22, EXPLODE_ORDER_STEP = 0.03;
  const $ = (id) => document.getElementById(id);
  const state = { level: null, slots: {}, root: null, mixer: null, actions: [], clock: new THREE.Clock(), view: 'final',
    explode: 0, groupsOn: {}, parts: [], changes: [], skeletonHelper: null, size: 1, center: new THREE.Vector3(), origMaterials: new Map() };

  // ---------- 渲染器：线性色调映射 + sRGB 输出，与 Blender 的 Standard 显示变换一致 ----------
  const canvas = $('canvas');
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.LinearToneMapping;
  renderer.toneMappingExposure = (DATA && DATA.env && DATA.env.exposure) || 1.0;
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x1b1d21);
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  const camera = new THREE.PerspectiveCamera(35, 1, 0.01, 1000);
  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  const key = new THREE.DirectionalLight(0xffffff, (DATA && DATA.env && DATA.env.key_light && DATA.env.key_light.intensity) || 2.0);
  scene.add(key);
  const ground = new THREE.GridHelper(10, 20, 0x3a3f48, 0x2a2e35);
  scene.add(ground);

  function setKeyLight() {
    const k = (DATA && DATA.env && DATA.env.key_light) || { az: -35, el: 40 };
    const az = THREE.MathUtils.degToRad(k.az), el = THREE.MathUtils.degToRad(k.el);
    // glTF 为 Y 向上；Blender 的 −Y（正面）对应 glTF 的 +Z
    key.position.set(Math.sin(az) * Math.cos(el), Math.sin(el), Math.cos(az) * Math.cos(el)).multiplyScalar(state.size * 4).add(state.center);
    key.target.position.copy(state.center);
    scene.add(key.target);
  }

  function resize() {
    const r = $('stage').getBoundingClientRect();
    renderer.setSize(r.width, r.height, false);
    camera.aspect = r.width / Math.max(r.height, 1);
    camera.updateProjectionMatrix();
  }
  window.addEventListener('resize', resize);

  function msg(t) { $('msg').textContent = t; }
  function sanitize(n) { return THREE.PropertyBinding.sanitizeNodeName(n); }

  // ---------- 加载 ----------
  function b64ToBuffer(b64) {
    const bin = atob(b64), buf = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
    return buf.buffer;
  }

  function parseGLB(buffer, level, label) {
    new GLTFLoader().parse(buffer, '', (gltf) => {
      state.slots[level] = { gltf, label };
      refreshLevelButtons();
      showLevel(level);
    }, (err) => msg('加载失败：' + (err && err.message ? err.message : err)));
  }

  function showLevel(level) {
    const slot = state.slots[level];
    if (!slot) { msg('交付级 ' + level + ' 尚未加载：把对应的 .glb 文件拖入窗口，或用“选择文件”加载。'); return; }
    if (state.root) scene.remove(state.root);
    if (state.skeletonHelper) { scene.remove(state.skeletonHelper); state.skeletonHelper = null; }
    state.level = level;
    state.root = slot.gltf.scene;
    scene.add(state.root);
    state.origMaterials.clear();
    state.root.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(state.root);
    state.size = Math.max(box.getSize(new THREE.Vector3()).length() / Math.sqrt(3), 1e-6);
    box.getCenter(state.center);
    ground.position.y = box.min.y;
    ground.scale.setScalar(state.size);
    controls.target.copy(state.center);
    camera.position.copy(state.center).add(new THREE.Vector3(1.6, 0.7, 2.2).multiplyScalar(state.size));
    camera.near = state.size / 200; camera.far = state.size * 200; camera.updateProjectionMatrix();
    setKeyLight();
    setupParts();
    setupAnimation(slot.gltf);
    applyView();
    applyExplode();
    refreshLevelButtons();
    updateInfo();
    msg('已显示交付级 ' + level + '（' + slot.label + '）');
  }

  function refreshLevelButtons() {
    LEVELS.forEach((lv) => {
      const b = $('lv_' + lv);
      b.classList.toggle('on', state.level === lv);
      b.title = state.slots[lv] ? '已加载' : '未加载：拖入或选择该交付级的 .glb';
      b.textContent = lv + (state.slots[lv] ? '' : ' ·');
    });
  }

  // ---------- 部件与爆炸拆解 ----------
  function setupParts() {
    state.parts = [];
    const defs = (DATA && DATA.parts) || [];
    defs.forEach((d) => {
      const obj = state.root.getObjectByName(sanitize(d.node));
      if (!obj) return;
      const box = new THREE.Box3().setFromObject(obj);
      if (box.isEmpty()) return;
      const c = box.getCenter(new THREE.Vector3());
      const dir = c.clone().sub(state.center);
      if (dir.length() < state.size * 0.02) dir.set(0, 1, 0); // 位于中心的部件沿上方移出
      dir.normalize();
      state.parts.push({ def: d, obj, rest: obj.position.clone(), restCenter: c, dir, ring: GROUP_RING[d.group] });
      obj.traverse((o) => { if (o.isSkinnedMesh) o.userData.absSkinned = true; });
    });
    state.parts.sort((a, b) => (a.ring - b.ring) || (a.def.order - b.def.order));
    const groups = [...new Set(state.parts.map((p) => p.def.group))];
    const host = $('groups');
    host.innerHTML = '';
    groups.forEach((g) => {
      if (!(g in state.groupsOn)) state.groupsOn[g] = true;
      const lab = document.createElement('label');
      lab.className = 'small';
      lab.style.marginRight = '8px';
      const cb = document.createElement('input');
      cb.type = 'checkbox'; cb.checked = state.groupsOn[g]; cb.disabled = g === 'skin';
      cb.addEventListener('change', () => { state.groupsOn[g] = cb.checked; applyExplode(); });
      lab.appendChild(cb); lab.appendChild(document.createTextNode(' ' + (GROUP_ZH[g] || g)));
      host.appendChild(lab);
    });
    $('partCount').textContent = state.parts.length + ' 个部件' + (defs.length > state.parts.length ? '（本交付级缺 ' + (defs.length - state.parts.length) + ' 个）' : '');
  }

  function applyExplode() {
    const t = state.explode;
    state.parts.forEach((p, i) => {
      const on = p.def.group !== 'skin' && state.groupsOn[p.def.group];
      const dist = on ? t * state.size * (EXPLODE_BASE + EXPLODE_RING_STEP * (p.ring - 1) + EXPLODE_ORDER_STEP * (i % 8)) : 0;
      const worldOffset = p.dir.clone().multiplyScalar(dist);
      // 蒙皮网格：切到 detached 绑定，使节点位移对渲染生效
      p.obj.traverse((o) => {
        if (o.userData.absSkinned && o.bindMode !== 'detached') {
          o.updateMatrixWorld(true);
          o.bindMode = 'detached';
          o.bindMatrix.copy(o.matrixWorld);
          o.bindMatrixInverse.copy(o.matrixWorld).invert();
        }
      });
      const parentInv = new THREE.Matrix4();
      if (p.obj.parent) { p.obj.parent.updateMatrixWorld(true); parentInv.copy(p.obj.parent.matrixWorld).invert(); }
      const local = worldOffset.clone().transformDirection(parentInv).multiplyScalar(worldOffset.length() * (p.obj.parent ? 1 / p.obj.parent.getWorldScale(new THREE.Vector3()).x : 1));
      p.obj.position.copy(p.rest).add(dist > 0 ? local : new THREE.Vector3());
      p.offset = worldOffset;
    });
  }

  function updateLabels() {
    const host = $('labelHost'), svg = $('leaders');
    const show = state.explode > 0.02 && $('showLabels').checked;
    if (!show) { host.innerHTML = ''; svg.innerHTML = ''; return; }
    const r = $('stage').getBoundingClientRect();
    const items = [];
    state.parts.forEach((p) => {
      if (!state.groupsOn[p.def.group] && p.def.group !== 'skin') return;
      const w = p.restCenter.clone().add(p.offset || new THREE.Vector3());
      const s = w.clone().project(camera);
      if (s.z > 1) return;
      items.push({ p, x: (s.x * 0.5 + 0.5) * r.width, y: (-s.y * 0.5 + 0.5) * r.height });
    });
    // 标签分列左右两侧并在竖直方向去重叠；引线连到部件中心
    const left = items.filter((i) => i.x < r.width / 2).sort((a, b) => a.y - b.y);
    const right = items.filter((i) => i.x >= r.width / 2).sort((a, b) => a.y - b.y);
    const H = 20;
    const place = (arr) => { let last = -1e9; arr.forEach((i) => { i.ly = Math.max(i.y, last + H); last = i.ly; });
      const over = last - (r.height - 12); if (over > 0) arr.forEach((i) => { i.ly -= over; }); };
    place(left); place(right);
    let html = '', lines = '';
    left.forEach((i) => { const lx = Math.max(120, i.x - 90);
      html += '<div class="lbl left" style="left:' + lx + 'px;top:' + i.ly + 'px">' + i.p.def.name_zh + '</div>';
      lines += '<line x1="' + lx + '" y1="' + i.ly + '" x2="' + i.x + '" y2="' + i.y + '" stroke="#9aa1ab" stroke-width="1"/>'; });
    right.forEach((i) => { const lx = Math.min(r.width - 120, i.x + 90);
      html += '<div class="lbl" style="left:' + lx + 'px;top:' + i.ly + 'px">' + i.p.def.name_zh + '</div>';
      lines += '<line x1="' + lx + '" y1="' + i.ly + '" x2="' + i.x + '" y2="' + i.y + '" stroke="#9aa1ab" stroke-width="1"/>'; });
    host.innerHTML = html; svg.innerHTML = lines;
  }

  // ---------- 视图：成品、线框、各 PBR 通道 ----------
  function channelMaterial(src, kind) {
    const pick = { basecolor: ['map', null], normal: ['normalMap', null], roughness: ['roughnessMap', 'g'], metallic: ['metalnessMap', 'b'], ao: ['aoMap', 'r'] }[kind];
    const tex = src[pick[0]] || null;
    const m = new THREE.MeshBasicMaterial({ map: tex, side: src.side, alphaTest: kind === 'basecolor' ? src.alphaTest : 0, transparent: false });
    if (!tex) {
      const v = kind === 'basecolor' ? src.color : kind === 'roughness' ? new THREE.Color(src.roughness, src.roughness, src.roughness)
        : kind === 'metallic' ? new THREE.Color(src.metalness, src.metalness, src.metalness) : kind === 'normal' ? new THREE.Color(0.5, 0.5, 1) : new THREE.Color(1, 1, 1);
      m.color.copy(v);
    } else if (kind === 'basecolor' && src.color) {
      m.color.copy(src.color);
    }
    if (pick[1]) {
      const ch = pick[1];
      m.onBeforeCompile = (sh) => { sh.fragmentShader = sh.fragmentShader.replace('#include <map_fragment>', '#include <map_fragment>\n diffuseColor.rgb = vec3(diffuseColor.' + ch + ');'); };
      m.customProgramCacheKey = () => 'abs_' + kind;
    }
    m.toneMapped = false;
    return m;
  }

  function applyView() {
    if (!state.root) return;
    state.root.traverse((o) => {
      if (!o.isMesh) return;
      if (!state.origMaterials.has(o)) state.origMaterials.set(o, o.material);
      const orig = state.origMaterials.get(o);
      const each = (fn) => Array.isArray(orig) ? orig.map(fn) : fn(orig);
      if (state.view === 'final') { o.material = orig; each((m) => { m.wireframe = false; return m; }); }
      else if (state.view === 'wireframe') { o.material = orig; each((m) => { m.wireframe = true; return m; }); }
      else { each((m) => { m.wireframe = false; return m; }); o.material = each((m) => channelMaterial(m, state.view)); }
    });
    document.querySelectorAll('[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === state.view));
  }

  // ---------- 骨骼与动画 ----------
  function setupAnimation(gltf) {
    if (state.mixer) state.mixer.stopAllAction();
    state.mixer = new THREE.AnimationMixer(gltf.scene);
    state.actions = (gltf.animations || []).map((clip) => state.mixer.clipAction(clip));
    const sel = $('clip');
    sel.innerHTML = '';
    (gltf.animations || []).forEach((c, i) => { const o = document.createElement('option'); o.value = i; o.textContent = c.name + '（' + c.duration.toFixed(2) + ' s）'; sel.appendChild(o); });
    const has = state.actions.length > 0;
    ['clip', 'play', 'speed', 'loop'].forEach((id) => { $(id).disabled = !has; });
    $('animNote').textContent = has ? '' : '本交付级没有动画片段。';
    let bones = 0; gltf.scene.traverse((o) => { if (o.isBone) bones++; });
    $('showBones').disabled = bones === 0;
    $('showBones').checked = false;
  }
  function playSelected() {
    state.actions.forEach((a) => a.stop());
    const a = state.actions[+$('clip').value];
    if (!a) return;
    a.setLoop($('loop').checked ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
    a.clampWhenFinished = true;
    a.reset().play();
    $('play').classList.add('on');
  }

  // ---------- 参数微调与修改记录 ----------
  function buildParams() {
    const P = (DATA && DATA.params) || { dimensions: [], materials: [] };
    const host = $('params');
    host.innerHTML = '';
    const add = (def, kind) => {
      const row = document.createElement('div'); row.className = 'row';
      const lab = document.createElement('label'); lab.textContent = def.label_zh;
      const inp = document.createElement('input'); inp.type = 'range'; inp.min = def.min; inp.max = def.max; inp.step = (def.max - def.min) / 200; inp.value = def.value;
      const out = document.createElement('output'); out.textContent = (+def.value).toFixed(3);
      inp.addEventListener('input', () => { out.textContent = (+inp.value).toFixed(3); applyParam(def, kind, +inp.value); });
      row.appendChild(lab); row.appendChild(inp); row.appendChild(out); host.appendChild(row);
    };
    (P.dimensions || []).forEach((d) => add(d, 'dimension'));
    (P.materials || []).forEach((d) => add(d, 'material'));
    if (!host.children.length) host.innerHTML = '<div class="small">本资产未登记可微调参数。</div>';
  }
  function applyParam(def, kind, value) {
    if (!state.root) return;
    if (kind === 'dimension') {
      const o = state.root.getObjectByName(sanitize(def.node));
      if (o) { if (def.axis === 'uniform') o.scale.setScalar(value); else o.scale[def.axis] = value; }
    } else {
      state.origMaterials.forEach((orig) => { (Array.isArray(orig) ? orig : [orig]).forEach((m) => {
        if (m.name === def.material && def.property in m) { m[def.property] = value; m.needsUpdate = true; } }); });
    }
    const prev = state.changes.find((c) => c.key === def.key);
    if (prev) prev.value = value; else state.changes.push({ key: def.key, kind, target: def.node || def.material, property: def.axis || def.property, original: def.value, value });
    $('changeCount').textContent = state.changes.length + ' 项修改';
    applyExplode();
  }

  // ---------- 导出 ----------
  function download(name, blob) {
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; document.body.appendChild(a); a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }
  function exportGLB() {
    if (!state.root) return;
    const keepExplode = state.explode, keepView = state.view;
    state.explode = 0; applyExplode(); state.view = 'final'; applyView();
    const slot = state.slots[state.level];
    new GLTFExporter().parse(state.root, (result) => {
      const base = ((DATA && DATA.asset) || 'asset') + '_' + state.level + '_preview_derived';
      download(base + '.glb', new Blob([result], { type: 'model/gltf-binary' }));
      const record = { asset: DATA && DATA.asset, level: state.level, source: slot.label, derived: true,
        notice: '预览器导出的文件是派生版本；.blend 是唯一源文件。按本记录把修改回写到 Blender 源文件后重新导出各交付级。',
        exported_at: new Date().toISOString(), changes: state.changes };
      download(base + '_param_changes.json', new Blob([JSON.stringify(record, null, 1)], { type: 'application/json' }));
      state.explode = keepExplode; applyExplode(); state.view = keepView; applyView();
      window.__lastExport = { bytes: result.byteLength, changes: state.changes.length };
      msg('已导出派生版本与参数修改记录。');
    }, (e) => msg('导出失败：' + e), { binary: true, animations: slot.gltf.animations || [], onlyVisible: false });
  }

  function updateInfo() {
    let tris = 0, meshes = 0, bones = 0, mats = new Set();
    state.root.traverse((o) => {
      if (o.isMesh) { meshes++; const g = o.geometry; tris += (g.index ? g.index.count : g.attributes.position.count) / 3;
        (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => mats.add(state.origMaterials.get(o) === o.material ? m.name : m.name)); }
      if (o.isBone) bones++;
    });
    const slot = state.slots[state.level];
    $('info').innerHTML = '<table><tr><td>交付级</td><td>' + state.level + '</td></tr><tr><td>来源</td><td>' + slot.label + '</td></tr><tr><td>三角面</td><td>' + Math.round(tris) +
      '</td></tr><tr><td>网格</td><td>' + meshes + '</td></tr><tr><td>骨骼</td><td>' + bones + '</td></tr><tr><td>动画片段</td><td>' + (slot.gltf.animations || []).length + '</td></tr></table>';
    window.__viewerState = { level: state.level, tris: Math.round(tris), meshes, bones, clips: (slot.gltf.animations || []).length, parts: state.parts.length };
  }

  // ---------- 文件载入：页面内选择或拖入 ----------
  function levelOfName(name) { const m = /_(L[0-3])(?:_engine)?\.glb$/i.exec(name); return m ? m[1].toUpperCase() : null; }
  function loadFile(file) {
    const lv = levelOfName(file.name) || $('fileLevel').value;
    return file.arrayBuffer().then((buf) => parseGLB(buf, lv, file.name), (err) => msg('读取文件失败：' + (err && err.message ? err.message : err)));
  }
  $('file').addEventListener('change', (e) => { const inp = e.target; Promise.all([...inp.files].map(loadFile)).then(() => { inp.value = ''; }); });
  const stage = $('stage');
  stage.addEventListener('dragover', (e) => { e.preventDefault(); $('drop').style.display = 'flex'; });
  stage.addEventListener('dragleave', () => { $('drop').style.display = 'none'; });
  stage.addEventListener('drop', (e) => { e.preventDefault(); $('drop').style.display = 'none'; [...e.dataTransfer.files].forEach(loadFile); });

  // ---------- 界面绑定 ----------
  LEVELS.forEach((lv) => $('lv_' + lv).addEventListener('click', () => showLevel(lv)));
  document.querySelectorAll('[data-view]').forEach((b) => b.addEventListener('click', () => { state.view = b.dataset.view; applyView(); }));
  $('explode').addEventListener('input', (e) => { state.explode = +e.target.value; $('explodeOut').textContent = (+e.target.value).toFixed(2); applyExplode(); });
  $('showBones').addEventListener('change', (e) => {
    if (state.skeletonHelper) { scene.remove(state.skeletonHelper); state.skeletonHelper = null; }
    if (e.target.checked && state.root) { state.skeletonHelper = new THREE.SkeletonHelper(state.root); scene.add(state.skeletonHelper); }
  });
  $('play').addEventListener('click', () => { if ($('play').classList.contains('on')) { state.actions.forEach((a) => a.stop()); $('play').classList.remove('on'); } else playSelected(); });
  $('clip').addEventListener('change', () => { if ($('play').classList.contains('on')) playSelected(); });
  $('loop').addEventListener('change', () => { if ($('play').classList.contains('on')) playSelected(); });
  $('speed').addEventListener('input', (e) => { if (state.mixer) state.mixer.timeScale = +e.target.value; $('speedOut').textContent = (+e.target.value).toFixed(2); });
  $('exposure').addEventListener('input', (e) => { renderer.toneMappingExposure = +e.target.value; $('exposureOut').textContent = (+e.target.value).toFixed(2); });
  $('export').addEventListener('click', exportGLB);

  // ---------- 一致性对照：与 Blender 对照渲染使用同一份机位与光照参数（parity.json），输出带透明通道的 PNG ----------
  // Blender（Z 向上，−Y 为正面）→ glTF（Y 向上）：(x, y, z) → (x, z, −y)
  function b2t(v) { return new THREE.Vector3(v[0], v[2], -v[1]); }
  function dirFrom(azDeg, elDeg) {
    const az = THREE.MathUtils.degToRad(azDeg), el = THREE.MathUtils.degToRad(elDeg);
    return b2t([Math.sin(az) * Math.cos(el), -Math.cos(az) * Math.cos(el), Math.sin(el)]);
  }
  function parityCapture(spec, view) {
    const saved = { bg: scene.background, env: scene.environment, exp: renderer.toneMappingExposure, pr: renderer.getPixelRatio(), size: renderer.getSize(new THREE.Vector2()),
      pos: camera.position.clone(), quat: camera.quaternion.clone(), fov: camera.fov, aspect: camera.aspect, near: camera.near, far: camera.far,
      keyI: key.intensity, keyP: key.position.clone(), keyT: key.target.position.clone(), ground: ground.visible, sk: state.skeletonHelper ? state.skeletonHelper.visible : false,
      explode: state.explode, view: state.view };
    if (state.mixer) { state.mixer.stopAllAction(); $('play').classList.remove('on'); }
    state.explode = 0; applyExplode();
    state.view = 'final'; applyView();
    ground.visible = false; if (state.skeletonHelper) state.skeletonHelper.visible = false;
    const amb = spec.ambient;
    const envScene = new THREE.Scene(); envScene.background = new THREE.Color().setRGB(amb, amb, amb, THREE.LinearSRGBColorSpace);
    const envTex = pmrem.fromScene(envScene, 0).texture;
    scene.environment = envTex; scene.background = null;
    renderer.setClearColor(0x000000, 0);
    renderer.toneMappingExposure = spec.exposure;
    renderer.setPixelRatio(1); renderer.setSize(spec.width, spec.height, false);
    const pivot = b2t(spec.pivot);
    camera.fov = spec.fov_v_deg; camera.aspect = spec.width / spec.height; camera.near = spec.distance / 100; camera.far = spec.distance * 100;
    camera.position.copy(pivot).add(dirFrom(view.az, view.el).multiplyScalar(spec.distance));
    camera.up.set(0, 1, 0); camera.lookAt(pivot); camera.updateProjectionMatrix();
    key.intensity = spec.sun.strength;
    key.position.copy(pivot).add(dirFrom(spec.sun.az, spec.sun.el).multiplyScalar(spec.distance * 4)); key.target.position.copy(pivot); key.target.updateMatrixWorld();
    scene.updateMatrixWorld(true);
    renderer.render(scene, camera);
    const url = canvas.toDataURL('image/png');
    envTex.dispose();
    scene.background = saved.bg; scene.environment = saved.env; renderer.toneMappingExposure = saved.exp;
    renderer.setPixelRatio(saved.pr); renderer.setSize(saved.size.x, saved.size.y, false);
    camera.position.copy(saved.pos); camera.quaternion.copy(saved.quat); camera.fov = saved.fov; camera.aspect = saved.aspect; camera.near = saved.near; camera.far = saved.far;
    camera.updateProjectionMatrix();
    key.intensity = saved.keyI; key.position.copy(saved.keyP); key.target.position.copy(saved.keyT);
    ground.visible = saved.ground; if (state.skeletonHelper) state.skeletonHelper.visible = saved.sk;
    state.explode = saved.explode; applyExplode(); state.view = saved.view; applyView();
    resize();
    return url;
  }
  window.__parityCapture = parityCapture;
  const paritySpec = DATA && DATA.parity;
  $('parity').disabled = !paritySpec;
  $('parity').addEventListener('click', () => {
    if (!paritySpec || !state.level) return;
    paritySpec.views.forEach((v, i) => setTimeout(() => {
      const a = document.createElement('a'); a.href = parityCapture(paritySpec, v); a.download = DATA.asset + '_' + v.id + '_viewer.png'; a.click();
    }, 300 * i));
    msg('已导出 ' + paritySpec.views.length + ' 张对照图（静止姿势、未拆解、成品视图）');
  });
  $('resetView').addEventListener('click', () => { if (state.level) showLevel(state.level); });

  // ---------- 启动 ----------
  $('title').textContent = (DATA && DATA.asset) || '未注入资产数据';
  $('exposure').value = renderer.toneMappingExposure; $('exposureOut').textContent = renderer.toneMappingExposure.toFixed(2);
  buildParams();
  refreshLevelButtons();
  resize();
  if (DATA && DATA.glb_base64) parseGLB(b64ToBuffer(DATA.glb_base64), DATA.embedded_level, '内嵌 ' + DATA.embedded_level);
  else msg('模板尚未注入资产数据：用 scripts/build_preview.py 生成，或把 .glb 拖入窗口查看。');
  (function loop() {
    requestAnimationFrame(loop);
    const dt = state.clock.getDelta();
    if (state.mixer) state.mixer.update(dt);
    controls.update();
    renderer.render(scene, camera);
    updateLabels();
  })();
})();
