"""Structure of .github/workflows/comment-router.yml (PLAN.md §39 Phase 4, T8).

One workflow takes every person-typed comment command and moderation; these
tests pin its triggers, gates, permissions and concurrency.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.auto_update_pr_branch import parse_comment_trigger

WORKFLOWS_DIR = Path(__file__).resolve().parents[1] / ".github" / "workflows"

UPDATE_GATE_SUBSTRINGS = ["/update", "/autoupdate", "@sakjules update"]
SCRIPT_UPDATE_TOKENS = ["/update", "/update-branch", "/autoupdate", "@sakjules update"]
TRUSTED = """contains(fromJSON('["OWNER", "MEMBER", "COLLABORATOR"]'), """
GEMINI_GATE = (
    "github.event.issue.pull_request && "
    "contains(github.event.comment.body, '/gemini-review') && "
    'contains(fromJSON(\'["OWNER", "MEMBER", "COLLABORATOR"]\'), '
    "github.event.comment.author_association)"
)
GEMINI_GROUP = (
    "gemini-code-review-${{ github.event.issue.number }}-"
    "${{ (" + GEMINI_GATE + ") && 'run' || github.event.comment.id }}"
)


def _load(name: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _router() -> dict[str, Any]:
    return _load("comment-router.yml")


def _on(workflow: dict[str, Any]) -> Any:
    return workflow.get("on", workflow.get(True))


def test_router_triggers() -> None:
    assert _on(_router()) == {
        "issue_comment": {"types": ["created"]},
        "issues": {"types": ["opened"]},
    }


def test_router_jobs() -> None:
    router = _router()
    assert set(router["jobs"]) == {"moderate", "ci-bot", "gemini-review", "update-branch"}
    assert router["permissions"] == {}


def test_router_concurrency_is_per_comment() -> None:
    """A plain comment must not cancel a running /update or /gemini-review."""
    router = _router()
    assert router["concurrency"] == {
        "group": "comment-router-${{ github.event.comment.id || github.event.issue.number }}",
        "cancel-in-progress": False,
    }
    # Only a comment that passes the review gate shares the per-PR group, so a
    # plain comment cannot cancel a running review even if a skipped job still
    # enters its concurrency group.
    assert router["jobs"]["gemini-review"]["concurrency"] == {
        "group": GEMINI_GROUP,
        "cancel-in-progress": True,
    }


def test_router_group_differs_from_callee() -> None:
    """A caller and the workflow it calls must not share a concurrency group."""
    router_group = _router()["concurrency"]["group"]
    callee_group = _load("auto-update-branch.yml")["concurrency"]["group"]
    assert not router_group.startswith("auto-update-branch-")
    assert callee_group.startswith("auto-update-branch-")


def test_moderate_job() -> None:
    job = _router()["jobs"]["moderate"]
    assert "if" not in job
    assert job["permissions"] == {"issues": "write", "pull-requests": "write", "models": "read"}
    assert job["timeout-minutes"] == 5
    assert len(job["steps"]) == 1
    assert job["steps"][0]["uses"].startswith(
        "github/ai-moderator@637328ae48b46dcf7d38de34c2f7d6b21bb75755"
    )


def test_ci_bot_comment_only() -> None:
    job = _router()["jobs"]["ci-bot"]
    assert job["if"].startswith("github.event_name == 'issue_comment' &&")
    uses = [step.get("uses", "") for step in job["steps"]]
    assert any(
        u.startswith("wzshiming/gh-ci-bot@91068dab3f3130054b3569e2b0dd2db07cd53c2a") for u in uses
    )


def test_gemini_review_gate() -> None:
    job = _router()["jobs"]["gemini-review"]
    gate = job["if"]
    assert "github.event.issue.pull_request" in gate
    assert "contains(github.event.comment.body, '/gemini-review')" in gate
    assert '["OWNER", "MEMBER", "COLLABORATOR"]' in gate
    assert job["timeout-minutes"] == 10


def test_update_branch_calls_reusable() -> None:
    job = _router()["jobs"]["update-branch"]
    assert job["uses"] == "./.github/workflows/auto-update-branch.yml"
    assert job["secrets"] == {
        "APP_ID": "${{ secrets.APP_ID }}",
        "PRIVATE_KEY": "${{ secrets.PRIVATE_KEY }}",
    }
    assert job["permissions"] == {
        "contents": "write",
        "pull-requests": "write",
        "issues": "write",
    }


def test_update_gate_covers_script_tokens() -> None:
    """/update must start on every token scripts/auto_update_pr_branch.py accepts."""
    gate = _router()["jobs"]["update-branch"]["if"]
    assert "github.event.issue.pull_request" in gate
    for substring in UPDATE_GATE_SUBSTRINGS:
        assert f"contains(github.event.comment.body, '{substring}')" in gate
    for token in SCRIPT_UPDATE_TOKENS:
        assert parse_comment_trigger(token), token
        assert any(substring in token for substring in UPDATE_GATE_SUBSTRINGS), token


def test_update_gate_requires_a_trusted_commenter() -> None:
    """/update runs with contents: write and the App key."""
    gate = _router()["jobs"]["update-branch"]["if"]
    trusted = """contains(fromJSON('["OWNER", "MEMBER", "COLLABORATOR"]'), """
    assert f"{trusted}github.event.comment.author_association) &&" in gate


def test_ci_bot_requires_a_trusted_commenter() -> None:
    """The bot's own role check is third-party code; its token can write to PRs."""
    gate = _router()["jobs"]["ci-bot"]["if"]
    assert gate.endswith(f"&& {TRUSTED}github.event.comment.author_association)")


def test_claude_requires_a_trusted_author_on_every_event() -> None:
    """`@claude` starts a run that holds the OAuth token."""
    workflow = _load("claude.yml")
    subjects = {
        "issue_comment": "comment",
        "pull_request_review_comment": "comment",
        "pull_request_review": "review",
        "issues": "issue",
    }
    assert set(_on(workflow)) == set(subjects)
    branches = workflow["jobs"]["claude"]["if"].strip().split(" ||\n")
    assert len(branches) == len(subjects)
    for branch, (event, subject) in zip(branches, subjects.items(), strict=True):
        assert branch.strip().startswith(f"(github.event_name == '{event}' && ")
        assert f"&& {TRUSTED}github.event.{subject}.author_association) &&" in branch
