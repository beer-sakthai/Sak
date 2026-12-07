"""Coverage-closing tests for ``sakthai.cli.eval``."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import sakthai.cli.eval as cli_eval
from sakthai.cli import main


def test_eval_soul_and_tools_render_diagnostics(monkeypatch: pytest.MonkeyPatch) -> None:
    soul_row = {
        "persona": "sakthai",
        "soul_score": 80.0,
        "score": 80.0,
        "aligned": True,
        "checks_passed": 8,
        "checks_total": 10,
        "intro_line": "SakThai",
        "diagnostics": ["Missing optional tone section"],
    }
    monkeypatch.setattr(cli_eval, "evaluate_persona_soul_alignment", lambda p: soul_row)
    runner = CliRunner()
    res = runner.invoke(main, ["eval", "soul", "--persona", "sakthai"])
    assert res.exit_code == 0
    assert "warning: Missing optional tone section" in res.output

    tools_row = {
        "persona": "sakthai",
        "tools_score": 85.0,
        "score": 85.0,
        "healthy": True,
        "ready": True,
        "valid_tools": 2,
        "total_tools": 2,
        "dimensions_breakdown": {"schema": 100.0},
        "diagnostics": ["Tool alpha has short description"],
    }
    monkeypatch.setattr(cli_eval, "evaluate_persona_tools_health", lambda p=None: tools_row)
    res2 = runner.invoke(main, ["eval", "tools", "--persona", "sakthai"])
    assert res2.exit_code == 0
    assert "warning: Tool alpha has short description" in res2.output


def test_eval_tasks_handles_corrupt_yaml(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "evaluation_tasks").mkdir()
    (tmp_path / "evaluation_tasks" / "broken.yaml").write_text("::: [unclosed", encoding="utf-8")
    monkeypatch.setattr(cli_eval.config, "REPO_ROOT", tmp_path)
    runner = CliRunner()
    res = runner.invoke(main, ["eval", "tasks", "--json"])
    assert res.exit_code == 0
    data = json.loads(res.output)
    assert data["ok"] is True


def test_eval_bench_legacy_dry_run_json_and_sys_path_insert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CliRunner()
    res = runner.invoke(main, ["eval", "bench", "--legacy", "--dry-run", "--json"])
    assert res.exit_code == 0
    payload = json.loads(res.output)
    assert payload["data"]["dry_run"] is True
    assert "scripts/eval/run_bench.py" in payload["data"]["argv"]

    repo_str = str(cli_eval.config.REPO_ROOT)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != repo_str])
    res2 = runner.invoke(main, ["eval", "bench", "--json"])
    assert res2.exit_code in (0, 1)
    assert repo_str in sys.path


def test_eval_capability_default_exercises_autonomous_probe() -> None:
    runner = CliRunner()
    res = runner.invoke(main, ["eval", "capability", "--json"])
    assert res.exit_code == 0
    payload: dict[str, Any] = json.loads(res.output)
    assert payload["ok"] is True
