"""check_raw_stream.py 必须按「当前底座」决定要不要查 gateway。

背景（2026-10-30 本机事故）：本机跑 acp（反重力/AGY），`easel gateway start`
会直接打印「无需 OpenClaw gateway」后退出，18789 永不监听。旧版自检一律先探
18789 → 必然 NOGATEWAY → 启动器弹窗报「对话会报连不上网关」，实际对话完全正常。
现在非 openclaw 底座返回 SKIP,RT=<底座>，启动器据此整段跳过 gateway。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "scripts" / "check_raw_stream.py"


def _run(runtime: str) -> str:
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT), "EASEL_AGENT_RUNTIME": runtime}
    # 不让本机残留的 EASEL_CHAT_TRANSPORT 把 runtime 改写成 api
    env.pop("EASEL_CHAT_TRANSPORT", None)
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True,
                            text=True, encoding="utf-8", errors="replace",
                            env=env, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


@pytest.mark.parametrize("runtime", ["acp", "api"])
def test_non_openclaw_runtime_skips_gateway_probe(runtime):
    """acp / api 不经过 gateway，必须直接 SKIP 并报出底座。"""
    assert _run(runtime) == f"SKIP,RT={runtime}"


def test_openclaw_runtime_still_probes_gateway():
    """openclaw 底座保持原逻辑：继续走网关探测，不能被 SKIP 短路。

    不写死 NOGATEWAY —— 本机若真起了 gateway，这里会变成 EMPTY/MISSING/OK，
    那同样是「已经去探过」的证据。
    """
    output = _run("openclaw")
    assert not output.startswith("SKIP"), output
    assert output.split(",")[0] in {"NOGATEWAY", "EMPTY", "MISSING", "OK"}, output
