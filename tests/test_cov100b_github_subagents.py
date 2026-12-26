"""Branch-closing tests for ``team/github_subagents.py``.

Covers maintenance phases when the gh CLI fails, non-database files in the
shard directory, the security pipeline's branch-protection failure, workflows
without a repository directory, inline comments on ``uses:`` lines, and
unreadable files during the credential scan.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sakthai.team.github_subagents import (
    GitHubCLISubagentFramework,
    run_github_maintenance_pipeline,
    run_github_security_pipeline,
)


def _gh(monkeypatch: pytest.MonkeyPatch, responses: dict[str, tuple[int, str]]) -> None:
    def fake_run_gh(self: object, args: list[str]) -> tuple[int, str]:
        key = " ".join(args)
        for prefix, reply in responses.items():
            if key.startswith(prefix):
                return reply
        return (1, "")

    monkeypatch.setattr(GitHubCLISubagentFramework, "run_gh", fake_run_gh)


@pytest.mark.anyio
async def test_maintenance_skips_vacuum_when_home_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _gh(monkeypatch, {"issue list": (1, ""), "pr list": (1, "")})
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / "absent"))

    report = await run_github_maintenance_pipeline(vacuum=True)

    assert {"phase": "shards", "vacuumed": 0} in report.details
    assert {"phase": "issues", "open_issues_count": 0} in report.details


@pytest.mark.anyio
async def test_maintenance_ignores_non_database_files_while_vacuuming(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _gh(monkeypatch, {"issue list": (1, ""), "pr list": (1, "")})
    (tmp_path / "notes.txt").write_text("not a database", encoding="utf-8")
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))

    report = await run_github_maintenance_pipeline(vacuum=True)

    assert {"phase": "shards", "vacuumed": 0} in report.details


@pytest.mark.anyio
async def test_maintenance_closes_sqlite_connection_on_vacuum_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import sqlite3

    _gh(monkeypatch, {"issue list": (1, ""), "pr list": (1, "")})
    (tmp_path / "broken.db").write_bytes(b"")
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))

    closed = False

    class _FakeCursor:
        def execute(self, _sql: str) -> None:
            return None

        def fetchone(self) -> tuple[str]:
            return ("ok",)

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

        def execute(self, _sql: str) -> None:
            raise sqlite3.OperationalError("database is locked")

        def close(self) -> None:
            nonlocal closed
            closed = True

    monkeypatch.setattr(sqlite3, "connect", lambda _p: _FakeConn())

    report = await run_github_maintenance_pipeline(vacuum=True)

    assert closed is True
    assert {"phase": "shards", "vacuumed": 0} in report.details


@pytest.mark.anyio
async def test_maintenance_reports_zero_when_gh_list_calls_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _gh(monkeypatch, {"issue list": (4, "boom"), "pr list": (4, "boom")})

    report = await run_github_maintenance_pipeline()

    assert report.open_prs_audited == 0
    assert {"phase": "issues", "open_issues_count": 0} in report.details


@pytest.mark.anyio
async def test_security_pipeline_marks_protection_unknown_on_gh_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _gh(monkeypatch, {"api repos": (1, "")})
    monkeypatch.chdir(tmp_path)

    report = await run_github_security_pipeline()

    assert {"phase": "branch_protection", "protected": False} in report.details


@pytest.mark.anyio
async def test_security_pipeline_handles_repo_without_workflows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _gh(monkeypatch, {})
    monkeypatch.chdir(tmp_path)

    report = await run_github_security_pipeline()

    assert {"phase": "action_pinning", "unpinned_count": 0} in report.details


@pytest.mark.anyio
async def test_security_pipeline_ignores_inline_comment_without_ref(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _gh(monkeypatch, {})
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text(
        "jobs:\n  a:\n    steps:\n      uses: ./local # pinned@later\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    report = await run_github_security_pipeline()

    assert {"phase": "action_pinning", "unpinned_count": 0} in report.details


@pytest.mark.anyio
async def test_security_scan_survives_unreadable_entries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _gh(monkeypatch, {})
    os.symlink(tmp_path / "missing-target.py", tmp_path / "dangling.py")
    monkeypatch.chdir(tmp_path)

    report = await run_github_security_pipeline()

    assert "Credential Hygiene" in report.phases_completed
    assert any(d.get("phase") == "credential_hygiene" for d in report.details)
