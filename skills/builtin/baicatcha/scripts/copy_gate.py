#!/usr/bin/env python3
"""copy_gate.py — 旁白有没有在复读用户原句。

规矩出自 `profiles/图文故事/preferences.md`「写潜台词，不复写字面」：
旁白只写状态、写画面之外的余味，原句里的关键词不许原样搬进旁白；
把「难过」换成「不好受」这种换皮也算废。

先把两个「原文」分清，别混：
- **素材原文**（source.txt，用户给的句子/口播稿）：旁白不许照搬它 —— 本脚本查的就是这个。
- **旁白原文**（分镜里写好的 narration）：一旦写定，生图提示词必须逐字照抄进画面，
  一个字不许改。那是 gen_pages 的提示词锁，跟本脚本无关，也不冲突。

机器能查的只有「原样搬运」：把原句和旁白归一化（只留文字，去标点和空白），
求最长公共子串，算旁白被原句覆盖了多少字。

判废条件（任一成立）：
- 覆盖率 ≥ 阈值（默认 0.34）**且**覆盖 ≥ 3 字 —— 短旁白整句搬也能抓到
- 任一段连续雷同 ≥ 8 字 —— 整句照抄；5–7 字常常是「小区东门进」这种故事细节，放过

放过的条件：只有 1–2 个字的巧合重合（「我妈」「饺子」这种名词/称呼）不算，
否则每条有生活细节的旁白都会被判死。

查不出来的：同义词换皮。这条只能靠人/AI 自查，报告里会明说。

用法：
  python copy_gate.py --source outputs/xxx/source.txt --storyboard outputs/xxx/storyboard.json
  python copy_gate.py --source "我妈从来不听我说完" --storyboard pages.json --json
  python copy_gate.py --source source.txt --pages pages.json --fields narration,title

退出码：0 通过；2 有页面判废，或输入有问题。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# ── 参数默认值 ──────────────────────────────────────────────
DEFAULT_THRESHOLD = 0.34   # 旁白里被原句原样覆盖的字数占比
# 连续雷同多少字直接判废。定在 8 不是拍脑袋：5–7 字常常是「小区东门进」「两棵树想要」
# 这种人名地名和故事细节，故事本来就要用；真正照抄一整句起码 8 字以上。
DEFAULT_HARD_RUN = 8
DEFAULT_MIN_COVER = 3       # 覆盖少于这么多字不判（1–2 字多半是巧合）
DEFAULT_FIELDS = ("narration",)
MIN_SOURCE_CHARS = 8        # 原句太短（「我妈」）没有比对意义，直接跳过
LONG_STORY_CHARS = 120      # ≥120 字视为完整故事素材：放宽占比阈值，只拦整句照抄，不误杀正常讲故事的大白话
LONG_STORY_THRESHOLD = 0.68
LONG_STORY_HARD_RUN = 14


def normalize(text: str) -> str:
    """只留文字：去掉标点、空白、引号、换行；中英文数字都保留。"""
    return "".join(ch for ch in str(text or "") if ch.isalnum())


def longest_runs(narr: str, src: str, min_len: int = 2) -> list[dict]:
    """旁白里每一段「在原句中原样出现」的连续文字，从左往右贪心取最长的。

    返回 [{start, length, text}]，start 是旁白里的下标。长度 < min_len 的不算。
    """
    if len(narr) < min_len or len(src) < min_len:
        return []
    index: dict[str, list[int]] = {}
    for j in range(len(src) - min_len + 1):
        index.setdefault(src[j:j + min_len], []).append(j)

    runs: list[dict] = []
    i = 0
    while i <= len(narr) - min_len:
        key = narr[i:i + min_len]
        best = 0
        for j in index.get(key, ()):
            k = min_len
            while i + k < len(narr) and j + k < len(src) and narr[i + k] == src[j + k]:
                k += 1
            if k > best:
                best = k
                if i + k == len(narr):      # 已经顶到旁白末尾，再长不了
                    break
        if best:
            runs.append({"start": i, "length": best, "text": narr[i:i + best]})
            i += best
        else:
            i += 1
    return runs


def check_text(narr_text: str, src_norm: str, *, threshold: float = DEFAULT_THRESHOLD,
               hard_run: int = DEFAULT_HARD_RUN, min_cover: int = DEFAULT_MIN_COVER) -> dict:
    """单段文字（一页的旁白）对着原句判一次。"""
    narr = normalize(narr_text)
    if not narr or not src_norm:
        return {"ratio": 0.0, "covered": 0, "runs": [], "violations": []}

    runs = longest_runs(narr, src_norm)
    covered = sum(r["length"] for r in runs)
    ratio = covered / len(narr)
    longest = max((r["length"] for r in runs), default=0)

    violations: list[str] = []
    if longest >= hard_run:
        hit = next(r["text"] for r in runs if r["length"] == longest)
        violations.append(f"连续 {longest} 字照抄原句：「{hit}」")
    elif covered >= min_cover and ratio >= threshold:
        violations.append(
            f"旁白 {len(narr)} 字里有 {covered} 字是原句原样搬的（{ratio:.0%}）")

    return {"ratio": round(ratio, 3), "covered": covered, "runs": runs,
            "violations": violations}


def check(source: str, pages: list, *, fields=DEFAULT_FIELDS,
          threshold: float = DEFAULT_THRESHOLD, hard_run: int = DEFAULT_HARD_RUN,
          min_cover: int = DEFAULT_MIN_COVER) -> dict:
    """整份分镜对着原句跑一遍。pages 是 storyboard.json / pages.json 的 pages 数组。"""
    src_norm = normalize(source)
    # 长故事素材（≥120 字）自动切长故事档：只拦整句照抄，不拦正常大白话叙述
    if len(src_norm) >= LONG_STORY_CHARS and threshold == DEFAULT_THRESHOLD and hard_run == DEFAULT_HARD_RUN:
        threshold = LONG_STORY_THRESHOLD
        hard_run = LONG_STORY_HARD_RUN
    report: dict = {
        "source_chars": len(src_norm),
        "threshold": threshold,
        "hard_run": hard_run,
        "skipped": "",
        "passed": True,
        "pages": [],
        "violations": [],
    }
    if len(src_norm) < MIN_SOURCE_CHARS:
        report["skipped"] = f"原句只有 {len(src_norm)} 字，短到没有比对意义，跳过"
        return report

    for i, page in enumerate(pages or []):
        if not isinstance(page, dict):
            continue
        for field in fields:
            text = str(page.get(field) or "").strip()
            if not text:
                continue
            res = check_text(text, src_norm, threshold=threshold,
                             hard_run=hard_run, min_cover=min_cover)
            entry = {"page": page.get("page", i + 1), "field": field,
                     "text": text, **res}
            report["pages"].append(entry)
            if res["violations"]:
                report["passed"] = False
                report["violations"].append(entry)
    return report


def format_report(report: dict) -> str:
    """人看的报告：先说结论，再逐条列出雷同的地方。"""
    lines: list[str] = []
    if report.get("skipped"):
        return f"[copy_gate] 跳过：「{report['skipped']}」"
    if report["passed"]:
        lines.append(f"[copy_gate] 通过：{len(report['pages'])} 段旁白，"
                     f"没有一段在原句上复读。")
    else:
        lines.append(f"[copy_gate] 判废 {len(report['violations'])} 段："
                     f"旁白把原句的意思又写了一遍，要重写。")
    for v in report["violations"]:
        hit = "、".join(f"「{r['text']}」" for r in v["runs"][:4])
        lines.append(f"  第 {v['page']} 页 {v['field']}：{v['text']}")
        lines.append(f"    ✗ {'；'.join(v['violations'])}（雷同处：{hit}）")
        lines.append(f"    → 改法：删掉原句关键词，只留画面细节（动作/物件/身体反应）")
    if not report["passed"]:
        lines.append("  另：同义词换皮（难过→不好受）机器查不出来，"
                     "改完再自己遮住原句读一遍。")
    return "\n".join(lines)


def _load_source(value: str) -> str:
    """--source 既收文件路径也收原句本身。"""
    p = Path(value)
    try:
        if p.is_file():
            return p.read_text(encoding="utf-8-sig")
    except OSError:
        pass
    return value


def _load_pages(path: str) -> list:
    p = Path(path)
    if not p.is_file():
        raise SystemExit(f"ERROR: 找不到分镜文件：{path}")
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"ERROR: 分镜 JSON 解析失败（{path}）：{e}")
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        return data["pages"]
    if isinstance(data, list):
        return data
    raise SystemExit("ERROR: 分镜文件里没有 pages 数组")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="查旁白有没有复读用户原句")
    ap.add_argument("--source", required=True, help="原句：文件路径或文字本身")
    ap.add_argument("--storyboard", "--pages", dest="storyboard", required=True,
                    help="storyboard.json 或 pages.json")
    ap.add_argument("--fields", default=",".join(DEFAULT_FIELDS),
                    help="要查的字段，逗号分隔（默认 narration；可加 title,lines）")
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                    help=f"覆盖率阈值（默认 {DEFAULT_THRESHOLD}）")
    ap.add_argument("--hard-run", type=int, default=DEFAULT_HARD_RUN,
                    help=f"连续雷同多少字直接判废（默认 {DEFAULT_HARD_RUN}）")
    ap.add_argument("--min-cover", type=int, default=DEFAULT_MIN_COVER,
                    help=f"覆盖少于多少字不判（默认 {DEFAULT_MIN_COVER}）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 报告")
    a = ap.parse_args(argv)

    fields = tuple(f.strip() for f in a.fields.split(",") if f.strip()) or DEFAULT_FIELDS
    report = check(_load_source(a.source), _load_pages(a.storyboard), fields=fields,
                   threshold=a.threshold, hard_run=a.hard_run, min_cover=a.min_cover)

    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
