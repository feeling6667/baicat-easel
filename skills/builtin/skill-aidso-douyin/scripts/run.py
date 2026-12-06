#!/usr/bin/env python3
"""AIDSO 抖音低粉爆款榜采集 —— EASEL 技能入口（薄包装，真正干活的是 aidso_crawler.js）

为什么要这层包装：
  · EASEL 的 SKILL 统一用 python 调，这里负责找 node、校验输出目录、透传日志；
  · 输出统一落到 outputs/<主题>/，符合 EASEL 的产物路径约定。

用法：
  python run.py                         全量（站点公开上限 2000 条）
  python run.py --limit 300             前 300 条
  python run.py --topic 我的选题        输出到 outputs/我的选题/
  python run.py --out D:\\某目录         直接指定绝对输出目录（跳过 outputs 约定）
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent                 # .../skill-aidso-douyin/scripts
SKILL_DIR = HERE.parent
PROJECT_ROOT = HERE.parents[3]                          # scripts→skill→builtin→skills→ROOT
JS = HERE / "aidso_crawler.js"

NODE_CANDIDATES = [
    shutil.which("node"),
    r"C:\Program Files\nodejs\node.exe",
    r"C:\Program Files (x86)\nodejs\node.exe",
]


def find_node() -> str | None:
    for c in NODE_CANDIDATES:
        if c and Path(c).is_file():
            return str(c)
    return None


def resolve_out(arg_out: str | None, topic: str | None) -> Path:
    """确定输出目录。给了 --out 就用它；否则按 EASEL 约定生成 outputs/<主题>/<时间>/。"""
    if arg_out:
        p = Path(arg_out).expanduser().resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p
    # 走 EASEL 路径约定
    sys.path.insert(0, str(PROJECT_ROOT / "skills" / "shared" / "scripts"))
    try:
        from output_paths import validate_project_dir  # type: ignore
    except Exception:
        validate_project_dir = None
    name = (topic or "AIDSO抖音低粉爆款榜").strip() or "AIDSO抖音低粉爆款榜"
    stamp = time.strftime("%Y%m%d_%H%M")
    rel = f"outputs/{name}/{stamp}"
    if validate_project_dir is not None:
        d = validate_project_dir(PROJECT_ROOT / rel, create=True)
    else:
        d = PROJECT_ROOT / rel
        d.mkdir(parents=True, exist_ok=True)
    return d


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="AIDSO 抖音低粉爆款榜采集")
    ap.add_argument("rows", nargs="?", type=int, default=None,
                    help="位置参数：抓多少条（等价于 --limit，方便 bat 直接传数字）")
    ap.add_argument("--limit", type=int, default=None, help="最多抓多少条，默认 2000（站点公开上限）")
    ap.add_argument("--topic", default=None, help="输出主题目录名，默认 AIDSO抖音低粉爆款榜")
    ap.add_argument("--out", default=None, help="直接指定输出绝对目录")
    args = ap.parse_args()
    limit = args.rows if args.rows is not None else (args.limit if args.limit is not None else 2000)

    node = find_node()
    if not node:
        print("[采集] 失败：没找到 Node.js。请先安装 https://nodejs.org （LTS 版）后重试。", file=sys.stderr)
        return 3
    if not JS.is_file():
        print(f"[采集] 失败：找不到采集脚本 {JS}", file=sys.stderr)
        return 3

    out_dir = resolve_out(args.out, args.topic)
    print(f"[采集] Node：{node}")
    print(f"[采集] 输出：{out_dir}")

    cmd = [node, str(JS), "--limit", str(max(1, limit)), "--out", str(out_dir)]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), timeout=1200)
    except subprocess.TimeoutExpired:
        print("[采集] 失败：超时（超过 20 分钟）", file=sys.stderr)
        return 4
    dt = time.time() - t0
    print(f"[采集] 用时 {dt:.0f} 秒，产物在：{out_dir}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
