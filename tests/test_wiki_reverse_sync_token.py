"""Regression tests for the wiki reverse-sync workflow's token handling.

GitHub suppresses workflow triggers for refs created with GITHUB_TOKEN, so a
PR opened by wiki-reverse-sync.yml with the bare token never runs CI. The
workflow therefore pushes and opens the PR with a GitHub App installation
token, falling back to GITHUB_TOKEN when the App credentials are not set.

The token is exposed to the push via the step's ``env.GITHUB_TOKEN`` and
referenced as the shell variable ``${GITHUB_TOKEN}`` in the run block, rather
than interpolated as a ``${{ ... }}`` expression (which zizmor flags as
template injection for step outputs).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "wiki-reverse-sync.yml"

PR_STEP = "Create Pull Request for Wiki Edits"
APP_TOKEN_ACTION = "actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc"
APP_TOKEN_EXPR = "${{ steps.app_token.outputs.token || secrets.GITHUB_TOKEN }}"


def _steps() -> list[dict[str, Any]]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "wiki-reverse-sync.yml is not valid YAML"
    steps = data["jobs"]["reverse-sync"]["steps"]
    assert isinstance(steps, list)
    return steps


def _pr_step() -> dict[str, Any]:
    for step in _steps():
        if step.get("name") == PR_STEP:
            return step
    raise AssertionError(f"step {PR_STEP!r} not found")


def test_pr_step_env_uses_app_token() -> None:
    token = _pr_step()["env"]["GITHUB_TOKEN"]
    assert "steps.app_token.outputs.token" in token
    assert token == APP_TOKEN_EXPR
    assert token != "${{ secrets.GITHUB_TOKEN }}"


def test_git_push_uses_app_token() -> None:
    push_lines = [line for line in _pr_step()["run"].splitlines() if "git push" in line]
    assert push_lines, "no git push line found"
    for line in push_lines:
        # The push consumes the step env GITHUB_TOKEN (set to the App-token
        # fallback above), not a bare secret interpolated into the run block.
        assert "x-access-token:${GITHUB_TOKEN}" in line
        assert "secrets.GITHUB_TOKEN" not in line


def test_app_token_step_is_pinned() -> None:
    matches = [s for s in _steps() if s.get("id") == "app_token"]
    assert len(matches) == 1
    assert matches[0]["uses"].split(" ")[0] == APP_TOKEN_ACTION
