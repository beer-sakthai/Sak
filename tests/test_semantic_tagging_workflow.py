"""Regression tests for the semantic tagging workflow's tag-push credential.

GitHub suppresses workflow triggers for pushes made with GITHUB_TOKEN, so a
tag pushed with GITHUB_TOKEN never fires the tag-triggered workflows
(release-from-tag.yml, attest-build-provenance.yml). These tests lock the
push credential to a GitHub App installation token, which is an ordinary
actor credential and therefore does emit the push event.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
TAGGING_WORKFLOW = WORKFLOWS_DIR / "semantic-tagging.yml"

APP_TOKEN_ACTION = "actions/create-github-app-token"
APP_TOKEN_SHA = "f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc"

# Workflows that must fire when a v* tag lands.
TAG_TRIGGERED_WORKFLOWS = ("release-from-tag.yml", "attest-build-provenance.yml")


def _load_workflow(name: str) -> dict[str, Any]:
    path = WORKFLOWS_DIR / name
    assert path.is_file(), f"{name} does not exist"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{name} is not valid YAML"
    return data


def _triggers(data: dict[str, Any]) -> dict[str, Any]:
    """Return the workflow's `on:` clause (YAML 1.1 parses bare `on` as True)."""
    on_clause = data.get("on") or data.get(True)
    assert on_clause is not None, "workflow has no trigger clause"
    return on_clause


def _step(data: dict[str, Any], name: str) -> dict[str, Any]:
    for step in data["jobs"]["tag"]["steps"]:
        if step.get("name") == name:
            return step
    raise AssertionError(f"step {name!r} not found in semantic-tagging.yml")


def test_tag_push_does_not_use_bare_github_token() -> None:
    """A GITHUB_TOKEN tag push emits no push event, so no release is created."""
    data = _load_workflow("semantic-tagging.yml")
    push = _step(data, "Create and push git tag")
    gh_token = push["env"]["GH_TOKEN"]

    assert gh_token != "${{ secrets.GITHUB_TOKEN }}", (
        "tag push must not use secrets.GITHUB_TOKEN: GitHub suppresses workflow "
        "triggers for GITHUB_TOKEN pushes, so release-from-tag.yml never runs"
    )
    assert "app_token" in gh_token, (
        "tag push must use a GitHub App installation token "
        "(steps.app_token.outputs.token)"
    )


def test_app_token_action_is_pinned() -> None:
    data = _load_workflow("semantic-tagging.yml")
    step = _step(data, "Generate GitHub App Token")
    uses = step["uses"]

    assert uses.startswith(f"{APP_TOKEN_ACTION}@"), uses
    sha = uses.split("@", 1)[1]
    assert len(sha) == 40, f"action must be pinned to a full SHA, got {sha!r}"
    assert all(c in "0123456789abcdef" for c in sha), sha
    assert sha == APP_TOKEN_SHA, f"unexpected SHA {sha} for {APP_TOKEN_ACTION}"
    assert step["with"]["permission-contents"] == "write"


def test_app_credentials_are_optional_but_warn() -> None:
    """Missing App secrets must not break tagging, but must stay visible."""
    data = _load_workflow("semantic-tagging.yml")

    creds = _step(data, "Check GitHub App credentials")
    assert "GITHUB_OUTPUT" in creds["run"], "credential probe must write an output"

    push = _step(data, "Create and push git tag")
    assert "::warning" in push["run"], (
        "fallback to GITHUB_TOKEN must emit a workflow warning so the "
        "silent-no-release failure mode is visible in the run log"
    )


def test_tag_triggered_workflows_keep_their_tag_filters() -> None:
    """The coupling this fix depends on: the tag push must reach these."""
    for name in TAG_TRIGGERED_WORKFLOWS:
        data = _load_workflow(name)
        on_clause = _triggers(data)
        assert "push" in on_clause, f"{name} must keep a push trigger"
        tags = on_clause["push"].get("tags")
        assert tags, f"{name} must keep a tags filter"
        assert "v*" in tags, f"{name} must keep the v* tag filter"
