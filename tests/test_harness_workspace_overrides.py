"""agent 工作区副本必须覆盖仓库模板，且私有文档绝不能进提示词。

背景（2026-10-27）：ACP / Codex / OpenCode 原先只读 ``<项目根>/agents/workspace/*.md``，
而 setup.ps1 的同步方向是「仓库模板 → agent 工作区副本」单向拷贝。用户在 agent 工作区
里改的规则永远回流不到引擎，改了等于没改且不报错。这里把修复后的不变式钉住。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from easel.harnesses.base import RunRequest
from easel.harnesses.workspace import (
    _installed_project_root,
    harness_instructions,
    workspace_document_overrides,
    workspace_documents,
)

# 工作区根目录里真实存在的私有文档，任何一份都不允许被注入
PRIVATE_DOCUMENTS = ("CONTEXT.md", "DREAMS.md", "IDENTITY.md", "USER.md", "MEMORY.md")


def fake_agent_workspace(tmp_path: Path, agents_body: str) -> Path:
    """造一个像真的 agent 工作区：两份共享文档 + 若干私有文档。"""
    workspace = tmp_path / "agent-workspace"
    workspace.mkdir()
    (workspace / "AGENTS.md").write_text(agents_body, encoding="utf-8")
    (workspace / "SOUL.md").write_text("工作区版人格", encoding="utf-8")
    for name in PRIVATE_DOCUMENTS:
        (workspace / name).write_text(f"私有内容 {name}", encoding="utf-8")
    return workspace


def test_agent_workspace_copy_wins_over_packaged_template(tmp_path, monkeypatch):
    workspace = fake_agent_workspace(tmp_path, "工作区版规则：技能优先")
    monkeypatch.setenv("EASEL_OPENCLAW_WORKSPACE", str(workspace))

    documents = workspace_documents(_installed_project_root())

    by_name = {document.name: document for document in documents}
    assert by_name["AGENTS.md"].resolve() == (workspace / "AGENTS.md").resolve()
    assert by_name["SOUL.md"].resolve() == (workspace / "SOUL.md").resolve()
    assert "工作区版规则：技能优先" in by_name["AGENTS.md"].read_text(encoding="utf-8")


def test_private_documents_are_never_injected(tmp_path, monkeypatch):
    workspace = fake_agent_workspace(tmp_path, "工作区版规则")
    monkeypatch.setenv("EASEL_OPENCLAW_WORKSPACE", str(workspace))

    documents = workspace_documents(_installed_project_root())

    injected = {document.name for document in documents}
    assert not injected & set(PRIVATE_DOCUMENTS), f"私有文档泄漏: {injected & set(PRIVATE_DOCUMENTS)}"
    # 只允许模板里本来就有的文件名，数量与模板一致
    template = _installed_project_root() / "agents" / "workspace"
    assert injected == {path.name for path in template.glob("*.md")}


def test_override_reaches_the_rendered_instructions(tmp_path, monkeypatch):
    workspace = fake_agent_workspace(tmp_path, "工作区版规则：先查技能库再看任务")
    monkeypatch.setenv("EASEL_OPENCLAW_WORKSPACE", str(workspace))

    request = RunRequest("hello", _installed_project_root(), {"EASEL_AGENT_RUNTIME": "acp"})
    instructions = harness_instructions(request)

    assert "工作区版规则：先查技能库再看任务" in instructions
    assert "工作区版人格" in instructions
    for name in PRIVATE_DOCUMENTS:
        assert f"私有内容 {name}" not in instructions


def test_foreign_root_does_not_borrow_this_machine_workspace(tmp_path, monkeypatch):
    """调用方传入别的 root 时，以那个 root 自己的 agents/workspace 为准。"""
    monkeypatch.delenv("EASEL_OPENCLAW_WORKSPACE", raising=False)
    fake_agent_workspace(tmp_path, "工作区版规则：不应出现在这里")

    foreign = tmp_path / "foreign-project"
    source = foreign / "agents" / "workspace"
    source.mkdir(parents=True)
    (source / "AGENTS.md").write_text("外部项目规则", encoding="utf-8")
    (source / "SOUL.md").write_text("外部项目人格", encoding="utf-8")

    documents = workspace_documents(foreign)

    assert {document.parent for document in documents} == {source}
    assert "外部项目规则" in (source / "AGENTS.md").read_text(encoding="utf-8")


def test_missing_agent_workspace_falls_back_to_template(tmp_path, monkeypatch):
    empty = tmp_path / "no-such-workspace"
    monkeypatch.setenv("EASEL_OPENCLAW_WORKSPACE", str(empty))

    assert workspace_document_overrides() is None
    documents = workspace_documents(_installed_project_root())
    template = _installed_project_root() / "agents" / "workspace"
    assert {document.parent for document in documents} == {template}
