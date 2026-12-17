"""技能路由：白名单里的常见问法要命中对的技能，闲聊不该硬套。"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from easel import skill_modules, skill_router  # noqa: E402
from easel.skill_router import candidate_hint, catalog, route, tuwen_workflow  # noqa: E402


@pytest.fixture(autouse=True)
def _all_modules_enabled(monkeypatch):
    """路由单测按「全部模块都开」跑：用户关掉哪些模块是运行时状态，不该让
    测试在另一台机器/另一份开关下红绿不同（小红书相关用例就是这么挂的）。"""
    monkeypatch.setattr(skill_modules, "enabled_ids",
                        lambda: {m["id"] for m in skill_modules.modules()})
    skill_router.reset_cache()
    yield
    skill_router.reset_cache()


def test_whitelist_loads_all_tiers():
    items = catalog()
    tiers = {item["tier"] for item in items}
    assert {"core", "extended", "closing", "background"} <= tiers
    assert len(items) >= 30
    assert all(item["triggers"] for item in items), "每个技能都要有触发词"


@pytest.mark.parametrize("query, expected", [
    # 抖音为主线
    ("做个抖音图文故事", "baicatcha"),
    ("把这条爆款视频改成图文故事", "baicatcha"),
    ("发抖音", "skill-douyin-upload"),
    ("帮我起个抖音标题", "dbs-title-cover-intro"),
    ("抓个抖号的数据看看", "skill-douyin-data"),
    ("蒸馏这个博主风格", "skill-douyin-style-distill"),
    ("我抖音最近数据怎么样", "skill-my-account"),
    ("这条作品评论都说了啥", "skill-douyin-data"),
    ("抖音最近的低粉爆款有哪些", "skill-aidso-douyin"),
    ("这条一稿多发，抖音小红书都要", "skill-cross-platform-publish"),
    ("我的抖音粉丝多少", "skill-my-account"),
    # 通用制作与自检
    ("这段文案润色一下，太像AI了", "text-polisher"),
    ("做个知识卡，5页", "card-xiaohongshu"),
    ("这条能发吗", "skill-quality-gate"),
    ("帮我把这10页分页排一下", "skill-carousel-planner"),
    ("生一张封面图", "ai-image-gen"),
    ("把图裁成3:4", "image-editing"),
    ("写个种草文案", "copywriting"),
    # dbskill 3.1 下线 dbs-xhs-title，标题公式并入 dbs-title-cover-intro
    ("有什么标题公式", "dbs-title-cover-intro"),
    ("给我起几个标题，没点击", "dbs-title-cover-intro"),
    ("把这段内容做成卡片", "card-xiaohongshu"),
    ("检查一下像不像我", "skill-persona-check"),
    ("这条能火吗", "skill-post-scorer"),
    # 小红书仍在白名单里，说了平台才走它
    ("发到小红书", "skill-xhs-publisher"),
    ("帮我写个小红书标题", "dbs-title-cover-intro"),
    ("把这篇文章做成小红书图文故事", "baicatcha"),
])
def test_common_requests_hit_expected_skill(query, expected):
    rows = route(query)
    assert rows, f"{query} 没匹配到任何技能"
    assert rows[0]["name"] == expected, f"{query} 命中了 {rows[0]['name']}"


def test_bare_platform_name_is_not_a_trigger():
    """只说「抖音」不该命中一堆技能——平台名只做修饰，不单独计分。"""
    assert route("抖音") == []


def test_casual_chat_has_no_candidates():
    assert route("今天天气不错") == []


def test_candidate_hint_mentions_skill_and_score():
    hint = candidate_hint("写个种草文案")
    assert "copywriting" in hint
    assert "（" in hint  # 带分数


def test_candidate_hint_for_unmatched_is_explicit():
    hint = candidate_hint("今天天气不错")
    assert "没匹配到" in hint


@pytest.mark.parametrize("query, expected", [
    ("给这个故事配文", "copywriting"),
    ("帮我起个标题", "dbs-title-cover-intro"),
    ("这个故事的封面图重画一张", "ai-image-gen"),
    ("这条故事发布出去", "skill-douyin-upload"),
    ("帮我复盘一下这期为什么扑", "skill-content-postmortem"),
])
def test_subtask_requests_do_not_fall_back_to_the_full_pipeline(query, expected):
    """只要链路里的一环时，baicatcha 不许靠描述沾边挤掉单点技能（用户 2026-10-30 反馈）。"""
    rows = route(query)
    assert rows and rows[0]["name"] == expected
    assert all(r["name"] != "baicatcha" for r in rows), f"{query} 又落到 baicatcha 了"


@pytest.mark.parametrize("query", [
    "帮我做一期完整的图文故事",
    "把这段文案做成图文故事",
    "帮我写一个抖音图文故事，讲我妈不听我把话说完",
])
def test_full_pipeline_still_routes_to_baicatcha(query):
    assert route(query)[0]["name"] == "baicatcha"


# ── 图文工作流：按「这句话在做图文的哪一环」给固定路线 ──────────────────────
# 用户 2026-10-31：主做图文，但「每一页」「压到 12 页」「这组图重新出一版」这些
# 说法在触发词表里一条都没有，按字面挑出来的候选经常是 paper-explainer 这类噪音。
@pytest.mark.parametrize("query, stage, expected_skill", [
    ("帮我做一篇关于原生家庭的图文", "整条", "baicatcha"),
    ("把这篇爆款改成抖音图文", "整条", "baicatcha"),
    ("这个话题做成图文，15页", "整条", "baicatcha"),
    ("把这段文案做成图文故事", "整条", "baicatcha"),
    ("蒸馏这个抖音博主的图文风格", "风格蒸馏", "skill-douyin-style-distill"),
    ("帮我规划下这条图文的每一页", "分页", "skill-carousel-planner"),
    ("图文页数太多了，压到12页", "分页", "skill-carousel-planner"),
    ("给我这条图文写个开头钩子", "钩子", "skill-hook-generator"),
    ("这组图重新出一版", "图片", "ai-image-gen"),
    ("我想做图文，从选题开始", "选题", "skill-aidso-douyin"),
    ("这条图文能发吗", "合规", "dbs-content-risk-check"),
])
def test_tuwen_workflow_points_at_the_right_stage(query, stage, expected_skill):
    flow = tuwen_workflow(query)
    assert flow and flow["stage"] == stage, f"{query} 判成了 {flow}"
    hint = candidate_hint(query)
    assert expected_skill in hint


def test_tuwen_workflow_ignores_non_tuwen():
    """只提「卡片」「文案」的活不该被拽进图文流水线。"""
    assert tuwen_workflow("做个知识卡，5页") is None
    assert tuwen_workflow("写个种草文案") is None


def test_tuwen_hint_does_not_offer_noise_skill():
    """带「图文」两个字不等于论文解读，噪音候选不该出现在提示里。"""
    hint = candidate_hint("帮我做一篇关于原生家庭的图文")
    assert "paper-explainer" not in hint
    assert "skill-carousel-planner" in hint and "baicatcha" in hint


def test_story_route_keeps_marketing_out():
    hint = candidate_hint("请把这段文案做成图文故事")
    assert "baicatcha" in hint and "自由讲述" in hint
    assert "skill-carousel-planner" not in hint and "copywriting" not in hint
