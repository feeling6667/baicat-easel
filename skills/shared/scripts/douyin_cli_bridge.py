#!/usr/bin/env python3
"""douyin_cli_bridge.py — 将抖音官方 douyin-open-cli 接入 Easel 工作台。

支持子命令：
  login        --qr-out PNG --status-file JSON [--timeout 180]
               调用 `douyin-open-cli auth login --begin` 生成二维码，轮询 `--complete`，
               登录成功后自动后台按头道关键词库抓取 20 条抖音热点。
  whoami       调用 `douyin-open-cli auth status` + `user profile` 输出 JSON。
  logout       调用 `douyin-open-cli auth logout`。
  fetch-trends [--limit 20] [--force]
               按 profiles/图文故事/identity.md 里的头道关键词库抓取 20 条高赞中长内容，
               落盘到 outputs/_login/douyin_trends.json。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parents[3]
LOGIN_DIR = PROJECT_ROOT / "outputs" / "_login"
TRENDS_CACHE = LOGIN_DIR / "douyin_trends.json"
IDENTITY_MD = PROJECT_ROOT / "profiles" / "图文故事" / "identity.md"

FALLBACK_KEYWORDS = [
    "原生家庭", "婆媳关系", "职场故事", "同事关系",
    "人情世故", "奇葩经历", "租房经历", "社会事件",
    "成长故事", "真实经历",
]


def find_cli() -> str:
    found = shutil.which("douyin-open-cli")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        cand = Path(local_app) / "douyin-open-cli" / "bin" / "douyin-open-cli.exe"
        if cand.is_file():
            return str(cand)
    home_cand = Path.home() / "AppData" / "Local" / "douyin-open-cli" / "bin" / "douyin-open-cli.exe"
    if home_cand.is_file():
        return str(home_cand)
    raise FileNotFoundError("未找到 douyin-open-cli，请确认已安装。")


def run_cli(args: list[str], timeout: int = 30) -> dict:
    cli = find_cli()
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [cli, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )
    out = (proc.stdout or "").strip()
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except Exception:
                pass
    try:
        return json.loads(out)
    except Exception:
        return {"ok": False, "error": {"message": (proc.stderr or out or f"exit {proc.returncode}")[:300]}}


def write_status(path: Path, state: str, message: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps({"state": state, "message": message, "ts": int(time.time())}, ensure_ascii=False),
        encoding="utf-8",
    )
    tmp.replace(path)


def load_head_keywords() -> list[str]:
    """从 profiles/图文故事/identity.md 读取头道关键词库。"""
    if not IDENTITY_MD.is_file():
        return list(FALLBACK_KEYWORDS)
    text = IDENTITY_MD.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"###\s*选题抓取与筛选两步法.*?(?=\n##|\n运营目标|\Z)", text, flags=re.S)
    section = m.group(0) if m else text
    kws: list[str] = []
    for line in section.splitlines():
        line = line.strip()
        if line.startswith("- **") and "**：" in line:
            rhs = line.split("**：", 1)[1].strip()
            for token in re.split(r"[、,，/]+", rhs):
                t = token.strip()
                if t and t not in kws:
                    kws.append(t)
    return kws or list(FALLBACK_KEYWORDS)


def fmt_likes(n: int) -> str:
    if n >= 10000:
        return f"{n / 10000:.1f}万赞".replace(".0万赞", "万赞")
    return f"{n}赞"


def cmd_login(args: argparse.Namespace) -> int:
    qr_out = Path(args.qr_out)
    status_file = Path(args.status_file)
    write_status(status_file, "starting", "正在唤起抖音官方 CLI 生成二维码…")

    try:
        res = run_cli(["auth", "login", "--begin"], timeout=30)
    except Exception as exc:
        write_status(status_file, "error", f"唤起 douyin-open-cli 失败：{exc}")
        return 1

    if not res.get("ok"):
        msg = (res.get("error") or {}).get("message") or "生成二维码失败"
        write_status(status_file, "error", msg)
        return 1

    data = res.get("data") or {}
    if data.get("status") == "success" or data.get("logged_in"):
        write_status(status_file, "success", "抖音官方 CLI 已登录")
        return 0

    qr_src = data.get("qr_image_path") or ""
    if not qr_src or not Path(qr_src).is_file():
        write_status(status_file, "error", "未生成二维码图片，请稍后重试")
        return 1

    qr_out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(qr_src, qr_out)
    write_status(status_file, "qr_ready", "请打开抖音 App 扫码授权登录（官方 CLI）")

    deadline = time.time() + max(30, int(args.timeout or 180))
    interval = max(2, int(data.get("retry_after_seconds") or 2))

    while time.time() < deadline:
        time.sleep(interval)
        try:
            chk = run_cli(["auth", "login", "--complete"], timeout=25)
        except Exception:
            continue
        cdata = chk.get("data") or {}
        st = cdata.get("status") or ""
        if chk.get("ok") and (st == "success" or cdata.get("logged_in")):
            write_status(status_file, "success", "抖音官方 CLI 登录成功")
            return 0
        if st in ("expired", "cancelled", "failed"):
            write_status(status_file, "expired" if st == "expired" else "error", f"登录未完成：{st}")
            return 1
        interval = max(2, int(cdata.get("retry_after_seconds") or 2))

    write_status(status_file, "expired", "二维码已超时，请重新点击登录")
    return 1


def _spawn_trends_refresh() -> None:
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "fetch-trends", "--limit", "20", "--force"],
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except Exception:
        pass


def cmd_whoami(_args: argparse.Namespace) -> int:
    try:
        st = run_cli(["auth", "status"], timeout=15)
    except Exception as exc:
        print(json.dumps({"loggedIn": False, "name": "", "avatar": "", "error": str(exc)}, ensure_ascii=False))
        return 1

    data = st.get("data") or {}
    logged_in = bool(st.get("ok") and data.get("logged_in") and data.get("credential_status") == "valid")
    if not logged_in:
        print(json.dumps({"loggedIn": False, "name": "", "avatar": ""}, ensure_ascii=False))
        return 0

    name = "抖音官方CLI"
    avatar = ""
    try:
        prof = run_cli(["user", "profile"], timeout=15)
        pdata = prof.get("data") or {}
        # 兼容不同嵌套层级
        user_obj = (
            pdata.get("data")
            or (pdata.get("http_responses") or [{}])[0].get("body", {}).get("data")
            or pdata
        )
        if isinstance(user_obj, dict):
            u = user_obj.get("user") or user_obj
            name = u.get("nickname") or u.get("name") or name
            av = u.get("avatar") or u.get("avatar_url") or ""
            if isinstance(av, dict):
                av = (av.get("url_list") or [""])[0]
            avatar = str(av or "")
    except Exception:
        pass

    print(json.dumps({"loggedIn": True, "name": name, "avatar": avatar}, ensure_ascii=False))
    return 0


def cmd_logout(_args: argparse.Namespace) -> int:
    try:
        res = run_cli(["auth", "logout"], timeout=15)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


def cmd_fetch_trends(args: argparse.Namespace) -> int:
    limit = max(1, min(int(args.limit or 20), 30))
    now = time.time()
    if not args.force and TRENDS_CACHE.is_file():
        try:
            cached = json.loads(TRENDS_CACHE.read_text(encoding="utf-8"))
            if cached.get("ok") and cached.get("items") and (now - float(cached.get("last_attempt_at", 0)) < 1800):
                print(json.dumps(cached, ensure_ascii=False))
                return 0
        except Exception:
            pass

    # 先确认已登录
    try:
        st = run_cli(["auth", "status"], timeout=15)
    except Exception as exc:
        out = _error_group(f"无法调用 douyin-open-cli：{exc}")
        print(json.dumps(out, ensure_ascii=False))
        return 1

    sdata = st.get("data") or {}
    if not (st.get("ok") and sdata.get("logged_in") and sdata.get("credential_status") == "valid"):
        out = _error_group("抖音官方 CLI 未登录或已过期，请先在「账号管理」中扫码登录抖音")
        print(json.dumps(out, ensure_ascii=False))
        return 0

    all_kws = load_head_keywords()
    # 每次挑 6 个不同类别的关键词，每个抓 5 条，去重按点赞排后取前 20 条
    picked = list(all_kws)
    random.shuffle(picked)
    picked = picked[:6]

    seen: dict[str, dict] = {}
    for kw in picked:
        try:
            res = run_cli(
                [
                    "search", "all",
                    "--keyword", kw,
                    "--duration", "1~5",
                    "--publish-time", "180",
                    "--sort-type", "1",
                    "--count", "5",
                ],
                timeout=25,
            )
        except Exception:
            continue
        rows = (((res.get("data") or {}).get("data") or {}).get("result")) or []
        for row in rows:
            info = (row or {}).get("aweme_info") if isinstance(row, dict) else None
            if not isinstance(info, dict):
                continue
            aid = str(info.get("aweme_id") or "").strip()
            if not aid or aid in seen:
                continue
            desc = " ".join(str(info.get("desc") or "").split())
            if not desc:
                continue
            likes = int(((info.get("statistics") or {}).get("digg_count")) or 0)
            author = str(((info.get("author") or {}).get("nickname")) or "")
            url = str(((info.get("video") or {}).get("play_addr")) or f"https://www.iesdouyin.com/share/video/{aid}/")
            seen[aid] = {
                "id": aid,
                "title": desc[:120],
                "url": url,
                "hot": f"{fmt_likes(likes)} · #{kw}",
                "score": likes,
                "author": author,
                "keyword": kw,
            }
        if len(seen) >= limit + 6:
            break

    items = sorted(seen.values(), key=lambda x: x.get("score", 0), reverse=True)[:limit]
    fetched_iso = datetime.now(timezone.utc).isoformat()
    group = {
        "platform": "douyin",
        "label": "抖音热点（官方CLI·关键词）",
        "items": items,
        "ok": len(items) > 0,
        "status": "fresh" if items else "error",
        "stale": False,
        "fetched_at": fetched_iso,
        "last_attempt_at": int(time.time()),
        "error": None if items else "未抓到抖音热点，请稍后重试",
        "keywords": picked,
    }
    LOGIN_DIR.mkdir(parents=True, exist_ok=True)
    tmp = TRENDS_CACHE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(group, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(TRENDS_CACHE)
    print(json.dumps(group, ensure_ascii=False))
    return 0


def _error_group(msg: str) -> dict:
    return {
        "platform": "douyin",
        "label": "抖音热点（官方CLI·关键词）",
        "items": [],
        "ok": False,
        "status": "error",
        "stale": False,
        "fetched_at": None,
        "last_attempt_at": int(time.time()),
        "error": msg,
    }


def main() -> int:
    p = argparse.ArgumentParser(description="Douyin Open CLI bridge for Easel")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_login = sub.add_parser("login")
    sp_login.add_argument("--qr-out", required=True)
    sp_login.add_argument("--status-file", required=True)
    sp_login.add_argument("--timeout", type=int, default=180)
    sp_login.set_defaults(func=cmd_login)

    sp_who = sub.add_parser("whoami")
    sp_who.set_defaults(func=cmd_whoami)

    sp_out = sub.add_parser("logout")
    sp_out.set_defaults(func=cmd_logout)

    sp_tr = sub.add_parser("fetch-trends")
    sp_tr.add_argument("--limit", type=int, default=20)
    sp_tr.add_argument("--force", action="store_true")
    sp_tr.set_defaults(func=cmd_fetch_trends)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
