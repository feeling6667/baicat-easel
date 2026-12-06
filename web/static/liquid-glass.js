/* ============================================================
   Easel 液态玻璃（Liquid Glass）折射引擎
   参考：
     - JiaCheng2004/liquid-glass-react（canvas 生成位移图 → SVG 滤镜 → backdrop-filter 的整体架构）
     - 2026-12-01 又照着「液态玻璃控件」资源包（画心人 simot0etf · YeMotion，MIT）调整了
       色散的合成方式：改用 feComposite arithmetic 叠加三通道，颜色比原来的滤色（screen）叠加更浓；
       配色/高光/投影那套手法记在 liquid.css 顶部注释里。
   做法：给侧栏、输入框、卡片、数据小组件、胶囊按钮各自按真实尺寸和圆角生成一张“透镜”位移图，
        边缘把背景往里折，并按 R/G/B 三个通道错开一点，做出彩虹色散。
   只在 Chrome / Edge 上开启（只有 Chromium 支持在 backdrop-filter 里用 SVG 滤镜）；
   Firefox / Safari、或系统开了“减少透明度”时什么都不做，页面保持 glass.css 的磨砂效果。
   临时关掉：浏览器控制台执行 localStorage.setItem('easel_liquid','off') 后刷新；改回 'on' 恢复。
   彻底去掉：删掉 index.html 里引用本文件的那一行 <script>。
   ============================================================ */
(function () {
  if (window.__easelLiquid) return 'already';
  try { if (localStorage.getItem('easel_liquid') === 'off') return 'off'; } catch (_) { /* 存储不可用时照常开启 */ }
  var ua = navigator.userAgent;
  var chromium = /Chrome\/|Chromium\/|Edg\//.test(ua) && !/Firefox\//.test(ua);
  if (!chromium || !(window.CSS && CSS.supports('backdrop-filter', 'blur(1px)'))) return 'unsupported';
  if (window.matchMedia && matchMedia('(prefers-reduced-transparency: reduce)').matches) return 'reduced';

  var NS = 'http://www.w3.org/2000/svg';
  // band：透镜边缘的宽度（占短边的比例，封顶 maxBand px）；scale：折射强度；blur：折射后的轻微磨砂
  var TARGETS = [
    { sel: '.sidebar', band: 0.12, maxBand: 28, scale: 160, blur: 3 },
    { sel: '.composer', band: 0.32, maxBand: 28, scale: 140, blur: 2.5 },
    { sel: '.card.dash-card', band: 0.14, maxBand: 26, scale: 150, blur: 3 },
    { sel: '.dash-stat', band: 0.26, maxBand: 28, scale: 160, blur: 2.5 },
    { sel: '.suggestion-card', band: 0.28, maxBand: 24, scale: 140, blur: 2.5 },
    { sel: '.dash-hero-actions .btn:not(.btn-primary), .dash-shortcut', band: 0.5, maxBand: 22, scale: 100, blur: 2 },
    // 其他页面
    { sel: '.subnav, .publishing-mode-bar', band: 0.5, maxBand: 22, scale: 100, blur: 3 },
    { sel: '.skill-modules, .trend-col, .publish-editor', band: 0.1, maxBand: 26, scale: 150, blur: 3 },
    { sel: '.account-card, .profile-summary, .profile-mode-note', band: 0.2, maxBand: 24, scale: 140, blur: 3 },
    // 设置面板：模糊要重，保证后面的字透不上来
    { sel: '.settings-panel', band: 0.05, maxBand: 26, scale: 170, blur: 44 },
    // 2026-12-03：折射覆盖更广。这两类容容易一屏好几十个（内容库的图卡、设置里的卡片），
    // 每个都开折射太贵（每个 3 次位移 + 模糊），用 limit 只给第一屏能看到的那一点开
    { sel: '.gcard', band: 0.12, maxBand: 22, scale: 130, blur: 2.5, limit: 12 },
    { sel: '.settings-overlay .board, .settings-overlay .local-agents, .settings-overlay .st-env .card, .settings-overlay .api-item', band: 0.08, maxBand: 22, scale: 140, blur: 3, limit: 10 }
  ];
  var MAX = 56, CA = 0.13, GAMMA = 1.35; // CA 从 0.08 提到 0.13：参考包里的色散做法换成叠加合成后，色调更强，配合更大的通道差才看得出来
  // MAX 从 40 提到 56：加了内容库和设置面板这两类选器后整体需要更多配额
  var defs = null, seq = 0, live = new Set();

  function ensureDefs() {
    if (defs && defs.isConnected) return defs;
    var svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('id', 'easel-liquid-defs');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('width', '0');
    svg.setAttribute('height', '0');
    svg.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none';
    defs = document.createElementNS(NS, 'defs');
    svg.appendChild(defs);
    document.body.appendChild(svg);
    return defs;
  }

  // 按圆角矩形的有向距离场生成位移图：中间不动（128 灰），越靠边缘越往里取样
  function makeMap(w, h, r, band) {
    var k = Math.min(1, 300 / Math.max(w, h));
    var cw = Math.max(8, Math.round(w * k)), ch = Math.max(8, Math.round(h * k));
    var c = document.createElement('canvas');
    c.width = cw; c.height = ch;
    var ctx = c.getContext('2d');
    var img = ctx.createImageData(cw, ch), d = img.data;
    var hw = w / 2, hh = h / 2;
    r = Math.min(r, hw, hh);
    for (var j = 0; j < ch; j++) {
      var y = (j + 0.5) / k;
      for (var i = 0; i < cw; i++) {
        var x = (i + 0.5) / k;
        var px = x - hw, py = y - hh;
        var qx = Math.abs(px) - (hw - r), qy = Math.abs(py) - (hh - r);
        var ox = Math.max(qx, 0), oy = Math.max(qy, 0);
        var sdf = Math.sqrt(ox * ox + oy * oy) + Math.min(Math.max(qx, qy), 0) - r;
        var depth = -sdf, dx = 0, dy = 0;
        if (depth < band) {
          var t = Math.min(1, Math.max(0, 1 - depth / band));
          var m = Math.pow(t, GAMMA);
          var nx, ny;
          if (qx > 0 && qy > 0) { var l = Math.sqrt(qx * qx + qy * qy) || 1; nx = qx / l; ny = qy / l; }
          else if (qx > qy) { nx = 1; ny = 0; } else { nx = 0; ny = 1; }
          nx *= (px < 0 ? -1 : 1); ny *= (py < 0 ? -1 : 1);
          dx = -nx * m; dy = -ny * m;
        }
        var o = (j * cw + i) * 4;
        d[o] = 128 + dx * 127; d[o + 1] = 128 + dy * 127; d[o + 2] = 128; d[o + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);
    return c.toDataURL('image/png');
  }

  function channel(scale, matrix, name) {
    return '<feDisplacementMap in="SourceGraphic" in2="map" scale="' + scale.toFixed(1) +
      '" xChannelSelector="R" yChannelSelector="G" result="d' + name + '"/>' +
      '<feColorMatrix in="d' + name + '" type="matrix" values="' + matrix + '" result="' + name + '"/>';
  }

  function build(el) {
    var cfg = el.__lgCfg;
    var w = el.offsetWidth, h = el.offsetHeight;
    if (w < 8 || h < 8) return;
    var key = w + 'x' + h;
    if (el.__lgKey === key) return;
    el.__lgKey = key;
    var r = parseFloat(getComputedStyle(el).borderTopLeftRadius) || 0;
    var band = Math.max(6, Math.min(cfg.maxBand, cfg.band * Math.min(w, h)));
    var url = makeMap(w, h, r, band);
    var id = el.__lgId || (el.__lgId = 'easel-lg-' + (++seq));
    var f = document.getElementById(id);
    if (!f) { f = document.createElementNS(NS, 'filter'); f.setAttribute('id', id); ensureDefs().appendChild(f); }
    f.setAttribute('x', '0'); f.setAttribute('y', '0');
    f.setAttribute('width', String(w)); f.setAttribute('height', String(h));
    f.setAttribute('filterUnits', 'userSpaceOnUse');
    f.setAttribute('color-interpolation-filters', 'sRGB');
    // 最大取样偏移 = scale/2，不能超过元素短边的一半左右，否则会取到元素外面去
    var s = Math.min(cfg.scale, 0.9 * Math.min(w, h));
    f.innerHTML =
      '<feImage href="' + url + '" x="0" y="0" width="' + w + '" height="' + h + '" preserveAspectRatio="none" result="map"/>' +
      channel(s, '1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0', 'r') +
      channel(s * (1 - CA), '0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0', 'g') +
      channel(s * (1 - 2 * CA), '0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0', 'b') +
      '<feComposite in="r" in2="g" operator="arithmetic" k2="1" k3="1" result="rg"/>' +
      '<feComposite in="rg" in2="b" operator="arithmetic" k2="1" k3="1"/>';
    var bf = 'url(#' + id + ') blur(' + cfg.blur + 'px) saturate(1.8) brightness(1.04)';
    el.style.setProperty('backdrop-filter', bf);
    el.style.setProperty('-webkit-backdrop-filter', bf);
    el.setAttribute('data-lg', 'refract');
  }

  var ro = new ResizeObserver(function (entries) {
    entries.forEach(function (e) { if (e.target.isConnected) build(e.target); });
  });

  function scan() {
    live.forEach(function (el) {
      if (!el.isConnected) {
        ro.unobserve(el); live.delete(el);
        var f = el.__lgId && document.getElementById(el.__lgId);
        if (f) f.remove();
      }
    });
    TARGETS.forEach(function (cfg) {
      // 有 limit 的选器只给前 N 个开折射（按 DOM 顺序，基本就是第一屏能看到的那些），其余的留空折射，glass.css 里的普通磨砂样式照样生效
      var nodes = document.querySelectorAll(cfg.sel), already = 0;
      nodes.forEach(function (el) { if (el.__lgCfg === cfg) already++; });
      for (var i = 0; i < nodes.length; i++) {
        if (live.size >= MAX) break;
        if (cfg.limit && already >= cfg.limit) break;
        var el = nodes[i];
        if (el.__lgCfg) continue;
        el.__lgCfg = cfg; live.add(el); ro.observe(el); build(el); already++;
      }
    });
  }

  var pending = false;
  function schedule() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(function () { pending = false; scan(); });
  }
  new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });

  // 高光跟着鼠标走，像光源照在玻璃上
  document.addEventListener('pointermove', function (e) {
    var el = e.target && e.target.closest && e.target.closest('[data-lg]');
    if (!el) return;
    var b = el.getBoundingClientRect();
    el.style.setProperty('--lg-x', (e.clientX - b.left) + 'px');
    el.style.setProperty('--lg-y', (e.clientY - b.top) + 'px');
  }, { passive: true });

  document.documentElement.setAttribute('data-liquid', 'on');
  window.__easelLiquid = { scan: scan, count: function () { return live.size; } };
  scan();
  return 'on:' + live.size;
})();
