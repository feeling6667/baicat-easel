"""One workspace identity shared by all native harness adapters."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .base import HarnessError, RunRequest


def _workspace_candidates() -> list[Path]:
    """agent 工作区目录的候选顺序，全部是廉价读取，不启动子进程。

    顺序：显式环境变量 → openclaw.json 里 per-agent 配置 → defaults → 新布局默认值。
    与 ``easel.openclaw_workspace.workspace_dir()`` 同源，但刻意跳过它那一步
    ``openclaw status --json``：那是安装/同步路径上的动作，放在每轮对话的热路径里
    会白等一两秒。这里读不到就退回仓库模板，行为与改动前完全一致。
    """
    from easel.openclaw_workspace import config_path, state_dir

    candidates: list[Path] = []
    override = os.environ.get("EASEL_OPENCLAW_WORKSPACE")
    if override:
        # 显式指定就是最终答案：那个目录里没有 AGENTS.md 就退回仓库模板，
        # 不再去猜别的目录 —— 否则"我明明指了 A，却读到了 B"最难排查。
        return [Path(os.path.expanduser(override))]

    try:
        config = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    agents = config.get("agents") if isinstance(config, dict) else None
    agents = agents if isinstance(agents, dict) else {}

    scoped: list[dict] = []
    entries = agents.get("entries")
    if isinstance(entries, dict) and isinstance(entries.get("main"), dict):
        scoped.append(entries["main"])
    listed = agents.get("list")
    if isinstance(listed, list):
        scoped.extend(item for item in listed
                      if isinstance(item, dict) and item.get("id") == "main")
    defaults = agents.get("defaults")
    if isinstance(defaults, dict):
        scoped.append(defaults)

    for entry in scoped:
        value = entry.get("workspace")
        if isinstance(value, str) and value.strip():
            candidates.append(Path(os.path.expanduser(value)))
    candidates.append(state_dir() / "workspace")
    return candidates


def _installed_project_root() -> Path:
    """本仓库自身所在的目录。web/app.py 的 PROJECT_ROOT 由同一个 base 推出。"""
    return Path(__file__).resolve().parents[2]


def _should_consult_agent_workspace(root: Path) -> bool:
    """是否允许读本机的 agent 工作区副本。

    只有两种情况算数：
      1. 显式设了 ``EASEL_OPENCLAW_WORKSPACE`` —— 用户明说要哪个目录；
      2. ``root`` 就是本仓库自身 —— 即真正跑起来的那个项目。
    其它情况（例如测试传入的临时目录、或别人把 easel 当库调用）一律以 ``root``
    自己的 ``agents/workspace`` 为准，不去摸本机的工作区，避免把用户规则泄漏进
    无关的上下文。
    """
    if os.environ.get("EASEL_OPENCLAW_WORKSPACE"):
        return True
    try:
        return root.resolve() == _installed_project_root()
    except OSError:
        return False


def workspace_document_overrides() -> Path | None:
    """带 AGENTS.md 的 agent 工作区目录；没有就返回 None（退回仓库模板）。"""
    for candidate in _workspace_candidates():
        try:
            if (candidate / "AGENTS.md").is_file():
                return candidate
        except OSError:
            continue
    return None


def workspace_documents(root: Path) -> list[Path]:
    """按「工作区同名副本优先、仓库模板兜底」解析要注入的文档。

    【本机补丁 2026-10-27】为什么需要这一步：ACP / Codex / OpenCode 三个原生引擎
    原先只读 ``<项目根>/agents/workspace/*.md``，而 setup.ps1 的同步方向是
    「仓库模板 → agent 工作区副本」单向拷贝。于是用户在 agent 工作区副本里改的规则
    （例如「技能优先」首要规则）**永远回流不到引擎**——改了等于没改，而且不报错，
    表现就是"规则时灵时不灵"。

    现在按文件名做同名覆盖：模板里有几个文件，就只在这几个名字上取工作区副本，
    **绝不 glob 整个工作区**——工作区根目录还有 CONTEXT.md / DREAMS.md /
    IDENTITY.md / USER.md / MEMORY.md 等私有文档，不能进提示词。
    """
    source = root / "agents" / "workspace"
    if not source.is_dir():
        source = Path(__file__).resolve().parents[2] / "agents" / "workspace"
    documents = sorted(source.glob("*.md"),
                       key=lambda document: (document.name != "SOUL.md",
                                             document.name != "AGENTS.md", document.name))
    if not documents or not (source / "AGENTS.md").is_file():
        raise HarnessError("缺少 agents/workspace/AGENTS.md，请检查 Easel 安装")

    if not _should_consult_agent_workspace(root):
        return documents
    overrides = workspace_document_overrides()
    if overrides is None:
        return documents
    resolved: list[Path] = []
    for document in documents:
        candidate = overrides / document.name
        resolved.append(candidate if candidate.is_file() else document)
    return resolved


def skills_guidance(root: Path) -> str:
    """告诉引擎「技能库在哪、这次能用的有哪些」。

    模块开关把一部分模块关掉时，直接把启用清单写进提示词 —— ACP / Codex 这类引擎
    是按文件自己去找技能的，没有 OpenClaw 那种原生过滤器，不写清楚它就会去翻整个
    skills/builtin（这正是「技能太多挑不准」的来源）。全开时保持原来的一句话，
    不把 153 个名字塞进每轮提示词。
    """
    builtin = root / "skills" / "builtin"
    shared = root / "skills" / "shared" / "scripts"
    head = f"技能库：{builtin}；共享脚本：{shared}。"
    tail = "每个 SKILL.md 是流程规范，不要求使用原生 /skill 命令；先读取对应技能再执行。"
    try:
        from easel import skill_modules

        snap = skill_modules.summary()
    except Exception:                                   # 定义文件缺失也不该拦住对话
        return head + tail
    rows = snap.get("modules") or []
    if not rows or snap["enabledModules"] >= snap["totalModules"]:
        return head + tail

    on = [m for m in rows if m["enabled"]]
    off = [m["title"] for m in rows if not m["enabled"]]
    names = sorted({n for m in on for n in m["skills"]} | set(snap.get("unmapped") or []))
    return (
        head
        + f"当前启用的模块（{len(on)}/{len(rows)}）：{'、'.join(m['title'] for m in on)}。"
        + f"只有这些技能可用：{'、'.join(names)}。"
        + f"其余模块已关闭（{'、'.join(off)}）：不要打开、也不要调用它们的 SKILL.md；"
        + "用户需要时，请他到「技能库 → 模块开关」打开对应模块。"
        + tail
    )


def harness_instructions(request: RunRequest) -> str:
    root = request.cwd.resolve()
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    runtime = request.env.get("EASEL_AGENT_RUNTIME", "当前所选引擎")
    documents = "\n\n".join(
        f"## 共享工作区：{document.name}\n\n{document.read_text(encoding='utf-8')}"
        for document in workspace_documents(root))
    return (
        documents + "\n\n## 运行时项目根与执行引擎\n\n"
        f"当前执行引擎：{runtime}；权限范围：{request.sandbox}。"
        "引擎与模型供应商分开选择；只使用当前引擎真实提供的工具，不冒充其它引擎。"
        f"项目根绝对路径：{root}；先切换到该目录再运行项目脚本。"
        + skills_guidance(root)
        + f"Python 优先使用 {python}；产物保存到 {root / 'outputs'}。"
        f"账号画像位于 {root / 'profiles'}；直接使用该实际路径，"
        "easel-profiles/ 仅在另有工作区链接时可用，不是项目根中的必需目录。"
        "遵循用户选择的画像和每轮技能提醒。配置检查只使用项目 .env 的脱敏结果，不回显凭证。"
        "公开发布、修改账号状态和其它不可逆操作必须先取得明确同意。"
        "不要泄露凭证、私有配置或内部地址。额外工具权限必须由用户确认，不得绕过权限限制。"
    )
