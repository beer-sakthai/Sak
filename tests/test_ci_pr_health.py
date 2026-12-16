"""Tests for scripts/ci_pr_health.py — PLAN.md §39 Phase 5 weekly audit."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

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
