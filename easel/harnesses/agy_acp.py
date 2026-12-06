"""Built-in portable Antigravity (AGY) ACP v1 stdio bridge for Easel.

Pure Python standard-library implementation — requires no Node.js, no npm
packages, and no machine-specific ``outputs/_harness/acp.json`` file.
When Easel is copied to a new PC, the user only needs AGY CLI installed and
signed in; Easel auto-detects ``agy`` and launches this bridge via
``sys.executable``.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PROTOCOL_VERSION = 1
DEFAULT_TIMEOUT_SEC = 55 * 60
MODELS_TTL_SEC = 6 * 60 * 60
MAX_LINE_BYTES = 64 * 1024 * 1024
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
_DATE_LOG_RE = re.compile(r"^\d{4}/\d{2}/\d{2}")


def _windows_no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def find_agy() -> str | None:
    """Locate the Antigravity CLI (`agy` / `agy.exe`) across platforms and users."""
    candidates: list[str] = []
    env_path = (os.environ.get("AGY_PATH") or "").strip()
    if env_path:
        candidates.append(env_path)

    which_path = shutil.which("agy")
    if which_path:
        candidates.append(which_path)

    home = Path.home()
    if os.name == "nt":
        local_app_data = (os.environ.get("LOCALAPPDATA") or "").strip()
        if local_app_data:
            candidates.append(str(Path(local_app_data) / "agy" / "bin" / "agy.exe"))
        candidates.extend([
            str(home / "AppData" / "Local" / "agy" / "bin" / "agy.exe"),
            str(home / ".gemini" / "bin" / "agy.exe"),
            str(home / ".local" / "bin" / "agy.exe"),
        ])
    else:
        candidates.extend([
            str(home / ".gemini" / "bin" / "agy"),
            str(home / ".local" / "bin" / "agy"),
            "/usr/local/bin/agy",
            "/opt/homebrew/bin/agy",
        ])

    seen: set[str] = set()
    for raw in candidates:
        if not raw or raw in seen:
            continue
        seen.add(raw)
        path = Path(raw)
        if not path.is_file():
            continue
        if os.name == "nt" and path.suffix.lower() in (".cmd", ".bat"):
            continue
        return str(path)
    return None


def agy_status(env: dict[str, str] | None = None) -> dict[str, Any]:
    """Inspect local AGY CLI installation, login state, and quota via `agy usage`."""
    agy = find_agy()
    if not agy:
        return {
            "installed": False,
            "state": "not_installed",
            "path": "",
            "quotas": [],
            "message": "未检测到 AGY CLI。请在新电脑安装 Antigravity CLI（agy）后点击「重新读取」。",
        }

    run_env = dict(os.environ if env is None else env)
    run_env.setdefault("PYTHONUTF8", "1")
    try:
        proc = subprocess.run(
            [agy, "usage"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            env=run_env,
            creationflags=_windows_no_window(),
        )
    except subprocess.TimeoutExpired:
        return {
            "installed": True,
            "state": "unknown",
            "path": agy,
            "quotas": [],
            "message": "检测到 AGY CLI，但查询账号状态超时（请检查网络/代理后重试）。",
        }
    except OSError as error:
        return {
            "installed": False,
            "state": "not_installed",
            "path": agy,
            "quotas": [],
            "message": f"无法执行 AGY CLI：{error}",
        }

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    combined = f"{stdout}\n{stderr}".lower()

    quotas: list[dict[str, str]] = []
    for line in stdout.splitlines():
        parts = [part.strip() for part in line.split("\t")]
        if len(parts) >= 3 and parts[0] and parts[2]:
            quotas.append({
                "group": parts[0],
                "window": parts[1],
                "remaining": parts[2],
                "resetsAt": parts[3] if len(parts) >= 4 else "",
            })

    if proc.returncode == 0 and quotas:
        return {
            "installed": True,
            "state": "authenticated",
            "path": agy,
            "quotas": quotas,
            "message": "已检测到 AGY CLI，账号已登录。",
        }

    auth_markers = (
        "login", "log in", "sign in", "unauthenticated", "not logged",
        "no credentials", "credential", "authenticate", "oauth", "token",
    )
    if any(marker in combined for marker in auth_markers):
        return {
            "installed": True,
            "state": "unauthenticated",
            "path": agy,
            "quotas": [],
            "message": "已检测到 AGY CLI，尚未登录账号。请点击下方「打开 AGY 登录」或在终端运行 agy acp --login。",
        }

    if proc.returncode == 0:
        return {
            "installed": True,
            "state": "authenticated",
            "path": agy,
            "quotas": [],
            "message": "已检测到 AGY CLI（未返回额度详情，可点击「拉取模型」确认可用性）。",
        }

    hint = (stderr or stdout).splitlines()
    short_hint = hint[-1][:200] if hint else f"exit {proc.returncode}"
    return {
        "installed": True,
        "state": "unknown",
        "path": agy,
        "quotas": [],
        "message": f"已检测到 AGY CLI，账号状态暂未确认（{short_hint}）。如未登录，请点击下方登录。",
    }


def launch_agy_login() -> dict[str, Any]:
    """Launch AGY interactive login (`agy acp --login`) in a local terminal window."""
    agy = find_agy()
    if not agy:
        raise RuntimeError("未检测到 AGY CLI，请先安装 Antigravity CLI（agy）")

    if os.name == "nt":
        subprocess.Popen(
            [agy, "acp", "--login"],
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )
        return {
            "ok": True,
            "launched": True,
            "command": f'"{agy}" acp --login',
            "message": "已打开 AGY 登录窗口，请在弹出的终端/浏览器中完成 Google 账号登录，完成后回到这里点「刷新状态」和「拉取模型」。",
        }

    if sys.platform == "darwin":
        safe_cmd = f'"{agy}" acp --login'
        apple_script = f'tell application "Terminal" to do script "{safe_cmd.replace(chr(34), chr(92) + chr(34))}"'
        try:
            subprocess.Popen(["osascript", "-e", apple_script])
            return {
                "ok": True,
                "launched": True,
                "command": safe_cmd,
                "message": "已在终端启动 AGY 登录，请按提示完成账号登录，完成后回来点「刷新状态」。",
            }
        except OSError:
            pass

    return {
        "ok": True,
        "launched": False,
        "command": f'"{agy}" acp --login',
        "message": "请在终端运行 agy acp --login 完成账号登录，完成后回到这里点「刷新状态」。",
    }


# ---------------------------------------------------------------------------
# ACP v1 stdio JSON-RPC bridge
# ---------------------------------------------------------------------------

def _state_dir() -> Path:
    root = (os.environ.get("EASEL_ROOT") or "").strip()
    base = Path(root) if root else Path.cwd()
    preferred = base / "outputs" / "_harness"
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        return preferred
    except OSError:
        fallback = Path.home() / ".gemini" / "antigravity-cli" / "easel-acp"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
        tmp_path.replace(path)
    finally:
        tmp_path.unlink(missing_ok=True)


class _BridgeState:
    def __init__(self) -> None:
        self.agy = find_agy() or "agy"
        self.debug_dir = (os.environ.get("EASEL_ACP_DEBUG_DIR") or "").strip()
        self.magpie_gateway = (os.environ.get("EASEL_AGY_GATEWAY") or "http://127.0.0.1:3425").strip()
        self.magpie_key = (os.environ.get("EASEL_AGY_KEY") or "magpie-agy").strip()
        self.agy_mode = (os.environ.get("EASEL_AGY_MODE") or "native").strip().lower()
        self.settings_file = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"

        state_dir = _state_dir()
        self.models_file = state_dir / "agy-models-cache.json"
        self.conversations_file = state_dir / "agy-conversations.json"
        self.legacy_conversations_file = Path.home() / ".easel-tools" / "acp" / "conversations.json"

        self.gateway_probed = False
        self.gateway_ok = False
        self.model_cache: dict[str, Any] = {"at": 0.0, "list": []}
        self.models_fetch_task: asyncio.Task | None = None
        self.conversation_map: dict[str, str] = {}
        self._conv_lock = threading.Lock()
        self._stdout_lock = threading.Lock()
        self.sessions: dict[str, AgySession] = {}

        self._load_disk_model_cache()
        self._load_conversation_map()

    def _load_disk_model_cache(self) -> None:
        try:
            if not self.models_file.is_file():
                return
            saved = json.loads(self.models_file.read_text(encoding="utf-8"))
            items = saved.get("list") if isinstance(saved, dict) else None
            if isinstance(items, list) and items:
                self.model_cache = {"at": float(saved.get("at") or 0.0), "list": items}
        except Exception:
            pass

    def _load_conversation_map(self) -> None:
        merged: dict[str, str] = {}
        for path in (self.legacy_conversations_file, self.conversations_file):
            try:
                if not path.is_file():
                    continue
                saved = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    for key, value in saved.items():
                        if isinstance(key, str) and isinstance(value, str) and value:
                            merged[key] = value
            except Exception:
                pass
        self.conversation_map = merged

    def conversation_for(self, session_id: str) -> str:
        value = self.conversation_map.get(session_id)
        if value:
            return value
        # Re-check disk in case another bridge process wrote a mapping
        self._load_conversation_map()
        return self.conversation_map.get(session_id, "")

    def remember_conversation(self, session_id: str, conversation_id: str | None) -> None:
        if not session_id or not conversation_id:
            return
        with self._conv_lock:
            if self.conversation_map.get(session_id) == conversation_id:
                return
            self.conversation_map[session_id] = conversation_id
            if len(self.conversation_map) > 500:
                excess = len(self.conversation_map) - 500
                for old_key in list(self.conversation_map.keys())[:excess]:
                    self.conversation_map.pop(old_key, None)
            try:
                disk: dict[str, str] = {}
                if self.conversations_file.is_file():
                    saved = json.loads(self.conversations_file.read_text(encoding="utf-8"))
                    if isinstance(saved, dict):
                        disk = {k: v for k, v in saved.items() if isinstance(k, str) and isinstance(v, str)}
                disk.update(self.conversation_map)
                if len(disk) > 500:
                    excess = len(disk) - 500
                    for old_key in list(disk.keys())[:excess]:
                        disk.pop(old_key, None)
                _atomic_write_json(self.conversations_file, disk)
            except Exception:
                pass

    def agy_env(self) -> dict[str, str]:
        env = dict(os.environ)
        if self.gateway_ok:
            env["GEMINI_API_KEY"] = self.magpie_key
            env["GOOGLE_GEMINI_BASE_URL"] = self.magpie_gateway
        return env

    async def ensure_gateway(self) -> bool:
        if self.gateway_probed:
            return self.gateway_ok
        self.gateway_probed = True
        if self.agy_mode not in ("magpie", "gateway"):
            self.gateway_ok = False
            return False
        try:
            parsed = urlsplit(self.magpie_gateway)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or (443 if parsed.scheme == "https" else 80)

            def _probe() -> bool:
                try:
                    with socket.create_connection((host, port), timeout=2.5):
                        return True
                except OSError:
                    return False

            self.gateway_ok = await asyncio.to_thread(_probe)
        except Exception:
            self.gateway_ok = False
        return self.gateway_ok

    def read_gateway_models(self) -> list[dict[str, str]]:
        try:
            saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
            mapping = (saved.get("customModelsConfig") or {}).get("customModels")
            if not isinstance(mapping, dict):
                return []
            result = []
            for key in mapping:
                model_id = re.sub(r"^magpie/", "", str(key)).strip()
                if model_id:
                    result.append({"value": model_id, "name": f"{model_id}（中转）"})
            return result
        except Exception:
            return []

    async def fetch_models(self) -> list[dict[str, str]]:
        if self.models_fetch_task is not None and not self.models_fetch_task.done():
            return await self.models_fetch_task

        async def _run() -> list[dict[str, str]]:
            await self.ensure_gateway()
            now = time.time()
            if self.model_cache["list"] and (now - self.model_cache["at"]) < MODELS_TTL_SEC:
                return self.model_cache["list"]
            try:
                proc = await asyncio.create_subprocess_exec(
                    self.agy, "models",
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    env=self.agy_env(),
                    creationflags=_windows_no_window(),
                )
            except OSError:
                return self.model_cache["list"]

            try:
                stdout_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except OSError:
                    pass
                return self.model_cache["list"]

            text = (stdout_bytes or b"").decode("utf-8", errors="replace")
            items: list[dict[str, str]] = []
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                parts = line.split("\t")
                value = parts[0].strip()
                name = " ".join(p.strip() for p in parts[1:] if p.strip()) or value
                if _MODEL_ID_RE.match(value):
                    items.append({"value": value, "name": name})
            if items:
                self.model_cache = {"at": time.time(), "list": items}
                try:
                    _atomic_write_json(self.models_file, self.model_cache)
                except Exception:
                    pass
            return self.model_cache["list"] or items

        self.models_fetch_task = asyncio.create_task(_run())
        try:
            return await self.models_fetch_task
        finally:
            if self.models_fetch_task is not None and self.models_fetch_task.done():
                self.models_fetch_task = None

    def build_config_options(self, current_model: str) -> list[dict[str, Any]]:
        gateway = self.read_gateway_models() if self.gateway_ok else []
        native = self.model_cache["list"] or (
            [{"value": current_model, "name": current_model}] if current_model else []
        )
        options = gateway if gateway else native
        if not options:
            return []
        return [{
            "id": "model",
            "name": "模型",
            "description": "Antigravity 里的可用模型（由 agy models 提供）",
            "category": "model",
            "type": "select",
            "currentValue": current_model or options[0]["value"],
            "options": options,
        }]

    def write_message(self, payload: dict[str, Any]) -> None:
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._stdout_lock:
            try:
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()
            except OSError:
                pass

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.write_message({"jsonrpc": "2.0", "method": method, "params": params})


class AgySession:
    """One persistent `agy` stream-json process per ACP session."""

    def __init__(
        self,
        bridge: _BridgeState,
        *,
        cwd: str,
        session_id: str,
        model: str = "",
        conversation_id: str = "",
    ) -> None:
        self.bridge = bridge
        self.cwd = cwd or os.getcwd()
        self.session_id = session_id
        self.model = model or os.environ.get("ANTIGRAVITY_MODEL", "")
        self.conversation_id: str | None = conversation_id or None

        self.child: asyncio.subprocess.Process | None = None
        self.stdout_task: asyncio.Task | None = None
        self.stderr_task: asyncio.Task | None = None
        self.stderr_text = ""
        self.initialized = False
        self.init_waiters: list[asyncio.Future] = []
        self.pending: asyncio.Future | None = None
        self.tool_names: dict[str, str] = {}

    def is_running(self) -> bool:
        return self.child is not None and self.child.returncode is None

    async def ensure(self) -> asyncio.subprocess.Process:
        if not self.is_running():
            await self.start()
        assert self.child is not None
        return self.child

    async def warm(self, timeout_sec: float = 30.0) -> str | None:
        await self.ensure()
        if self.initialized:
            return self.conversation_id
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future = loop.create_future()
        self.init_waiters.append(waiter)
        try:
            return await asyncio.wait_for(waiter, timeout=timeout_sec)
        except asyncio.TimeoutError:
            raise RuntimeError("agy 初始化超时") from None
        finally:
            if waiter in self.init_waiters:
                self.init_waiters.remove(waiter)

    def _settle_init_waiters(self, error: Exception | None) -> None:
        waiters = list(self.init_waiters)
        self.init_waiters.clear()
        for waiter in waiters:
            if waiter.done():
                continue
            if error is not None:
                waiter.set_exception(error)
            else:
                waiter.set_result(self.conversation_id)

    async def set_model(self, model: str) -> str:
        next_model = str(model or "").strip()
        if not next_model or next_model == self.model:
            return self.model
        if self.pending is not None and not self.pending.done():
            raise RuntimeError("这一轮还没结束，等它跑完再换模型")
        self.model = next_model
        await self._kill_child()
        self.stderr_text = ""
        await self.start()
        await self.warm(30.0)
        return self.model

    async def start(self) -> asyncio.subprocess.Process:
        args = [
            "--input-format=stream-json",
            "--output-format=stream-json",
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            f"--print-timeout={os.environ.get('ANTIGRAVITY_PRINT_TIMEOUT') or '55m'}",
        ]
        if self.conversation_id:
            args.append(f"--conversation={self.conversation_id}")
        if self.cwd:
            args.append(f"--add-dir={self.cwd}")
        if self.model:
            args.append(f"--model={self.model}")
        effort = (os.environ.get("ANTIGRAVITY_EFFORT") or "").strip()
        if effort:
            args.append(f"--effort={effort}")
        extra = [part for part in (os.environ.get("ANTIGRAVITY_EXTRA_ARGS") or "").split() if part]
        args.extend(extra)

        self.initialized = False
        try:
            child = await asyncio.create_subprocess_exec(
                self.bridge.agy,
                *args,
                cwd=self.cwd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=MAX_LINE_BYTES,
                env=self.bridge.agy_env(),
                creationflags=_windows_no_window(),
            )
        except OSError as error:
            failure = RuntimeError(f"无法启动 agy（{self.bridge.agy}）：{error}")
            self._settle_init_waiters(failure)
            self._fail(failure)
            raise failure from error

        self.child = child
        self.stdout_task = asyncio.create_task(self._read_stdout(child))
        self.stderr_task = asyncio.create_task(self._read_stderr(child))
        return child

    async def _read_stderr(self, child: asyncio.subprocess.Process) -> None:
        assert child.stderr is not None
        try:
            while chunk := await child.stderr.read(8192):
                self.stderr_text += chunk.decode("utf-8", errors="replace")
                if len(self.stderr_text) > 200000:
                    self.stderr_text = self.stderr_text[-100000:]
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    async def _read_stdout(self, child: asyncio.subprocess.Process) -> None:
        assert child.stdout is not None
        try:
            while True:
                try:
                    raw_line = await child.stdout.readline()
                except ValueError:
                    continue
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if self.bridge.debug_dir:
                    try:
                        debug_path = Path(self.bridge.debug_dir) / f"{self.session_id}.jsonl"
                        debug_path.parent.mkdir(parents=True, exist_ok=True)
                        with debug_path.open("a", encoding="utf-8") as handle:
                            handle.write(f"{line}\n")
                    except OSError:
                        pass
                self._handle_event(event)
        except asyncio.CancelledError:
            return
        finally:
            if self.child is child:
                code = await child.wait()
                self.child = None
                self.initialized = False
                lines = [
                    item.strip()
                    for item in self.stderr_text.splitlines()
                    if item.strip() and not _DATE_LOG_RE.match(item.strip())
                ]
                hint = " ".join(lines[-3:])[:300] or "无 stderr"
                err = RuntimeError(f"agy 进程退出（exit {code}）：{hint}")
                self._settle_init_waiters(err)
                self._fail(err)

    def _emit(self, update: dict[str, Any]) -> None:
        self.bridge.notify("session/update", {
            "sessionId": self.session_id,
            "update": update,
        })

    def emit_text(self, text: str) -> None:
        self._emit({
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": text},
        })

    def _handle_event(self, event: dict[str, Any]) -> None:
        kind = event.get("event")
        if kind == "init":
            conv_id = event.get("conversation_id")
            if isinstance(conv_id, str) and conv_id:
                self.conversation_id = conv_id
            self.initialized = True
            self.bridge.remember_conversation(self.session_id, self.conversation_id)
            self._settle_init_waiters(None)
            return

        if kind == "step_update":
            step = event.get("step_update")
            if isinstance(step, dict):
                self._handle_step(step)
            return

        if kind == "result":
            result = event.get("result") or {}
            status = str(result.get("status") or "")
            if status and status != "SUCCESS" and "cancel" not in status.lower():
                detail = result.get("error") or result.get("message") or "上游没有给出原因"
                self._fail(RuntimeError(f"agy 本轮失败（{status}）：{detail}"))
                return
            self._settle(None)
            return

        if kind == "error":
            detail = json.dumps(event.get("error") or event, ensure_ascii=False)[:300]
            self._fail(RuntimeError(f"agy 错误：{detail}"))

    def _handle_step(self, step: dict[str, Any]) -> None:
        index = step.get("step_index")
        step_type = step.get("step_type") or ""
        state = step.get("state") or ""

        text_delta = step.get("text_delta")
        if isinstance(text_delta, str) and text_delta:
            if step_type in ("agent_response", "agent_thought", ""):
                is_thought = step_type == "agent_thought" or "think" in str(step_type).lower()
                self._emit({
                    "sessionUpdate": "agent_thought_chunk" if is_thought else "agent_message_chunk",
                    "content": {"type": "text", "text": text_delta},
                })

        if (
            step_type in ("tool", "tool_call", "tool_use")
            or step.get("tool_name")
            or step.get("tool_info")
        ):
            info = step.get("tool_info") if isinstance(step.get("tool_info"), dict) else {}
            tool_name = str(step.get("tool_name") or info.get("name") or step.get("name") or "tool")
            tool_call_id = str(step.get("tool_call_id") or f"{self.session_id}-step-{index}")
            self.tool_names[tool_call_id] = tool_name
            is_done = state in ("DONE", "FAILED", "ERROR", "CANCELLED")
            output = info.get("output") if isinstance(info.get("output"), str) else ""
            args = info.get("parameters") or step.get("arguments") or step.get("tool_input") or {}
            update: dict[str, Any] = {
                "sessionUpdate": "tool_call_update" if is_done else "tool_call",
                "toolCallId": tool_call_id,
                "title": tool_name,
                "kind": "other",
                "status": (
                    ("completed" if state == "DONE" else "failed")
                    if is_done
                    else ("in_progress" if state in ("ACTIVE", "IN_PROGRESS") else "pending")
                ),
                "rawInput": args,
            }
            if output:
                update["rawOutput"] = output
            self._emit(update)

        usage = step.get("usage")
        if isinstance(usage, dict):
            self._emit({
                "sessionUpdate": "usage_update",
                "usage": {
                    "inputTokens": usage.get("input_tokens"),
                    "outputTokens": usage.get("output_tokens"),
                    "totalTokens": usage.get("total_tokens"),
                },
            })

    async def send(self, prompt: str, timeout_sec: float) -> None:
        if self.pending is not None and not self.pending.done():
            raise RuntimeError("上一个请求还没结束")
        child = await self.ensure()
        assert child.stdin is not None
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self.pending = future

        message: dict[str, Any] = {"content": prompt}
        if self.conversation_id:
            message["conversation_id"] = self.conversation_id
        payload = json.dumps({"event": "user", "message": message}, ensure_ascii=False) + "\n"
        try:
            child.stdin.write(payload.encode("utf-8"))
            await child.stdin.drain()
        except OSError as error:
            self._fail(RuntimeError(f"写入 agy stdin 失败：{error}"))
            raise

        try:
            await asyncio.wait_for(future, timeout=timeout_sec)
        except asyncio.TimeoutError:
            err = RuntimeError(f"agy 超时（{round(timeout_sec / 60)} 分钟）未返回")
            self._fail(err)
            raise err from None

    def _settle(self, error: Exception | None) -> None:
        future = self.pending
        if future is None or future.done():
            return
        self.pending = None
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(None)

    def _fail(self, error: Exception) -> None:
        self._settle(error)

    async def _kill_child(self) -> None:
        child = self.child
        self.child = None
        self.initialized = False
        if child is not None and child.returncode is None:
            try:
                child.kill()
            except OSError:
                pass
            try:
                await asyncio.wait_for(child.wait(), timeout=3)
            except asyncio.TimeoutError:
                pass
        for task in (self.stdout_task, self.stderr_task):
            if task is not None and not task.done():
                task.cancel()
        self.stdout_task = None
        self.stderr_task = None

    async def stop(self) -> None:
        self._settle(RuntimeError("cancelled"))
        await self._kill_child()


def _extract_prompt(blocks: list[Any]) -> str:
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, str):
            if block:
                parts.append(block)
        elif isinstance(block, dict):
            kind = block.get("type")
            if kind == "text" and block.get("text"):
                parts.append(str(block["text"]))
            elif kind == "resource_link":
                parts.append(f"[{block.get('name') or 'resource'}]({block.get('uri')})")
            elif kind == "resource" and isinstance((block.get("resource") or {}).get("text"), str):
                parts.append(block["resource"]["text"])
    return "\n".join(parts)


async def _handle_request(bridge: _BridgeState, method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "agentCapabilities": {"loadSession": True},
            "agentInfo": {
                "name": "google-antigravity",
                "version": "2.0.0",
                "title": "Google Antigravity Agent",
            },
        }

    if method in ("authenticate", "session/set_mode"):
        return {}

    if method == "session/set_config_option":
        session_id = str(params.get("sessionId") or "")
        config_id = params.get("configId")
        value = params.get("value")
        session = bridge.sessions.get(session_id)
        if not session:
            raise RuntimeError(f"Session not found: {session_id}")
        if config_id != "model":
            raise RuntimeError(f"不支持的配置项：{config_id}")
        await session.set_model(str(value or ""))
        return {"configOptions": bridge.build_config_options(session.model)}

    if method == "session/new":
        session_id = str(uuid.uuid4())
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        session = AgySession(
            bridge,
            cwd=str(params.get("cwd") or os.getcwd()),
            session_id=session_id,
            model=str(meta.get("model") or os.environ.get("ANTIGRAVITY_MODEL") or ""),
        )
        bridge.sessions[session_id] = session
        if not bridge.model_cache["list"]:
            try:
                await asyncio.wait_for(bridge.fetch_models(), timeout=15)
            except asyncio.TimeoutError:
                pass
        if not session.model:
            opts = bridge.build_config_options("")
            if opts and opts[0].get("options"):
                session.model = opts[0]["options"][0]["value"]
        if meta.get("warm") is True:
            try:
                await session.warm(30.0)
            except Exception:
                bridge.sessions.pop(session_id, None)
                await session.stop()
                raise
            bridge.remember_conversation(session_id, session.conversation_id)
        return {
            "sessionId": session_id,
            "configOptions": bridge.build_config_options(session.model),
        }

    if method == "session/load":
        session_id = str(params.get("sessionId") or "")
        if not session_id:
            raise RuntimeError("缺少会话 ID，无法接续")
        existing = bridge.sessions.get(session_id)
        if existing is not None:
            await existing.stop()
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        stored = bridge.conversation_for(session_id) or session_id
        session = AgySession(
            bridge,
            cwd=str(params.get("cwd") or os.getcwd()),
            session_id=session_id,
            model=str(meta.get("model") or os.environ.get("ANTIGRAVITY_MODEL") or ""),
            conversation_id=stored,
        )
        bridge.sessions[session_id] = session
        if meta.get("warm") is not False:
            await session.warm(30.0)
            bridge.remember_conversation(session_id, session.conversation_id)
        return {
            "sessionId": session_id,
            "configOptions": bridge.build_config_options(session.model),
        }

    if method == "session/status":
        session = bridge.sessions.get(str(params.get("sessionId") or ""))
        return {
            "warm": bool(session and session.is_running() and session.initialized),
            "conversationId": session.conversation_id if session else None,
        }

    if method == "session/close":
        session_id = str(params.get("sessionId") or "")
        session = bridge.sessions.pop(session_id, None)
        if session is not None:
            await session.stop()
        return {}

    if method == "session/prompt":
        session_id = str(params.get("sessionId") or "")
        session = bridge.sessions.get(session_id)
        if not session:
            raise RuntimeError(f"Session not found: {session_id}")
        blocks = params.get("prompt") if isinstance(params.get("prompt"), list) else []
        prompt = _extract_prompt(blocks)
        timeout_ms_raw = os.environ.get("ANTIGRAVITY_TIMEOUT_MS")
        try:
            timeout_sec = float(timeout_ms_raw) / 1000.0 if timeout_ms_raw else float(DEFAULT_TIMEOUT_SEC)
        except ValueError:
            timeout_sec = float(DEFAULT_TIMEOUT_SEC)
        try:
            await session.send(prompt, timeout_sec)
            return {"stopReason": "end_turn"}
        except Exception as error:
            message = str(error)
            if "cancelled" in message.lower():
                return {"stopReason": "cancelled"}
            try:
                session.emit_text(f"\n\n❌ {message}\n")
                return {"stopReason": "end_turn"}
            except Exception:
                raise error

    raise KeyError(f"Unknown ACP request method: {method}")


async def _serve_stdio() -> None:
    bridge = _BridgeState()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes | None] = asyncio.Queue()

    def _stdin_reader() -> None:
        try:
            while True:
                line = sys.stdin.buffer.readline()
                if not line:
                    break
                loop.call_soon_threadsafe(queue.put_nowait, line)
        except Exception:
            pass
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    reader_thread = threading.Thread(target=_stdin_reader, name="agy-acp-stdin", daemon=True)
    reader_thread.start()

    # Prefetch models on startup so dropdowns don't have to wait.
    prefetch = asyncio.create_task(bridge.fetch_models())
    active_tasks: set[asyncio.Task] = set()

    async def _dispatch(message: dict[str, Any]) -> None:
        req_id = message.get("id")
        method = message.get("method")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if not isinstance(method, str):
            return
        if req_id is None:
            # Notification
            if method == "session/cancel":
                session = bridge.sessions.get(str(params.get("sessionId") or ""))
                if session is not None:
                    await session.stop()
            return
        try:
            result = await _handle_request(bridge, method, params)
            bridge.write_message({"jsonrpc": "2.0", "id": req_id, "result": result})
        except KeyError as error:
            bridge.write_message({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": str(error)},
            })
        except Exception as error:
            bridge.write_message({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(error)},
            })

    try:
        while True:
            raw = await queue.get()
            if raw is None:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            task = asyncio.create_task(_dispatch(message))
            active_tasks.add(task)
            task.add_done_callback(active_tasks.discard)
    finally:
        if not prefetch.done():
            prefetch.cancel()
        for task in list(active_tasks):
            task.cancel()
        if active_tasks:
            await asyncio.gather(*active_tasks, return_exceptions=True)
        for session in list(bridge.sessions.values()):
            await session.stop()
        bridge.sessions.clear()


def main() -> None:
    try:
        asyncio.run(_serve_stdio())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
