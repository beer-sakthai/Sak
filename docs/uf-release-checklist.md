# UF Release Checklist

Use before every production cut to `main` or a published HF artifact.

## Pre-flight
- [ ] `git status` clean (no untracked `.env` or secrets)
- [ ] `git pull --rebase` latest `main`
- [ ] `pytest tests/ -q -m "not integration"` green
- [ ] `ruff check sakthai tests` green
- [ ] `ruff format --check sakthai tests` green
- [ ] `mypy sakthai` green
- [ ] `bandit -c pyproject.toml -r sakthai` green

## Secret / credential check
- [ ] `.env` is gitignored
- [ ] `git diff --cached --stat` shows no `.env` file
- [ ] No raw API keys, tokens, or passwords in source or committed config

## Version bump
- [ ] `pyproject.toml` version updated
- [ ] `CHANGELOG.md` updated (or `docs/releases/` note added)

## Tag and release
- [ ] `git tag vX.Y.Z && git push origin vX.Y.Z`
- [ ] GitHub Release note added (summary + migration notes)

## Release policy (single source of truth)
- `version` in `pyproject.toml` is the single source of truth; the release tag is always `v<version>`.
- `semantic-tagging.yml` creates a tag + GitHub Release only when `v<version>` does not already exist.
- To ship a release, bump `version` in `pyproject.toml` in a PR. Tags `v2.0.0`-`v2.5.9` already exist on the remote, so the next release needs a version greater than `2.5.9` (e.g. `2.6.0`) so its tag is free.
- `scripts/release.sh` fails loudly if the tag or release already exists.

## Post-release verification
- [ ] `sakthai doctor` runs clean on a fresh env
- [ ] `sakthai mcp ping [name]` confirms MCP connection and responsiveness end-to-end
- [ ] API surface (`/api/stages`, `/api/ecosystem`) responds without exposing secrets

## Rollback
- If something breaks: revert the tag, do not delete history; create a hotfix branch and re-cut.
