from scripts.validate_skills import validate


def skill(tmp_path, name, header, body="A concrete workflow."):
    path = tmp_path / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(f"---\nname: {name}\n{header}\n---\n{body}\n", encoding="utf-8")
    return path


def test_registered_import_preserves_upstream_handoff_and_full_guide(tmp_path):
    path = skill(tmp_path, "dbs-action",
                 "description: 用户需要诊断拖延时使用。\nmetadata:\n  dbs-handoff: |\n    条件 → 结果",
                 "Workflow instruction.\n" * 240)
    assert validate(path) == []


def test_native_or_unregistered_dbs_name_keeps_easel_contract(tmp_path):
    for name in ("example", "dbs-unregistered"):
        path = skill(tmp_path, name, "description: 太短", "Detail.\n" * 210)
        errors = validate(path)
        assert any("layer" in error for error in errors)
        assert any("description length" in error for error in errors)
        assert any("200 lines" in error for error in errors)


def test_import_still_rejects_broken_resources_and_empty_description(tmp_path):
    path = skill(tmp_path, "dbs-action", 'description: ""', "`scripts/missing.py`")
    errors = validate(path)
    assert any("description" in error for error in errors)
    assert "missing inline resource: scripts/missing.py" in errors


def test_import_does_not_allow_unknown_frontmatter_or_metadata(tmp_path):
    path = skill(tmp_path, "dbs-action",
                 "description: 有内容\nlayer: invalid\nunknown: value\nmetadata:\n  arbitrary: value")
    errors = validate(path)
    assert any("invalid layer" in error for error in errors)
    assert any("unsupported keys" in error for error in errors)
    assert any("unsupported skill metadata" in error for error in errors)
