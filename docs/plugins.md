# Connecting Plugins & Skills

House of Sak features an extensible tool and skill runtime that lets you connect external Model Context Protocol (MCP) servers and inject custom domain skills dynamically.

---

## 🧩 Model Context Protocol (MCP) Servers

SakThai can automatically spawn, connect to, and route tool calls through external MCP servers communicating over standard input/output (stdio) or remote HTTP/SSE. For concrete recipes (SakKing, Composio, GitHub, SQLite, …) see [integrations.md](./integrations.md).

### Configuration (`mcp.json`)

To register external MCP servers, configure `~/.sakthai/mcp.json` (or persona configs under `personas/<name>/config/mcp.json`). It supports the standard `mcpServers` format:

```json
{
  "mcpServers": {
    "sqlite-explorer": {
      "command": "uvx",
      "args": ["mcp-server-sqlite", "--db-path", "/path/to/some.db"]
    },
    "github": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "your-token-here"
      }
    },
    "remote-service": {
      "url": "http://127.0.0.1:8000/sse",
      "transport": "sse"
    }
  }
}
```

### Loading Rules & Namespacing

1. **Auto-Discovery**: During `sakthai run` or `sakthai chat`, the registry reads `~/.sakthai/mcp.json` and connects to all active servers.
2. **Namespacing**: To avoid tool name collisions, tools imported from an MCP server named `<server>` are exposed with the prefix `<server>__`.
   * For example, the `query` tool in `sqlite-explorer` becomes `sqlite-explorer__query`.
3. **Graceful Failures**: If an MCP server fails to start, its errors are logged, and the agent loop continues with remaining tools.
4. **Disabling MCP**: Pass `--no-mcp` to `sakthai run` to run the loop with only built-in tools.
5. **Validation**: Every spec is checked by `MCPServerValidator` before the server is started — the whole argv is scanned, not just `command`. A rejected server is skipped with a warning, like one that fails to start.
6. **Pagination**: `tools/list` is followed to the end, so a server that pages its tools is read whole.
7. **Namespaced tools are still guardrailed**: `<server>__run_command` is subject to the same `SAKTHAI_SHELL_ALLOW` gate and command scanning as the built-in. See [`mcp-threat-model.md`](mcp-threat-model.md) §1.

### Transports

| `transport` / `type` | Meaning |
|---|---|
| `stdio` (or `local`) | Spawn `command` as a child process and speak newline-delimited JSON-RPC over its pipes. |
| `streamable-http` (or `http`) | POST JSON-RPC to `url`. Accepts a JSON or an SSE-framed reply; echoes `Mcp-Session-Id`; sends `MCP-Protocol-Version`. |
| `sse` | **Deprecated** alias for `streamable-http` — it never named an SSE transport. Warns once; see [`mcp-deprecations.md`](mcp-deprecations.md). |

Omitting the key infers `streamable-http` when the entry has a `url`, `stdio`
when it has a `command`.

### Built-in ecosystem servers

Besides the servers you configure, four ship **in code** — `genkit`,
`google_dev_knowledge`, `figma`, `huggingface` — loaded per persona and gated on
their credentials. `sakthai run` loads them automatically; `sakthai mcp list`
shows them only with `--builtins`. See [`mcp-builtin-servers.md`](mcp-builtin-servers.md).

### Confirmation for external tools

A tool from a server with no `tools` allowlist needs confirmation before every
call. `sakthai chat` asks; an unattended run (`sakthai run`, Telegram,
delegation) refuses it. To let unattended runs use a tool, name it in that
server's `tools` list. A non-empty `SAKTHAI_WRITE_ALLOW` also lifts the refusal,
but for every tool that needs confirmation. The allowlist is the operator's
consent, so do not list a browser-navigation tool for a persona that can read
private data: `SAKTHAI_EGRESS_ALLOW` does not cover external tools.

### Discovering servers

`sakthai mcp registry sync` caches the MCP Registry's catalog, and
`sakthai mcp registry search <query>` searches it. `sakthai mcp registry check`
reports configured servers the registry has since marked `deprecated` or
`deleted` — the supply-chain question a version pin cannot answer. See
[`mcp-registry.md`](mcp-registry.md).

### Serving MCP over HTTP

Besides the stdio server (`sakthai mcp`), the gateway serves the same tools over
Streamable HTTP at `POST /v1/mcp`. Tools marked `requires_confirmation` are
hidden there unless `SAKTHAI_MCP_HTTP_WRITE_ALLOW` is `1`, `true`, `yes` or `on`, because over a socket
there is no host to confirm with. See [`mcp-support-matrix.md`](mcp-support-matrix.md).

---

## 📜 Custom Skills

A *skill* in House of Sak is a directory containing a `SKILL.md` file that defines system prompt instructions, domain workflows, and procedural guidance.

### Skill Locations & Overlays

SakThai scans the following directories for skills:

1. `personas/<persona>/skills/` — Persona-specific skill overlays (SakThai 170, SakSee 106, SakKing 59, SakJules 56, SakSit 45, SakTan 26).
2. `personas/shared/skills/` — Universal shared skills available to all six personas (19 skills).
3. `~/.sakthai/<persona>/extensions/` — Persona-scoped installed git extensions.
4. `~/.sakthai/extensions/` — Shared installed third-party git extensions and plugins.
5. `~/.gemini/extensions/` — Gemini CLI extensions (when present).

> *Note: There is no root-level `skills/` directory.*

### Structure of a Skill

Each skill directory contains a `SKILL.md` file beginning with standardized YAML frontmatter:

```markdown
---
name: SakKing-coding-python-expert
description: Instructs the agent to prefer idiomatic, typed Python 3.11+.
category: coding
keywords: [python, type-hints, pep8, clean-code]
---

# Python Expert Skill

When writing Python code:
- Always use strict type hints.
- Favor list comprehensions over loops when readable.
- Adhere strictly to PEP 8 standards and Ruff conventions.
```

### Validation & Injection

* **List available skills**: Run `sakthai skills list`.
* **Validate skill metadata**: Run `sakthai skills validate` to check frontmatter schema compliance across all 481 skills.
* **Inject into a run**: Pass `--with-skills <skill-name>` to `sakthai run`:

  ```bash
  sakthai run "refactor this module" --with-skills SakKing-coding-python-expert
  ```

---

## 🔁 Syncing Skills SakKing Has Learned

SakKing accumulates *learned* (agent-created) skills over time at `~/.sakking/skills`. To pull the skills SakKing has **learned** into this repo as first-class `SakKing-` skills:

```bash
sakthai skills sync-sakking            # import learned skills into personas/sakking/skills/
sakthai skills sync-sakking --dry-run  # preview what would change
sakthai skills sync-sakking --sakking-home /custom/.sakking/skills
```

The importer reads `$SAKKING_HOME/skills` (default `~/.sakking/skills`), skips bundled and internal skills, rewrites each with canonical YAML frontmatter (recording `metadata.sakthai.source: sakking:<slug>`), and prefixes the name with `SakKing-`. The sync is **idempotent**: re-running rewrites only skills whose rendered content changed.

---

## 📦 Extensions (Git Bundles with Skills & MCP Servers)

SakThai enables cloning, managing, and evaluating third-party git extensions that provide bundled skills and Model Context Protocol (MCP) servers.

### Scoping: Shared vs. Persona-Scoped

Extensions can be installed globally or scoped to a specific persona:

* **Shared extensions**: Installed in `~/.sakthai/extensions/` (recorded in `~/.sakthai/extensions.json`). Available fleet-wide.
* **Persona-scoped extensions**: Installed in `~/.sakthai/<persona>/extensions/` (recorded in `~/.sakthai/<persona>/extensions.json`). Scoped strictly to that agent.

### Extension Manifest (`gemini-extension.json`)

Extensions may define MCP servers using `gemini-extension.json` at the root of the cloned repository:

```json
{
  "name": "example-extension",
  "version": "1.0.0",
  "description": "Example extension providing skills and MCP tools",
  "mcpServers": {
    "example-server": {
      "command": "uvx",
      "args": ["example-mcp-server"],
      "env": {
        "DEBUG": "0"
      }
    }
  }
}
```

### Extension Management CLI (`sakthai extensions`)

```bash
# List installed extensions
sakthai extensions list
sakthai extensions list --persona saksee
sakthai extensions list --all-personas --json

# Install an extension
sakthai extensions install https://github.com/foo/bar
sakthai extensions install https://github.com/foo/bar --persona sakjules

# Inspect extension details
sakthai extensions info bar [--persona sakjules] [--json]

# Validate extension containment, manifest schema, and skills
sakthai extensions validate [name] [--persona sakjules] [--json]

# Update extensions via git pull
sakthai extensions update [name] [--persona sakjules] [--all]

# Remove an extension
sakthai extensions remove bar [--persona sakjules]
```

### Extension Health Evaluation (`sakthai eval extensions`)

The fleet includes an 8-factor automated rubric (`EXTENSIONS_RUBRIC_CRITERIA`):

1. **`registry_valid`**: Extension registry is valid, non-corrupt JSON.
2. **`paths_contained`**: All extensions reside within authorized directories (zero path escape).
3. **`names_valid`**: Extension names conform to regex convention (`^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$`).
4. **`manifests_valid`**: `gemini-extension.json` passes schema and command checks.
5. **`skills_valid`**: All bundled `SKILL.md` files comply with YAML frontmatter rules.
6. **`isolation_safe`**: MCP server commands contain no dangerous shell injection patterns.
7. **`discovery_health`**: Discovery routines handle missing or corrupt files safely without crashing.
8. **`persona_scoping_ready`**: Extension infrastructure supports per-persona scoping across the fleet.

```bash
# Audit extension health across all personas
sakthai eval extensions

# Detailed rubric check for a single persona
sakthai eval extensions --persona sakjules --detailed

# Multi-trial consistency benchmark
sakthai eval extensions --times 10 --json
```
