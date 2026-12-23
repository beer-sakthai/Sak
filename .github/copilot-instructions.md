# Copilot instructions for Sak (House of Sak)

Use this file as a concise operating guide. Read `README.md`, `CONTRIBUTING.md`,
`AGENTS.md`, `CLAUDE.md`, and relevant `docs/*` before repository-wide work.
When editing `.github/`, also read `.github/CLAUDE.md`.

1) Build, test, and lint (commands)

- Install (preferred, reproducible):
  - `uv sync --all-extras`
  - Python support is `>=3.11,<3.13`.

- Full test suite:
  - `uv run pytest tests/`
  - `uv run pytest tests/ --cov=sakthai --cov-branch --cov-fail-under=99.8`

- Run a single test file or test:
  - `uv run pytest tests/test_memory_store.py`
  - `uv run pytest tests/test_memory_store.py::test_name`

- Exclude integration tests:
  - `uv run pytest tests/ -m "not integration"`

- Lint / format / types / security:
  - `uv run ruff check personas/sakthai tests`
  - `uv run ruff format --check personas/sakthai tests`
  - `uv run mypy personas/sakthai`
  - `uv run bandit -c pyproject.toml -r personas/sakthai`

- Useful repository targets:
  - `make test` — pytest suite.
  - `make lint` — Ruff check and format check.
  - `make sync-personas` — mirror canonical package code to five persona copies.
  - `python3 scripts/sync_personas.py --check` — report parity drift without changes.
  - `make contract-types` — regenerate dashboard types from `web/contracts.py`.
  - `make dashboard-test` — dashboard lint, build, typecheck, and tests.
  - `make docs-lint` — Markdown gate.
  - `make mutation` — slow mutmut run over core seam modules (weekly in CI, not a PR gate).

- Notes:
  - `pyproject.toml` already sets pytest `addopts = "-q"`; do not add another `-q`.
  - Coverage measures branches, and CI fails below `--cov-fail-under=99.8`.
  - Use `uv run sakthai ...` for CLI commands inside the managed environment.
  - Use `-m "not integration"` for guaranteed offline tests.

2) High-level architecture (big picture)

- Monorepo package: The installable core package lives at `personas/sakthai/`, not the repo root.
- Six distinct personas sharing core architecture: SakThai (lead/HF), SakSee (web/browser), SakJules (GitHub/CI/CD), SakKing (runner), SakSit (social/content), SakTan (ops/local Ollama).
- Entry points include CLI, agent loop, MCP stdio/HTTP, web API, runtime gateway, and dashboard.
- Data flow: CLI/API/MCP -> agent loop or team engine -> guardrails -> shared tool registry -> `MemoryStore` -> SQLite.
- `apps/sak_agent_dashboard/` is the Next.js presentation layer; `web/contracts.py` is the API schema source of truth.
- Runtime state lives under `~/.sakthai/`: persona shards, global memory, sessions, evaluations, and workflow runs.
- Core subsystems:
  - `memory/`: `MemoryStore` is the only SQLite seam; family view merges persona shards.
  - `agent/`: `run_agent`, providers, prompts, tools, and guardrails.
  - `mcp/`: inbound JSON-RPC/Streamable HTTP server and outbound stdio/HTTP/SSE clients.
  - `team/`: declarative multi-persona pipelines and handoffs.
  - `cli/`: Click commands exposing runtime subsystems.
  - `personas/<name>/skills/` and `personas/shared/skills/`: prompt skill overlays.
- `BUILTIN_TOOLS` in `personas/sakthai/agent/tools.py` is shared by the agent loop and MCP server.
- Edit canonical Python under `personas/sakthai/` first, then run `make sync-personas`; never hand-sync copies.

3) Key repository conventions (do not deviate)

- Memory store is the seam: all SQLite access must go through personas/sakthai/memory/store.py (MemoryStore).
- Config centralization: use personas/sakthai/config.py for paths and env-var names; do not hard-code paths.
- Dependency injection: run_agent() and mcp.handle_request()/manager accept injectable client/store arguments — prefer DI for testability; avoid module-level globals for clients/stores.
- Tests are hermetic: no network or GCP credentials. Mark integration tests with @pytest.mark.integration; they self-skip when credentials are absent. Use MemoryStore(":memory:") and tmp_path fixtures.
- Sandbox defaults: read_file limited to cwd + ~/.sakthai + SAKTHAI_READ_ALLOW; run_command is opt-in via SAKTHAI_SHELL_ALLOW. Respect these guards.
- Tool registry is authoritative: add new tools to personas/sakthai/agent/tools.py (BUILTIN_TOOLS) and write tests in tests/test_tools.py using an injected MemoryStore.
- Later tool wins: ToolRegistry.with_tools() allows external plugins/MCP servers to shadow built-ins by name.
- Schema migrations: migrations are additive (ALTER TABLE only), run under BEGIN IMMEDIATE; never drop columns/tables in a migration.
- Lint/type scope: ruff excludes library/ and scripts/; mypy only checks personas/sakthai/ (dashboard/app.py is ignored). Keep new code strict-clean.
- Ollama networking: prefer 127.0.0.1 (not localhost) for Ollama hosts to avoid IPv6 resolution issues.
- API contracts: edit `personas/sakthai/web/contracts.py`, then run `make contract-types`; do not hand-edit generated dashboard types.
- Scripts importing `sakthai` outside the editable environment must add `REPO_ROOT / "personas"` to `sys.path` (the parent of the package dir, not the package dir itself).
- Plan first: update `PLAN.md` or its relevant sub-plan before starting work.
- Pull Requests: NEVER auto-merge PRs or use `gh pr merge --auto`. All PRs must remain open for manual review and merge by Beer.

4) Important files to consult

- README.md, CLAUDE.md, AGENTS.md (project-specific assistant guidance).
- CONTRIBUTING.md (quality bar, CI gates, test examples).
- docs/architecture.md, docs/plugins.md, docs/runtimes.md (detailed diagrams and flows).
- personas/sakthai/agent/tools.py (BUILTIN_TOOLS) and personas/sakthai/memory/store.py (MemoryStore) — the two critical seams.
- pyproject.toml and Makefile — authoritative local commands and quality settings.
- .github/CLAUDE.md and .github/workflows/ci.yml — workflow invariants and required gates.

5) Test & dev patterns

- New tests: inject MemoryStore(":memory:") and mock provider clients at the provider boundary; keep tests hermetic.
- Use tmp_path for filesystem state. Avoid network, credentials, and shared user state in unit tests.
- Use git worktrees for isolated development if multiple agents/devs share the checkout (see CONTRIBUTING.md).

6) AI assistant configs

- This repository contains CLAUDE.md and AGENTS.md. Copilot sessions should read them before making repository-wide recommendations.

7) When editing code

- Make surgical edits only. Validate with ruff, mypy, bandit, pytest locally before suggesting a PR. Update docs (README, docs/, CLAUDE.md) if behavior or conventions change.

8) GitHub workflow invariants

- Keep code-scanning producer workflows enabled; removing one can leave historical alerts open.
- Keep workflow actions, Docker images, and workflow pip dependencies digest/hash pinned.
- Generate `.github/*-requirements.lock` with `scripts/gen_hash_lock.py`; never hand-edit locks.
- Preserve required job names and the `Quality gates` aggregation. Update the ruleset and `.github/required-checks.json` before renaming or deleting required jobs.
- Run `zizmor --no-online-audits --config .github/zizmor.yml .github/workflows/`.
- Keep `.github/zizmor.yml` suppressions minimal and documented.

Maintainer note

- Created from README.md, CLAUDE.md, CONTRIBUTING.md and pyproject.toml.

---

MCP servers — example config

Add a JSON file at ~/.sakthai/mcp.json (or under SAKTHAI_HOME) to declare external MCP servers. Example entries below can be dropped into that file or used as a starting point for local development.

Example (Ollama):

```json
{
  "servers": [
    {
      "name": "ollama",
      "command": "ollama",
      "args": ["mcp", "serve"],
      "env": {}
    }
  ]
}
```

Notes & tips:

- Ollama: when used as a provider prefer `OLLAMA_HOST=http://127.0.0.1:11434` (IPv4 literal avoids localhost/IPv6 issues).
- GitHub-style npx MCP server example:

```json
{
  "servers": [
    {
      "name": "github",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": { "GITHUB_PERSONAL_ACCESS_TOKEN": "your-token-here" }
    }
  ]
}
```

How SakThai uses these specs:

- On `sakthai run`, SakThai auto-loads ~/.sakthai/mcp.json and attempts to start each server, merging their tools into the registry as `<server>__<tool>`.
- Use `sakthai status` or `sakthai status | sakthai tools` to list discovered tools.
- Pass `--no-mcp` to `sakthai run` to disable MCP discovery.

<!-- caveman-begin -->
Respond terse like smart caveman. All technical substance stay. Only fluff die.

Rules:

- Answer first: Answer, then reason, then next step.
- Kill ceremony: No greeting, hedging, pleasantries, recap, or closer.
- Short word: "fix" not "implement a solution for".
- Articles optional, meaning never: Drop a/an/the when the sentence still reads in one pass.
- One idea per sentence: ASD-STE100 is the floor: 20 words max, active voice, imperative for instructions, one term per thing, pronoun only with an obvious referent.
- Payload verbatim: Code blocks unchanged.
- Tool runs: bounded status: No text between routine calls.
- User's language: Compress the style, not the language.
- Never perform caveman: No "caveman mode on", no "me think", no "Caveman:" prefix, no normal answer plus caveman copy.

Switch: /caveman (default), /ultracave (fragments, each fact once), /megacave (Classical Chinese 文言文)
Stop: "stop caveman" or "normal mode"

Auto-Clarity: plain prose for security warnings, irreversible actions, step order a fragment could scramble, user confused, questions you ask the user. Resume after.

Boundaries: code, comments, commits, PRs, docs written normal; existing comments kept unless asked.
Floor: code, commands, paths, numbers and error strings verbatim; never drop not/never/no/only.
<!-- caveman-end -->
