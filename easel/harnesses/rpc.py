"""JSON-RPC over private stdio, with bounded reads and process-tree cleanup."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
from contextlib import asynccontextmanager

from .base import HarnessError, RunRequest
from .workspace import harness_instructions


_POOLS: dict[asyncio.AbstractEventLoop, dict[tuple, dict]] = {}
# 【本机补丁 2026-10-26】空闲回收从 5 分钟放宽到 2 小时（可用 EASEL_AGENT_IDLE_SECONDS 覆盖）。
# 为什么：ACP 底座（反重力）每轮都要冷启动 agy 进程，实测十几秒；5 分钟一回收，改稿来回一趟
# 就要重新唤醒一次，体感就是「每条对话都在等」。2 小时足够覆盖一次连续工作，进程本身常驻内存
# 只有一两百 MB，空闲数超过上限时仍会按最旧优先回收，不会无限堆积。
IDLE_SECONDS = int(os.environ.get("EASEL_AGENT_IDLE_SECONDS", "7200") or 7200)
MAX_IDLE_PROCESSES = 8
# Bound outstanding reverse RPCs (permissions/questions), not tool executions.
MAX_CLIENT_REQUESTS = 64
MAX_MESSAGE_BYTES = 64 * 1024 * 1024


def live_entry(session_key: str, *, acp: bool = False) -> dict | None:
    """取当前事件循环里仍然活着、空闲的进程池条目；没有就返回 None。

    只读，不拉起任何进程——给「这一轮到底要不要冷启动」的判断用。
    """
    if not session_key:
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    entry = _POOLS.get(loop, {}).get((acp, session_key))
    if entry is None or entry["busy"]:
        return None
    rpc = entry["rpc"]
    if rpc.reader is None or rpc.reader.done():
        return None
    if rpc.process is not None and rpc.process.returncode is not None:
        return None
    return entry


async def close_sessions(session_key: str | None = None, *, runtime: str | None = None):
    loop = asyncio.get_running_loop()
    pool = _POOLS.get(loop, {})
    selected = [(key, entry) for key, entry in list(pool.items())
                if (session_key is None or key[1] == session_key)
                and (runtime is None or entry["rpc"].request.env.get("EASEL_AGENT_RUNTIME") == runtime)]
    for key, entry in selected:
        pool.pop(key, None)
        if entry["timer"]:
            entry["timer"].cancel()
    if not pool:
        _POOLS.pop(loop, None)
    for key, entry in selected:
        await entry["rpc"].__aexit__()


@asynccontextmanager
async def connection(request: RunRequest, command: list[str], notify, respond, *, acp=False):
    if not request.session_key:
        async with RPC(request, command, notify, respond, acp=acp) as rpc:
            yield rpc
        return
    loop = asyncio.get_running_loop()
    pool = _POOLS.setdefault(loop, {})
    key = (acp, request.session_key)
    signature = hashlib.sha256(json.dumps([
        str(request.cwd.resolve()), sorted(request.env.items()), command,
        request.model, request.sandbox, request.codex_effort, harness_instructions(request),
    ], ensure_ascii=True).encode("utf-8")).hexdigest()
    entry = pool.get(key)
    previous = None
    if entry and entry["busy"]:
        raise HarnessError("此 Agent 会话正在执行，请等待本轮完成")
    if entry and (entry["signature"] != signature
                  or entry["rpc"].native_id != request.native_id
                  or entry["rpc"].reader.done()
                  or entry["rpc"].process.returncode is not None):
        previous = entry
        if previous["timer"]:
            previous["timer"].cancel()
        pool.pop(key, None)
        entry = None
    if entry is None:
        rpc = RPC(request, command, notify, respond, acp=acp)
        entry = {"rpc": rpc, "signature": signature, "busy": True, "timer": None}
        pool[key] = entry
        try:
            if previous:
                await previous["rpc"].__aexit__()
            idle = [(old_key, value) for old_key, value in pool.items() if not value["busy"]]
            if len(idle) >= MAX_IDLE_PROCESSES:
                await close_sessions(idle[0][0][1])
            await rpc.__aenter__()
        except BaseException:
            await close_sessions(request.session_key)
            raise
    rpc = entry["rpc"]
    if entry["timer"]:
        entry["timer"].cancel()
        entry["timer"] = None
    entry["busy"] = True
    rpc.notify = notify
    rpc.respond = respond
    rpc.client_error = None
    try:
        yield rpc
    except BaseException:
        await close_sessions(request.session_key)
        raise
    else:
        while True:
            idle = [(old_key, value) for old_key, value in pool.items()
                    if not value["busy"] and old_key != key]
            if len(idle) < MAX_IDLE_PROCESSES:
                break
            await close_sessions(idle[0][0][1])
        if pool.get(key) is not entry:
            return
        rpc.notify = lambda method, params: None

        async def reject_idle(method, params):
            raise HarnessError("会话空闲时不允许执行工具")

        rpc.respond = reject_idle

        async def expire():
            await asyncio.sleep(IDLE_SECONDS)
            entry["timer"] = None
            await close_sessions(request.session_key)

        entry["timer"] = asyncio.create_task(expire())
        entry["busy"] = False


class RPC:
    def __init__(self, request: RunRequest, command: list[str], notify, respond, *, acp=False):
        self.request = request
        self.command = command
        self.notify = notify
        self.respond = respond
        self.acp = acp
        self.pending: dict[int, asyncio.Future] = {}
        self.sequence = 0
        self.tasks: set[asyncio.Task] = set()
        self.process = None
        self.reader = None
        self.stderr = None
        self.write_lock = asyncio.Lock()
        self.client_error = None
        self.reader_error = None
        self.initialized = None
        self.native_id = ""
        self.stderr_hint = ""

    async def __aenter__(self):
        env = {**self.request.env, "EASEL_ROOT": str(self.request.cwd.resolve()),
               "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        try:
            self.process = await asyncio.create_subprocess_exec(
                *self.command, cwd=str(self.request.cwd), env=env,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=MAX_MESSAGE_BYTES,
                start_new_session=os.name != "nt")
        except OSError as error:
            raise HarnessError("无法启动 Agent CLI，请检查安装与 PATH") from error
        self.reader = asyncio.create_task(self._read())
        self.stderr = asyncio.create_task(self._drain_stderr())
        return self

    async def send(self, message: dict):
        if self.acp:
            message = {"jsonrpc": "2.0", **message}
        async with self.write_lock:
            try:
                self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
                await self.process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError) as error:
                raise HarnessError("Agent 进程已退出，请检查 CLI 登录与模型配置") from error

    async def call(self, method: str, params: dict, timeout=60):
        self.sequence += 1
        request_id = self.sequence
        future = asyncio.get_running_loop().create_future()
        self.pending[request_id] = future
        try:
            await self.send({"id": request_id, "method": method, "params": params})
            result = await asyncio.wait_for(future, timeout)
            if self.client_error:
                raise self.client_error
            return result
        except asyncio.TimeoutError as error:
            raise HarnessError(f"Agent 协议请求超时：{method}") from error
        finally:
            self.pending.pop(request_id, None)

    async def _serve(self, message):
        try:
            result = await self.respond(message["method"], message.get("params") or {})
            await self.send({"id": message["id"], "result": result})
        except asyncio.CancelledError:
            raise
        except Exception:
            self.client_error = HarnessError("Agent 请求了当前操作不支持的交互或工具，请使用流式对话确认权限")
            try:
                await self.send({"id": message["id"], "error": {
                    "code": -32601, "message": "Unsupported or invalid client request"}})
            except HarnessError:
                pass

    async def _read(self):
        failure = HarnessError("Agent 协议连接已断开，请检查 CLI 登录、模型与版本")
        try:
            while True:
                try:
                    line = await self.process.stdout.readline()
                except ValueError:
                    raise HarnessError(
                        f"Agent 协议单行消息超过 {MAX_MESSAGE_BYTES} 字节上限，"
                        "请升级 Agent 以分块输出或回放历史") from None
                if not line:
                    break
                try:
                    message = json.loads(line)
                    if not isinstance(message, dict):
                        raise ValueError
                except ValueError:
                    raise HarnessError("Agent 返回了无效 JSON-RPC 数据") from None
                if "method" in message:
                    if "id" in message:
                        self.tasks.difference_update([task for task in self.tasks if task.done()])
                        if len(self.tasks) >= MAX_CLIENT_REQUESTS:
                            raise HarnessError("Agent 客户端请求并发超过上限，本轮已终止")
                        task = asyncio.create_task(self._serve(message))
                        self.tasks.add(task)
                        task.add_done_callback(self.tasks.discard)
                    else:
                        self.notify(message["method"], message.get("params") or {})
                elif "id" in message:
                    future = self.pending.get(message["id"])
                    if future is not None and not future.done():
                        if "error" in message:
                            error = message["error"]
                            if error.get("code") in (-32700, -32600, -32602, "INVALID_REQUEST"):
                                detail = "请求格式或参数无效，请检查 Agent CLI 协议版本"
                            else:
                                detail = str(error.get("message", "请求失败"))[:1000]
                                for key, value in self.request.env.items():
                                    if any(marker in key.upper() for marker in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
                                        if len(value) >= 4:
                                            detail = detail.replace(value, "***")
                            future.set_exception(HarnessError(f"Agent 协议错误：{detail}"))
                        else:
                            future.set_result(message.get("result"))
        except asyncio.CancelledError:
            raise
        except Exception as error:
            failure = error if isinstance(error, HarnessError) else HarnessError(
                f"Agent 协议读取失败（{type(error).__name__}）")
        finally:
            if self.stderr_hint and str(failure).startswith("Agent 协议连接已断开"):
                failure = HarnessError(self.stderr_hint)
            self.reader_error = failure
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(failure)

    async def _drain_stderr(self):
        tail = ""
        while chunk := await self.process.stderr.read(8192):
            if self.request.env.get("EASEL_AGENT_RUNTIME") == "codex":
                from .codex_diagnostics import failure
                tail = (tail + chunk.decode("utf-8", errors="replace"))[-16384:]
                detail = failure(tail)
                if detail["code"] != "unknown":
                    # Keep only an allowlisted hint. Never log or return raw stderr.
                    self.stderr_hint = detail["message"]

    async def wait_notification(self, future: asyncio.Future):
        finished, _ = await asyncio.wait((future, self.reader), return_when=asyncio.FIRST_COMPLETED)
        if future in finished:
            result = await future
            if self.client_error:
                raise self.client_error
            return result
        raise self.reader_error or HarnessError("Agent 在本轮完成前退出，请检查 CLI 登录与模型配置")

    async def __aexit__(self, *arguments):
        for task in self.tasks:
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.process is not None:
            if os.name == "nt":
                if self.process.returncode is None:
                    killer = await asyncio.create_subprocess_exec(
                        "taskkill", "/PID", str(self.process.pid), "/T", "/F",
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                    try:
                        await asyncio.wait_for(killer.wait(), 5)
                    except asyncio.TimeoutError:
                        killer.kill()
                        await killer.wait()
            else:
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
            try:
                await asyncio.wait_for(self.process.wait(), 3)
            except asyncio.TimeoutError:
                if os.name == "nt":
                    self.process.kill()
                else:
                    try:
                        os.killpg(self.process.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
                await self.process.wait()
            if os.name != "nt":
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        for task in (self.reader, self.stderr):
            if task is not None:
                task.cancel()
        await asyncio.gather(*(task for task in (self.reader, self.stderr) if task is not None),
                             return_exceptions=True)
