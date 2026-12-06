"""技能模块开关：按「平台 × 形态」把技能分组，关掉的组对 agent 不可见。

为什么需要：库里 153 个技能全都会进 OpenClaw 的提示词，而用户多数时候只做一条
垂直线（比如抖音图文）。每轮让模型在 153 个里挑，实际结果就是挑错或者干脆不用。
这里把「关掉的模块」翻译成 OpenClaw 原生的 ``skills.entries.<name>.enabled = false``
（``dist/config-jTouiFnY.mjs`` 的 shouldIncludeSkill 会跳过），于是提示词、slash 命令、
每轮候选三处一起变干净，不用改目录、不用动同步脚本。

定义在 ``skills/skill_modules.json``（随仓库走），用户开关状态在
``<state_dir>/skill_modules.json``（文件不存在 = 全部开启，等于功能没上过线）。

规则：一个技能可以属于多个模块，**只要有一个所属模块开着就启用**；没登记模块的新技能
默认启用 —— 技能可以无限添加，不能因为忘了登记就被关掉。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from easel.openclaw_workspace import config_path, state_dir

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFINITIONS_FILE = PROJECT_ROOT / "skills" / "skill_modules.json"
SKILLS_DIR = PROJECT_ROOT / "skills" / "builtin"

_CACHE: dict = {"at": 0.0, "data": None, "state_at": 0.0, "enabled": None}


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def definitions() -> dict:
    """模块定义（缓存按文件 mtime，改完 json 立即生效）。"""
    try:
        mtime = DEFINITIONS_FILE.stat().st_mtime
    except OSError:
        return {"version": 1, "modules": [], "frontmatter_names": {}, "unmapped": []}
    if _CACHE["data"] is not None and _CACHE["at"] == mtime:
        return _CACHE["data"]
    data = _read_json(DEFINITIONS_FILE) or {}
    if not isinstance(data, dict) or not isinstance(data.get("modules"), list):
        return {"version": 1, "modules": [], "frontmatter_names": {}, "unmapped": []}
    _CACHE["data"], _CACHE["at"] = data, mtime
    return data


def modules() -> list[dict]:
    return [m for m in definitions().get("modules") or [] if isinstance(m, dict) and m.get("id")]


def state_file() -> Path:
    return state_dir() / "skill_modules.json"


def enabled_ids() -> set[str]:
    """当前开启的模块 id。没有状态文件 = 全部开启。"""
    path = state_file()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {m["id"] for m in modules()}
    if _CACHE["enabled"] is not None and _CACHE["state_at"] == mtime:
        return set(_CACHE["enabled"])
    data = _read_json(path)
    ids = data.get("enabled") if isinstance(data, dict) else None
    known = {m["id"] for m in modules()}
    if not isinstance(ids, list):
        enabled = known
    else:
        enabled = {i for i in ids if isinstance(i, str) and i in known}
    _CACHE["enabled"], _CACHE["state_at"] = set(enabled), mtime
    return set(enabled)


def set_enabled(ids: list[str]) -> set[str]:
    """保存开关状态（原子写）。非法 id 直接 ValueError，避免写进去打不开。"""
    known = {m["id"] for m in modules()}
    chosen = {i for i in ids if isinstance(i, str)}
    unknown = sorted(chosen - known)
    if unknown:
        raise ValueError(f"未知模块：{', '.join(unknown)}")
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"enabled": sorted(chosen), "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%S")}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    _CACHE["enabled"], _CACHE["state_at"] = set(chosen), path.stat().st_mtime
    return set(chosen)


def modules_of(skill: str) -> list[str]:
    out = []
    for m in modules():
        if skill in (m.get("skills") or []):
            out.append(m["id"])
    return out


def skill_enabled(skill: str) -> bool:
    """未登记模块的技能默认启用：新加的技能不该被这个开关静默关掉。"""
    owned = modules_of(skill)
    if not owned:
        return True
    on = enabled_ids()
    return any(m in on for m in owned)


def enabled_skills(names=None) -> list[str]:
    names = [p.name for p in SKILLS_DIR.iterdir() if (p / "SKILL.md").is_file()] if names is None else names
    return sorted(n for n in names if skill_enabled(n))


def disabled_skills(names=None) -> list[str]:
    names = [p.name for p in SKILLS_DIR.iterdir() if (p / "SKILL.md").is_file()] if names is None else names
    return sorted(n for n in names if not skill_enabled(n))


def frontmatter_name(skill: str) -> str:
    """写 openclaw.json 用的键：frontmatter 的 name（目录名可能和它不一致）。"""
    override = (definitions().get("frontmatter_names") or {}).get(skill)
    if isinstance(override, str) and override:
        return override
    path = SKILLS_DIR / skill / "SKILL.md"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return skill
    match = re.search(r"^---\s*\n(.*?)\n---", text, re.S)
    name = re.search(r"^name:\s*(.+)$", match.group(1) if match else "", re.M)
    return name.group(1).strip().strip("'\"") if name else skill


def apply_openclaw(disabled=None) -> dict:
    """把禁用状态写进 OpenClaw 配置的 ``skills.entries``。

    只动 ``skills.entries.<name>.enabled``：禁用写 false，启用把 enabled 键删掉
    （保留 apiKey / env / config 等其他字段，entry 空了才删整个 key）。其余配置一律不碰。
    返回 {"ok": bool, "config": path, "changed": n, "error": str}。
    """
    if disabled is None:
        disabled = disabled_skills()
    path = Path(config_path())
    result = {"ok": False, "config": str(path), "changed": 0, "error": ""}
    if not path.is_file():
        result["error"] = "openclaw.json 不存在"
        return result
    data = _read_json(path)
    if not isinstance(data, dict):
        result["error"] = "openclaw.json 不是合法 JSON"
        return result
    skills = data.get("skills")
    if not isinstance(skills, dict):
        skills = data["skills"] = {}
    entries = skills.get("entries")
    if not isinstance(entries, dict):
        entries = skills["entries"] = {}

    changed = 0
    for skill in disabled:
        key = frontmatter_name(skill)
        entry = entries.get(key)
        entry = dict(entry) if isinstance(entry, dict) else {}
        if entry.get("enabled") is not False:
            entry["enabled"] = False
            entries[key] = entry
            changed += 1
    # 重新启用：配置里被标成 false、但现在已经不该关的 key（也包括从模块里删掉的旧技能）
    still_off = {frontmatter_name(skill) for skill in disabled}
    for key in [k for k, v in entries.items()
                if isinstance(v, dict) and v.get("enabled") is False and k not in still_off]:
        entry = dict(entries[key])
        entry.pop("enabled", None)
        if entry:
            entries[key] = entry
        else:
            entries.pop(key, None)
        changed += 1

    if not changed:
        result.update(ok=True)
        return result

    backup = path.with_name(f"{path.name}.bak.skill-modules-{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        backup.write_bytes(path.read_bytes())
    except OSError:
        backup = None
    _prune_backups(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as error:
        result["error"] = f"写入失败：{error}"
        return result
    result.update(ok=True, changed=changed, backup=str(backup) if backup else "")
    return result


def _prune_backups(path: Path, keep: int = 10) -> None:
    """每保存一次就留一个备份，攒久了会占地方，只留最近 keep 个。"""
    try:
        backups = sorted(path.parent.glob(f"{path.name}.bak.skill-modules-*"))
    except OSError:
        return
    for old in backups[:-keep] if len(backups) > keep else []:
        try:
            old.unlink()
        except OSError:
            pass


def reset_cache() -> None:
    _CACHE.update({"at": 0.0, "data": None, "state_at": 0.0, "enabled": None})


def summary(names=None) -> dict:
    """给 UI / doctor 用的一份快照。"""
    names = [p.name for p in SKILLS_DIR.iterdir() if (p / "SKILL.md").is_file()] if names is None else names
    on = enabled_ids()
    rows = []
    for m in modules():
        members = [n for n in (m.get("skills") or []) if n in set(names)]
        rows.append({"id": m["id"], "title": m.get("title") or m["id"],
                     "platform": m.get("platform") or "", "form": m.get("form") or "",
                     "skills": members, "count": len(members), "enabled": m["id"] in on})
    unmapped = [n for n in sorted(names) if not modules_of(n)]
    return {"modules": rows, "unmapped": unmapped,
            "enabledModules": len(on), "totalModules": len(rows),
            "enabledSkills": len([n for n in names if skill_enabled(n)]),
            "totalSkills": len(names)}
