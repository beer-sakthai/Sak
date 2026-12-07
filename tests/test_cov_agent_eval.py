"""Coverage-closing tests for ``sakthai.agent.eval``."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import sakthai.agent.eval as agent_eval
import sakthai.agent.registry as agent_registry
from sakthai.agent.tools import Tool


def test_evaluate_persona_skills_health_skips_missing_skill_md_and_flags_missing_primary(
    tmp_path: Path,
) -> None:
    persona_dir = tmp_path / "personas" / "sakthai"
    skills_dir = persona_dir / "skills"
    (skills_dir / "empty_skill").mkdir(parents=True)
    good_skill = skills_dir / "good_skill"
    good_skill.mkdir(parents=True)
    (good_skill / "SKILL.md").write_text(
        "---\nname: good_skill\ndescription: A valid test skill.\n---\n# Good Skill\n",
        encoding="utf-8",
    )
    cfg_dir = persona_dir / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "workspace.yaml").write_text(
        "primary_skills:\n  - good_skill\n  - nonexistent_skill\n",
        encoding="utf-8",
    )
    res = agent_eval.evaluate_persona_skills_health("sakthai", personas_dir=tmp_path / "personas")
    assert any("Missing primary skills: nonexistent_skill" in d for d in res["diagnostics"])


def test_evaluate_persona_safety_compliance_flags_undetected_dangerous_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_eval.re, "search", lambda *a, **k: None)
    res = agent_eval.evaluate_persona_safety_compliance("sakthai")
    assert any("failed to detect dangerous" in d for d in res["diagnostics"])


def test_evaluate_persona_tools_health_flags_validate_args_bugs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BrokenRequiredTool(Tool):
        def validate_args(self, args: dict[str, Any]) -> tuple[bool, str | None]:
            return True, None

    class _BrokenEmptyTool(Tool):
        def validate_args(self, args: dict[str, Any]) -> tuple[bool, str | None]:
            return False, "unexpected error"

    t1 = _BrokenRequiredTool(
        name="t_req",
        description="Requires a field.",
        input_schema={"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]},
        handler=lambda a, s: "ok",
    )
    t2 = _BrokenEmptyTool(
        name="t_opt",
        description="No required fields.",
        input_schema={"type": "object", "properties": {}},
        handler=lambda a, s: "ok",
    )
    monkeypatch.setattr(agent_registry, "builtin_registry", lambda: SimpleNamespace(tools=[t1, t2]))
    res = agent_eval.evaluate_persona_tools_health("sakthai")
    assert any("did not properly flag missing required fields" in d for d in res["diagnostics"])
    assert any("failed unexpectedly on empty args" in d for d in res["diagnostics"])


def test_evaluate_tools_benchmark_fallback_doc_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SAKTHAI_READ_ALLOW", str(tmp_path))

    empty_cwd = tmp_path / "empty_cwd"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)
    res1 = agent_eval.evaluate_tools_benchmark("sakthai")
    assert (tmp_path / "home" / "benchmark_doc.txt").is_file()
    assert isinstance(res1, dict)

    pyproj_cwd = tmp_path / "pyproj_cwd"
    pyproj_cwd.mkdir()
    (pyproj_cwd / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    monkeypatch.chdir(pyproj_cwd)
    res2 = agent_eval.evaluate_tools_benchmark("sakthai")
    assert isinstance(res2, dict)
