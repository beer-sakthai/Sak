# Scorecard: accepted risks

Three OpenSSF Scorecard findings are accepted rather than fixed. Code-Review and
Branch-Protection measure whether a second person reviews changes, and this
repository has one maintainer. CII-Best-Practices needs an OpenSSF Best
Practices badge, and the passing level needs an open-source licence. This page
records why they are accepted, what gates a merge instead, and what would let
them close.

As of 2026-12-31 all three are **open** on the Security tab, along with
Maintained (#2), which is not an accepted risk (see
[Maintained](#maintained-alert-2)). The repository was recreated on 2026-12-03,
so alert numbers and dismissals from before then no longer apply. To dismiss an
accepted one as **Won't fix**, see [Dismissal comments](#dismissal-comments).
Revisit them when the conditions under [When to revisit](#when-to-revisit)
are met.

## Code-Review (alert #3)

**What Scorecard measures.** It looks at the most recent changesets on
`main`. A changeset counts as reviewed when someone *other than its PR
author* approved the PR or merged it. Changesets authored by bots, such as
Dependabot, are skipped rather than counted. The score on
2026-12-30 was 1 of 10: 2 of 11 changesets approved.

**Why it can't pass here.** Every human-authored PR is opened and merged from
the maintainer's account, and GitHub does not let an author approve their
own PR. No configuration fixes that. Only a second reviewer does.

## Branch-Protection (alert #1)

**What is enforced on `main`**, as read from the rules API on 2026-12-31:

- branch deletion and force pushes are blocked;
- changes go through a pull request with one approval, code-owner review and
  last-push approval, and all review threads resolved;
- the seven status checks in `.github/required-checks.json` must pass.

Actors on the ruleset's bypass list are exempt. On 2026-12-31 deploy keys and 11
GitHub Apps could always bypass, and the write, maintain and admin roles could
bypass on a pull request, so the approval rule does not bind anyone who can
write. Review that list in the repository settings.

**What is not enforced.** Scorecard scores this 5 of 10 because only one approval is
required, stale approvals are not dismissed, branches need not be up to date
with `main`, and administrators are not covered.

**Why it can't fully pass here.** A full score needs an approval from a second
person, and GitHub does not let an author approve their own PR. Requiring
up-to-date branches and dismissing stale approvals are settings the maintainer can
turn on alone.

## CII-Best-Practices (alert #4)

**What Scorecard measures.** Whether the project holds an OpenSSF Best
Practices badge from bestpractices.dev. The default policy of
`ossf/scorecard-action` raises an alert below the passing level. Project
[14039](https://www.bestpractices.dev/en/projects/14039) was started earlier, but
it is registered to the old `beer-sakthai/Sak-Family-Agent` URL. Scorecard finds
no badge for this repository and scores it 0 of 10; passing scores 5. The
project's repository URL has to be corrected first.

**Why it can't pass here.** Passing needs every MUST criterion met, and two
are not:

- `floss_license`: `LICENSE` reserves all rights, a deliberate change from
  MIT recorded in `CHANGELOG.md`;
- `test`: the test suite must be released as FLOSS too.

`version_unique` was a third blocker until the project began tagging releases.

Answering the rest of the questionnaire raises the percentage but not the
score past 2, because passing needs every MUST. The answers are drafted in
[`cii-best-practices-answers.md`](cii-best-practices-answers.md).

## Maintained (alert #2)

Not an accepted risk. Scorecard scores any repository created within the last 90
days as 0, and this one was created on 2026-12-03. From 2027-03-03 it scores
recent activity instead, so leave the alert open and let it close.

## No longer reported

- **SAST** (#5) is fixed.
- **Vulnerabilities** (`GHSA-fc5q-39xc-vjpf`, `picomatch`): the advisory was
  withdrawn on 2026-11-18 and its exceptions were removed on 2026-12-24.

## What gates a merge instead

Every pull request runs the checks below. The required checks listed under
Branch-Protection block a merge; the rest report on the pull request and on
the Security tab.

- `ci.yml` on Python 3.11 and 3.12: ruff (lint and format), strict mypy,
  bandit, and pytest with a 99.8% coverage floor;
- CodeQL, Bandit (SARIF) and Trivy (`microsoft-security-devops.yml`);
- dependency review (a job in `ci.yml`), which blocks high-severity advisories
  and licences outside the allowlist;
- gitleaks;
- zizmor over every workflow;
- pip-audit (`dependency-audit.yml`) whenever `pyproject.toml` or `uv.lock`
  changes;
- for changes under `apps/`, the dashboard's lint, type check, tests
  (including `fast-check` fuzzing of the URL parser) and production build.

See [`SECURITY.md`](SECURITY.md) and
[`security-hardening.md`](security-hardening.md) for the controls behind
these checks.

## When to revisit

**Code-Review and Branch-Protection**, when another maintainer joins:

1. Add them to `.github/CODEOWNERS`.
2. Confirm that the new owner can approve a representative pull request and
   that automatic merging proceeds only after the required checks and review
   controls are green.
3. Reopen both alerts on the Security tab. Code-Review then climbs as reviewed
   PRs replace the unreviewed ones in Scorecard's window.

**CII-Best-Practices**, if the project is relicensed under an OSI-approved
licence: enter the drafted answers, switching the blockers to Met, and reopen
the alert. It closes once the badge reaches passing.

## Dismissal comments

GitHub limits a dismissal comment to 280 characters; each of these fits.
To dismiss one, run **Code scanning cleanup** from the Actions tab with
`dismiss_alert` set to its number, `dismiss_comment` to its comment below,
and `apply` ticked (leave `apply` unticked for a dry run). The workflow's
`GITHUB_TOKEN` has the `security-events: write` permission this needs.

**Code-Review (#3):**

> Accepted risk: one maintainer, and GitHub won't let an author approve their
> own PR. Every PR instead runs tests, strict mypy, CodeQL, Bandit, Trivy,
> gitleaks, dependency review and zizmor. Revisit when a second maintainer
> joins; see docs/scorecard-accepted-risks.md.

**Branch-Protection (#1):**

> Accepted risk: apart from listed bypass actors, main blocks force pushes and
> requires PRs with an approval, resolved threads and passing checks. A full score
> needs two approvals, which one maintainer can't give. Revisit with a second
> maintainer; see docs/scorecard-accepted-risks.md.

**CII-Best-Practices (#4):**

> Accepted risk: the project is deliberately proprietary, and a passing badge
> needs a FLOSS licence (floss_license, test). Answers are drafted in
> docs/cii-best-practices-answers.md. Revisit if relicensed; see docs/scorecard-accepted-risks.md.
