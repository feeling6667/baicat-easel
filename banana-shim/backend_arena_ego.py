# -*- coding: utf-8 -*-
r"""arena.ai 后端 · ego 版：把提示词投进 ego 浏览器里的 arena，把图捞回来。

为什么换 ego：Playwright 每轮都重新拉起一个 Chrome，arena 的风控看到的是
"同一台机器反复新建的浏览器"，于是每次生成都弹 reCAPTCHA（2026-10-27 的日志：
8 次生成 8 次验证码）。ego lite 是日常在用的 Chromium，登录态和人情味上下文都在
里面，实测直接进生图页可出图，没有验证码。

与 backend_arena.py 的关系：常量和对外接口完全一致（NAME / MODELS / generate /
available / selfcheck / close），`shim.py` 换个 import 就能切过来。区别只有内部：
  - 不再有 Playwright / 持久化 profile / 反复 goto，页面就是用户那个 ego 窗口里的标签页；
  - 取图不再挂 response 监听器，而是在页面里先装钩子（fetch / XHR / img / background），
    提交后把命中的大图整块读回字节；
  - 拦截 / 上游错误仍然按"发送前的基线"对比，不会把上一轮的旧错误当成本轮的失败。

自检:   ..\.venv\Scripts\python.exe backend_arena_ego.py
测试:   ..\.venv\Scripts\python.exe backend_arena_ego.py --test "a red apple"
"""

import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ego_browser_bridge as ego  # noqa: E402

NAME = "arena"
MODELS = ["gpt-image-2.5-sunburst", "arena"]
URL = os.environ.get(
    "ARENA_URL", "https://arena.ai/image/direct?model_a=gpt-image-2.5-sunburst")
DEBUG = HERE / "debug"
SHOTS = DEBUG / "ego-shots"

PROMPT_SELECTORS = [
    "textarea[name='message']",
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

AVATAR_HINTS = ("/images/avatars/", "avatar", "logo")

VIOLATION_MARKERS = [
    "违反了我们的使用条款", "违反我们的使用条款", "内容违反了使用条款", "此内容违反",
    "violates our terms of use", "violates our terms", "violates our usage polic",
    "violates our polic", "against our polic", "content polic", "may violate",
]

CAPTCHA_TEXT_MARKERS = [
    "verify you are human", "验证您是人类", "are you a robot", "i'm not a robot",
    "请完成安全验证",
]

UPSTREAM_ERROR_MARKERS = [
    "生成响应时出错", "生成时出错", "生成出错",
    "something went wrong with this response", "please try again", "failed to generate",
]

# 正在生成的提示。2026-10-27 实测：arena 一出图，页面上会先冒出"编辑/Edit"按钮，
# 但那时那段"Generating image..."文案还在（前端状态没清干净），单看它会把
# 已经出好的图判成"还在等"。所以两个条件一起用：出现 Edit 且 Generating 已消失。
GENERATING_MARKERS = ["generating image", "正在生成", "generating..."]

_DONE_TEXTS = ("编辑", "Edit")


def _shot(tag: str) -> str:
    """截一张整页图存到 debug/, 出错时给用户一个能看的现场。"""
    try:
        DEBUG.mkdir(parents=True, exist_ok=True)
        path = DEBUG / (tag + "-" + str(int(time.time())) + ".png")
        res = ego.call("screenshot", path=str(path).replace("\\", "/"), full_page=True)
        if res.get("ok"):
            return str(path)
    except Exception:
        pass
    return "(截图失败)"


def _captcha_visible() -> bool:
    """眼前是不是真的有一块需要人点的验证面板。

    为什么不能只靠文字：arena 页面里常驻一个 300x150 的 reCAPTCHA bframe
    iframe, 但它的坐标是 y=-9999(屏幕外), 只是隐形徽标, 不是挑战。而且每次
    刚发送的那几秒, 页面正文里会短暂出现 "正在验证" 之类的词, 原来按 body 文本
    判 captcha, 结果第 2 页能出图、第 4 页刚发就误判成验证。
    这里只认两件事: ① 视口内真有一块面积够大的 recaptcha/hcaptcha 面板;
    ② 页面里有明确写着"请完成验证/我不是机器人"的可点元素。
    """
    script = r"""(() => {
      const out = { panel: null, text: null };
      const vw = window.innerWidth, vh = window.innerHeight;
      for (const f of document.querySelectorAll('iframe')) {
        const src = (f.src || '').toLowerCase();
        if (!(src.includes('recaptcha') || src.includes('hcaptcha'))) continue;
        const b = f.getBoundingClientRect();
        const inView = b.y > -50 && b.y < vh && b.x > -50 && b.x < vw;
        if (inView && b.width >= 250 && b.height >= 120) {
          out.panel = {src: src.slice(0, 80), x: Math.round(b.x), y: Math.round(b.y),
                       w: Math.round(b.width), h: Math.round(b.height)};
          break;
        }
      }
      const kw = ['请完成安全验证', '验证您是人类', 'verify you are human', "i'm not a robot", '我不是机器人'];
      const walk = (root, depth) => {
        if (depth > 20 || out.text) return;
        for (const el of root.querySelectorAll('*')) {
          if (el.shadowRoot) walk(el.shadowRoot, depth + 1);
          const t = (el.textContent || '').trim().toLowerCase();
          if (t.length && t.length < 120) {
            for (const k of kw) {
              if (t.includes(k)) {
                const b = el.getBoundingClientRect();
                if (b.width > 0 && b.height > 0 && b.y > -50 && b.y < vh) {
                  out.text = {k: k, x: Math.round(b.x), y: Math.round(b.y),
                              w: Math.round(b.width), h: Math.round(b.height)};
                  break;
                }
              }
            }
          }
        }
      };
      walk(document, 0);
      return JSON.stringify(out);
    })()"""
    try:
        res = ego.call("evaluate", script=script)
        if not res.get("ok"):
            return False
        raw = res.get("value") or "{}"
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
        hit = bool(data.get("panel") or data.get("text"))
        try:
            (DEBUG / "captcha-check.txt").write_text(
                ("hit=" + str(hit) + "\n") + json.dumps(data, ensure_ascii=False, indent=1),
                encoding="utf-8")
        except Exception:
            pass
        return hit
    except Exception:
        return False


def _front_ego() -> None:
    """把 ego 窗口提到最前, 让人能亲手点掉验证。"""
    try:
        ego.call("minimize_guard")
    except Exception:
        pass
    try:
        import ctypes
        u32 = ctypes.windll.user32
        from ctypes import wintypes
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lp):
            pid = wintypes.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            buf = ctypes.create_unicode_buffer(180)
            u32.GetWindowTextW(hwnd, buf, 180)
            if "banana-shim" in (buf.value or "") and u32.IsWindowVisible(hwnd):
                found.append(hwnd)
            return True

        u32.EnumWindows(_cb, 0)
        for hwnd in found:
            u32.ShowWindow(hwnd, 9)
            u32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _human_wait(budget_sec: int) -> None:
    """卡在验证时把 ego 窗口推到人面前, 等他点完再继续。"""
    print("[arena] 需要人工过验证: 已把浏览器窗口提到最前, 请在窗口里点掉验证面板", flush=True)
    _shot("arena-captcha-forhuman")
    _front_ego()
    deadline = time.time() + max(30, budget_sec)
    last_front = 0.0
    while time.time() < deadline:
        time.sleep(2)
        if not _captcha_visible():
            print("[arena] 验证已通过, 继续生成", flush=True)
            return
        if time.time() - last_front > 25:
            _front_ego()
            last_front = time.time()
    print("[arena] 等待人工验证超时(" + str(budget_sec) + "s)", flush=True)


def _body_text() -> str:
    res = ego.call("text")
    if not res.get("ok"):
        raise RuntimeError("读不到页面内容: " + str(res.get("error"))[:200])
    return res.get("text") or ""


def _prompt_box():
    res = ego.call("visible", selectors=PROMPT_SELECTORS)
    return res.get("hit")


def _ensure_page(new_chat: bool = True):
    """确保 ego 里有一个停在 arena 生图页、能输入提示词的标签页。
    默认每次生图都重新打开全新聊天窗口（goto URL），避免旧会话大图混淆或上下文污染。
    """
    if not new_chat:
        hit = _prompt_box()
        if hit:
            return hit
    res = ego.call("goto", url=URL)
    if not res.get("ok"):
        raise RuntimeError("ego 打不开 arena: " + str(res.get("error"))[:300])
    for _ in range(12):
        time.sleep(1.5)
        hit = _prompt_box()
        if hit:
            return hit
    raise RuntimeError("没有找到提示词输入框。截图: " + _shot("arena-no-prompt"))


def _hash(raw: bytes) -> str:
    return hashlib.md5(raw).hexdigest()


def _download(url: str, timeout: int = 60) -> bytes:
    """把一张图下回来。

    arena 的结果图在 R2 上，是一串预签名 URL（签名和过期时间都在 query 里），
    不需要登录 cookie，所以直接用 urllib 取就行 —— 浏览器里 fetch 反而会被
    R2 的 CORS 策略挡掉（实测 TypeError: Failed to fetch）。
    """
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
        "Accept": "image/avif,image/webp,image/png,image/*,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _first_marker(text: str, markers, baseline: str):
    low = text.lower()
    base = baseline.lower()
    for m in markers:
        if m in low and m not in base:
            return m
    return None


def generate(prompt: str, size=None, images=None, n: int = 1) -> list:
    """投一条提示词，等图，返回图片字节列表（与 backend_arena.generate 同签名）。"""
    DEBUG.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    box = _ensure_page()

    # 基线：上一轮的错误气泡会留在页面文本里，只有发送后新增的错误才算本轮的。
    baseline = _body_text()

    ref_hashes = {_hash(raw) for raw in (images or [])}

    budget = int(os.environ.get("ARENA_TIMEOUT", "240"))
    res = ego.call(
        "generate",
        prompt=prompt,
        prompt_selector=box,
        send_selectors=SEND_SELECTORS,
        images=[__import__("base64").b64encode(raw).decode("ascii") for raw in (images or [])],
        shot_dir=str(SHOTS).replace("\\", "/"),
        timeout_ms=budget * 1000,
        min_bytes=20000,
        want=max(1, n),
        baseline=baseline,
        violation_markers=VIOLATION_MARKERS,
        upstream_markers=UPSTREAM_ERROR_MARKERS,
        captcha_markers=CAPTCHA_TEXT_MARKERS,
        generating_markers=GENERATING_MARKERS,
    )
    if not res.get("ok"):
        raise RuntimeError("ego 侧生图出错: " + str(res.get("error"))[:600])

    status = res.get("status")
    for line in res.get("log") or []:
        print("  [ego] " + line, flush=True)
    if status == "captcha":
        # ego 侧是按页面文字判的, 会误报(刚发送那几秒也会命中)。这里复核:
        # 只有真的看得见验证面板才算, 否则当成还没出图, 再等一轮。
        human_budget = int(os.environ.get("ARENA_HUMAN_WAIT", "300"))
        if _captcha_visible():
            _human_wait(human_budget)
            if not _captcha_visible():
                res = ego.call(
                    "generate",
                    prompt=prompt,
                    prompt_selector=box,
                    send_selectors=SEND_SELECTORS,
                    images=[__import__("base64").b64encode(raw).decode("ascii") for raw in (images or [])],
                    shot_dir=str(SHOTS).replace("\\", "/"),
                    timeout_ms=budget * 1000,
                    min_bytes=20000,
                    want=max(1, n),
                    baseline=baseline,
                    violation_markers=VIOLATION_MARKERS,
                    upstream_markers=UPSTREAM_ERROR_MARKERS,
                    captcha_markers=CAPTCHA_TEXT_MARKERS,
                    generating_markers=GENERATING_MARKERS,
                )
                status = res.get("status")
                for line in res.get("log") or []:
                    print("  [ego] " + line, flush=True)
        else:
            print("  [ego] 页面文字命中验证词, 但屏幕上没有验证面板 -> 判为误报, 继续等图",
                  flush=True)
            status = "timeout"

    if status not in ("ok", "timeout"):
        if status == "captcha":
            raise RuntimeError(
                "arena 弹出了人机验证, 等人工处理超时。"
                "请在浏览器窗口里点掉验证面板, 然后重跑本页。截图: "
                + _shot("arena-captcha"))
        if status == "violation":
            raise RuntimeError("arena 拦截了这条提示词 (命中: " + str(res.get("marker"))
                               + ")。截图: " + _shot("arena-blocked"))
        if status == "upstream":
            raise RuntimeError("arena 端生成失败(非条款拦截): " + str(res.get("marker"))
                               + "。多为模型侧偶发错误，重试即可。截图: "
                               + _shot("arena-upstream-error"))
    if not res.get("candidates"):
        raise RuntimeError("arena 没出图: " + str(status) + " | "
                           + str(res.get("detail") or "")[-400:]
                           + " 截图: " + _shot("arena-no-image"))

    out = []
    for row in (res.get("candidates") or []):
        url = row.get("url") or ""
        if not url:
            continue
        try:
            raw = _download(url)
        except Exception as exc:
            print("  [ego] 下载失败 " + url[:60] + " " + str(exc)[:120], flush=True)
            continue
        if not raw or len(raw) < 20000:
            continue
        if _hash(raw) in ref_hashes:
            continue  # 这是用户自己传的参考图，不是生成结果
        print("[arena] 抓到图片 " + str(len(raw)) + "B url=" + url[:160], flush=True)
        out.append(raw)
        if len(out) >= max(1, n):
            break
    if not out:
        raise RuntimeError("ego 侧看到图了但一张都没下回来。截图: " + _shot("arena-empty"))
    return out


def available() -> bool:
    """ego 是否可用（用来给 shim 做后端选择）。"""
    try:
        res = ego.call("ping")
        return bool(res.get("ok"))
    except Exception:
        return False


def selfcheck() -> dict:
    info = {}
    try:
        info = ego.call("ping")
    except Exception as exc:
        info = {"ok": False, "error": str(exc)}
    info["exe"] = ego.ego_exe()
    info["space"] = ego.space_name()
    return info


def close() -> None:
    ego.call("finish").__repr__()


def _main() -> int:
    if "--test" in sys.argv:
        prompt = sys.argv[sys.argv.index("--test") + 1] if len(sys.argv) > 2 else "a red apple"
        raw = generate(prompt)
        out = DEBUG / ("ego-test-" + str(int(time.time())) + ".png")
        out.write_bytes(raw[0])
        print("OK " + str(len(raw[0])) + "B -> " + str(out))
        return 0
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
