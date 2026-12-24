# GitHub Repository Settings & Governance Runbook

**SakJules · Master of Automation & CI/CD.**

This runbook documents the repository settings that require manual maintainer actions by **Beer** (repository admin) via the GitHub web UI, as external settings cannot be modified via git commits.

---

## 1. Required Status Checks

`Quality gates` is a **required** check in ruleset "Heart". Do not remove it. The
full list is in `.github/required-checks.json`; rules are under **Settings →
Rules → Rulesets**, not **Branch protection rules**.

---

## 2. OpenSSF Scorecard Non-Commit Hardening

See [`scorecard-accepted-risks.md`](./scorecard-accepted-risks.md) for what can
and cannot be raised with one maintainer.

### A. Branch Protection Settings

1. In **Settings → Rules → Rulesets → Heart**:
   - Review the **Bypass list** and remove every actor that does not need it.
   - Check **Require branches to be up to date before merging**.
   - Leave required approvals at 0 until there is a second maintainer.

### B. Code Review Policy

- Scorecard's `Code-Review` check assesses human review on changes merged to `main`.
- All automated bot and subagent PRs remain in **Draft** or **Awaiting Review** status specifically for Beer's manual review.

### C. OpenSSF Best Practices Badge (CII)

- Follow the completed questionnaire in [`docs/cii-best-practices-answers.md`](./cii-best-practices-answers.md) to register and claim the passing badge at [bestpractices.coreinfrastructure.org](https://bestpractices.coreinfrastructure.org).

---

## 3. Auto-Merge Prohibition Protocol

- **Absolute Rule:** In accordance with the House of Sak Operating Contract, `gh pr merge` and `--auto` are strictly prohibited in all automated workflows and agent scripts.
- Every Pull Request submitted by `SakJules` or any sibling agent will conclude with a verified CI/CD report and remain open for Beer's review and manual click-to-merge.
