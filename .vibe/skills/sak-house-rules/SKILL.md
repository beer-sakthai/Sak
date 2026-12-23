---
name: sak-house-rules
description: Use when working in the beer-sakthai/Sak repository and needing House of Sak setup, layout, testing, pull-request, or security conventions.
---

# House of Sak — Vibe working rules

Full details: `AGENTS.md` (root), `CLAUDE.md`, `PLAN.md`. This file is the quick-reference.

## Setup & common commands

- Python deps: `uv sync --all-extras --group dev`
- Dashboard deps: `npm install` (workspaces under `apps/*`)
- Test: `make test` (pytest, `--cov-fail-under=99.8` on core package)
- Lint: `make lint` (ruff line-length 100, rules `E,F,W,I,UP,B,SIM`; mypy strict on `personas/sakthai`; bandit)
- Typecheck: `uv run mypy personas/sakthai`
- Persona trees must stay in sync: `make sync-personas`, `make compose-personas`, `make contract-types`, `make readme-metrics` — CI fails on stale generated output

## Layout

- `personas/sakthai/` — canonical core package (`sak`/`sakthai` CLI); the other five personas are mirrors, not build targets
- `personas/shared/skills/` — shared skill catalog (24 skills, validated by `sakthai skills validate --source library`)
- `apps/sak_agent_dashboard/` — Next.js 16 dashboard; `services/` — separate Python packages; `tests/` — pytest suite
- `scripts/` — repo utilities; `.github/workflows/` — ~150 SHA-pinned Actions workflows

## HF artifacts

- Publish everything for the SakThai family to Hugging Face, not just local files — eval notebooks and scorers to `Nanthasit/sakthai-bench-v2`, benchmark payloads to `Nanthasit/eval_results/<run-dir>/`, maintenance records to `Nanthasit/hub-maintenance/logs/`. Verify by re-downloading and comparing bytes. Details in `AGENTS.md` ("Artifacts land on Hugging Face").

## Skills in this repo

- 494 `SKILL.md` files; persona skills are named `<Persona>-<slug>` (e.g. `SakThai-hf-hub-collections`); validate with `uv run sakthai skills validate` (also `--source library`, `--naming`)
- Frontmatter must be well-formed YAML: `---` ... `---` on their own lines, then the markdown body

## PR & commit rules

- Branch from `main`; conventional-commit messages (`feat:`, `fix:`, `docs:`, ...); PR titles must pass Conventional Commits lint
- Never push directly to `main`; never merge PRs or enable auto-merge (`gh pr merge` / `--auto`); leave PRs open for Beer to review
- One PR at a time for `personas/*/agent/guardrails.py`; check for overlapping open PRs before opening a new one
- Required gates (ruleset "Heart"): Quality gates, Security gates, gitleaks, Review dependency changes, Validate repository skills, Validate agent and persona contracts, sak_agent_dashboard

## Security

- Never commit secrets; `.env` is gitignored (copy from `.env.example`)
- `personas/sakthai/agent/guardrails.py` is the runtime security boundary, mirrored per persona — treat changes as high risk
- Pin Actions to commit SHAs; keep `permissions:` minimal in workflows
