#!/usr/bin/env python3
"""monid_intel.py — 基于 Monid Free Social API (provider: sft) 的免费海外社媒采集。

免费额度：50次/小时、200次/天（Reddit / TikTok / YouTube / X / Instagram 共享）。
从项目根 .env 读取 MONID_API_KEY。

子命令：
  reddit-sub         --name AmItheAsshole [--sort hot|new|top] [--within this-week] [--limit 10]
  reddit-search      --query "..." [--within this-month] [--limit 10]
  tiktok-search      --query "..." [--sort relevance|most-liked|date-posted] [--within this-month] [--limit 10]
  youtube-transcript --video <url_or_id> [--lang en]
  discover           --query "..."
  inspect            --provider sft --endpoint /free/...
  run                --provider sft --endpoint /free/... --input '{...}'
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

if __package__:
    from . import link_reader
    from .output_paths import PROJECT_ROOT as ROOT
else:
    import link_reader
    from output_paths import PROJECT_ROOT as ROOT
ENV_FILE = ROOT / ".env"
OUT_DIR = ROOT / "outputs" / "_monid"
IDEAS_FILE = ROOT / "outputs" / "_ideas.json"
BASE_URL = "https://api.monid.ai"


def load_key() -> str:
    val = (os.environ.get("MONID_API_KEY") or "").strip()
    if val:
        return val
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "MONID_API_KEY":
                v = v.strip().strip('"').strip("'")
                if v:
                    return v
    raise SystemExit("未配置 MONID_API_KEY，请在项目根 .env 中填写。")


def api_post(path: str, payload: dict, timeout: int = 45) -> dict:
    key = load_key()
    req = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": "Easel/1.0 (+monid_intel)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:400]
        raise SystemExit(f"Monid HTTP {e.code}: {detail}")
    except urllib.error.URLError as e:
        raise SystemExit(f"连不上 api.monid.ai: {e.reason}")


def run_sft(endpoint: str, body: dict, timeout: int = 45) -> dict:
    return api_post("/v1/run", {"provider": "sft", "endpoint": endpoint, "input": {"body": body}}, timeout=timeout)


def _extract_list(res: dict) -> list[dict]:
    cur = res
    for k in ("output", "data", "result", "body"):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
    if isinstance(cur, list):
        return [x for x in cur if isinstance(x, dict)]
    if isinstance(cur, dict):
        for k in ("posts", "videos", "items", "results", "data", "comments"):
            v = cur.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
    return []


def save_out(kind: str, key: str, items: list[dict], raw: dict) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in (key or "all")[:32] if ch.isalnum() or ch in "-_") or "all"
    path = OUT_DIR / f"{kind}_{safe}_{int(time.time())}.json"
    path.write_text(
        json.dumps(
            {
                "kind": kind,
                "key": key,
                "count": len(items),
                "collected_at": datetime.now(timezone.utc).isoformat(),
                "items": items,
                "raw": raw,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


def push_ideas(items: list[dict], source: str) -> int:
    ideas = []
    if IDEAS_FILE.is_file():
        try:
            d = json.loads(IDEAS_FILE.read_text(encoding="utf-8"))
            ideas = d if isinstance(d, list) else []
        except Exception:
            ideas = []
    seen = {(i.get("url") or "").strip() for i in ideas if i.get("url")}
    added = 0
    for it in items:
        url = (it.get("url") or "").strip()
        if not url or url in seen:
            continue
        title = " ".join(str(it.get("title") or "").split()) or "（无标题）"
        likes = it.get("likes")
        comments = it.get("comments")
        parts = []
        if likes is not None:
            parts.append(f"赞 {likes}")
        if comments is not None:
            parts.append(f"评 {comments}")
        if it.get("author"):
            parts.append(f"@{it['author']}")
        if it.get("subreddit"):
            parts.append(f"r/{it['subreddit']}")
        ideas.append(
            {
                "id": uuid.uuid4().hex[:12],
                "title": title,
                "note": " · ".join(parts + [url]),
                "source": source,
                "status": "pending",
                "created": int(time.time()),
                "url": url,
            }
        )
        seen.add(url)
        added += 1
    if added:
        IDEAS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = IDEAS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(ideas, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(IDEAS_FILE)
    return added


def cache_reddit_posts(items: list[dict]) -> None:
    for item in items:
        url = item.get("url") or ""
        body = (item.get("text") or "").strip()
        if not link_reader._reddit_id(url) or not body or len(body) >= 1000 or body.endswith(("…", "...")):
            continue
        if body in {"[removed]", "[deleted]", item.get("title")} or link_reader._load_cache(url, False):
            continue
        try:
            link_reader._save_cache(url, {"ok": True, "kind": "article", "article_source": "monid",
                              "url": url, "title": item.get("title"), "text": body, "chars": len(body)})
        except OSError as exc:
            print(f"正文缓存写入失败：{type(exc).__name__}", file=sys.stderr)


def _emit(kind: str, key: str, source: str, items: list[dict], raw: dict, args: argparse.Namespace) -> None:
    if kind in {"reddit_sub", "reddit_search"}:
        cache_reddit_posts(items)
    p = save_out(kind, key, items, raw)
    print(f"落盘：{p}", file=sys.stderr)
    if getattr(args, "push", False):
        n = push_ideas(items, source)
        print(f"入库选题：新增 {n} 条", file=sys.stderr)
    if getattr(args, "json", False):
        print(json.dumps(items, ensure_ascii=False, indent=2))
    else:
        print(f"{source}：{key}（{len(items)} 条）")
        for i, it in enumerate(items[:15], 1):
            print(f"  {i}. {str(it.get('title') or '')[:60]}  [赞:{it.get('likes')} 评:{it.get('comments')}]  {it.get('url') or ''}")


def cmd_reddit_sub(args: argparse.Namespace) -> int:
    body: dict = {"subreddit": args.name, "sort": args.sort, "limit": args.limit}
    if args.sort == "top" and args.within:
        body["postedWithin"] = args.within
    raw = run_sft("/free/reddit/subreddit-posts", body)
    rows = _extract_list(raw)
    items = [
        {
            "id": str(r.get("id") or ""),
            "title": r.get("title") or "",
            "text": r.get("text") or "",
            "url": r.get("url") or "",
            "likes": r.get("likes"),
            "comments": r.get("comments"),
            "author": r.get("author") or "",
            "subreddit": r.get("subreddit") or args.name,
            "published": r.get("postedAt"),
        }
        for r in rows
    ]
    _emit("reddit_sub", args.name, f"Reddit-r/{args.name}", items, raw, args)
    return 0


def cmd_reddit_search(args: argparse.Namespace) -> int:
    body: dict = {"query": args.query, "limit": args.limit}
    if args.within:
        body["postedWithin"] = args.within
    raw = run_sft("/free/reddit/search", body)
    rows = _extract_list(raw)
    items = [
        {
            "id": str(r.get("id") or ""),
            "title": r.get("title") or "",
            "text": r.get("text") or "",
            "url": r.get("url") or "",
            "likes": r.get("likes"),
            "comments": r.get("comments"),
            "author": r.get("author") or "",
            "subreddit": r.get("subreddit") or "",
            "published": r.get("postedAt"),
        }
        for r in rows
    ]
    _emit("reddit_search", args.query, "搜索-Reddit", items, raw, args)
    return 0


def cmd_tiktok_search(args: argparse.Namespace) -> int:
    body: dict = {"query": args.query, "limit": args.limit, "sortBy": args.sort}
    if args.within:
        body["postedWithin"] = args.within
    raw = run_sft("/free/tiktok/search", body)
    rows = _extract_list(raw)
    items = [
        {
            "id": str(r.get("id") or ""),
            "title": r.get("description") or r.get("title") or r.get("text") or "",
            "url": r.get("url") or "",
            "likes": r.get("likes"),
            "comments": r.get("comments"),
            "views": r.get("views") or r.get("plays"),
            "author": r.get("author") or r.get("authorUsername") or "",
            "published": r.get("postedAt"),
        }
        for r in rows
    ]
    _emit("tiktok_search", args.query, "搜索-TikTok", items, raw, args)
    return 0


def cmd_youtube_transcript(args: argparse.Namespace) -> int:
    body: dict = {"video": args.video}
    if args.lang:
        body["language"] = args.lang
    raw = run_sft("/free/youtube/transcript", body)
    if args.json:
        print(json.dumps(raw, ensure_ascii=False, indent=2))
    else:
        cur = raw.get("output") or raw.get("data") or raw
        text = cur.get("text") if isinstance(cur, dict) else str(cur)
        print(text[:2000])
    return 0


def cmd_discover(args: argparse.Namespace) -> int:
    res = api_post("/v1/discover", {"query": args.query})
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    items = res if isinstance(res, list) else (res.get("results") or res.get("tools") or res.get("data") or [])
    for it in items[:15]:
        if isinstance(it, dict):
            print(" ", it.get("provider"), "|", it.get("endpoint") or it.get("id"), "|", it.get("price"), "|", str(it.get("description") or "")[:70])
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    print(json.dumps(api_post("/v1/inspect", {"provider": args.provider, "endpoint": args.endpoint}), ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    inp = json.loads(args.input) if args.input else {}
    print(json.dumps(api_post("/v1/run", {"provider": args.provider, "endpoint": args.endpoint, "input": inp}, timeout=60), ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Monid Free Social API client")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp, push=True):
        sp.add_argument("--json", action="store_true")
        if push:
            sp.add_argument("--push", action="store_true", help="按链接去重写入选题库，保留抓取顺序")

    sp = sub.add_parser("reddit-sub", help="抓 Reddit 子版块帖子")
    sp.add_argument("--name", required=True)
    sp.add_argument("--sort", default="top", choices=["hot", "new", "top"])
    sp.add_argument("--within", default="this-week", choices=["yesterday", "this-week", "this-month", "this-year", "all-time"])
    sp.add_argument("--limit", type=int, default=10)
    add_common(sp)
    sp.set_defaults(func=cmd_reddit_sub)

    sp = sub.add_parser("reddit-search", help="搜 Reddit 帖子")
    sp.add_argument("--query", required=True)
    sp.add_argument("--within", default="this-month")
    sp.add_argument("--limit", type=int, default=10)
    add_common(sp)
    sp.set_defaults(func=cmd_reddit_search)

    sp = sub.add_parser("tiktok-search", help="搜 TikTok 视频")
    sp.add_argument("--query", required=True)
    sp.add_argument("--sort", default="most-liked", choices=["relevance", "most-liked", "date-posted"])
    sp.add_argument("--within", default="this-month")
    sp.add_argument("--limit", type=int, default=10)
    add_common(sp)
    sp.set_defaults(func=cmd_tiktok_search)

    sp = sub.add_parser("youtube-transcript", help="提取 YouTube 视频字幕/文稿")
    sp.add_argument("--video", required=True)
    sp.add_argument("--lang", default="")
    add_common(sp, push=False)
    sp.set_defaults(func=cmd_youtube_transcript)

    sp = sub.add_parser("discover")
    sp.add_argument("--query", required=True)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_discover)

    sp = sub.add_parser("inspect")
    sp.add_argument("--provider", required=True)
    sp.add_argument("--endpoint", required=True)
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("run")
    sp.add_argument("--provider", required=True)
    sp.add_argument("--endpoint", required=True)
    sp.add_argument("--input", default="{}")
    sp.set_defaults(func=cmd_run)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
