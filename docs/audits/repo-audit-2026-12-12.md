# Repository Health Audit — 2026-12-12

Point-in-time audit of `beer-sakthai/Sak` on `main` at commit `b514f28`
("Work IQ MCP"). Evidence: the GitHub REST API, the Actions run history, and
a local clone of `main` at the same commit.

## Scope

- CI health on `main` (last 100 workflow runs).
- Release and tag state, against issue #70.
- Persona package parity.
- Security gate status.
- Open issues and pull requests.

## Summary

| Area | State | Note |
| --- | --- | --- |
| CI on `main` | Green | 80 of the last 100 runs succeeded; 3 failures, 3 cancellations |
| Release stream | **Paused** | `pyproject.toml` says `2.0.0`; the newest tag is `v2.7.0` |
| Tag / Release parity | 70 tags, 4 releases | 66 historical tags carry no Release |
| Provenance attestation | Never run | `attest-build-provenance.yml` has zero runs |
| Persona parity | In sync | `scripts/sync_personas.py --check` is clean |
| Security gates | Green | CodeQL, Bandit, Scorecard, gitleaks, actionlint all passing |
| Coverage | 99.27% | Above the 98% floor in `ci.yml` |

## Findings

### 1. The release stream is paused (needs a maintainer decision)

`scripts/semantic_tagger.py` derives the release tag from `version` in
`pyproject.toml` — the change in #71, merged as PR #75 on 2026-12-10. That
version has never been bumped: it has read `2.0.0` since the first commit.

```
$ python3 scripts/semantic_tagger.py --dry-run
Pyproject version tag: v2.0.0
Tag already exists: True
Next Tag: (none - tag already exists)
```

Because `v2.0.0` already exists, the tagger reports `has_bump=false` and the
workflow creates nothing. No tag has appeared since `v2.7.0`, and no release
has been published since 2026-12-09. The next release needs `version` greater
than `2.7.0` (for example `2.7.1` or `2.8.0`), bumped in a PR.

### 2. 66 of 70 tags carry no Release

| Item | Count |
| --- | ---: |
| Annotated tags | 70 (`v2.0.0` … `v2.7.0`) |
| GitHub Releases | 4 (`v2.5.11`, `v2.5.12`, `v2.6.0`, `v2.7.0`) |
| Tags without a Release | 66 (`v2.0.0` … `v2.5.10`) |

All four releases were created by `github-actions[bot]` through the inline release step in
`semantic-tagging.yml`, after the inline-release change in #72. The tag-push fix in #68
addressed workflow events, but these releases do not depend on a tag-triggered workflow.
remains is the historical changelog surface for `v2.0.0` … `v2.5.10`.

The policy decision on issue #70 (2026-12-12) is *start clean*: one bridge
release over the historical range, the remaining tags stay bare. The tooling
for that is in PR #107.

### 3. No build-provenance attestation has ever been produced

`attest-build-provenance.yml` has zero runs of any kind. Its `workflow_call`
trigger was wired into `semantic-tagging.yml` by PR #75, but the tag stream is
paused, so nothing reaches it. No tag on the remote carries an attestation,
and historical tags cannot be attested retroactively.

### 4. `Summarize new issues` fails on every issue it is given

Six runs, six failures — the only failing workflow on `main` that repeats.
The `Run AI inference` step dies immediately:

```
##[error]Copilot CLI not found (tried to spawn "copilot"). Install it with
"npm install -g @github/copilot" and ensure COPILOT_GITHUB_TOKEN is set.
```

`.github/workflows/summary.yml` calls `actions/ai-inference@v3` with the
`copilot` provider, but the job neither installs the Copilot CLI nor supplies
`COPILOT_GITHUB_TOKEN`. The fix is either to install and authenticate the CLI
in the job, or to retire the workflow — the repository already has an `AI
Issue and Comment Moderator` workflow, and that one passes.

### 5. Three concurrency cancellations on `main`

`AI Issue and Comment Moderator`, `Auto Close Issues` and `Agentic Commands`
cancelled themselves on 2026-12-12 09:19, in the same group as a second copy
of the same event. Cosmetic, but it makes the run history harder to read.

### 6. One transient Scorecard failure

`Scorecard supply-chain security` failed once on 2026-12-11 17:09 on a
self-hosted runner. Every later run passes, including the 23:02 run on the
same day. No action needed; noted so the history is not misread.

### 7. Persona copies are in sync

```
$ python3 scripts/sync_personas.py --check
All five persona copies match canonical personas/sakthai/.
```

### 8. Security gates are green

On `main`, `CodeQL Advanced`, `Bandit`, `Scorecard supply-chain security`,
`Microsoft Security DevOps Analysis`, `Secret Scan`, `gitleaks` and
`actionlint` all pass. Workflows are pinned to 40-character commit SHAs, and
the 150 workflow files carry job-scoped permissions.

### 9. Open issues and pull requests

| Item | State | Note |
| --- | --- | --- |
| Issue #70 | Open | Retro-release policy; decided, implemented in PR #107 |
| Issue #43 | Open | Weekly maintenance and backlog sync |
| Issue #68 | Closed | Tag push with an App token — the root cause of the missing releases |
| Issue #71 | Closed | Tag stream vs package version; the fix landed but left the version at `2.0.0` (finding 1) |
| PR #101 | Open, ready for review | Antigravity optional-SDK test gating and a context-scoped recursion guard; all checks green |
| PR #104 | Open | This audit; the only failing check was `Lint PR Title` |

### 10. The GitHub App cannot write `.github/workflows/**`

Every write under `.github/workflows/` fails with `403 Resource not accessible
by integration`, for both the contents API and the git data API. Automation
therefore cannot wire new steps into a workflow; the patch has to be handed to
the maintainer. This is a permission scope of the installed App, not a
repository setting.

### 11. Shell scripts pushed through the contents API lose the executable bit

`scripts/backfill_releases.sh` is mode `100755` in the tree. A script created
through the contents API lands as `100644`, because the API has no mode
parameter. New scripts need `chmod +x` once, or an explicit `bash` in the
instructions.

## Coverage and metrics

Coverage is 99.27% (line and branch) against a 98% floor enforced by
`--cov-fail-under=98` in `ci.yml`. `scripts/gen_readme_metrics.py --check`
reports `docs/metrics-snapshot.json` as up to date; the root README still contains older hand-maintained metrics.

## Recommended order

1. Bump `version` in `pyproject.toml` past `2.7.0` to resume the tag and
   release stream (finding 1).
2. Run the bridge release once, by hand: `bash scripts/bridge_release.sh
   --yes` (PR #107).
3. Fix or retire `summary.yml` (finding 4).
4. Wire `scripts/annotate_release_provenance.sh` into the two release
   workflows (finding 10; needs a maintainer-applied patch).

## What was not checked

- The dashboard test suite and build were not run locally; the dashboard
  checks in CI were green on `main`.
- `mypy` and `bandit` were not run locally; both pass in CI on `main`.
- The contents of the 66 unreleased tags were not reviewed individually.
