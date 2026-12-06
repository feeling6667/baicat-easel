# -*- coding: utf-8 -*-
r"""arena.ai 后端（入口转发）。

2026-10-27 用户反馈：ego 浏览器不好使（生图时会被用户抢走控制权、会话一错就死、还
偶尔回来一张完全不相干的图），要求换回谷歌浏览器（Chrome）。

现在的实现回到 `backend_arena_playwright.py`：用 Playwright 拉起系统安装的 Chrome，
持久化 profile 保留登录态。`shim.env` 里的 `BANANA_BACKEND=arena` 一行不用改。

ego 版实现原样留在 `backend_arena_ego.py`；要切回去就把 `BANANA_BACKEND` 改成
`arena-ego`（`load_backend` 认这个别名），或者把下面这行 import 改回 ego。
"""

import backend_arena_playwright as _impl

NAME = getattr(_impl, "NAME", "arena")
MODELS = getattr(_impl, "MODELS", ["gpt-image-2.5-sunburst", "arena"])
available = getattr(_impl, "available", lambda: True)
generate = _impl.generate
selfcheck = _impl.selfcheck
close = getattr(_impl, "close", lambda: None)

__all__ = ["NAME", "MODELS", "available", "generate", "selfcheck", "close"]
