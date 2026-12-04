"""Guards for the CI consolidation in PLAN.md §39.

- T1: every required status check has exactly one unconditional
  ``pull_request`` producer.
- T4: a ratchet on the number of workflows every pull request starts.
- T5: no automatically triggered workflow pushes to pull request branches.
- T7: a register of the jobs that upload results to code scanning.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
REQUIRED_CHECKS = REPO_ROOT / ".github" / "required-checks.json"

PR_EVENTS = frozenset(
    {
        "pull_request",
        "pull_request_target",
        "pull_request_review",
        "pull_request_review_comment",
    }
)

# Events that start a run without anyone asking for it. `issue_comment`,
# `workflow_dispatch` and `workflow_call` are left out: a person (or a calling
# workflow, checked through its own triggers) asks for those runs.
AUTOMATIC_EVENTS = PR_EVENTS | {
    "push",
    "schedule",
    "workflow_run",
    "merge_group",
    "check_run",
    "check_suite",
    "status",
}


def _workflows() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for path in sorted([*WORKFLOWS_DIR.glob("*.yml"), *WORKFLOWS_DIR.glob("*.yaml")]):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            found[path.name] = data
    return found


def triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    """The workflow's `on:` block as a mapping (PyYAML reads `on` as True)."""
    on = workflow.get("on", workflow.get(True))
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return dict.fromkeys(on)
    return on or {}


def check_name(job_id: str, job: dict[str, Any]) -> str:
    """The status check name a job reports (matrix suffixes not included)."""
    return str(job.get("name", job_id))


# ---------------------------------------------------------------------------
# T1: required checks
# ---------------------------------------------------------------------------


def test_required_checks_have_one_unconditional_pull_request_producer() -> None:
    contexts = json.loads(REQUIRED_CHECKS.read_text(encoding="utf-8"))["contexts"]
    assert contexts, "required-checks.json lists no contexts"

    producers: dict[str, list[tuple[str, str, dict[str, Any], dict[str, Any]]]] = {
        context: [] for context in contexts
    }
    for filename, workflow in _workflows().items():
        on = triggers(workflow)
        if "pull_request" not in on:
            continue
        for job_id, job in (workflow.get("jobs") or {}).items():
            name = check_name(job_id, job)
            if name in producers:
                producers[name].append((filename, job_id, job, on["pull_request"] or {}))

    for context, found in producers.items():
        where = [f"{f}:{j}" for f, j, _, _ in found]
        assert len(found) == 1, (
            f"Required check {context!r} must have exactly one pull_request producer, found {where}. "
            "None means no PR can merge; more than one means either job can satisfy the gate."
        )
        filename, job_id, job, pr = found[0]
        assert not {"paths", "paths-ignore"} & set(pr), (
            f"{filename}: a path filter on pull_request means PRs that skip it never get "
            f"{context!r}, so they cannot merge. Gate inside the job instead."
        )
        if "branches" in pr:
            assert "main" in pr["branches"], f"{filename}: pull_request must cover main"
        assert "main" not in pr.get("branches-ignore", []), f"{filename}: must not ignore main"
        if "types" in pr:
            missing = {"opened", "synchronize", "reopened"} - set(pr["types"])
            assert not missing, f"{filename}: pull_request types lack {sorted(missing)}"
        assert job.get("if") in (None, "always()"), (
            f"{filename}:{job_id} has `if: {job.get('if')}`. A skipped job reports success, "
            f"so {context!r} would pass without running."
        )
        assert "strategy" not in job, (
            f"{filename}:{job_id} is a matrix job; its checks are named "
            f"'{context} (<value>)' and never match {context!r}."
        )


# ---------------------------------------------------------------------------
# T4: pull request fan-out ratchet
# ---------------------------------------------------------------------------

# Workflows that start on every pull request: a PR trigger and no
# `pull_request` path filter. Lower this when you remove one; raise it only
# with a reason in PLAN.md §39.
PR_FANOUT_BUDGET = 33


def _pr_fanout() -> list[str]:
    names = []
    for filename, workflow in _workflows().items():
        on = triggers(workflow)
        events = PR_EVENTS & set(on)
        if not events:
            continue
        pr = on.get("pull_request") or {}
        if events == {"pull_request"} and {"paths", "paths-ignore"} & set(pr):
            continue
        names.append(filename)
    return names


def test_pr_fanout_within_budget() -> None:
    fanout = _pr_fanout()
    assert len(fanout) <= PR_FANOUT_BUDGET, (
        f"{len(fanout)} workflows start on every PR, over the budget of {PR_FANOUT_BUDGET}. "
        "Gate the new one with a path filter, fold it into an existing workflow, "
        "or raise PR_FANOUT_BUDGET with a reason in PLAN.md §39.\n" + "\n".join(fanout)
    )


def test_pr_fanout_budget_is_tight() -> None:
    fanout = _pr_fanout()
    assert len(fanout) >= PR_FANOUT_BUDGET - 2, (
        f"Only {len(fanout)} workflows start on every PR; lower PR_FANOUT_BUDGET "
        f"from {PR_FANOUT_BUDGET} to {len(fanout)} so the ratchet holds."
    )


# ---------------------------------------------------------------------------
# T5: no automatic pushes to PR branches
# ---------------------------------------------------------------------------

# Text that marks a workflow as writing to pull request branches.
BRANCH_WRITE_MARKERS = (
    "/update-branch",  # REST: PUT /repos/{owner}/{repo}/pulls/{n}/update-branch
    "auto_update_pr_branch.py",
    "reusable-update-pr-branches.yml",
    "dependabot-lockfile-fixer@",
    "git-auto-commit-action@",
    "autofix-ci/action@",
)

# Automatic workflows allowed to keep a marker, each with its reason.
BRANCH_WRITE_ALLOWLIST = {
    "daily-workspace-status.yml": (
        "Calls update-branch only for dirty or conflicting PRs, which GitHub refuses "
        "to update, so it never pushes."
    ),
    "dependabot-lockfile-fixer.yml": (
        "Pushes a lockfile refresh to Dependabot PRs; pending PLAN.md §39 Phase 1b "
        "(single dashboard lockfile)."
    ),
}


def _automatic_branch_writers() -> dict[str, list[str]]:
    writers = {}
    for filename, workflow in _workflows().items():
        if not AUTOMATIC_EVENTS & set(triggers(workflow)):
            continue
        text = (WORKFLOWS_DIR / filename).read_text(encoding="utf-8")
        hits = [marker for marker in BRANCH_WRITE_MARKERS if marker in text]
        if hits:
            writers[filename] = hits
    return writers


def test_no_automatic_pushes_to_pr_branches() -> None:
    offenders = {
        name: hits
        for name, hits in _automatic_branch_writers().items()
        if name not in BRANCH_WRITE_ALLOWLIST
    }
    assert not offenders, (
        "These workflows write to PR branches on an automatic trigger. Each bot "
        "commit leaves the PR's runs waiting for approval; run them on request "
        f"(`issue_comment` or `workflow_dispatch`) instead: {offenders}"
    )


def test_branch_write_allowlist_is_current() -> None:
    stale = sorted(set(BRANCH_WRITE_ALLOWLIST) - set(_automatic_branch_writers()))
    assert not stale, f"Remove from BRANCH_WRITE_ALLOWLIST, no longer needed: {stale}"


# ---------------------------------------------------------------------------
# T7: code-scanning producers
# ---------------------------------------------------------------------------

# A code-scanning analysis is keyed by workflow path and job id. An alert closes
# only when a newer analysis under the same key stops reporting it, so renaming,
# moving or deleting one of these jobs freezes its open alerts. Change this
# register only together with a plan for those alerts.
SARIF_PRODUCERS = {
    ("bandit.yml", "bandit"),
    ("codeql.yml", "analyze"),
    ("ossar.yml", "OSSAR-Scan"),
    ("patchbot-scanner.yml", "scan"),
    ("scorecard.yml", "analysis"),
}

SARIF_ACTIONS = ("github/codeql-action/upload-sarif", "github/codeql-action/analyze")


def _uploads_sarif(step: dict[str, Any]) -> bool:
    uses = str(step.get("uses", "")).split("@")[0]
    with_ = step.get("with") or {}
    return uses in SARIF_ACTIONS or str(with_.get("upload-sarif", "")).lower() == "true"


def _sarif_producers() -> set[tuple[str, str]]:
    found = set()
    for filename, workflow in _workflows().items():
        for job_id, job in (workflow.get("jobs") or {}).items():
            if any(_uploads_sarif(step) for step in job.get("steps") or []):
                found.add((filename, job_id))
    return found


def test_code_scanning_producers_match_register() -> None:
    found = _sarif_producers()
    assert found == SARIF_PRODUCERS, (
        f"Unregistered producers: {sorted(found - SARIF_PRODUCERS)}; "
        f"missing producers: {sorted(SARIF_PRODUCERS - found)}. "
        "A missing producer leaves its alerts open for good (CLAUDE.md, CI)."
    )
