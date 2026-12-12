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
- [ ] Release note states its build-provenance status (added by `scripts/annotate_release_provenance.sh`)

## Release policy (single source of truth)

- `version` in `pyproject.toml` is the single source of truth; the release tag is always `v<version>`.
- `semantic-tagging.yml` creates a tag + GitHub Release only when `v<version>` does not already exist.
- **The tag stream is paused.** `version` is still `2.0.0` and `v2.0.0` already exists, so `scripts/semantic_tagger.py` computes `v2.0.0`, finds it taken and creates nothing. The newest tag on the remote is `v2.7.0`, so the next release needs a version greater than `2.7.0` (for example `2.7.1` or `2.8.0`). Bump `version` in `pyproject.toml` in a PR to resume the stream.
- `scripts/release.sh` fails loudly if the tag or release already exists.

### Retro-releases for historical tags (issue #70)

**Decision (2026-12-12, maintainer, issue #70): start clean.** Do not create a
GitHub Release for every historical tag.

| Item | Count |
| --- | ---: |
| Annotated tags | 70 (`v2.0.0` … `v2.7.0`) |
| GitHub Releases | 4 (`v2.5.11`, `v2.5.12`, `v2.6.0`, `v2.7.0`) |
| Tags without a Release | 66 (`v2.0.0` … `v2.5.10`) |

The four existing releases were created by `semantic-tagging.yml` after the
tag-push fix in #68, so `GET /releases/latest` resolves and the release feed is
no longer empty. The remaining 66 tags stay bare: the tag stream was a weekly
counter derived from commit-message shape, not a version history, so one
release per tag would produce 66 near-empty releases and bury the signal.

**Bridge release.** `scripts/bridge_release.sh` creates exactly one release at
the newest bare tag (`v2.5.10`), so the historical range gets a changelog
surface without 66 fake releases. It is dry-run by default, needs `--yes`, and
refuses to run in CI. The bridge tag predates the attestation workflow, so it
cannot be attested retroactively; the note says so. GitHub marks the newest
*published* release as `latest` by date rather than by version, so the script
re-asserts `latest` on the highest existing version after creating the bridge.

```bash
git fetch --tags
bash scripts/bridge_release.sh          # dry run: print the plan
bash scripts/bridge_release.sh --yes    # create the bridge release
```

Both scripts land with the executable bit unset, because the API that pushed
them cannot set file modes. Run them with `bash`, or `chmod +x` them once.

**Bulk back-fill.** `scripts/backfill_releases.sh` stays in the tree as the
rejected alternative. It now refuses to run unless `--override-policy` is
passed, so the decided policy cannot be bypassed by accident.

**Provenance status on every future release.**
`scripts/annotate_release_provenance.sh` appends a provenance line to the
release body, so every release states whether a build attestation covers it.
The release workflows call it once the release exists; the call is idempotent.
Historical releases carry the explicit caveat that they predate attestation.

## Post-release verification

- [ ] `sakthai doctor` runs clean on a fresh env
- [ ] `sakthai mcp ping [name]` confirms MCP connection and responsiveness end-to-end
- [ ] API surface (`/api/stages`, `/api/ecosystem`) responds without exposing secrets

## Rollback

- If something breaks: revert the tag, do not delete history; create a hotfix branch and re-cut.
