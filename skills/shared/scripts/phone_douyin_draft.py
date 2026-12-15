"""Push Easel works (image sets or videos) into Android Douyin's local Draft Box.

Uses `adbutils` + `uiautomator2` over the already-running ADB daemon (compatible
with 「安卓投屏」 without restarting or killing its ADB server).

HARD SAFETY CONTRACT:
- Never clicks 「发作品」, 「发布」, 「立即发布」, 「限时日常」, or 「发私密」.
- Only saves drafts via Douyin's explicit 「存草稿」 action.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

DOUYIN_PKG = "com.ss.android.ugc.aweme"
DOUYIN_SHARE_COMPONENT = f"{DOUYIN_PKG}/com.ss.android.ugc.aweme.share.ui.SystemShareNewActivity"
ALBUM_NAME = "EaselDraft"
REMOTE_DIR = f"/sdcard/DCIM/{ALBUM_NAME}"
REMOTE_SHARE_DEX = "/data/local/tmp/easel_share.dex"
LOCAL_SHARE_DEX = Path(__file__).resolve().parent / "easel_share.dex"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}

# Hard safety denylist — NEVER allow any click on nodes whose text/desc contains these.
FORBIDDEN_CLICK_WORDS = (
    "发作品",
    "立即发布",
    "确认发布",
    "限时日常",
    "发私密",
    "公开发布",
)

_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
_NUM_RE = re.compile(r"(\d+)")
_NEXT_COUNT_RE = re.compile(r"下一步\s*[（(](\d+)[)）]")
_MEDIASTORE_ROW_RE = re.compile(r"_id=(\d+).*?_display_name=([^,\r\n]+)")
_START_RESULT_RE = re.compile(r"START_RESULT=(-?\d+)")


def _natural_key(path: Path) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in _NUM_RE.split(path.name)]


def _parse_bounds(raw: str | None) -> tuple[int, int, int, int, int, int] | None:
    if not raw:
        return None
    m = _BOUNDS_RE.match(raw)
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2, y2, (x1 + x2) // 2, (y1 + y2) // 2)


def _write_status(status_file: Path | None, state: str, step: str, detail: str = "", **extra: Any) -> None:
    if status_file is None:
        return
    payload = {
        "state": state,
        "step": step,
        "detail": detail,
        "updatedAt": int(time.time()),
        **extra,
    }
    status_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=status_file.parent, prefix=status_file.name, suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        tmp_path.replace(status_file)
    finally:
        tmp_path.unlink(missing_ok=True)


def _human_pause(low: float = 0.35, high: float = 0.65) -> None:
    time.sleep(random.uniform(low, high))


def _assert_safe_label(text: str, desc: str) -> None:
    combined = f"{text} {desc}".strip()
    if combined == "发布" or text == "发布" or desc == "发布":
        raise RuntimeError(f"安全拦截：禁止点击发布按钮 ({combined!r})")
    for word in FORBIDDEN_CLICK_WORDS:
        if word in combined:
            raise RuntimeError(f"安全拦截：禁止点击受限按钮 ({combined!r})")


def _dump_root(d: Any) -> ET.Element:
    xml = d.dump_hierarchy()
    return ET.fromstring(xml)


def _find_nodes(
    root: ET.Element,
    *,
    text: str | None = None,
    text_contains: str | None = None,
    desc: str | None = None,
    desc_contains: str | None = None,
    editable: bool | None = None,
    min_y: int = 0,
    max_y: int = 100000,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for node in root.iter("node"):
        t = (node.attrib.get("text") or "").strip()
        ds = (node.attrib.get("content-desc") or "").strip()
        ed = node.attrib.get("editable") == "true"
        if text is not None and t != text:
            continue
        if text_contains is not None and text_contains not in t:
            continue
        if desc is not None and ds != desc:
            continue
        if desc_contains is not None and desc_contains not in ds:
            continue
        if editable is not None and ed != editable:
            continue
        b = _parse_bounds(node.attrib.get("bounds"))
        if not b:
            continue
        if b[1] < min_y or b[3] > max_y:
            continue
        results.append({
            "text": t,
            "desc": ds,
            "bounds": b,
            "editable": ed,
            "clickable": node.attrib.get("clickable") == "true",
            "rid": (node.attrib.get("resource-id") or "").split("/")[-1],
            "class": (node.attrib.get("class") or "").split(".")[-1],
            "node": node,
        })
    return results


def _safe_click(d: Any, item: dict[str, Any]) -> None:
    _assert_safe_label(item.get("text", ""), item.get("desc", ""))
    b = item["bounds"]
    d.click(b[4], b[5])


def _wait_and_click(
    d: Any,
    *,
    text: str | None = None,
    text_contains: str | None = None,
    desc: str | None = None,
    desc_contains: str | None = None,
    timeout: float = 10.0,
    min_y: int = 0,
    max_y: int = 100000,
    pick_last: bool = False,
) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        root = _dump_root(d)
        hits = _find_nodes(
            root,
            text=text,
            text_contains=text_contains,
            desc=desc,
            desc_contains=desc_contains,
            min_y=min_y,
            max_y=max_y,
        )
        if hits:
            chosen = hits[-1] if pick_last else hits[0]
            _safe_click(d, chosen)
            return chosen
        time.sleep(0.45)
    raise RuntimeError(
        f"未找到目标按钮（text={text or text_contains}, desc={desc or desc_contains}），请在投屏画面确认手机状态"
    )


def list_devices() -> list[dict[str, str]]:
    """List online Android devices without restarting the running ADB daemon."""
    import adbutils

    devices: list[dict[str, str]] = []
    for dev in adbutils.adb.device_list():
        serial = dev.serial
        try:
            model = dev.shell("getprop ro.product.model").strip()
            brand = dev.shell("getprop ro.product.brand").strip()
            android = dev.shell("getprop ro.build.version.release").strip()
            has_douyin = "com.ss.android.ugc.aweme" in dev.shell("pm list packages com.ss.android.ugc.aweme")
        except Exception:
            model, brand, android, has_douyin = "", "", "", False
        devices.append({
            "serial": serial,
            "brand": brand,
            "model": model,
            "android": android,
            "hasDouyin": has_douyin,
        })
    return devices


def parse_copy_markdown(text: str) -> tuple[str, str, list[str]]:
    """Extract (title, body, tags) from copy.md or post.md."""
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").splitlines()]
    title = ""
    body_lines: list[str] = []
    tags: list[str] = []

    for ln in lines:
        s = ln.strip()
        if not title and s.startswith("#") and not s.startswith("##"):
            cand = s.lstrip("#").strip()
            # Distinguish `# Title` from `#tag1 #tag2`
            if cand and " #" not in cand and not s.startswith("#") or s.startswith("# "):
                if s.startswith("# "):
                    title = s[2:].strip()
                    continue
        body_lines.append(ln)

    # Extract trailing hashtag lines if present
    cleaned_body: list[str] = []
    for ln in body_lines:
        s = ln.strip()
        if s and all(tok.startswith("#") and len(tok) > 1 for tok in s.split()):
            for tok in s.split():
                tag = tok.lstrip("#").strip()
                if tag and tag not in tags:
                    tags.append(tag)
        else:
            cleaned_body.append(ln)

    body = "\n".join(cleaned_body).strip()
    body = re.sub(r"\n{3,}", "\n\n", body)
    return title, body, tags


def load_work_dir(work_dir: Path) -> dict[str, Any]:
    """Load ordered images (or video) and caption metadata from an Easel outputs folder."""
    if not work_dir.is_dir():
        raise FileNotFoundError(f"作品目录不存在：{work_dir}")

    # 1. Media discovery: prefer images/ subfolder for photo-story works
    images: list[Path] = []
    img_dir = work_dir / "images"
    search_dirs = [img_dir, work_dir] if img_dir.is_dir() else [work_dir]
    for sd in search_dirs:
        found = [
            p for p in sd.iterdir()
            if p.is_file()
            and p.suffix.lower() in IMAGE_EXTS
            and not p.name.startswith((".", "_"))
            and "thumb" not in p.name.lower()
        ]
        if found:
            images = sorted(found, key=_natural_key)
            break

    videos: list[Path] = []
    if not images:
        for sd in [work_dir, work_dir / "video", work_dir / "videos"]:
            if not sd.is_dir():
                continue
            found_v = [
                p for p in sd.iterdir()
                if p.is_file() and p.suffix.lower() in VIDEO_EXTS and not p.name.startswith((".", "_"))
            ]
            if found_v:
                videos = sorted(found_v, key=_natural_key)
                break

    # 2. Text metadata discovery: copy.md -> work/copy.json -> post.md
    title = ""
    body = ""
    tags: list[str] = []

    copy_md = work_dir / "copy.md"
    post_md = work_dir / "post.md"
    copy_json = work_dir / "work" / "copy.json"

    if copy_md.is_file():
        title, body, tags = parse_copy_markdown(copy_md.read_text(encoding="utf-8", errors="replace"))
    elif copy_json.is_file():
        try:
            data = json.loads(copy_json.read_text(encoding="utf-8"))
            title = str(data.get("title") or "").strip()
            body = str(data.get("body") or data.get("content") or "").strip()
            raw_tags = data.get("tags") or []
            if isinstance(raw_tags, list):
                tags = [str(t).lstrip("#").strip() for t in raw_tags if str(t).strip()]
        except Exception:
            pass
    elif post_md.is_file():
        title, body, tags = parse_copy_markdown(post_md.read_text(encoding="utf-8", errors="replace"))

    return {
        "kind": "video" if (videos and not images) else "images",
        "media": videos[:1] if (videos and not images) else images,
        "title": title,
        "body": body,
        "tags": tags,
    }


def _push_media_to_phone(d: Any, files: list[Path], status_file: Path | None) -> list[str]:
    """Push files into /sdcard/DCIM/EaselDraft and return ordered remote filenames (page_1 -> page_N).

    Uses a unique run tag in filenames so MediaStore URI lookup can never collide with
    stale entries from earlier runs, and pushes in reverse order with ascending timestamps
    so gallery fallback also sees page_1 at slot 1 (top-left).
    """
    _write_status(status_file, "running", "push_media", f"正在清空并推送 {len(files)} 个素材到手机…", total=len(files), done=0)
    d.shell(
        f"rm -rf {REMOTE_DIR} && mkdir -p {REMOTE_DIR} ; "
        f"content delete --uri content://media/external/images/media --where \"relative_path LIKE '%{ALBUM_NAME}%'\" >/dev/null 2>&1 ; "
        f"content delete --uri content://media/external/video/media --where \"relative_path LIKE '%{ALBUM_NAME}%'\" >/dev/null 2>&1"
    )
    base_ts = int(time.time())
    run_tag = f"{base_ts % 1000000:06d}"
    total = len(files)
    ordered_names: list[str] = [""] * total
    post_cmds: list[str] = []

    # Push in reverse order (page_N -> page_1) with ascending timestamps so BOTH
    # MediaStore date_added DESC and date_modified DESC put page_1 at slot 1 (top-left).
    for pushed_count, orig_idx in enumerate(range(total, 0, -1), 1):
        src = files[orig_idx - 1]
        ext = src.suffix.lower() or ".png"
        fname = f"easel_{run_tag}_{orig_idx:03d}{ext}"
        ordered_names[orig_idx - 1] = fname
        remote = f"{REMOTE_DIR}/{fname}"
        d.push(str(src), remote)
        ts = base_ts + pushed_count * 2
        post_cmds.append(
            f"touch -d '@{ts}' '{remote}' && "
            f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d 'file://{remote}' >/dev/null"
        )
        _write_status(
            status_file,
            "running",
            "push_media",
            f"已推送素材 {pushed_count}/{total}：{src.name}",
            total=total,
            done=pushed_count,
        )

    # Batch timestamp + MediaScanner broadcasts in one shell round-trip
    if post_cmds:
        d.shell(" ; ".join(post_cmds))
    return ordered_names


def _ensure_share_dex(d: Any) -> bool:
    """Ensure the 4KB zero-APK direct-share helper DEX is present on the phone."""
    if not LOCAL_SHARE_DEX.is_file():
        return False
    expected_size = LOCAL_SHARE_DEX.stat().st_size
    try:
        out = (d.shell(f"stat -c %s {REMOTE_SHARE_DEX} 2>/dev/null || echo 0").output or "").strip()
        if out.isdigit() and int(out) == expected_size:
            return True
    except Exception:
        pass
    d.push(str(LOCAL_SHARE_DEX), REMOTE_SHARE_DEX)
    d.shell(f"chmod 644 {REMOTE_SHARE_DEX}")
    return True


def _query_easel_media_uris(
    d: Any,
    expected_names: list[str],
    kind: str,
    timeout: float = 12.0,
) -> list[str]:
    """Wait until Android MediaStore indexes all pushed files and return ordered content:// URIs."""
    media_table = "video" if kind == "video" else "images"
    base_uri = f"content://media/external/{media_table}/media"
    query_cmd = (
        f"content query --uri {base_uri} --projection _id:_display_name "
        f"--where \"relative_path LIKE '%{ALBUM_NAME}%'\""
    )
    deadline = time.time() + timeout
    last_found = 0
    while time.time() < deadline:
        out = d.shell(query_cmd).output or ""
        name_to_id: dict[str, int] = {}
        for line in out.splitlines():
            m = _MEDIASTORE_ROW_RE.search(line)
            if not m:
                continue
            row_id = int(m.group(1))
            disp = m.group(2).strip()
            if disp not in name_to_id or row_id > name_to_id[disp]:
                name_to_id[disp] = row_id
        matched = [name for name in expected_names if name in name_to_id]
        last_found = len(matched)
        if last_found == len(expected_names):
            return [f"{base_uri}/{name_to_id[name]}" for name in expected_names]
        time.sleep(0.35)
    raise RuntimeError(f"媒体库索引未完成（仅识别 {last_found}/{len(expected_names)} 个文件）")


def _prepare_for_direct_share(d: Any) -> None:
    """Wake screen and clear any leftover Douyin editor/share/preview screen before launching direct share."""
    d.screen_on()
    try:
        cur = d.app_current()
    except Exception:
        return
    pkg = cur.get("package") or ""
    act = cur.get("activity") or ""
    if pkg != DOUYIN_PKG:
        return
    if "MainActivity" in act or "SplashActivity" in act:
        return
    # If Douyin is sitting on an old share sheet or leftover editor/preview screen, unwind safely
    if "SystemShare" in act:
        d.press("back")
        time.sleep(0.6)
        return
    _ensure_douyin_home(d)


def _launch_direct_share_to_editor(
    d: Any,
    expected_names: list[str],
    kind: str,
    status_file: Path | None,
) -> int:
    """Send all media directly into Douyin's editor via Android ACTION_SEND / ACTION_SEND_MULTIPLE.

    Bypasses Douyin's album UI completely so all 1..35 items arrive in exact order in seconds.
    """
    total = len(expected_names)
    _write_status(
        status_file,
        "running",
        "direct_share",
        f"正在等待手机媒体库索引全部 {total} 个素材…",
        total=total,
        done=0,
    )
    if not _ensure_share_dex(d):
        raise RuntimeError("缺少直传组件 easel_share.dex")

    uris = _query_easel_media_uris(d, expected_names, kind, timeout=12.0)
    _prepare_for_direct_share(d)

    _write_status(
        status_file,
        "running",
        "direct_share",
        f"正在一键直传全部 {total} 个素材到手机抖音编辑页…",
        total=total,
        done=total,
    )
    proc_check = d.shell("command -v app_process64")
    app_proc = "app_process64" if getattr(proc_check, "exit_code", 1) == 0 and (proc_check.output or "").strip() else "app_process"
    mime = "video/*" if kind == "video" else "image/*"
    cmd = f"CLASSPATH={REMOTE_SHARE_DEX} {app_proc} / EaselShare {DOUYIN_SHARE_COMPONENT} '{mime}' " + " ".join(uris)
    res = d.shell(cmd)
    out = (res.output or "").strip()
    m = _START_RESULT_RE.search(out)
    if not m or int(m.group(1)) < 0:
        raise RuntimeError(f"系统直传启动失败：{out[:200]}")

    # Wait for Douyin's `留在抖音 -> 去发布` share sheet (or directly Editor / Publish screen)
    clicked_share_go = False
    deadline = time.time() + 18.0
    while time.time() < deadline:
        root = _dump_root(d)
        # Already on Caption/Publish screen?
        if _find_nodes(root, text="添加标题") or _find_nodes(root, text_contains="添加作品描述"):
            return total
        # Already on Editor screen (`下一步`, and NOT on the `留在抖音` share sheet)?
        if _find_nodes(root, text="下一步") and not _find_nodes(root, text="留在抖音"):
            return total
        # On Douyin's `留在抖音` system-share confirmation sheet -> click `去发布` to enter Editor
        # Strict safety check: ONLY click `去发布` when `留在抖音` is on screen and `发作品` is NOT.
        if (
            not clicked_share_go
            and _find_nodes(root, text="留在抖音")
            and not _find_nodes(root, text="发作品")
        ):
            go_btn = _find_nodes(root, text="去发布")
            if go_btn:
                _write_status(
                    status_file,
                    "running",
                    "direct_share",
                    f"抖音已接收全部 {total} 个素材，正在进入编辑页…",
                    total=total,
                    done=total,
                )
                _safe_click(d, go_btn[0])
                clicked_share_go = True
                time.sleep(1.5)
                continue
        time.sleep(0.45)

    raise RuntimeError("系统直传后未进入抖音编辑页（超时）")


def _ensure_douyin_home(d: Any) -> None:
    """Bring Douyin to foreground and navigate cleanly to the main bar or camera screen."""
    d.screen_on()
    cur = d.app_current()
    if cur.get("package") != DOUYIN_PKG:
        d.app_start(DOUYIN_PKG, stop=False)
        time.sleep(2.5)

    for _ in range(10):
        root = _dump_root(d)

        # Already on Camera screen with 相册 ready?
        if _find_nodes(root, desc="相册") and _find_nodes(root, desc="关闭"):
            return

        # Already on Main tab bar (and not inside a chat/draft overlay)?
        if (
            _find_nodes(root, desc="拍摄，按钮")
            and _find_nodes(root, text="我")
            and not _find_nodes(root, text_contains="发消息")
            and not _find_nodes(root, text="草稿箱")
        ):
            return

        # If a save-draft confirmation dialog is open, preserve it safely via 存草稿
        draft_opt = _find_nodes(root, text="存草稿") or _find_nodes(root, desc="存草稿")
        if draft_opt:
            _safe_click(d, draft_opt[0])
            time.sleep(1.5)
            continue

        # Dismiss top-left navigation button (返回，按钮 / 返回 / 取消 / 关闭) safely
        top_back = (
            _find_nodes(root, desc="返回，按钮", max_y=400)
            or _find_nodes(root, desc="返回", max_y=400)
            or _find_nodes(root, desc_contains="返回", max_y=400)
            or _find_nodes(root, desc="取消", max_y=400)
            or _find_nodes(root, desc="关闭", max_y=400)
        )
        if top_back:
            _safe_click(d, top_back[0])
            time.sleep(1.2)
            continue

        d.press("back")
        time.sleep(1.0)

    # Last resort: clean restart Douyin to land directly on Home tab
    d.app_start(DOUYIN_PKG, stop=True)
    time.sleep(3.5)


def _open_easel_album(d: Any, expected_count: int, status_file: Path | None) -> None:
    _write_status(status_file, "running", "open_album", "正在打开手机抖音相册并切到 EaselDraft…")
    root = _dump_root(d)
    if not _find_nodes(root, desc="相册"):
        _wait_and_click(d, desc="拍摄，按钮", timeout=10.0)
        time.sleep(1.8)
    _wait_and_click(d, desc="相册", timeout=10.0)
    time.sleep(1.8)

    # Open album switcher (`所有照片` or current album title at top center)
    root = _dump_root(d)
    if _find_nodes(root, text=ALBUM_NAME, max_y=360):
        return  # Already in EaselDraft

    switcher = _find_nodes(root, text="所有照片", max_y=360)
    if not switcher:
        # Fallback: top header tv_title
        switcher = [n for n in _find_nodes(root, max_y=360) if n["rid"] == "tv_title"]
    if not switcher:
        raise RuntimeError("未找到相册切换标题（所有照片），请检查手机抖音相册页面")
    _safe_click(d, switcher[0])
    time.sleep(1.4)

    # Locate EaselDraft in album list (scroll gently if needed)
    for attempt in range(4):
        root = _dump_root(d)
        hits = _find_nodes(root, text=ALBUM_NAME, min_y=300)
        if hits:
            _safe_click(d, hits[0])
            time.sleep(1.5)
            return
        if attempt < 3:
            w, h = d.window_size()
            d.swipe(int(w * 0.5), int(h * 0.72), int(w * 0.5), int(h * 0.35), duration=0.35)
            time.sleep(0.8)
    raise RuntimeError(f"在抖音相册列表里未找到 {ALBUM_NAME}（可能媒体库尚未刷新，请重试一次）")


def _selected_next_count(root: ET.Element) -> tuple[int, dict[str, Any] | None]:
    for item in _find_nodes(root, text_contains="下一步"):
        m = _NEXT_COUNT_RE.search(item["text"])
        if m:
            return int(m.group(1)), item
        if item["text"] == "下一步":
            return 1, item
    return 0, None


def _gallery_tray_top(root: ET.Element, screen_h: int) -> int:
    """Detect the top Y edge of the bottom selected-media tray dynamically."""
    tray_ys: list[int] = []
    min_tray_y = int(screen_h * 0.65)
    for node in root.iter("node"):
        t = (node.attrib.get("text") or "").strip()
        ds = (node.attrib.get("content-desc") or "").strip()
        if ds == "删除" or t == "一键成片" or "下一步" in t:
            b = _parse_bounds(node.attrib.get("bounds"))
            if b and b[1] >= min_tray_y:
                tray_ys.append(b[1])
    if tray_ys:
        return min(tray_ys) - 24
    return int(screen_h * 0.88)


def _select_media_in_album(d: Any, expected_count: int, kind: str, status_file: Path | None) -> int:
    _write_status(status_file, "running", "select_media", f"正在按顺序勾选 {expected_count} 个素材…")
    w, h = d.window_size()

    if kind == "video" and expected_count == 1:
        root = _dump_root(d)
        cells = [
            n for n in _find_nodes(root, min_y=580, max_y=int(h * 0.85))
            if n["rid"] == "root_view" and (n["bounds"][2] - n["bounds"][0]) < w * 0.5
        ]
        if not cells:
            raise RuntimeError("EaselDraft 相册内未看到视频缩略图")
        cells.sort(key=lambda item: (item["bounds"][1] // 100, item["bounds"][0]))
        _safe_click(d, cells[0])
        time.sleep(2.0)
        return 1

    # Multi-image selection (supports 1..35 images with automatic scroll when > 1 screen).
    # Filter by each cell's CHECKBOX center Y relative to the real bottom tray top,
    # NOT by the cell's bottom edge — otherwise bottom rows whose checkbox is visible get skipped!
    max_scrolls = max(4, (expected_count // 3) + 2)
    for scroll_idx in range(max_scrolls + 1):
        root = _dump_root(d)
        selected_now, next_btn = _selected_next_count(root)
        if selected_now >= expected_count and next_btn is not None:
            _write_status(status_file, "running", "select_media", f"已核验勾选 {selected_now}/{expected_count} 张图，进入编辑页…")
            _human_pause(0.3, 0.5)
            _safe_click(d, next_btn)
            time.sleep(2.8)
            return selected_now

        # After the first tap, the bottom selected strip rises to ~0.79*h (~2200px).
        # Use conservative tray ceiling so we never tap behind the bottom tray!
        detected_tray = _gallery_tray_top(root, h)
        safe_checkbox_max_y = min(detected_tray, int(h * 0.79))
        safe_checkbox_min_y = 650

        cells = []
        for node in root.iter("node"):
            if not (node.attrib.get("resource-id") or "").endswith(":id/root_view"):
                continue
            b = _parse_bounds(node.attrib.get("bounds"))
            if not b:
                continue
            cell_w = b[2] - b[0]
            cell_h = b[3] - b[1]
            # Must be a photo grid tile, not the outer full-screen root_view container
            if cell_w > w * 0.5 or cell_h > h * 0.35 or b[1] < 580:
                continue
            already_selected = False
            checkbox_b = None
            for ch in node.iter("node"):
                if ch is node:
                    continue
                ct = (ch.attrib.get("text") or "").strip()
                if ct.isdigit() and 1 <= int(ct) <= 50:
                    already_selected = True
                    break
                if ch.attrib.get("clickable") == "true" and checkbox_b is None:
                    checkbox_b = _parse_bounds(ch.attrib.get("bounds"))
            if already_selected:
                continue
            if checkbox_b:
                tx, ty = checkbox_b[4], checkbox_b[5]
            else:
                tx = int(b[0] + cell_w * 0.80)
                ty = int(b[1] + cell_h * 0.20)
            if safe_checkbox_min_y <= ty <= safe_checkbox_max_y:
                cells.append((b, tx, ty))

        cells.sort(key=lambda item: (item[0][1] // 100, item[0][0]))
        remaining = expected_count - selected_now
        # On the very first tap of a multi-image set, tap only cell 1 first so Douyin's
        # bottom selected-media tray finishes sliding up before we batch-tap rows 1..4.
        if selected_now == 0 and expected_count > 1 and cells:
            batch = cells[:1]
            skip_scroll_after = True
        else:
            batch = cells[:remaining]
            skip_scroll_after = False
        for idx_in_batch, (_cell_b, tx, ty) in enumerate(batch, 1):
            d.click(tx, ty)
            _write_status(
                status_file,
                "running",
                "select_media",
                f"正在按顺序勾选素材 {selected_now + idx_in_batch}/{expected_count}…",
                total=expected_count,
                done=selected_now + idx_in_batch,
            )
            _human_pause(0.32, 0.50)

        # Verify updated count right after batch
        time.sleep(0.6)
        root = _dump_root(d)
        selected_now, next_btn = _selected_next_count(root)
        if selected_now >= expected_count and next_btn is not None:
            _write_status(status_file, "running", "select_media", f"已核验勾选 {selected_now}/{expected_count} 张图，进入编辑页…")
            _human_pause(0.3, 0.5)
            _safe_click(d, next_btn)
            time.sleep(2.8)
            return selected_now

        if skip_scroll_after:
            continue

        if scroll_idx < max_scrolls:
            # Scroll upward from inside the grid (above the bottom tray) to reveal remaining rows
            d.swipe(int(w * 0.5), int(h * 0.72), int(w * 0.5), int(h * 0.26), duration=0.45)
            time.sleep(1.0)

    root = _dump_root(d)
    selected_now, _next_btn = _selected_next_count(root)
    raise RuntimeError(
        f"选图不完整：本作品共 {expected_count} 张图，相册实际只选中 {selected_now} 张，已中止存草稿（绝不会保存残缺草稿）"
    )


def _advance_editor_to_publish(d: Any, status_file: Path | None) -> None:
    _write_status(status_file, "running", "editor_next", "进入发布编辑页准备填写标题与正文…")
    deadline = time.time() + 18.0
    while time.time() < deadline:
        root = _dump_root(d)
        # Already on Publish/Caption screen?
        if _find_nodes(root, text="添加标题") or _find_nodes(root, text_contains="添加作品描述"):
            return
        nxt = _find_nodes(root, text="下一步")
        if nxt:
            _human_pause(0.4, 0.7)
            _safe_click(d, nxt[0])
            time.sleep(2.4)
            continue
        time.sleep(0.6)
    raise RuntimeError("未能进入抖音文案填写页（未出现「添加标题 / 添加作品描述」）")


def _fill_text_field(d: Any, field_item: dict[str, Any], value: str) -> None:
    if not value:
        return
    _safe_click(d, field_item)
    time.sleep(0.6)
    d.send_keys(value, clear=False)
    time.sleep(0.6)
    # Hide IME keyboard if open (a single back press hides keyboard without leaving Publish screen)
    root = _dump_root(d)
    if _find_nodes(root, text="切换输入法") or _find_nodes(root, text="展开键盘"):
        d.press("back")
        time.sleep(0.5)


def _fill_caption_and_save_draft(
    d: Any,
    *,
    title: str,
    body: str,
    tags: list[str],
    status_file: Path | None,
) -> dict[str, Any]:
    _write_status(status_file, "running", "fill_caption", "正在填写标题、正文与话题标签…")
    root = _dump_root(d)

    # Douyin title field caps at 30 chars
    clean_title = title.strip()
    if len(clean_title) > 30:
        clean_title = clean_title[:30]

    # Combine body + hashtags cleanly
    clean_body = body.strip()
    extra_tags = []
    for tag in tags:
        t = tag.lstrip("#").strip()
        if t and f"#{t}" not in clean_body:
            extra_tags.append(f"#{t}")
    if extra_tags:
        tag_str = " ".join(extra_tags) + " "
        clean_body = f"{clean_body}\n\n{tag_str}" if clean_body else tag_str
    elif "#" in clean_body and not clean_body.endswith(" "):
        clean_body = clean_body + " "

    if clean_title:
        title_hits = _find_nodes(root, text="添加标题", editable=True) or _find_nodes(root, text="添加标题")
        if title_hits:
            _fill_text_field(d, title_hits[0], clean_title)
            _human_pause(0.3, 0.5)

    if clean_body:
        root = _dump_root(d)
        body_hits = _find_nodes(root, text_contains="添加作品描述", editable=True) or _find_nodes(
            root, text_contains="添加作品描述"
        )
        if body_hits:
            _fill_text_field(d, body_hits[0], clean_body)
            _human_pause(0.3, 0.5)

    # Read back editable fields for confirmation
    root = _dump_root(d)
    filled_fields = [n["text"] for n in _find_nodes(root, editable=True) if n["text"]]

    # Save to Draft Box: Publish screen `返回，按钮` -> Editor screen `返回` -> popup `存草稿`
    _write_status(status_file, "running", "save_draft", "正在点击「存草稿」存入手机抖音草稿箱…")
    _wait_and_click(d, desc="返回，按钮", timeout=8.0, max_y=400)
    time.sleep(1.5)

    # Some Douyin versions may pop `存草稿` directly on first back; check before tapping second back
    root = _dump_root(d)
    draft_btn = _find_nodes(root, text="存草稿") or _find_nodes(root, desc="存草稿")
    if not draft_btn:
        _wait_and_click(d, desc="返回", timeout=8.0, max_y=400)
        time.sleep(1.4)
        root = _dump_root(d)
        draft_btn = _find_nodes(root, text="存草稿") or _find_nodes(root, desc="存草稿")

    if not draft_btn:
        raise RuntimeError("未弹出「存草稿」菜单，已安全停在编辑页（未点击发布）")

    _human_pause(0.25, 0.45)
    _safe_click(d, draft_btn[0])
    time.sleep(2.5)

    # Cleanly exit camera screen back to Douyin main screen if camera is showing
    root = _dump_root(d)
    close_btn = _find_nodes(root, desc="关闭", max_y=400)
    if close_btn and _find_nodes(root, desc="相册"):
        _safe_click(d, close_btn[0])
        time.sleep(1.0)

    return {"filledFields": filled_fields}


def run_push_draft(
    *,
    work_dir: Path | None = None,
    images: list[Path] | None = None,
    video: Path | None = None,
    title: str = "",
    body: str = "",
    tags: list[str] | None = None,
    serial: str = "",
    status_file: Path | None = None,
) -> dict[str, Any]:
    import uiautomator2 as u2

    _write_status(status_file, "running", "connect", "正在检测已连接的安卓手机…")
    devices = list_devices()
    if not devices:
        raise RuntimeError("未检测到已连接的安卓手机，请确认手机已通过 USB 或「安卓投屏」连接电脑")

    target_dev = None
    if serial:
        target_dev = next((d for d in devices if d["serial"] == serial), None)
        if target_dev is None:
            raise RuntimeError(f"未找到指定手机设备：{serial}")
    else:
        target_dev = next((d for d in devices if d.get("hasDouyin")), devices[0])

    if not target_dev.get("hasDouyin"):
        raise RuntimeError(f"手机 {target_dev['model'] or target_dev['serial']} 未检测到抖音 App")

    # Resolve media & caption
    kind = "images"
    media: list[Path] = []
    final_title = title.strip()
    final_body = body.strip()
    final_tags = list(tags or [])

    if work_dir is not None:
        loaded = load_work_dir(work_dir)
        kind = loaded["kind"]
        media = loaded["media"]
        if not final_title:
            final_title = loaded["title"]
        if not final_body:
            final_body = loaded["body"]
        if not final_tags:
            final_tags = loaded["tags"]

    if images:
        kind = "images"
        media = list(images)
    elif video:
        kind = "video"
        media = [video]

    if not media:
        raise RuntimeError("该作品目录里没有可发送的图片或视频")

    t_start = time.time()
    d = u2.connect(target_dev["serial"])
    expected_names = _push_media_to_phone(d, media, status_file)

    mode = "direct_share"
    try:
        selected_count = _launch_direct_share_to_editor(d, expected_names, kind, status_file)
    except Exception as direct_err:
        mode = "gallery_fallback"
        _write_status(
            status_file,
            "running",
            "open_album",
            f"系统直传未就绪（{direct_err}），自动切回相册勾选模式…",
        )
        time.sleep(1.5)
        _ensure_douyin_home(d)
        _open_easel_album(d, len(media), status_file)
        selected_count = _select_media_in_album(d, len(media), kind, status_file)

    _advance_editor_to_publish(d, status_file)
    filled = _fill_caption_and_save_draft(
        d,
        title=final_title,
        body=final_body,
        tags=final_tags,
        status_file=status_file,
    )
    elapsed_sec = round(time.time() - t_start, 1)

    mode_label = "系统直传" if mode == "direct_share" else "相册勾选"
    result = {
        "ok": True,
        "mode": mode,
        "elapsedSec": elapsed_sec,
        "serial": target_dev["serial"],
        "device": f"{target_dev.get('brand', '')} {target_dev.get('model', '')}".strip() or target_dev["serial"],
        "kind": kind,
        "mediaCount": len(media),
        "selectedCount": selected_count,
        "title": final_title[:30],
        "filledFields": filled["filledFields"],
        "message": f"已通过{mode_label}导入全部 {selected_count}/{len(media)} 个素材并存入手机抖音「草稿箱」（耗时 {elapsed_sec}s，未公开发布）",
    }
    _write_status(status_file, "success", "done", result["message"], result=result)
    return result


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = argparse.ArgumentParser(description="Push Easel works to Android Douyin local Draft Box")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="Check connected Android devices")

    p_push = sub.add_parser("push", help="Push work dir or explicit media/caption into Douyin Draft Box")
    p_push.add_argument("--dir", dest="work_dir", help="Easel outputs work directory")
    p_push.add_argument("--images", help="Comma-separated image paths")
    p_push.add_argument("--video", help="Video file path")
    p_push.add_argument("--title", default="", help="Override title")
    p_push.add_argument("--content", default="", help="Override body")
    p_push.add_argument("--tags", default="", help="Comma-separated hashtags")
    p_push.add_argument("--serial", default="", help="Target ADB device serial")
    p_push.add_argument("--status-file", default="", help="JSON progress status file")

    args = parser.parse_args()
    if args.cmd == "check":
        devs = list_devices()
        print(json.dumps({"ok": True, "devices": devs}, ensure_ascii=False))
        return 0

    status_file = Path(args.status_file) if args.status_file else None
    try:
        imgs = [Path(p.strip()) for p in (args.images or "").split(",") if p.strip()]
        vid = Path(args.video) if args.video else None
        tags = [t.strip() for t in (args.tags or "").replace("，", ",").split(",") if t.strip()]
        res = run_push_draft(
            work_dir=Path(args.work_dir) if args.work_dir else None,
            images=imgs or None,
            video=vid,
            title=args.title,
            body=args.content,
            tags=tags,
            serial=args.serial,
            status_file=status_file,
        )
        print(json.dumps(res, ensure_ascii=False))
        return 0
    except Exception as error:
        msg = str(error)
        _write_status(status_file, "error", "error", msg)
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
