"""Unit tests for scripts/ci_changes.py (PLAN.md §39 Phase 3, T3)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import ci_changes


def test_classify_changed_files_empty_and_docs_only() -> None:
    assert ci_changes.classify_changed_files([]) == {
        "apps": False,
        "contracts": False,
        "docker": False,
    }
    assert ci_changes.classify_changed_files(["README.md", "PLAN.md", "docs/notes.md"]) == {
        "apps": False,
        "contracts": False,
        "docker": False,
    }


@pytest.mark.parametrize(
    "path",
    [
        "apps/sak_agent_dashboard/src/app/page.tsx",
        "apps/sak_agent_dashboard/workflow_engine/tests/test_engine.py",
        "personas/sakthai/web/contracts.py",
        "scripts/gen_dashboard_types.py",
        "docs/images/personas/sakthai.png",
        "package.json",
        "package-lock.json",
        "tsconfig.json",
        ".github/apps-requirements.in",
        ".github/apps-requirements.lock",
    ],
)
def test_classify_apps_triggers(path: str) -> None:
    res = ci_changes.classify_changed_files([path])
    assert res["apps"] is True


@pytest.mark.parametrize(
    "path",
    [
        ".claude/agents/sak-family-agent-developer.md",
        "docs/sak-family-agent-github-actions-guide.md",
        "personas/sakjules/SOUL.md",
        "personas/sakthai/config/config.yaml",
        "personas/saksee/skills/web/SKILL.md",
        "personas/shared/common/SKILL.md",
        "scripts/compose_persona.py",
        "scripts/diagnose_personas.py",
        "scripts/export_agent_repo.py",
        "scripts/validate_agent_definition.py",
        "tests/test_soul_consistency.py",
        "tests/test_compose_persona.py",
        "tests/test_export_agent_repo.py",
        "tests/test_persona_guardrails_parity.py",
        "tests/test_persona_security_config.py",
        "tests/test_persona_structure_parity.py",
    ],
)
def test_classify_contracts_triggers(path: str) -> None:
    res = ci_changes.classify_changed_files([path])
    assert res["contracts"] is True


@pytest.mark.parametrize(
    "path",
    [
        "Dockerfile.sandbox",
        "pyproject.toml",
        "uv.lock",
        "personas/sakthai/cli/__init__.py",
    ],
)
def test_classify_docker_triggers(path: str) -> None:
    res = ci_changes.classify_changed_files([path])
    assert res["docker"] is True


@pytest.mark.parametrize(
    "path",
    [".github/workflows/ci.yml", "./.github/workflows/ci.yml", "scripts/ci_changes.py"],
)
def test_classify_self_triggers_all_scopes(path: str) -> None:
    assert ci_changes.classify_changed_files([path]) == {
        "apps": True,
        "contracts": True,
        "docker": True,
    }


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def test_changed_files_for_range_preserves_rename_source_via_no_renames(tmp_path: Path) -> None:
    """Moving a file out of apps/ must still report the deleted apps/ path."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "sakjules@example.test")
    _git(tmp_path, "config", "user.name", "SakJules")

    app_file = tmp_path / "apps" / "sample.txt"
    app_file.parent.mkdir(parents=True)
    app_file.write_text("identical content for git rename detection\n" * 10, encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "initial")
    base_sha = _git(tmp_path, "rev-parse", "HEAD")

    _git(tmp_path, "checkout", "-b", "move-out")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    _git(tmp_path, "mv", "apps/sample.txt", "docs/sample.txt")
    _git(tmp_path, "commit", "-m", "move file out of apps")

    changed = ci_changes.changed_files_for_range(base_sha, "HEAD", cwd=tmp_path)
    assert "apps/sample.txt" in changed
    assert "docs/sample.txt" in changed
    assert ci_changes.classify_changed_files(changed)["apps"] is True


def test_main_non_pr_enables_all_scopes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh_out = tmp_path / "github_output.txt"
    rc = ci_changes.main(["--event-name", "push", "--github-output", str(gh_out)])
    assert rc == 0
    expected = "apps=true\ncontracts=true\ndocker=true\n"
    assert gh_out.read_text(encoding="utf-8") == expected
    assert capsys.readouterr().out == expected


def test_main_pr_writes_classified_outputs_and_fails_closed_on_missing_base_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh_out = tmp_path / "github_output.txt"
    monkeypatch.setattr(
        ci_changes,
        "changed_files_for_range",
        lambda base, head: ["apps/sak_agent_dashboard/src/index.ts"],
    )
    rc = ci_changes.main(
        [
            "--event-name",
            "pull_request",
            "--base-sha",
            "abc123",
            "--github-output",
            str(gh_out),
        ]
    )
    assert rc == 0
    assert gh_out.read_text(encoding="utf-8") == "apps=true\ncontracts=false\ndocker=false\n"

    # Missing base SHA on a pull_request must fail closed (non-zero exit).
    monkeypatch.undo()
    rc_bad = ci_changes.main(["--event-name", "pull_request", "--base-sha", ""])
    assert rc_bad == 1
    assert "failed to detect changed files" in capsys.readouterr().err
