#!/usr/bin/env python3
"""Validate Easel Skill metadata, links, layout, and execution contracts."""

from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / "skills" / "builtin"
ALLOWED_KEYS = {"name", "description", "layer", "metadata"}
LAYERS = {"discover", "plan", "produce", "publish", "attribute", "general"}
INTENTIONAL_NAME_MISMATCHES = {"skill-xhs-analyzer": "redbook"}
# 第三方原样引入的技能：保持与上游逐字一致，重新同步时才是一份干净的 diff，
# 因此不套用 Easel 自己的 description / metadata 写作规范。
VENDORED_SKILLS = {"agent-reach"}
# dbskill v3.2.3 imports retain upstream descriptions, dbs-handoff metadata and
# full guides. Easel already loads these unlayered skills. Enumerate the
# imports so a new native skill cannot opt out merely by choosing a dbs- name.
# Source: https://github.com/dontbesilent2025/dbskill
DBSKILL_IMPORTS = {
    "dbs", "dbs-action", "dbs-ai-check", "dbs-benchmark", "dbs-chatroom",
    "dbs-chatroom-austrian", "dbs-content", "dbs-content-risk-check",
    "dbs-content-system", "dbs-content-value", "dbs-decision", "dbs-deconstruct",
    "dbs-diagnosis", "dbs-goal", "dbs-good-question", "dbs-human-dispatch",
    "dbs-install-skill", "dbs-jtbd", "dbs-knowledge", "dbs-learning",
    "dbs-plain-writing", "dbs-report", "dbs-resonate", "dbs-restore", "dbs-save",
    "dbs-script-flow", "dbs-skill-maker", "dbs-spread", "dbs-standard-answer",
    "dbs-theory-grounding", "dbs-title-cover-intro", "dbs-update",
    "dbs-video-extract", "dbs-video-navigation", "dbs-wechat-html",
}
# Explicitly optional in dbs: read a user's local extension only if it exists.
OPTIONAL_INLINE_RESOURCES = {("dbs", "references/local.md")}
# 长文写作/生产指南：篇幅本身就是内容，200 行的预算不适用于它们。
# 逐个点名而不是放宽阈值，避免以后新技能悄悄长出几百行。
LONG_FORM_SKILLS = {
    "baicatcha",
    "dbs-ai-check",
    "dbs-benchmark",
    "dbs-content-risk-check",
    "dbs-content-system",
    "dbs-content-value",
    "dbs-resonate",
    "dbs-script-flow",
    "dbs-spread",
    "dbs-wechat-html",
}
KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):(?:\s*(.*))?$")
TRIGGER_RE = re.compile(r"当用户|触发|使用时机|适用场景|用户说|用户问|用户需要|用于")
LEGACY_OUTPUT_DIRS = {
    "ai-image", "ai-music", "ai-video", "audio-denoise", "audio-editing",
    "audio-mix", "audio-visualizer", "auto-short-video", "auto-subtitle",
    "beat-sync-video", "comment-insights", "doc-convert", "green-screen",
    "image-enhance", "meme-generator", "mindmap", "novels", "paper",
    "remove-bg", "reviews", "rss", "short-drama", "slideshow-video",
    "subtitle-translate", "tts-voiceover", "video-chapters", "video-highlights",
    "video-intro-outro", "video-reframe", "video-to-article", "voice-clone",
}
PUBLISH_SCRIPT_CONTRACTS = {
    "skills/builtin/skill-bilibili-upload/scripts/bili_upload.py": (
        "content_guard.guard_or_die", 'add_argument("--exec"',
    ),
    "skills/builtin/skill-wechat-publisher/scripts/publish.py": (
        "content_guard.guard_or_die", '"--exec"',
    ),
    "skills/builtin/skill-wechat-publisher/scripts/multi_publish.py": (
        "content_guard.guard_or_die", '"--exec"',
    ),
    "skills/builtin/skill-toutiao-publisher/scripts/toutiao_publish.py": (
        "content_guard.guard_or_die", '"--exec"',
    ),
    "skills/shared/scripts/xhs_publish.py": (
        "content_guard.guard_or_die", 'add_argument("--exec"',
    ),
    "skills/shared/scripts/douyin_publish.py": (
        "content_guard.guard_or_die", 'add_argument("--exec"',
    ),
    "skills/shared/scripts/web_publisher.py": (
        "content_guard.guard_or_die", 'add_argument("--exec"',
    ),
    "skills/shared/scripts/zhihu_answer.py": (
        "content_guard.guard_or_die", 'add_argument("--exec"',
    ),
}
OUTPUT_SCAN_SUFFIXES = {".md", ".py", ".sh"}
GENERIC_OUTPUT_DIRS = {"xhs", "test", "tmp", "temp", "demo", "output", "outputs", "result", "results"}
ROOT_OUTPUT_FILE_RE = re.compile(
    r"outputs/([^/\s`\"']+\.(?:md|json|jsonl|csv|txt|html|pdf|png|jpe?g|webp|gif|mp3|wav|mp4|mov|srt|vtt))"
)


def parse_frontmatter(path: Path) -> tuple[dict[str, str], list[str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, ["missing opening frontmatter delimiter"]
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return {}, ["missing closing frontmatter delimiter"]

    fields: dict[str, str] = {}
    errors: list[str] = []
    for line in lines[1:end]:
        if not line or line[0].isspace() or line.lstrip().startswith("#"):
            continue
        match = KEY_RE.match(line)
        if not match:
            errors.append(f"invalid top-level frontmatter line: {line!r}")
            continue
        key, value = match.groups()
        if key in fields:
            errors.append(f"duplicate frontmatter key: {key}")
        fields[key] = (value or "").strip().strip('"\'')
    return fields, errors


def read_description(path: Path) -> str:
    """Return the resolved scalar text for inline or block descriptions."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if not line.startswith("description:"):
            continue
        value = line.split(":", 1)[1].strip()
        if value not in {"", ">", ">-", "|", "|-"}:
            return value.strip('"\'')
        parts = []
        for child in lines[index + 1 :]:
            if child and not child[0].isspace():
                break
            parts.append(child.strip())
        return " ".join(part for part in parts if part)
    return ""


def validate(path: Path) -> list[str]:
    fields, errors = parse_frontmatter(path)
    folder = path.parent.name
    dbskill = folder in DBSKILL_IMPORTS
    vendored = folder in VENDORED_SKILLS
    required = {"name", "description"} if dbskill else {"name", "description", "layer"}
    missing = required - fields.keys()
    if missing:
        errors.append(f"missing required keys: {', '.join(sorted(missing))}")
    extras = fields.keys() - ALLOWED_KEYS
    if extras:
        errors.append(f"unsupported keys: {', '.join(sorted(extras))}")
    if ("layer" in fields or not dbskill) and fields.get("layer") not in LAYERS:
        errors.append(f"invalid layer: {fields.get('layer')!r}")

    description = read_description(path)
    if dbskill:
        if not 1 <= len(description) <= 1024:
            errors.append("imported skill description must contain 1..1024 characters")
    elif not vendored:
        if not 80 <= len(description) <= 300:
            errors.append(f"description length must be 80..300 characters, got {len(description)}")
        if not TRIGGER_RE.search(description):
            errors.append("description must state when the skill should trigger")

    expected_name = INTENTIONAL_NAME_MISMATCHES.get(folder, folder)
    if fields.get("name") != expected_name:
        errors.append(f"name {fields.get('name')!r} does not match expected {expected_name!r}")

    text = path.read_text(encoding="utf-8")
    if not vendored and "metadata" in fields:
        metadata = re.search(r"(?m)^metadata:\s*\n((?:[ \t]+.*\n|\n)*)", text)
        metadata_keys = set(re.findall(r"^  ([\w-]+):", metadata[1], re.M)) if metadata else set()
        allowed_metadata = {"openclaw", "dbs-handoff"} if dbskill else {"openclaw"}
        if fields["metadata"] or not metadata_keys or metadata_keys - allowed_metadata:
            errors.append(
                "unsupported skill metadata (expected openclaw runtime manifest or imported dbs-handoff)"
                if dbskill else "metadata is allowed only as a metadata.openclaw runtime manifest")
    line_count = len(text.splitlines())
    if line_count > 200 and folder not in LONG_FORM_SKILLS and not vendored and not dbskill:
        errors.append(f"SKILL.md must stay within 200 lines, got {line_count}")
    for target in re.findall(r"\[[^]]+\]\(([^)]+)\)", text):
        clean = target.split("#", 1)[0].strip()
        if not clean or clean in {"URL", "url", "{URL}"} or "://" in clean:
            continue
        if not (path.parent / clean).resolve().exists():
            errors.append(f"broken relative Markdown link: {target}")
    # Code-span references are common in OpenClaw Skills; validate those too.
    inline_resources = set(re.findall(
        r"`((?:scripts|references)/[^`\s]+)`", text
    ))
    for target in sorted(inline_resources):
        clean = target.rstrip(".,;:，。；：、）)").split("#", 1)[0]
        if (folder, clean) in OPTIONAL_INLINE_RESOURCES:
            continue
        if not any(char in clean for char in "*{}<>") and not (path.parent / clean).exists():
            errors.append(f"missing inline resource: {target}")
    legacy_outputs = {
        value for value in re.findall(r"outputs/([A-Za-z0-9_-]+)/", text)
        if value in LEGACY_OUTPUT_DIRS
    }
    if legacy_outputs:
        errors.append(
            "legacy skill-named output directories: " + ", ".join(sorted(legacy_outputs))
        )
    if "outputs/analytics" in text:
        errors.append("analytics state must use outputs/_analytics")
    if re.search(r"outputs/主题名/(?:<主题>|主题名)/", text):
        errors.append("duplicated topic output directory")
    return errors


def validate_execution_contracts() -> list[str]:
    errors = []
    for relative_path, required_markers in PUBLISH_SCRIPT_CONTRACTS.items():
        path = ROOT / relative_path
        if not path.is_file():
            errors.append(f"missing publisher script: {relative_path}")
            continue
        text = path.read_text(encoding="utf-8")
        for marker in required_markers:
            if marker not in text:
                errors.append(f"{relative_path}: missing safety marker {marker!r}")

    analyzer_docs = [
        ROOT / "skills/builtin/skill-xhs-analyzer/SKILL.md",
        ROOT / "skills/builtin/skill-xhs-analyzer/references/commands.md",
        ROOT / "skills/builtin/skill-xhs-analyzer/references/modules.md",
    ]
    forbidden = re.compile(r"redbook\s+(?:post|comment|reply|batch-reply|like|collect)\b")
    for path in analyzer_docs:
        if match := forbidden.search(path.read_text(encoding="utf-8")):
            errors.append(
                f"{path.relative_to(ROOT)}: analyzer must stay read-only; found {match.group()!r}"
            )
    return errors


def validate_output_layout_references() -> list[str]:
    """Reject examples that teach agents to create root files or generic projects."""
    errors: list[str] = []
    roots = (ROOT / "skills/builtin", ROOT / "skills/shared/scripts")
    for base in roots:
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in OUTPUT_SCAN_SUFFIXES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for match in ROOT_OUTPUT_FILE_RE.finditer(text):
                name = match.group(1)
                if not name.startswith("_"):
                    errors.append(
                        f"{path.relative_to(ROOT)}: root-level content output {match.group(0)!r}"
                    )
            for name in sorted(GENERIC_OUTPUT_DIRS):
                if re.search(rf"outputs/{re.escape(name)}/", text, re.I):
                    errors.append(
                        f"{path.relative_to(ROOT)}: generic output project directory 'outputs/{name}/'"
                    )
    return sorted(set(errors))


def main() -> int:
    skill_files = sorted(SKILLS_DIR.glob("*/SKILL.md"))
    failures = 0
    for path in skill_files:
        errors = validate(path)
        if not errors:
            continue
        failures += 1
        print(path.relative_to(ROOT))
        for error in errors:
            print(f"  - {error}")
    contract_errors = validate_execution_contracts()
    contract_errors.extend(validate_output_layout_references())
    if contract_errors:
        failures += 1
        print("execution contracts")
        for error in contract_errors:
            print(f"  - {error}")
    if failures:
        print(f"FAIL: {failures}/{len(skill_files)} skills invalid", file=sys.stderr)
        return 1
    print(f"OK: {len(skill_files)} skills and publisher execution contracts conform")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
