"""Built-in adapters retain upstream compatibility after moving out of web/app.py."""
from __future__ import annotations

import sys
import asyncio
import web.app as web
from easel.trends.service import TrendService
from easel.trends import service as service_module
from easel.trends.protocol import utc_now, CollectorError
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from easel.trends import builtin
from easel.trends.protocol import validate_payload
from easel.trends.sources import load_sources


@pytest.mark.parametrize("response,hot,url", [
    ({"data": ["标题", "   "]}, "", ""),
    ({"data": [{"Title": "标题", "HotValue": 1234567, "Url": "https://example.com/1"}]},
     "1234567", "https://example.com/1"),
    ({"data": [{"target": {"title": "标题", "url": "https://api.zhihu.com/questions/123",
                            "metrics_area": {"text": "387 万热度"}}}]},
     "387 万热度", "https://www.zhihu.com/question/123"),
    ({"data": [{"title": "标题", "hot": "118万", "url": "https://example.com/1"}]},
     "118万", "https://example.com/1"),
    ({"data": {"list": [{"word": "标题", "num": 42}]}}, "42", ""),
    ({"data": {"data": [{"name": "标题"}]}}, "", ""),
])
def test_builtin_normalizes_upstream_shapes(response, hot, url):
    assert builtin.parse_upstream(response) == [{"title": "标题", "url": url, "heat": {"text": hot}}]


@pytest.mark.parametrize("bad", [{}, {"data": None}, {"data": "invalid"}, {"data": [1, 2]},
                                  {"data": [{"hot": "1"}]}, []])
def test_builtin_rejects_junk(bad):
    assert builtin.parse_upstream(bad) == []


@pytest.mark.parametrize("mode", ["exception", "empty", "malformed"])
def test_builtin_falls_back_and_returns_wire_contract(monkeypatch, mode):
    calls = []

    def fetch(url):
        calls.append(url)
        if len(calls) == 1:
            if mode == "exception":
                raise OSError("upstream unavailable")
            if mode == "malformed":
                return {"data": [{"title": "bad link", "url": "javascript:alert(1)"}]}
            return {"data": []}
        return {"data": [{"title": "备用热点"}]}

    monkeypatch.setattr(builtin, "fetch_json", fetch)
    result = validate_payload(builtin.collect_platform("weibo"))
    assert result["items"][0]["title"] == "备用热点"
    assert calls == list(builtin.SOURCES["weibo"])


@pytest.fixture(autouse=True)
def isolated_trend_service(monkeypatch, tmp_path):
    sources = load_sources(tmp_path, {})
    monkeypatch.setattr(web, "_trend_registry", lambda: (sources, {}, []))
    monkeypatch.setattr(web, "_TREND_SERVICE", TrendService())


def test_trends_reuses_cached_items_when_all_sources_fail(monkeypatch):
    monkeypatch.setattr(service_module, "collect", lambda *args: {
        "version": 1, "fetched_at": utc_now(), "items": [{"title": "缓存热点"}]})
    first = asyncio.run(web.api_trends("weibo", 15))["trends"][0]
    def fail(*args):
        raise CollectorError("http_failed")
    monkeypatch.setattr(service_module, "collect", fail)
    for entry in web._TREND_SERVICE._entries.values():
        entry.attempted_at = 0
    group = asyncio.run(web.api_trends("weibo", 15))["trends"][0]
    assert group["items"] == first["items"]
    assert group["stale"] is True
    assert group["error"]["code"] == "http_failed"


# ---- 共鸣度打分与 mode 参数 ----
#
# 背景：平台总榜天然被时政社会硬新闻占满，而用户赛道是家庭/情感/人际故事。后端因此加了一层
# "共鸣度"打分（_resonance_score）把相关选题捞出来重排，并由 /api/trends 的 mode 参数切换。
# 这里守住三件事：打分的正负向、单层封顶不被同义词刷分、以及 mode="all" 的向后兼容。

# 家庭/情感/人际类标题：关系词 + 情绪词 / 冲突词，是"看了想讲两句"的选题。
RESONANCE_TITLES = (
    "婆婆和儿媳因为彩礼闹翻，老公沉默我哭了",
    "我妈生病住院，我辞职照顾却被说不孝，哭了一夜",
    "孩子在学校被同学欺负，我该不该找老师",
    "婆婆来带娃后天天吵架，我快崩溃了",
)

# 官方通稿 / 资本市场类标题：一眼就是硬新闻，不该占用共鸣位。
HARD_NEWS_TITLES = (
    "国务院常务会议召开，部署新一轮政策，外交部发布声明",
    "公司发布年报，营收增长，证监会关注",
    "央行降准，A股涨停",
    "人工智能大会召开，多部门发布新政策",
)


def _item(title: str) -> dict:
    """造一条归一化后的热榜条目，形状与 _parse_hot 的输出一致。"""
    return {"title": title, "hot": "", "url": ""}


def _stub_fetch(monkeypatch, payload: dict) -> None:
    """把 _fetch_platform 换成固定条目，测试不打真实网络。"""
    def fetch(source, environment, limit):
        items = [dict(i) for i in payload.get(source.id, [])][:limit]
        return {"platform": source.id, "label": source.label, "items": items, "ok": bool(items),
                "status": "fresh" if items else "error", "stale": False, "fetched_at": utc_now(),
                "last_attempt_at": 0, "error": None}
    monkeypatch.setattr(web._TREND_SERVICE, "get", fetch)


@pytest.mark.parametrize("title", RESONANCE_TITLES)
def test_resonance_score_rewards_personal_story_titles(title):
    """家庭/情感/人际类标题必须得正分——否则它们永远挤不过总榜上的硬新闻。"""
    assert web._resonance_score(title) > 0


@pytest.mark.parametrize("title", HARD_NEWS_TITLES)
def test_resonance_score_penalizes_hard_news_titles(title):
    """公文/会议/资本市场类标题要拿非正分，被 _resonance_group 过滤掉。"""
    assert web._resonance_score(title) <= 0


@pytest.mark.parametrize("raw", ["", None, "   ", "\n", "！！！", "###", "，。！？", "1234567890"])
def test_resonance_score_returns_zero_for_blank_or_symbol_only(raw):
    """空串 / None / 纯空白 / 纯符号要安静地返回 0，不能抛异常（脏标题会从接口直接透传进来）。"""
    assert web._resonance_score(raw) == 0


def test_resonance_score_strips_surrounding_whitespace():
    """首尾空白不该影响打分——真实热榜标题常带空格。"""
    assert web._resonance_score("  我妈生病住院  ") == web._resonance_score("我妈生病住院")
    assert web._resonance_score("  我妈生病住院  ") > 0


def test_resonance_score_caps_hits_within_a_layer():
    """同一层堆同义词不能无限加分：命中数超过 _RESONANCE_LAYER_CAP 后分数不再上涨。"""
    cap = web._RESONANCE_LAYER_CAP
    assert web._resonance_score("哭") == 4                       # 情绪层权重 4，单次命中照样计
    assert web._resonance_score("哭破防心寒") == 4 * cap          # 正好 cap 次
    assert web._resonance_score("哭破防心寒崩溃泪目") == 4 * cap   # 远超 cap 次，分数与上面一致


def test_resonance_score_sums_across_layers():
    """封顶只作用于单层：不同层的信号要能叠加，否则"关系词+情绪词"的强共鸣标题会被压平。"""
    assert web._resonance_score("哭破防心寒") == 12          # 情绪层 4 × cap(3)
    assert web._resonance_score("哭破防心寒离婚出轨") == 18   # 再叠冲突层 3 × 2


def test_resonance_group_merges_filters_sorts_and_truncates():
    """_resonance_group：合并多平台、滤掉 score<=0、按 score 降序、按 limit 截断，并带上来源平台。"""
    groups = [
        {"platform": "weibo", "label": "微博", "ok": True, "items": [
            _item("婆婆和儿媳因为彩礼闹翻，老公沉默我哭了"),        # 27
            _item("国务院常务会议召开，部署新一轮政策"),             # 硬新闻 → 滤掉
            _item("我妈生病住院，我辞职照顾却被说不孝，哭了一夜"),    # 23
        ]},
        {"platform": "douyin", "label": "抖音", "ok": True, "items": [
            _item("央行降准，A股涨停"),                              # 硬新闻 → 滤掉
            _item("孩子在学校被同学欺负，我该不该找老师"),            # 16
        ]},
    ]
    group = web._resonance_group(groups, 3)
    assert group["platform"] == "resonance" and group["label"] == "我的赛道"
    assert group["ok"] is True
    assert [i["title"] for i in group["items"]] == [
        "婆婆和儿媳因为彩礼闹翻，老公沉默我哭了",
        "我妈生病住院，我辞职照顾却被说不孝，哭了一夜",
        "孩子在学校被同学欺负，我该不该找老师",
    ]
    # 来源平台跟着条目走，前端点开才知道跳哪儿；原始字段也要保住
    assert [i["platform"] for i in group["items"]] == ["weibo", "weibo", "douyin"]
    assert [i["label"] for i in group["items"]] == ["微博", "微博", "抖音"]
    assert all(i["hot"] == "" and i["url"] == "" for i in group["items"])
    scores = [i["score"] for i in group["items"]]
    assert scores == sorted(scores, reverse=True) and all(s > 0 for s in scores)
    assert len(web._resonance_group(groups, 2)["items"]) == 2


def test_resonance_group_ok_is_false_only_when_every_platform_fails():
    """ok 语义与其它分组一致：所有源都挂了才算 False；取到了但全被滤掉仍是 True。"""
    dead = [
        {"platform": "weibo", "label": "微博", "ok": False, "items": []},
        {"platform": "douyin", "label": "抖音", "ok": False, "items": []},
    ]
    assert web._resonance_group(dead, 10) == {
        "platform": "resonance", "label": "我的赛道", "items": [], "ok": False,
    }

    fetched_but_filtered = [
        {"platform": "weibo", "label": "微博", "ok": True, "items": [_item("央行降准，A股涨停")]},
        {"platform": "douyin", "label": "抖音", "ok": False, "items": []},
    ]
    group = web._resonance_group(fetched_but_filtered, 10)
    assert group["ok"] is True and group["items"] == []


def test_api_trends_all_mode_keeps_legacy_shape(monkeypatch):
    """mode 不传（默认 "all"）时返回结构必须与改动前一致：多平台分组、条目无 score、不重排。"""
    payload = {
        "weibo": [_item("婆婆和儿媳因为彩礼闹翻，老公沉默我哭了"), _item("央行降准，A股涨停")],
        "douyin": [_item("孩子在学校被同学欺负，我该不该找老师")],
    }
    _stub_fetch(monkeypatch, payload)
    data = asyncio.run(web.api_trends("weibo,douyin", 5))
    assert [g["platform"] for g in data["trends"]] == ["weibo", "douyin"]
    assert [g["label"] for g in data["trends"]] == ["微博", "抖音"]
    assert "mode" not in data                      # 旧前端不认识这个字段，别凭空多出来
    assert isinstance(data["updated"], int)
    for g in data["trends"]:
        assert g["ok"] is True
        assert [i["title"] for i in g["items"]] == [i["title"] for i in payload[g["platform"]]]
        for item in g["items"]:
            assert set(item) == {"title", "hot", "url"}   # 不按共鸣度重排、不加 score


def test_api_trends_resonance_mode_returns_single_merged_group(monkeypatch):
    """mode="resonance"：多平台合并成一组「我的赛道」，顶层带 mode，条目带 score 且按分降序。"""
    payload = {
        "weibo": [_item("婆婆和儿媳因为彩礼闹翻，老公沉默我哭了"), _item("央行降准，A股涨停")],
        "douyin": [_item("孩子在学校被同学欺负，我该不该找老师"),
                   _item("人工智能大会召开，多部门发布新政策")],
    }
    _stub_fetch(monkeypatch, payload)
    data = asyncio.run(web.api_trends("weibo,douyin", 5, "resonance"))
    assert data["mode"] == "resonance"
    assert len(data["trends"]) == 1
    group = data["trends"][0]
    assert group["platform"] == "resonance" and group["label"] == "我的赛道"
    assert group["ok"] is True
    assert [i["title"] for i in group["items"]] == [
        "婆婆和儿媳因为彩礼闹翻，老公沉默我哭了",
        "孩子在学校被同学欺负，我该不该找老师",
    ]
    assert [i["platform"] for i in group["items"]] == ["weibo", "douyin"]
    assert all(i["score"] > 0 for i in group["items"])


def test_api_trends_resonance_mode_honours_limit(monkeypatch):
    """resonance 模式的输出仍按 limit 截断（候选池会放宽，但吐给前端的条数不变）。"""
    _stub_fetch(monkeypatch, {"weibo": [_item(t) for t in RESONANCE_TITLES]})
    data = asyncio.run(web.api_trends("weibo", 2, "resonance"))
    assert len(data["trends"][0]["items"]) == 2


def test_api_trends_unknown_mode_falls_back_to_all(monkeypatch):
    """没见过的 mode 值按 "all" 处理：不能崩，也不能给出半吊子的单组结构。"""
    payload = {
        "weibo": [_item("婆婆和儿媳因为彩礼闹翻，老公沉默我哭了")],
        "douyin": [_item("央行降准，A股涨停")],
    }
    _stub_fetch(monkeypatch, payload)
    data = asyncio.run(web.api_trends("weibo,douyin", 5, "xyz"))
    assert [g["platform"] for g in data["trends"]] == ["weibo", "douyin"]
    assert "mode" not in data
    assert all(set(i) == {"title", "hot", "url"} for g in data["trends"] for i in g["items"])


def test_api_trends_resonance_mode_ok_follows_source_availability(monkeypatch):
    """共鸣组的 ok 跟着数据源走：全都取不到是 False；取到了但全被滤成硬新闻仍是 True。"""
    _stub_fetch(monkeypatch, {})
    data = asyncio.run(web.api_trends("weibo,douyin", 5, "resonance"))
    assert data["trends"][0]["ok"] is False and data["trends"][0]["items"] == []

    monkeypatch.setattr(web, "_TREND_SERVICE", TrendService())
    _stub_fetch(monkeypatch, {
        "weibo": [_item("央行降准，A股涨停")],
        "douyin": [_item("人工智能大会召开，多部门发布新政策")],
    })
    data = asyncio.run(web.api_trends("weibo,douyin", 5, "resonance"))
    assert data["trends"][0]["ok"] is True and data["trends"][0]["items"] == []
def test_builtin_outage_is_not_successful_empty_result(monkeypatch):
    monkeypatch.setattr(builtin, "fetch_json", lambda url: {"data": []})
    with pytest.raises(RuntimeError):
        builtin.collect_platform("weibo")


def test_all_builtin_platforms_use_public_python_transport(tmp_path):
    sources = load_sources(tmp_path, {})
    assert {s.id for s in sources} == set(builtin.SOURCES)
    assert all(s.type == "python" and Path(s.options["script"]).is_file() for s in sources)
    assert {s.id for s in sources if s.default} == {"weibo", "douyin", "zhihu"}
