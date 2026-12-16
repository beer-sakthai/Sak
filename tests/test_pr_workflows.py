"""Tests for PR automation and setup workflows: Harden-Runner, timeouts, and permissions."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

PR_SETUP_WORKFLOW_FILES = [
    "copilot-setup-steps.yml",
    "labeler.yml",
    "pr-lint.yml",
    "pr-label-checker.yml",
    "pr-codename.yml",
    "pr-comment-trigger.yml",
    "pr-automation.yml",
    "update-pr-reminder.yml",
    "update-pr-branches-from-main.yml",
    "reusable-update-pr-branches.yml",
    "daily-pr-review.yml",
    "git-pr-release.yml",
    "reusable-comment-pr.yml",
    "reusable-manual-approval-gate.yml",
    "merge-pr-action.yml",
    "merge-pr.yml",
    "automerge-pr.yml",
    "auto-label-merge-conflicts.yml",
    "self-approve.yml",
    "automated-pr-maintenance.yml",
    "safe-dependabot.yml",
    "auto-reviewer-assign.yml",
]


def test_pr_workflows_exist_and_valid_yaml() -> None:
    """Ensure all PR and setup workflow files exist and parse as valid YAML."""
    for filename in PR_SETUP_WORKFLOW_FILES:
        path = WORKFLOWS_DIR / filename
        assert path.is_file(), f"{filename} does not exist"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict), f"{filename} is not valid YAML dictionary"


def test_pr_workflows_have_concurrency() -> None:
    """Ensure all PR and setup workflows declare a concurrency group."""
    for filename in PR_SETUP_WORKFLOW_FILES:
        path = WORKFLOWS_DIR / filename
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert "concurrency" in data, f"{filename} is missing a top-level concurrency declaration"


def test_pr_workflows_exclude_harden_runner() -> None:
    """Ensure PR and setup workflows do not invoke removed step-security/harden-runner."""
    for filename in PR_SETUP_WORKFLOW_FILES:
        path = WORKFLOWS_DIR / filename
        content = path.read_text(encoding="utf-8")
        assert "step-security/harden-runner" not in content, (
            f"{filename} must not reference removed step-security/harden-runner"
        )


def test_pr_workflows_have_job_timeouts() -> None:
    """Ensure every runner job in PR workflows declares explicit timeout-minutes."""
    for filename in PR_SETUP_WORKFLOW_FILES:
        path = WORKFLOWS_DIR / filename
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        jobs = data.get("jobs", {})
        for job_name, job_def in jobs.items():
            if isinstance(job_def, dict) and "runs-on" in job_def:
                assert "timeout-minutes" in job_def, (
                    f"{filename} job '{job_name}' must declare explicit timeout-minutes"
                )


def test_pr_workflows_have_job_permissions() -> None:
    """Ensure every runner job in PR workflows declares explicit least-privilege permissions."""
    for filename in PR_SETUP_WORKFLOW_FILES:
        path = WORKFLOWS_DIR / filename
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        jobs = data.get("jobs", {})
        for job_name, job_def in jobs.items():
            if isinstance(job_def, dict) and "runs-on" in job_def:
                assert "permissions" in job_def, (
                    f"{filename} job '{job_name}' must declare explicit job-level permissions"
                )
                assert isinstance(job_def["permissions"], dict), (
                    f"{filename} job '{job_name}' permissions must be a mapping dictionary"
                )


def test_pr_workflows_pinned_actions() -> None:
    """Ensure all third-party GitHub Actions in PR workflows are pinned by 40-char commit SHA."""
    pattern = re.compile(r"^\s*(?:-\s+)?uses:\s+([^\s]+)", re.MULTILINE)
    for filename in PR_SETUP_WORKFLOW_FILES:
        path = WORKFLOWS_DIR / filename
        content = path.read_text(encoding="utf-8")
        for match in pattern.finditer(content):
            action_ref = match.group(1)
            # Local actions and docker images are skipped
            if action_ref.startswith("./") or action_ref.startswith("docker://"):
                continue
            assert "@" in action_ref, f"{filename} uses action without version pin: {action_ref}"
            _, ref = action_ref.split("@", 1)
            assert len(ref) == 40 and all(c in "0123456789abcdefABCDEF" for c in ref), (
                f"{filename} uses action not pinned to 40-character SHA: {action_ref}"
            )


def test_skipped_workflows_unblocked() -> None:
    """Ensure previously skipped workflows are unblocked to run across PRs."""
    # 1. secret-scan.yml branch-sweep runs without schedule-only gate
    secret_scan = yaml.safe_load((WORKFLOWS_DIR / "secret-scan.yml").read_text(encoding="utf-8"))
    branch_sweep = secret_scan["jobs"]["branch-sweep"]
    assert "if" not in branch_sweep or "schedule" not in branch_sweep.get("if", ""), (
        "secret-scan.yml branch-sweep must not be restricted to schedule-only"
    )
    secret_scan_text = (WORKFLOWS_DIR / "secret-scan.yml").read_text(encoding="utf-8")
    assert "step-security/harden-runner" not in secret_scan_text, (
        "secret-scan.yml must not reference removed step-security/harden-runner"
    )

    # 2. ci.yml autoheal must never run from attacker-controlled pull requests.
    ci_data = yaml.safe_load((WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8"))
    autoheal = ci_data["jobs"]["autoheal"]
    assert autoheal.get("if") == "github.event_name == 'push' && always() && !cancelled()", (
        "ci.yml autoheal must be restricted to trusted pushes"
    )

    # 3. dependabot-lockfile-fixer.yml must only process Dependabot PRs.
    lockfile_fixer = yaml.safe_load(
        (WORKFLOWS_DIR / "dependabot-lockfile-fixer.yml").read_text(encoding="utf-8")
    )
    fix_job = lockfile_fixer["jobs"]["fix-lockfiles"]
    assert "github.event.pull_request.user.login == 'dependabot[bot]'" in fix_job.get("if", ""), (
        "dependabot-lockfile-fixer.yml must be restricted to Dependabot PRs"
    )


def test_labeler_runs_on_pull_request_and_skips_forks() -> None:
    """labeler.yml labels every same-repo PR (Dependabot's included) without
    pull_request_target; fork PRs, whose token is read-only, are skipped."""
    data = yaml.safe_load((WORKFLOWS_DIR / "labeler.yml").read_text(encoding="utf-8"))
    on = data.get("on", data.get(True))
    assert set(on) == {"pull_request", "workflow_dispatch"}
    job = data["jobs"]["labeler"]
    assert job["if"] == (
        "github.event_name == 'workflow_dispatch' || "
        "github.event.pull_request.head.repo.full_name == github.repository"
    )
    assert job["permissions"] == {"contents": "read", "pull-requests": "write"}


def test_labeler_and_conflict_resolver_configs() -> None:
    """Ensure .github/labeler.yml and .github/conflict-resolver.yml match monorepo structure."""
    labeler_path = REPO_ROOT / ".github" / "labeler.yml"
    assert labeler_path.is_file()
    labeler_data = yaml.safe_load(labeler_path.read_text(encoding="utf-8"))
    assert isinstance(labeler_data, dict)
    expected_labels = {
        "documentation",
        "github_actions",
        "core_python",
        "dashboard",
        "personas",
        "tests",
        "security",
        "dependencies",
        "ready-for-beer",
    }
    for label in expected_labels:
        assert label in labeler_data, f"Missing expected label '{label}' in .github/labeler.yml"
    assert labeler_data["ready-for-beer"] == [{"changed-files": [{"any-glob-to-any-file": ["**"]}]}]

    conflict_path = REPO_ROOT / ".github" / "conflict-resolver.yml"
    assert conflict_path.is_file()
    conflict_text = conflict_path.read_text(encoding="utf-8")
    assert "src/**/*.test.ts" not in conflict_text, (
        "Found stale path 'src/**/*.test.ts' in conflict-resolver.yml"
    )
    assert "apps/sak_agent_dashboard" in conflict_text
    assert "tests/" in conflict_text


def test_pr_comment_trigger_steps_never_red_the_run() -> None:
    """Reaction POSTs can 4xx (fork PR comments, duplicate reactions) — the
    Khan trigger steps must be continue-on-error so issue_comment runs stay green."""
    data = yaml.safe_load((WORKFLOWS_DIR / "pr-comment-trigger.yml").read_text(encoding="utf-8"))
    steps = data["jobs"]["check-comment"]["steps"]
    khan_steps = [
        s for s in steps if str(s.get("uses", "")).startswith("Khan/pull-request-comment-trigger")
    ]
    assert len(khan_steps) == 5
    for step in khan_steps:
        assert step.get("continue-on-error") is True, step.get("name", step.get("id"))
