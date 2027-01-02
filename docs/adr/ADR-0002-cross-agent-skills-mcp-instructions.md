# ADR-0002: One source of truth for skills, MCP servers and instruction files across every agent

**Status:** Proposed (Phase 1.1 shipped on `feat/agents-unify-skills-inventory`; the rest is planned)
**Date:** 2026-12-11
**Deciders:** Beer (owner) · SakThai (lead)

## Context

The same machine runs about ten coding agents next to the six Sak personas:
Claude Code, Codex, Copilot, Gemini/Antigravity, OpenCode, MiniMax, cagent
(docker-agent) and Docker's Gordon. Ollama is also installed as a model
provider. Each agent keeps its own skills, MCP servers and instruction file, and
nothing keeps them in step.

**Measured on 2026-12-10 (read-only audit of WSL `~` and the Windows profile):**

- **Skills.** 970 `SKILL.md` files are in use, but only 836 distinct names.
  - About 510 are Sak-owned: `personas/*`, `.claude/skills`, `.agents/skills`.
  - About 460 are vendor-shipped: Claude/Codex/Gemini plugins and MiniMax built-ins.
  - 49 names are installed in more than one agent.
  - 39 names exist with different content. Most of these are vendor copies, such
    as superpowers in 4 places and vercel in 3.
- **MCP.** About 85 server entries for about 55 distinct services.
  - GitHub, Vercel and Hugging Face are each configured 2–3 times.
  - Sak's own servers are registered with no agent: `sak` (`server.json`),
    `services/sak-mcp-gateway`, `services/teams-copilot-mcp`.
  - Docker's MCP registry is empty, and `docker` is not on `PATH` inside WSL.
- **Instruction files.** Five root files tell agents different things:
  - `CLAUDE.md`, 594 lines
  - `.github/copilot-instructions.md`, 143 lines
  - `GEMINI.md`, 75 lines
  - `AGENTS.md`, 54 lines
  - `.opencode/AGENTS.md`, 22 lines

  The caveman style rule is copied into 4 tool-specific folders. No agent has a
  user-level instruction file. `.jules/` and `.Jules/` collide on
  case-insensitive filesystems.

The owner's goal is **better quality per agent**: each agent should get the
skills, tools and rules that make it best at its own job, as shown by evals
rather than by file counts.

## Decision

1. **Add an `agents/` tree as the single source of truth.** It holds:
   - `registry.yaml`, the agents and their paths
   - `profiles/<agent>.yaml`, each agent's role, skill include/exclude lists and MCP profile
   - `mcp/catalog.yaml`, each server listed once
   - `instructions/core.md` plus one overlay file per agent

   Generators write every agent-specific file from it, and each generator has a
   `--check` mode that fails on drift.
2. **Skills: curate vendor skills, never edit them.** Refactor, merge and eval
   only Sak-owned skills, using the existing shared + overlay model
   (`scripts/compose_persona.py`). Vendor skills are kept or disabled per agent
   through each agent's own mechanism. The ones Sak personas need are pinned in
   `skills-lock.json`.
3. **Distribute skills by copy.** A script exports each agent's set into a
   `sak/` folder inside that agent's skills directory, together with a hash
   manifest (`.sak-export.json`).
4. **MCP: use the Docker MCP Gateway as the hub.** `sak` runs as a custom catalog
   server. Each consumer gets exactly one `sak-hub` entry that runs
   `docker mcp gateway run --profile <name>`; the consumers are each agent and
   each persona. When Docker is unavailable, the same catalog generates direct
   per-server entries.
5. **Instructions: one core file plus an overlay per agent.** Root and
   user-level instruction files are generated and carry a "generated, edit
   `agents/instructions/`" header. Persona `AGENTS.md` files are rendered from
   one template plus `personas/<p>/persona.yaml`. `SOUL.md` stays hand-written.

## Options Considered

### Skills: curate vs fork vs Sak-only

| Dimension | Curate vendor (chosen) | Fork all into Sak | Sak-only |
|---|---|---|---|
| Complexity | Medium | High | Low |
| Survives vendor updates | Yes | No (forks drift) | Yes |
| Removes cross-agent duplicates | Yes, via per-agent disable | Yes | No |
| Maintenance | Pins only | Every forked skill | None |

### MCP: gateway hub vs `sak` proxy vs per-agent configs

| Dimension | Docker gateway (chosen) | `sak` proxies upstream | Per-agent configs |
|---|---|---|---|
| Complexity | Medium (Docker in WSL) | High (new code under the 96% coverage gate) | Low |
| Secrets | One store (`docker mcp secret`) | `~/.sakthai/.env` | About 8 config files |
| Isolation | Containers | In-process | Per agent |
| Single point of failure | The gateway (direct fallback exists) | The `sak` process | None |

### Distribution: copy vs symlink

| Dimension | Copy + `--check` (chosen) | Symlink |
|---|---|---|
| Survives repo move or a Windows-side agent | Yes | Breaks across the `\\wsl$` boundary |
| Drift | Detected by hash check | Impossible |
| Agents that reject symlinks | Works | Fails |

## Trade-off Analysis

- **Copies can drift; symlinks cannot.** Copying was chosen because half the
  agents run on the Windows side, and the hash check turns drift into a CI
  failure.
- **The gateway adds a runtime dependency on Docker.** In exchange, secrets live
  in one store, tools run in containers, and one profile per agent keeps each
  tool list small, which helps tool choice and saves tokens. The direct-entry
  fallback limits the damage when Docker is down.
- **Generated instruction files stop hand-editing in place.** A hand edit fails
  `make agents-check`. That is the intended cost of having one source of truth.

## Consequences

- **Easier:** adding a server or skill once for every agent; seeing what each
  agent has (`agents/skills-manifest.json`); onboarding a new agent, which is a
  registry entry plus a profile.
- **Harder:** quick edits to `CLAUDE.md` and similar files, which must now go
  through `agents/instructions/`; any agent's MCP access when Docker is broken.
- **To revisit:**
  - the trigger-eval thresholds (precision and recall ≥ 0.8);
  - whether Gordon can share a gateway profile;
  - adopting MCP `2026-07-28` (see `docs/mcp-roadmap.md`).

## Test strategy

| Area | Test type | What it proves | Where |
|---|---|---|---|
| Inventory | Unit (tmp trees) | Frontmatter name vs directory name, sha256, skip rules, duplicate and drift detection, JSON output | `tests/test_skills_inventory.py` (shipped, 6 tests) |
| Inventory edge cases | Unit | Malformed YAML falls back to the directory name; bad `--root` is rejected; missing root is skipped; unreadable file is reported, not fatal; paths are absolute | same file (follow-up) |
| Skill quality | Rubric | Every Sak skill passes the 10 `SKILL_RUBRIC_CRITERIA` | `scripts/eval_skills_10x.py` |
| Skill routing | Model eval | Per-agent precision and recall ≥ 0.8 for trigger prompts; after-refactor ≥ baseline | `scripts/eval_skill_triggers.py`, `evals/skill-triggers/` |
| Skill export | Unit + golden | Writes only under `sak/`; `--check` passes clean and fails after tampering; idempotent re-run | `tests/test_export_agent_skills.py` |
| MCP export | Golden files per format | Claude, Codex TOML, Gemini, OpenCode, Copilot, persona JSON; `--check` drift; `--direct` fallback | `tests/test_export_agent_mcp.py` |
| Gateway | Smoke (manual, needs Docker) | `docker mcp gateway run --profile claude` lists the `sak` tools; one `recall` call per agent | runbook |
| Instructions | Unit + drift | Core + overlay render; generated header present; `--check` fails on hand edit | `tests/test_gen_agent_instructions.py` |
| Repo invariants | Existing suite | Persona parity, SOUL consistency, persona security config stay green | `tests/test_persona_*`, `test_soul_consistency.py` |

Hermetic rule: generator tests write only to `tmp_path` and never touch real
agent folders. The repo's autouse `_isolate_home` fixture already redirects
`HOME`.

## Action Items

1. [x] Phase 1.1: `scripts/skills_inventory.py` + tests (commit `fb78714`).
2. [ ] Prerequisites (owner):
   - Docker Desktop WSL integration
   - install Ollama
   - fix the GitHub plugin token
   - back up agent configs
   - set the git identity
3. [ ] Phase 1.2: merge and rename Sak-owned skills into shared + overlay.
4. [ ] Phase 1.3: rubric gate, then the trigger eval baseline and after-refactor run.
5. [ ] Phase 1.4–1.5: vendor curation lists, then `export_agent_skills.py`.
6. [ ] Phase 2: `agents/mcp/catalog.yaml`, gateway profiles, then `export_agent_mcp.py`.
7. [ ] Phase 3: `agents/instructions/`, then `gen_agent_instructions.py`; ~~fix `.Jules`/`.jules`~~ (both removed 2027-01-02); add `make agents-check` to CI.
8. [ ] Phase 4: weekly drift and eval report.
