# House of Sak Documentation (`docs/`)

Official technical documentation and architectural reference for **House of Sak** (`Sak`).

> For the interactive, categorized GitHub Wiki version, see [**Home.md**](./Home.md) and [**_Sidebar.md**](./_Sidebar.md).

## 🗺️ Documentation Knowledge Graph

```mermaid
flowchart TD
    DocsHub["Documentation Hub (docs/README.md)"]

    subgraph ArchitectureSpecs ["Core Architecture & Specs"]
        Arch["architecture.md (Monorepo Layering)"]
        Caps["capabilities.md (Toolbelt & Memory)"]
        Plugins["plugins.md (MCP Extensibility)"]
        Runtimes["runtimes.md (TUI, Gateway, Sentinel)"]
    end

    subgraph IdentityGovernance ["Personas & Identity"]
        Soul["SOUL.md & Family Guides"]
        Contract["OPERATING_CONTRACT.md"]
        Cycle["Sacred Soul Cycle (Dream to Growth)"]
    end

    subgraph SecurityDevOps ["Security & CI/CD"]
        Sec["SECURITY.md & Scorecard"]
        Actions["Marketplace Actions & Workflows"]
        Dependabot["manage-your-dependency-security.md"]
    end

    subgraph ImplementationPlans ["Superpowers Plans & Specs"]
        Specs["Formal Architecture Specs (specs/)"]
        Plans["Implementation Plans (plans/)"]
    end

    DocsHub --> ArchitectureSpecs
    DocsHub --> IdentityGovernance
    DocsHub --> SecurityDevOps
    DocsHub --> ImplementationPlans
```

---

## 🏛️ Core Architecture & Reference Guides

- [**Home.md**](./Home.md) — The comprehensive Knowledge Hub homepage with visual banner, persona matrix, and quickstart commands.
- [**architecture.md**](./architecture.md) — Layered architecture across `personas/sakthai/`, Next.js dashboard, SQLite memory, safety guardrails, and MCP subsystem.
- [**capabilities.md**](./capabilities.md) — Complete tool inventory, memory operations, providers, dashboard CLI, and unified platform capabilities.
- [**plugins.md**](./plugins.md) — MCP server + skills extensibility model and configuration schemas.
- [**mcp-builtin-servers.md**](./mcp-builtin-servers.md) — The four code-defined built-in MCP servers (genkit, google_dev_knowledge, figma, huggingface): per-persona loadouts, credential gating, and why `sak run` loads more than `sak mcp list` shows.
- [**integrations.md**](./integrations.md) — Multi-agent connections, external services over MCP, and no-cost local recipes.
- [**runtimes.md**](./runtimes.md) — CLI, Textual TUI (`sak chat --tui`) with two-phase tool logging and risk permission modal, agent loop, OpenAI-compatible Runtime Gateway with SSE pipeline streaming, Memory Shard Studio, Free-Tier Quota Sentinel, stdio MCP server, and local models (Ollama / OpenAI-compatible).
- [**cli-output-contract.md**](./cli-output-contract.md) — Uniform `sak.cli/v1` JSON envelope schema, exit codes, `-q`/`--no-color`/`--legacy-json` flags, root JSON error boundary, and passthrough/server flags.
- [**inter-agent-communication-protocol.md**](./inter-agent-communication-protocol.md) — JSON schema contracts and inter-agent handoffs.
- [**replication.md**](./replication.md) — Multi-agent memory shard synchronization and backup strategies.
- [**workspace.md**](./workspace.md) — Developer environment setup and toolchain resolution.

---

## 👥 Personas & The Sacred Soul Cycle

- [**SOUL.md**](./SOUL.md) — Shared team identity, emotional charge model, and operating principles.
- [**family-agents-character-guide.md**](./family-agents-character-guide.md) — Deep character guides and voice profiles for all six personas.
- [**OPERATING_CONTRACT.md**](./OPERATING_CONTRACT.md) — Cross-agent operating rules and resource boundaries.
- [**USER.md**](./USER.md) — Beer's user profile, priorities, and core values.
- **Soul Cycle**: [Dream.md](./cycle/Dream.md) → [Hope.md](./cycle/Hope.md) → [Care.md](./cycle/Care.md) → [Joy.md](./cycle/Joy.md) → [Trust.md](./cycle/Trust.md) → [Growth.md](./cycle/Growth.md).

---

## 🛡️ Security & CI/CD Automation

- [**SECURITY.md**](./SECURITY.md) — Vulnerability reporting and repository security standards.
- [**manage-your-dependency-security.md**](./manage-your-dependency-security.md) — GitHub supply chain security, Dependabot, and Dependency Review Action architecture.
- [**marketplace-actions-catalog.md**](./marketplace-actions-catalog.md) — Verified catalog of immutable SHA-pinned GitHub Actions.
- [**scorecard-accepted-risks.md**](./scorecard-accepted-risks.md) — OpenSSF Scorecard assessment and accepted risk documentation.
- [**sak-family-agent-github-actions-guide.md**](./sak-family-agent-github-actions-guide.md) — Architectural guide for all GitHub Actions workflows across the repository.
- [**manual-workflow-approval.md**](./manual-workflow-approval.md) — Human-in-the-loop manual approval gates.
- [**pr-preview-guide.md**](./pr-preview-guide.md) — Dynamic PR preview deployments for docs and dashboard.

---

## 📐 Formal Specifications & Plans

Formal architecture designs and implementation plans authored via Superpowers:

- [2026-11-27 Monorepo-Wide README Modernization Plan](./superpowers/plans/2026-11-27-update-every-readme.md)
- [2026-11-27 GitHub Workflows & Analytics Hardening Plan](./superpowers/plans/2026-11-27-github-workflows-and-analytics-hardening.md)
- [2026-11-26 SakSee Specialist Enhancement Plan](./superpowers/plans/2026-11-26-saksee-specialist-enhancement.md)
- [2026-11-26 SakSit Full-Spectrum Upgrade Plan](./plans/2026-11-26-saksit-full-spectrum-upgrade.md)
- [2026-11-16 Agent Personas Resilience Architecture Spec](./superpowers/specs/2026-11-16-agent-personas-resilience-architecture-design.md)
- [2026-11-16 GitHub Workflows & Cache Optimization Spec](./superpowers/specs/2026-11-16-github-workflows-and-cache-optimization-design.md)
- [2026-11-16 Agent Personas Resilience Implementation Plan](./superpowers/plans/2026-11-16-agent-personas-resilience.md)
- [2026-11-16 GitHub Workflows & Cache Optimization Plan](./superpowers/plans/2026-11-16-github-workflows-and-cache-optimization.md)
- [2026-11-16 Update Every README Implementation Plan](./superpowers/plans/2026-11-16-update-every-readme.md)
- [2026-11-13 Whole Repo Refactor Plan](./superpowers/plans/2026-11-13-whole-repo-refactor.md)
