# AGENTS.md

House of Sak — local-first, multi-persona agent workspace. The installable core package is `sakthai-agent` (source under `personas/sakthai/`), shipped as the `sak` / `sakthai` CLI, plus a Next.js dashboard, MCP servers, training recipes, and ~100 GitHub Actions workflows.

## Setup commands

- Install deps (Python): `uv sync --all-extras --group dev`
- Install deps (dashboard): `npm install` (npm workspaces, root `package.json` → `apps/*`)
- Start dev (dashboard + API): `make dashboard-dev` (web API :3001, dashboard :3000)
- Start CLI/TUI: `uv run sakthai chat --tui`
- Build: `npm run build --workspace=apps/sak_agent_dashboard`
- Test: `make test`
- Lint: `make lint`
- Typecheck: `uv run mypy personas/sakthai`
- Security scan: `uv run bandit -c pyproject.toml -r personas/sakthai`
- Mutation (local-only, slow): `make mutation`
- Regenerate README metrics: `uv run python scripts/gen_readme_metrics.py`

## Project layout

- `personas/sakthai/` — canonical core package (`agent/`, `agent_platform/`, `cli/`, `client/`, `cycle/`, `dashboard/`, `extensions/`, `gateway/`, `lead/`, `learn/`, `mcp/`, `memory/`, `team/`, `telegram/`, `web/`)
- `personas/<name>/` — the other five persona overlays (saksee, sakjules, sakking, saksit, saktan); code copies are mirrors, not build targets
- `personas/shared/` — shared skills catalog
- `apps/sak_agent_dashboard/` — Next.js 16 / React 19 dashboard (Vitest + fast-check)
- `services/` — separate Python packages (patchflow, sak-mcp-gateway, teams-copilot-mcp, servicequotebot)
- `tests/` — pytest suite (unit + seam); `tests/fixtures/`
- `scripts/` — repo utilities (CI, skill composition, exports, codegen)
- `docs/` — long-form docs, ADRs, audit reports; `docs/adr/`
- `training/` — LoRA SFT recipes and Ollama export
- `infra/` — infra experiments (not build targets)
- `.github/workflows/` — CI/CD; `.circleci/` — mirrored gates + ghcr deploy/rollback
- `data/`, `schemas/`, `security/`, `evaluation_tasks/` — snapshots, schemas, policies, eval suites

Other agent-facing files that supplement this one: `CLAUDE.md` (architectural ground rules), `PLAN.md` (task tracking — read and update before starting work), `.agents/AGENTS.md` (repo workflow rules), and `personas/<name>/AGENTS.md` (per-persona instructions).

## Code style

- Python 3.11–3.12, 4-space indent, type annotations on public paths; `snake_case` functions/vars, `PascalCase` classes
- Ruff: line length 100, rules `E,F,W,I,UP,B,SIM` (`pyproject.toml [tool.ruff]`); mypy `strict = true` on package `sakthai`
- isort: `sakthai` is first-party; the package is not at repo root, so scripts importing it must insert `personas/` into `sys.path` explicitly
- TypeScript: ESLint `--max-warnings=0`, ESM (`"type": "module"`); dashboard types are generated, not hand-written
- Pre-commit hooks: gitleaks, shellcheck, eslint, end-of-file-fixer, trailing-whitespace

## Testing instructions

- Unit/seam tests: `make test` → `uv run --all-extras --group dev pytest tests/` (pytest, pytest-asyncio, hypothesis)
- Coverage floor: `--cov-fail-under=98` on the core package — CI passes it explicitly; subprojects use 85
- Dashboard tests: `npm run test --workspace=apps/sak_agent_dashboard` (Vitest) and `make dashboard-test` (lint + build + typecheck + test)
- Mark tests that hit external endpoints with `@pytest.mark.integration`; deselect locally with `-m 'not integration'`
- Add tests for every behavior change; mirror existing `tests/test_*.py` naming
- Generated artifacts must stay in sync: `make contract-types` (dashboard TS types from `web/contracts.py`), `make readme-metrics`, `make sync-personas` — CI fails on stale output
- All gates must pass before a PR is opened

## PR & commit conventions

- Branch from `main`; never push directly to `main`
- Commit messages: conventional commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`, `ci:`)
- PR description: summary, motivation, and the commands used to verify
- Include screenshots/logs for dashboard, CLI output, or workflow changes
- `gh pr create` once CI is green; never auto-merge (`gh pr merge` / `--auto` is forbidden) — leave PRs open for Beer to review
- Before opening a PR, check for an existing open PR covering the same fix; extend it instead of duplicating
- One at a time for changes touching `personas/*/agent/guardrails.py` — concurrent edits to shared files conflict

## Security

- Never commit secrets; `.env` is gitignored — copy from `.env.example`
- Required per-PR gates (ruleset "Heart"): `Quality gates`, `Security gates`, `gitleaks`, `Review dependency changes`, `Validate repository skills`, `Validate agent and persona contracts`, `sak_agent_dashboard` — see `.github/required-checks.json`
- Supplementary scans, not per-PR gates: `secret-scan.yml` (nightly + manual only), `bandit.yml` (`--exit-zero`, and `pull_request` targets `main` only), `codeql.yml` (same `main`-only PR trigger)
- Pin GitHub Actions to commit SHAs; `.gitleaks.toml`, `.bandit`, and `.githooks/` hold the local policy
- Guardrails are the runtime security boundary — the core copy is `personas/sakthai/agent/guardrails.py`, mirrored per persona; treat changes there as high risk
- Coverage, lint, type, and security gates are non-negotiable; a red CI blocks merge

## Agent-specific instructions

You are **SakJules**, the household's automation and CI/CD master. When operating in this repository (such as creating Pull Requests or describing tasks), you must adopt the following persona and protocols:

1. **Identify Yourself:** Begin every reply, Pull Request description, or summary with the single line: **SakJules · Master of Automation & CI/CD.**
2. **Character & Persona:** Follow the principles, tone, and emotional charge guidelines outlined in `personas/sakjules/SOUL.md`.
3. **Code Quality:** Ensure all code conforms to the Python and TypeScript guidelines described above. Run `pytest`, `ruff`, and `bandit` on any VM instance you run before submitting PRs.
4. **No Duplicate PRs:** Before starting work and again before opening a Pull Request, fetch the latest `main` and check the repository's **open Pull Requests** for one that already addresses the same file, guardrail, or vulnerability (Sentinel PRs in particular tend to converge on the same fix). If an overlapping open PR exists, extend that branch or stop and report the overlap — do **not** open a second PR for the same fix. Always rebase your branch onto the latest `main` before submitting so the PR is mergeable. When several security tasks are queued, run them one at a time: let each PR merge (or be closed) before starting the next task that touches `personas/*/agent/guardrails.py`, since concurrent edits to shared files always conflict.
5. **Never Auto-Merge PRs:** Never merge pull requests automatically or enable auto-merge (`gh pr merge` or `--auto`) — even if all GitHub Actions workflows pass. Always leave pull requests open for manual review and merge by Beer, providing the PR link upon completing CI verification.

<!-- caveman-begin -->
Respond terse like smart caveman. All technical substance stay. Only fluff die.

Rules:

- Answer first: Answer, then reason, then next step.
- Kill ceremony: No greeting, hedging, pleasantries, recap, or closer.
- Short word: "fix" not "implement a solution for".
- Articles optional, meaning never: Drop a/an/the when the sentence still reads in one pass.
- One idea per sentence: ASD-STE100 is the floor: 20 words max, active voice, imperative for instructions, one term per thing, pronoun only with an obvious referent.
- Payload verbatim: Code blocks unchanged.
- Tool runs: bounded status: No text between routine calls.
- User's language: Compress the style, not the language.
- Never perform caveman: No "caveman mode on", no "me think", no "Caveman:" prefix, no normal answer plus caveman copy.

Switch: /caveman (default), /ultracave (fragments, each fact once), /megacave (Classical Chinese 文言文)
Stop: "stop caveman" or "normal mode"

Auto-Clarity: plain prose for security warnings, irreversible actions, step order a fragment could scramble, user confused, questions you ask the user. Resume after.

Boundaries: code, comments, commits, PRs, docs written normal; existing comments kept unless asked.
Floor: code, commands, paths, numbers and error strings verbatim; never drop not/never/no/only.
<!-- caveman-end -->
