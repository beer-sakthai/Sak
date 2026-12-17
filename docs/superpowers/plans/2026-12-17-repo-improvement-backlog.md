# Repo Improvement Backlog (Deep Check 2026-12-17) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Act on every actionable finding from the 2026-12-17 deep repo check of `beer-sakthai/Sak`, in priority order: close the stale issue, sweep merged branches, then land the highest-value code-level backlog items from `PLAN.md` as tested PRs squash-merged to `main`.

**Architecture:** No production-code redesign. Tasks 1–2 are GitHub/git operations (no PR). Tasks 3–6 are test-only or small fixes on new branches, each with a conventional-commit PR title, guard tests where behavior is pinned, local `ruff` + targeted `pytest` before push, then wait for all required checks green and squash-merge. Never push directly to `main`; never close/delete a branch whose PR did not merge.

**Tech Stack:** GitHub CLI / `connector_github_app` tools, pytest, ruff, `scripts/run_mutation.py`, coverage via `pytest --cov=personas/sakthai --cov-report=json`.

**Spec:** Deep-check report of 2026-12-17 (main @ `02bc09e`, 0 open PRs, main CI green, ruff clean, 140 workflows valid) + `PLAN.md` open items at lines 50, 51, 61, 128, 242–250, 623.

## Scope

In:

- Task 1 — close issue #185 (fixed by merged PR #186).
- Task 2 — delete the two remote branches whose PRs merged (`claude/labeling-spelling-…`, `claude/loving-noether-…`, both verified merged via `git cherry`).
- Task 3 — kill the 5 surviving mutants in `giturl.validate_git_url` (PLAN.md line 50), test-only.
- Task 4 — kill surviving mutants in the three remaining guardrail helpers (PLAN.md line 50), test-only.
- Task 5 — OpenCode session-ID rotation on `/reset` and `/new` in chat REPL + TUI (PLAN.md line 243), with tests and persona sync.
- Task 6 — Telegram per-chat run serialization with `asyncio.Lock` (PLAN.md line 249), with regression test and persona sync.
- Task 7 — coverage: next module batch toward the 100% goal (PLAN.md line 51), measured via `--cov-report=json`, gate stays `--cov-fail-under=96`.

Out, and why:

- Version bump to 2.8.0 (PLAN.md line 623): waits on Beer's merge decision for PR #109.
- Model v4 retrain (PLAN.md line 61): training run, not a repo change.
- All "GitHub Repository Settings" items (PLAN.md lines 129–130, 575, 577): Beer-only settings, not code.
- Full 6,305-test suite locally (~2.5 h): CI is the full-suite gate; locally run targeted subsets only.

## Tasks

- [ ] **Task 1 — Close issue #185.** Comment: fixed by #186 (`02bc09e`); nightly `Verify Public HF Assets` now checks `Nanthasit/sakthai-combined-v13` (HTTP 200) and the v6 401 is historical. Close via `gh issue close 185 --repo beer-sakthai/Sak -c "..."`. Verify: `gh issue view 185 --json state` → `CLOSED`.
- [ ] **Task 2 — Sweep merged branches.** `git push origin --delete claude/labeling-spelling-179745766732742 claude/loving-noether-88wtdp` after re-verifying `git cherry origin/main <branch>` shows all `-`. Also prune stale local branches. Verify: `gh api repos/beer-sakthai/Sak/branches --jq '.[].name'` → only `main`.
- [ ] **Task 3 — `giturl.validate_git_url` mutants.** New branch `fix/mutation-giturl`. Run `uv run python scripts/run_mutation.py --source personas/sakthai/giturl.py`; add behavioral assertions to `tests/test_giturl.py` (or a new `tests/test_giturl_mutants.py`) killing all 5 survivors of `validate_git_url`. Verify: rerun mutation script → 0 survivors for that function; `uv run ruff check .` clean; `uv run pytest tests -k giturl -q` green. PR title `test(giturl): kill validate_git_url mutation survivors`; wait green; squash-merge.
- [ ] **Task 4 — Guardrail helper mutants.** Branch `fix/mutation-guardrails-helpers`. Same loop for `_split_top_level_statements`, `_check_nested_wrapper_commands`, `_check_transparent_wrapper` in `personas/sakthai/agent/guardrails.py`, extending `tests/test_guardrails_parser_helpers.py`. Verify: mutation rerun shows 0 survivors for the three helpers; `pytest -k guardrail` green; ruff clean. PR `test(guardrails): kill shell-parser helper mutation survivors`; wait green; squash-merge.
- [ ] **Task 5 — OpenCode session rotation.** Branch `fix/opencode-session-rotation`. In the chat REPL and TUI, rotate the pinned OpenCode session ID on `/reset` and `/new` (TUI `/new` must also clear `prior_messages`); delegated personas keep getting their own session; document that `SAKTHAI_OPENCODE_SESSION` overrides per-conversation IDs. Tests in `tests/test_cli_auth.py`; sync personas. Verify: targeted pytest green, ruff clean. PR `fix(cli): rotate OpenCode session id on /reset and /new`; wait green; squash-merge.
- [ ] **Task 6 — Telegram per-chat serialization.** Branch `fix/telegram-run-lock`. Serialize agent runs per chat with an `asyncio.Lock`; on `sqlite3.OperationalError` reply generically with a traceback logged (PLAN.md line 249 follow-up). Regression test; sync personas. Verify: targeted pytest green, ruff clean. PR `fix(telegram): serialize runs per chat with asyncio.Lock`; wait green; squash-merge.
- [ ] **Task 7 — Coverage batch.** Branch `test/coverage-next-batch`. Measure `uv run pytest tests --cov=personas/sakthai --cov-branch --cov-report=json -q` (use CI for the full run; locally pick the lowest-coverage first-party modules from the json report), add behavioral tests only (no `# pragma: no cover`), list any genuinely unreachable lines in the PR description for a decision. Verify: coverage % strictly up, `--cov-fail-under=96` gate passes, ruff clean. PR `test(coverage): close next uncovered module batch`; wait green; squash-merge.

## Standing rules for every task

1. Conventional-commit PR title (Lint PR Title gate).
2. Run `uv run ruff check .` and the targeted `uv run pytest tests -k <area> -q` locally before pushing.
3. Wait until every latest check run per name is `success`/`skipped` (ignore stale `cancelled` superseded by a newer run of the same name); then `mergeable_state` clean; squash-merge to `main` with the conventional title as `commit_title`; verify `state: closed, merged: true`.
4. Never force-push, never push to `main`, never commit secrets, never delete/close a branch whose PR did not merge.
5. Update `PLAN.md` checkboxes (`[/]` → `[x]` with date) in the same PR that lands each item.
