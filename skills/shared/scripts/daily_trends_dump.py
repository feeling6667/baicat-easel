#!/usr/bin/env python3
"""daily_trends_dump.py — 拉取 Easel 当前启用的全部热点源并打印摘要。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

if __package__:
    from .output_paths import PROJECT_ROOT as ROOT
else:
    from output_paths import PROJECT_ROOT as ROOT
sys.path.insert(0, str(ROOT))

from easel.trends.sources import load_sources
from easel.trends.service import TrendService


def main() -> int:
    print("按来源展示抓取的标题与链接，由用户选题。进入创作时再审核全文。")
    svc = TrendService()
    sources = load_sources(ROOT, {})
    env = dict(os.environ)
    for s in sources:
        try:
            g = svc.get(s, env, 12)
            items = g.get("items") or []
            print(f"=== {s.id} ({s.label}) ok={g.get('ok')} count={len(items)} ===")
            for it in items:
                title = str(it.get("title") or "").replace("\n", " ")
                url = str(it.get("url") or "")
                print(f" - {title} | {url}")
        except Exception as exc:
            print(f"=== {s.id} ERR === {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
