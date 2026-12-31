"""Guards for the CI consolidation in PLAN.md §39.

- T1: every required status check has exactly one unconditional
  ``pull_request`` producer.
- T2: the ``Quality gates`` aggregator in ``ci.yml`` depends on ``lint`` and
  ``test`` instead of re-running pytest, and its shell check exits 0 if and
  only if every upstream dependency succeeded.
- T4: a ratchet on the number of workflows every pull request starts.
- T5: no automatically triggered workflow pushes to pull request branches.
- T6: only allowlisted workflows trigger on ``pull_request_target``, and none
  of them checks out code.
- T7: a register of the jobs that upload results to code scanning.
- T8: person-typed comment commands go through one router workflow.
"""

from __future__ import annotations

import itertools
import json
import re
import shlex
import subprocess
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
# T2: Quality gates aggregator structure and behavior
# ---------------------------------------------------------------------------

_NEEDS_RESULT_RE = re.compile(r"^\$\{\{\s*needs\.([A-Za-z0-9_-]+)\.result\s*\}\}$")


def _quality_gates_job() -> tuple[dict[str, Any], dict[str, Any]]:
    workflows = _workflows()
    ci = workflows["ci.yml"]
    for filename, workflow in workflows.items():
        if filename == "ci.yml":
            continue
        names = {check_name(jid, j) for jid, j in (workflow.get("jobs") or {}).items()}
        assert "Quality gates" not in names, (
            f"{filename} must not keep a duplicate 'Quality gates' job."
        )
    matches = [
        (jid, job)
        for jid, job in (ci.get("jobs") or {}).items()
        if check_name(jid, job) == "Quality gates"
    ]
    assert len(matches) == 1, f"Expected one 'Quality gates' job in ci.yml, found {len(matches)}."
    return ci, matches[0][1]


def test_quality_gates_aggregates_lint_and_test_without_rerunning_pytest() -> None:
    ci, agg = _quality_gates_job()
    jobs = ci["jobs"]

    assert agg.get("if") == "always()", (
        "Quality gates must run with `if: always()` so upstream failures report red, not skipped."
    )

    raw_needs = agg.get("needs")
    needs = [raw_needs] if isinstance(raw_needs, str) else list(raw_needs or [])
    assert set(needs) >= {"lint", "test"}, (
        f"Quality gates must depend on both 'lint' and 'test', got needs={needs!r}."
    )
    for dep in needs:
        assert dep in jobs, f"Quality gates depends on missing job {dep!r} in ci.yml."

    # Verify lint and test actually enforce the expected quality bar.
    lint_runs = "\n".join(str(s.get("run", "")) for s in jobs["lint"].get("steps") or [])
    for tool in ("ruff check", "ruff format --check", "mypy", "bandit", "gen_readme_metrics.py"):
        assert tool in lint_runs, f"ci.yml:lint missing {tool!r}"

    test_runs = "\n".join(str(s.get("run", "")) for s in jobs["test"].get("steps") or [])
    assert "--cov-fail-under=99.8" in test_runs, "ci.yml:test must enforce --cov-fail-under=99.8"
    assert "services/patchflow/tests/" in test_runs, "ci.yml:test must run PatchFlow tests"

    # The aggregator itself must not re-run pytest/linters or inject ${{ }} directly into shell.
    agg_steps = agg.get("steps") or []
    assert agg_steps, "Quality gates must have at least one verification step."
    agg_runs = "\n".join(str(s.get("run", "")) for s in agg_steps)
    for forbidden in ("pytest", "ruff", "mypy", "bandit", "${{"):
        assert forbidden not in agg_runs, (
            f"Quality gates aggregator must not contain {forbidden!r} in run scripts."
        )


def test_quality_gates_aggregator_behavior_matrix() -> None:
    """Execute the real Quality gates shell step across every upstream result combination."""
    _, agg = _quality_gates_job()
    raw_needs = agg.get("needs")
    needs = [raw_needs] if isinstance(raw_needs, str) else list(raw_needs or [])

    steps = [s for s in (agg.get("steps") or []) if isinstance(s, dict) and s.get("run")]
    assert len(steps) == 1, f"Expected one shell step in Quality gates, found {len(steps)}."
    step = steps[0]
    script = str(step["run"])
    step_env = step.get("env") or {}

    dep_to_var: dict[str, str] = {}
    for var, expr in step_env.items():
        match = _NEEDS_RESULT_RE.match(str(expr).strip())
        if match:
            dep_to_var[match.group(1)] = str(var)

    missing_wiring = set(needs) - set(dep_to_var)
    assert not missing_wiring, (
        f"Quality gates step env is missing needs.*.result wiring for: {sorted(missing_wiring)}"
    )

    # Every combination of GitHub job outcomes (plus unset/empty) must fail closed
    # unless EVERY required upstream job reported 'success'.
    outcomes = ("success", "failure", "cancelled", "skipped", "")
    ordered_deps = sorted(dep_to_var)
    for combo in itertools.product(outcomes, repeat=len(ordered_deps)):
        env = {dep_to_var[dep]: val for dep, val in zip(ordered_deps, combo, strict=True)}
        proc = subprocess.run(
            ["bash", "-c", script],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        expected_pass = all(val == "success" for val in combo)
        if expected_pass:
            assert proc.returncode == 0, (
                f"Aggregator rejected all-success combo {env}: rc={proc.returncode} "
                f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
            )
        else:
            assert proc.returncode != 0, (
                f"Aggregator falsely PASSED on non-success combo {env}: "
                f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
            )


# ---------------------------------------------------------------------------
# T3: all required checks consolidated into ci.yml with tested change detector
# ---------------------------------------------------------------------------


def test_all_required_checks_live_in_ci_yml_with_tested_change_detector() -> None:
    contexts = set(json.loads(REQUIRED_CHECKS.read_text(encoding="utf-8"))["contexts"])
    ci = _workflows()["ci.yml"]
    ci_jobs = ci.get("jobs") or {}
    ci_check_names = {check_name(jid, job) for jid, job in ci_jobs.items()}
    missing = contexts - ci_check_names
    assert not missing, f"ci.yml is missing required ruleset Heart checks: {sorted(missing)}"

    # PRs to non-main branches must still trigger ci.yml so gitleaks scans their history.
    pr_trigger = triggers(ci).get("pull_request") or {}
    assert "branches" not in pr_trigger, (
        "ci.yml pull_request must not filter by branches so gitleaks scans PRs to non-main branches."
    )

    changes_job = ci_jobs.get("changes") or {}
    changes_steps = changes_job.get("steps") or []
    checkout_steps = [
        s for s in changes_steps if str(s.get("uses", "")).startswith("actions/checkout@")
    ]
    assert len(checkout_steps) == 1, "ci.yml:changes must check out the repository."
    assert "if" not in checkout_steps[0], (
        "ci.yml:changes checkout must not be gated to pull_request; push/dispatch runs need scripts/ci_changes.py."
    )
    changes_runs = "\n".join(str(s.get("run", "")) for s in changes_steps)
    assert "scripts/ci_changes.py" in changes_runs, (
        "ci.yml:changes must delegate path classification to scripts/ci_changes.py (T3)."
    )
    assert set((changes_job.get("outputs") or {}).keys()) >= {"apps", "contracts", "docker"}

    # Every required check that depends on `changes` must fail closed instead of skipping.
    for jid, job in ci_jobs.items():
        if check_name(jid, job) not in contexts:
            continue
        raw_needs = job.get("needs")
        needs = [raw_needs] if isinstance(raw_needs, str) else list(raw_needs or [])
        if "changes" in needs:
            assert job.get("if") == "always()", (
                f"Required job ci.yml:{jid} needs `changes` and must set `if: always()` "
                "so a Detect changes failure does not silently skip the required check."
            )
            steps = job.get("steps") or []
            has_guard = any(
                "needs.changes.result" in str(s.get("if", ""))
                or any("needs.changes.result" in str(v) for v in (s.get("env") or {}).values())
                for s in steps
            )
            assert has_guard, (
                f"Required job ci.yml:{jid} must check needs.changes.result and fail closed."
            )


# ---------------------------------------------------------------------------
# T4: pull request fan-out ratchet
# ---------------------------------------------------------------------------

# Workflows that start on every pull request: a PR trigger and no
# `pull_request` path filter. Lower this when you remove one; raise it only
# with a reason in PLAN.md §39.
# Lowered 34 -> 29 in §39 Phase 3 (folded repository-security-quality.yml,
# dependency-review.yml, apps.yml, sak-family-agent-contract.yml, and
# secret-scan.yml's per-PR gitleaks job into ci.yml).
# Raised 22 -> 24 for the Claude Code workflows (claude.yml,
# claude-code-review.yml); see PLAN.md §39.
# Lowered 24 -> 18 in §39 Phase 4 (ready-for-beer folded into labeler.yml; five
# label-only workflows and github-ci-bot's PR trigger removed).
# Lowered 18 -> 17 in §39 Phase 1b (root npm workspace and
# dependabot-lockfile-fixer.yml removed).
PR_FANOUT_BUDGET = 17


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


def test_claude_review_cannot_run_code_or_see_forks() -> None:
    """A prompt injection in a PR must find no shell, no OIDC token and no fork run."""
    job = _workflows()["claude-code-review.yml"]["jobs"]["claude-review"]
    assert "head.repo.full_name == github.repository" in job["if"]
    assert job["permissions"] == {"contents": "read", "pull-requests": "write"}

    step = next(s for s in job["steps"] if s.get("id") == "claude-review")
    args = shlex.split(step["with"]["claude_args"])
    options = dict(zip(args[::2], args[1::2], strict=True))
    assert options["--permission-mode"] == "dontAsk"
    # .claude/settings.json allows `uv run`, `git` and `gh`; only a deny overrides it.
    # The action writes the job token into `.git/config`, inside the readable checkout.
    assert {
        "Read(./.git/**)",
        "Bash",
        "Edit",
        "Write",
        "NotebookEdit",
        "WebFetch",
        "WebSearch",
        "Agent",
    } <= set(options["--disallowedTools"].split(","))
    assert set(options["--allowedTools"].split(",")) == {
        "Read(./**)",
        "mcp__github__get_pull_request_diff",
        "mcp__github__get_pull_request_files",
        "mcp__github__add_issue_comment",
        "mcp__github_inline_comment__create_inline_comment",
    }


def test_claude_review_failure_is_visible() -> None:
    """A review that never ran must not show green."""
    job = _workflows()["claude-code-review.yml"]["jobs"]["claude-review"]
    step = next(s for s in job["steps"] if s.get("id") == "claude-review")
    assert not job.get("continue-on-error")
    assert not step.get("continue-on-error")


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
# T6: pull_request_target only where allowlisted
# ---------------------------------------------------------------------------


# Workflows allowed to trigger on `pull_request_target`, each with its reason.
# Every entry must also never check out code (test below): the event runs with a
# write-scoped token, so it is safe only while no PR-controlled code runs.
PULL_REQUEST_TARGET_ALLOWLIST = {
    "labeler.yml": (
        'GitHub refuses to start it on pull_request in this repository ("Event '
        "'pull_request' is not allowed to trigger Actions workflows\"); it runs "
        "actions/labeler only, which reads its config from the base ref."
    ),
}


def _pull_request_target_workflows() -> set[str]:
    return {n for n, wf in _workflows().items() if "pull_request_target" in triggers(wf)}


def test_no_pull_request_target() -> None:
    offenders = sorted(_pull_request_target_workflows() - set(PULL_REQUEST_TARGET_ALLOWLIST))
    assert not offenders, (
        "pull_request_target runs with a write token on PR events; use pull_request "
        f"and job-level permissions instead (PLAN.md §39 T6): {offenders}"
    )


def test_pull_request_target_allowlist_is_current() -> None:
    stale = sorted(set(PULL_REQUEST_TARGET_ALLOWLIST) - _pull_request_target_workflows())
    assert not stale, f"Remove from PULL_REQUEST_TARGET_ALLOWLIST: {stale}"


def test_pull_request_target_workflows_never_check_out_code() -> None:
    workflows = _workflows()
    for name in sorted(_pull_request_target_workflows()):
        for job_id, job in workflows[name].get("jobs", {}).items():
            uses = [str(step.get("uses", "")) for step in job.get("steps", []) or []]
            assert not any(u.startswith("actions/checkout@") for u in uses), (
                f"{name}:{job_id} checks out code on pull_request_target"
            )
            assert "uses" not in job, f"{name}:{job_id} calls another workflow"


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
    ("microsoft-security-devops.yml", "msdo"),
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


def test_msdo_jobs_upload_their_sarif() -> None:
    """The MSDO action only writes a file, so its job must upload that file."""
    checked = 0
    for filename, workflow in _workflows().items():
        for job_id, job in (workflow.get("jobs") or {}).items():
            steps = job.get("steps") or []
            for step in steps:
                if not str(step.get("uses", "")).startswith("microsoft/security-devops-action@"):
                    continue
                checked += 1
                wanted = f"${{{{ steps.{step.get('id')}.outputs.sarifFile }}}}"
                assert any(
                    str(later.get("uses", "")).startswith("github/codeql-action/upload-sarif@")
                    and (later.get("with") or {}).get("sarif_file") == wanted
                    for later in steps
                ), f"{filename}:{job_id} scans but never uploads its findings"
    assert checked


def test_sarif_uploads_use_our_pinned_action() -> None:
    """A third-party action's bundled uploader is not covered by our pins or Dependabot."""
    for filename, workflow in _workflows().items():
        for job_id, job in (workflow.get("jobs") or {}).items():
            for step in job.get("steps") or []:
                bundled = str((step.get("with") or {}).get("upload-sarif", "")).lower()
                assert bundled != "true", f"{filename}:{job_id} uses a bundled SARIF uploader"


def test_automatic_sarif_producers_are_not_cancelled_on_main() -> None:
    workflows = _workflows()
    for filename, _ in SARIF_PRODUCERS:
        workflow = workflows[filename]
        # PyYAML reads the bare key `on` as True.
        triggers = workflow.get("on", workflow.get(True)) or {}
        if "push" in triggers:
            cancel = (workflow.get("concurrency") or {}).get("cancel-in-progress", False)
            assert cancel is not True, f"{filename} can cancel its own analysis of main"


# ---------------------------------------------------------------------------
# T8: one comment router
# ---------------------------------------------------------------------------

# Workflows allowed to trigger on `issue_comment`, each with its reason.
ISSUE_COMMENT_ALLOWLIST = {
    "comment-router.yml": "The one router for person-typed chat commands (PLAN.md §39 Phase 4).",
    "claude.yml": (
        "Also triggers on three other events; claude-code-action not verified under workflow_call."
    ),
}


def _issue_comment_workflows() -> set[str]:
    return {n for n, wf in _workflows().items() if "issue_comment" in triggers(wf)}


def test_issue_comment_workflows_are_allowlisted() -> None:
    extra = sorted(_issue_comment_workflows() - set(ISSUE_COMMENT_ALLOWLIST))
    assert not extra, f"Route these through comment-router.yml: {extra}"


def test_issue_comment_allowlist_is_current() -> None:
    stale = sorted(set(ISSUE_COMMENT_ALLOWLIST) - _issue_comment_workflows())
    assert not stale, f"Remove from ISSUE_COMMENT_ALLOWLIST: {stale}"
