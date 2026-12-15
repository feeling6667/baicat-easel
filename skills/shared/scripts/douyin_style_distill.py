#!/usr/bin/env python3
"""douyin_style_distill.py — 抖音图文故事博主采集与样本打包工具。

接收抖音手机分享口令 / 短链 / 主页链接 / sec_user_id：
  1. 解析出博主 sec_user_id（直连跳转优先，0 费用）
  2. 经 TikHub 拉取博主近期/全量作品清单（保留完整配文与每一页图文链接）
  3. 输出创作者统计概览（发布节奏、页数分布、互动中位数、高频话题、BGM 分布）
  4. 自动掐尖：选出高互动代表作（top）+ 近期新作（recent），过滤广告与非图文
  5. 并发下载各篇全部原图并拼成高可读分镜阅片板（3x2 拼图 + 页码角标），
     供多模态大模型逐篇读图拆解、汇总蒸馏为可执行的风格档案。

用法：
  python skills/shared/scripts/douyin_style_distill.py collect --input "https://v.douyin.com/xxx/" --max-works 80 --top 6 --recent 2
  python skills/shared/scripts/douyin_style_distill.py collect --works-json "outputs/_style_distill/.../raw_works.json" --top 6 --recent 2
"""
from __future__ import annotations

import argparse
import io
import json
import math
import re
import statistics
import sys
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import douyin_data as DD  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

ROOT = SCRIPT_DIR.parents[2]
DISTILL_ROOT = ROOT / "outputs" / "_style_distill"

IMG_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _safe_name(text: str, fallback: str = "creator") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (text or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return cleaned[:40] or fallback


def _score_item(it: dict) -> float:
    st = it.get("stats") or {}
    likes = st.get("likes") or 0
    collects = st.get("collects") or 0
    comments = st.get("comments") or 0
    shares = st.get("shares") or 0
    # 收藏和转发对图文故事的“干货/共鸣留存”权重更高
    return likes + collects * 3.0 + comments * 2.0 + shares * 2.5


def _download_one_image(url: str, dest: Path, timeout: int = 30) -> tuple[bool, str]:
    last_err = ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": IMG_UA,
                    "Referer": "https://www.douyin.com/",
                    "Accept": "image/jpeg,image/png,image/webp,*/*;q=0.8",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            im = Image.open(io.BytesIO(raw))
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            elif im.mode == "L":
                im = im.convert("RGB")
            dest.parent.mkdir(parents=True, exist_ok=True)
            im.save(dest, format="JPEG", quality=92)
            return True, ""
        except Exception as e:
            last_err = str(e)
            time.sleep(0.5 * (attempt + 1))
    return False, last_err


def _load_badge_font(size: int = 28):
    for cand in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
    ):
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size)
            except Exception:
                pass
    return ImageFont.load_default()


def build_contact_sheets(
    page_files: list[Path],
    out_dir: Path,
    *,
    cols: int = 3,
    rows: int = 2,
    tile_w: int = 540,
) -> list[Path]:
    """把每篇作品的全部单页拼成 3x2 阅片板（带醒目页码角标 P01..PNN），方便多模态读图。"""
    if not page_files:
        return []
    per_sheet = cols * rows
    font = _load_badge_font(30)
    sheets: list[Path] = []

    for s_idx in range(0, len(page_files), per_sheet):
        chunk = page_files[s_idx : s_idx + per_sheet]
        tiles: list[tuple[int, Image.Image]] = []
        max_h = 0
        for offset, p in enumerate(chunk):
            page_no = s_idx + offset + 1
            im = Image.open(p).convert("RGB")
            ratio = tile_w / float(im.width)
            new_h = max(1, int(round(im.height * ratio)))
            im = im.resize((tile_w, new_h), Image.Resampling.LANCZOS)
            max_h = max(max_h, new_h)
            tiles.append((page_no, im))

        gap = 12
        actual_rows = math.ceil(len(tiles) / cols)
        canvas_w = cols * tile_w + (cols + 1) * gap
        canvas_h = actual_rows * max_h + (actual_rows + 1) * gap
        canvas = Image.new("RGB", (canvas_w, canvas_h), (242, 242, 242))
        draw = ImageDraw.Draw(canvas)

        for idx, (page_no, im) in enumerate(tiles):
            r = idx // cols
            c = idx % cols
            x = gap + c * (tile_w + gap)
            y = gap + r * (max_h + gap)
            canvas.paste(im, (x, y))
            label = f"P{page_no:02d}"
            draw.rectangle([x + 6, y + 6, x + 84, y + 48], fill=(217, 58, 43))
            draw.text((x + 14, y + 10), label, fill=(255, 255, 255), font=font)

        sheet_path = out_dir / f"sheet_{len(sheets) + 1:02d}.jpg"
        canvas.save(sheet_path, format="JPEG", quality=90)
        sheets.append(sheet_path)

    return sheets


def compute_stats(items: list[dict]) -> dict:
    photos = [x for x in items if x.get("_is_photo") and not x.get("_is_ads")]
    videos = [x for x in items if not x.get("_is_photo") and not x.get("_is_ads")]
    ads = [x for x in items if x.get("_is_ads")]

    likes = [(x.get("stats") or {}).get("likes") or 0 for x in items]
    collects = [(x.get("stats") or {}).get("collects") or 0 for x in items]
    comments = [(x.get("stats") or {}).get("comments") or 0 for x in items]
    shares = [(x.get("stats") or {}).get("shares") or 0 for x in items]
    page_counts = [x.get("_image_count") or 0 for x in photos if (x.get("_image_count") or 0) > 0]
    desc_lens = [len((x.get("_desc") or x.get("title") or "").strip()) for x in items]

    tag_counter = Counter()
    music_counter = Counter()
    dates: list[str] = []
    for x in items:
        for t in x.get("_tags") or []:
            tag_counter[t] += 1
        # 也从 _desc 里补提 #话题
        for m in re.findall(r"#([^\s#]+)", x.get("_desc") or x.get("title") or ""):
            if m not in (x.get("_tags") or []):
                tag_counter[m] += 1
        mt = (x.get("_music_title") or "").strip()
        if mt:
            music_counter[mt] += 1
        if x.get("published"):
            dates.append(x["published"][:10])

    dates_sorted = sorted(dates)
    author_name = next((x.get("_author_name") for x in items if x.get("_author_name")), "未知博主")
    author_sec_id = next((x.get("_author_sec_id") for x in items if x.get("_author_sec_id")), "")

    def _med(vals):
        return int(statistics.median(vals)) if vals else 0

    return {
        "author_name": author_name,
        "author_sec_id": author_sec_id,
        "total_fetched": len(items),
        "photo_count": len(photos),
        "video_count": len(videos),
        "ads_count": len(ads),
        "date_min": dates_sorted[0] if dates_sorted else "",
        "date_max": dates_sorted[-1] if dates_sorted else "",
        "likes_median": _med(likes),
        "likes_max": max(likes) if likes else 0,
        "collects_median": _med(collects),
        "collects_max": max(collects) if collects else 0,
        "comments_median": _med(comments),
        "shares_median": _med(shares),
        "page_count_min": min(page_counts) if page_counts else 0,
        "page_count_median": _med(page_counts),
        "page_count_max": max(page_counts) if page_counts else 0,
        "desc_len_median": _med(desc_lens),
        "top_tags": tag_counter.most_common(15),
        "top_music": music_counter.most_common(8),
    }


def pick_samples(items: list[dict], top_n: int, recent_n: int, photo_only: bool = True) -> list[dict]:
    pool = [x for x in items if not x.get("_is_ads")]
    if photo_only:
        photo_pool = [x for x in pool if x.get("_is_photo") and (x.get("_images") or [])]
        if photo_pool:
            pool = photo_pool

    picked: list[dict] = []
    seen_ids: set[str] = set()

    # 1) 高互动尖子生
    by_score = sorted(pool, key=_score_item, reverse=True)
    for it in by_score:
        if len(picked) >= top_n:
            break
        aid = it.get("id") or ""
        if aid and aid not in seen_ids:
            entry = dict(it)
            entry["_pick_reason"] = "高互动代表作"
            picked.append(entry)
            seen_ids.add(aid)

    # 2) 近期最新作品（看博主当前最新画风与演进）
    by_time = sorted(pool, key=lambda x: x.get("published") or "", reverse=True)
    recent_added = 0
    for it in by_time:
        if recent_added >= recent_n:
            break
        aid = it.get("id") or ""
        if aid and aid not in seen_ids:
            entry = dict(it)
            entry["_pick_reason"] = "近期新作"
            picked.append(entry)
            seen_ids.add(aid)
            recent_added += 1

    return picked


def write_overview_md(out_dir: Path, stats: dict, items: list[dict], sample_records: list[dict]) -> Path:
    lines: list[str] = []
    lines.append(f"# 抖音博主风格采集概览：{stats['author_name']}")
    lines.append("")
    lines.append(f"- **博主 sec_user_id**：`{stats['author_sec_id']}`")
    lines.append(f"- **采集作品数**：{stats['total_fetched']} 条（图文 {stats['photo_count']} / 视频 {stats['video_count']} / 广告标记 {stats['ads_count']}）")
    lines.append(f"- **发布时间范围**：{stats['date_min']} ～ {stats['date_max']}")
    lines.append(
        f"- **互动中位数**：赞 {stats['likes_median']}（最高 {stats['likes_max']}）｜"
        f"收藏 {stats['collects_median']}（最高 {stats['collects_max']}）｜"
        f"评论 {stats['comments_median']}｜转发 {stats['shares_median']}"
    )
    lines.append(
        f"- **图文页数分布**：最少 {stats['page_count_min']} 页 / 中位 {stats['page_count_median']} 页 / 最多 {stats['page_count_max']} 页"
    )
    lines.append(f"- **配文字数中位数**：{stats['desc_len_median']} 字")
    if stats["top_tags"]:
        tags_str = "、".join(f"#{t}({c})" for t, c in stats["top_tags"])
        lines.append(f"- **高频话题 Top15**：{tags_str}")
    if stats["top_music"]:
        bgm_str = "、".join(f"{m}({c})" for m, c in stats["top_music"][:5])
        lines.append(f"- **常用 BGM Top5**：{bgm_str}")

    lines.append("")
    lines.append("## 已下载的精拆样本（高互动 + 近期新作）")
    lines.append("")
    for idx, rec in enumerate(sample_records, 1):
        st = rec.get("stats") or {}
        lines.append(
            f"### 样本 {idx} [{rec['_pick_reason']}] — {rec.get('published', '')[:10]}｜"
            f"赞 {st.get('likes', 0)} / 藏 {st.get('collects', 0)} / 评 {st.get('comments', 0)} / 转 {st.get('shares', 0)}｜"
            f"{rec.get('_image_count', 0)} 页"
        )
        lines.append(f"- **作品 ID**：`{rec.get('id')}`  |  {rec.get('url')}")
        if rec.get("_item_title"):
            lines.append(f"- **标题字段（item_title）**：{rec['_item_title']}")
        lines.append(f"- **完整配文**：\n\n> {(rec.get('_desc') or rec.get('title') or '').replace(chr(10), chr(10) + '> ')}\n")
        if rec.get("_music_title"):
            lines.append(f"- **BGM**：{rec['_music_title']}")
        lines.append(f"- **样本目录**：`{rec.get('sample_dir', '')}`")
        if rec.get("sheets"):
            lines.append("- **分镜阅片板**：")
            for sp in rec["sheets"]:
                lines.append(f"  - `{sp}`")
        lines.append("")

    lines.append("## 全部已采作品排行（按综合互动 Top 30）")
    lines.append("")
    lines.append("| # | 日期 | 页数 | 赞 | 藏 | 评 | 转 | 标题 / 完整配文摘要 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---|")
    ranked = sorted(items, key=_score_item, reverse=True)
    for i, it in enumerate(ranked[:30], 1):
        st = it.get("stats") or {}
        txt = (it.get("_item_title") or it.get("_desc") or it.get("title") or "").replace("\n", " ").replace("|", "｜")
        lines.append(
            f"| {i} | {(it.get('published') or '')[:10]} | {it.get('_image_count') or 0} | "
            f"{st.get('likes') or 0} | {st.get('collects') or 0} | {st.get('comments') or 0} | "
            f"{st.get('shares') or 0} | {txt[:70]} |"
        )

    md_path = out_dir / "overview.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path


def cmd_collect(args) -> int:
    if args.works_json:
        src = Path(args.works_json).resolve()
        raw_obj = json.loads(src.read_text(encoding="utf-8"))
        items = raw_obj.get("items") if isinstance(raw_obj, dict) else raw_obj
        if not isinstance(items, list) or not items:
            raise SystemExit("works-json 里没有有效作品列表")
        sec_uid = (raw_obj.get("key") if isinstance(raw_obj, dict) else "") or items[0].get("_author_sec_id", "")
        print(f"已从本地 JSON 载入 {len(items)} 条作品（0 费用）：{src}")
    else:
        token = DD._load_token()
        sec_uid = DD.resolve_sec_user_id(args.input, token)
        pages_est = math.ceil(args.max_works / 20) if args.max_works > 0 else 0
        est_note = f"预计约 {pages_est} 页 / ${pages_est * DD.COST_PER_CALL:.2f}" if pages_est else "全量翻页"
        print(f"已解析博主 sec_user_id：{sec_uid}（limit={args.max_works}，{est_note}）")
        items = DD.fetch_user_posts(sec_uid, args.max_works, token, verbose=True)
        if not items:
            raise SystemExit("未抓到任何公开作品，请确认主页链接有效且账号有公开作品")

    stats = compute_stats(items)
    if args.out_dir:
        out_dir = Path(args.out_dir).resolve()
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        out_dir = DISTILL_ROOT / f"{_safe_name(stats['author_name'], 'creator')}_{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 保存原始清单（方便后续 0 费用二次分析）
    raw_path = out_dir / "raw_works.json"
    raw_path.write_text(
        json.dumps(
            {
                "kind": "user",
                "key": sec_uid,
                "author_name": stats["author_name"],
                "count": len(items),
                "collected_at": datetime.now(timezone.utc).isoformat(),
                "items": items,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    picked = pick_samples(items, args.top, args.recent, photo_only=not args.include_video)
    sample_records: list[dict] = []

    if not args.no_download:
        for idx, it in enumerate(picked, 1):
            aid = it.get("id") or f"item_{idx}"
            s_dir = out_dir / "samples" / f"{idx:02d}_{aid}"
            pages_dir = s_dir / "pages"
            pages_dir.mkdir(parents=True, exist_ok=True)

            urls = it.get("_images") or []
            print(
                f"下载样本 {idx}/{len(picked)}（{aid}，{len(urls)} 页，赞 {(it.get('stats') or {}).get('likes', 0)}）...",
                flush=True,
            )
            page_files: list[Path] = []
            errors: list[str] = []

            with ThreadPoolExecutor(max_workers=6) as ex:
                fut_map = {}
                for p_idx, u in enumerate(urls, 1):
                    dest = pages_dir / f"page_{p_idx:02d}.jpg"
                    fut_map[ex.submit(_download_one_image, u, dest)] = (p_idx, dest)
                results = {}
                for fut in as_completed(fut_map):
                    p_idx, dest = fut_map[fut]
                    ok, err = fut.result()
                    if ok:
                        results[p_idx] = dest
                    else:
                        errors.append(f"P{p_idx:02d}: {err}")
                for p_idx in sorted(results):
                    page_files.append(results[p_idx])

            sheets = build_contact_sheets(page_files, s_dir)
            meta = {
                "rank": idx,
                "pick_reason": it.get("_pick_reason"),
                "id": aid,
                "url": it.get("url"),
                "published": it.get("published"),
                "stats": it.get("stats"),
                "item_title": it.get("_item_title"),
                "desc": it.get("_desc") or it.get("title"),
                "tags": it.get("_tags"),
                "music_title": it.get("_music_title"),
                "image_count": len(urls),
                "downloaded_pages": len(page_files),
                "download_errors": errors,
                "sample_dir": str(s_dir),
                "sheets": [str(p) for p in sheets],
            }
            (s_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

            rec = dict(it)
            rec["sample_dir"] = str(s_dir)
            rec["sheets"] = [str(p) for p in sheets]
            rec["downloaded_pages"] = len(page_files)
            sample_records.append(rec)
    else:
        sample_records = picked

    overview_json = out_dir / "overview.json"
    overview_json.write_text(
        json.dumps({"stats": stats, "samples": sample_records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    overview_md = write_overview_md(out_dir, stats, items, sample_records)

    result = {
        "ok": True,
        "author_name": stats["author_name"],
        "sec_user_id": sec_uid,
        "total_fetched": stats["total_fetched"],
        "photo_count": stats["photo_count"],
        "sample_count": len(sample_records),
        "out_dir": str(out_dir),
        "overview_md": str(overview_md),
        "raw_works_json": str(raw_path),
    }
    print("RESULT_JSON:" + json.dumps(result, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="抖音图文故事博主风格采集与样本打包")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="拉取博主主页作品并打包高赞+近期代表作阅片板")
    c.add_argument("--input", default="", help="手机分享口令 / 短链 / 主页长链 / sec_user_id")
    c.add_argument("--works-json", default="", help="复用已拉取的 raw_works.json（0 费用重选/重拼）")
    c.add_argument("--max-works", type=int, default=80, help="最多拉取作品数（默认 80 ≈ 4 页 $0.04；0=全量）")
    c.add_argument("--top", type=int, default=6, help="挑选高互动代表作篇数（默认 6）")
    c.add_argument("--recent", type=int, default=2, help="补充近期新作篇数（默认 2）")
    c.add_argument("--include-video", action="store_true", help="同时允许选入非图文视频作品")
    c.add_argument("--no-download", action="store_true", help="仅统计与写概览，不下载原图")
    c.add_argument("--out-dir", default="", help="自定义输出目录")
    c.set_defaults(func=cmd_collect)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "collect" and not args.input and not args.works_json:
        raise SystemExit("请传 --input <博主链接/口令> 或 --works-json <本地文件>")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
