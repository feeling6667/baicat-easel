"""图文故事回归验证。所有模型替身都只在测试进程内生效。"""
import argparse
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/builtin/baicatcha/scripts'))
import arena
import arena_store
import story_editor as editor
import structure_gate
import viral_pipeline as vp


SOURCE = '我七岁那年，想买一瓶五块钱的橙汁。二十年后，我自己挣钱了，买饮料还是有些犹豫。'
PLAN = {'sufficient': True, 'focus': '想买东西的犹豫', 'facts': ['七岁', '五块钱'], 'matches': [
    {'id': 'M3', 'level': 'partial', 'evidence': ['七岁那年', '二十年后'], 'use': '时间对照'},
    {'id': 'M4', 'level': 'full', 'evidence': ['旧钱包', '铅笔字'], 'use': '隐藏真相'},
]}


def test_evidence_is_required():
    plan = editor.plan_from_source(SOURCE, PLAN, 'external')
    assert [m['id'] for m in plan['matches']] == ['M3']
    options = editor.directions(plan, 5)
    assert options[0]['name'] == '原味讲述'
    assert 'technique' not in options[1]['methods'][0]
    assert all(not d['methods'] for d in editor.directions({'matches': []}, 5))
    with pytest.raises(ValueError, match='需要补充'):
        editor.plan_from_source('亲情', {'sufficient': False}, 'external')
    assert not editor.plan_from_source('亲情', {'sufficient': False}, 'fiction')['matches']


def test_multiple_methods_are_optional():
    plan = editor.plan_from_source(SOURCE, {**PLAN, 'matches': [*PLAN['matches'],
        {'id': 'M2', 'level': 'full', 'evidence': ['想买一瓶', '有些犹豫'], 'use': '影响'}]}, 'external')
    assert [len(row['methods']) for row in editor.directions(plan, 5)] == [0, 1, 1, 2, 0]


def test_double_count_and_mismatch(tmp_path):
    pages = [{'narration': '她问：“你懂不懂事？”', 'dialogues': [{'text': '你懂不懂事？'}]}]
    assert not structure_gate.check(tmp_path, pages=pages)['passed']
    assert structure_gate.check(tmp_path, pages=[{'narration': '过了两年，他俩和解了。'}])['passed']
    for narration, quote in [('我不知道。', '知道。'), ('我摆手说不用。', '不用。')]:
        page = {'narration': narration, 'dialogues': [{'text': quote}]}
        assert structure_gate.check(tmp_path, pages=[page])['passed']
    assert editor.story_units('哎……我还在等。') == ['哎……', '我还在等。']
    with pytest.raises(ValueError, match='遗漏'):
        editor.assemble({'pages': [{'title': '开头', 'visual_zh': '家', 'end': 1}]}, ['原文', '结尾'], PLAN, '原味')


def test_legacy_same_index(tmp_path):
    for name in ('old', 'new'):
        arena_store.write_file(tmp_path / f'cand_3_{name}.json', {'index': 3, 'model': name})
    with pytest.raises(ValueError, match='同号'):
        arena_store.resolve(tmp_path, 3)
    for row in arena_store.candidates(tmp_path):
        assert arena_store.resolve(tmp_path, 3, row['candidate_id'])['model'] == row['model']


def test_selection_round_trip(tmp_path, monkeypatch):
    out = tmp_path / 'outputs/viral-test'
    out.mkdir(parents=True)
    (out / 'source.txt').write_text(SOURCE, encoding='utf-8')
    monkeypatch.setattr(vp, 'ROOT', tmp_path)
    calls = []

    def fake(model, task, payload):
        calls.append(task)
        if task == editor.PLANNER:
            return PLAN
        if task == editor.WRITER:
            assert 'M4' not in str(payload)
            return {'full_story': '我想喝瓶橙汁。买得起了，怎么还会犹豫？'}
        if task == editor.REVIEWER:
            return {'verdict': 'pass', 'summary': '语气自然', 'issues': []}
        assert task == editor.LAYOUT
        return {'topic': '橙汁', 'pages': [
            {'title': '小时候', 'end': 1, 'visual_zh': '超市'},
            {'title': '长大后', 'end': 2, 'visual_zh': '冷柜'}],
            'copy': {'title': '买瓶橙汁', 'body': '我还没想明白。'}}

    monkeypatch.setattr(arena, 'ask', fake)
    args = argparse.Namespace(dir=str(out), models='one,two', profile='图文故事', kind='external')
    assert arena.cmd_run(args) == 0
    folder = arena_store.current_batch(out / 'arena')
    rows = arena_store.candidates(folder)
    assert 'storyboard' not in rows[0]['data'] and editor.LAYOUT not in calls
    assert len(rows) == 2 and all(x['model'] != x['reviewer'] for x in rows)
    assert arena.cmd_run(args) == 0
    with pytest.raises(ValueError):
        arena_store.resolve(out / 'arena', 1, rows[0]['candidate_id'])
    assert len(arena_store.candidates(folder)) == 2
    args = argparse.Namespace(dir=str(out), index=1, candidate_id='', platform='douyin', skip_structure_gate=False)
    assert arena.cmd_pick(args) == 0
    assert arena.cmd_pick(args) == 0 and calls.count(editor.LAYOUT) == 1
    assert ''.join(p['narration'] for p in arena_store.read_json(out / 'pages.json')['pages']) == rows[0]['data']['full_story']
    script = out / 'script.md'
    script.write_text(script.read_text(encoding='utf-8').replace('我想喝瓶橙汁。', '那天，我想买瓶橙汁。'), encoding='utf-8')
    assert vp._sync_editable_script(out)
    assert vp._read_manifest(out)['dirty_pages'] == [1]
    assert not vp._sync_editable_script(out)
    samples = editor.related_samples(tmp_path, '图文故事', '橙汁的故事')
    assert (tmp_path / 'profiles/图文故事/story-samples').exists()
    assert any(s['kind'] == 'edit' and s['excerpt'] == '那天，我想买瓶橙汁。' for s in samples)
    assert not any(sample.get('kind') == 'approved' for sample in samples)
