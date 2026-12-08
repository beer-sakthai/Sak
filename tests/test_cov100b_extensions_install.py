"""Branch-closing tests for ``extensions/install.py``.

Covers manifest shapes without MCP servers, unreadable or malformed skill
files, unreadable scan roots, metadata of non-object manifests, shared
registry listing, and validation diagnostics for bad manifests and skills.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sakthai.extensions import install


def _make_ext(root: Path, name: str, manifest: object | None, skill: str | None) -> Path:
    path = root / name
    path.mkdir(parents=True)
    if manifest is not None:
        (path / "gemini-extension.json").write_text(json.dumps(manifest), encoding="utf-8")
    if skill is not None:
        skill_dir = path / "skills" / "s1"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(skill, encoding="utf-8")
    return path


def _register(name: str, path: Path) -> None:
    install._save_registry(
        {"extensions": {name: {"url": f"https://example.com/{name}", "path": str(path)}}}
    )


# --- manifest validation -----------------------------------------------------


def test_manifest_without_mcp_servers_is_valid(tmp_path: Path) -> None:
    manifest = tmp_path / "gemini-extension.json"
    manifest.write_text(json.dumps({"name": "plain"}), encoding="utf-8")

    ok, diags = install.validate_extension_manifest(manifest)

    assert ok is True
    assert diags == []


# --- skill discovery ---------------------------------------------------------


def test_skill_discovery_reports_unreadable_skill(tmp_path: Path) -> None:
    skill_dir = tmp_path / "skills" / "broken"
    (skill_dir / "SKILL.md").mkdir(parents=True)  # a directory named SKILL.md cannot be read

    names, diags = install._discover_skills_with_validation(tmp_path)

    assert names == ["broken"]
    assert any("Failed to read skill 'broken'" in d for d in diags)


def test_skill_discovery_reports_unscannable_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(self: Path, pattern: str) -> None:
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "rglob", boom)

    names, diags = install._discover_skills_with_validation(tmp_path)

    assert names == []
    assert any("Failed to scan skills" in d for d in diags)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("no frontmatter at all", "missing YAML frontmatter header"),
        ("---\nname: x\ndescription: y\n", "unclosed YAML frontmatter"),
        ("---\ndescription: y\n---\n", "missing 'name'"),
        ("---\nname: x\n---\n", "missing 'description'"),
    ],
)
def test_skill_frontmatter_diagnostics(tmp_path: Path, text: str, expected: str) -> None:
    skill_dir = tmp_path / "skills" / "s1"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(text, encoding="utf-8")

    _names, diags = install._discover_skills_with_validation(tmp_path)

    assert any(expected in d for d in diags)


# --- metadata ----------------------------------------------------------------


def test_manifest_metadata_ignores_non_object_json(tmp_path: Path) -> None:
    (tmp_path / "gemini-extension.json").write_text("[1, 2]", encoding="utf-8")

    assert install._read_manifest_metadata(tmp_path) == ("", "")


# --- listing -----------------------------------------------------------------


def test_list_all_personas_includes_shared_registry_entries(tmp_path: Path) -> None:
    ext = _make_ext(install.extensions_dir(), "shared-ext", {"name": "shared-ext"}, None)
    _register("shared-ext", ext)

    names = [info.name for info in install.list_extensions(all_personas=True)]

    assert "shared-ext" in names


# --- validation diagnostics --------------------------------------------------


def test_validate_extension_reports_bad_manifest_and_skills(tmp_path: Path) -> None:
    ext = _make_ext(
        install.extensions_dir(),
        "bad-ext",
        {"mcpServers": "not-a-dict"},
        "no frontmatter",
    )
    _register("bad-ext", ext)

    result = install.validate_extension("bad-ext")

    assert result.valid is False
    assert result.manifest_valid is False
    assert result.skills_valid is False
    assert any("'mcpServers' must be a dictionary" in d for d in result.diagnostics)
    assert any("missing YAML frontmatter" in d for d in result.diagnostics)


def test_validate_extension_accepts_clean_extension() -> None:
    ext = _make_ext(
        install.extensions_dir(),
        "clean-ext",
        {"name": "clean-ext"},
        "---\nname: s1\ndescription: fine\n---\nbody",
    )
    _register("clean-ext", ext)

    result = install.validate_extension("clean-ext")

    assert result.valid is True
    assert result.diagnostics == []
