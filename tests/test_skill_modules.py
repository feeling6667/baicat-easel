"""技能模块开关：分类要覆盖全库，开关要真的写进 OpenClaw 配置并影响路由。"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from easel import skill_modules, skill_router  # noqa: E402

BUILTIN = ROOT / "skills" / "builtin"


def all_skills() -> list[str]:
    return sorted(p.name for p in BUILTIN.iterdir() if (p / "SKILL.md").is_file())


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    """把状态目录指到临时目录：不碰本机真实的开关键和 openclaw.json。"""
    monkeypatch.setenv("EASEL_OPENCLAW_STATE_DIR", str(tmp_path))
    skill_modules.reset_cache()
    skill_router.reset_cache()
    yield tmp_path
    skill_modules.reset_cache()
    skill_router.reset_cache()


def write_config(root: Path, payload: dict) -> Path:
    path = root / "openclaw.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_definitions_cover_every_builtin_skill():
    data = skill_modules.definitions()
    ids = [m["id"] for m in data["modules"]]
    assert len(ids) == len(set(ids)), "模块 id 重复"
    for m in data["modules"]:                 # 技能可以跨模块（复用），但同一个模块里不能重名
        assert len(m["skills"]) == len(set(m["skills"])), f"{m['id']} 里有重复技能"
    listed = {n for m in data["modules"] for n in m["skills"]}
    assert listed <= set(all_skills()), "模块里出现了不存在的技能"
    unknown = set(all_skills()) - listed
    assert not unknown, f"这些技能没登记模块：{sorted(unknown)}"


def test_every_platform_has_at_least_one_module():
    modules = skill_modules.modules()
    platforms = {m["platform"] for m in modules if m["platform"]}
    assert {"抖音", "小红书", "视频号", "B站", "快手", "公众号", "知乎", "微博"} <= platforms
    assert any(not m["platform"] for m in modules), "缺少通用模块"


def test_defaults_enable_everything(sandbox):
    snap = skill_modules.summary()
    assert snap["enabledModules"] == snap["totalModules"]
    assert snap["enabledSkills"] == snap["totalSkills"]
    assert not (sandbox / "skill_modules.json").exists()


def test_toggle_makes_skill_invisible_and_back(sandbox):
    baicatcha = "baicatcha"
    owned = skill_modules.modules_of(baicatcha)
    assert owned, "baicatcha 应该有归属模块"

    keep = [m["id"] for m in skill_modules.modules() if m["id"] not in owned]
    skill_modules.set_enabled(keep)
    assert not skill_modules.skill_enabled(baicatcha)
    assert baicatcha in skill_modules.disabled_skills()

    skill_modules.set_enabled([m["id"] for m in skill_modules.modules()])
    assert skill_modules.skill_enabled(baicatcha)


def test_unregistered_skill_defaults_to_enabled(sandbox):
    assert skill_modules.skill_enabled("a-skill-that-does-not-exist") is True


def test_unknown_module_id_is_rejected(sandbox):
    with pytest.raises(ValueError):
        skill_modules.set_enabled(["douyin.tuwen", "no.such.module"])


def test_apply_openclaw_writes_only_enabled_false(sandbox):
    path = write_config(sandbox, {
        "skills": {"limits": {"maxSkillsInPrompt": 200},
                   "entries": {"copywriting": {"apiKey": "sk-keep-me"}}},
        "agents": {"defaults": {"workspace": str(sandbox / "ws")}},
    })
    owned = skill_modules.modules_of("copywriting")
    keep = [m["id"] for m in skill_modules.modules() if m["id"] not in owned]
    skill_modules.set_enabled(keep)

    result = skill_modules.apply_openclaw()
    assert result["ok"], result
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["skills"]["entries"]["copywriting"]["enabled"] is False
    assert data["skills"]["entries"]["copywriting"]["apiKey"] == "sk-keep-me"
    assert data["skills"]["limits"] == {"maxSkillsInPrompt": 200}
    assert data["agents"]["defaults"]["workspace"] == str(sandbox / "ws")

    # 重新打开：只删 enabled 键，apiKey 留着；entry 不会整个消失
    skill_modules.set_enabled([m["id"] for m in skill_modules.modules()])
    skill_modules.apply_openclaw()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["skills"]["entries"]["copywriting"] == {"apiKey": "sk-keep-me"}


def test_apply_uses_frontmatter_name(sandbox):
    path = write_config(sandbox, {"skills": {"entries": {}}})
    skill_modules.apply_openclaw(disabled=["skill-xhs-analyzer"])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["skills"]["entries"]["redbook"]["enabled"] is False
    assert "skill-xhs-analyzer" not in data["skills"]["entries"]


def test_re_enable_clears_stale_keys(sandbox):
    """全开之后，配置里残留的 enabled:false（含已从模块里删掉的技能）要被清掉。"""
    path = write_config(sandbox, {"skills": {"entries": {
        "ghost-skill": {"enabled": False},
        "redbook": {"enabled": False, "apiKey": "keep"},
    }}})
    skill_modules.apply_openclaw(disabled=[])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["skills"]["entries"] == {"redbook": {"apiKey": "keep"}}


def test_backups_are_pruned(sandbox):
    path = write_config(sandbox, {"skills": {"entries": {}}})
    for i in range(12):
        (sandbox / f"openclaw.json.bak.skill-modules-202601010000{i:02d}").write_text("{}", encoding="utf-8")
    skill_modules.apply_openclaw(disabled=["skill-xhs-analyzer"])
    assert path.is_file()
    assert len(sorted(sandbox.glob("openclaw.json.bak.skill-modules-*"))) == 10


def test_router_drops_disabled_skills(sandbox):
    query = "帮我写一个抖音图文故事"
    assert skill_router.route(query)[0]["name"] == "baicatcha"

    owned = skill_modules.modules_of("baicatcha")
    skill_modules.set_enabled([m["id"] for m in skill_modules.modules() if m["id"] not in owned])
    skill_router.reset_cache()
    assert all(row["name"] != "baicatcha" for row in skill_router.route(query))

    skill_modules.set_enabled([m["id"] for m in skill_modules.modules()])
    skill_router.reset_cache()
    assert skill_router.route(query)[0]["name"] == "baicatcha"
