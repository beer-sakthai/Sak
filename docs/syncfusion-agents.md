# Syncfusion for coding agents

Set up per [ai.syncfusion.com](https://ai.syncfusion.com). This repo ships the
**Syncfusion onboarding skill** and **MCP server configs** so coding agents
generate Syncfusion React code from verified APIs (the dashboard in
`apps/sak_agent_dashboard` is the React target). Each developer adds their own
MCP API key locally — no key is committed.

## What is committed

| Agent | Skill | MCP config file |
|---|---|---|
| Claude Code | `.claude/skills/agent-onboarding/` | `.mcp.json` |
| Gemini CLI | `.agents/skills/agent-onboarding/` | `.gemini/settings.json` |
| OpenCode | `.agents/skills/agent-onboarding/` | `opencode.jsonc` |
| Codex | `.agents/skills/agent-onboarding/` | `.codex/config.toml` |
| Antigravity (IDE + CLI) | `.agents/skills/agent-onboarding/` | *(local only — see below)* |

Claude Code reads `.claude/skills/`; the other agents read the universal
`.agents/skills/` tree. All MCP configs point at the same server
(`@syncfusion/react-mcp@2.0.1`) and the same local key file.

## Local setup (per developer)

### 1. MCP API key (all agents)

The MCP server reads the key from a file outside the repo. Get the key from
your Syncfusion account at <https://www.syncfusion.com/account/api-key>, then:

```bash
mkdir -p ~/.syncfusion
printf '%s' 'YOUR_MCP_API_KEY' > ~/.syncfusion/api-key.txt
chmod 600 ~/.syncfusion/api-key.txt
```

This MCP key is **not** a Syncfusion product license key — the two are
different credentials and neither grants the other. Never commit either.

### 2. Per-agent notes

- **Claude Code / Gemini CLI** — nothing else. The committed config expands
  `${HOME}` to the key file above. Restart the agent, then confirm the
  `sf-react-mcp` server is connected (`/mcp` in Claude Code,
  `gemini mcp list` for Gemini).

- **OpenCode** — nothing else. `opencode.jsonc` expands `{env:HOME}` to the
  key file.

- **Codex** — Codex does not expand `${HOME}` in its config, so the committed
  `.codex/config.toml` forwards the key path from your shell. Export it (add to
  your shell profile):

  ```bash
  export Syncfusion_API_Key_Path="$HOME/.syncfusion/api-key.txt"
  ```

- **Antigravity (IDE + CLI)** — its only project-scoped MCP path is
  `.agents/mcp_config.json`, which repo hygiene
  (`tests/test_repo_hygiene.py`) does not allow, so configure it in the
  **global** config at `~/.gemini/config/mcp_config.json`:

  ```json
  {
    "mcpServers": {
      "sf-react-mcp": {
        "command": "npx",
        "args": ["-y", "@syncfusion/react-mcp@2.0.1"],
        "env": {
          "Syncfusion_API_Key_Path": "/your/home/.syncfusion/api-key.txt"
        }
      }
    }
  }
  ```

  Or via the CLI:

  ```bash
  agy mcp add -e Syncfusion_API_Key_Path="$HOME/.syncfusion/api-key.txt" \
    sf-react-mcp -- npx -y @syncfusion/react-mcp@2.0.1
  ```

  Antigravity's skill still loads from the committed `.agents/skills/`.

## Maintenance

- Skills are installed with the `skills` CLI and tracked in
  `skills-lock.json`; update with `npx skills update`. They are vendored
  upstream content and exempt from whitespace lint in `.gitattributes`.
- The MCP server version is pinned (`@2.0.1`). Bump it in each config file
  together.
- Using Syncfusion UI components in the app itself requires installing the
  `@syncfusion/ej2-react-*` packages and registering a product license key —
  that is a separate step, not covered here.
