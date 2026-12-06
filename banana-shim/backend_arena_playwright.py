# -*- coding: utf-8 -*-
r"""arena.ai 后端: 用 Playwright 驱动网页, 把提示词投进去, 把图捞回来。

为什么走网页而不是抓 API: arena.ai 挂在 Cloudflare 后面, cf_clearance cookie 绑定
IP + UA, Python 裸重放必然失效; 真浏览器天然绕开这一层, 也不用管 token 刷新。

三个必须守住的点(都是踩过坑的):
  1. 重建浏览器前必须 pw.stop() 旧的 Playwright 实例 —— 否则同一线程起第二个事件
     循环, 报 "Sync API inside the asyncio loop", 之后整个后端永久失效。
  2. 页面离开预期状态(窗口被关/掉登录/导航走)要能自愈: 先重载, 再整体重建。
  3. arena 弹条款拦截时要立刻报错, 不能傻等超时 —— 否则只看到"等图超时", 真相全丢。

自检:   ..\.venv\Scripts\python.exe backend_arena.py
测试:   ..\.venv\Scripts\python.exe backend_arena.py --test "a red apple"
"""

import base64
import hashlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import browser_driver as bd  # noqa: E402

NAME = "arena"
MODELS = ["gpt-image-2.5-sunburst", "arena"]
URL = os.environ.get("ARENA_URL",
                     "https://arena.ai/image/direct?model_a=gpt-image-2.5-sunburst")
DEBUG = HERE / "debug"

PROMPT_SELECTORS = [
    "textarea[placeholder*='Describe the image']",
    "textarea[placeholder]",
    "div[contenteditable='true']",
    "textarea",
]

SEND_SELECTORS = [
    "button[aria-label='Send message']",
    "button[aria-label*='Send']",
    "button[aria-label*='发送']",
    "button[title*='Send']",
]
# 2026-10-23: 原来还有一条 "button[type='submit']" 兜底, 结果 arena 侧栏那个
# "Toggle Sidebar" 也是 submit(16x900), 兜底选中它 -> Locator.click 30s 超时,
# 整页 4 个候选模型 x 3 尺寸全废。发送按钮只认 aria-label, 不再用 type=submit。

AVATAR_HINTS = ("/images/avatars/", "avatar", "logo")

# arena / 上游模型的拦截文案。命中即立刻失败, 不进超时循环。
VIOLATION_MARKERS = [
    # 2026-10-23: arena 中文界面只显示中文提示, 原表全是英文 -> 中文拦截一路走到
    # 240s 超时, 真相全丢。中文串必须同时命中。
    "违反了我们的使用条款",
    "违反我们的使用条款",
    "内容违反了使用条款",
    "此内容违反",
    "violates our terms of use",
    "violates our terms",
    "violates our usage polic",
    "violates our polic",
    "against our polic",
    "content polic",
    "may violate",
]

# 人机验证: arena 被风控时会弹 reCAPTCHA, 此时不会出图, 必须立刻报错而不是空等。
# 2026-10-23 修正: arena 用隐形 reCAPTCHA, 页面常驻一个 badge iframe
# (recaptcha/api2/anchor), 那不是挑战。之前按 "有 recaptcha iframe" 就报错,
# 结果每次生成都误报人机验证, 其实页面好好的。只认真正弹出来的挑战框。
CAPTCHA_SELECTOR = ",".join([
    "iframe[src*='recaptcha'][src*='bframe']",
    "iframe[title*='recaptcha challenge']",
    "iframe[src*='hcaptcha'][src*='challenge']",
    "iframe[src*='challenges.cloudflare']",
    "iframe[src*='arkose']",
    "#challenge-form",
])

# 上游生成失败(非条款拦截): 也要立刻失败, 否则干等 240s 超时, 真相全丢。
# arena 对这种情况显示 "Something went wrong with this response, please try again."
UPSTREAM_ERROR_MARKERS = [
    # 2026-10-23: arena 中文界面报错是中文, 原来只有英文串 -> 上游失败要干等 240s。
    "生成响应时出错",
    "生成时出错",
    "生成出错",
    "something went wrong with this response",
    "please try again",
    "failed to generate",
]

_PW = None
_CTX = None
_PAGE = None
_CATCHER = None


def _get_catcher(page):
    """全局单例 ImageCatcher。

    2026-10-23 关键: 以前每次 generate 都 new 一个 ImageCatcher, 而 page.on("response")
    的监听器永远不会被移除。跑几轮之后页面上挂着几十个监听器, 每个都在同步调
    resp.body(), 把页面和网络拖死 —— 表现是 arena 报「生成响应时出错」, 而同样
    的提示词手动在浏览器里点发送却正常。
    """
    global _CATCHER
    if _CATCHER is None or getattr(_CATCHER, "page", None) is not page:
        _CATCHER = bd.ImageCatcher(page, min_bytes=20000)
    return _CATCHER


# ---------- 浏览器生命周期 ----------

def _teardown() -> None:
    """拆掉上下文 + Playwright 实例。stop() 是关键, 漏了就会毒化整个进程。"""
    global _PW, _CTX, _PAGE
    try:
        if _CTX is not None:
            _CTX.close()
    except Exception:
        pass
    try:
        if _PW is not None:
            _PW.stop()
    except Exception:
        pass
    _CTX = None
    _PAGE = None
    _PW = None
    global _CATCHER
    _CATCHER = None


def _boot():
    global _PW, _CTX, _PAGE
    from playwright.sync_api import sync_playwright
    _PW = sync_playwright().start()
    _CTX = bd.launch(_PW, "arena")
    # 持久化 profile 会恢复上次的标签页。必须开新页 + 关掉旧的, 否则拿到的是上一轮
    # 会话: 里面的旧图会污染 before 快照, 新图被判成"已存在"而漏抓。
    _PAGE = _CTX.new_page()
    for other in list(_CTX.pages):
        if other is not _PAGE:
            try:
                other.close()
            except Exception:
                pass
    _PAGE.goto(URL, wait_until="domcontentloaded", timeout=90000)
    _PAGE.wait_for_timeout(4000)
    return _PAGE


def _prompt_box(page):
    box, sel = bd.first_visible(page, PROMPT_SELECTORS)
    return box, sel


def _ensure_page():
    """拿到一个可用的页面。快路径直接复用; 不行就先重载, 再不行整体重建。"""
    global _PAGE
    if _PAGE is not None:
        try:
            if not _PAGE.is_closed() and _prompt_box(_PAGE)[0] is not None:
                return _PAGE
        except Exception:
            pass
        # 2026-10-23: 这里原来会 goto 重新导航, 和"每次 goto"一样会把风控喂凶,
        # 已去掉。页面状态不对就直接重建浏览器。
    _teardown()
    return _boot()


def close() -> None:
    _teardown()


# ---------- 取图 ----------

def _img_srcs(page):
    try:
        return page.evaluate(
            "() => Array.from(document.querySelectorAll('img'))"
            ".map(e => e.currentSrc || e.src || '').filter(Boolean)")
    except Exception:
        return []


def _dom_big_images(page):
    """收集页面上所有可见的大图: img 元素 + CSS background-image。

    2026-10-23: arena 有时把生成结果放在 background-image 或 blob 上,
    document.querySelectorAll('img') 抓不到; 结果图明明已经在页面上了,
    程序却一直等到 240s 超时。这条 DOM 兜底不依赖网络响应。
    """
    try:
        return page.evaluate("""() => {
          const out = [];
          const push = (src, r) => {
            if (!src) return;
            if (r.width >= 300 && r.height >= 300) {
              out.push({src: src, w: Math.round(r.width), h: Math.round(r.height)});
            }
          };
          document.querySelectorAll('img').forEach(im => {
            push(im.currentSrc || im.src, im.getBoundingClientRect());
          });
          document.querySelectorAll('div,figure,section,a,span').forEach(el => {
            const bg = getComputedStyle(el).backgroundImage;
            if (bg && bg.indexOf('url(') === 0) {
              push(bg.slice(5, -2).replace(/^["']|["']$/g, ''), el.getBoundingClientRect());
            }
          });
          return out;
        }""")
    except Exception:
        return []


# 生成完成的标志: arena 出图后图片下方会出现"编辑"按钮, 并且"正在生成"消失。
DONE_TEXTS = ("编辑", "Edit")


def _is_result(src: str) -> bool:
    low = src.lower()
    if any(h in low for h in AVATAR_HINTS):
        return False
    return low.startswith("data:image") or low.startswith("blob:") or low.startswith("http")


def _bytes_from_src(page, src: str):
    if src.startswith("data:"):
        return base64.b64decode(src.split(",", 1)[1])
    if src.startswith("blob:"):
        b64 = page.evaluate(
            "async (u) => { const r = await fetch(u); const b = await r.arrayBuffer();"
            " const bytes = new Uint8Array(b); let s = ''; const c = 0x8000;"
            " for (let i = 0; i < bytes.length; i += c) {"
            " s += String.fromCharCode.apply(null, bytes.subarray(i, i + c)); }"
            " return btoa(s); }", src)
        return base64.b64decode(b64)
    return page.request.get(src).body()


# ---------- 拦截检测 ----------

def _body_text(page) -> str:
    try:
        return page.inner_text("body") or ""
    except Exception:
        return ""


def _violation(page):
    """返回命中的拦截标记; 没有则 None。"""
    low = _body_text(page).lower()
    for marker in VIOLATION_MARKERS:
        if marker in low:
            return marker
    return None


def _captcha(page):
    """页面是否真的弹出了人机验证挑战框。

    隐形 reCAPTCHA 的 badge iframe 常驻页面, 且尺寸很小(约 256x60 的浮动图标),
    不能当成挑战。挑战框(bframe)弹出时是一块 300x400 量级的可见面板, 用它判断。
    """
    try:
        loc = page.locator(CAPTCHA_SELECTOR)
        n = loc.count()
    except Exception:
        return False
    rows = []
    hit = False
    for i in range(n):
        try:
            el = loc.nth(i)
            box = el.bounding_box()
            src = (el.get_attribute("src") or "")[:90]
        except Exception:
            continue
        if box:
            w = box.get("width", 0)
            h = box.get("height", 0)
            x = box.get("x", 0)
            y = box.get("y", 0)
            rows.append("%dx%d @%.0f,%.0f %s" % (w, h, x, y, src))
            # 2026-10-27: reCAPTCHA Enterprise 未激活时会把 bframe 停在屏幕外 (如 y=-9999)。
            # 只有尺寸够大且处于可视屏幕内 (x > -50 且 y > -50) 才是真正弹出的验证框。
            if w >= 250 and h >= 200 and x > -50 and y > -50:
                hit = True
    try:
        (DEBUG / "iframes.txt").write_text("hit=%s\n" % hit + "\n".join(rows), encoding="utf-8")
    except Exception:
        pass
    return hit


def _captcha_frame(page):
    """找到 reCAPTCHA 的 anchor 帧(里面是那个复选框)。"""
    try:
        frames = list(page.frames)
    except Exception:
        return None
    for f in frames:
        u = (f.url or "").lower()
        if "recaptcha" in u and "anchor" in u:
            return f
    for f in frames:
        u = (f.url or "").lower()
        if "recaptcha" in u or "hcaptcha" in u:
            return f
    return None


def _try_pass_captcha(page) -> bool:
    """试着点掉 reCAPTCHA 复选框。过了返回 True。

    风险分低时点一下直接给绿勾; 风险分高会弹图块挑战, 那种必须人工。
    """
    f = _captcha_frame(page)
    if f is None:
        return False
    for sel in ("#recursiveAnchor", "div.recaptcha-checkbox-border", "[role='checkbox']"):
        try:
            el = f.locator(sel).first
            if el.count() == 0:
                continue
            el.click(timeout=4000, force=True)
            page.wait_for_timeout(3500)
            if not _captcha(page):
                return True
        except Exception:
            continue
    try:
        page.wait_for_timeout(1500)
    except Exception:
        pass
    return not _captcha(page)


def _front(page) -> None:
    """把自动化那个 Chrome 窗口提到最前。验证要人点, 藏后台等于没弹。"""
    try:
        page.bring_to_front()
    except Exception:
        pass
    try:
        import ctypes
        pids = _window_pids(page)
        for pid in pids:
            _raise_pid_window(pid)
    except Exception:
        pass


def _window_pids(page):
    """尽量拿到承载这个页面的浏览器进程 pid(CDP 拿不到就退回全部 chrome)。"""
    try:
        sess = page.context.new_cdp_session(page)
        info = sess.send("SystemInfo.getProcessInfo") or {}
        rows = [r.get("id") for r in info.get("processInfo", []) if r.get("id")]
        sess.detach()
        if rows:
            return rows
    except Exception:
        pass
    return []


def _raise_pid_window(pid) -> None:
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lp):
        owner = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == int(pid) and u32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    u32.EnumWindows(_cb, 0)
    for hwnd in found:
        try:
            u32.ShowWindow(hwnd, 9)          # SW_RESTORE
            u32.SetForegroundWindow(hwnd)
            u32.BringWindowToTop(hwnd)
        except Exception:
            pass


def _human_wait(page, budget_sec: int) -> None:
    """卡在验证时, 把窗口推到用户面前, 然后等他点完。

    只在"自动点击没通过"时进入。窗口提到最前 + 控制台喊话, 最长等 budget_sec。
    用户过完验证, _captcha() 变 False, 立刻返回继续跑。
    """
    print("[arena] 需要人工过验证: 已把 Chrome 窗口提到最前, 请在窗口里点掉验证框",
          flush=True)
    _shot(page, "arena-captcha-forhuman")
    _front(page)
    deadline = time.time() + max(30, budget_sec)
    while time.time() < deadline:
        try:
            page.wait_for_timeout(2000)
        except Exception:
            return
        if not _captcha(page):
            print("[arena] 验证已通过, 继续生成", flush=True)
            _front(page)
            return
        # 每 30 秒重新提到最前一次, 免得被别的窗口盖住
        if int(time.time()) % 30 < 2:
            _front(page)
    print("[arena] 等待人工验证超时(" + str(budget_sec) + "s)", flush=True)


def _shot(page, tag: str) -> str:
    try:
        DEBUG.mkdir(parents=True, exist_ok=True)
        path = DEBUG / (tag + "-" + str(int(time.time())) + ".png")
        page.screenshot(path=str(path), full_page=True)
        return str(path)
    except Exception:
        return "(截图失败)"


def _reset_after_error(page) -> None:
    """条款拦截 / 上游报错之后把会话拉回干净状态。

    症状(2026-10-30 实测): 一张图被条款拦过之后，arena 的输入区就卡住了 ——
    下一轮提示词填得进去，发送按钮点了也没反应，整轮只能干等到 ARENA_TIMEOUT。
    日志里看到的是"等图超时", 真相是这条消息根本没发出去。
    这里直接 goto 首页开新会话(和 _open_new_chat 的兜底同一个动作), 只在下刀之后跑,
    不会像"每次请求都导航"那样把风控喂凶。
    """
    try:
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        print("[arena] 拦截/报错后已重开会话 url=" + page.url, flush=True)
    except Exception as exc:  # noqa: BLE001
        print("[arena] 重开会话失败: " + str(exc).splitlines()[0], flush=True)


# ---------- 主流程 ----------

NEW_CHAT_SELECTORS = [
    "a[data-sidebar='menu-button'][href*='/image/direct']",
    "a[href='/image/direct']",
    "a[href^='/image/direct']",
    "a:has-text('新聊天')",
    "a:has-text('New Chat')",
    "button:has-text('新聊天')",
    "button:has-text('New Chat')",
]


def _open_new_chat(page) -> None:
    """每次生图前在 Arena 开启一个新的聊天窗口，避免上下文串台与历史图污染。"""
    try:
        clr = page.locator("button:has-text('清除'), button:has-text('Clear'), div:has-text('清除')")
        if clr.count() > 0 and clr.first.is_visible():
            clr.first.click(timeout=2000)
            page.wait_for_timeout(500)
    except Exception:
        pass
    btn, sel = bd.first_visible(page, NEW_CHAT_SELECTORS)
    if btn is None:
        # 如果侧边栏被折叠，尝试展开侧边栏
        sb, _ = bd.first_visible(page, ["button[aria-label='Open sidebar']", "button[data-sidebar='trigger']"])
        if sb is not None:
            try:
                sb.click(timeout=3000)
                page.wait_for_timeout(600)
            except Exception:
                pass
        btn, sel = bd.first_visible(page, NEW_CHAT_SELECTORS)
    if btn is not None:
        try:
            btn.click(timeout=5000)
            page.wait_for_timeout(2200)
            print("[arena] 已点击新聊天窗口 (" + sel + ") url=" + page.url, flush=True)
            return
        except Exception as exc:
            print("[arena] 点击新聊天按钮失败, 回退 goto: " + str(exc).splitlines()[0], flush=True)
    try:
        page.goto(URL, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(3000)
        print("[arena] 已通过 goto 打开新聊天窗口 url=" + page.url, flush=True)
    except Exception as exc:
        print("[arena] 打开新聊天窗口异常: " + str(exc).splitlines()[0], flush=True)


def generate(prompt: str, size=None, images=None, n: int = 1) -> list:
    DEBUG.mkdir(parents=True, exist_ok=True)
    page = _ensure_page()
    _open_new_chat(page)

    # 2026-10-23 撤回: 之前为了躲"历史图污染"改成每次请求都 goto 新会话, 结果
    # 一轮 gen_pages 要试 4 个模型 x 3 种尺寸, 页面被反复导航/重建十几次, 直接被
    # arena 风控判定为机器人, 弹出 reCAPTCHA。而这个"历史图"的真身其实是
    # reCAPTCHA 的挑战九宫格 —— 已在 browser_driver.ImageCatcher 里按 URL 过滤。
    # 所以: 复用会话, 不再反复导航。
    box, sel = _prompt_box(page)
    if box is None:
        # 自愈第二次机会: 整体重建
        _teardown()
        page = _boot()
        box, sel = _prompt_box(page)
    if box is None:
        raise RuntimeError("没找到提示词输入框(重建后仍失败)。截图: " + _shot(page, "no-prompt"))

    # 2026-10-23 关键: 页面是有记忆的, 上一轮的错误气泡会一直留在 body 文本里。
    # 之前的标记检测读的是整页文本, 于是"上一轮的错误"会让这一轮 12 秒就假失败
    # (而且会一轮接一轮地连锁失败)。这里改成基线对比: 只有发送前没有、发送后才
    # 出现的错误文本才算数。基线本身已脏就先重建浏览器, 保证从干净页面开跑。
    baseline = _body_text(page).lower()
    # 注意: 这里绝对不能 _teardown()+_boot() 重建。Playwright sync API 在同一线程
    # 里 stop 之后再 start 会报 "Event loop is closed", 把整个进程毒化, 后面所有
    # 请求全废。基线对比本身已经把"旧错误残留"挡住了, 不需要重建页面。

    # 取图双路: 网络响应为主(不受 shadow DOM / URL 复用影响), DOM 差异为兜底。
    catcher = _get_catcher(page)
    before = set(_img_srcs(page))

    # 先填提示词, 再挂参考图。顺序反了会炸: arena 上传附件后会重建输入区,
    # 之前抓到的 textarea 句柄失效 -> click 超时。
    try:
        box.click(timeout=15000)
        if sel.startswith(("textarea", "input")):
            box.fill(prompt)
        else:
            box.type(prompt)
    except Exception as exc:
        raise RuntimeError("输入提示词失败: " + str(exc).splitlines()[0]
                           + " | 截图: " + _shot(page, "fill-fail"))

    ref_hashes = set()
    for raw in images or []:
        ref_hashes.add(hashlib.md5(raw).hexdigest())
        try:
            fin = page.locator("input[type='file']").first
            if fin.count() > 0:
                tmp = DEBUG / ("arena-ref-" + str(int(time.time())) + ".png")
                tmp.write_bytes(raw)
                fin.set_input_files(str(tmp))
                page.wait_for_timeout(3000)
        except Exception:
            pass

    # 上传完成后必须清空捕获表 + 重拍 DOM 快照, 否则参考图缩略图会被当成生成结果
    # (症状: 十几秒就"成功", 拿到的其实是刚上传的那张图)。
    page.wait_for_timeout(1500)
    catcher.clear()
    before = set(_img_srcs(page))

    human_budget = int(os.environ.get("ARENA_HUMAN_WAIT", "300"))
    if _captcha(page) and not _try_pass_captcha(page):
        _human_wait(page, human_budget)
        if _captcha(page):
            shot = _shot(page, "arena-captcha")
            raise RuntimeError(
                "arena 弹出了人机验证(reCAPTCHA), 自动点击和人工等待都没过。"
                "请在打开的 Chrome 窗口里手动过验证, 然后重试。截图: " + shot)

    send, send_sel = bd.first_visible(page, SEND_SELECTORS)
    clicked = False
    if send is not None:
        print("[arena] 发送按钮 = " + send_sel, flush=True)
        try:
            send.wait_for(state="visible", timeout=6000)
            send.click(timeout=8000)
            clicked = True
        except Exception as exc:
            print("[arena] click 失败: " + str(exc).splitlines()[0], flush=True)
            try:
                send.dispatch_event("click")
                clicked = True
                print("[arena] 改用 dispatch_event 点击", flush=True)
            except Exception:
                clicked = False
    if not clicked:
        print("[arena] 退回复用回车发送", flush=True)
        page.keyboard.press("Enter")

    budget = int(os.environ.get("ARENA_TIMEOUT", "240"))
    deadline = time.time() + budget
    out = []
    while len(out) < max(1, n) and time.time() < deadline:
        page.wait_for_timeout(2500)

        if _captcha(page) and not _try_pass_captcha(page):
            # 人工过验证后不重发, 就地续等: 请求可能还排在那边。
            _human_wait(page, human_budget)
            if _captcha(page):
                shot = _shot(page, "arena-captcha")
                raise RuntimeError(
                    "arena 弹出了人机验证(reCAPTCHA), 自动点击和人工等待都没过。"
                    "请在打开的 Chrome 窗口里手动过验证, 然后重试。截图: " + shot)
            deadline = max(deadline, time.time() + 60)
            continue

        cur_text = _body_text(page).lower()
        hit = None
        for marker in VIOLATION_MARKERS:
            if marker in cur_text and marker not in baseline:
                hit = marker
                break
        if hit:
            shot = _shot(page, "arena-blocked")
            _reset_after_error(page)
            raise RuntimeError(
                "arena 拦截了这条提示词 (命中: " + hit + ")。"
                "通常是: 未成年角色 + 敏感物品同框 / 指名在世画师风格。"
                "截图: " + shot)

        for marker in UPSTREAM_ERROR_MARKERS:
            if marker in cur_text and marker not in baseline:
                shot = _shot(page, "arena-upstream-error")
                _reset_after_error(page)
                raise RuntimeError(
                    "arena 端生成失败(非条款拦截): " + marker
                    + "。多为模型侧偶发错误, 重试即可。截图: " + shot)

        grabbed, gurl = catcher.latest_with_url()
        if grabbed:
            catcher.clear()
            if hashlib.md5(grabbed).hexdigest() not in ref_hashes:
                print("[arena] 抓到图片 " + str(len(grabbed)) + "B url=" + str(gurl)[:160], flush=True)
                try:
                    (DEBUG / "last-grab.txt").write_text(
                        str(len(grabbed)) + "B\n" + str(gurl), encoding="utf-8")
                except Exception:
                    pass
                out.append(grabbed)
            continue

        if out:
            break

        for src in _img_srcs(page):
            if src in before or not _is_result(src):
                continue
            try:
                data = _bytes_from_src(page, src)
            except Exception:
                continue
            if data and len(data) > 20000 and hashlib.md5(data).hexdigest() not in ref_hashes:
                before.add(src)
                out.append(data)

        # 2026-10-23: DOM 大图兜底。网络那条路可能整条没命中(图走 blob/背景图/缓 存),
        # 但图已经在页面上了 —— 只要出现"编辑"按钮就说明生成完成, 直接从 DOM 取。
        if not out and any(t in cur_text for t in DONE_TEXTS) and "正在生成" not in cur_text:
            for item in _dom_big_images(page):
                src = item.get("src") or ""
                if not src or src in before:
                    continue
                if any(h in src.lower() for h in AVATAR_HINTS):
                    before.add(src)
                    continue
                try:
                    data = _bytes_from_src(page, src)
                except Exception:
                    continue
                if data and len(data) > 50000 and hashlib.md5(data).hexdigest() not in ref_hashes:
                    print("[arena] DOM 兜底抓到大图 " + str(len(data)) + "B "
                          + src[:90], flush=True)
                    before.add(src)
                    out.append(data)
                    break

    if not out:
        try:
            import json as _json
            (DEBUG / "timeout-imgs.txt").write_text(
                _json.dumps(_dom_big_images(page), ensure_ascii=False, indent=1),
                encoding="utf-8")
        except Exception:
            pass
        shot = _shot(page, "arena-timeout")
        raise RuntimeError("等图超时(" + str(budget) + "s)。截图: " + shot)

    # 收尾复查: 抓到图后页面可能才刚渲染出拦截提示, 必须再确认一次。
    for _ in range(2):
        page.wait_for_timeout(1200)
        cur_text = _body_text(page).lower()
        hit = None
        for marker in VIOLATION_MARKERS:
            if marker in cur_text and marker not in baseline:
                hit = marker
                break
        if hit:
            shot = _shot(page, "arena-blocked-late")
            raise RuntimeError("arena 拦截了这条提示词 (命中: " + hit + ")。截图: " + shot)
        for marker in UPSTREAM_ERROR_MARKERS:
            if marker in cur_text and marker not in baseline:
                shot = _shot(page, "arena-upstream-late")
                raise RuntimeError("arena 端生成失败(非条款拦截): " + marker + "。截图: " + shot)
    return out


def selfcheck() -> dict:
    prof = bd.profile_dir("arena")
    return {
        "ok": prof.exists() and any(prof.iterdir()),
        "backend": NAME,
        "url": URL,
        "profile": str(prof),
        "models": MODELS,
        "提示": "首次使用先跑 login-arena.py 登录; 之后复用同一 profile。",
    }


def _test(prompt: str) -> int:
    DEBUG.mkdir(parents=True, exist_ok=True)
    started = time.time()
    try:
        data = generate(prompt, n=1)
    except Exception as exc:
        print("FAIL 用时 " + format(time.time() - started, ".1f") + "s : " + str(exc), flush=True)
        close()
        return 1
    out = DEBUG / ("arena-test-" + str(int(time.time())) + ".png")
    out.write_bytes(data[0])
    print("OK 用时 " + format(time.time() - started, ".1f") + "s -> " + str(out), flush=True)
    close()
    return 0


if __name__ == "__main__":
    if "--test" in sys.argv:
        idx = sys.argv.index("--test")
        text = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else "a red apple on a white table"
        raise SystemExit(_test(text))
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
