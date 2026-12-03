# Security Policy

This document outlines the security posture of the Sak project, including our automated security measures, supported versions, and how to report vulnerabilities.

## Supported Versions

| Version | Supported | Notes |
| :--- | :---: | :--- |
| **2.x** (`main`, current `pyproject.toml` version `2.0.0`) | :white_check_mark: | Active release stream, receiving security and feature patches |
| **1.x** | :x: | Legacy archived prototype (unsupported) |

Only the `main` branch of this repository (v2.x) receives security updates.

## Historic credential disposition

A 2026-07 audit identified three third-party credentials that had been committed
to this repository's history: a Composio consumer key, a Mistral API key, and a
Kaggle API token. All three were revoked at their providers on **2026-11-18**;
see [`security/SECURITY_FIXES_PLAN.md`](security/SECURITY_FIXES_PLAN.md) for the
rotation log.

The rotated values no longer appear anywhere in the current tree (verify with
`git grep`). Their historic commit fingerprints are baselined in
`.gitleaksignore` so the scheduled `secret-scan.yml` run does not keep failing
on them — that file silences only those exact historical lines by
`commit:file:rule:line`; the same value committed again or any new leak still
fails the scan.

GitHub's built-in Secret Scanning (Security → Secret scanning alerts) is a
separate scanner from gitleaks and does not read `.gitleaksignore`. It may
therefore show these same historic credentials as **open** alerts until a
maintainer dismisses each one in the UI with resolution **Revoked**
(or **Used in tests** for test-fixture strings such as `dXNlcjpwYXNz`). This is
a one-time UI action per alert; the proxy that serves this repository's agent
sessions blocks the `secret-scanning/alerts` REST endpoint, so an agent cannot
dismiss them on a maintainer's behalf.

## Enforced security gates (GitHub Actions)

These run automatically and are the controls actually enforced on this repository:

| Gate | Where it's defined | What it covers |
|---|---|---|
| Lint + static analysis | `ci.yml`, `repository-security-quality.yml` | `ruff`, strict `mypy`, `bandit`, and `pytest` (`--cov-fail-under=96`) on pushes/PRs to `main` |
| Bandit SAST (SARIF) | `bandit.yml` | Bandit static analysis with SARIF upload to GitHub Code Scanning |
| Secret scanning | `secret-scan.yml` | `gitleaks` over the full git history (config: `.gitleaks.toml`) on pushes to `main` and every pull request |
| Dependency review | `dependency-review.yml` | GitHub Dependency Review Action against `.github/dependency-review-config.yml` on every pull request |
| Dependency vulnerability audit | `dependency-audit.yml` | `pip-audit` over the locked dependency set (`uv.lock`) — weekly, on dependency changes, and on demand |
| Code scanning (SAST) | `codeql.yml` | GitHub CodeQL, advanced setup (Python, JavaScript/TypeScript, Actions); default setup must stay off in repository settings or every run fails |
| Supply Chain Security | `scorecard.yml` | OpenSSF Scorecard automated analysis (pinned dependencies, token permissions, dangerous workflow detection) |
| Workflow Security Audit | `repository-security-quality.yml` | `zizmor` static analysis of all GitHub Actions workflows (config: `.github/zizmor.yml`) |
| Container and dependency scanning | `ossar.yml` | Microsoft Security DevOps running Trivy, results uploaded to the Security tab |
| Multi-Linter Action | `multi-lint-action.yml` | Multi-linter validation across workflows, scripts, and configuration manifests |
| Quality hotspots | `pylint.yml` | Pylint static analysis on the core package and tests |
| Dependency updates | `.github/dependabot.yml` | Daily update PRs (7-day supply-chain cooldown on non-security updates) for Python (`uv`), npm, Docker, and SHA-pinned GitHub Actions |
| Concentric Guardrails | `sakthai/agent/guardrails.py` | Filesystem path jailing, shell allowlisting, and `DataLossGuardrail` HMAC-gated destructive command interceptor |

## Human-in-the-Loop Governance

All security and quality gates run exclusively with zero-secret GitHub-native scanners and SHA-pinned workflows:

- **Required PR Gates (`Heart` ruleset on `main`)**: `Quality gates`, `Security gates`, `Validate repository skills`, `gitleaks`, `Review dependency changes`, `sak_agent_dashboard`, and `Validate agent and persona contracts`.
- **No Automated Merging**: No code is ever merged automatically. Every PR remains open for human review and manual merge.

## Reporting a Vulnerability

We take all security reports seriously. If you discover a security vulnerability, please help us by reporting it responsibly.

**Please do not report security vulnerabilities through public GitHub issues.**

Instead, report it privately through GitHub: open
**[Report a vulnerability](https://github.com/beer-sakthai/Sak/security/advisories/new)**
(Security tab → Advisories → Report a vulnerability). Only the maintainer and
you can see the report.

To report by email instead, contact the maintainer directly at **beernanthasit@gmail.com**
with the subject `[SECURITY] sakthai-agent-v2` (as documented in [`docs/SECURITY.md`](docs/SECURITY.md);
the `users.noreply.github.com` commit address does not receive mail).

In your report, please include:

- A description of the vulnerability and its potential impact.
- Steps to reproduce the issue, including any relevant code snippets or configuration.
- Any potential mitigations you have considered.

We will make every effort to acknowledge your report within 48 hours and will work with you to understand and resolve the issue as quickly as possible. We appreciate your efforts to help keep this project secure.
