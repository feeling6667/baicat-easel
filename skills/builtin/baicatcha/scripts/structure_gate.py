#!/usr/bin/env python3
"""分镜与配文检查。兼容历史结构标签，按内容给出具体页码。"""
from __future__ import annotations

import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import re


def norm(text: str) -> str:
    return ''.join(c for c in text if c.isalnum())


def _load_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def check(out_dir: Path, tag: str = '', ending_text: str = '', opening_text: str = '',
          pages: list[dict] | None = None, lookback: int = 2) -> dict:
    errors, notes = [], []
    previous = ''
    bubbles = 0
    if ending_text and pages is None and (out_dir / 'pages.json').is_file():
        pages = _load_json(out_dir / 'pages.json').get('pages', [])
    for pos, page in enumerate(pages or [], 1):
        label = f'P{pos}'
        narration = str(page.get('narration') or '')
        text = norm(narration)
        quotes = [norm(d.get('text') or '') for d in page.get('dialogues') or [] if isinstance(d, dict)]
        bubbles += len(quotes)
        if pos == 1 and quotes:
            notes.append('封面有气泡，请检查首屏可读性。')
        clauses = {norm(s) for s in re.split(r'[，。！？；：、,!?;:\n]', narration)}
        clauses.update(norm(s) for s in re.findall(r'[“「]([^”」]+)[”」]', narration))
        if any(q and (q == text or q in clauses or (len(q) >= 8 and q in text)) for q in quotes):
            errors.append(f'{label} 旁白与气泡重复了同一句话。')
        elif any(len(q) >= 2 and q in text for q in quotes):
            notes.append(f'{label} 气泡和旁白有相同短语，请结合语境核对。')
        if re.search(r'[“「][^”」]+[”」]', narration):
            notes.append(f'{label} 旁白有直接引语，核对说话人和气泡。')
        if text and len(text) >= 8 and previous == text:
            errors.append(f'{label} 与上一页旁白相同。')
        elif len(text) > 10 and previous and SequenceMatcher(None, text, previous).ratio() > .74:
            notes.append(f'{label} 与前页相似，检查能否合并。')
        if len(text) >= 10 and text in norm(ending_text):
            notes.append(f'配文复用了 {label} 的旁白。')
        if len(narration) > 55:
            notes.append(f'{label} 字较多，核对留白和字号。')
        previous = text
        if re.search(r'彩铅故事\s*·?\s*第\s*\d+\s*期|这是一个真实发生过的故事', narration):
            errors.append(f'{label} 含栏目尾签。')
    if bubbles > 3:
        notes.append(f'全篇有 {bubbles} 条气泡对白，请检查是否能转述或省略。')
    if re.search(r'评论区(?:留言|告诉我)|彩铅故事\s*·?\s*第\s*\d+\s*期', ending_text):
        errors.append('配文含固定互动喊话或栏目尾签。')
    return {'passed': not errors, 'structure_tag': tag, 'warnings': notes,
            'violations': [{'kind': 'content', 'detail': errors}] if errors else []}


def format_report(report: dict) -> str:
    messages = [msg for issue in report['violations'] for msg in issue['detail']]
    messages.extend(report['warnings'])
    return '[分镜检查] ' + (' / '.join(messages) or '未发现文字重复或固定尾签。')


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="配文与分镜重复检查")
    ap.add_argument("--dir", required=True, help="产物目录，如 outputs/viral-xxx")
    ap.add_argument("--tag", default="", help="历史结构备注，可选")
    ap.add_argument("--text", default="", dest="ending_text", help="配文正文")
    ap.add_argument("--opening", default="", dest="opening_text", help="兼容旧版开头参数")
    ap.add_argument("--pages-json", default="", help="pages.json 路径，用于生图前扫描分镜画面/旁白/对白")
    ap.add_argument("--lookback", type=int, default=2, help="兼容旧版历史参数")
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
    raise SystemExit(main())
