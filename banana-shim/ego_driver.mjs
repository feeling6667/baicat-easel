// ego 侧执行器：由 ego_browser_bridge.py 写好任务文件后调用。
//   ego-browser nodejs -e "await import('file:///.../ego_driver.mjs')"
// 约定：异常一律写进 result_path（ok:false），不往终端抛。
//
// ego 的 node 环境是净白进程（readFile 的 path 参数为 undefined 时它就退出了，
// 说明 process.env 里的自定义变量拿不到），所以任务文件走固定路径 + 桥侧文件锁串行。
const fs = await import("node:fs/promises");
const nodePath = await import("node:path");
const os = await import("node:os");

const TASK_FILE = nodePath.join(os.tmpdir(), "ego-bridge-current.json");
const job = JSON.parse(await fs.readFile(TASK_FILE, "utf8"));
const writeResult = (obj) => fs.writeFile(job.result_path, JSON.stringify(obj, null, 1), "utf8");

// 在页面里装一次性钩子：把所有可能承载结果图的地址记下来。
const HOOK_SRC = String.raw`
(() => {
  if (window.__egoCatcher) { window.__egoCatcher.imgs = []; return true; }
  window.__egoCatcher = { imgs: [] };
  const push = (u) => {
    if (!u) return;
    try { window.__egoCatcher.imgs.push({ url: String(u), at: performance.now() }); } catch (e) {}
  };
  try {
    const o = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function (m, u) { push(u); return o.apply(this, arguments); };
  } catch (e) {}
  try {
    const f = window.fetch;
    window.fetch = function (u) { push(typeof u === "string" ? u : (u && u.url)); return f.apply(this, arguments); };
  } catch (e) {}
  try {
    new MutationObserver((recs) => {
      for (const r of recs) {
        for (const n of (r.addedNodes || [])) {
          if (!n || n.nodeType !== 1) continue;
          const take = (el) => {
            if (!el.tagName) return;
            if (el.tagName === "IMG") push(el.currentSrc || el.src);
            if (el.tagName === "VIDEO") push(el.currentSrc || el.src);
            if (el.querySelectorAll) el.querySelectorAll("img,video,source").forEach(take);
            try {
              const bg = getComputedStyle(el).backgroundImage;
              if (bg && bg.indexOf("url(") === 0) push(bg.slice(5, -2).replace(/^["']|["']$/g, ""));
            } catch (e) {}
          };
          take(n);
        }
        if (r.type === "attributes" && r.target && r.target.tagName === "IMG") {
          push(r.target.currentSrc || r.target.src);
        }
      }
    }).observe(document.documentElement, {
      childList: true, subtree: true, attributes: true, attributeFilter: ["src", "style"],
    });
  } catch (e) {}
  return true;
})()`;

function blockUrl(u) {
  // favicon / logo / avatar / svg 一律不要；recaptcha 的九宫格挑战图会被误判成结果图，
  // 也必须挡掉（那是 bframe 里的方块图，URL 上带 recaptcha 或 google）。
  return /(recaptcha|gstatic|hcaptcha|turnstile|challenges\.cloudflare|arkose|favicon|sprite|logo|avatar|emoji|\.svg|rive\/)/i
    .test(u);
}

// 结果图的真身：arena 把生成结果放在 R2 上，URL 是
//   https://messages-prod.<hash>.r2.cloudflarestorage.com/<conv>/<ts>-<id>.png?X-Amz-...
// blob: 和 data:image 是前端预览/本地合成；其余 URL 里含 image|artifact|output 的也收。
function wantUrl(u) {
  if (!u) return false;
  if (blockUrl(u)) return false;
  if (/^data:image\/(png|jpe?g|webp)/i.test(u)) return true;
  if (u.startsWith("blob:")) return true;
  if (/\.(png|jpe?g|webp)(\?|$)/i.test(u)) return true;
  if (/(image|img|artifact|result|output|r2\.cloudflarestorage)/i.test(u)) return true;
  return false;
}

async function generate(page, job) {
  const delay = (ms) => page.waitForTimeout(ms);
  const log = [];
  const note = (m) => log.push(new Date().toISOString().slice(11, 19) + " " + m);
  const cap = (job.timeout_ms || 240000) + 30000;

  // 1) 定位输入框
  const box = job.prompt_selector || "textarea[name=message]";
  const boxCount = await page.evaluate((s) => document.querySelectorAll(s).length, box);
  if (!boxCount) {
    return { status: "no_box", log, detail: (await page.url()) };
  }
  note("输入框 " + box);

  // 2) 先装抓图钩子，再填提示词和提交
  await page.evaluate(HOOK_SRC);

  await page.click(box);
  await page.fill(box, "");
  try {
    await page.keyboard.insertText(job.prompt, { timeout: 8000 });
  } catch (e) {
    await page.fill(box, job.prompt);
  }
  await delay(250);

  // 3) 参考图（可选）：走页面的 input[type=file]
  const refImgs = job.images || [];
  if (refImgs.length) {
    const dir = job.shot_dir + "/ref";
    await fs.mkdir(dir, { recursive: true });
    const files = [];
    for (let i = 0; i < refImgs.length; i++) {
      const p = dir + "/ref-" + job.round_tag + "-" + i + ".png";
      await fs.writeFile(p, Buffer.from(refImgs[i], "base64"));
      files.push(p);
    }
    try {
      await page.setInputFiles("input[type=file]", files);
      note("参考图已挂 " + files.length + " 张");
      await delay(2500);
    } catch (e) {
      note("参考图挂载失败 " + String(e).slice(0, 120));
    }
  }

  // 4) 提交：优先点发送按钮，没有就回车
  let sent = false;
  for (const sel of (job.send_selectors || [])) {
    const n = await page.evaluate((s) => {
      const el = document.querySelector(s);
      if (!el) return 0;
      const r = el.getBoundingClientRect();
      return (r.width > 2 && r.height > 2) ? 1 : 0;
    }, sel);
    if (n) {
      try {
        await page.click(sel, { timeout: 6000 });
        sent = true;
        note("点击发送 " + sel);
        break;
      } catch (e) { /* 换下一个 */ }
    }
  }
  if (!sent) {
    await page.keyboard.press("Enter");
    note("回车发送");
  }

  // 5) 轮询：抓图 + 拦截 / 上游错误 / 验证码
  //    完成条件用"画面里真的有新的大图"，不依赖 Edit 按钮 —— 实测出图后那段
  //    "Generating image..." 文案还会挂一会儿，只看文案会误判成还在等。
  const refSet = new Set((job.ref_hashes || []));
  const genMarks = (job.generating_markers || []).map((m) => m.toLowerCase());
  const seenBefore = await page.evaluate(() => Array.from(document.querySelectorAll("img"))
    .map((i) => i.currentSrc || i.src).filter(Boolean));
  const beforeSet = new Set(seenBefore);
  let idle = 0;
  let best = 0;
  let status = "timeout";
  let marker = null;
  let detail = "";
  const started = Date.now();
  while (Date.now() - started < cap) {
    await delay(2500);
    const st = await page.evaluate(() => {
      const txt = document.body ? document.body.innerText : "";
      const big = [];
      document.querySelectorAll("img").forEach((im) => {
        const r = im.getBoundingClientRect();
        const u = im.currentSrc || im.src || "";
        if (u && r.width >= 260 && r.height >= 260) big.push(u);
      });
      const vw = window.innerWidth, vh = window.innerHeight;
      let visCap = null;
      for (const f of document.querySelectorAll("iframe")) {
        const src = (f.src || "").toLowerCase();
        if (!(src.includes("recaptcha") || src.includes("hcaptcha") || src.includes("turnstile"))) continue;
        const b = f.getBoundingClientRect();
        if (b.y > -50 && b.y < vh && b.x > -50 && b.x < vw && b.width >= 250 && b.height >= 120) {
          visCap = "iframe:" + src.slice(0, 60);
          break;
        }
      }
      return { txt, low: txt.toLowerCase(), big, n: big.length, visCap };
    });
    const low = st.low;
    const base = (job.baseline || "").toLowerCase();
    const fresh = (list) => (list || []).find(
      (m) => low.includes(m.toLowerCase()) && !base.includes(m.toLowerCase()));

    const capHit = st.visCap || fresh(job.captcha_markers);
    if (capHit) { status = "captcha"; marker = capHit; detail = st.txt.slice(-500); break; }

    const vio = fresh(job.violation_markers);
    if (vio) { status = "violation"; marker = vio; detail = st.txt.slice(-500); break; }

    const up = fresh(job.upstream_markers);
    if (up) { status = "upstream"; marker = up; detail = st.txt.slice(-500); break; }

    const generating = genMarks.some((m) => low.includes(m));
    const newBig = st.big.filter((u) => !beforeSet.has(u));
    if (newBig.length > best) { best = newBig.length; idle = 0; } else if (newBig.length > 0) { idle += 1; }
    if (newBig.length && !generating) { status = "ok"; break; }
    // 兜底：新图已出现且稳定 4 轮没再变，就当完成
    if (best > 0 && idle >= 4) { status = "ok"; break; }
    note("轮询 big=" + st.n + " new=" + newBig.length + " generating=" + generating);
  }
  note("轮询结束 status=" + status);

  // 6) 收地址：浏览器里 fetch 被 CORS 挡住（R2 桶不给 arena 开跨域读），
  //    但把 URL 原样交给宿主用普通 HTTP 去下就行 —— 签名在 query 里，属于预签名 URL，
  //    不需要 cookie。所以这里只负责把候选地址和 DOM 上的实际显示尺寸交回去。
  const urls = await page.evaluate(() => (window.__egoCatcher.imgs || []).map((x) => x.url));
  const domRows = await page.evaluate(() => {
    const out = [];
    document.querySelectorAll("img").forEach((im) => {
      const r = im.getBoundingClientRect();
      const u = im.currentSrc || im.src || "";
      if (u && r.width >= 260 && r.height >= 260) out.push({ u, w: Math.round(r.width), h: Math.round(r.height) });
    });
    return out;
  });
  const newDomUrls = domRows.map((x) => x.u).filter((u) => !beforeSet.has(u)).reverse();
  const newHookUrls = urls.filter((u) => !beforeSet.has(u)).reverse();
  const uniq = [];
  for (const u of newDomUrls.concat(newHookUrls)) {
    if (!wantUrl(u) || uniq.includes(u)) continue;
    uniq.push(u);
  }
  note("候选地址 " + uniq.length + " 条（DOM新图 " + newDomUrls.length + " + 网络新图 " + newHookUrls.length + "）");

  return {
    status, marker, detail, log,
    images: [],
    candidates: uniq.slice(-14).map((u) => {
      const hit = domRows.find((x) => x.u === u);
      return { url: u, w: hit ? hit.w : 0, h: hit ? hit.h : 0 };
    }),
  };
}

async function main() {
  const task = await taskSpace(job.space);
  const page = task.page(job.page);
  const op = job.op;

  // task_mode=release：干完这一票就把标签页交还给用户（真人可以直接接手过验证码、
  // 看结果）；run：留在 Agent 名下继续下一步。收工动作放在 finally，异常路径也生效。
  try {
    await runOp(task, page, op);
  } finally {
    if (job.task_mode === "release") {
      try { await task.release(job.page); } catch (e) { /* 已经交还就忽略 */ }
    } else if (job.task_mode === "finish") {
      try { await task.finish({ keep: [] }); } catch (e) { /* 同上 */ }
    }
  }
}

async function runOp(task, page, op) {
  if (op === "ping") {
    return writeResult({ ok: true, op, spaceId: task.spaceId, url: await page.url(),
                         title: await page.title() });
  }
  if (op === "goto") {
    await page.goto(job.url);
    await page.waitForLoadState("domcontentloaded").catch(() => {});
    return writeResult({ ok: true, op, url: await page.url(), title: await page.title() });
  }
  if (op === "snapshot") {
    const snap = await page.snapshot(job.scope ? { scope: job.scope } : undefined);
    return writeResult({ ok: true, op, snapshot: String(snap) });
  }
  if (op === "text") {
    const text = await page.evaluate(() => (document.body ? document.body.innerText : ""));
    return writeResult({ ok: true, op, text });
  }
  if (op === "screenshot") {
    const p = await page.screenshot({ path: job.path, fullPage: !!job.full_page });
    return writeResult({ ok: true, op, path: p });
  }
  if (op === "visible") {
    const found = await page.evaluate((selectors) => {
      for (const sel of selectors) {
        let els = [];
        try { els = Array.from(document.querySelectorAll(sel)); } catch (e) { continue; }
        const ok = els.find((el) => {
          const r = el.getBoundingClientRect();
          if (r.width < 2 || r.height < 2) return false;
          const st = getComputedStyle(el);
          if (st.visibility === "hidden" || st.display === "none") return false;
          if (Number(st.opacity) < 0.05) return false;
          return !el.disabled;
        });
        if (ok) return sel;
      }
      return null;
    }, job.selectors);
    return writeResult({ ok: true, op, hit: found });
  }
  if (op === "evaluate") {
    // SDK 规定：字符串表达式不收第二个参数，页面里也跨不了脚手架。
    // 所以把源码和参数内联成一条无参表达式（IIFE）。
    const src =
      "(() => { const __arg = " + JSON.stringify(job.arg === undefined ? null : job.arg) + ";\n" +
      "const __fn = " + job.script + ";\n" +
      (job.script_is_fn === false
        ? "__fn;\n"
        : "return typeof __fn === 'function' ? __fn(__arg) : __fn;\n") +
      "})()";
    const val = await page.evaluate(src);
    return writeResult({ ok: true, op, value: val === undefined ? null : val });
  }
  if (op === "generate") {
    const out = await generate(page, job);
    return writeResult(Object.assign({ ok: true, op }, out));
  }
  if (op === "finish") {
    await task.finish({ keep: job.keep || [] });
    return writeResult({ ok: true, op });
  }
  throw new Error("unknown op " + op);
}

try {
  await main();
} catch (err) {
  await writeResult({ ok: false, op: job.op, error: String((err && err.stack) || err) });
}
