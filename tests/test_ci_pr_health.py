"""Tests for scripts/ci_pr_health.py — PLAN.md §39 Phase 5 weekly audit."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load() -> object:
    spec = importlib.util.spec_from_file_location(
        "ci_pr_health", REPO_ROOT / "scripts" / "ci_pr_health.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_load_required_checks_reads_contexts(tmp_path: Path) -> None:
    mod = _load()
    f = tmp_path / "required-checks.json"
    f.write_text(json.dumps({"contexts": ["Quality gates", "gitleaks"]}), encoding="utf-8")
    assert mod.load_required_checks(f) == ["Quality gates", "gitleaks"]  # type: ignore[attr-defined]


def test_ruleset_drift_flags_missing_producers() -> None:
    mod = _load()
    drift = mod.ruleset_drift(["Quality gates", "gitleaks"], {"Quality gates"})  # type: ignore[attr-defined]
    assert drift == ["gitleaks"]
    assert mod.ruleset_drift(["Quality gates"], {"Quality gates"}) == []  # type: ignore[attr-defined]


def test_summarize_runs_buckets_and_lists_failures() -> None:
    mod = _load()
    runs = [
        {
            "name": "CI",
            "status": "completed",
            "conclusion": "success",
            "head_branch": "main",
            "created_at": "t",
        },
        {
            "name": "Bandit",
            "status": "completed",
            "conclusion": "failure",
            "head_branch": "main",
            "created_at": "t2",
        },
        {
            "name": "ci",
            "status": "in_progress",
            "conclusion": None,
            "head_branch": "x",
            "created_at": "t3",
        },
        {
            "name": "lint",
            "status": "completed",
            "conclusion": "skipped",
            "head_branch": "main",
            "created_at": "t4",
        },
    ]
    s = mod.summarize_runs(runs)  # type: ignore[attr-defined]
    assert s["total"] == 4
    assert s["by_conclusion"] == {"success": 1, "failure": 1, "skipped": 1, "in_progress": 1}
    assert len(s["failures"]) == 1 and "Bandit" in s["failures"][0]


def test_repo_required_checks_file_is_valid() -> None:
    mod = _load()
    required = mod.load_required_checks()  # type: ignore[attr-defined]
    assert "Quality gates" in required and len(required) >= 7


def _fake_gh(responses: dict[str, list[list[dict]]], calls: list[list[str]]):
    """Answer like ``gh api``: 404 for an unknown path, one JSON value per line otherwise."""

    def run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        path = cmd[2].split("?")[0]
        if path not in responses:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 404")
        pages = responses[path] if "--paginate" in cmd else responses[path][:1]
        streams = "[]" in cmd[cmd.index("--jq") + 1]
        lines = [json.dumps(v) for page in pages for v in (page if streams else [page])]
        return subprocess.CompletedProcess(cmd, 0, "\n".join(lines) + "\n", "")

    return run


def test_audit_reports_failing_prs_from_paged_github_output(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load()
    run = {"name": "CI", "status": "completed", "conclusion": "success", "head_branch": "main"}
    check = {"name": "gitleaks", "status": "completed", "conclusion": "success"}
    bad = {"name": "Quality gates", "status": "completed", "conclusion": "failure"}
    calls: list[list[str]] = []
    responses = {
        "repos/o/r/actions/runs": [[run, run], [run]],
        "repos/o/r/pulls": [
            [{"number": 7, "title": "a", "head": "x", "sha": "abc"}],
            [{"number": 8, "title": "b", "head": "y", "sha": "def"}],
        ],
        "repos/o/r/commits/abc/check-runs": [[check], [bad]],
        "repos/o/r/commits/def/check-runs": [[check]],
    }
    monkeypatch.setattr(mod.subprocess, "run", _fake_gh(responses, calls))  # type: ignore[attr-defined]
    monkeypatch.setattr(sys, "argv", ["ci_pr_health.py", "--repo", "o/r"])

    assert mod.main() == 0  # type: ignore[attr-defined]

    out = capsys.readouterr().out
    assert "## Last 2 workflow runs" in out, "the run list is one page, not the whole history"
    assert "PR #7 (x): failing=" in out
    assert "PR #8" not in out


def test_audit_workflow_may_read_check_runs() -> None:
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/ci-pr-health.yml").read_text(encoding="utf-8")
    )
    assert workflow["jobs"]["audit"]["permissions"]["checks"] == "read"


def test_weekly_sync_check_only_looks_at_the_last_week() -> None:
    """One cancelled run from weeks ago must not fail every later check."""
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/weekly-workflow-validation.yml").read_text(encoding="utf-8")
    )
    script = workflow["jobs"]["synchronization-status"]["steps"][0]["run"]
    assert "since=$(date -u -d '7 days ago' +%F)" in script
    assert '--created ">=${since}"' in script
