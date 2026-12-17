import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from web import app
import link_reader as reader
import monid_intel
from skills.builtin.baicatcha.scripts import arena


URL = 'https://www.reddit.com/r/test/comments/abc123/a_title/'


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, 'CACHE_DIR', tmp_path)
    monkeypatch.setattr(monid_intel, 'OUT_DIR', tmp_path)


def test_article_preserves_long_body_and_ignores_comments(monkeypatch):
    html = ('<shreddit-post><div slot="text-body"><p>Yes.</p><p>' + 'a' * 9000 +
            '</p><p>End.</p></div></shreddit-post><div>Comments</div>')
    monkeypatch.setattr(reader, '_get', lambda *a, **k: (html.encode(), {}))
    data = reader.read_link(URL)
    assert data['text'] == 'Yes.\n' + 'a' * 9000 + '\nEnd.'
    assert reader.read_link(URL + '?ref=share')['cached']
    monkeypatch.setattr(reader, '_get', lambda *a, **k: (b'<main>Sign in</main>', {}))
    assert not reader.read_link(URL, refresh=True)['ok']
    assert reader.read_link(URL)['text'] == data['text']


def sample_report(status='thin'):
    def criteria(items):
        return [dict(id=key, level='strong', reason='可核对', evidence=[1]) for key, _ in items]

    return dict(completeness=dict(status='complete', reason='原文完整', missing=[]),
                progression=dict(status=status, cause='起因', action='行动', response='回应', change='变化',
                                 evidence=[1] if status == 'thin' else [1, 2, 3]),
                visual=dict(level='weak', reason='细节有限', scenes=[dict(description='场景', evidence=1)]),
                factual_support=dict(level='medium', risk='结局未决', unsupported_elements=['另一方态度']),
                story=criteria(arena.story_review.STORY_DIMENSIONS),
                audience=criteria(arena.story_review.AUDIENCE_DRIVERS),
                recommendation=dict(grade='S', reason='理由', best='亮点', weakest='弱点', drop_reason='风险', edit_advice='建议'))


def test_review_offline_and_version_change(monkeypatch):
    article = app.ArticleInput(url=URL, text='A full story about Christmas.')
    saved = asyncio.run(app.api_link_article(article))
    monkeypatch.setattr(app, '_link_host_allowed', lambda host: pytest.fail('unexpected network'))
    cached = asyncio.run(app.api_link_read(app.LinkReadRequest(url=URL)))
    assert cached['cached'] and cached['text'] == article.text
    assert cached['material_ready'] and saved['material_ready']
    calls = []

    def assess(model, task, payload):
        assert task == arena.story_review.INSTRUCTIONS
        assert payload['原始素材'] == {1: article.text}
        calls.append(model)
        return sample_report()

    monkeypatch.setattr(arena, 'ask', assess)
    ref = dict(url=URL, created=saved['created'], action='create')
    with pytest.raises(HTTPException):
        app._material_message('[Easel原文]' + json.dumps(ref))
    req = app.ArenaRunReq(text='标题', source_url=URL, created=saved['created'], models=['one', 'two'])
    report = asyncio.run(app.api_arena_review(req))
    assert calls == ['one'] and report['recommendation']['grade'] == 'C'
    assert len(report['story']) == 9 and len(report['audience']) == 7
    assert asyncio.run(app.api_link_read(app.LinkReadRequest(url=URL)))['review'] == report
    ref['review_id'] = report['review_id']
    message = '[Easel原文]' + json.dumps(ref)
    prompt = app._material_message(message)
    assert article.text in prompt and '本土化' in prompt and report['review_id'] in prompt
    assert '翻译' in app._material_message('[Easel原文]' + json.dumps(dict(ref, action='translate')))
    monkeypatch.setattr(reader.time, 'time', lambda: saved['created'] + 60)
    asyncio.run(app.api_link_article(app.ArticleInput(url=URL, text='Updated text.')))
    with pytest.raises(HTTPException) as exc:
        app._material_message(message)
    assert exc.value.status_code == 409


def test_cache_expires_without_extending_on_read(tmp_path, monkeypatch):
    data = asyncio.run(app.api_link_article(app.ArticleInput(url=URL, text='Original')))
    path = reader._cache_path(URL)
    unrelated = tmp_path / 'notes.json'
    unrelated.write_text('{}')
    os.utime(unrelated, (0, 0))
    now = data['created'] + reader.CACHE_TTL - 1
    monkeypatch.setattr(time, 'time', lambda: now)
    assert reader.read_link(URL)['cached']
    now += 1
    assert reader._load_cache(URL, False) is None
    now += 1
    reader.purge_cache()
    assert unrelated.exists() and not path.exists()


def test_monid_only_stores_untruncated_posts():
    short = URL.replace('abc123', 'xyz987')
    items = [dict(url=URL, text='a' * 999 + '…'), dict(url=short, text='Short story.')]
    monid_intel._emit('reddit_sub', 'test', 'reddit', items, {}, SimpleNamespace())
    assert reader._load_cache(URL, False) is None
    assert reader.read_link(short)['text'] == 'Short story.'
    with pytest.raises(HTTPException):
        asyncio.run(app.api_link_article(app.ArticleInput(url=URL, text=items[0]['text'])))


def test_monid_push_preserves_order_without_review(tmp_path, monkeypatch):
    ideas = tmp_path / 'ideas.json'
    monkeypatch.setattr(monid_intel, 'IDEAS_FILE', ideas)
    monkeypatch.setattr(reader, 'read_link', lambda *a, **k: pytest.fail('不逐条请求全文'))
    monkeypatch.setattr(arena, 'ask', lambda *a: pytest.fail('不提前筛选'))
    items = [{'title': title, 'url': URL.replace('abc123', str(i))}
             for i, title in enumerate(['过节', '自述', '借车', '截断'])]
    items[-1]['text'] = 'a' * 999 + '…'
    for _ in range(2):
        monid_intel._emit('reddit_search', 'test', 'reddit', items, {}, SimpleNamespace(push=True))
    rows = json.loads(ideas.read_text(encoding='utf8'))
    assert [r['title'] for r in rows] == [i['title'] for i in items]


def test_confirmed_review_bound_to_text_kind_and_expiry(monkeypatch):
    source = '提议。被拒。打算另过。'
    monkeypatch.setattr(arena, 'ask', lambda *a: sample_report('open'))
    report = arena.review_material(source, ['one'], 'own')
    review_id = report['review_id']
    assert arena.confirmed_review(source, 'own', review_id)['progression']['status'] == 'open'
    for text, kind in [(source + '改动', 'own'), (source, 'external')]:
        with pytest.raises(ValueError):
            arena.confirmed_review(text, kind, review_id)
    monkeypatch.setattr(time, 'time', lambda: report['expires'])
    with pytest.raises(ValueError):
        arena.confirmed_review(source, 'own', review_id)
    reader.purge_cache()
    assert not reader._cache_path('review:' + review_id).exists()


@pytest.mark.parametrize('bad', ['missing', 'fake', 'overlap', 'id'])
def test_invalid_review_cannot_start_arena(monkeypatch, bad):
    report = sample_report('resolved')
    if bad == 'missing':
        report['story'].pop()
    if bad == 'fake':
        report['audience'][0]['evidence'] = ['原文没有的话']
    if bad == 'overlap':
        report['progression']['evidence'] = [1, 1, 2]
    if bad == 'id':
        report['visual']['scenes'][0]['evidence'] = 77
    monkeypatch.setattr(arena, 'ask', lambda *a: report)
    with pytest.raises(ValueError, match='未能提交'):
        arena.review_material('提议。被拒。打算另过。', ['one'], 'own')


def test_incomplete_and_unreviewed_cannot_enter_arena(monkeypatch):
    source = '找了工作。被拒。后来又去。'
    report = sample_report('resolved')
    report['completeness']['status'] = 'incomplete'
    monkeypatch.setattr(arena, 'ask', lambda *a: report)
    result = arena.review_material(source, ['one'], 'external')
    assert result['recommendation']['grade'] == '补充原文'
    for token in ('', result['review_id']):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(app.api_arena_run(app.ArenaRunReq(text=source, review_id=token, models=['one'])))
        assert exc.value.status_code == 409
