"""潜台词闸门：旁白不许把用户原句原样搬进去。

规矩来自 `Easel/profiles/图文故事/preferences.md`「写潜台词，不复写字面」：
- 旁白出现原句关键词 → 判废重写
- 同义词换皮（难过→不好受）不算展开，也算废（这条机器查不出来，只能查原样搬运）
- 台词进 dialogues 气泡，所以对白里出现原话是合法的，不该被拦

这里锁的是「原样搬运」那一半：覆盖率超阈值、或连续雷同过长就判废。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PROJECT_ROOT / "skills" / "builtin" / "baicatcha" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import copy_gate as cg  # noqa: E402
import viral_pipeline as vp  # noqa: E402

SRC = "我妈从来不听我说完"


def _one(src: str, narr: str) -> dict:
    return cg.check(src, [{"page": 1, "narration": narr}])


# ── 判废 ────────────────────────────────────────────────────
def test_verbatim_sentence_is_rejected():
    """整句搬过去，不管覆盖率怎么算都该拦。"""
    r = _one("我在公司被领导当众骂了一顿，下班回家一个人坐在楼道里抽烟",
             "我在公司被领导当众骂了一顿")
    assert r["passed"] is False
    assert "连续" in r["violations"][0]["violations"][0]


def test_synonym_shell_is_rejected():
    """「她总是不听我把话说完」是「我妈从来不听我说完」的换皮，判废。"""
    r = _one(SRC, "她总是不听我把话说完")
    assert r["passed"] is False
    assert r["violations"][0]["covered"] >= 3


# ── 通过 ────────────────────────────────────────────────────
@pytest.mark.parametrize("narr", [
    "剩下半句，我自己咽了",          # preferences.md 里的正例
    "她把电视音量调大了一格",        # 具体动作
    "我话说到一半，她按了遥控器",    # 换个物件承载同一个情绪
])
def test_subtext_narration_passes(narr):
    assert _one(SRC, narr)["passed"] is True


def test_short_coincidence_passes():
    """「我妈」「饺子」这种 1–2 字的巧合重合不算复读，否则每条生活细节都被判死。"""
    assert _one(SRC, "我妈把电视音量调大了一格")["passed"] is True
    r = cg.check_text("我妈把音量调大", cg.normalize(SRC))
    assert r["runs"] and max(x["length"] for x in r["runs"]) <= 2


def test_long_narration_tolerates_one_noun():
    """长旁白里带上一个原句里的名词，占比低，不该判废。"""
    r = _one("我爸那年冬天在站台等了我两个小时，雪落在他肩膀上没化",
             "站台上他掏出烟，又塞了回去")
    assert r["passed"] is True


def test_long_verbatim_run_is_rejected_whatever_the_ratio():
    """短旁白整段照抄，占比再低也拦不住；靠连续长度硬拦。"""
    src = "我爸那年冬天在站台等了我两个小时，雪落在他肩膀上没化，我下车的时候他正低头看表"
    r = _one(src, "雪落在他肩膀上没化，他醒了一下又睡过去，手还搭在椅背上")
    assert r["passed"] is False
    assert "连续" in r["violations"][0]["violations"][0]


@pytest.mark.parametrize("src,narr", [
    ("两棵树想要拥抱，枝丫却扎得彼此流血", "两棵树想要抱在一起，谁都不肯先收刺"),
    ("那晚我约了朋友吃饭，席间把小区东门进门哪栋哪层都说了", "几杯酒下肚，白天没说的话全倒了出来"),
])
def test_story_details_are_not_treated_as_reading_aloud(src, narr):
    """5–7 字的连续重合多是地名、物件、故事细节，故事本来就要用，不判。"""
    assert _one(src, narr)["passed"] is True


# ── 边界 ────────────────────────────────────────────────────
def test_short_source_is_skipped():
    r = _one("我妈", "我妈")
    assert r["passed"] is True
    assert "跳过" in r["skipped"]


def test_dialogue_is_not_gated():
    """原话放在 dialogue 气泡里是规矩内的事，只有旁白受管。"""
    pages = [{"page": 1, "narration": "剩下半句，我自己咽了",
              "dialogues": [{"speaker": "妈妈", "text": SRC}]}]
    assert cg.check(SRC, pages)["passed"] is True


def test_fields_can_include_title():
    pages = [{"page": 1, "title": "她从来不听我说完", "narration": "电视音量调大了一格"}]
    assert cg.check(SRC, pages, fields=("narration",))["passed"] is True
    hit = cg.check(SRC, pages, fields=("narration", "title"))
    assert hit["passed"] is False
    assert hit["violations"][0]["field"] == "title"


def test_punctuation_and_spaces_do_not_hide_a_copy():
    """标点拆开、空格塞进去也照样能对上。"""
    r = _one(SRC, "她 从来，不听 我把话 说完")
    assert r["passed"] is False


# ── 命令行 ──────────────────────────────────────────────────
def _write(tmp_path: Path, pages: list) -> Path:
    p = tmp_path / "pages.json"
    p.write_text(json.dumps({"pages": pages}, ensure_ascii=False), encoding="utf-8")
    return p


def test_cli_exit_code_is_2_on_repeat(tmp_path):
    sb = _write(tmp_path, [{"page": 1, "narration": "她总是不听我把话说完"}])
    assert cg.main(["--source", SRC, "--storyboard", str(sb)]) == 2


def test_cli_exit_code_is_0_on_subtext(tmp_path):
    sb = _write(tmp_path, [{"page": 1, "narration": "剩下半句，我自己咽了"}])
    assert cg.main(["--source", SRC, "--storyboard", str(sb)]) == 0


def test_cli_reads_source_file(tmp_path):
    sb = _write(tmp_path, [{"page": 1, "narration": "她总是不听我把话说完"}])
    src = tmp_path / "source.txt"
    src.write_text(SRC, encoding="utf-8")
    assert cg.main(["--source", str(src), "--storyboard", str(sb)]) == 2


# ── 接进流水线 ──────────────────────────────────────────────
def _storyboard(narration: str) -> dict:
    return {
        "topic": "潜台词",
        "structure_tag": "V3",
        "analysis": {"hook": "h", "conflict": "c", "density": "d", "golden": "g", "cta": "x"},
        "rewrite": {"hook": "h", "buildup": "b", "expand": "e", "golden": "g", "cta": "x"},
        "pages": [
            {"kind": "cover", "title": "饭桌", "visual_zh": "饭桌", "narration": narration},
            {"kind": "cta", "title": "收尾", "visual_zh": "窗边", "narration": "剩下半句，我自己咽了"},
        ],
    }


def _run_storyboard(tmp_path: Path, narration: str, allow_repeat: bool = False) -> int:
    out = tmp_path / "proj"
    (out / "work").mkdir(parents=True)
    (out / "source.txt").write_text(SRC, encoding="utf-8")
    sb = out / "work" / "storyboard.json"
    sb.write_text(json.dumps(_storyboard(narration), ensure_ascii=False), encoding="utf-8")
    return vp.cmd_storyboard(SimpleNamespace(dir=str(out), json=str(sb), allow_repeat=allow_repeat))


def test_storyboard_stops_before_generating_images(tmp_path):
    """旁白复读 → storyboard 阶段就退出码 2，别等 12 张图出来才发现。"""
    with pytest.raises(SystemExit) as e:
        _run_storyboard(tmp_path, "她总是不听我把话说完")
    assert e.value.code == 2


def test_storyboard_allow_repeat_only_warns(tmp_path):
    assert _run_storyboard(tmp_path, "她总是不听我把话说完", allow_repeat=True) == 0
    mf = json.loads((tmp_path / "proj" / "manifest.json").read_text(encoding="utf-8"))
    assert mf["copy_gate"]["passed"] is False


def test_storyboard_records_a_pass(tmp_path):
    assert _run_storyboard(tmp_path, "她把电视音量调大了一格") == 0
    mf = json.loads((tmp_path / "proj" / "manifest.json").read_text(encoding="utf-8"))
    assert mf["copy_gate"]["passed"] is True


def test_gate_subcommand_rechecks_pages_json(tmp_path):
    """已经出过分镜的产物，可以用 gate 单查，不用重跑 storyboard。"""
    out = tmp_path / "proj"
    out.mkdir()
    (out / "source.txt").write_text(SRC, encoding="utf-8")
    (out / "pages.json").write_text(
        json.dumps({"pages": [{"page": 1, "narration": "她总是不听我把话说完"}]},
                   ensure_ascii=False), encoding="utf-8")
    assert vp.cmd_gate(SimpleNamespace(dir=str(out), pages=None, source=None,
                                       allow_repeat=False)) == 2
    assert vp.cmd_gate(SimpleNamespace(dir=str(out), pages=None, source=None,
                                       allow_repeat=True)) == 0
