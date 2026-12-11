"""The memory skills live once, in the shared library, not in every persona package."""

from __future__ import annotations

from pathlib import Path

import pytest

from sakthai.config import PERSONA_NAMES
from sakthai.skills import collect_skills, default_skill_roots

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_SKILLS = REPO_ROOT / "personas" / "shared" / "skills"
MEMORY_SKILLS = (
    "Sak-memory-store",
    "Sak-memory-search",
    "Sak-memory-recall",
    "Sak-memory-consolidate",
)


@pytest.mark.parametrize("persona", PERSONA_NAMES)
def test_no_skill_files_under_persona_memory_package(persona: str) -> None:
    memory_dir = REPO_ROOT / "personas" / persona / "memory"
    assert sorted(memory_dir.rglob("SKILL.md")) == []


@pytest.mark.parametrize("name", (*MEMORY_SKILLS, "Sak-supply-chain-forecast"))
def test_shared_skill_folder_matches_frontmatter_name(name: str) -> None:
    skill_md = SHARED_SKILLS / name / "SKILL.md"
    assert skill_md.is_file()
    assert f"\nname: {name}\n" in skill_md.read_text(encoding="utf-8")


@pytest.mark.parametrize("persona", PERSONA_NAMES)
def test_discovery_finds_each_memory_skill_once(persona: str) -> None:
    skills = collect_skills(*default_skill_roots(persona))
    names = [s.name for s in skills]
    for name in MEMORY_SKILLS:
        assert names.count(name) == 1, name
        (path,) = [s.path for s in skills if s.name == name]
        assert SHARED_SKILLS.resolve() in path.resolve().parents
    assert not [n for n in names if n.startswith("sakthai-memory-")]
    assert "supply-chain-forecast" not in names
