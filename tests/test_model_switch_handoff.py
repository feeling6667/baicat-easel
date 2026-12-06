"""换模型（换引擎）时不丢上下文。

背景：反重力（acp）和 OpenClaw（中转）各存各的原生会话，跨引擎接不上。
以前用户在下拉里换了另一家的模型，下一轮直接 409「请新建会话」，只能开新窗口。
现在改成：把这段对话最近几轮压成交接文字，新引擎第一轮带着它跑。
"""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

import web.app as web
from easel.harnesses import store
from easel.harnesses.base import HarnessError


def _sessions_file(tmp_path, rows):
    path = tmp_path / "ui_sessions.json"
    path.write_text(json.dumps({"sessions": rows}, ensure_ascii=False), encoding="utf-8")
    return path


def test_rebind_switches_engine_and_drops_native_id(tmp_path):
    store.bind(tmp_path, "chat", "openclaw", "")
    assert store.rebind(tmp_path, "chat", "acp") == {"runtime": "acp", "native_id": ""}
    assert store.binding(tmp_path, "chat") == {"runtime": "acp", "native_id": ""}


def test_rebind_refuses_unknown_engine(tmp_path):
    with pytest.raises(HarnessError, match="无效"):
        store.rebind(tmp_path, "chat", "not-an-engine")


def test_ui_transcript_keeps_roles_and_drops_current_message(tmp_path, monkeypatch):
    ui = _sessions_file(tmp_path, [{
        "id": "chat-1",
        "messages": [
            {"role": "user", "content": "记住数字 7391"},
            {"role": "assistant", "content": "记住了"},
            {"role": "user", "content": "刚才的数字是多少？"},
        ],
    }])
    monkeypatch.setattr(web, "UI_SESSIONS_FILE", ui)
    text = web._ui_transcript("chat-1", current="刚才的数字是多少？")
    assert "用户：记住数字 7391" in text
    assert "助手：记住了" in text
    assert text.count("刚才的数字是多少") == 0, "本轮这句马上要重发，交接文字里不该再有"


def test_ui_transcript_caps_long_messages(tmp_path, monkeypatch):
    ui = _sessions_file(tmp_path, [{
        "id": "chat-2",
        "messages": [{"role": "assistant", "content": "啊" * 3000}],
    }])
    monkeypatch.setattr(web, "UI_SESSIONS_FILE", ui)
    text = web._ui_transcript("chat-2", per_message=100)
    assert "后面省略" in text
    assert len(text) < 400


def test_handoff_is_written_and_consumed_once(tmp_path, monkeypatch):
    ui = _sessions_file(tmp_path, [{
        "id": "chat-3",
        "messages": [{"role": "user", "content": "前面聊过的事"}],
    }])
    monkeypatch.setattr(web, "UI_SESSIONS_FILE", ui)
    monkeypatch.setattr(web, "SESSIONS_DIR", tmp_path / "sessions")

    web._handoff_session("chat-3", "acp", "")
    assert store.binding(tmp_path / "sessions", "chat-3")["runtime"] == "acp"
    first = web._take_handoff("chat-3")
    assert "前面聊过的事" in first
    assert web._take_handoff("chat-3") == ""


def test_chat_backend_hands_off_instead_of_refusing(tmp_path, monkeypatch):
    ui = _sessions_file(tmp_path, [{
        "id": "chat-4",
        "messages": [{"role": "user", "content": "换引擎之前说的话"}],
    }])
    monkeypatch.setattr(web, "UI_SESSIONS_FILE", ui)
    monkeypatch.setattr(web, "SESSIONS_DIR", tmp_path / "sessions")
    monkeypatch.setattr(web, "_harness_settings", lambda: {"runtime": "acp"})
    store.bind(tmp_path / "sessions", "chat-4", "openclaw", "")

    # 不带本轮消息 = 只读判断（预热、状态查询走这里），仍然拒绝
    with pytest.raises(HTTPException) as refusal:
        web._chat_backend("chat-4")
    assert refusal.value.status_code == 409

    # 真正发消息时：改绑到新引擎，并把对话带过去
    assert web._chat_backend("chat-4", handoff="新的一句") == "acp"
    assert store.binding(tmp_path / "sessions", "chat-4")["runtime"] == "acp"
    assert "换引擎之前说的话" in web._take_handoff("chat-4")
