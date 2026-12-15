#!/usr/bin/env python3
"""按原文匹配讲法，多模型比稿与独立审稿，采纳后再切页。"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import random
import tempfile
import uuid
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
sys.path.insert(0, str(SCRIPT_DIR))

import copy_gate  # noqa: E402
import story_editor as editor
import viral_pipeline as vp

PROJECT_ROOT = vp.ROOT
from arena_store import candidates, current_batch, project_lock, read_json, resolve, write_file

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


def ask(model: str, instruction: str, payload: dict) -> dict:
    base, key = ('', '') if model.startswith('agy/') else _load_magpie_config()
    raw, _ = _call_model(base, key, model, instruction, json.dumps(payload, ensure_ascii=False))
    result = _extract_json(raw)
    if not isinstance(result, dict):
        raise ValueError('模型未返回可读的故事对象。')
    return result


def review(model: str, payload: dict) -> dict:
    report = ask(model, editor.REVIEWER, payload)
    issues = report.get('issues')
    if (report.get('verdict') not in ('pass', 'revise') or not isinstance(issues, list)
            or not isinstance(report.get('summary'), str) or not report['summary'].strip()
            or any(not isinstance(i, dict) or not isinstance(i.get('problem'), str)
                   or any(not isinstance(i.get(k, ''), str) for k in ('where', 'quote', 'suggestion'))
                   for i in issues)):
        raise ValueError('编辑未给出完整审稿结论。')
    if any(i.get('severity') == 'block' for i in issues):
        report['verdict'] = 'revise'
    report['model'] = model
    return report


def _run_one(index: int, model: str, reviewer: str, context: dict, direction: dict) -> dict:
    start = time.monotonic()
    item = {'index': index, 'model': model, 'reviewer': reviewer, 'ok': False,
            'direction': direction, 'assigned_tag': direction['name']}
    try:
        draft = ask(model, editor.WRITER, {**context, '讲述方向': direction})
        story = draft.get('full_story')
        if not isinstance(story, str) or not story.strip():
            raise ValueError('没有收到完整正文。')
        additions = draft.get('additions') or []
        item['data'] = {'full_story': story.strip(), 'flavor': direction['name'],
                        'note': str(draft.get('note') or ''),
                        'additions': [str(x) for x in additions] if isinstance(additions, list) else [str(additions)]}
        source = context['原始素材']
        check = copy_gate.check(source, [{'narration': story}], kind=context['kind'])
        item['copy_check'] = {'passed': check['passed'], 'messages': [reason for v in check['violations']
                                                                     for reason in v['violations']]}
        item['ok'] = True
        try:
            item['review'] = review(reviewer, {'原始素材': source, '类型': context['类型'],
                                               '正文': story, '自述新增': additions})
        except Exception as error:
            item['review'] = {'model': reviewer, 'verdict': 'pending', 'issues': [],
                              'summary': '编辑未完成，待复核。' + str(error)[:160]}
    except Exception as exc:
        item['error'] = str(exc)[:360]
    item['elapsed_s'] = round(time.monotonic() - start, 1)
    return item


def _comparison(folder: Path, plan: dict) -> str:
    lines = ['# 故事比稿', '', '原文重点：' + str(plan['focus']), '']
    for match in plan['matches']:
        lines.append(f"- {match['name']} · {match['use']}（{' / '.join(match['evidence'])}）")
    if not plan['matches']:
        lines.append('自由讲述，按原事展开。')
    for row in candidates(folder):
        lines.extend(['', f"## 第 {row['index']} 稿 · {row['model']} · {row['assigned_tag']}",
                      '', '稿件 ID ' + row['candidate_id'], ''])
        if not row['ok']:
            lines.append(row['error'])
            continue
        data = row['data']
        lines.extend([data['full_story'], '', '新增：' + ('、'.join(data['additions']) or '未申报新增'),
                      '编辑：' + row['review']['summary'], *row['copy_check']['messages']])
        for issue in row['review']['issues']:
            lines.append('- ' + ' · '.join(str(issue.get(k, '')) for k in ('where', 'quote', 'problem', 'suggestion')))
    return '\n'.join(lines) + '\n'


def cmd_run(a) -> int:
    out = Path(a.dir)
    source = (out / 'source.txt').read_text(encoding='utf-8-sig').strip()
    arena = out / 'arena'
    with project_lock(arena):
        meta = read_json(arena / 'meta.json', {})
        models = [x.strip() for x in a.models.split(',') if x.strip()] if a.models else _load_configured_models()
        models = list(dict.fromkeys(models))
        if not source or not models:
            raise ValueError('请提供故事正文并选择模型。')
        manifest = read_json(out / 'manifest.json', {})
        profile = a.profile or meta.get('profile') or manifest.get('profile') or '图文故事'
        kind = a.kind or meta.get('source_type') or manifest.get('source_type') or 'external'
        note = meta.get('note', '')
        profile_text = editor.load_profile(PROJECT_ROOT, profile)
        if kind != 'fiction' and (len(editor.compact(re.sub(r'#\S+', '', source))) < 5
                                  or source.startswith(('http://', 'https://')) and ' ' not in source and '\n' not in source):
            raise ValueError('素材缺少具体事件，请补充正文。')
        planner_input = {'原始素材': source, '类型': editor.KINDS[kind], '备注': note,
                         '写法库': {k: v['fit'] for k, v in editor.METHODS.items()}}
        for model in models:
            try:
                assessment = ask(model, editor.PLANNER, planner_input)
                break
            except Exception as exc:
                print(f'素材评估暂不可用 {model}：{str(exc)[:100]}', file=sys.stderr)
        else:
            raise ValueError('已选模型均未完成素材评估，请重试。')
        plan = editor.plan_from_source(source, assessment, kind)
        plan.update(profile=profile, kind=kind, source_hash=hashlib.sha256(source.encode()).hexdigest())
        batch = uuid.uuid4().hex
        folder = arena / 'runs' / batch
        write_file(folder / 'plan.json', plan)
        write_file(arena / 'meta.json', {**meta, 'models': models, 'profile': profile, 'source_type': kind})
        write_file(arena / 'current.json', {'batch': batch})
        context = {'原始素材': source, '类型': editor.KINDS[kind], 'kind': kind, '编辑备注': note,
                   '画像': profile_text, '原文依据': plan['facts'], '情绪': plan['focus'], '未知': plan['unknowns'],
                   '相关语感与改稿记录': editor.related_samples(PROJECT_ROOT, profile, source)}
        options = editor.directions(plan, len(models))
        # 讲法随素材配对，轮换作者，模型排序不决定写法。
        random.SystemRandom().shuffle(options)
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(models)) as pool:
            jobs = [pool.submit(_run_one, idx, model, models[idx % len(models)], context, direction)
                    for idx, (model, direction) in enumerate(zip(models, options), 1)]
            for task in concurrent.futures.as_completed(jobs):
                row = task.result()
                write_file(folder / f"cand_{row['index']}_{uuid.uuid4().hex}.json", row)
                print(f"第 {row['index']} 稿 {row['model']} · {row['assigned_tag']} · {row.get('error', '完成')}")
        rows = candidates(folder)
        summary = [{k: value for k, value in row.items() if k != 'data'} for row in rows]
        compare = _comparison(folder, plan)
        for target in (folder, arena):
            write_file(target / 'summary.json', summary)
            write_file(target / 'compare.md', compare)
        print(arena / 'compare.md')
        return 0 if any(row['ok'] for row in rows) else 1


def cmd_models(_a) -> int:
    base, key = _load_magpie_config()
    ids = _list_models(base, key)
    print(f"Magpie ({base}) 当前在线模型共 {len(ids)} 个：")
    for m in ids:
        print(f"  - {m}")
    return 0


def _layout(rec: dict, plan: dict, source: str, platform: str) -> tuple[dict, dict, dict]:
    data = rec['data']
    if data.get('storyboard') and data.get('copy'):
        return data['storyboard'], data['copy'], {'verdict': 'legacy', 'summary': '历史版本，保留原分镜。'}
    units = editor.story_units(data['full_story'])
    payload = {'编号正文': dict(enumerate(units, 1)), '平台': platform,
               '画像': editor.load_profile(PROJECT_ROOT, plan['profile']), '类型': editor.KINDS[plan['kind']],
               '原文依据': plan['facts'], '标题和话题上限': vp.PLATFORMS[platform]}
    for attempt in range(2):
        layout = ask(rec['model'], editor.LAYOUT, payload)
        try:
            board, copy = editor.assemble(layout, units, plan, rec['assigned_tag'])
            break
        except (KeyError, TypeError, ValueError) as exc:
            if attempt:
                raise
            payload['上次格式问题'] = str(exc)
    report = review(rec['reviewer'], {'素材': source, '类型': payload['类型'], '已选正文': data['full_story'],
                                      '分镜': board['pages'], '配文': copy})
    return board, copy, report


def _commit(stage: Path, out: Path):
    files = [f.relative_to(stage) for f in stage.rglob('*') if f.is_file() and f.name != 'source.txt']
    files.sort(key=lambda name: name.name == 'manifest.json')
    old = {}
    moved = {}
    total = len(read_json(stage / 'pages.json')['pages'])
    archive = out / 'work' / 'previous-images' / uuid.uuid4().hex
    try:
        for image in (out / 'images').glob('page_*.png'):
            page = re.fullmatch(r'page_(\d+)\.png', image.name)
            if page and int(page[1]) > total:
                archive.mkdir(parents=True, exist_ok=True)
                os.replace(image, archive / image.name)
                moved[image] = archive / image.name
        for name in files:
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            old[name] = target.read_bytes() if target.is_file() else None
            os.replace(stage / name, target)
    except OSError:
        for image, archived in moved.items():
            os.replace(archived, image)
        for name, value in old.items():
            if value is None:
                (out / name).unlink(missing_ok=True)
            else:
                (out / name).write_bytes(value)
        raise


def cmd_pick(a) -> int:
    out = Path(a.dir)
    arena = out / 'arena'
    if not arena.is_dir():
        raise ValueError('找不到比稿记录。')
    with project_lock(arena):
        rec = resolve(arena, a.index, a.candidate_id)
        if not rec.get('ok') or not rec.get('data'):
            raise ValueError('该稿件没有可用正文。')
        folder = current_batch(arena)
        plan = read_json(folder / 'plan.json', {})
        source = (out / 'source.txt').read_text(encoding='utf-8-sig').strip()
        if plan and hashlib.sha256(source.encode()).hexdigest() != plan['source_hash']:
            raise ValueError('原始素材已变化，请按新原文重新比稿。')
        manifest = read_json(out / 'manifest.json', {})
        cid = rec['candidate_id']
        if (manifest.get('candidate_id') == cid and manifest.get('copy', {}).get('platform') == a.platform
                and all((out / name).exists() for name in ('script.md', 'pages.json', 'copy.md'))):
            print('该稿已采纳，沿用当前可编辑稿。')
            return 0
        if not a.skip_structure_gate and rec.get('review', {}).get('verdict') in ('revise', 'pending'):
            raise ValueError('该稿有待核实的编辑意见，请先查看审稿栏。')
        if not rec.get('copy_check', {}).get('passed', True):
            raise ValueError('外部素材存在长段重复，请查看审稿栏。')
        cache = folder / f'layout_{cid}_{a.platform}.json'
        if not cache.is_file():
            board, copy, report = _layout(rec, plan, source, a.platform)
            write_file(cache, {'board': board, 'copy': copy, 'review': report})
        bundle = read_json(cache)
        report = bundle['review']
        if report['verdict'] == 'revise' and not a.skip_structure_gate:
            raise ValueError('分镜待核实：' + report['summary'] + json.dumps(report['issues'], ensure_ascii=False))
        with tempfile.TemporaryDirectory(dir=out.parent, prefix='.story-') as tmp:
            stage = Path(tmp)
            write_file(stage / 'source.txt', source)
            manifest.update(candidate_id=cid, source_type=plan.get('kind', 'external'),
                            profile=plan.get('profile', '图文故事'), editor_review=report)
            manifest.pop('schedule', None)
            write_file(stage / 'manifest.json', manifest)
            sb = stage / 'work/storyboard.json'
            cp = stage / 'work/copy.json'
            write_file(sb, bundle['board'])
            write_file(cp, bundle['copy'])
            args = argparse.Namespace(dir=str(stage), json=str(sb), platform=a.platform,
                                      skip_structure_gate=a.skip_structure_gate, allow_repeat=False)
            if (out / 'pages.json').is_file():
                shutil.copyfile(out / 'pages.json', stage / 'pages.json')
            try:
                vp.cmd_storyboard(args)
                args.json = str(cp)
                vp.cmd_copy(args)
            except (ValueError, TypeError, KeyError, SystemExit):
                cache.unlink(missing_ok=True)
                raise
            for name in ('storyboard.md', 'script.md'):
                path = stage / name
                write_file(path, path.read_text(encoding='utf-8').replace('outputs/' + stage.name, 'outputs/' + out.name))
            _commit(stage, out)
        print(f"已采纳第 {a.index} 稿（{rec['model']}），{out.name}/script.md 可编辑。{report['summary']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="多模型并发比稿工具（直连本机 Magpie）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("models", help="列出本机 Magpie 当前在线模型")
    p.set_defaults(fn=cmd_models)

    p = sub.add_parser("run", help="对同一素材并发调用多个模型比稿")
    p.add_argument("--dir", required=True, help="viral_pipeline ingest 创建的产物目录")
    p.add_argument("--models", default="", help="逗号分隔的模型 ID，留空沿用工作台选择")
    p.add_argument("--profile", default="")
    p.add_argument("--kind", choices=list(editor.KINDS))
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("pick", help="采纳第 N 份方案并落盘进 baicatcha 主流程")
    p.add_argument("--dir", required=True)
    p.add_argument("--index", required=True, type=int, help="采纳方案编号（1 开始）")
    p.add_argument("--platform", default="douyin", choices=["douyin", "xiaohongshu"])
    p.add_argument("--skip-structure-gate", action="store_true")
    p.add_argument("--candidate-id", default="")
    p.set_defaults(fn=cmd_pick)

    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
