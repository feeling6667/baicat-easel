"""图文故事回归验证。所有模型替身都只在测试进程内生效。"""
import argparse
import asyncio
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


SOURCE = '我七岁那年，想买一瓶五块钱的橙汁。大人问我懂不懂事。二十年后，我自己挣钱了，买饮料还是有些犹豫。女儿说想喝，我买了两瓶。'
PLAN = {'sufficient': True, 'focus': '想买东西的犹豫', 'facts': ['七岁', '五块钱'], 'matches': [
    {'id': 'M3', 'level': 'partial', 'evidence': ['七岁那年', '二十年后'], 'use': '时间对照'},
    {'id': 'M4', 'level': 'full', 'evidence': ['旧钱包', '铅笔字'], 'use': '隐藏真相'},
]}


def test_run_stops_after_material_review(tmp_path, monkeypatch):
    (tmp_path / 'source.txt').write_text('七岁那年想喝果汁。二十年后还心虚。', encoding='utf8')
    calls = []

    def assess(source, models, kind):
        calls.append((models, kind))
        return {'review_id': 'test', 'recommendation': {'grade': 'C'}}

    monkeypatch.setattr(arena, 'review_material', assess)
    monkeypatch.setattr(arena, 'ask', lambda *args: pytest.fail('不应开始写稿'))
    assert arena.main(['run', '--dir', str(tmp_path), '--models', 'one']) == 2
    assert calls == [(['one'], 'external')]
    assert not (tmp_path / 'arena/current.json').exists()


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


def test_methods_need_specific_events_and_revelations():
    events = [{'event': '买饮料', 'quote': '七岁那年', 'action': True},
              {'event': '买饮料', 'quote': '二十年后', 'action': True}]
    match = dict(PLAN['matches'][0], id='M1', events=events)
    reveal = dict(PLAN['matches'][0], id='M4')
    plan = dict(PLAN, matches=[match, reveal])
    assert not editor.plan_from_source(SOURCE, plan, 'own')['matches']
    events[1]['event'] = '自己挣钱'
    assert [m['id'] for m in editor.plan_from_source(SOURCE, plan, 'own')['matches']] == ['M1']


@pytest.mark.parametrize('outcome', ['revise', 'pending', 'unchanged', 'failed', 'ready'])
def test_review_before_delivery(monkeypatch, tmp_path, outcome):
    (tmp_path / 'source.txt').write_text(SOURCE, encoding='utf-8')
    calls = []
    initial = '大人跟我说：“哪有你这么不懂事的？”'
    revised = '大人问我懂不懂事。'

    def fake(model, task, payload):
        calls.append(task)
        if task == editor.PLANNER:
            return PLAN
        if task == editor.WRITER:
            assert '情绪' not in payload and '原文依据' not in payload
            if outcome == 'failed':
                raise ValueError('返回空白')
            if '返修意见' in payload and outcome != 'unchanged':
                return {'full_story': revised}
            return {'full_story': initial if outcome != 'pending' else revised}
        if outcome == 'pending':
            raise ValueError('编辑离线')
        verdict = 'revise' if outcome == 'revise' else 'pass'
        return {'verdict': verdict, 'summary': '检查完毕', 'issues': []}

    monkeypatch.setattr(arena, 'ask', fake)
    monkeypatch.setattr(arena, 'confirmed_review', lambda *args: {})
    result = arena.main(['run', '--dir', str(tmp_path), '--models', 'one', '--review-id', 'test'])
    row = arena_store.resolve(tmp_path / 'arena', 1)
    assert row['delivery_status'] == ('revise' if outcome == 'unchanged' else outcome)
    assert calls.count(editor.WRITER) == (1 if outcome in ('pending', 'failed') else 2)
    comparison = (tmp_path / 'arena/compare.md').read_text(encoding='utf-8')
    assert initial not in comparison
    if outcome == 'ready':
        assert result == 0 and revised in comparison and calls.count(editor.REVIEWER) == 2
    else:
        assert result == 1 and '零篇通过' in comparison and revised not in comparison
        assert arena.main(['pick', '--dir', str(tmp_path), '--index', '1']) == 2
        assert editor.LAYOUT not in calls


def test_only_failed_review_falls_back(monkeypatch):
    calls = []

    def fake(model, task, payload):
        calls.append(model)
        if model == 'one':
            return {'full_story': '我想买瓶橙汁。'}
        if model == 'two':
            raise ValueError('编辑离线')
        return {'verdict': 'pass', 'summary': '通过', 'issues': []}

    monkeypatch.setattr(arena, 'ask', fake)
    context = {'原始素材': SOURCE, 'kind': 'own', '类型': '本人原稿'}
    row = arena._run_one(1, 'one', ['two', 'three'], context, {'name': '原味', 'methods': []})
    assert calls == ['one', 'two', 'three']
    assert row['reviewer'] == 'three' and row['delivery_status'] == 'ready'


@pytest.mark.parametrize('duplicate', ['七岁那年，', '七岁', '岁那年'])
def test_same_passage_is_not_two_points_in_time(duplicate):
    match = dict(PLAN['matches'][0], level='full', evidence=['七岁那年', duplicate])
    plan = editor.plan_from_source('我七岁那年想喝橙汁。', dict(PLAN, matches=[match]), 'own')
    assert not plan['matches']
    assert not editor.directions(plan, 1)[0]['methods']


def test_arena_preserves_pasted_text_and_reads_shared_links(monkeypatch):
    from web import app as web_app

    url = 'https://example.org/story'
    reads = []

    async def read_link(req):
        reads.append(req.url)
        return {'ok': True, 'kind': 'article', 'text': '链接正文'}

    monkeypatch.setattr(web_app, 'api_link_read', read_link)
    for kind in ('external', 'own', 'submission', 'fiction'):
        request = web_app.ArenaRunReq(text=SOURCE + '\n' + url, source_type=kind)
        assert asyncio.run(web_app._arena_source(request)) == (SOURCE, url, '粘贴正文')
    assert not reads
    for request in (web_app.ArenaRunReq(text=url),
                    web_app.ArenaRunReq(text='复制打开抖音 ' + url),
                    web_app.ArenaRunReq(text='选题标题', source_url=url, from_idea=True)):
        assert asyncio.run(web_app._arena_source(request)) == ('链接正文', url, '网页正文')
    assert reads == [url] * 3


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
    monkeypatch.setattr(arena, 'confirmed_review', lambda *args: {})
    args = argparse.Namespace(dir=str(out), review_id='test', models='one,two', profile='图文故事', kind='external')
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

    # 只改第二页且未手动运行 sync，再切换两份候选稿。
    revised = '等我挣了钱。\n怎么还站着没动？'
    script.write_text(script.read_text(encoding='utf-8').replace('买得起了，怎么还会犹豫？', revised), encoding='utf-8')
    (out / 'copy.md').write_text('# 我换了标题\n\n自己的配文。\n\n#童年\n', encoding='utf-8')
    args.index = 2
    assert arena.cmd_pick(args) == 0
    assert revised not in script.read_text(encoding='utf-8')
    args.index = 1
    assert arena.cmd_pick(args) == 0 and calls.count(editor.LAYOUT) == 2
    restored = arena_store.read_json(out / 'pages.json')['pages']
    assert [page['narration'] for page in restored] == ['那天，我想买瓶橙汁。', revised]
    assert not vp._sync_editable_script(out)
    assert arena_store.read_json(out / 'work/copy.json') == {
        'title': '我换了标题', 'body': '自己的配文。', 'tags': ['童年']}
    assert vp._read_manifest(out)['dirty_pages'] == [1, 2]
