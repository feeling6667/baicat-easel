#!/usr/bin/env python3
"""structure_gate.py — 结构 / 黑名单机械核对，不靠自觉判断。

跟 copy_gate.py 的分工：
- copy_gate.py 查"旁白有没有照搬用户原句"（字面层）。
- structure_gate.py 查"这篇是不是又走了最近用过的配文结构，或踩了分镜/配文的套路黑名单"（结构/腔调层）。

规则来源：profiles/图文故事/anti-template.md（唯一来源，改规则改那份，不要改这份代码里的清单）。

用法：
  python structure_gate.py --dir outputs/viral-xxx --tag V2 --text "<结尾段>" --opening "<开头段>"
  python structure_gate.py --dir outputs/viral-xxx --tag V2 --pages-json outputs/viral-xxx/pages.json

退出码：0 通过；2 结构近期重复或命中黑名单。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

VALID_TAGS = ("V1", "V2", "V3", "V4", "V5", "V6")

# 第四节：开头句式黑名单（连续三篇内不许重复）
OPENING_BLACKLIST = (
    "我终于明白", "很多人以为", "我花了很久才", "后来我才想明白",
)

# 第五节 5.1：动作/隐喻类收口黑名单（拆短防换皮绕过，分镜与配文通用）
ENDING_BLACKLIST_HEALING = (
    "抱抱小时候", "抱一抱小时候", "拥抱童年", "抱抱童年",
    "重养", "你已经安全了", "和解", "释怀", "底气", "犯不着",
    "欢喜那么贵", "热气腾腾", "都过去了", "原谅",
    "我学会爱自己", "还给自己", "还给过去", "不属于你的内疚", "坦然被满足的权利",
)

# 第五节 5.2：总结腔黑名单（精确短语，避免误杀"她原来住三楼""不值得"等正常人话）
ENDING_BLACKLIST_SUMMARY = (
    "我才明白", "后来我才明白", "说到底", "我们这代人",
    "这毛病", "这件事教会了我", "这不是……的问题", "这不是这个问题",
)

# 第五节 5.2 句式正则：只抓总结腔，不误杀普通用法
SUMMARY_PATTERNS = (
    re.compile(r"(?:^|[。！？\n])\s*原来[，,\s]"),
    re.compile(r"值得.{0,12}的是"),
)

# 第五节 5.3：反衬式重构（正则："这不是 A，而是 B" / "不仅仅是……更是…" / "不是……只是…"）
NEGATIVE_PARALLELISM_PATTERNS = (
    re.compile(r"不是.{0,15}，?而是"),
    re.compile(r"不仅仅是.{0,15}更是"),
    re.compile(r"不是.{0,15}，?只是"),
)


def scan_blacklist(text: str, include_summary: bool = True) -> list[str]:
    """逐句核对黑名单，返回命中的短语列表（不重复判断同义词替换，只查字面）。"""
    hits: list[str] = []
    phrases = ENDING_BLACKLIST_HEALING + (ENDING_BLACKLIST_SUMMARY if include_summary else ())
    for phrase in phrases:
        if phrase in text:
            hits.append(phrase)
    if include_summary:
        for pat in SUMMARY_PATTERNS:
            m = pat.search(text)
            if m:
                hits.append(f"总结腔：「{m.group(0).strip()}」")
        for pat in NEGATIVE_PARALLELISM_PATTERNS:
            m = pat.search(text)
            if m:
                hits.append(f"反衬式重构：「{m.group(0)}」")
    return hits


def scan_opening(text: str) -> list[str]:
    head = text.strip()[:25]
    return [p for p in OPENING_BLACKLIST if p in head]


def scan_storyboard(pages: list[dict]) -> list[str]:
    """扫描分镜：全页查治愈套路黑名单，最后 2 页额外查总结腔和反衬式重构。"""
    hits: list[str] = []
    total = len(pages)
    for i, pg in enumerate(pages):
        pno = pg.get("page") or (i + 1)
        is_tail = i >= max(0, total - 2)
        visual = str(pg.get("visual_zh") or "")
        nar = str(pg.get("narration") or "")
        lines_txt = " ".join(str(x) for x in (pg.get("lines") or []))
        dlgs_txt = " ".join(str(d.get("text") or "") for d in (pg.get("dialogues") or []) if isinstance(d, dict))

        for label, content in (("画面", visual), ("旁白", nar), ("短句", lines_txt), ("对白", dlgs_txt)):
            if not content:
                continue
            found = scan_blacklist(content, include_summary=(is_tail and label != "画面"))
            for item in found:
                hits.append(f"P{pno} {label}命中「{item}」")
    return hits


def _load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def check_structure_rotation(out_dir: Path, tag: str, lookback: int = 2) -> list[str]:
    """同目录下最近 N 篇（按 mtime）若用过同一个 structure_tag，报出来。"""
    if tag not in VALID_TAGS:
        return [f"structure_tag 必须是 {VALID_TAGS} 之一，收到：{tag!r}"]
    siblings = sorted(
        (p for p in out_dir.parent.glob("viral-*/manifest.json")
         if p.parent.resolve() != out_dir.resolve()),
        key=lambda p: p.stat().st_mtime, reverse=True,
    )[:lookback]
    repeats = []
    for p in siblings:
        data = _load_json(p)
        prev_tag = data.get("structure_tag")
        if prev_tag == tag:
            repeats.append(f"{p.parent.name} 也用了 {tag}")
    return repeats


def check(out_dir: Path, tag: str, ending_text: str = "", opening_text: str = "",
          pages: list[dict] | None = None, lookback: int = 2) -> dict:
    report: dict = {"passed": True, "structure_tag": tag, "violations": []}

    rotation_hits = check_structure_rotation(out_dir, tag, lookback=lookback)
    if rotation_hits:
        report["passed"] = False
        report["violations"].append({"kind": "structure_repeat", "detail": rotation_hits})

    if pages:
        sb_hits = scan_storyboard(pages)
        if sb_hits:
            report["passed"] = False
            report["violations"].append({"kind": "storyboard_blacklist", "detail": sb_hits})

    if ending_text:
        bl_hits = scan_blacklist(ending_text, include_summary=True)
        if bl_hits:
            report["passed"] = False
            report["violations"].append({"kind": "ending_blacklist", "detail": bl_hits})

    if opening_text:
        op_hits = scan_opening(opening_text)
        if op_hits:
            report["passed"] = False
            report["violations"].append({"kind": "opening_blacklist", "detail": op_hits})

    return report


def format_report(report: dict) -> str:
    if report["passed"]:
        return f"[structure_gate] 通过：structure_tag={report['structure_tag']}，未命中结构重复或黑名单。"
    lines = [f"[structure_gate] 判废：structure_tag={report['structure_tag']}"]
    for v in report["violations"]:
        if v["kind"] == "structure_repeat":
            lines.append(f"  ✗ 结构近期重复：{'；'.join(v['detail'])} → 换一个 V 编号重写，不是换措辞")
        elif v["kind"] == "storyboard_blacklist":
            lines.append(f"  ✗ 分镜命中套路黑名单：{'；'.join(v['detail'])} → 生图前改掉分镜画面/旁白，不强行治愈")
        elif v["kind"] == "ending_blacklist":
            lines.append(f"  ✗ 配文命中黑名单：{'、'.join(v['detail'])} → 删掉重写，参考 anti-template.md 第三节开口位")
        elif v["kind"] == "opening_blacklist":
            lines.append(f"  ✗ 开头命中黑名单：{'、'.join(v['detail'])} → 连续三篇内不许重复同一句式")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="配文与分镜结构 / AI 味黑名单机械核对")
    ap.add_argument("--dir", required=True, help="产物目录，如 outputs/viral-xxx")
    ap.add_argument("--tag", required=True, choices=VALID_TAGS, help="本篇 structure_tag（V1-V6）")
    ap.add_argument("--text", default="", dest="ending_text", help="配文结尾段或正文，用于黑名单扫描")
    ap.add_argument("--opening", default="", dest="opening_text", help="开头段文本，用于句式黑名单扫描")
    ap.add_argument("--pages-json", default="", help="pages.json 路径，用于生图前扫描分镜画面/旁白/对白")
    ap.add_argument("--lookback", type=int, default=2, help="往前比较几篇（默认 2）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    out_dir = Path(a.dir)
    pages = None
    if a.pages_json:
        raw = _load_json(Path(a.pages_json))
        pages = raw.get("pages") if isinstance(raw, dict) else (raw if isinstance(raw, list) else None)

    report = check(out_dir, a.tag, ending_text=a.ending_text,
                   opening_text=a.opening_text, pages=pages, lookback=a.lookback)

    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
