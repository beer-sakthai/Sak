"""Tests for skill discovery and parsing logic in sakthai.skills."""

from __future__ import annotations

from pathlib import Path

import pytest

from sakthai.skills import (
    SkillParseError,
    _as_str_list,
    collect_skills,
    find_skill,
    list_skills,
    parse_skill,
    render_skills_prompt_block,
    validate_skills,
)


def test_as_str_list() -> None:
    assert _as_str_list(["a", 1, None]) == ["a", "1", "None"]
    assert _as_str_list("not a list") == []
    assert _as_str_list(None) == []
    assert _as_str_list([]) == []


def test_parse_skill_happy_path(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    content = """---
name: test-skill
category: testing
description: A test skill
version: 1.2.3
platforms: [linux, macos]
metadata:
  sakthai:
    tags: [test, unit]
    related_skills: [other-skill]
---

# Skill Body
This is the body of the skill.
"""
    skill_md.write_text(content, encoding="utf-8")

    info = parse_skill(skill_md)
    assert info.name == "test-skill"
    assert info.path == skill_md
    assert info.category == "testing"
    assert info.description == "A test skill"
    assert info.version == "1.2.3"
    assert info.platforms == ["linux", "macos"]
    assert info.tags == ["test", "unit"]
    assert info.related_skills == ["other-skill"]
    assert info.body == "# Skill Body\nThis is the body of the skill."


@pytest.mark.parametrize(
    ("frontmatter", "tags", "related"),
    [
        # Skills written for the Hermes runtime keep their metadata under metadata.hermes.
        (
            "metadata:\n  hermes:\n    tags: [hf, hub]\n    related_skills: [x]\n",
            ["hf", "hub"],
            ["x"],
        ),
        # Older skills put it at the top level.
        ("tags: [flat]\nrelated_skills: [y]\n", ["flat"], ["y"]),
        # metadata.sakthai wins over both; each field falls back on its own.
        (
            "tags: [flat]\nrelated_skills: [y]\n"
            "metadata:\n  sakthai:\n    tags: [ours]\n  hermes:\n    tags: [theirs]\n",
            ["ours"],
            ["y"],
        ),
        # A non-mapping metadata value is ignored rather than crashing the parse.
        ("metadata: just text\ntags: [flat]\n", ["flat"], []),
    ],
)
def test_parse_skill_finds_tags_outside_metadata_sakthai(
    tmp_path: Path, frontmatter: str, tags: list[str], related: list[str]
) -> None:
    """75 skills on disk keep tags where the parser once never looked."""
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(f"---\nname: legacy\n{frontmatter}---\nBody\n", encoding="utf-8")

    info = parse_skill(skill_md)

    assert info.tags == tags
    assert info.related_skills == related


def test_parse_skill_minimal(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    content = """---
name: minimal
---
Body content
"""
    skill_md.write_text(content, encoding="utf-8")

    info = parse_skill(skill_md)
    assert info.name == "minimal"
    assert info.body == "Body content"
    assert info.category is None
    assert info.tags == []


def test_parse_skill_no_frontmatter(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text("Just some text, no frontmatter delimiters.", encoding="utf-8")

    with pytest.raises(SkillParseError, match="no YAML frontmatter found"):
        parse_skill(skill_md)


def test_parse_skill_invalid_yaml(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text("---\ninvalid: yaml: :\n---\nbody", encoding="utf-8")

    with pytest.raises(SkillParseError, match="invalid YAML"):
        parse_skill(skill_md)


def test_parse_skill_yaml_error_mocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import yaml

    from sakthai.skills import _load_skill_file

    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text("---\nname: mock-test\n---\nbody", encoding="utf-8")

    _load_skill_file.cache_clear()

    def mock_safe_load(*args, **kwargs):
        raise yaml.YAMLError("Mocked YAML load error")

    monkeypatch.setattr(yaml, "safe_load", mock_safe_load)

    with pytest.raises(SkillParseError, match="invalid YAML — Mocked YAML load error"):
        parse_skill(skill_md)

    _load_skill_file.cache_clear()


def test_parse_skill_not_a_dict(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text("---\n- just a list\n---\nbody", encoding="utf-8")

    with pytest.raises(SkillParseError, match="empty or non-mapping frontmatter"):
        parse_skill(skill_md)


def test_parse_skill_missing_name(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text("---\ncategory: oops\n---\nbody", encoding="utf-8")

    with pytest.raises(SkillParseError, match="missing required field: name"):
        parse_skill(skill_md)


def test_parse_skill_empty_name(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text("---\nname: ''\n---\nbody", encoding="utf-8")

    with pytest.raises(SkillParseError, match="missing required field: name"):
        parse_skill(skill_md)


def test_list_skills(tmp_path: Path) -> None:
    (tmp_path / "skill1").mkdir()
    (tmp_path / "skill1" / "SKILL.md").write_text("---\nname: s1\n---\nb1", encoding="utf-8")
    (tmp_path / "skill2").mkdir()
    (tmp_path / "skill2" / "SKILL.md").write_text("---\nname: s2\n---\nb2", encoding="utf-8")
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "SKILL.md").write_text("no frontmatter", encoding="utf-8")
    (tmp_path / "not-a-dir").write_text("just a file", encoding="utf-8")

    skills = list_skills(tmp_path)
    assert len(skills) == 2
    assert [s.name for s in skills] == ["s1", "s2"]


def test_validate_skills(tmp_path: Path) -> None:
    (tmp_path / "good").mkdir()
    (tmp_path / "good" / "SKILL.md").write_text("---\nname: good\n---\nbody", encoding="utf-8")
    (tmp_path / "missing").mkdir()
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "SKILL.md").write_text("---\nname: ''\n---\nbody", encoding="utf-8")

    errors = validate_skills(tmp_path)
    assert len(errors) == 2
    # Convert paths to relative for easier assertion
    err_map = {p.name: msg for p, msg in errors}
    assert err_map["missing"] == "missing SKILL.md"
    assert err_map["SKILL.md"] == "missing required field: name"


def test_collect_skills_recursive(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "cat1").mkdir()
    (root / "cat1" / "skill-a").mkdir()
    (root / "cat1" / "skill-a" / "SKILL.md").write_text(
        "---\nname: skill-a\n---\nbody", encoding="utf-8"
    )

    (root / "cat2").mkdir()
    (root / "cat2" / "sub").mkdir()
    (root / "cat2" / "sub" / "skill-b").mkdir()
    (root / "cat2" / "sub" / "skill-b" / "SKILL.md").write_text(
        "---\nname: skill-b\n---\nbody", encoding="utf-8"
    )

    # Prefix-based category
    (root / "sakthai-coding-test").mkdir()
    (root / "sakthai-coding-test" / "SKILL.md").write_text(
        "---\nname: sakthai-coding-test\n---\nbody", encoding="utf-8"
    )

    skills = collect_skills(root)
    assert len(skills) == 3

    s_map = {s.name: s for s in skills}
    assert s_map["skill-a"].category == "cat1"
    assert s_map["skill-b"].category == "cat2"
    assert s_map["sakthai-coding-test"].category == "coding"


def test_collect_skills_skips_dotdirs(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()

    (root / ".archive" / "skill-archived").mkdir(parents=True)
    (root / ".archive" / "skill-archived" / "SKILL.md").write_text(
        "---\nname: skill-archived\n---\nbody", encoding="utf-8"
    )
    (root / "skill-live").mkdir()
    (root / "skill-live" / "SKILL.md").write_text(
        "---\nname: skill-live\n---\nbody", encoding="utf-8"
    )

    skills = collect_skills(root)
    names = {s.name for s in skills}
    assert names == {"skill-live"}


def test_collect_skills_dedupes_by_name_across_paths(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()

    (root / "skill-flat").mkdir()
    (root / "skill-flat" / "SKILL.md").write_text(
        "---\nname: skill-flat\n---\nflat body", encoding="utf-8"
    )
    (root / "nested" / "skill-flat").mkdir(parents=True)
    (root / "nested" / "skill-flat" / "SKILL.md").write_text(
        "---\nname: skill-flat\n---\nnested body", encoding="utf-8"
    )

    skills = collect_skills(root)
    matches = [s for s in skills if s.name == "skill-flat"]
    assert len(matches) == 1


def test_find_skill(tmp_path: Path) -> None:
    (tmp_path / "s1").mkdir()
    (tmp_path / "s1" / "SKILL.md").write_text("---\nname: found-me\n---\nbody", encoding="utf-8")

    assert find_skill("found-me", tmp_path) is not None
    assert find_skill("missing", tmp_path) is None


def test_render_skills_prompt_block_empty() -> None:

    assert render_skills_prompt_block([]) == ""


def test_render_skills_prompt_block_missing(tmp_path: Path) -> None:

    assert render_skills_prompt_block(["missing"], roots=[tmp_path]) == ""


def test_render_skills_prompt_block_success(tmp_path: Path) -> None:

    (tmp_path / "skill1").mkdir()
    (tmp_path / "skill1" / "SKILL.md").write_text(
        "---\nname: skill1\ndescription: Desc 1\n---\nBody 1", encoding="utf-8"
    )
    (tmp_path / "skill2").mkdir()
    (tmp_path / "skill2" / "SKILL.md").write_text(
        "---\nname: skill2\n---\nBody 2", encoding="utf-8"
    )
    (tmp_path / "skill3").mkdir()
    (tmp_path / "skill3" / "SKILL.md").write_text(
        "---\nname: skill3\ndescription: Desc 3\n---\n", encoding="utf-8"
    )

    rendered = render_skills_prompt_block(
        ["skill1", "skill2", "skill3", "missing"], roots=[tmp_path]
    )

    expected = (
        "## Active skills\n\n"
        "### skill1 — Desc 1\n\n"
        "Body 1\n\n"
        "### skill2\n\n"
        "Body 2\n\n"
        "### skill3 — Desc 3"
    )
    assert rendered == expected


# ---------------------------------------------------------------------------
# Naming convention: strip_known_prefix / target_skill_name / naming_violations
# ---------------------------------------------------------------------------


def _write_skill(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    md = folder / "SKILL.md"
    md.write_text(f"---\nname: {name}\n---\nBody\n", encoding="utf-8")
    return md


def test_strip_known_prefix() -> None:
    from sakthai.skills import strip_known_prefix

    assert strip_known_prefix("Sak-foo") == "foo"
    assert strip_known_prefix("SakThai-foo") == "foo"
    assert strip_known_prefix("sakthai-foo") == "foo"  # legacy
    assert strip_known_prefix("foo") == "foo"  # no prefix
    # Only one leading prefix is stripped.
    assert strip_known_prefix("Sak-SakThai-foo") == "SakThai-foo"


def test_target_skill_name_is_idempotent() -> None:
    from sakthai.skills import target_skill_name

    assert target_skill_name("foo", "SakThai-") == "SakThai-foo"
    assert target_skill_name("sakthai-foo", "SakThai-") == "SakThai-foo"  # legacy retargeted
    assert target_skill_name("SakThai-foo", "SakThai-") == "SakThai-foo"  # already correct
    assert target_skill_name("Sak-foo", "SakKing-") == "SakKing-foo"  # cross-layer retarget


def test_naming_violations_flags_prefix_folder_and_length(tmp_path: Path) -> None:
    from sakthai.skills import naming_violations

    _write_skill(tmp_path / "Sak-good", "Sak-good")  # clean
    _write_skill(tmp_path / "bad-prefix", "bad-prefix")  # missing prefix
    _write_skill(tmp_path / "Sak-mismatch", "Sak-other")  # name != folder
    long_name = "Sak-" + "x" * 70
    _write_skill(tmp_path / long_name, long_name)  # too long

    violations = dict(
        (p.parent.name, reason) for p, reason in naming_violations(tmp_path, prefix="Sak-")
    )
    assert "Sak-good" not in violations
    assert "missing required prefix 'Sak-'" in violations["bad-prefix"]
    assert "!= folder" in violations["Sak-mismatch"]
    assert "exceeds 64 chars" in violations[long_name]


def test_naming_violations_flags_a_name_windows_cannot_check_out(tmp_path: Path) -> None:
    from sakthai.skills import naming_violations

    for name in ("SakSee-stitch::react-native", "SakSee-stitch-react-native"):
        _write_skill(tmp_path / name, name)

    violations = [
        (p.parent.name, reason) for p, reason in naming_violations(tmp_path, prefix="SakSee-")
    ]
    assert violations == [
        ("SakSee-stitch::react-native", "name may use only letters, digits and hyphens")
    ]


def test_naming_violations_missing_root_is_empty(tmp_path: Path) -> None:
    from sakthai.skills import naming_violations

    assert naming_violations(tmp_path / "nope", prefix="Sak-") == []


def test_naming_violations_skips_unparseable_skill(tmp_path: Path) -> None:
    from sakthai.skills import naming_violations

    # A SKILL.md with no YAML frontmatter is a parse error, not a naming issue:
    # naming_violations must skip it (validate_tree owns parse errors), while
    # still reporting the genuine naming violation alongside it.
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "SKILL.md").write_text("no frontmatter here\n", encoding="utf-8")
    _write_skill(tmp_path / "bad-prefix", "bad-prefix")

    violations = dict(
        (p.parent.name, reason) for p, reason in naming_violations(tmp_path, prefix="Sak-")
    )
    assert "broken" not in violations
    assert "bad-prefix" in violations


def test_build_catalog(tmp_path: Path) -> None:
    from sakthai.skills import build_catalog

    root = tmp_path / "skills"
    _write_skill(root / "Sak-skill-1", "Sak-skill-1")
    _write_skill(root / "Sak-skill-2", "Sak-skill-2")

    catalog = build_catalog(root)
    assert len(catalog) > 0
    assert any(c["category"] == "general" for c in catalog)
    skills = [s["name"] for c in catalog for s in c["skills"]]
    assert "Sak-skill-1" in skills
    assert "Sak-skill-2" in skills


def test_render_skills_progressive_summary(tmp_path: Path) -> None:
    from sakthai.skills import render_skills_progressive_summary

    root = tmp_path / "skills"
    _write_skill(root / "Sak-skill-1", "Sak-skill-1")

    summary = render_skills_progressive_summary(["Sak-skill-1"], roots=[root])
    assert "Sak-skill-1" in summary
    assert "Skill" in summary or "Name" in summary


def test_validate_tree(tmp_path: Path) -> None:
    from sakthai.skills import validate_tree

    root = tmp_path / "skills"
    _write_skill(root / "Sak-valid", "Sak-valid")
    broken = root / "Sak-broken"
    broken.mkdir(parents=True)
    (broken / "SKILL.md").write_text("invalid YAML: [", encoding="utf-8")

    errors = validate_tree(root)
    assert len(errors) == 1
    assert "Sak-broken" in str(errors[0][0])


def test_category_for_sakthai_prefix_without_sub_hyphen(tmp_path: Path) -> None:
    from sakthai.skills import collect_skills

    root = tmp_path / "skills"
    _write_skill(root / "sakthai-solo", "sakthai-solo")
    skills = collect_skills(root)
    assert len(skills) == 1
    assert skills[0].category == "general"


def test_default_skill_roots_handles_missing_agents_dir_and_persona_extensions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sakthai.skills as skills_mod

    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / "home"))
    missing_agents = tmp_path / "no-agents-skills"
    monkeypatch.setattr(skills_mod, "AGENTS_SKILLS_DIR", missing_agents)

    persona_ext = tmp_path / "home" / "sakthai" / "extensions"
    persona_ext.mkdir(parents=True)

    roots = skills_mod.default_skill_roots(persona="sakthai")
    assert missing_agents not in roots
    assert persona_ext in roots
