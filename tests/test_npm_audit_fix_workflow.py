"""npm-audit-fix.yml opens a pull request only when the audit finds something."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "npm-audit-fix.yml"


def _steps() -> dict[str, dict]:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return {step["name"]: step for step in workflow["jobs"]["npm-audit-fix"]["steps"]}


@pytest.mark.parametrize(("audit_exit", "found"), [(0, "false"), (1, "true")])
def test_audit_step_reports_whether_anything_was_found(
    tmp_path: Path, audit_exit: int, found: str
) -> None:
    npm = tmp_path / "npm"
    npm.write_text(f"#!/bin/sh\nexit {audit_exit}\n", encoding="utf-8")
    npm.chmod(0o755)
    output = tmp_path / "output"

    subprocess.run(
        ["bash", "-e", "-c", _steps()["Check for vulnerabilities"]["run"]],
        check=True,
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output)},
    )

    assert output.read_text(encoding="utf-8") == f"found={found}\n"


@pytest.mark.parametrize(
    "name",
    [
        "Apply audit fixes",
        "Fail on remaining high-severity vulnerabilities",
        "Open pull request with fixes",
    ],
)
def test_fix_steps_run_only_when_something_was_found(name: str) -> None:
    steps = _steps()
    assert steps["Check for vulnerabilities"]["id"] == "audit"
    assert steps[name]["if"] == "steps.audit.outputs.found == 'true'"
