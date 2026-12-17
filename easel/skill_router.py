"""按精选白名单，给用户这一句话挑最像的技能。

为什么要有这个：技能库有 154 个、SKILL.md 合计 1.1MB，让模型「每轮先扫一遍」
在物理上做不到，实际结果就是凭印象挑或者干脆不用。这里把「记住 154 个技能」
换成「看一眼候选」：每轮消息末尾附上最多 3 个候选，模型只需要选。

白名单在 ``skills/router_whitelist.json``，按 core / extended / closing /
background 分档，同分时靠前的档优先。整份逻辑只用标准库，导入要快。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = PROJECT_ROOT / "skills" / "builtin"
WHITELIST_FILE = PROJECT_ROOT / "skills" / "router_whitelist.json"

# 档位权重：核心技能同分时优先命中
_TIER_WEIGHT = {"core": 1.0, "extended": 0.85, "closing": 0.72, "background": 0.62}

_QUOTED = re.compile(r"[「“\"『']([^」”\"』']{2,40})[」”\"』']")
_SPLIT = re.compile(r"[、/／，,；;|｜]")

# 光是平台名不算触发词：几乎每个技能描述里都提一句平台，留着会让每句话都命中一堆
# 「命中抖音 0.28」这种噪音，把真正的候选挤下去。平台名只作为修饰词，不单独计分。
_PLATFORM_WORDS = {"抖音", "小红书", "快手", "B站", "b站", "视频号", "公众号", "知乎", "微博", "头条"}

_CACHE: dict = {"at": 0.0, "items": []}

# 触发词和这句话的字面重合度到这个线才算候选。0.6 太严：中文两个字的触发词
# 只要用户换个说法就掉下去（「分镜脚本」对「故事做成分镜」），候选空一片。
_MIN_SIM = 0.62

# 整句话里「把这段…做成…」全是虚词，不剔掉的话双字覆盖率永远被稀释到 0.2 以下，
# 真正有信息的那两个词（分镜、脚本）就被淹没了。
_STOP_CHARS = set("的了把被这那吗呢吧啊呀哦我你他她它们做要帮给一个在和就都也很不是有没到从跟用让对还什么怎么这样那样点儿着过地得把将以为所与该些某每各")

# 全链路技能会「吃」掉所有单点任务：baicatcha 的描述里写着配文、生图、发布、封面，
# 只要用户说「给这个故事配文」，它靠描述兜底就能上位，模型于是每轮都报 baicatcha。
# 下面这些词说明用户这次只要链路里的一环 —— 这时 baicatcha 只能靠触发词硬命中，
# 靠描述沾边的一律不给。
_SUBTASK_WORDS = {
    "baicatcha": ["配文", "文案", "标题", "封面", "润色", "改写", "压缩", "发布", "上传",
                  "上传抖音", "数据", "播放量", "复盘", "评论", "标签", "话题", "重画", "重做"],
}

# 「图文」「文案」这种词几乎每条描述里都有，按字面原样命中就 1.0 分，会把真正对口的
# 技能挤下去（「论文转图文」就是这么把任何一句带图文的话都算成 paper-explainer 的）。
# 单个泛词命中的权重压到四成，只当弱信号，不当结论。
_GENERIC_UNITS = {"图文", "视频", "内容", "文案", "文章", "笔记", "作品", "图片"}

# ── 图文工作流 ────────────────────────────────────────────────────────────
# 用户的主线是抖音图文，而「每一页」「压到 12 页」「重新出一版」这类说法一条触发词
# 都没登记，光靠字面相似永远挑不准。这里不猜分数，直接按「这句话在图文生产的哪一
# 环」给一条固定路线，模型照着走就行。
_TUWEN_SHAPE = ("图文", "图集", "轮播", "图卡", "九宫格", "这组图", "那组图", "这版图", "上一版图")
_TUWEN_PAGE = re.compile(r"\d+\s*页")

# (环节, 关键词, 该环节该用的技能, 一句说明)。顺序即优先级：合规/发布这类会引起
# 不可逆动作的环节先判，别让「能不能发」被当成普通的配文需求。
_TUWEN_STAGES = [
    ("合规", ("风险", "合规", "违规", "敏感", "审核", "能发吗", "能不能发", "可以发吗"),
     ["dbs-content-risk-check", "skill-quality-gate"], "先查风险词和平台红线，再谈发布"),
    ("发布", ("发布", "上传", "发出去", "发到抖音", "扫码", "定时发"),
     ["skill-douyin-upload"], "只做发布这一环；发布前先过合规，发之前要用户确认"),
    ("风格蒸馏", ("蒸馏博主", "蒸馏这个博主", "风格蒸馏", "博主风格", "这个博主的风格", "博主的图文风格", "抖音博主的图文风格", "对标账号", "拆解这个博主", "学习这个博主"),
     ["skill-douyin-style-distill"], "先从 DouK 本地作品与原图中选样，再输出可执行的风格档案"),
    ("数据", ("数据", "播放量", "粉丝", "点赞", "收藏", "评论"),
     ["skill-douyin-data", "skill-my-account"], "先查真实账号数据，不要凭印象说"),
    ("复盘", ("复盘", "打分", "评分", "能火", "能爆", "没火", "扑了"),
     ["skill-content-postmortem", "skill-post-scorer"], "按数据复盘/打分，不要凭感觉"),
    ("选题", ("选题", "找题", "做什么题", "话题方向", "热点"),
     ["skill-aidso-douyin", "skill-topic-evaluator", "skill-trending-topics"],
     "先找选题再动笔；选题要贴账号定位"),
    ("分页", ("分页", "每页", "每一页", "页数", "结构", "节奏", "压到", "删到", "加到", "规划"),
     ["skill-carousel-planner"], "先定页数、每页一句话和节奏，再交给做图环节"),
    ("钩子", ("钩子", "前三秒", "完播"),
     ["skill-hook-generator"], "只做开头钩子这一环"),
    ("标题", ("标题", "封面", "标题公式", "标题没点击", "点击率"),
     ["dbs-title-cover-intro"], "标题/封面字，抖音标题 ≤30 字；标题公式也走这里"),
    ("配文", ("配文", "文案", "正文", "结尾", "口播", "解说"),
     ["copywriting", "text-polisher"], "只写配文，不要重跑整条图文"),
    ("图片", ("生图", "配图", "出图", "重画", "改图", "尺寸", "水印", "抠图", "换图",
              "重新出一版", "重出一版"),
     ["ai-image-gen", "image-editing"], "只做图这一环，人物/风格要和上一版一致"),
]

# 整条图文的默认路线（用户 2026-10-31 确认的主线）。写死在提示里，不让弱模型自己排。
# 两条分支别混：故事型由 baicatcha 一条龙跑完（它自己会拆页分镜、配文、进队列），
# 再让它先走 carousel-planner 属于重复做功；知识卡/观点卡才需要先排页再排版。
# 顺序与 AGENTS.md「图文生产链」（2026-10-31）保持一致，别让模型收到两套排法。
_TUWEN_STORY_CHAIN = ("baicatcha（核对原文和画像，按素材选用一种、多种、局部技巧或自由讲述；"
                      "先写完整故事和审稿，要求赛马时等采纳后再分镜与配文；按授权生图，核对成图后交草稿）")
_TUWEN_CARD_CHAIN = ("skill-carousel-planner（分页结构）→ card-xiaohongshu 或 xhs-note-creator（卡片排版）"
                     "→ copywriting（配文）→ dbs-title-cover-intro（标题/封面字）"
                     "→ text-polisher（润色去味）→ skill-quality-gate（自检）"
                     "→ skill-douyin-upload（发布，发前要用户确认）")

# 图文这条线上所有可能用到的技能：候选列表只在其中挑，别让无关技能混进来。
_TUWEN_RELATED = {skill for _, _, skills, _ in _TUWEN_STAGES for skill in skills} | {
    "baicatcha", "skill-carousel-planner", "skill-douyin-upload", "skill-quality-gate"}


def _frontmatter(text: str) -> str:
    match = re.search(r"^---\s*\n(.*?)\n---", text, re.S)
    return match.group(1) if match else ""


def _description(frontmatter: str) -> str:
    match = re.search(r"^description:\s*>?-?\s*(.*?)(?=\n\w+:|\Z)", frontmatter, re.S | re.M)
    return " ".join((match.group(1) if match else "").split())


def _triggers(description: str) -> list[str]:
    """从描述里抽出触发词：引号里的短语拆成小段，去掉「等/这类」这种尾巴。"""
    units: list[str] = []
    for quoted in _QUOTED.findall(description):
        for part in _SPLIT.split(quoted):
            part = part.strip(" 　·…等这类。：:")
            if 2 <= len(part) <= 16:
                units.append(part)
    # 描述里没有引号时，用「当用户说…时」之间的那段兜底
    match = re.search(r"当用户(?:说|提到|问)(.{2,60}?)时", description)
    if match and not units:
        for part in _SPLIT.split(match.group(1)):
            part = part.strip(" 　·…等这类。：:「」“”\"'")
            if 2 <= len(part) <= 16:
                units.append(part)
    return list(dict.fromkeys(units))


def _bigrams(text: str) -> set[str]:
    text = re.sub(r"\s+", "", text)
    if len(text) < 2:
        return {text} if text else set()
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _similarity(unit: str, query: str, query_grams: set[str]) -> float:
    """触发词与这句话的相似度：原样出现算 1，否则按字面重合度。"""
    if unit in query:
        return 1.0
    grams = _bigrams(unit)
    if not grams:
        return 0.0
    return 2 * len(grams & query_grams) / (len(grams) + len(query_grams))


def _whitelist() -> dict:
    try:
        data = json.loads(WHITELIST_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def reset_cache() -> None:
    """开关变了要立刻生效：技能目录、模块状态、这里的三份缓存一起清。"""
    _CACHE.update({"at": 0.0, "items": [], "df": {}, "n": 0})
    try:
        from easel.skill_modules import reset_cache as reset_modules
        reset_modules()
    except Exception:  # noqa: BLE001
        pass


def catalog() -> list[dict]:
    """**全部**内置技能 + 从 SKILL.md 抽出来的触发词（缓存 5 分钟）。

    以前这里只扫白名单里的 36 个，库里另外一百多个技能等于对路由不存在 ——
    加了新技能还得记得去白名单登记，忘了就永远调不到。现在白名单只决定**分档权重**
    （core 更靠前），不再决定「能不能被选到」。
    """
    now = time.time()
    if _CACHE["items"] and now - _CACHE["at"] < 300:
        return _CACHE["items"]
    data = _whitelist()
    tier_of: dict[str, str] = {}
    rank_of: dict[str, int] = {}
    for tier in _TIER_WEIGHT:
        for index, name in enumerate(data.get(tier) or []):
            if isinstance(name, str):
                tier_of[name] = tier
                rank_of[name] = index      # 白名单里的先后 = 同分时的顺序
    aliases = data.get("aliases") or {}
    try:
        dirs = sorted(p for p in SKILLS_DIR.iterdir() if (p / "SKILL.md").is_file())
    except OSError:
        dirs = []
    # 本机装不上的技能（缺二进制/系统不对）登记在白名单 skip 里：它本来就不可见，
    # 再让它参与排序只会占掉一个候选位，模型照着名字去读却发现调不动。
    skip = set(data.get("skip") or [])
    if skip:
        dirs = [p for p in dirs if p.name not in skip]
    # 只给「当前启用的技能模块」挑候选：关掉的模块在 OpenClaw 那边也看不到，
    # 这里再把它们排进来只会给出一个调不动的候选。
    try:
        from easel.skill_modules import skill_enabled
        dirs = [p for p in dirs if skill_enabled(p.name)]
    except Exception:  # noqa: BLE001 — 分类文件坏了不能连累路由
        pass
    items: list[dict] = []
    for path in dirs:
        name = path.name
        desc = _description(_frontmatter((path / "SKILL.md").read_text(encoding="utf-8", errors="replace")))
        tier = tier_of.get(name, "other")
        alias = aliases.get(name) or []
        triggers = list(dict.fromkeys(_triggers(desc) + [a for a in alias if isinstance(a, str)]))
        triggers = [t for t in triggers if t not in _PLATFORM_WORDS]
        if not triggers and desc:      # 描述里没有引号短语：拿描述开头兜底，好歹能被弱匹配到
            triggers = [desc[:24]]
        items.append({"name": name, "tier": tier, "rank": rank_of.get(name, 999),
                      "weight": _TIER_WEIGHT.get(tier, 0.7),
                      "triggers": triggers, "desc": desc,
                      # 描述全文的双字，用于触发词没命中时的兜底匹配
                      "grams": _bigrams(desc)})
    df: dict[str, int] = {}
    for item in items:                      # 文档频率：「这个/故事」这种满大街都有的双字要压掉
        for g in item["grams"]:
            df[g] = df.get(g, 0) + 1
    _CACHE.update({"at": now, "items": items, "df": df, "n": len(items)})
    return items


def _coverage(query_grams: set[str], item_grams: set[str]) -> float:
    """这句话有几个实词真的出现在技能描述里。

    不按整句长度平分：一句话十来个双字，技能描述命中两三个就已经很说明问题
    （「分镜」「脚本」同时出现），按全长除会永远掉到 0.2 以下、永远不达标。
    """
    matched = len(query_grams & item_grams)
    if matched < 2:          # 只撞上一个双字太容易，不当信号
        return 0.0
    return min(1.0, matched / min(len(query_grams), 3))


def route(text: str, limit: int = 5) -> list[dict]:
    """返回最像的技能（含分数与命中的触发词），分数已按档位加权。"""
    query = " ".join((text or "").split())
    if not query or query in _PLATFORM_WORDS:   # 只说了个平台名，等于什么也没说
        return []
    grams = _bigrams(query)
    items = catalog()
    df = _CACHE.get("df") or {}
    total = _CACHE.get("n") or len(items) or 1
    # 先剔虚词，再剔「故事/视频」这种满大街都有的双字，只留下真正能代表这句话的词
    rare = {g for g in grams
            if not (set(g) & _STOP_CHARS) and df.get(g, 0) <= max(2, int(total * 0.15))}
    match_grams = rare or grams        # 比触发词时也别被虚词稀释分母
    scored: list[dict] = []
    for item in items:
        best, hits = 0.0, []
        for unit in item["triggers"]:
            sim = _similarity(unit, query, match_grams)
            if sim < _MIN_SIM:
                continue
            # 泛词（图文/文案/内容…）命中也只算弱信号，见 _GENERIC_UNITS
            damp = 0.4 if unit in _GENERIC_UNITS else 1.0
            weight = sim * min(len(unit), 8) * damp
            if weight > best:
                best, hits = weight, [unit]
            elif weight == best and unit not in hits:
                hits.append(unit)
        score = (best + 0.6 * (len(hits) - 1)) / 6 if best > 0 else 0.0
        exact = score > 0
        # 触发词没命中：看这句话的实词有多少落在这条技能描述里
        if not exact and len(rare) >= 2:
            subtask = any(w in query for w in _SUBTASK_WORDS.get(item["name"], ()))
            cover = _coverage(rare, item["grams"])
            if cover >= 0.5 and not subtask:
                score = 0.5 * cover          # 描述兜底刻意压低：它是补位，不该盖过触发词
                hits = ["描述相近"]
        if score <= 0:
            continue
        scored.append({"name": item["name"], "tier": item["tier"], "exact": exact,
                       "rank": item["rank"],
                       "score": round(min(1.0, score * item["weight"]), 2),
                       "hits": hits[:3]})
    # 触发词命中永远排在「描述碰巧沾边」前面；再同分就按白名单里的先后
    scored.sort(key=lambda row: (row["exact"], row["score"],
                                 _TIER_WEIGHT.get(row["tier"], 0), -row["rank"]), reverse=True)
    return scored[:limit]


def _looks_like_tuwen(text: str) -> bool:
    return any(word in text for word in _TUWEN_SHAPE)


def tuwen_workflow(text: str) -> dict | None:
    """这句话在图文生产的哪一环？返回 {"stage", "skills", "note"}；不是图文就 None。

    只认「图文形状」的话；单说「视频」「文案」不算，免得把别的活硬拽进这条线。
    """
    if not _looks_like_tuwen(text):
        return None
    # 「把这段文案做成图文故事」里虽然有「文案」，但整句要的是**成品**，
    # 不能被当成"只写配文"那一环。整条意图优先判。
    if any(word in text for word in ("做成图文", "改成图文", "图文故事", "整条图文",
                                     "整篇图文", "做一篇", "做一条", "出一篇", "出一条")):
        story = any(word in text for word in ("图文故事", "手绘故事", "绘本", "baicatcha"))
        return {"stage": "整条", "skills": [], "note": "", "story": story}
    if _TUWEN_PAGE.search(text):          # 「15 页」「8页」按分页环节算
        for stage, words, skills, note in _TUWEN_STAGES:
            if stage == "分页":
                return {"stage": stage, "skills": skills, "note": note}
    for stage, words, skills, note in _TUWEN_STAGES:
        if any(word in text for word in words):
            return {"stage": stage, "skills": skills, "note": note}
    return {"stage": "整条", "skills": [], "note": ""}


def _workflow_hint(flow: dict) -> str:
    if flow["stage"] == "整条":
        if flow.get("story"):
            return "〔图文故事工作流〕" + _TUWEN_STORY_CHAIN
        return ("〔图文工作流·内部提示，勿复述〕这是**整条图文**的活，先按形态二选一：\n"
                f"- 故事/爆款复刻/手绘绘本 → {_TUWEN_STORY_CHAIN}\n"
                f"- 知识卡/观点卡/清单 → {_TUWEN_CARD_CHAIN}\n"
                "默认平台抖音，用户点名小红书才换平台；每一环都先读对应 SKILL.md 再动手，"
                "出图后要自检页数/字号/人物一致。"
                "按顺序自己往下做、每步用 manifest.py advance 登记，别每步停下来问用户"
                "「要不要继续」；只在付费生图、发布、覆盖已有产物前停下确认。")
    names = "、".join(flow["skills"])
    return (f"〔图文工作流·内部提示，勿复述〕这句只做图文生产里的「{flow['stage']}」这一环："
            f"用 {names}。{flow['note']}；不要因为图省事把整条图文重跑一遍。")


def candidate_hint(text: str, limit: int = 5) -> str:
    """每轮附在消息末尾的候选提示。

    措辞上不再给「这轮不用技能」的口子：以前没匹配到就写「按通用能力做」，
    模型照着这句话直接开写，技能库等于不存在。现在没候选也要它先去翻目录。
    图文相关的句子先给一条**固定工作流**（环节 → 技能），字面候选只作补充：
    弱模型在几条分数相近的候选里选不准，给它一条唯一的路线才稳。
    """
    flow = None
    try:
        flow = tuwen_workflow(text)
    except Exception:  # noqa: BLE001 — 工作流坏了不能拖垮候选
        flow = None
    rows = route(text, limit)
    parts: list[str] = []
    if flow:
        parts.append(_workflow_hint(flow))
        # 工作流给了唯一路线时，只保留这条线上的字面候选；paper-explainer 那种
        # 靠「图文」两个字沾边的噪音直接不列，免得模型又被 0.23 分的候选带跑。
        allowed = {"baicatcha"} if flow.get("story") else _TUWEN_RELATED
        rows = [row for row in rows if row["name"] in allowed]
    if not rows:
        if flow:      # 已经有固定路线，不必再让它自己去翻目录
            return "\n".join(parts)
        return ("〔技能候选·内部提示，勿复述〕这轮没匹配到明显相关的技能。"
                "只看**当前启用的模块**：先用 `openclaw --profile easel skills list` 确认有没有对口的，"
                "有就读它的 SKILL.md 照着做；如果你确定需要的技能被模块开关关掉了，"
                "直接告诉用户去「技能库 → 模块开关」打开对应模块，不要自己绕开、也别凭印象硬写。")
    lines = list(parts)
    lines.append("〔技能候选·内部提示，勿复述〕按这句话挑出的候选，越靠前越像：")
    for index, row in enumerate(rows, 1):
        why = "、".join(row["hits"]) or "描述相近"
        lines.append(f"{index}. {row['name']}（{row['score']}）— 命中「{why}」")
    if flow:
        lines.append("以上面的图文工作流为准；下面这些字面候选只在这一环缺料时补充，"
                     "别拿来顶替工作流里的技能。")
    elif rows[0]["score"] < 0.18:
        lines.append("匹配度都不高：先读第 1 个的 SKILL.md 看对不对口，不对再翻 skills/builtin/ 找，"
                     "不许不查就直接凭印象写。")
    else:
        lines.append("先读最像那个的 SKILL.md 按它做；都不对就在**已启用的技能**里另找，"
                     "别硬套也别跳过；确实被模块开关挡住了就告诉用户开哪个模块。")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import sys

    try:                      # Windows 控制台默认 GBK，中文会乱码
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("用法：skill_router.py \"用户原话\" [--json]")
        return 2
    as_json = "--json" in args
    text = " ".join(a for a in args if a != "--json")
    rows = route(text)
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(candidate_hint(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
