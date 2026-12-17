"""赛马批次与候选稿。兼容最初平铺的 cand_*.json。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid
from contextlib import contextmanager


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_file(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        value = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)
        temp.write_text(value, encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def project_lock(folder: Path):
    """进程退出时操作系统自动释放，避免重跑、采纳与落盘互相覆盖。"""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / '.lock').open('a+b') as handle:
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('该素材正在处理，请等待本轮结束。') from exc
        yield


def current_batch(arena: Path) -> Path:
    batch = read_json(arena / 'current.json', {}).get('batch', '')
    if re.fullmatch(r'[a-f0-9]{32}', batch):
        return arena / 'runs' / batch
    return arena


def delivery_status(item: dict) -> str:
    data = item.get('data') or {}
    if not item.get('ok') or not data:
        return 'failed'
    if (item.get('copy_check') or {}).get('passed') is False:
        return 'revise'
    report = item.get('review') or {}
    if not report and data.get('storyboard') and data.get('copy'):
        return 'legacy'
    if not str(data.get('full_story') or '').strip():
        return 'failed'
    if report.get('verdict') == 'revise' or any(i.get('severity') == 'block' for i in report.get('issues') or []):
        return 'revise'
    if report.get('verdict') == 'pass' and (item.get('copy_check') or {}).get('passed') is True:
        return 'ready'
    return 'pending'


def candidates(folder: Path) -> list[dict]:
    results = []
    for path in sorted(folder.glob('cand_*.json')):
        try:
            raw = path.read_bytes()
            item = json.loads(raw.decode('utf-8-sig'))
            if not isinstance(item, dict) or not isinstance(item.get('index'), int):
                continue
            # 旧稿同号、同模型重写时，文件名和内容共同决定唯一标识。
            item['candidate_id'] = hashlib.sha256(path.name.encode() + raw).hexdigest()[:24]
            item['delivery_status'] = delivery_status(item)
            results.append(item)
        except (OSError, ValueError):
            continue
    return sorted(results, key=lambda x: x['index'])


def resolve(arena: Path, index: int, candidate_id: str = '') -> dict:
    matches = [r for r in candidates(current_batch(arena)) if r['index'] == index]
    if candidate_id:
        matches = [r for r in matches if r['candidate_id'] == candidate_id]
    if not matches:
        raise ValueError('当前批次找不到这份稿件，请刷新后重新选择。')
    if len(matches) != 1:
        raise ValueError('旧批次有同号稿件，请从对应卡片采纳，或指定 --candidate-id。')
    return matches[0]


def profile_dir(root: Path, name: str) -> Path:
    folder = (root / 'profiles' / name).resolve()
    if folder.parent != (root / 'profiles').resolve() or name.startswith(('.', '_')):
        raise ValueError('画像名称无效')
    return folder


def remember(root: Path, profile: str, kind: str, source: str, text: str, note: str = '') -> None:
    if kind not in ('approved', 'rejected', 'voice', 'edit') or not text.strip():
        raise ValueError('样本类型或正文无效')
    folder = profile_dir(root, profile) / 'story-samples'
    signature = hashlib.sha256((kind + text + note).encode()).hexdigest()[:24]
    write_file(folder / f'{signature}.json', {
        'kind': kind, 'source': source[:300], 'text': text, 'note': note, 'time': time.time(),
    })
