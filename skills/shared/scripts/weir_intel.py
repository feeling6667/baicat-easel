#!/usr/bin/env python3
"""weir_intel.py — 海外公开讨论采集（Weir API：X / Reddit，按条计费）。

Weir（weirapp.io）把 Reddit 和 X 的公开数据包成一套 REST 接口，一个 key 通用。
本脚本负责把数据拿回来、落盘、可选写入 Easel 选题库，不做内容分析。

子命令：
    usage                             查余额 / 免费额度 / 账户层级
    x-search       --query ...        搜 X 帖子（支持作者/语言/点赞/时间等过滤）
    reddit-search  --query ...        搜 Reddit 帖子（支持子版块/排序/时间窗）
    x-post         --id ID           单条 X 帖子
    reddit-post    --id ID           单条 Reddit 帖子
    comments       --id ID            Reddit 评论树（分页）
    x-user         --user handle     X 账号的帖子
    reddit-user    --user name       Reddit 账号的帖子
    subreddit      --name name       子版块信息 / 帖子列表
    monitors list|create|run|results|delete   Weir 侧定时监控

通用参数：--json 打印到 stdout；--push 写入 outputs/_ideas.json；--limit 控制条数。

计费：Reddit 每条 3 积分 + 每次调用 1 积分；X 每条 1 积分。响应头里的
x-credits-charged / x-credits-remaining 会原样打印，失败调用不扣费。

key 只从项目根 .env 的 WEIR_API_KEY 读，本脚本不写 key、不打印 key。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT / ".env"
OUT_DIR = ROOT / "outputs" / "_weir"
IDEAS_FILE = ROOT / "outputs" / "_ideas.json"

BASE_URL = "https://api.weirapp.io/v1"
UA = "Easel/1.0 (+weir_intel)"

# 单条价格（积分），仅用于事前提示；实际扣费以响应头为准
COST_REDDIT_POST = 3
COST_X_POST = 1
COST_PER_CALL = 1


# ── 配置 ──────────────────────────────────────────────────
def _load_key() -> str:
    """从项目根 .env 读 WEIR_API_KEY，进程环境变量优先（方便临时换 key）。"""
    for name in ("WEIR_API_KEY", "WEIR_KEY"):
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in ("WEIR_API_KEY", "WEIR_KEY"):
                v = v.strip().strip('"').strip("'")
                if v:
                    return v
    raise SystemExit("未配置 WEIR_API_KEY：在 Easel 技能抽屉的「海外选题情报」卡片里填写，"
                     "或写进项目根 .env。")


# ── HTTP ──────────────────────────────────────────────────
def _http(method: str, path: str, body: dict | None = None,
          params: dict | None = None, timeout: int = 60) -> tuple[dict, dict]:
    """调 Weir REST 接口，返回 (响应 JSON, 计费相关响应头)。中文必须走 UTF-8 字节。"""
    key = _load_key()
    url = BASE_URL + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None and v != ""}
        if clean:
            url += "?" + urllib.parse.urlencode(clean, doseq=True)

    data = None
    headers = {
        "Authorization": "Bearer " + key,
        "Accept": "application/json",
        "User-Agent": UA,
    }
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            meta = {
                "charged": resp.headers.get("x-credits-charged"),
                "remaining": resp.headers.get("x-credits-remaining"),
            }
            return (json.loads(raw) if raw.strip() else {}), meta
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        hint = {
            401: "WEIR_API_KEY 无效或已被撤销（去 weirapp.io/dashboard/keys 核对）",
            402: "积分不足或账户暂停计费，去 Weir 控制台充值",
            404: "资源不存在（id / 子版块名 / 账号名可能写错）",
            400: "请求被拒：多半是 cursor 失效，或翻页时参数（含 limit）和第一页不一致",
            422: "参数不合法，检查过滤条件",
            429: "触发限流，隔几分钟再试或降低 limit",
        }.get(e.code, "接口报错")
        raise SystemExit("Weir %d：%s\n%s" % (e.code, hint, detail))
    except urllib.error.URLError as e:
        raise SystemExit("连不上 api.weirapp.io：%s（检查网络/代理）" % e.reason)


def _data(resp: dict) -> dict | list:
    """取 data；顺带把分页游标放回全局，供翻页用。"""
    return resp.get("data") if isinstance(resp, dict) else resp


def _next_cursor(resp: dict) -> str | None:
    meta = resp.get("meta") or {}
    return meta.get("nextCursor")


def _report_meta(meta: dict) -> None:
    bits = []
    if meta.get("charged"):
        bits.append("本次扣 %s 积分" % meta["charged"])
    if meta.get("remaining"):
        bits.append("剩余 %s" % meta["remaining"])
    if bits:
        print("  [" + "，".join(bits) + "]", file=sys.stderr)


# ── 归一化 ────────────────────────────────────────────────
def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def norm_x_post(raw: dict) -> dict:
    """X 帖子 → 统一 item（与 douyin_data.py / creator_feed.py 一致）。"""
    author = raw.get("author") or {}
    media = raw.get("media") or []
    return {
        "id": str(raw.get("id") or ""),
        "title": (raw.get("text") or "").strip()[:200],
        "url": raw.get("url") or ("https://x.com/i/status/" + str(raw.get("id") or "")),
        "published": raw.get("createdAt"),
        "stats": {
            "views": _int(raw.get("viewCount")),
            "likes": _int(raw.get("likeCount")),
            "comments": _int(raw.get("replyCount")),
            "reposts": _int(raw.get("retweetCount")),
            "quotes": _int(raw.get("quoteCount")),
            "bookmarks": _int(raw.get("bookmarkCount")),
        },
        "_author_name": author.get("username") or "",
        "_author_display": author.get("name") or "",
        "_author_fans": _int(author.get("followersCount")),
        "_author_verified": bool(author.get("verified")),
        "_lang": raw.get("lang"),
        "_media": [m.get("type") for m in media if isinstance(m, dict)],
    }


def norm_reddit_post(raw: dict) -> dict:
    """Reddit 帖子 → 统一 item。"""
    sub = raw.get("subreddit") or ""
    permalink = raw.get("permalink") or ""
    url = raw.get("url") or ("https://www.reddit.com" + permalink if permalink else "")
    body = (raw.get("selftext") or "").strip()
    return {
        "id": str(raw.get("id") or ""),
        "title": (raw.get("title") or "").strip()[:200],
        "url": url,
        "published": raw.get("createdAt") or _epoch_iso(raw.get("createdUtc")),
        "stats": {
            "views": None,  # Reddit 不公开浏览数
            "likes": _int(raw.get("score")),
            "comments": _int(raw.get("numComments")),
            "upvote_ratio": raw.get("upvoteRatio"),
        },
        "_author_name": raw.get("author") or "",
        "_community": sub,
        "_flair": raw.get("linkFlairText"),
        "_body": body[:500],
        "_nsfw": bool(raw.get("over18")),
    }


def norm_reddit_comment(raw: dict, post_id: str = "") -> dict:
    permalink = raw.get("permalink") or raw.get("url") or ""
    return {
        "id": str(raw.get("id") or ""),
        "title": (raw.get("body") or "").strip()[:200],
        "url": raw.get("url") or ("https://www.reddit.com" + permalink if permalink else ""),
        "published": raw.get("createdAt") or _epoch_iso(raw.get("createdUtc")),
        "stats": {
            "views": None,
            "likes": _int(raw.get("score")),
            "comments": _int(raw.get("numReplies") or raw.get("numComments")),
        },
        "_author_name": raw.get("author") or "",
        "_community": raw.get("subreddit") or "",
        "_parent_id": raw.get("parentId"),
        "_post_id": post_id,
    }


def _epoch_iso(v) -> str | None:
    try:
        ts = float(v)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _fmt_count(n) -> str:
    if n is None:
        return ""
    if n >= 100_000_000:
        return "%.1f亿" % (n / 100_000_000)
    if n >= 10_000:
        return ("%.1f万" % (n / 10_000)).rstrip("0").rstrip(".")
    return str(n)


# ── 落盘 / 入库 ───────────────────────────────────────────
def save(items: list, kind: str, key: str, raw: dict) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in (key or "all")[:32] if ch.isalnum() or ch in "-_") or "all"
    path = OUT_DIR / ("%s_%s_%d.json" % (kind, safe, int(time.time())))
    path.write_text(json.dumps({
        "kind": kind,
        "key": key,
        "count": len(items),
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "items": items,
        "raw": raw,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def push_ideas(items: list, source: str) -> int:
    """写入选题库 outputs/_ideas.json，按 url 去重（与抖音采集共用同一个库）。"""
    ideas = []
    if IDEAS_FILE.is_file():
        try:
            data = json.loads(IDEAS_FILE.read_text(encoding="utf-8"))
            ideas = data if isinstance(data, list) else []
        except Exception:
            ideas = []
    seen = {(i.get("url") or "").strip() for i in ideas if i.get("url")}
    added = 0
    for it in items:
        url = (it.get("url") or "").strip()
        if not url or url in seen:
            continue
        st = it.get("stats") or {}
        parts = []
        if st.get("likes") is not None:
            parts.append("赞 " + _fmt_count(st["likes"]))
        if st.get("comments") is not None:
            parts.append("评 " + _fmt_count(st["comments"]))
        if st.get("reposts") is not None:
            parts.append("转 " + _fmt_count(st["reposts"]))
        if it.get("_author_name"):
            parts.append("作者 @" + it["_author_name"])
        if it.get("_community"):
            parts.append("r/" + it["_community"])
        # 帖子正文常带换行，选题卡是一行标题，先压成一行再用
        title = " ".join((it.get("title") or "").split()) or "（无标题）"
        ideas.append({
            "id": uuid.uuid4().hex[:12],
            "title": title[:60],
            "note": " · ".join(parts) + " · " + url,
            "source": source,
            "status": "pending",
            "created": int(time.time()),
            "url": url,
            "stats": st,
        })
        seen.add(url)
        added += 1
    if added:
        IDEAS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = IDEAS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(ideas, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(IDEAS_FILE)
    return added


def summary(items: list, kind: str, label: str) -> None:
    print("%s：%s（%d 条）" % (kind, label, len(items)))
    for it in items[:12]:
        st = it.get("stats") or {}
        bits = []
        if st.get("likes") is not None:
            bits.append("赞 " + _fmt_count(st["likes"]))
        if st.get("comments") is not None:
            bits.append("评 " + _fmt_count(st["comments"]))
        if st.get("reposts") is not None:
            bits.append("转 " + _fmt_count(st["reposts"]))
        if st.get("views") is not None:
            bits.append("看 " + _fmt_count(st["views"]))
        who = it.get("_author_name") or ""
        where = ("r/" + it["_community"]) if it.get("_community") else ""
        head = (it.get("title") or "").replace("\n", " ")[:46]
        print("  - %s%s%s  %s" % (
            head,
            ("  [@" + who + "]") if who else "",
            ("  [" + " ".join(bits) + "]") if bits else "",
            where or it.get("url") or "",
        ))


def _emit(resp: dict, items: list, kind: str, key: str,
          source: str, args) -> None:
    """统一收尾：落盘 → 可选入库 → 可选打印。"""
    path = save(items, kind, key, resp)
    print("落盘：%s" % path, file=sys.stderr)
    if getattr(args, "push", False):
        n = push_ideas(items, source)
        print("入库选题：新增 %d 条，已进「待做选题」（按 url 去重）" % n, file=sys.stderr)
    if getattr(args, "json", False):
        print(json.dumps(items, ensure_ascii=False, indent=2))
    else:
        summary(items, kind, key)


# ── 翻页 ──────────────────────────────────────────────────
def _paged(method: str, path: str, norm, limit: int,
           body: dict | None = None, timeout: int = 60) -> tuple[dict, list]:
    """按 meta.nextCursor 翻页直到达到 limit 或没有下一页。

    返回 (最后一次响应, 归一化后的 items)。X 每页约 20 条、Reddit 每页最多 100。

    Weir 的 cursor 是签名信封，指纹盖住整组请求参数：翻页时除了 cursor 之外
    不能再动任何字段（limit 也算）。按「剩余条数」缩小 limit 会让参数和第一页
    不一致，服务端直接 400 "pagination cursor is invalid or does not belong
    to this query"。所以每页都带首发时的同一个 limit。
    """
    out, raw_items, resp, seen = [], [], {}, set()
    cursor = None
    page_limit = min(100, max(1, limit))   # 每页固定，别随剩余条数变
    page_no = 0
    empty_streak = 0
    while len(out) < limit and page_no < 30:   # 文档：nextCursor 为 null 才是唯一终点
        page_no += 1
        b = dict(body or {})
        b["limit"] = page_limit
        if cursor:
            b["cursor"] = cursor
        try:
            resp, meta = _http(method, path, body=b if method == "POST" else None,
                               params=None if method == "POST" else b, timeout=timeout)
        except SystemExit as e:
            # 前面几页已经计过费了，别整批丢掉；只把失败原因报出来
            if not out:
                raise
            print("  ⚠ 第 %d 页失败，已抓到的 %d 条先落盘（失败页不计费）"
                  % (page_no, len(out)), file=sys.stderr)
            print("  " + str(e).replace(chr(10), chr(10) + "  "), file=sys.stderr)
            break
        _report_meta(meta)
        page = _data(resp) or []
        cursor = _next_cursor(resp)
        if not isinstance(page, list) or not page:
            # 一页可能是空的，但 nextCursor 还在；连空两页就收手，别白烧调用费
            empty_streak += 1
            if not cursor or empty_streak >= 2:
                break
            continue
        empty_streak = 0
        raw_items.extend(page)
        for x in page:
            if not isinstance(x, dict):
                continue
            it = norm(x)
            k = it.get("id") or it.get("url")
            if k and k in seen:
                continue          # X 换页会从最旧一条往下重搜，可能重复
            if k:
                seen.add(k)
            out.append(it)
        if not cursor:
            break
    return resp, out[:limit]


# ── 子命令 ────────────────────────────────────────────────
def cmd_usage(args) -> int:
    resp, meta = _http("GET", "/usage")
    _report_meta(meta)
    d = _data(resp) or {}
    if args.json:
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0
    print("Weir 账户")
    print("  余额 balance    : %s 积分" % d.get("balance"))
    print("  在途 reserved   : %s" % d.get("reserved"))
    print("  可用 available  : %s" % d.get("available"))
    fg = d.get("freeGrant") or {}
    if isinstance(fg, dict) and fg:
        # 实测字段是 granted / remaining / resetsAt（旧版文档写的是 amount/used）
        granted = fg.get("granted", fg.get("amount"))
        remaining = fg.get("remaining")
        print("  本月免费额度    : 共 %s，剩 %s（重置 %s）" % (
            granted, remaining, fg.get("resetsAt")))
    elif fg is not None:
        print("  本月免费额度    : %s" % fg)
    print("  层级 tier       : %s" % d.get("tier"))
    if d.get("spendingPaused"):
        print("  ⚠ 账户暂停计费（退款/争议处理中），付费调用会返回 402")
    return 0


def cmd_x_search(args) -> int:
    body = {}
    if args.query:
        body["query"] = args.query
    if args.phrase:
        body["phrase"] = args.phrase
    if args.any:
        body["anyWords"] = args.any
    if args.exclude:
        body["excludeWords"] = args.exclude
    if args.hashtag:
        body["hashtags"] = args.hashtag
    if args.from_user:
        body["fromUsers"] = args.from_user
    if args.to_user:
        body["toUsers"] = args.to_user
    if args.mention:
        body["mentions"] = args.mention
    if args.lang:
        body["language"] = args.lang
    if args.min_likes is not None:
        body["minLikes"] = args.min_likes
    if args.min_replies is not None:
        body["minReplies"] = args.min_replies
    if args.min_reposts is not None:
        body["minReposts"] = args.min_reposts
    if args.links:
        body["onlyLinks"] = True
    if args.original:
        body["onlyOriginal"] = True
    if args.only_replies:
        body["onlyReplies"] = True
    if args.text_only:
        body["onlyText"] = True
    if args.since:
        body["since"] = args.since
    if args.until:
        body["until"] = args.until
    if args.sort:
        body["sort"] = args.sort
    if not body:
        raise SystemExit("至少给一个条件：--query / --phrase / --from-user / --hashtag 等")

    print("X 搜索（上限 %d 条，约 %d 积分）" % (args.limit, args.limit * COST_X_POST + COST_PER_CALL),
          file=sys.stderr)
    resp, items = _paged("POST", "/x/search", norm_x_post, args.limit, body=body)
    _emit(resp, items, "x_search", args.query or args.phrase or ",".join(args.from_user or []),
          "搜索-X", args)
    return 0


def cmd_reddit_search(args) -> int:
    body = {"query": args.query}
    if args.subreddit:
        body["subreddit"] = args.subreddit
    if args.subreddits:
        body["subreddits"] = args.subreddits
    if args.sort:
        body["sort"] = args.sort
    if args.time:
        body["time"] = args.time
    if args.nsfw:
        body["includeNsfw"] = True

    print("Reddit 搜索（上限 %d 条，约 %d 积分）" % (
        args.limit, args.limit * COST_REDDIT_POST + COST_PER_CALL), file=sys.stderr)
    resp, items = _paged("POST", "/reddit/search", norm_reddit_post, args.limit, body=body)
    _emit(resp, items, "reddit_search", args.query, "搜索-Reddit", args)
    return 0


def cmd_x_post(args) -> int:
    resp, meta = _http("GET", "/x/posts/" + urllib.parse.quote(args.id))
    _report_meta(meta)
    raw = _data(resp) or {}
    items = [norm_x_post(raw)] if isinstance(raw, dict) and raw else []
    _emit(resp, items, "x_post", args.id, "X 帖子", args)
    return 0


def cmd_reddit_post(args) -> int:
    resp, meta = _http("GET", "/reddit/posts/" + urllib.parse.quote(args.id))
    _report_meta(meta)
    raw = _data(resp) or {}
    items = [norm_reddit_post(raw)] if isinstance(raw, dict) and raw else []
    _emit(resp, items, "reddit_post", args.id, "Reddit 帖子", args)
    return 0


def cmd_comments(args) -> int:
    params = {"limit": min(100, args.limit), "depth": args.depth, "sort": args.sort}
    resp, meta = _http("GET", "/reddit/posts/%s/comments" % urllib.parse.quote(args.id),
                       params=params)
    _report_meta(meta)
    page = _data(resp) or []
    items = [norm_reddit_comment(c, args.id) for c in page if isinstance(c, dict)]
    _emit(resp, items, "reddit_comments", args.id, "Reddit 评论", args)
    return 0


def cmd_x_user(args) -> int:
    print("X 账号 @%s 的帖子（上限 %d 条）" % (args.user.lstrip("@"), args.limit), file=sys.stderr)
    resp, items = _paged("GET", "/x/users/%s/posts" % urllib.parse.quote(args.user.lstrip("@")),
                         norm_x_post, args.limit)
    _emit(resp, items, "x_user", args.user.lstrip("@"), "X 账号", args)
    return 0


def cmd_reddit_user(args) -> int:
    resp, items = _paged("GET", "/reddit/users/%s/posts" % urllib.parse.quote(args.user),
                         norm_reddit_post, args.limit)
    _emit(resp, items, "reddit_user", args.user, "Reddit 账号", args)
    return 0


def cmd_subreddit(args) -> int:
    if args.posts:
        print("r/%s %s 帖（上限 %d 条）" % (args.name, args.sort, args.limit), file=sys.stderr)
        resp, items = _paged("GET", "/reddit/subreddits/%s/posts" % urllib.parse.quote(args.name),
                             norm_reddit_post, args.limit, body={"sort": args.sort})
        _emit(resp, items, "subreddit_posts", args.name, "Reddit 社区", args)
        return 0
    resp, meta = _http("GET", "/reddit/subreddits/" + urllib.parse.quote(args.name))
    _report_meta(meta)
    d = _data(resp) or {}
    if args.json:
        print(json.dumps(d, ensure_ascii=False, indent=2))
    else:
        print("r/%s" % args.name)
        for k in ("title", "publicDescription", "subscribers", "activeUserCount",
                  "createdAt", "over18"):
            if k in d:
                print("  %-16s %s" % (k, str(d.get(k)).replace("\n", " ")[:300]))
    return 0


# ── Monitors（Weir 侧定时监控）────────────────────────────
def cmd_monitors(args) -> int:
    action = args.action
    if action == "list":
        resp, meta = _http("GET", "/monitors")
        _report_meta(meta)
        for m in _data(resp) or []:
            tgt = m.get("target") or {}
            desc = tgt.get("query") or tgt.get("subreddit") or tgt.get("handle") or tgt.get("postId") or ""
            print("%-38s %-8s %-18s %s" % (m.get("id"), m.get("schedule") or "",
                                           tgt.get("kind") or "", str(desc)[:60]))
        if args.json:
            print(json.dumps(_data(resp), ensure_ascii=False, indent=2))
        return 0

    if action == "create":
        if not args.kind:
            raise SystemExit("create 需要 --kind search|subreddit|subreddit-comments|"
                             "reddit-user|x-user|reddit-thread|x-thread")
        target: dict = {"kind": args.kind}
        if args.kind == "search":
            if not args.query:
                raise SystemExit("search 监控需要 --query")
            target["query"] = args.query
            target["sources"] = args.sources or ["x", "reddit"]
        elif args.kind in ("subreddit", "subreddit-comments", "subreddit_comments"):
            if not args.name:
                raise SystemExit("该监控需要 --name（子版块名，不带 r/）")
            target["kind"] = "subreddit" if args.kind == "subreddit" else "subreddit_comments"
            target["subreddit"] = args.name
            if args.query:
                target["query"] = args.query
        elif args.kind in ("reddit-user", "reddit_user"):
            if not args.name:
                raise SystemExit("该监控需要 --name（Reddit 用户名）")
            target["kind"] = "reddit_user"
            target["username"] = args.name
            target["include"] = args.include or "both"
        elif args.kind in ("x-user", "x_user"):
            if not args.name:
                raise SystemExit("该监控需要 --name（X 账号 @handle）")
            target["kind"] = "x_user"
            target["handle"] = args.name
        elif args.kind in ("reddit-thread", "reddit_thread", "x-thread", "x_thread"):
            if not args.post_id:
                raise SystemExit("thread 监控需要 --post-id")
            target["kind"] = args.kind.replace("-", "_")
            target["postId"] = args.post_id
        else:
            raise SystemExit("不认识的 --kind：%s" % args.kind)

        body = {"name": args.title or ("%s：%s" % (target["kind"], args.query or args.name or args.post_id)),
                "target": target,
                "schedule": args.schedule or "daily"}
        resp, meta = _http("POST", "/monitors", body=body)
        _report_meta(meta)
        m = _data(resp) or {}
        if isinstance(m, list):
            m = m[0] if m else {}
        print("已建监控：%s" % m.get("id"))
        print("  名称：%s　频率：%s" % (m.get("name"), m.get("schedule")))
        if args.json:
            print(json.dumps(m, ensure_ascii=False, indent=2))
        return 0

    if action == "run":
        if not args.id:
            raise SystemExit("run 需要 --id（监控 id）")
        resp, meta = _http("POST", "/monitors/%s/run" % urllib.parse.quote(args.id), body={})
        _report_meta(meta)
        print("已排队执行：%s" % json.dumps(_data(resp), ensure_ascii=False)[:200])
        return 0

    if action == "results":
        if not args.id:
            raise SystemExit("results 需要 --id（监控 id）")
        resp, meta = _http("GET", "/monitors/%s/results" % urllib.parse.quote(args.id),
                           params={"limit": args.limit})
        _report_meta(meta)
        rows = _data(resp) or []
        items = [{
            "id": str(r.get("externalId") or r.get("id") or ""),
            "title": (r.get("title") or r.get("body") or "")[:200],
            "url": r.get("url") or "",
            "published": r.get("firstSeenAt"),
            "stats": {"views": None, "likes": None, "comments": None},
            "_author_name": r.get("authorHandle") or "",
            "_community": r.get("communityName") or "",
            "_source": r.get("source") or "",
        } for r in rows if isinstance(r, dict)]
        _emit(resp, items, "monitor_results", args.id, "监控-" + (args.id or "")[:8], args)
        return 0

    if action == "delete":
        if not args.id:
            raise SystemExit("delete 需要 --id（监控 id）")
        resp, meta = _http("DELETE", "/monitors/" + urllib.parse.quote(args.id))
        _report_meta(meta)
        print("已删除监控 %s" % args.id)
        return 0

    raise SystemExit("monitors 的 action 只能是 list / create / run / results / delete")


# ── 命令行 ────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Weir（X / Reddit 公开数据）采集")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp, push=True):
        sp.add_argument("--json", action="store_true", help="把结果打印到 stdout")
        if push:
            # 默认入库：抓到的东西直接进「待做选题」，按 url 去重不会重复。
            # 只想看看、不想留痕时加 --no-push。
            sp.add_argument("--push", action=argparse.BooleanOptionalAction, default=True,
                            help="写入 outputs/_ideas.json 选题库（默认开启，--no-push 关闭）")

    sp = sub.add_parser("usage", help="查余额与免费额度")
    add_common(sp, push=False)
    sp.set_defaults(func=cmd_usage)

    sp = sub.add_parser("x-search", help="搜 X 帖子")
    sp.add_argument("--query", help="都必须出现的词；X 搜索语法原样透传")
    sp.add_argument("--phrase", help="精确短语")
    sp.add_argument("--any", nargs="+", help="至少出现其一")
    sp.add_argument("--exclude", nargs="+", help="都不能出现")
    sp.add_argument("--hashtag", nargs="+", help="话题标签（带不带 # 都行）")
    sp.add_argument("--from-user", nargs="+", dest="from_user", help="发帖账号")
    sp.add_argument("--to-user", nargs="+", dest="to_user", help="回复给谁")
    sp.add_argument("--mention", nargs="+", help="提到谁")
    sp.add_argument("--lang", help="语言，如 zh / en")
    sp.add_argument("--min-likes", type=int, dest="min_likes")
    sp.add_argument("--min-replies", type=int, dest="min_replies")
    sp.add_argument("--min-reposts", type=int, dest="min_reposts")
    sp.add_argument("--links", action="store_true", help="只要带链接的")
    sp.add_argument("--original", action="store_true", help="排除回复")
    sp.add_argument("--only-replies", action="store_true", dest="only_replies")
    sp.add_argument("--text-only", action="store_true", dest="text_only", help="排除带链接的")
    sp.add_argument("--since", help="ISO8601，如 2026-10-20T00:00:00Z")
    sp.add_argument("--until", help="ISO8601")
    sp.add_argument("--sort", choices=["latest", "top"])
    sp.add_argument("--limit", type=int, default=25)
    add_common(sp)
    sp.set_defaults(func=cmd_x_search)

    sp = sub.add_parser("reddit-search", help="搜 Reddit 帖子")
    sp.add_argument("--query", required=True, help="Reddit 搜索语法：词组、\"精确短语\"、OR、-排除、title: 等")
    sp.add_argument("--subreddit", help="限定一个社区（不带 r/）")
    sp.add_argument("--subreddits", nargs="+", help="限定多个社区（最多 25）")
    sp.add_argument("--sort", choices=["relevance", "hot", "top", "new", "comments"])
    sp.add_argument("--time", choices=["all", "year", "month", "week", "day", "hour"])
    sp.add_argument("--nsfw", action="store_true", help="包含 NSFW")
    sp.add_argument("--limit", type=int, default=25)
    add_common(sp)
    sp.set_defaults(func=cmd_reddit_search)

    sp = sub.add_parser("x-post", help="单条 X 帖子")
    sp.add_argument("--id", required=True)
    add_common(sp)
    sp.set_defaults(func=cmd_x_post)

    sp = sub.add_parser("reddit-post", help="单条 Reddit 帖子")
    sp.add_argument("--id", required=True, help="帖子 id，不带 t3_")
    add_common(sp)
    sp.set_defaults(func=cmd_reddit_post)

    sp = sub.add_parser("comments", help="Reddit 评论树")
    sp.add_argument("--id", required=True, help="帖子 id，不带 t3_")
    sp.add_argument("--limit", type=int, default=100)
    sp.add_argument("--depth", type=int, default=10, help="回复层数，1 只看顶层")
    sp.add_argument("--sort", default="confidence",
                    choices=["confidence", "top", "new", "controversial", "old", "random", "qa", "live"])
    add_common(sp)
    sp.set_defaults(func=cmd_comments)

    sp = sub.add_parser("x-user", help="X 账号的帖子")
    sp.add_argument("--user", required=True, help="@handle 或数字 id")
    sp.add_argument("--limit", type=int, default=25)
    add_common(sp)
    sp.set_defaults(func=cmd_x_user)

    sp = sub.add_parser("reddit-user", help="Reddit 账号的帖子")
    sp.add_argument("--user", required=True, help="用户名，不带 u/")
    sp.add_argument("--limit", type=int, default=25)
    add_common(sp)
    sp.set_defaults(func=cmd_reddit_user)

    sp = sub.add_parser("subreddit", help="子版块信息或帖子列表")
    sp.add_argument("--name", required=True, help="社区名，不带 r/")
    sp.add_argument("--posts", action="store_true", help="列帖子（不加则只看社区信息）")
    sp.add_argument("--sort", default="hot", choices=["hot", "new", "rising", "top", "controversial"])
    sp.add_argument("--limit", type=int, default=25)
    add_common(sp)
    sp.set_defaults(func=cmd_subreddit)

    sp = sub.add_parser("monitors", help="Weir 侧定时监控（增删查、立即跑、拉新结果）")
    sp.add_argument("action", choices=["list", "create", "run", "results", "delete"])
    sp.add_argument("--id", help="监控 id（run/results/delete 用）")
    sp.add_argument("--title", help="监控名称")
    sp.add_argument("--kind", help="search / subreddit / subreddit-comments / reddit-user / x-user / reddit-thread / x-thread")
    sp.add_argument("--query", help="search 监控的关键词")
    sp.add_argument("--sources", nargs="+", choices=["x", "reddit"], help="search 监控盯哪些平台")
    sp.add_argument("--name", help="子版块名 / Reddit 用户名 / X handle")
    sp.add_argument("--include", choices=["posts", "comments", "both"], help="reddit-user 监控包含什么")
    sp.add_argument("--post-id", dest="post_id", help="thread 监控的帖子 id")
    sp.add_argument("--schedule", choices=["manual", "hourly", "daily", "weekly"], help="默认 daily")
    sp.add_argument("--limit", type=int, default=50, help="results 拉多少条")
    add_common(sp)
    sp.set_defaults(func=cmd_monitors)

    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
