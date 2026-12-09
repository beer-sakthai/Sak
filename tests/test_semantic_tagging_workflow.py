"""Regression tests for the semantic tagging workflow's release handling.

GitHub suppresses workflow triggers for pushes made with GITHUB_TOKEN, so a
tag pushed by semantic-tagging.yml never fires release-from-tag.yml or
attest-build-provenance.yml. The release therefore has to be created inline,
in the same job that pushes the tag.

These tests lock that invariant: every tag the bot pushes gets a release.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
TAGGING_WORKFLOW = WORKFLOWS_DIR / "semantic-tagging.yml"

PUSH_STEP = "Create and push git tag"
RELEASE_STEP = "Create GitHub Release"

# Workflows that must fire when a v* tag lands, and the release event.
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


def _steps() -> list[dict[str, Any]]:
    data = _load_workflow("semantic-tagging.yml")
    return list(data["jobs"]["tag"]["steps"])


def _step(name: str) -> dict[str, Any]:
    for step in _steps():
        if step.get("name") == name:
            return step
    raise AssertionError(f"step {name!r} not found in semantic-tagging.yml")


def test_bot_pushed_tags_get_a_release_in_the_same_job() -> None:
    """The tag push fires no push event, so the release must be inline."""
    release_steps = [s for s in _steps() if "gh release create" in (s.get("run") or "")]
    assert release_steps, (
        "semantic-tagging.yml must create the release inline: a GITHUB_TOKEN "
        "tag push emits no push event, so release-from-tag.yml never runs"
    )

    step = release_steps[0]
    assert step["env"]["TAG"] == "${{ steps.semver.outputs.next_tag }}"
    assert step["env"]["GH_TOKEN"] == "${{ secrets.GITHUB_TOKEN }}"
    assert "--generate-notes" in step["run"], "release notes must be generated"


def test_release_is_created_after_the_tag_is_pushed() -> None:
    """A release cannot be created for a tag that is not on the remote yet."""
    names = [s.get("name") for s in _steps()]
    assert PUSH_STEP in names, f"missing step {PUSH_STEP!r}"
    assert RELEASE_STEP in names, f"missing step {RELEASE_STEP!r}"
    assert names.index(RELEASE_STEP) > names.index(PUSH_STEP), (
        "the release step must run after the tag push step"
    )


def test_tag_push_uses_github_token() -> None:
    """The push is a plain GITHUB_TOKEN push, which is why release is inline."""
    push = _step(PUSH_STEP)
    assert push["env"]["GH_TOKEN"] == "${{ secrets.GITHUB_TOKEN }}"


def test_release_creation_is_idempotent() -> None:
    """Re-running the workflow must not fail on an existing release."""
    release = _step(RELEASE_STEP)
    run = release["run"]
    assert "gh release view" in run, "must check for an existing release first"
    assert "already exists" in run


def test_tag_triggered_workflows_keep_their_tag_filters() -> None:
    """The coupling this relies on: human-pushed tags still reach these."""
    for name in TAG_TRIGGERED_WORKFLOWS:
        data = _load_workflow(name)
        on_clause = _triggers(data)
        assert "push" in on_clause, f"{name} must keep a push trigger"
        tags = on_clause["push"].get("tags")
        assert tags, f"{name} must keep a tags filter"
        assert "v*" in tags, f"{name} must keep the v* tag filter"


def test_attestation_workflow_also_triggers_on_release_publication() -> None:
    """Provenance attestation rides the release event, not the tag push."""
    data = _load_workflow("attest-build-provenance.yml")
    on_clause = _triggers(data)
    assert "release" in on_clause, (
        "attest-build-provenance.yml must keep a release trigger: the tag "
        "push itself cannot fire it"
    )
    types = on_clause["release"].get("types")
    assert types, "the release trigger must name the event types"


def test_attestation_workflow_is_callable() -> None:
    """semantic-tagging.yml calls it, since a GITHUB_TOKEN tag fires no event."""
    data = _load_workflow("attest-build-provenance.yml")
    assert "workflow_call" in _triggers(data), (
        "attest-build-provenance.yml must expose a workflow_call trigger"
    )


def test_semantic_tagging_calls_the_attestation_workflow() -> None:
    """The tagging workflow must invoke attestation directly, gated on a bump."""
    data = _load_workflow("semantic-tagging.yml")
    callers = [
        job
        for job in data["jobs"].values()
        if job.get("uses") == "./.github/workflows/attest-build-provenance.yml"
    ]
    assert callers, "semantic-tagging.yml must call attest-build-provenance.yml"

    job = callers[0]
    needs = job.get("needs")
    needs_list = [needs] if isinstance(needs, str) else list(needs or [])
    assert "tag" in needs_list, "the attest job must depend on the tag job"
    assert "needs.tag.outputs.has_bump" in str(job.get("if")), (
        "the attest job must be gated on the tag job's has_bump output"
    )
    permissions = job.get("permissions") or {}
    assert permissions.get("id-token") == "write"
    assert permissions.get("attestations") == "write"


def test_tag_job_exposes_has_bump_output() -> None:
    """Downstream jobs read the semver step result through a job output."""
    data = _load_workflow("semantic-tagging.yml")
    outputs = data["jobs"]["tag"].get("outputs") or {}
    assert outputs.get("has_bump") == "${{ steps.semver.outputs.has_bump }}"
