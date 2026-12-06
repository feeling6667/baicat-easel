# -*- coding: utf-8 -*-
r"""ego 浏览器驱动层: 用 ego-browser 取代 Playwright 启动的 Chrome。

为什么换成 ego:
  Playwright 每次 bd.launch() 都起一个全新的 Chrome, 用的是一个被反复启动的
  profile; arena 的风控看到的就是这台机器上反复新建的浏览器, 于是每次生成都
  弹 reCAPTCHA (2026-10-27 日志里 8 次生成 8 次验证码)。ego lite 是用户自己
  日常在用的 Chromium, 登录态和人味上下文都在里面, 已实测能直接进 arena 的
  生图页并出图, 没有验证码。

架构:
  Python 侧 (本文件) 只做三件事 —— 把指令写成任务文件、拉起 ego、把结果读回来。
  真正碰页面的是 ego 里的 Node SDK, 由 ego_driver.mjs 执行。
  为什么不直接把 ego 挂成 Playwright 的 remote 端点: ego-browser 的 CLI 没有任何
  remote-debugging 入口, 只有 nodejs + TaskSpace SDK, 所以走这个宿主桥。

对外接口与 browser_driver 保持一致 (first_visible / ImageCatcher), 让
backend_arena.py 的调用点一行都不用改。
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRIDGE_JS = HERE / "ego_driver.mjs"
BRIDGE_DIR = HERE / "ego-bridge"
TASK_FILE_NAME = "ego-bridge-current.json"

# 一次桥调用最多等多久(秒)。生图本身由 ARENA_TIMEOUT 管, 这里只兜底"脚本卡死"。
BRIDGE_TIMEOUT = int(os.environ.get("EGO_BRIDGE_TIMEOUT", "180"))


def ego_exe() -> str:
    """找 ego-browser 可执行文件。EGO_BROWSER_BIN 优先, 其次 PATH, 再其次默认安装位。"""
    configured = os.environ.get("EGO_BROWSER_BIN", "").strip()
    if configured and Path(configured).is_file():
        return configured
    # 优先用 ~/.local/share/ego/active_version_dir 里的那个: 它是随 ego lite 升级自动
    # 更新的入口, 而 Program Files 下带版本号的目录会随升级失效。
    for candidate in (
        Path.home() / ".local" / "share" / "ego" / "active_version_dir" / "ego-browser.exe",
        Path(r"C:\Program Files\Citro Labs\ego lite\Application\ego.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    return "ego-browser"


def aware(op: str) -> bool:
    """某个 op 是不是 ego 已经认得的能力（认不得的会被桥当场打回）。"""
    return op in _AWARE_OPS


_AWARE_OPS = {
    "ping", "goto", "snapshot", "text", "screenshot", "visible", "evaluate",
    "generate", "finish", "snap", "minimize_guard",
}


def preflight(res: dict, op: str):
    """把"ego 根本不支持这个动作"和"动作跑了但失败"分开。

    ego 的 TaskSpace 窗口被最小化时, 截图那类动作会直接报
    "Cannot capture a screenshot while the window is minimized"；这种是环境问题,
    不该当成生图失败。这里统一打一行可读的提示, 不吞掉原始错误。
    """
    err = str(res.get("error") or "")
    res["env_blocked"] = any(h in err for h in (
        "window is minimized", "not focused", "Target closed", "has been closed",
    ))
    if res["env_blocked"]:
        res["env_hint"] = "ego 窗口被最小化或标签页被关了，需要把 ego 窗口打开再重试"
    return res


def space_name() -> str:
    return os.environ.get("EGO_SPACE_NAME", "banana-shim").strip() or "banana-shim"


def page_label() -> str:
    return os.environ.get("EGO_PAGE_LABEL", "p1").strip() or "p1"


# ego 任务模式：默认把页面交还给用户（release），只有需要连着跑多步时才 run。
#   run   —— 页面留在 Agent 名下，下一步还能继续操作；
#   release —— 干完这一票就把标签页还给用户，人可以直接接手（过验证码、看结果）；
#   finish —— 收工，关掉 Agent 起的标签页。
TASK_MODE = os.environ.get("EGO_TASK_MODE", "release").strip() or "release"


class BridgeError(RuntimeError):
    pass


@contextmanager
def _file_lock(lock_path: Path, timeout: float = 300.0):
    """独占一把文件锁, 保证同一时刻只有一个桥调用在跑。

    用 os.open(O_CREAT|O_EXCL) 做锁文件, 老内容超过 BRIDGE_TIMEOUT 视为死锁残留。
    """
    started = time.time()
    fd = None
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("ascii"))
            break
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
            except OSError:
                age = 0.0
            if age > BRIDGE_TIMEOUT + 30:
                try:
                    lock_path.unlink()
                except OSError:
                    pass
                continue
            if time.time() - started > timeout:
                raise BridgeError("等 ego 桥锁超时: " + str(lock_path))
            time.sleep(0.2)
    try:
        yield
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            lock_path.unlink()
        except OSError:
            pass


def call(op: str, **kwargs) -> dict:
    """把一条指令交给 ego 里的 Node SDK 执行, 返回它的 result。

    每次调用都是一个独立的 ego-browser 进程; TaskSpace 按名字复用, 所以页面
    (以及登录态) 在多次调用之间是连续的, 只有 JS 变量不连续。
    ego 的 node 环境不继承调用方环境变量, 任务只能走固定路径的文件 + 进程锁。
    """
    BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
    tag = time.strftime("%H%M%S") + "-" + uuid.uuid4().hex[:6]
    result_path = BRIDGE_DIR / (tag + "-result.json")
    task_path = Path(tempfile.gettempdir()) / TASK_FILE_NAME
    lock_path = Path(tempfile.gettempdir()) / (TASK_FILE_NAME + ".lock")

    payload = dict(kwargs)
    payload.update({"op": op, "result_path": str(result_path), "space": space_name(),
                    "page": page_label(), "round_tag": tag, "task_mode": TASK_MODE})

    cmd = [ego_exe(), "nodejs", "-e",
           "await import('file:///" + str(BRIDGE_JS).replace("\\", "/") + "')"]
    started = time.time()

    with _file_lock(lock_path):
        task_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=BRIDGE_TIMEOUT, cwd=str(HERE))
        except subprocess.TimeoutExpired:
            raise BridgeError("ego 桥调用超时(" + str(BRIDGE_TIMEOUT) + "s) op=" + op)

    if not result_path.is_file():
        tail = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[-6:]
        raise BridgeError("ego 桥没有回结果 op=" + op + " rc=" + str(proc.returncode)
                          + " | " + " / ".join(tail))
    data = json.loads(result_path.read_text(encoding="utf-8"))
    try:
        result_path.unlink()
    except OSError:
        pass
    data["_elapsed"] = round(time.time() - started, 2)
    return data


def first_visible(page_or_selector, selectors):
    """按候选选择器找第一个可见元素, 返回 (命中器, 命中的选择器)。

    与 browser_driver.first_visible 同形, 但这里的"元素"是选择器字符串本身 ——
    真正的可见判定发生在 ego 侧。
    """
    if isinstance(page_or_selector, (list, tuple)):
        selectors = page_or_selector
    res = call("visible", selectors=list(selectors))
    if res.get("hit"):
        return res["hit"], res["hit"]
    return None, None


class ImageCatcher:
    """取图记录器。

    ego 侧每轮把网络响应里的大图落成文件并登记到 manifest; 这里只负责按
    index 把字节读出来。保持 latest() / latest_with_url() / clear() 三个方法,
    与 browser_driver.ImageCatcher 兼容。
    """

    BLOCKED_URL_HINTS = (
        "recaptcha", "gstatic.com", "google.com/recaptcha", "hcaptcha",
        "challenges.cloudflare", "/cdn-cgi/", "turnstile", "arkoselabs",
        "funcaptcha", "datadome", "perimeterx",
    )

    def __init__(self, page=None, min_bytes: int = 20000):
        self.page = page
        self.min_bytes = min_bytes
        self._items = []
        self._urls = []

    def load(self, rows):
        """rows: [{'index': n, 'path': str, 'url': str, 'bytes': n}]"""
        self._items = list(rows or [])

    def latest(self):
        if not self._items:
            return None
        return Path(self._items[-1]["path"]).read_bytes()

    def latest_with_url(self):
        if not self._items:
            return None, None
        item = self._items[-1]
        return Path(item["path"]).read_bytes(), item.get("url", "")

    def clear(self):
        self._items = []
        self._urls = []

    def __len__(self):
        return len(self._items)
