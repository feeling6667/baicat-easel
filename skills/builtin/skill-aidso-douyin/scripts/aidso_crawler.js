// aidso_crawler.js —— AIDSO 抖音「低粉爆款」榜单采集器（EASEL 技能版）
// 用法：
//   node aidso_crawler.js                     抓全量（站点公开上限 2000 条），输出到本脚本目录
//   node aidso_crawler.js --limit 300         只抓前 300 条
//   node aidso_crawler.js --out "D:\某目录"   指定输出目录（不存在会自动建）
//   node aidso_crawler.js --limit 300 --out "..."   可组合
// 产物：输出目录下 抖音低粉爆款榜_<YYYYMMDD>.csv / .json
// 原理：
//   · 站点接口带签名（ts + he + sign），签名算法在站点自己的 JS 里；
//     本脚本打开页面、调用页面自带的 window.sh / window.he 现签每一页，避免签名过期。
//   · 榜单全量 2000 条未登录即可获取；页面底部"立即登录查看更多"只是前端遮罩。
//   · 每页间隔 0.9 秒，全量约 2 分钟；抓完自动停，不无限翻页。
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');

// —— 参数解析 ——
function argOf(name, def) {
  const i = process.argv.indexOf(name);
  if (i >= 0 && process.argv[i + 1] !== undefined) return process.argv[i + 1];
  const eq = process.argv.find(a => a.startsWith(name + '='));
  if (eq) return eq.slice(name.length + 1);
  return def;
}
// 兼容旧写法：第一个非 -- 参数当成条数
let legacyLimit = null;
for (let i = 2; i < process.argv.length; i++) {
  const a = process.argv[i];
  if (!a.startsWith('--')) { if (prevIsValue(i)) continue; legacyLimit = a; break; }
}
function prevIsValue(i) {
  const p = process.argv[i - 1];
  return p === '--out' || p === '--limit';
}
const LIMIT = Number(argOf('--limit', legacyLimit || 2000)) || 2000;
const OUT_ARG = argOf('--out', null);

// —— Chrome 探测（可按 CHROME_PATH 覆盖）——
function findChrome() {
  if (process.env.CHROME_PATH && fs.existsSync(process.env.CHROME_PATH)) return process.env.CHROME_PATH;
  const cands = [
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    path.join(os.homedir(), 'AppData\\Local\\Google\\Chrome\\Application\\chrome.exe'),
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  ];
  for (const c of cands) { try { if (fs.existsSync(c)) return c; } catch (e) {} }
  return cands[0];
}
const CHROME = findChrome();
const PORT = Number(process.env.CDP_PORT || 9333);
const PAGE_URL = 'https://dso.aidso.com/DouyinTopic/lowPowderPop';
const API = 'https://api.aidso.com/dso/api/video_library/search/low_fans_hig';

const OUT = OUT_ARG ? path.resolve(OUT_ARG) : __dirname;
try { fs.mkdirSync(OUT, { recursive: true }); } catch (e) {}

const log = (...a) => console.log('[采集]', ...a);
const sleep = ms => new Promise(r => setTimeout(r, ms));

function httpJson(p) {
  return new Promise((resolve, reject) => {
    http.get({ host: '127.0.0.1', port: PORT, path: p }, res => {
      let b = ''; res.on('data', d => b += d);
      res.on('end', () => { try { resolve(JSON.parse(b)); } catch (e) { reject(e); } });
    }).on('error', reject);
  });
}

const INJECT = `
window.__sig = function (fullUrl) {
  var n = (new Date().getTime() + 1 * sessionStorage.getItem('diffDate')) || 0;
  var o = fullUrl.split('https://api.aidso.com')[1] || '';
  return { ts: n, he: window.he('dt'), sign: window.sh(o + n) };
};
window.__fetchPage = function (pageNo, pageSize) {
  return new Promise(function (resolve) {
    var body = JSON.stringify({ page_no: pageNo, page_size: pageSize,
      orders: [{ column: 'good_count', asc: false }],
      params_data: { type: 2, low_fans_hot_rank: true } });
    var base = '${API}';
    var sig = window.__sig(base);
    var url = base + '?ts=' + sig.ts + '&he=' + encodeURIComponent(sig.he) + '&sign=' + sig.sign;
    var x = new XMLHttpRequest();
    x.open('POST', url, true);
    x.setRequestHeader('Content-Type', 'application/json');
    x.setRequestHeader('d-t', String(sig.ts));
    x.setRequestHeader('dcc-v', '1.0');
    x.setRequestHeader('dcc-href', location.href);
    x.onload = function () {
      try { resolve(JSON.parse(x.responseText)); }
      catch (e) { resolve({ code: -1, msg: 'parse error: ' + x.responseText.slice(0, 100) }); }
    };
    x.onerror = function () { resolve({ code: -2, msg: 'network error' }); };
    x.send(body);
  });
};
window.__run = async function (target) {
  var all = [], seen = {}, totalPage = 999, totalRecord = 0, lastErr = '';
  window.__all = all; window.__seen = seen;
  for (var p = 1; p <= totalPage; p++) {
    var ok = false, tries = 0;
    while (!ok && tries < 3) {
      tries++;
      var j = await window.__fetchPage(p, 20);
      if (j && j.code === 200) { ok = true;
        var d = j.data || {};
        totalPage = Math.min(d.total_page || 1, 100);
        totalRecord = d.total_record || 0;
        (d.result || []).forEach(function (x) { if (x && x.video_id && !seen[x.video_id]) { seen[x.video_id] = 1; all.push(x); } });
      } else {
        lastErr = 'page' + p + ' try' + tries + ' code=' + (j && j.code) + ' msg=' + (j && j.msg);
        await new Promise(function (r) { setTimeout(r, 2000); });
      }
    }
    window.__progress = { page: p, got: all.length, total: totalRecord || 2000 };
    if (all.length >= target || (totalRecord && all.length >= totalRecord)) break;
    await new Promise(function (r) { setTimeout(r, 900); });
  }
  return { rows: all, totalRecord: totalRecord || all.length, totalPage: totalPage, err: lastErr };
};
'ready'`;

// —— 字段清洗 ——
const num = v => (v === null || v === undefined || v === '' ? 0 : Number(v) || 0);
const short = n => {
  const v = num(n);
  if (v >= 1e8) return (v / 1e8).toFixed(1) + '亿';
  if (v >= 1e4) return (v / 1e4).toFixed(1) + 'w';
  return String(v);
};
const pad = n => String(n).padStart(2, '0');
function fullTime(v) {
  if (v === null || v === undefined || v === '') return '';
  let ms = num(v);
  if (ms < 1e11) ms = ms * 1000;
  const d = new Date(ms);
  if (isNaN(d.getTime())) return '';
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
}
const tagsOf = x => (Array.isArray(x.hash_tag_list) ? x.hash_tag_list : [])
  .map(t => (typeof t === 'string' ? t : (t && (t.hash_tag_name || t.name)) || '')).filter(Boolean).join(' | ');

function toTable(rows) {
  return rows.map((x, i) => ({
    排名: i + 1,
    视频标题: String(x.video_desc || '').replace(/\s+/g, ' ').trim(),
    作者: String(x.user_nick_name || '').trim(),
    粉丝数: short(x.total_follower_count),
    粉丝数_原始: num(x.total_follower_count),
    点赞数: short(x.good_count), 点赞数_原始: num(x.good_count),
    评论数: short(x.comment_count), 评论数_原始: num(x.comment_count),
    分享数: short(x.share_count), 分享数_原始: num(x.share_count),
    收藏数: short(x.collect_count), 收藏数_原始: num(x.collect_count),
    发布时间: fullTime(x.create_time_milli || x.create_time),
    时长秒: x.duration ? +(num(x.duration) / 1000).toFixed(1) : '',
    话题标签: tagsOf(x),
    相关词: x.relation_word || '',
    视频评分: x.video_score || '',
    视频标签: x.video_tag || '',
    视频链接: x.share_url || x.video_url || '',
    作者主页: x.user_id ? 'https://www.douyin.com/user/' + x.user_id : '',
    作者ID: x.user_id || '',
    视频ID: x.video_id || '',
    数据更新时间: fullTime(x.last_update_time)
  }));
}
function toCsv(list) {
  const head = Object.keys(list[0] || {});
  const esc = v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
  return '\uFEFF' + head.join(',') + '\r\n' + list.map(r => head.map(k => esc(r[k])).join(',')).join('\r\n');
}

(async () => {
  if (!CHROME || !fs.existsSync(CHROME)) {
    console.error('[采集] 失败：没找到 Chrome/Edge，请设置环境变量 CHROME_PATH 指向浏览器 exe。');
    process.exit(1);
  }
  log('浏览器：' + CHROME);
  log('输出目录：' + OUT);
  const profileDir = path.join(os.tmpdir(), 'aidso-chrome-' + PORT + '-' + Date.now());
  const chrome = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-sandbox', '--window-size=1600,1000',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + profileDir, PAGE_URL], { stdio: 'ignore' });

  let ws = null;
  try {
    let list = null;
    for (let i = 0; i < 90; i++) { try { list = await httpJson('/json/list'); if (list && list.length) break; } catch (e) {} await sleep(300); }
    if (!list) throw new Error('浏览器没起来（调试端口未就绪）');
    const target = list.find(t => t.type === 'page');
    ws = new WebSocket(target.webSocketDebuggerUrl);
    let id = 0; const pending = new Map();
    const send = (m, p) => new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method: m, params: p || {} })); });
    ws.addEventListener('message', ev => { const m = JSON.parse(ev.data); if (m.id && pending.has(m.id)) { pending.get(m.id)(m.result); pending.delete(m.id); } });
    await new Promise(r => ws.addEventListener('open', r));
    await send('Runtime.enable');
    log('等待页面加载与签名函数就绪…');
    let ok = false;
    for (let i = 0; i < 45; i++) { await sleep(1000); const r = await send('Runtime.evaluate', { expression: 'typeof window.sh', returnByValue: true }); if (r.result && r.result.value === 'function') { ok = true; break; } }
    if (!ok) throw new Error('页面签名函数没加载出来（可能网络不通或被风控拦截）');

    await send('Runtime.evaluate', { expression: INJECT, returnByValue: true });
    log('开始采集，目标', LIMIT, '条…');
    const timer = setInterval(async () => {
      const r = await send('Runtime.evaluate', { expression: 'JSON.stringify(window.__progress||{})', returnByValue: true });
      try { const p = JSON.parse(r.result.value); if (p.page) log('第 ' + p.page + ' 页 / 已取 ' + p.got + ' 条 / 站点共 ' + p.total + ' 条'); } catch (e) {}
    }, 10000);

    const res = await send('Runtime.evaluate', { expression: '(async()=>JSON.stringify(await window.__run(' + LIMIT + ')))()', returnByValue: true, awaitPromise: true });
    clearInterval(timer);
    if (res.exceptionDetails) throw new Error(JSON.stringify(res.exceptionDetails).slice(0, 300));
    let obj = JSON.parse(res.result.value || '{}');
    let rows = obj.rows || [];
    if (!rows.length) throw new Error('一条都没取到，站点可能改版或网络异常');

    // 补齐：若条数少于站点总量，再单独重扫一遍，只补缺失的
    if (obj.totalRecord && rows.length < Math.min(LIMIT, obj.totalRecord)) {
      log('首轮 ' + rows.length + ' 条，比总量少，开始补扫…');
      await send('Runtime.evaluate', { expression: 'window.__retryRun = async function(total){ var seen={}, all=[]; for(var p=1;p<=100;p++){ var ok=false,t=0; while(!ok&&t<3){t++; var j=await window.__fetchPage(p,20); if(j&&j.code===200){ok=true;(j.data.result||[]).forEach(function(x){ if(x&&x.video_id&&!seen[x.video_id]){seen[x.video_id]=1;all.push(x);} });}else{await new Promise(function(r){setTimeout(r,2000);});} } await new Promise(function(r){setTimeout(r,900);}); } return JSON.stringify(all); }; "ready"', returnByValue: true });
      const res2 = await send('Runtime.evaluate', { expression: '(async()=>await window.__retryRun())()', returnByValue: true, awaitPromise: true });
      const rows2 = JSON.parse(res2.result.value || '[]');
      if (rows2.length > rows.length) { rows = rows2; obj.totalRecord = Math.max(obj.totalRecord, rows2.length); }
      log('补扫后共 ' + rows.length + ' 条');
    }

    const tag = new Date().toISOString().slice(0, 10).replace(/-/g, '');
    const table = toTable(rows.slice(0, LIMIT));
    const f1 = path.join(OUT, '抖音低粉爆款榜_' + tag + '.csv');
    const f2 = path.join(OUT, '抖音低粉爆款榜_' + tag + '.json');
    fs.writeFileSync(f1, toCsv(table), 'utf8');
    fs.writeFileSync(f2, JSON.stringify(table, null, 2), 'utf8');
    log('完成：' + table.length + ' 条（站点总量 ' + obj.totalRecord + '，共 ' + obj.totalPage + ' 页）');
    log('CSV：' + f1);
    log('JSON：' + f2);
    log('样例：' + table.slice(0, 3).map(r => r.作者 + '(' + r.粉丝数 + '粉/赞' + r.点赞数 + ')' + ' ' + r.发布时间).join('；'));
    // 机器可读的最后一行，方便 EASEL agent 解析
    console.log('RESULT_JSON:' + JSON.stringify({ count: table.length, total_record: obj.totalRecord, csv: f1, json: f2 }));
  } catch (e) {
    console.error('[采集] 失败：' + e.message);
    process.exitCode = 2;
  } finally {
    try { ws && ws.close(); } catch (e) {}
    try { chrome.kill(); } catch (e) {}
    try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch (e) {}
  }
})();
