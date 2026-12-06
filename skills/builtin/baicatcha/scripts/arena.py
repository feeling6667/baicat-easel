#!/usr/bin/env python3
"""arena.py — 多模型并发比稿（同一素材同时调多个模型出故事+分镜+配文，挑最满意的进 baicatcha）。

用法：
  # 1. 并发比稿（默认 4 个本机 Magpie 模型，也可 --models 自定义）
  py -3 skills/builtin/baicatcha/scripts/arena.py run --dir outputs/viral-xxx
  py -3 skills/builtin/baicatcha/scripts/arena.py run --dir outputs/viral-xxx --models qwenwork/glm-5.4,gpt/gpt-6.2-astra,qwenwork/qwen4-max,dumate/kimi-k31

  # 2. 采纳第 N 份（1 开始），自动落盘 work/storyboard.json + work/copy.json 并跑双闸门
  py -3 skills/builtin/baicatcha/scripts/arena.py pick --dir outputs/viral-xxx --index 2

  # 3. 列出当前 Magpie 在线可用模型
  py -3 skills/builtin/baicatcha/scripts/arena.py models
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
PROJECT_ROOT = SKILL_ROOT.parents[2]
sys.path.insert(0, str(SCRIPT_DIR))

import copy_gate  # noqa: E402
import structure_gate  # noqa: E402

DEFAULT_MODELS = [
    "qwenwork/glm-5.4",
    "dumate/doubao-seed-2-0-pro",
    "qwenwork/qwen4-max",
    "auto/deepseek-v4.1-flash",
    "agy/gemini-4-neon-medium",
]

ARENA_CONFIG_PATH = PROJECT_ROOT / "outputs" / "_arena_config.json"


def _load_configured_models() -> list[str]:
    """优先读取工作台「多模型赛马」保存的模型阵容；不存在时退回 DEFAULT_MODELS。"""
    if ARENA_CONFIG_PATH.is_file():
        try:
            d = json.loads(ARENA_CONFIG_PATH.read_text(encoding="utf-8-sig"))
            ms = [str(x).strip() for x in (d.get("models") or []) if str(x).strip()]
            if ms:
                return ms
        except Exception:
            pass
    return list(DEFAULT_MODELS)

NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _load_magpie_config() -> tuple[str, str]:
    """从项目 .env 与 ~/.openclaw-easel/openclaw.json 读取本机 Magpie 地址与密钥。"""
    base = os.environ.get("EASEL_MAGPIE_BASE_URL", "").strip()
    key = os.environ.get("EASEL_MAGPIE_API_KEY", "").strip()

    env_path = PROJECT_ROOT / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k == "EASEL_MAGPIE_BASE_URL" and not base:
                base = v
            elif k == "EASEL_MAGPIE_API_KEY" and not key:
                key = v

    oc_path = Path.home() / ".openclaw-easel" / "openclaw.json"
    if oc_path.is_file() and (not base or not key):
        try:
            d = json.loads(oc_path.read_text(encoding="utf-8"))
            mp = d.get("models", {}).get("providers", {}).get("magpie", {})
            if not base:
                base = str(mp.get("baseUrl", "")).strip()
            if not key:
                key = str(mp.get("apiKey", "")).strip()
        except Exception:
            pass

    return (base or "http://127.0.0.1:3425/v1").rstrip("/"), key


def _list_models(base: str, key: str) -> list[str]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    req = urllib.request.Request(f"{base}/models", headers=headers)
    with NO_PROXY_OPENER.open(req, timeout=10) as r:
        data = json.loads(r.read().decode("utf-8"))
    return [str(m.get("id", "")) for m in data.get("data", []) if m.get("id")]


def _extract_responses_text(resp: dict) -> str:
    if isinstance(resp.get("output_text"), str) and resp["output_text"].strip():
        return resp["output_text"]
    chunks: list[str] = []
    for item in resp.get("output") or []:
        if not isinstance(item, dict):
            continue
        for c in item.get("content") or []:
            if isinstance(c, dict) and isinstance(c.get("text"), str):
                chunks.append(c["text"])
    return "\n".join(chunks)


def _call_agy(model_name: str, system_prompt: str, user_prompt: str, timeout: int = 180) -> tuple[str, str]:
    """调用本机 Antigravity CLI (agy.exe) 底座模型（如 agy/gemini-4-neon-medium）。"""
    agy = shutil.which("agy") or str(Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe")
    if not Path(agy).is_file():
        raise RuntimeError(f"未找到 agy.exe：{agy}")
    combined = (
        "【硬性运行约束】本轮为纯文本单轮生成比稿：严禁调用任何工具、严禁读写文件、严禁输出技能说明或任何解释文字，"
        "直接且仅输出一个合法的 JSON 对象。\n\n"
        f"{system_prompt}\n\n{user_prompt}"
    )
    r = subprocess.run(
        [
            agy,
            "--disable-slash-commands",
            "--output-format", "text",
            "--model", model_name,
            "--print-timeout", f"{timeout}s",
            "-p", combined,
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout + 20,
    )
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip()[:240]
        raise RuntimeError(f"agy exit={r.returncode}: {err}")
    out = (r.stdout or "").strip()
    if not out:
        raise RuntimeError("agy 返回空输出")
    return out, f"agy-cli({model_name})"


def _call_model(base: str, key: str, model: str, system_prompt: str, user_prompt: str,
                timeout: int = 180) -> tuple[str, str]:
    """调用单个模型：agy/ 前缀走本机 agy.exe；其余走 Magpie（优先 /chat/completions，回退 /responses）。"""
    if model.startswith("agy/"):
        return _call_agy(model.split("/", 1)[1], system_prompt, user_prompt, timeout=timeout)

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    # 1) chat/completions
    chat_body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.85,
        "max_tokens": 16384,
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(chat_body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
    )
    try:
        with NO_PROXY_OPENER.open(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        msg = (d.get("choices") or [{}])[0].get("message") or {}
        text = str(msg.get("content") or "").strip()
        if text:
            return text, "chat/completions"
    except urllib.error.HTTPError as e:
        if e.code not in (400, 403, 404, 405, 422):
            body = e.read().decode("utf-8", errors="ignore")[:240]
            raise RuntimeError(f"HTTP {e.code} (chat/completions): {body}") from e
    except Exception as e:
        # 网络/超时类直接抛出，不盲目二次等超时
        if "timed out" in str(e).lower():
            raise

    # 2) fallback: responses API（如 gpt-6.x / codex 通道）
    resp_body = {
        "model": model,
        "instructions": system_prompt,
        "input": user_prompt,
        "max_output_tokens": 16384,
    }
    req2 = urllib.request.Request(
        f"{base}/responses",
        data=json.dumps(resp_body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
    )
    try:
        with NO_PROXY_OPENER.open(req2, timeout=timeout) as r2:
            d2 = json.loads(r2.read().decode("utf-8"))
        text2 = _extract_responses_text(d2).strip()
        if not text2:
            raise RuntimeError(f"responses 返回空文本: {str(d2)[:200]}")
        return text2, "responses"
    except urllib.error.HTTPError as e2:
        body2 = e2.read().decode("utf-8", errors="ignore")[:240]
        raise RuntimeError(f"HTTP {e2.code} (responses): {body2}") from e2


def _extract_json(raw: str) -> dict:
    """从模型输出中稳健提取 JSON 对象（允许带 ```json 代码块或前后说明）。"""
    s = raw.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, flags=re.S)
    if m:
        s = m.group(1)
    else:
        i, j = s.find("{"), s.rfind("}")
        if i != -1 and j > i:
            s = s[i:j + 1]
    return json.loads(s)


def _recent_tags(out_dir: Path, lookback: int = 2) -> list[str]:
    siblings = sorted(
        (p for p in out_dir.parent.glob("viral-*/manifest.json")
         if p.parent.resolve() != out_dir.resolve()),
        key=lambda p: p.stat().st_mtime, reverse=True,
    )[:lookback]
    tags: list[str] = []
    for p in siblings:
        try:
            t = str(json.loads(p.read_text(encoding="utf-8-sig")).get("structure_tag", "")).strip().upper()
            if t:
                tags.append(t)
        except Exception:
            pass
    return tags


def _build_prompts(source: str, assigned_tag: str, recent_tags: list[str]) -> tuple[str, str]:
    examples_p = SKILL_ROOT / "references" / "story-examples.md"
    anti_p = PROJECT_ROOT / "profiles" / "图文故事" / "anti-template.md"
    examples = examples_p.read_text(encoding="utf-8", errors="ignore") if examples_p.is_file() else ""
    anti = anti_p.read_text(encoding="utf-8", errors="ignore") if anti_p.is_file() else ""

    system_prompt = f"""你是一名顶尖的抖音彩铅手绘图文故事作者。
你必须严格遵守以下标杆味型与反套路红线，且最终**只输出一个合法 JSON 对象**（不要输出任何多余解释）：

=== 标杆味型库 ===
{examples}

=== 反套路与黑名单清单 ===
{anti}

=== 硬性排版红线 ===
1. 先一口气写出 300-500 字连贯第一人称大白话完整故事（放入 full_story），再按呼吸感切成 10-16 页分镜（pages）。
2. P1 封面旁白（narration）控制在 25-35 字以内，一秒看清冲突。
3. 人物开口说的话一律只放进 dialogues 嘴边气泡框，顶部 narration 绝不重复写引号台词。
4. 严禁照抄原素材超过 14 字的连续整句，换顺口自然的大白话叙述。
5. 严禁凭空编造原素材没有的童年闪回、强行反转或治愈结局；绝不出现任何黑名单词（抱抱小时候、重养、和解、释怀、底气、犯不着、都过去了、原谅、爱自己等）和“不是A而是B / 不是……只是……”反衬式重构。
6. 配文（copy.body）与图分工：图已经演完的故事细节配文不再复述，配文写 200-400 字、分短段、严格按指定结构标签 {assigned_tag} 写，留开口位、不喊“评论区聊聊”。title 必须带 1-2 个 emoji 且 ≤30 字，tags 3-5 个。
"""

    avoid_note = f"（最近 2 篇已用过：{'、'.join(recent_tags)}，已为你避开）" if recent_tags else ""
    user_prompt = f"""请把下面这份原始素材二创成一套抖音彩铅图文故事（本场分配给你的配文结构标签是 **{assigned_tag}** {avoid_note}）：

【原始素材】
{source}

请严格按以下 JSON 结构返回（只输出 JSON）：
{{
  "flavor": "选用的味型名称（5 种味型之一）",
  "opening_style": "选用的开头方式（最狠现场倒叙 / 平静日常顺叙 / 小物件切入）",
  "full_story": "300-500字第一人称大白话连贯完整故事稿",
  "storyboard": {{
    "topic": "一句话主题",
    "structure_tag": "{assigned_tag}",
    "source_summary": "50字内原文摘要",
    "analysis": {{"素材依据": "...", "选定味型": "..."}},
    "rewrite": {{"本篇选择": "..."}},
    "characters": [
      {{"name": "角色名", "role": "身份年龄", "look_zh": "中文固定外观", "look_en": "English fixed look"}}
    ],
    "theme_color": "米白纸底 + 配色基调",
    "pages": [
      {{
        "kind": "cover",
        "cast": ["角色名"],
        "title": "页标题",
        "lines": [],
        "visual_zh": "具体彩铅画面描述",
        "visual_en": "English illustration scene",
        "narration": "顶部旁白（P1 限 25-35 字，不含引号台词）",
        "dialogues": [{{"speaker": "角色名", "text": "嘴边气泡台词"}}],
        "theme_color": "#FFFDF8"
      }}
    ]
  }},
  "copy": {{
    "structure_tag": "{assigned_tag}",
    "title": "带1-2个emoji的抖音标题（≤30字）",
    "body": "200-400字分段配文（按 {assigned_tag} 写，不复述图内细节，零黑名单，零反衬式重构）",
    "tags": ["话题1", "话题2", "话题3", "话题4"],
    "note": "一句话说明本版亮点"
  }}
}}"""
    return system_prompt, user_prompt


def _run_one(idx: int, model: str, base: str, key: str, out_dir: Path, source: str,
             assigned_tag: str, recent_tags: list[str]) -> dict:
    t0 = time.time()
    sys_p, usr_p = _build_prompts(source, assigned_tag, recent_tags)
    res: dict = {
        "index": idx,
        "model": model,
        "assigned_tag": assigned_tag,
        "ok": False,
        "elapsed_s": 0.0,
        "endpoint": "",
        "error": "",
    }
    try:
        raw, ep = _call_model(base, key, model, sys_p, usr_p)
        res["endpoint"] = ep
        parsed = _extract_json(raw)
        sb = parsed.get("storyboard") or {}
        cp = parsed.get("copy") or {}
        pages = sb.get("pages") or []
        if not pages or not cp.get("body"):
            raise ValueError("返回的 JSON 缺少 storyboard.pages 或 copy.body")

        tag = str(sb.get("structure_tag") or assigned_tag).strip().upper()
        sb["structure_tag"] = tag
        cp["structure_tag"] = tag

        # 自动跑两道机械闸门体检（只记报告，不中断其他模型）
        cg = copy_gate.check(source, pages)
        body = str(cp.get("body", "")).strip()
        paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        opening = paras[0] if paras else body
        sg_sb = structure_gate.check(out_dir, tag, pages=pages)
        sg_cp = structure_gate.check(out_dir, tag, ending_text=body, opening_text=opening)

        # 额外检查 P1 字数与旁白引号对白泄漏
        p1_len = len(re.sub(r"\s", "", str(pages[0].get("narration", ""))))
        quote_leak = [i + 1 for i, pg in enumerate(pages)
                      if any(q in str(pg.get("narration", "")) for q in ("“", "「", '"'))]

        res.update({
            "ok": True,
            "data": parsed,
            "gates": {
                "copy_gate_passed": cg["passed"],
                "copy_gate_violations": len(cg.get("violations") or []),
                "structure_sb_passed": sg_sb["passed"],
                "structure_cp_passed": sg_cp["passed"],
                "structure_violations": (sg_sb.get("violations") or []) + (sg_cp.get("violations") or []),
                "p1_chars": p1_len,
                "quote_leak_pages": quote_leak,
            },
        })
    except Exception as e:
        res["error"] = str(e)
    res["elapsed_s"] = round(time.time() - t0, 1)
    return res


def _write_compare_md(arena_dir: Path, results: list[dict]) -> Path:
    lines = ["# 多模型比稿对比表", ""]
    lines.append("| 编号 | 模型 | 耗时 | 结构 | 页数 | 查重闸门 | 反套路闸门 | P1字数 | 备注 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for r in results:
        if not r["ok"]:
            lines.append(f"| #{r['index']} | `{r['model']}` | {r['elapsed_s']}s | {r['assigned_tag']} | - | ❌ | ❌ | - | 失败：{r['error'][:60]} |")
            continue
        g = r["gates"]
        d = r["data"]
        pages = d["storyboard"]["pages"]
        cg_icon = "✅" if g["copy_gate_passed"] else f"❌({g['copy_gate_violations']})"
        sg_ok = g["structure_sb_passed"] and g["structure_cp_passed"]
        sg_icon = "✅" if sg_ok else "❌"
        leak = f"旁白含引号P{g['quote_leak_pages']}" if g["quote_leak_pages"] else "干净"
        lines.append(
            f"| #{r['index']} | `{r['model']}` | {r['elapsed_s']}s | {d['storyboard']['structure_tag']} "
            f"| {len(pages)}页 | {cg_icon} | {sg_icon} | {g['p1_chars']}字 | {d.get('flavor', '')} · {leak} |"
        )
    lines.append("")

    for r in results:
        lines.append(f"---")
        lines.append(f"## 方案 #{r['index']} · `{r['model']}`（{r['elapsed_s']}s）")
        if not r["ok"]:
            lines.append(f"> ❌ 调用失败：`{r['error']}`")
            lines.append("")
            continue
        d = r["data"]
        g = r["gates"]
        sb = d["storyboard"]
        cp = d["copy"]
        pages = sb["pages"]
        lines.append(f"- **味型 / 开头 / 配文体**：{d.get('flavor', '—')} / {d.get('opening_style', '—')} / `{sb['structure_tag']}`")
        if g["structure_violations"]:
            lines.append(f"- **闸门提示**：`{json.dumps(g['structure_violations'], ensure_ascii=False)}`")
        lines.append("")
        lines.append("### 整篇故事稿")
        lines.append(d.get("full_story", "（无）"))
        lines.append("")
        lines.append("### 逐页分镜速览（顶部旁白 + 嘴边气泡）")
        for i, pg in enumerate(pages, 1):
            dlgs = " / ".join(f"{x.get('speaker','')}：「{x.get('text','')}」" for x in (pg.get("dialogues") or []))
            tail = f" ｜ 气泡：{dlgs}" if dlgs else ""
            lines.append(f"{i}. **P{i}**：{pg.get('narration', '')}{tail}")
        lines.append("")
        lines.append("### 抖音配文")
        lines.append(f"**{cp.get('title', '')}**")
        lines.append("")
        lines.append(cp.get("body", ""))
        lines.append("")
        lines.append(" ".join(f"#{t.lstrip('#')}" for t in (cp.get("tags") or [])))
        lines.append("")

    out_p = arena_dir / "compare.md"
    out_p.write_text("\n".join(lines), encoding="utf-8")
    return out_p


def cmd_models(_a) -> int:
    base, key = _load_magpie_config()
    ids = _list_models(base, key)
    print(f"Magpie ({base}) 当前在线模型共 {len(ids)} 个：")
    for m in ids:
        print(f"  - {m}")
    return 0


def cmd_run(a) -> int:
    out_dir = Path(a.dir)
    src_p = out_dir / "source.txt"
    if not src_p.is_file():
        print(f"ERROR: 找不到素材文件 {src_p}（请先执行 viral_pipeline.py ingest）", file=sys.stderr)
        return 2
    source = src_p.read_text(encoding="utf-8-sig").strip()
    base, key = _load_magpie_config()

    models = [m.strip() for m in a.models.split(",") if m.strip()] if a.models else _load_configured_models()
    recent = _recent_tags(out_dir, lookback=2)
    pool = [t for t in ("V2", "V3", "V4", "V6", "V5", "V1") if t not in recent] or ["V2", "V3", "V4", "V6"]
    assigned = [pool[i % len(pool)] for i in range(len(models))]

    arena_dir = out_dir / "arena"
    arena_dir.mkdir(parents=True, exist_ok=True)
    print(f"[arena] 开始并发比稿：{len(models)} 个模型同时运行（避开近期结构：{recent or '无'}）")
    for i, (m, t) in enumerate(zip(models, assigned), 1):
        print(f"  #{i} {m}  -> 分配结构 {t}")

    results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(models)) as ex:
        futs = [
            ex.submit(_run_one, i, m, base, key, out_dir, source, t, recent)
            for i, (m, t) in enumerate(zip(models, assigned), 1)
        ]
        for f in concurrent.futures.as_completed(futs):
            r = f.result()
            results.append(r)
            safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", r["model"])
            (arena_dir / f"cand_{r['index']}_{safe}.json").write_text(
                json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            status = "OK" if r["ok"] else f"FAIL: {r['error'][:80]}"
            print(f"  [完成] #{r['index']} {r['model']} ({r['elapsed_s']}s) -> {status}")

    results.sort(key=lambda x: x["index"])
    (arena_dir / "summary.json").write_text(
        json.dumps([{k: v for k, v in r.items() if k != "data"} for r in results], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    cmp_p = _write_compare_md(arena_dir, results)
    ok_cnt = sum(1 for r in results if r["ok"])
    print(f"\n[arena] 比稿完成：{ok_cnt}/{len(results)} 个模型成功 -> {cmp_p}")
    return 0 if ok_cnt > 0 else 1


def cmd_pick(a) -> int:
    out_dir = Path(a.dir)
    arena_dir = out_dir / "arena"
    matches = sorted(arena_dir.glob(f"cand_{a.index}_*.json"))
    if not matches:
        print(f"ERROR: 找不到方案 #{a.index}（请检查 {arena_dir}）", file=sys.stderr)
        return 2
    rec = json.loads(matches[0].read_text(encoding="utf-8"))
    if not rec.get("ok") or not rec.get("data"):
        print(f"ERROR: 方案 #{a.index} 本身生成失败，无法采纳", file=sys.stderr)
        return 2

    work_dir = out_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    sb_p = work_dir / "storyboard.json"
    cp_p = work_dir / "copy.json"
    sb_p.write_text(json.dumps(rec["data"]["storyboard"], ensure_ascii=False, indent=2), encoding="utf-8")
    cp_p.write_text(json.dumps(rec["data"]["copy"], ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[arena] 已采纳方案 #{a.index}（{rec['model']}），开始走 baicatcha 落盘与双闸门校验...")

    vp = SCRIPT_DIR / "viral_pipeline.py"
    extra = ["--skip-structure-gate"] if a.skip_structure_gate else []
    r1 = subprocess.run([sys.executable, str(vp), "storyboard", "--dir", str(out_dir), "--json", str(sb_p)] + extra)
    if r1.returncode != 0:
        return r1.returncode
    r2 = subprocess.run([sys.executable, str(vp), "copy", "--dir", str(out_dir), "--json", str(cp_p), "--platform", a.platform] + extra)
    return r2.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="多模型并发比稿工具（直连本机 Magpie）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("models", help="列出本机 Magpie 当前在线模型")
    p.set_defaults(fn=cmd_models)

    p = sub.add_parser("run", help="对同一素材并发调用多个模型比稿")
    p.add_argument("--dir", required=True, help="viral_pipeline ingest 创建的产物目录")
    p.add_argument("--models", default="", help="逗号分隔的模型 ID，留空用默认 4 模型")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("pick", help="采纳第 N 份方案并落盘进 baicatcha 主流程")
    p.add_argument("--dir", required=True)
    p.add_argument("--index", required=True, type=int, help="采纳方案编号（1 开始）")
    p.add_argument("--platform", default="douyin", choices=["douyin", "xiaohongshu"])
    p.add_argument("--skip-structure-gate", action="store_true")
    p.set_defaults(fn=cmd_pick)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
