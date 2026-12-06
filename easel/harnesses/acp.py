"""ACP v1 adapter shared by OpenCode and locally configured future harnesses."""
from __future__ import annotations

import asyncio
import json
import math
import time

from easel import __version__
from easel.timeouts import TIMEOUT_HARNESS_CANCEL

from .base import Descriptor, HarnessError, RunRequest
from .workspace import harness_instructions
from .commands import acp_command, base_command
from .rpc import connection

# 参数里最值得展示的那一项：命令行的原文、文件路径、搜索词……「这一步到底在干什么」
# 全靠它，界面上是「第 2 步 · 运行命令 · echo probe-ok」，而不是一个工具名。
_DETAIL_KEYS = (
    "CommandLine", "command", "Command",
    "Path", "path", "AbsolutePath", "TargetFile", "target_file",
    "Query", "query", "Pattern", "pattern", "Url", "url", "URL",
    "Prompt", "prompt", "Description", "description",
)


def _configured_seconds(env: dict, name: str, default: float) -> float:
    """Read a small, finite watchdog budget without inheriting the total turn timeout."""
    try:
        value = float((env.get(name) or "").strip())
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value) or value <= 0:
        return default
    return min(3600.0, max(0.01, value))


def _one_line(text: str, limit: int = 160) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _tool_detail(args) -> str:
    """从工具参数里挑一句最能说明「在干什么」的文本。"""
    if isinstance(args, dict):
        for key in _DETAIL_KEYS:
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                return _one_line(value.strip().strip('"'))
        for value in args.values():
            if isinstance(value, str) and value.strip():
                return _one_line(value.strip().strip('"'))
        return ""
    return _one_line(args) if isinstance(args, str) else ""


def _tool_output(update: dict, limit: int = 400) -> str:
    """工具跑完后的输出摘要（命令 stdout / 文件片段），给展开面板当结果看。"""
    raw = update.get("rawOutput")
    text = raw if isinstance(raw, str) else ""
    if not text:
        for block in update.get("content") or []:
            inner = block.get("content") if isinstance(block, dict) else None
            if isinstance(inner, dict) and inner.get("type") == "text" and inner.get("text"):
                text = str(inner["text"])
                break
    return _one_line(text, limit) if text else ""


async def _apply_model(rpc, session_id: str, info: dict, model: str) -> None:
    """把 Easel 选的模型下发给 ACP agent（适配器会用它启动 agy）。"""
    if not model:
        return
    config_options = info.get("configOptions") or []
    model_option = next((option for option in config_options if option.get("category") == "model"), None)
    if model_option:
        await rpc.call("session/set_config_option", {
            "sessionId": session_id, "configId": model_option["id"], "value": model})
    elif info.get("models"):
        await rpc.call("session/set_model", {"sessionId": session_id, "modelId": model})
    else:
        raise HarnessError("此 ACP Agent 未提供模型切换能力，请清空覆盖值使用原生配置")


class ACPAdapter:
    descriptor = Descriptor(
        "acp",
        "AGY（反重力）",
        "AGY / ACP v1",
        "安装 Antigravity CLI（agy）后运行 agy acp --login 登录账号即可使用，无需手动配置 acp.json",
    )

    async def run(self, request: RunRequest, emit, ask, bind):
        session_id = request.native_id
        active = False
        # 工具流水：前端「思考进度」的展开面板靠它显示第几步、在干什么、耗时、结果。
        # ACP 只给工具调用增量，所以这里按 toolCallId 维护一份步骤表，每次变化推一次全量。
        steps: dict[str, dict] = {}
        order: list[str] = []
        begun: dict[str, float] = {}
        first_model_event = asyncio.Event()

        def publish_steps() -> None:
            payload = {"runId": session_id,
                       "steps": [steps[key] for key in order if key in steps][-40:]}
            emit("steps", json.dumps(payload, ensure_ascii=False))

        def take_tool(update: dict) -> None:
            call_id = str(update.get("toolCallId") or "")
            if not call_id:
                return
            name = str(update.get("title") or update.get("name") or "tool")
            status = str(update.get("status") or "pending")
            step = steps.get(call_id)
            if step is None:
                step = {"id": call_id, "name": name, "status": "running", "dur_ms": None,
                        "title": "", "detail": _tool_detail(update.get("rawInput")), "result": ""}
                steps[call_id] = step
                order.append(call_id)
                begun[call_id] = time.monotonic()
            elif name and name != "tool":
                step["name"] = name
            if status in ("completed", "failed"):
                step["status"] = "ok" if status == "completed" else "failed"
                step["dur_ms"] = int((time.monotonic() - begun.get(call_id, time.monotonic())) * 1000)
                output = _tool_output(update)
                if output:
                    step["result"] = output
            else:
                step["status"] = "running"
                if not step["detail"]:
                    step["detail"] = _tool_detail(update.get("rawInput"))
            publish_steps()

        def notify(method, params):
            if not active or method != "session/update" or params.get("sessionId") != session_id:
                return
            update = params.get("update") or {}
            kind = update.get("sessionUpdate")
            if kind in ("agent_message_chunk", "agent_thought_chunk"):
                first_model_event.set()
                content = update.get("content") or {}
                if content.get("type") == "text":
                    emit("token" if kind == "agent_message_chunk" else "thinking", content.get("text", ""))
            elif kind in ("tool_call", "tool_call_update"):
                # Tool activity is also proof that the model responded. The first-event
                # watchdog stops here; no ordinary text-idle timer runs during tools.
                first_model_event.set()
                take_tool(update)

        async def respond(method, params):
            if method != "session/request_permission" or params.get("sessionId") != session_id:
                raise HarnessError("不支持的 ACP 客户端请求")
            options = params.get("options") or []
            allowed = [option for option in options if option.get("kind") in ("allow_once", "reject_once")]
            if not allowed:
                return {"outcome": {"outcome": "cancelled"}}
            labels = {f"{index + 1}. {option['name']}": option["optionId"]
                      for index, option in enumerate(allowed)}
            tool = params.get("toolCall") or {}
            answers = await ask([{"questionId": "permission", "header": "执行授权",
                                  "question": f"Agent 请求工具权限（仅本次）：{tool.get('title', '')}",
                                  "options": [{"label": label} for label in labels]}])
            selected = answers.get("permission") or []
            if len(selected) != 1 or selected[0] not in labels:
                return {"outcome": {"outcome": "cancelled"}}
            return {"outcome": {"outcome": "selected", "optionId": labels[selected[0]]}}

        command = list(request.command) if request.command else list(acp_command(request.cwd))
        async with connection(request, command, notify, respond, acp=True) as rpc:
            if rpc.initialized is None:
                rpc.initialized = await rpc.call("initialize", {
                    "protocolVersion": 1, "clientInfo": {"name": "easel", "version": __version__},
                    "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                           "terminal": False}})
            initialized = rpc.initialized
            if not isinstance(initialized, dict) or initialized.get("protocolVersion") != 1:
                raise HarnessError("Agent 不支持 ACP v1")
            capabilities = initialized.get("agentCapabilities") or {}
            # _meta 是本项目给自家 ACP 适配器的扩展：warm=顺带把 agy 进程拉起来（不起一轮对话），
            # model=启动时就指定模型，免得先空模型起一次、再 set_config_option 重启一次。
            params = {"cwd": str(request.cwd), "mcpServers": [],
                      "_meta": {"warm": True, "model": request.model or ""}}
            # 【本机补丁 2026-10-26】同一会话换了模型（或换了权限）时，进程池 key 里的 request.model
            # 变了 → 旧 agy 进程被扔掉、新桥起来，native_id 还在但新桥手里一个会话都没有。
            # 原来这里第一步只判断 `rpc.native_id == session_id`（新桥是空串，永远不成立），
            # 就掉进 session/load；而早先桥把 loadSession 报成 false → 用户看到「不支持历史续接」。
            # 现在：新桥一律先 load，load 再失败才降级，提示里写清楚到底哪一步断了。
            try:
                if session_id and rpc.native_id == session_id:
                    result = rpc.session_info
                elif session_id:
                    result = await rpc.call("session/load", {**params, "sessionId": session_id})
                    if not isinstance(result, dict):
                        raise HarnessError("ACP 未能载入原生会话；不会自动新建或替换历史，请检查原生会话")
                    if result.get("sessionId", session_id) != session_id:
                        raise HarnessError("ACP 返回了不同的原生会话 ID，不会替换已有历史")
                else:
                    result = await rpc.call("session/new", params)
                    session_id = result.get("sessionId", "") if isinstance(result, dict) else ""
                    if not session_id:
                        raise HarnessError("ACP Agent 未返回会话 ID")
            except HarnessError as error:
                detail = str(error)
                if session_id:
                    raise HarnessError(f"接续原生会话失败（{detail}）；请新建对话") from error
                raise HarnessError(f"新建原生会话失败（{detail}）") from error
            bind(session_id)
            rpc.native_id = session_id
            rpc.session_info = result
            if request.model:
                await self.set_model(rpc, result, session_id, request.model)
            active = True
            # 会话真正接上了再报一句。前一句「正在唤醒 agent」只覆盖冷启动；接上之后如果
            # 模型迟迟不吐字（实测上游偶发 5 分钟流式超时后重试），界面还挂着「唤醒」，
            # 会让人以为卡在启动这一步。
            emit("activity", "🧠 agent 已就绪，正在等模型回话…")
            prompt = harness_instructions(request) + "\n\n" + request.prompt
            pending = asyncio.create_task(rpc.call("session/prompt", {
                "sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
                timeout=request.timeout), name="easel-acp-prompt")
            first_timeout = _configured_seconds(
                request.env, "EASEL_ACP_FIRST_EVENT_TIMEOUT_SECONDS", 120.0)
            activity_after = min(first_timeout, _configured_seconds(
                request.env, "EASEL_ACP_FIRST_EVENT_ACTIVITY_SECONDS", 30.0))

            async def first_event_watchdog():
                started = time.monotonic()
                try:
                    await asyncio.wait_for(first_model_event.wait(), activity_after)
                    return
                except asyncio.TimeoutError:
                    if first_model_event.is_set():
                        return
                    emit("activity", f"⏳ 仍在等待模型首个响应（已等待 {activity_after:g} 秒）…")
                remaining = max(0.0, first_timeout - (time.monotonic() - started))
                try:
                    await asyncio.wait_for(first_model_event.wait(), remaining)
                    return
                except asyncio.TimeoutError:
                    if first_model_event.is_set():
                        return
                    raise HarnessError(
                        f"等待模型首个响应超过 {first_timeout:g} 秒，已取消本轮；"
                        "未自动重发，请检查模型服务后手动重试") from None

            watchdog = asyncio.create_task(
                first_event_watchdog(), name="easel-acp-first-event")

            async def cancel_and_wait():
                if pending.done():
                    return
                await rpc.send({"method": "session/cancel", "params": {"sessionId": session_id}})
                await asyncio.shield(pending)

            try:
                # Race the independent first-event budget against the original prompt.
                # Once any text/thought/tool event arrives, this watchdog is finished;
                # long tool execution is never treated as ordinary text silence.
                finished, _ = await asyncio.wait(
                    (pending, watchdog), return_when=asyncio.FIRST_COMPLETED)
                if watchdog in finished and not pending.done():
                    await watchdog
                # Keep the original response alive: ACP v1 acknowledges cancel
                # by resolving session/prompt, not by replying to session/cancel.
                result = await asyncio.shield(pending)
                if not isinstance(result, dict):
                    raise HarnessError("Agent 未返回可确认的本轮完成结果")
                if result.get("stopReason") != "end_turn":
                    raise HarnessError(f"Agent 本轮未正常完成：{result.get('stopReason', 'unknown')}")
            except asyncio.CancelledError:
                try:
                    await asyncio.wait_for(cancel_and_wait(), TIMEOUT_HARNESS_CANCEL)
                except (HarnessError, asyncio.TimeoutError):
                    pass
                raise
            except HarnessError:
                # First-event timeout uses the same native cancellation path as
                # an explicit stop. Never resubmit the prompt automatically.
                if not pending.done():
                    try:
                        await asyncio.wait_for(cancel_and_wait(), TIMEOUT_HARNESS_CANCEL)
                    except (HarnessError, asyncio.TimeoutError):
                        pass
                raise
            finally:
                active = False
                for task in (pending, watchdog):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(pending, watchdog, return_exceptions=True)

    async def warm(self, request: RunRequest, bind=None) -> None:
        """创建或接续并预热同一会话，绝不提前发送 prompt。

        新会话必须提供 bind：session/new 返回的原生 ID 会立即持久化，后续 run
        以同一 session_key + native_id 找回这个池化进程，而不是丢弃预热进程。
        """
        session_id = request.native_id
        if not session_id and bind is None:
            raise HarnessError("新会话预热必须绑定原生会话 ID")
        command = list(request.command) if request.command else list(acp_command(request.cwd))

        async def reject(method, params):
            raise HarnessError("预热阶段不允许执行工具")

        async with connection(request, command, lambda method, params: None, reject, acp=True) as rpc:
            if rpc.initialized is None:
                rpc.initialized = await rpc.call("initialize", {
                    "protocolVersion": 1, "clientInfo": {"name": "easel", "version": __version__},
                    "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                           "terminal": False}}, timeout=20)
            if (rpc.initialized or {}).get("protocolVersion") != 1:
                raise HarnessError("Agent 不支持 ACP v1")
            if not session_id or rpc.native_id != session_id:
                params = {"cwd": str(request.cwd), "mcpServers": [],
                          "_meta": {"warm": True, "model": request.model or ""}}
                if session_id:
                    result = await rpc.call("session/load", {
                        **params, "sessionId": session_id}, timeout=45)
                    if result.get("sessionId", session_id) != session_id:
                        raise HarnessError("ACP 返回了不同的原生会话 ID，不会替换已有历史")
                else:
                    result = await rpc.call("session/new", params, timeout=45)
                    session_id = result.get("sessionId", "")
                    if not session_id:
                        raise HarnessError("ACP Agent 未返回会话 ID")
                rpc.native_id = session_id
                rpc.session_info = result
                # Bind before model/status probes: even if a later probe fails, a
                # retry resumes this native session instead of creating another.
                if bind is not None:
                    bind(session_id)
                await _apply_model(rpc, session_id, result, request.model)
            status = await rpc.call("session/status", {"sessionId": session_id}, timeout=5)
            if not status.get("warm"):
                raise HarnessError("预热后 agent 进程仍未就绪")

    async def status(self, request: RunRequest) -> bool:
        """这一轮会不会冷启动：只问已经活着的桥，绝不为了回答而拉起进程。"""
        from .rpc import live_entry
        if not request.native_id:
            return False
        entry = live_entry(request.session_key, acp=True)
        if entry is None:
            return False
        rpc = entry["rpc"]
        if rpc.native_id != request.native_id:
            return False
        try:
            result = await rpc.call("session/status", {"sessionId": request.native_id}, timeout=2)
        except HarnessError:
            return False
        return bool(result.get("warm"))

    async def set_model(self, rpc, result, session_id: str, model: str) -> None:
        config_options = result.get("configOptions") or []
        model_option = next((option for option in config_options if option.get("category") == "model"), None)
        if model_option:
            await rpc.call("session/set_config_option", {
                "sessionId": session_id, "configId": model_option["id"], "value": model})
        elif result.get("models"):
            await rpc.call("session/set_model", {"sessionId": session_id, "modelId": model})
        else:
            raise HarnessError("此 ACP Agent 未提供模型切换能力，请清空覆盖值使用原生配置")


class OpenCodeAdapter(ACPAdapter):
    descriptor = Descriptor("opencode", "OpenCode", "ACP v1",
                            "npm install -g @opencode/cli；opencode auth login")

    async def run(self, request: RunRequest, emit, ask, bind):
        from dataclasses import replace
        command = request.command or tuple(base_command("opencode") + ["acp"])
        await super().run(replace(request, command=command), emit, ask, bind)
