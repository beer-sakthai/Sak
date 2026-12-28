---
title: "Orphan Triage (Phase 0)"
category: "concepts"
tags: ["knowledge-base", "wiki", "documentation"]
date: "2026-12-28"
---

# 🧭 Orphan Triage — Phase 0 (#298)

> Baseline 2026-12-28 (`uv run sakthai wiki status`): 172 pages, 151 wikilinks, **0 broken**, **68 orphaned**.
> An "orphan" here means no inbound wikilink or Markdown link from any other `docs/` page (per `validate_wikilinks` in `personas/sakthai/cli/wiki.py`). `Home`, `README`, `_Sidebar`, `_Footer` are exempt by design.
> **Disposition key:** **LINK** = linked from a hub page in this PR · **KB** = becomes a Phase 1/2 KB source page · **ARCHIVE-OK** = intentionally unlinked archive/history; discoverable via its folder index, no hub link needed.

## A. Link from hubs in this PR (18)

These are living docs that belong in the wiki graph. Linked from `docs/Home.md` (new "Operations, Releases & References" section), `docs/superpowers-index.md`, or `docs/_Sidebar.md` §5 as noted.

| Page | Title | Hub |
|---|---|---|
| `CODE_OF_CONDUCT.md` | Code of Conduct | Home → Community |
| `CONTRIBUTING.md` | Contributing | Home → Community |
| `SAKTHAI.md` | SakThai — Memory tools & agent guide | Home → Architecture |
| `STORY.md` | House of Sak origin story | Home → Community |
| `purpose.md` | Purpose | Home → Community |
| `SECURITY_HARDENING_IMPLEMENTATION.md` | Security Hardening Implementation | Home → Security |
| `telegram-bot.md` | Telegram bot behavior | Home → Architecture |
| `syncfusion-agents.md` | Syncfusion for coding agents | Home → Architecture |
| `mcp-deprecations.md` | MCP Deprecations | Home → Architecture |
| `mcp-roadmap.md` | MCP Roadmap | Home → Architecture |
| `github-repository-settings-runbook.md` | GitHub Repository Settings Runbook | Home → Security |
| `human-reach-runbook.md` | Human Reach Runbook | Home → Security |
| `repository-initialization-roadmap.md` | Sak Repository Initialization Roadmap | Home → Community |
| `uf-user-guide.md` | SakThai-Agent v2 — User Guide | Home → Architecture |
| `uf-release-checklist.md` | UF Release Checklist | Home → Architecture |
| `reference/gemini-rate-limits-and-quotas.md` | Gemini Rate Limits & Quotas | Home → References |
| `reference/hf-learnings.md` | HF Learnings Log | Home → References |
| `adr/ADR-0002-cross-agent-skills-mcp-instructions.md` | ADR-0002: Cross-Agent Skills & MCP Instructions | Sidebar §5 + KB Phase 2 |

## B. KB source pages for Phases 1–2 (2)

Kept unlinked from hubs on purpose: they are raw material for KB synthesis in #298 Phases 1–2, not standalone wiki reading. Linked from the KB instead (index + triage cross-links count as inbound links).

| Page | Phase 2 concept | Notes |
|---|---|---|
| `adr/ADR-0002-cross-agent-skills-mcp-instructions.md` | Cross-agent skills & MCP instructions | Also in §A sidebar link — counted as linked |
| `audits/gateway-latency-audit-2026-12-13.md` | MCP gateway / runtime | Audit history; cite from future `mcp-gateway` entity page |

## C. Intentionally unlinked — archive & history (48)

No hub links added. Rationale per group; all remain discoverable via folder listings, `git log`, and search (`sakthai wiki query`).

### C1. Superpowers plans — historical execution records (26)

Linked archive core already exists in `superpowers-index.md` (9 plans). The 26 below are dated implementation plans (many superseded by later specs/plans or completed work in `PLAN.md`); linking each from a hub would bury living docs. They stay as the audit trail under `superpowers/plans/`.

- `superpowers/plans/2026-07-02-phase4-memory-session-search.md` — Phase 4 Memory Architecture & Session Search
- `superpowers/plans/2026-07-08-sak-family-auto-cycle.md` — Sak Family Auto-Cycle
- `superpowers/plans/2026-07-08-sakthai-chat-cli.md` — `sakthai chat` Implementation Plan
- `superpowers/plans/2026-07-25-persona-domain-match.md` — Persona Domain Match
- `superpowers/plans/2026-07-25-tool-call-live-state.md` — Tool-Call Live Running State
- `superpowers/plans/2026-07-26-chat-textual-tui.md` — Chat Textual TUI
- `superpowers/plans/2026-08-05-m365-copilot-studio-provider.md` — Microsoft 365 Copilot Studio Provider
- `superpowers/plans/2026-08-05-onedrive-contacts-graph-tools.md` — OneDrive + Contacts Graph Tools
- `superpowers/plans/2026-09-08-dashboard-telemetry-controls.md` — Dashboard Live Telemetry & Controls
- `superpowers/plans/2026-11-23-repo-improvement-plan.md` — Repository Improvement Plan
- `superpowers/plans/2026-11-26-memory-rag-context-provider.md` — Query-Aware Memory Context Provider
- `superpowers/plans/2026-11-27-sak-mcp-gateway-m365.md` — MCP Gateway & Microsoft 365 Integration
- `superpowers/plans/2026-11-29-nanthasit-small-model-sagemaker-deployment.md` — Small Model SageMaker Deployment
- `superpowers/plans/2026-11-30-sakthai-0.5b-eval-improve.md` — SakThai 0.5B Evaluation and Improvement
- `superpowers/plans/2026-11-30-sakthai-0.5b-full-project-plan.md` — SakThai 0.5B Full-Project Execution
- `superpowers/plans/2026-12-04-cli-mirror-noise-reduction.md` — Persona Mirror Noise Reduction (ADR-0001 Phase 4)
- `superpowers/plans/2026-12-04-cli-safety-and-startup-speed.md` — `sak` CLI Safety & Startup Speed
- `superpowers/plans/2026-12-04-cli-uniform-output-contract.md` — `sak` CLI Uniform Output Contract
- `superpowers/plans/2026-12-04-cli-ux-config-and-completion.md` — `sak` CLI UX & Completion
- `superpowers/plans/2026-12-05-install-and-setup-wizard.md` — Install and `sak setup` Wizard
- `superpowers/plans/2026-12-06-tested-unused-code-and-guardrails-hardening.md` — Guardrails Hardening Plan
- `superpowers/plans/2026-12-09-sakthai-model-improvement-v13.md` — Model Improvement v13
- `superpowers/plans/2026-12-11-agent-repository-consolidation.md` — Agent Repository Consolidation
- `superpowers/plans/2026-12-11-external-ideas-brainstorm.md` — External Repo Ideas Brainstorm
- `superpowers/plans/2026-12-11-external-ideas-production-plan.md` — External Repo Ideas Production Plan
- `superpowers/plans/2026-12-16-open-refactors-all-in-one.md` — Open Refactors (All in One)

### C2. Superpowers specs — design archive (11)

Design specs paired with the plans above; `superpowers-index.md` already links the 11-spec archive core. Remaining specs stay as design history under `superpowers/specs/`.

- `superpowers/specs/2026-07-25-tool-call-permission-prompts-design.md` — Tool-call permission prompts
- `superpowers/specs/2026-08-03-cowork-plugin-design.md` — Copilot Cowork Plugin Design
- `superpowers/specs/2026-08-03-sakthai-web-auth-design.md` — SakThai Web Auth Design
- `superpowers/specs/2026-08-05-m365-copilot-studio-provider-design.md` — M365 Copilot Studio Provider Design
- `superpowers/specs/2026-08-05-onedrive-contacts-graph-tools-design.md` — OneDrive + Contacts Design
- `superpowers/specs/2026-11-29-ci-hardening-pass-design.md` — CI Hardening Pass Design
- `superpowers/specs/2026-12-04-cli-hardening-roadmap-design.md` — `sak` CLI Hardening Roadmap
- `superpowers/specs/2026-12-05-install-and-setup-wizard-design.md` — Install & Setup Wizard Design
- `superpowers/specs/2026-12-11-agent-repository-consolidation-design.md` — Repository Consolidation Design
- `superpowers/specs/2026-12-16-shared-mcp-base-design.md` — Shared MCP Base Design
- `superpowers/plans/2026-12-16-shared-mcp-base.md` — Shared base `mcp.json` Plan (plan/spec pair)

### C3. Dated plans, audits & backlog snapshots (5)

Point-in-time documents; superseded by `PLAN.md` (living backlog) and newer audits. No hub links.

- `superpowers/plans/2026-12-17-repo-improvement-backlog.md` — Repo Improvement Backlog (2026-12-17 snapshot)
- `superpowers/plans/2026-12-22-security-audit-remediation.md` — Security Audit Remediation Plan (historical; findings tracked in `PLAN.md`)
- `plans/2026-11-27-saksit-phase2-enhancements.md` — SakSit Phase 2 Enhancements
- `plans/2026-11-28-sak-agent-dashboard-interactive-runner.md` — Dashboard Interactive Runner
- `workflows_caveman_integration_audit.md` — Workflows & Caveman Integration Audit

### C4. Releases, examples & personal portfolio (6)

Versioned/personal material. Releases are discovered via tags/changelog practice; portfolio files are application material, not wiki reading.

- `releases/2.8.0.md` — Release 2.8.0 notes (2026-12-12)
- `dsv7_README_upload.md` — DSV7 README upload draft
- `examples/sample-price-book.md` — Sample price book (example fixture)
- `portfolio_and_papers/author_bio.md` — Author bio
- `portfolio_and_papers/cover_letter.md` — Cover letter
- `portfolio_and_papers/workshop_abstract.md` — Workshop abstract

### C5. Service-local deployment doc (1)

- `servicequotebot/deployment.md` — ServiceQuoteBot Deployment Guide. Service-local; link from that service's README if it grows, not from the Sak wiki hub.

## Related Resources

- [[Knowledge Base Schema|SCHEMA]]
- [[Master Knowledge Index|index]]
- [[Knowledge Base Log|log]]
- [[LLM Knowledge Base Architecture|llm-wiki-architecture]]
- [[Sak Wiki Agent|sak-wiki-agent]]
