#!/usr/bin/env python3
"""link_reader.py — 把一条内容链接读成「文案」。

选题库点「做内容」时先用它把链接里的原文/口播提取出来，再交给对话模型出建议。
确定性环节（抓取/下载/转写）全在这里，模型只负责理解与创作。

用法（相对项目根）：
    python skills/shared/scripts/link_reader.py read --url "https://www.douyin.com/video/xxx" --json
    python skills/shared/scripts/link_reader.py read --url "..." --no-asr      # 只取简介，不转写
    python skills/shared/scripts/link_reader.py read --url "..." --refresh     # 忽略缓存重读

支持：
- 抖音视频（douyin.com/video/<id>、iesdouyin、v.douyin.com 短链）：TikHub 取标题/简介，
  下载视频后 faster-whisper 转写口播文案（asr.py，中文）；详情取不到时退回只给简介。
- YouTube（youtube.com / youtu.be）：先取平台字幕（含自动字幕），取不到再下音频转写。
- 其它网页：抓 HTML 正文，去掉脚本/导航/页脚。

输出（--json）：
    {"ok":true,"kind":"douyin","url":...,"title":...,"author":...,"desc":...,
     "transcript":...,"text":...,"stats":{...},"warnings":[...],"cached":false}

缓存：outputs/_linkcache/<url sha1>.json，默认 7 天；--refresh 强制重读。
退出码：0 读到内容（含只有简介的降级）；3 完全读不到（stdout 仍有一份 {"ok":false,...}）。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

if __package__:
    from .output_paths import PROJECT_ROOT as ROOT
else:
    from output_paths import PROJECT_ROOT as ROOT
SHARED = ROOT / "skills" / "shared" / "scripts"
ASR = SHARED / "asr.py"
ENV_FILE = ROOT / ".env"
CACHE_DIR = ROOT / "outputs" / "_linkcache"

CACHE_TTL = 7 * 24 * 3600
MAX_ASR_SECONDS = 600          # 超过 10 分钟的视频不做转写，只给简介（CPU 转写太慢）
MAX_DOWNLOAD_BYTES = 120 * 1024 * 1024

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
TIKHUB = "https://api.tikhub.io"
DOUYIN_APIS = (
    "/api/v1/douyin/app/v3/fetch_one_video",
    "/api/v1/douyin/web/fetch_one_video",
)
DOUYIN_COMMENTS_API = "/api/v1/douyin/web/fetch_video_comments"

_YT_HOSTS = ("youtube.com", "youtu.be", "m.youtube.com")
_DY_HOSTS = ("douyin.com", "iesdouyin.com")


# ── 基础 ──────────────────────────────────────────────────
def _env(name: str) -> str:
    """先看进程环境，再读项目根 .env（不回显、不导出）。"""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    if not ENV_FILE.is_file():
        return ""
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip("\"'")
    return ""


def _get(url: str, *, timeout: int = 60, headers: dict | None = None,
         retries: int = 3) -> tuple[bytes, dict]:
    """GET 并返回 (body, headers)。带 UA；TikHub 的 WAF 会拦空 UA。"""
    hdrs = {"User-Agent": UA, "Accept": "text/html,application/json,*/*"}
    if headers:
        hdrs.update(headers)
    last: Exception | None = None
    for i in range(max(1, retries)):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(), dict(resp.headers)
        except Exception as exc:  # noqa: BLE001 — 网络异常种类多，统一重试
            last = exc
            if i < retries - 1:
                time.sleep(1.5 * (i + 1))
    raise last  # type: ignore[misc]


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _short(text: str, limit: int = 120) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


# ── 缓存 ──────────────────────────────────────────────────
def _reddit_id(url: str) -> str:
    host = _host(url)
    if host == "reddit.com" or host.endswith(".reddit.com"):
        match = re.search(r"/comments/([a-z0-9]+)(?:/|$)", urllib.parse.urlsplit(url).path, re.I)
        if match:
            return match[1].lower()
    return ""


def _cache_path(url: str) -> Path:
    post = _reddit_id(url)
    key = "reddit:" + post if post else url
    return CACHE_DIR / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")


def purge_cache() -> None:
    if not CACHE_DIR.is_dir():
        return
    for path in CACHE_DIR.iterdir():
        if not re.fullmatch(r"[0-9a-f]{40}\.json", path.name) or path.is_symlink():
            continue
        try:
            if time.time() - path.stat().st_mtime >= CACHE_TTL:
                path.unlink(missing_ok=True)
        except OSError:
            continue


def extract_url(raw: str) -> str:
    """从纯链接或分享文案中提取第一个 HTTP(S) 链接，并去掉尾部标点。"""
    m = re.search(r"https?://[^\s<>\"']+", str(raw or ""))
    if not m:
        return ""
    return m.group(0).rstrip("，。！？；：、,.!?;:)]}）】》")


def _load_cache(
    url: str,
    want_asr: bool,
    want_comments: bool = False,
    want_stats: bool = True,
    need_video: bool = False,
    prefer_cli: bool = True,
) -> dict | None:
    if need_video:
        return None
    path = _cache_path(url)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or time.time() - float(data.get("created") or 0) >= CACHE_TTL:
            return None
    except (OSError, ValueError, TypeError):
        return None
    if data.get("kind") == "article" and not data.get("article_source"):
        return None  # 旧网页缓存可能已被截断
    if data.get("cli_auth_required") and not data.get("transcript"):
        return None
    # 图文正文和视频口播都可以复用，残缺的图文下次重新识别。
    if want_asr and data.get('kind') in ('douyin', 'youtube'):
        if not (data.get('transcript') or data.get('page_texts')) or data.get('incomplete'):
            return None
    # 上次未走 TikHub（无 stats）、这次需要 stats：当作没缓存，重新读
    if want_stats and data.get("kind") == "douyin" and not data.get("stats"):
        return None
    # 上次没拉评论、这次要求带评论：当作没缓存，重新读
    if want_comments and data.get("kind") == "douyin" and "comments" not in data:
        return None
    if (
        prefer_cli
        and want_asr
        and data.get("kind") == "douyin"
        and data.get("transcript_source") != "douyin-open-cli"
        and not data.get("transcript")
    ):
        return None
    data["cached"] = True
    return data


def _save_cache(url: str, data: dict) -> None:
    if not data.get("ok"):
        return
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in data.items() if k not in ("video_file", "video_bytes")}
    payload["created"] = time.time()
    fd, name = tempfile.mkstemp(dir=CACHE_DIR, suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
        tmp.replace(_cache_path(url))
    finally:
        tmp.unlink(missing_ok=True)
    data["created"] = payload["created"]


# ── 抖音 ──────────────────────────────────────────────────
def _extract_douyin_id_from_str(text: str) -> str:
    m = re.search(r"/(?:video|note|slides)/(\d{6,})", text)
    if m:
        return m.group(1)
    m = re.search(r"[?&]modal_id=(\d{6,})", text)
    if m:
        return m.group(1)
    return ""


def _douyin_id(url: str) -> str:
    """从各种抖音链接形态里拿作品 id；短链先跟随跳转读最终 URL，再兜底扫页面。"""
    found = _extract_douyin_id_from_str(url)
    if found:
        return found
    host = _host(url)
    if host.endswith("douyin.com"):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,*/*",
            })
            with urllib.request.urlopen(req, timeout=30) as resp:
                final_url = resp.geturl() or ""
                found = _extract_douyin_id_from_str(final_url)
                if found:
                    return found
                text = resp.read().decode("utf-8", "replace")
                found = _extract_douyin_id_from_str(text)
                if found:
                    return found
        except Exception:
            pass
        m = re.search(r"(\d{15,})", url)
        if m:
            return m.group(1)
    return ""


def _tikhub_get(path: str, params: dict) -> dict:
    token = _env("TIKHUB_API_KEY")
    if not token:
        raise RuntimeError("未配置 TIKHUB_API_KEY")
    url = TIKHUB + path + "?" + urllib.parse.urlencode(params)
    body, _ = _get(url, timeout=90, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
    }, retries=3)
    data = json.loads(body.decode("utf-8", "replace"))
    if data.get("code") not in (200, None) and not data.get("data"):
        detail = data.get("detail") or {}
        msg = detail.get("message_zh") or detail.get("message") or data.get("message") or ""
        raise RuntimeError(str(msg)[:160] or "TikHub 返回异常")
    return data


def _douyin_detail(aweme_id: str) -> tuple[dict, list[str]]:
    errors: list[str] = []
    for path in DOUYIN_APIS:
        try:
            data = _tikhub_get(path, {"aweme_id": aweme_id})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path.rsplit('/', 1)[-1]}: {_short(exc, 80)}")
            continue
        detail = (data.get("data") or {}).get("aweme_detail") or data.get("aweme_detail")
        if isinstance(detail, dict) and detail:
            return detail, errors
        errors.append(f"{path.rsplit('/', 1)[-1]}: 无 aweme_detail")
    return {}, errors


def _douyin_media_urls(detail: dict) -> list[str]:
    """优先挑体积最小的清晰度流（转写只要音频），最后回退默认 play_addr。"""
    video = detail.get("video") or {}
    variants: list[tuple[int, int, list[str]]] = []
    for br in video.get("bit_rate") or []:
        if not isinstance(br, dict):
            continue
        pa = br.get("play_addr") or {}
        ulist = [u for u in (pa.get("url_list") or []) if isinstance(u, str) and u.startswith("http")]
        if not ulist:
            continue
        size = int(pa.get("data_size") or 0)
        rate = int(br.get("bit_rate") or 0)
        variants.append((size if size > 0 else 10**12, rate if rate > 0 else 10**12, ulist))
    variants.sort(key=lambda item: (item[0], item[1]))

    ordered: list[str] = []
    seen: set[str] = set()
    for _, _, ulist in variants[:2]:
        for u in ulist:
            if u not in seen:
                seen.add(u)
                ordered.append(u)
    fallback = ((video.get("play_addr") or {}).get("url_list") or [])
    for u in fallback:
        if isinstance(u, str) and u.startswith("http") and u not in seen:
            seen.add(u)
            ordered.append(u)
    return ordered


def _download(url: str, dest: Path, *, max_seconds: float = 90.0, min_bps: float = 0.0) -> str:
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Referer": "https://www.douyin.com/",
            "Accept": "*/*",
        })
        started = time.monotonic()
        with urllib.request.urlopen(req, timeout=25) as resp:
            total = 0
            with dest.open("wb") as fh:
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise RuntimeError("视频超过 120MB，放弃下载")
                    fh.write(chunk)
                    elapsed = time.monotonic() - started
                    if elapsed > max_seconds:
                        raise RuntimeError("下载超时，切换备用节点")
                    if min_bps > 0 and elapsed >= 8.0 and (total / elapsed) < min_bps:
                        raise RuntimeError("节点限速，切换备用节点")
        if dest.stat().st_size < 1024:
            raise RuntimeError("下载到的文件是空的")
        return ""
    except Exception as exc:  # noqa: BLE001
        return _short(exc, 160)


def _transcribe(media: Path, model: str, language: str = "zh") -> tuple[str, str]:
    """复用 asr.py 转写，返回 (文本, 错误)。"""
    out = media.with_suffix(".txt")
    cmd = [sys.executable, str(ASR), "transcribe", "-i", str(media), "-o", str(out),
           "--format", "txt", "--model", model, "--language", language, "--beam-size", "1"]
    # 子进程 stdout 被重定向到管道时，asr.py 的 ✅/中文进度行会按 GBK 编码直接崩；
    # 显式要求 UTF-8（与 web 启动 Easel 时的处理一致）。
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=1800, env=env)
    except subprocess.TimeoutExpired:
        return "", "转写超时（30 分钟）"
    if proc.returncode != 0:
        # 文件已经写出来就算成功：asr.py 偶尔在“打印汇总”这一步因控制台编码报错退出
        try:
            done = out.read_text(encoding="utf-8").strip()
        except Exception:
            done = ""
        if done:
            return done, ""
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-4:])
        return "", f"asr.py 退出码 {proc.returncode}：{_short(tail, 200)}"
    try:
        text = out.read_text(encoding="utf-8").strip()
    except Exception:
        return "", "转写文件读取失败"
    if not text:
        return "", "转写结果为空（可能是纯音乐/静音）"
    return text, ""


def _fetch_douyin_comments(aweme_id: str, limit: int) -> list[dict]:
    """拉取单页抖音热评并按点赞降序归一化。"""
    count = min(max(1, int(limit)), 30)
    data = _tikhub_get(DOUYIN_COMMENTS_API, {"aweme_id": aweme_id, "cursor": 0, "count": count})
    raw_list = (data.get("data") or {}).get("comments")
    if not isinstance(raw_list, list):
        return []
    comments: list[dict] = []
    for c in raw_list:
        if not isinstance(c, dict):
            continue
        text = " ".join(str(c.get("text") or "").split())
        if not text:
            continue
        user = c.get("user") if isinstance(c.get("user"), dict) else {}
        try:
            likes = int(c.get("digg_count") or 0)
        except (TypeError, ValueError):
            likes = 0
        try:
            replies = int(c.get("reply_comment_total") or 0)
        except (TypeError, ValueError):
            replies = 0
        comments.append({
            "text": text[:300],
            "likes": likes,
            "replies": replies,
            "author": str(user.get("nickname") or "").strip(),
            "ip": str(c.get("ip_label") or "").strip(),
        })
    comments.sort(key=lambda item: item["likes"], reverse=True)
    return comments[:count]


def _find_douyin_cli() -> str:
    """定位本机 douyin-open-cli 可执行文件。"""
    found = shutil.which("douyin-open-cli")
    if found:
        return found
    cand = Path.home() / "AppData" / "Local" / "douyin-open-cli" / "bin" / "douyin-open-cli.exe"
    return str(cand) if cand.is_file() else ""


def _douyin_cli_video_text(aweme_id: str) -> tuple[str, str, bool]:
    """用抖音官方 douyin-open-cli 免费获取作品口播文本。返回 (text, err, auth_required)。"""
    cli = _find_douyin_cli()
    if not cli:
        return "", "", False
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(
            [cli, "video", "text", "--video-id", str(aweme_id)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=25, env=env,
        )
    except subprocess.TimeoutExpired:
        return "", "douyin-open-cli 请求超时", False
    except Exception as exc:  # noqa: BLE001
        return "", _short(exc, 120), False

    raw = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    try:
        payload = json.loads(raw) if raw else {}
    except Exception:
        return "", _short(raw or f"CLI 退出码 {proc.returncode}", 120), False

    if isinstance(payload, dict) and payload.get("ok"):
        inner = (payload.get("data") or {}).get("data")
        text = str((inner or {}).get("high_quality_text") or "").strip()
        if text:
            return text, "", False
        return "", "官方接口未返回该视频文本", False

    err = payload.get("error") if isinstance(payload, dict) else {}
    code = str((err or {}).get("code") or "")
    msg = str((err or {}).get("message") or (payload.get("data") or {}).get("err_msg") or "")
    low = f"{code} {msg}".lower()
    if code in ("AUTH_REQUIRED", "AUTH_REFRESH_FAILED") or any(k in low for k in ("auth", "登录", "login", "token")):
        return "", "抖音官方 CLI 未登录或登录已过期，请先扫码登录", True
    return "", _short(msg or code or f"CLI 退出码 {proc.returncode}", 120), False


def _slide_text(images: list, out: dict) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    from douyin_data import _pick_image_url
    from story_ocr import recognize

    out.pop('transcript', None)
    out['text'] = ''
    out['image_count'] = len(images)
    with tempfile.TemporaryDirectory(prefix='story-pages-') as tmp:
        def download(item):
            index, image = item
            path = Path(tmp) / f'{index}.jpg'
            url = _pick_image_url(image) if isinstance(image, dict) else ''
            if url and not _download(url, path, max_seconds=30):
                return path
            return None

        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                files = list(pool.map(download, enumerate(images)))
            texts = iter(recognize([p for p in files if p]))
            pages = [next(texts) if path else '' for path in files]
        except (ValueError, ImportError, OSError, subprocess.SubprocessError) as exc:
            out.update(ok=False, incomplete=True, error='图文识别失败，请补充正文。' + str(exc)[:100])
            return out
    missing = [str(i) for i, text in enumerate(pages, 1) if not text.strip()]
    out.update(page_texts=pages, text='\n'.join(f'P{i} {t}' for i, t in enumerate(pages, 1)),
               incomplete=bool(missing), ok=not missing)
    if missing:
        out['error'] = '图文第 ' + '、'.join(missing) + ' 页未读到文字，请核实空白页或补正文。'
    return out


def _read_douyin(
    url: str,
    want_asr: bool,
    model: str,
    comments_limit: int = 0,
    with_stats: bool = True,
    prefer_cli: bool = False,
    save_video_to: str = "",
    cached_transcript: str = "",
    cached_source: str = "",
) -> dict:
    out: dict = {"ok": False, "kind": "douyin", "url": url, "warnings": []}
    aweme_id = _douyin_id(url)
    if not aweme_id:
        out["error"] = "没从链接里认出抖音作品 id"
        return out
    out["aweme_id"] = aweme_id

    if prefer_cli and want_asr:
        cli_text, cli_err, cli_auth_req = _douyin_cli_video_text(aweme_id)
        if cli_text:
            out["transcript"] = cli_text
            out["transcript_source"] = "douyin-open-cli"
            out["title"] = _short(cli_text.splitlines()[0], 60) or f"抖音视频 {aweme_id}"
            out["ok"] = True
        elif cli_auth_req:
            out["cli_auth_required"] = True
            out["warnings"].append("抖音官方 CLI 未登录或授权已过期，已自动切本地语音转写")
        elif cli_err:
            out["warnings"].append(f"官方 CLI 未返回口播（{cli_err}）")

    if want_asr and not out.get("transcript") and cached_transcript:
        out["transcript"] = cached_transcript
        out["transcript_source"] = cached_source or "cache"

    need_tikhub = bool(
        with_stats
        or comments_limit > 0
        or save_video_to
        or (want_asr and not out.get("transcript"))
    )
    if not need_tikhub and out.get("transcript"):
        out["ok"] = True
        out["text"] = out["transcript"]
        return out

    detail, errors = _douyin_detail(aweme_id)
    if not detail:
        if out.get("transcript"):
            out["ok"] = True
            out["text"] = out["transcript"]
            if errors:
                out["warnings"].append(f"TikHub 详情获取失败（{'；'.join(errors)}），已保留官方 CLI 口播稿")
            return out
        out["error"] = "TikHub 取不到作品详情" + ("（" + "；".join(errors) + "）" if errors else "")
        return out

    desc = (detail.get("desc") or "").strip()
    author = ((detail.get("author") or {}).get("nickname") or "").strip()
    stats_raw = detail.get("statistics") or {}
    stats = {}
    for key, name in (
        ("play_count", "views"),
        ("digg_count", "likes"),
        ("comment_count", "comments"),
        ("collect_count", "collects"),
        ("share_count", "shares"),
    ):
        val = stats_raw.get(key)
        if isinstance(val, int) and val >= 0:
            stats[name] = val
    duration = ((detail.get("video") or {}).get("duration") or 0) / 1000.0
    tags = [
        t.get("cha_name")
        for t in (detail.get("text_extra") or [])
        if isinstance(t, dict) and t.get("cha_name")
    ]
    published = ""
    create_ts = detail.get("create_time")
    if isinstance(create_ts, (int, float)) and create_ts > 0:
        try:
            published = datetime.fromtimestamp(create_ts, tz=timezone.utc).isoformat()
        except Exception:
            published = ""

    out.update({
        "ok": True, "aweme_id": aweme_id, "author": author, "desc": desc,
        "title": _short(desc.splitlines()[0] if desc else "", 60) or out.get("title") or f"抖音视频 {aweme_id}",
        "stats": stats, "duration": round(duration, 1), "tags": tags,
        **({"published": published} if published else {}),
    })

    if comments_limit > 0:
        try:
            out["comments"] = _fetch_douyin_comments(aweme_id, comments_limit)
        except Exception as exc:  # noqa: BLE001
            out["warnings"].append(f"评论抓取失败：{_short(exc, 120)}")
            out["comments"] = []

    images = detail.get('images') or (detail.get('image_post_info') or {}).get('images')
    if images and want_asr and not save_video_to:
        return _slide_text(images, out)

    need_download = bool(save_video_to) or (want_asr and not out.get("transcript"))
    if not need_download:
        out["text"] = out.get("transcript") or desc
        return out
    if not save_video_to and duration > MAX_ASR_SECONDS:
        out["warnings"].append(f"视频 {int(duration)} 秒，超过 {MAX_ASR_SECONDS} 秒不做转写，只给简介")
        out["text"] = desc
        return out

    urls = _douyin_media_urls(detail)
    if not urls:
        out["warnings"].append("作品里没有可下载的视频地址，只给简介")
        out["text"] = out.get("transcript") or desc
        return out

    with tempfile.TemporaryDirectory(prefix="easel-link-") as tmp:
        media = Path(tmp) / "video.mp4"
        err = ""
        for idx, cand in enumerate(urls):
            has_more = idx < len(urls) - 1
            err = _download(
                cand,
                media,
                max_seconds=45.0 if has_more else 120.0,
                min_bps=250_000.0 if has_more else 0.0,
            )
            if not err:
                break
        if err:
            out["warnings"].append(f"视频下载失败：{err}")
            out["text"] = out.get("transcript") or desc
            return out

        if save_video_to:
            dst = Path(save_video_to)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(media, dst)
            out["video_file"] = str(dst)
            out["video_bytes"] = dst.stat().st_size

        if want_asr and not out.get("transcript"):
            text, terr = _transcribe(media, model, "zh")
            if terr:
                out["warnings"].append(f"口播转写失败：{terr}")
            else:
                out["transcript"] = text
                out["transcript_source"] = f"faster-whisper-{model}"

    out["text"] = out.get("transcript") or desc
    return out


# ── YouTube ───────────────────────────────────────────────
def _vtt_text(path: Path) -> str:
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if (not line or line.startswith(("WEBVTT", "NOTE", "Kind:", "Language:"))
                or "-->" in line or line.isdigit()):
            continue
        line = re.sub(r"<[^>]+>", "", line)
        line = re.sub(r"&[a-z]+;", " ", line)
        line = " ".join(line.split())
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    # 自动字幕会滚动重复整行，去掉相邻行互相包含的残句
    merged: list[str] = []
    for line in lines:
        if merged and (line in merged[-1]):
            continue
        if merged and (merged[-1] in line):
            merged[-1] = line
            continue
        merged.append(line)
    return "\n".join(merged)


def _read_youtube(url: str, want_asr: bool, model: str) -> dict:
    out: dict = {"ok": False, "kind": "youtube", "url": url, "warnings": []}
    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        out["error"] = "当前 Python 没有 yt_dlp"
        return out

    title = ""
    with tempfile.TemporaryDirectory(prefix="easel-link-") as tmp:
        tmpdir = Path(tmp)
        opts = {
            "skip_download": True, "writesubtitles": True, "writeautomaticsub": True,
            "subtitleslangs": ["zh-Hans", "zh-CN", "zh", "en"],
            "subtitlesformat": "vtt", "outtmpl": str(tmpdir / "%(id)s.%(ext)s"),
            "quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 30,
        }
        info = None
        try:
            import yt_dlp as yt
            with yt.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as exc:  # noqa: BLE001
            out["warnings"].append(f"字幕获取失败：{_short(exc, 120)}")
        if isinstance(info, dict):
            title = (info.get("title") or "").strip()
            out["author"] = (info.get("uploader") or "").strip()
            if info.get("duration"):
                out["duration"] = round(float(info["duration"]), 1)
            out["desc"] = _short((info.get("description") or "").strip(), 4000)
        vtts = sorted(tmpdir.glob("*.vtt"),
                      key=lambda p: (len(p.stem.split(".")), p.stat().st_size), reverse=True)
        for vtt in vtts:
            text = _vtt_text(vtt)
            if len(text) >= 40:
                out.update({"ok": True, "transcript": text, "text": text,
                            "title": _short(title or vtt.stem, 80)})
                return out

        if not want_asr:
            out.update({"ok": bool(out.get("desc") or title), "text": out.get("desc", ""),
                        "title": _short(title, 80) or "YouTube 视频"})
            if not out["ok"]:
                out["error"] = "没有字幕，也没有拿到视频信息"
            return out

        audio_opts = {
            "format": "bestaudio/best", "outtmpl": str(tmpdir / "audio.%(ext)s"),
            "quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 30,
        }
        try:
            import yt_dlp as yt
            with yt.YoutubeDL(audio_opts) as ydl:
                ydl.extract_info(url, download=True)
        except Exception as exc:  # noqa: BLE001
            out["warnings"].append(f"音频下载失败：{_short(exc, 140)}")
            out.update({"ok": bool(out.get("desc") or title), "text": out.get("desc", ""),
                        "title": _short(title, 80) or "YouTube 视频"})
            if not out["ok"]:
                out["error"] = "字幕和音频都取不到"
            return out
        files = sorted(tmpdir.glob("audio.*"), key=lambda p: p.stat().st_size, reverse=True)
        if not files:
            out["error"] = "下载完成但没有音频文件"
            return out
        text, terr = _transcribe(files[0], model, "auto")
    if terr:
        out["warnings"].append(f"口播转写失败：{terr}")
        out.update({"ok": bool(out.get("desc") or title), "text": out.get("desc", ""),
                    "title": _short(title, 80) or "YouTube 视频"})
        return out
    out.update({"ok": True, "transcript": text, "text": text,
                "title": _short(title, 80) or "YouTube 视频"})
    return out


# ── 普通网页 ──────────────────────────────────────────────
def _decode(raw: bytes, headers: dict) -> str:
    ctype = (headers.get("Content-Type") or headers.get("content-type") or "").lower()
    m = re.search(r"charset=([\w-]+)", ctype)
    encs = [m.group(1)] if m else []
    encs += ["utf-8", "gb18030"]
    for enc in encs:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _read_article(url: str) -> dict:
    out: dict = {"ok": False, "kind": "article", "url": url, "warnings": []}
    try:
        raw, headers = _get(url, timeout=20, retries=1)
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"抓取失败：{_short(exc, 160)}"
        return out
    html = _decode(raw, headers)
    title = ""
    text = ""
    try:
        from lxml import html as LH
        doc = LH.fromstring(html)
        title = " ".join((doc.xpath("//title/text()") or [""])[0].split())
        for bad in doc.xpath("//script|//style|//noscript|//nav|//footer|//header|//aside|//form|//svg"):
            bad.drop_tree()
        if _reddit_id(url):
            roots = doc.xpath('//shreddit-post//*[@slot="text-body"] | //*[@id="siteTable"]//*[contains(concat(" ",normalize-space(@class)," ")," usertext-body ")]')
        else:
            roots = (doc.xpath('//*[@id="js_content" or @itemprop="articleBody"]')
                     or doc.xpath("//article") or doc.xpath("//main")
                     or doc.xpath('//body[count(.//p) >= 2]'))
        if not roots:
            out["error"] = "没有找到独立的正文区域，请打开原链接并粘贴全文。"
            return out
        root = roots[0]
        for el in root.iterdescendants():
            if el.tag in ("p", "div", "li", "section", "br", "h1", "h2", "h3", "blockquote"):
                el.tail = "\n" + (el.tail or "")
        text = "\n".join(line.strip() for line in root.text_content().splitlines() if line.strip())
    except Exception as exc:
        out["error"] = f"正文解析失败：{_short(exc, 100)}"
        return out
    if text in {"[removed]", "[deleted]", title} or re.search(
            r"^(?:please log in to continue|sign in to continue|登录后查看全文|访问验证|安全验证)", text, re.I):
        text = ""
    out["article_source"] = "web"
    out.update({"ok": bool(text), "title": _short(title, 80) or _host(url),
                "text": text, "chars": len(text)})
    if not text:
        out["error"] = "页面里没抓到可读正文（可能需要登录或由 JS 渲染）"
    return out


# ── 入口 ──────────────────────────────────────────────────
def read_link(
    url: str,
    *,
    want_asr: bool = True,
    model: str = "small",
    refresh: bool = False,
    comments_limit: int = 0,
    with_stats: bool = True,
    prefer_cli: bool = False,
    save_video_to: str = "",
) -> dict:
    url = extract_url(url)
    if not re.match(r"^https?://", url, re.I):
        return {"ok": False, "url": url, "error": "只支持 http(s) 链接"}
    cached_transcript = ""
    cached_source = ""
    if not refresh:
        cached = _load_cache(
            url,
            want_asr,
            want_comments=comments_limit > 0,
            want_stats=with_stats,
            need_video=bool(save_video_to),
            prefer_cli=prefer_cli,
        )
        if cached:
            return cached
        try:
            cp = _cache_path(url)
            if cp.is_file():
                raw_c = json.loads(cp.read_text(encoding="utf-8"))
                if isinstance(raw_c, dict) and time.time() - float(raw_c.get("created") or 0) <= CACHE_TTL:
                    cached_transcript = str(raw_c.get("transcript") or "").strip()
                    cached_source = str(raw_c.get("transcript_source") or "").strip()
        except Exception:
            pass

    host = _host(url)
    if any(host == h or host.endswith("." + h) for h in _DY_HOSTS):
        result = _read_douyin(
            url,
            want_asr,
            model,
            comments_limit=comments_limit,
            with_stats=with_stats,
            prefer_cli=prefer_cli,
            save_video_to=save_video_to,
            cached_transcript=cached_transcript,
            cached_source=cached_source,
        )
    elif any(host == h or host.endswith("." + h) for h in _YT_HOSTS):
        result = _read_youtube(url, want_asr, model)
    else:
        result = _read_article(url)

    result["url"] = url
    # 网络请求期间可能已在另一窗口手动补齐原文，以人工保存的版本为准。
    if not refresh and not save_video_to:
        current = _load_cache(url, False, want_stats=False)
        if current and current.get("article_source") == "manual":
            return current
    result["chars"] = len(result.get("text") or "")
    try:
        if not result.get("incomplete"):
            _save_cache(url, result)
    except OSError:
        result.setdefault("warnings", []).append("读取成功，但本地缓存写入失败")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="把内容链接读成文案（抖音/YouTube/网页）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("read", help="读取一条链接")
    p.add_argument("--url", required=True, help="内容链接或分享文案")
    p.add_argument("--json", action="store_true", help="以 JSON 打印结果")
    p.add_argument("--no-asr", action="store_true", help="不转写口播（快，只取标题/简介/正文）")
    p.add_argument("--refresh", action="store_true", help="忽略缓存重新读")
    p.add_argument("--comments", type=int, default=0, help="顺带抓取高赞评论条数（抖音支持，最多 30）")
    p.add_argument("--no-stats", action="store_true", help="跳过额外统计要求")
    p.add_argument("--use-cli", action="store_true", help="优先尝试抖音官方 douyin-open-cli（仅自己作品有效）")
    p.add_argument("--no-cli", action="store_true", help="跳过抖音官方 douyin-open-cli（默认已跳过）")
    p.add_argument("--save-video", default="", help="把下载的小体积原片另存到指定路径")
    p.add_argument("--model", default=os.environ.get("EASEL_LINK_ASR_MODEL", "small"),
                   help="转写模型：tiny/base/small/medium/large-v3（默认 small）")
    args = parser.parse_args()

    result = read_link(
        args.url,
        want_asr=not args.no_asr,
        model=args.model,
        refresh=args.refresh,
        comments_limit=max(0, args.comments),
        with_stats=not args.no_stats,
        prefer_cli=bool(args.use_cli and not args.no_cli),
        save_video_to=args.save_video,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(f"[{result.get('kind')}] ok={result.get('ok')} 标题：{result.get('title', '')}")
        if result.get("error"):
            print(f"错误：{result['error']}")
        for warn in result.get("warnings") or []:
            print(f"提示：{warn}")
        if result.get("text"):
            print("\n--- 文案 ---\n" + result["text"])
    return 0 if result.get("ok") else 3


if __name__ == "__main__":
    raise SystemExit(main())
