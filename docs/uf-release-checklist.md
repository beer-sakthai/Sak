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

### Retro-releases for historical tags (issue #70)

- **Recommendation: start clean from the next real release.** Do not retroactively create Releases for the 65 historical `v*` tags that have none. They predate the provenance workflow and cannot be attested retroactively, so a back-filled Release would carry no attestation and add little value.
- If the Releases page should be populated for history anyway, `scripts/backfill_releases.sh` creates one Release per tag that lacks one. It is dry-run by default, needs `--yes` to execute, and refuses to run in CI. Each back-filled Release is annotated that it predates attestation.
- From the next release on, `semantic-tagging.yml` creates the tag, the Release and (via `workflow_call`) the provenance attestation automatically.

## Post-release verification

- [ ] `sakthai doctor` runs clean on a fresh env
- [ ] `sakthai mcp ping [name]` confirms MCP connection and responsiveness end-to-end
- [ ] API surface (`/api/stages`, `/api/ecosystem`) responds without exposing secrets

## Rollback

- If something breaks: revert the tag, do not delete history; create a hotfix branch and re-cut.
