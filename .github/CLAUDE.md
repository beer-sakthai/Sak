# CLAUDE.md — CI and workflows

Loaded when working under `.github/`. Moved from the root CLAUDE.md, which
keeps the required-checks summary.

Rules that are easy to break:

- **Keep the code-scanning producers running.** An alert only closes when a
  newer analysis from the same tool stops reporting it, so deleting a producer
  freezes its alerts open (#1183 restored three that had been deleted).
- **Everything in `.github/workflows/` is pinned by digest.** That covers
  `uses:` by commit SHA, Docker base images by digest, and pip installs by hash
  from `.github/*-requirements.lock`. Generate those locks with
  `scripts/gen_hash_lock.py` (the command is in each header); never hand-edit
  them. A bare `pip install pkg==x.y.z` is a Scorecard finding.
- **`Quality gates` is a required status check.** It now only aggregates
  `changes`, `lint` and `test`, so a `test` leg cancelled by a newer push fails
  it; the newer run is the one that counts. Renaming or deleting a required job
  blocks every merge (tried and reverted in #1402): change ruleset "Heart" and
  `.github/required-checks.json` first.
- **zizmor** runs `zizmor --no-online-audits --config .github/zizmor.yml
  .github/workflows/`. Keep both the directory scope and `--no-online-audits`:
  online audits abort the whole run on a GitHub API blip. `.github/zizmor.yml`
  holds exactly two suppressions, each with its reason.
- **Scorecard is not clean.** Read the live findings from the `SARIF file`
  artifact of the latest `scorecard.yml` run on `main`, via the Actions API (agent
  tokens lack `security_events`). Trivy and Patchbot keep theirs as
  `trivy-sarif` and `patchbot-sarif`. Pinned-Dependencies findings in developer-run
  setup scripts and `infra/` Dockerfiles are left on purpose. Branch-Protection,
  Code-Review, CII and Fuzzing are repository settings, not commits.
- **CodeQL is an advanced setup.** Default setup must stay disabled in
  repository settings, or every run fails.
- **`branch-cleanup.yml`** (manual) treats a branch as eligible when
  `git merge-tree --write-tree main <branch>` resolves to `main`'s own tree.
  Protected branches and open-PR heads are never eligible.
