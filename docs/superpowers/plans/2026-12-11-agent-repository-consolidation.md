# Agent Repository Consolidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build one verified integration branch from canonical `Sak` containing the useful agent, CI, and Claude changes without altering the source workspaces.

**Architecture:** Work only in `/home/sak/Sak-consolidation`. Import source changes by explicit commit or diff, keep each source family in its own task, and use tests/static checks as gates before the next family is integrated.

**Tech Stack:** Git worktrees, Python 3.12 repo environment, pytest, Ruff, YAML parsing, CircleCI configuration, Markdown/Claude instruction files.

**Spec:** `docs/superpowers/specs/2026-12-11-agent-repository-consolidation-design.md`

## Global Constraints

- Canonical base is `Sak` at commit `332959e`.
- Source workspaces remain unchanged and no generated caches/logs are imported.
- `Sak-agents-p12` is the authoritative agent-skills source; do not separately import the overlapping `Sak-agents-unify` subset.
- No push, shared-branch merge, image publication, credential change, or destructive cleanup.
- Deployment secrets must remain environment variables and must not appear in command output or committed files.

## Review Focus

- Conflicting edits to `.circleci/config.yml`: smarter-testing gates and deployment jobs must both remain valid.
- Agent skill consolidation across six personas: imports, paths, and inventory tests must remain consistent.
- CircleCI shell commands: absent credentials, failed Docker commands, and failure-marker paths must fail safely without leaking secrets.
- Claude hook path matching: both root-relative and absolute project paths must continue to format only intended Python files.
- Dirty/generated source artifacts: caches and build logs must not enter the integration branch.

### Task 1: Preserve canonical smarter-testing changes

**Files:**
- Modify: `.circleci/config.yml`
- Create/modify: `.circleci/test-suites.yml`
- Do not import: `.mypy_cache/`, `apps/sak_agent_dashboard/build.log`

**Interfaces:** Produces the CI baseline consumed by Task 3; its smarter-testing command must remain `circleci testsuite run "ci tests"`, with the full-suite locked pytest coverage check at 98%.

- [ ] Step 1: Capture the tracked diff from `/home/sak/Sak` for the two CircleCI files without changing the source checkout.
- [ ] Step 2: Apply the captured diff in the isolated worktree and verify that generated cache/log artifacts are absent.
- [ ] Step 3: Parse both YAML files and run `git diff --check`.
- [ ] Step 4: Run the focused repository tests covering CI configuration and record the result.
- [ ] Step 5: Commit `ci: preserve smarter testing configuration`.

### Task 2: Integrate the authoritative agent-skills consolidation

**Files:**
- Modify: files represented by commits `91c48dd..0e433a2` from `/home/sak/Sak-agents-p12`
- Test: `tests/test_skills_inventory.py`, `tests/test_memory_skills_consolidated.py`, and affected repository-layout tests

**Interfaces:** Consumes Task 1's clean integration branch; produces the consolidated shared memory skills, ADR, inventory script, metrics updates, and CI SDK setup.

- [ ] Step 1: Inspect the six source commits and verify they are based on the canonical history.
- [ ] Step 2: Cherry-pick the six commits in chronological order, stopping for explicit conflict resolution if needed.
- [ ] Step 3: Run the new inventory and memory-consolidation tests; confirm removed duplicate skill paths are no longer referenced.
- [ ] Step 4: Run Ruff on changed Python files and `git diff --check`.
- [ ] Step 5: Commit any conflict-resolution corrections as `fix: reconcile agent skills consolidation` if required.

### Task 3: Integrate CircleCI deployment changes

**Files:**
- Modify: `.circleci/config.yml`, `Dockerfile`
- Create: `.circleci/rollback.yml`, `scripts/ci/`, `tests/test_circleci_deploy_config.py`

**Interfaces:** Consumes Task 1's CircleCI config and preserves its test/lint/security gates; produces deploy, validation, rollback, and configuration-test behavior.

- [ ] Step 1: Capture tracked and untracked source changes from `/home/sak/Sak-circleci` without modifying that workspace.
- [ ] Step 2: Merge the deployment additions into the existing smarter-testing config, retaining both workflows and the Python 3.12 Docker pin.
- [ ] Step 3: Inspect all shell paths for quoted variables, environment-only credentials, and safe failure handling; add no credentials.
- [ ] Step 4: Run YAML parsing, the deployment-config tests, shell syntax checks, and `git diff --check`.
- [ ] Step 5: Commit `ci: add CircleCI deployment workflow`.

### Task 4: Integrate Claude instruction cleanup

**Files:**
- Modify: `.claude/agents/sak-family-agent-developer.md`, `.claude/settings.json`, `CLAUDE.md`
- Create: `.github/CLAUDE.md` only if present in the source workspace and validated as intentional

**Interfaces:** Consumes the consolidated repository layout from Task 2; produces instruction files whose paths and tool settings match the final layout.

- [ ] Step 1: Capture the source diff and new `.github/CLAUDE.md` from `/home/sak/Sak-claude-md-trim`.
- [ ] Step 2: Apply the documentation and hook changes without removing current operational safeguards or factual repository guidance.
- [ ] Step 3: Validate JSON syntax, inspect Markdown links/structure, and verify hook glob coverage for relative and absolute paths.
- [ ] Step 4: Commit `docs: consolidate Claude repository guidance`.

### Task 5: Whole-branch verification and handoff

**Files:**
- Verify all changed files; do not add new product code.

**Interfaces:** Consumes Tasks 1–4 and produces a reviewable branch plus an integration report.

- [ ] Step 1: Run `git status --short --branch`, `git diff --check`, and a diff-stat review against the merge base.
- [ ] Step 2: Run the applicable Python tests, Ruff checks/format checks, YAML/JSON parsing, and shell syntax checks.
- [ ] Step 3: Confirm no caches, build logs, credentials, or unrelated files are tracked.
- [ ] Step 4: Run the final security-oriented review of CI shell commands and Docker changes.
- [ ] Step 5: Commit only verification fixes, if any, and report the branch, commits, tests, conflicts, and deferred risks.
