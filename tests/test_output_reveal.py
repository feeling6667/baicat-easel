"""内容库「打开所在文件夹」：只在 outputs/ 内定位，绝不执行 shell 拼接，失败要给出原因。

真弹资源管理器会打断跑测试的人，所以这里把 subprocess.Popen 换成记录器，
只验证「传了什么参数」和「边界拦没拦住」。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "web"))

import web.app as web  # noqa: E402


class _PopenRecorder:
    """替身：记录每次 Popen 的 argv，不真的起进程。

    Windows 分支传的是**整条命令行字符串**（不是列表），因为 `/select,` 必须留在引号外；
    这里两种形态都原样记下来，交给用例断言。
    """

    def __init__(self, fail_with: OSError | None = None):
        self.calls: list[list[str]] = []
        self._fail_with = fail_with

    def __call__(self, argv, *args, **kwargs):
        if self._fail_with is not None:
            raise self._fail_with
        self.calls.append([argv] if isinstance(argv, str) else [str(x) for x in argv])
        return object()


@pytest.fixture
def client(tmp_path, monkeypatch):
    outs = tmp_path / "outputs"
    (outs / "proj-a" / "assets").mkdir(parents=True)
    (outs / "proj-a" / "note.md").write_text("hello", encoding="utf-8")
    (outs / "proj-a" / "assets" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (outs / "_login").mkdir()
    (outs / "_login" / "xhs.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(web, "OUTPUTS_DIR", outs)
    # The process launcher is mocked below; model a graphical Linux session too.
    monkeypatch.setenv("DISPLAY", ":test")
    original_which = web.shutil.which
    monkeypatch.setattr(web.shutil, "which", lambda name: (
        "xdg-open" if name == "xdg-open" else original_which(name)))
    with TestClient(web.app, base_url="http://127.0.0.1:7860",
                    client=("127.0.0.1", 51234)) as c:
        yield c, outs


def test_reveal_file_selects_it(client, monkeypatch):
    """文件 → 打开所在文件夹并选中它（Windows 用 explorer /select,）。"""
    c, outs = client
    recorder = _PopenRecorder()
    monkeypatch.setattr(web.subprocess, "Popen", recorder)

    r = c.post("/api/output/reveal", json={"path": "proj-a/note.md"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["opened"] is True and body["reason"] == ""

    expected = (outs / "proj-a" / "note.md").resolve()
    assert body["path"] == str(expected)
    assert body["dir"] == str(expected.parent)

    assert len(recorder.calls) == 1
    argv = recorder.calls[0]
    if os.name == "nt":
        # 必须是整条字符串，且 /select, 在引号外 —— 包进引号 explorer 会解析失败退回「文档」
        assert len(argv) == 1, f"应传整条命令行而非列表: {argv}"
        assert argv[0] == f'explorer /select,"{expected}"', argv[0]
        assert not argv[0].startswith('explorer "/select'), "开关不能落在引号内"
    elif sys.platform == "darwin":
        assert argv[:2] == ["open", "-R"]
    else:
        assert argv == ["xdg-open", str(expected.parent)]


def test_reveal_folder_opens_folder_itself(client, monkeypatch):
    """文件夹 → 直接打开该文件夹，不带 /select。"""
    c, outs = client
    recorder = _PopenRecorder()
    monkeypatch.setattr(web.subprocess, "Popen", recorder)

    r = c.post("/api/output/reveal", json={"path": "proj-a/assets"})
    assert r.status_code == 200, r.text
    body = r.json()
    target = (outs / "proj-a" / "assets").resolve()
    assert body["path"] == str(target)
    assert body["dir"] == str(target)               # 文件夹时 dir 就是它自己

    assert len(recorder.calls) == 1
    argv = recorder.calls[0]
    if os.name == "nt":
        assert len(argv) == 1
        assert argv[0] == f'explorer "{target}"'      # 文件夹不带 /select
    elif sys.platform == "darwin":
        assert argv == ["open", str(target)]
    else:
        assert argv == ["xdg-open", str(target)]


def test_reveal_rejects_traversal_and_root(client, monkeypatch):
    """越界与 outputs 根一律拒绝，且不产生任何进程调用。"""
    c, _ = client
    recorder = _PopenRecorder()
    monkeypatch.setattr(web.subprocess, "Popen", recorder)

    assert c.post("/api/output/reveal", json={"path": "../../outside.md"}).status_code == 403
    assert c.post("/api/output/reveal", json={"path": ""}).status_code == 403
    assert c.post("/api/output/reveal", json={"path": "/etc/passwd"}).status_code == 403
    assert c.post("/api/output/reveal", json={"path": "proj-a/missing.md"}).status_code == 404
    assert recorder.calls == []


def test_reveal_reports_reason_when_launch_fails(client, monkeypatch):
    """系统文件管理器调不起来时，不报 500，而是 opened=false + 原因 + 绝对路径。"""
    c, outs = client
    monkeypatch.setattr(web.subprocess, "Popen", _PopenRecorder(fail_with=OSError("boom")))

    r = c.post("/api/output/reveal", json={"path": "proj-a/note.md"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["opened"] is False
    assert "boom" in body["reason"]
    # 打不开也要把位置告诉用户，否则点了像没反应
    assert body["path"].endswith("note.md")
    assert body["dir"] == str((outs / "proj-a").resolve())


@pytest.mark.skipif(os.name == "nt" or sys.platform == "darwin", reason="Linux desktop environment")
def test_reveal_headless_machine_explains_why_without_starting_process(client, monkeypatch):
    c, _ = client
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    recorder = _PopenRecorder()
    monkeypatch.setattr(web.subprocess, "Popen", recorder)

    body = c.post("/api/output/reveal", json={"path": "proj-a/note.md"}).json()

    assert body["ok"] is True and body["opened"] is False
    assert "没有图形界面" in body["reason"]
    assert recorder.calls == []
