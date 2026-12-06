# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`sakthai-agent` **v2.0** — a personal learning agent with a durable SQLite
memory, a provider-agnostic tool-using agent loop, and an MCP server, all
sharing one tool registry. This repo is the hub of the six-persona "Sak family";
SakThai is lead.

v2 is a from-scratch rewrite of the original `SakThai-Agent` (the "OG"). Treat
the OG as a read-only blueprint for intent; never copy its code or layout. v2 is
local-first: there is **no** `app/` cloud bundle, `sync-app-package.sh` step, or
`sakthai/cloud/` module.

## Must know before editing

- **The package is `personas/sakthai/`**, not the repo root
  (`[tool.setuptools.package-dir] sakthai = "personas/sakthai"`). There is no
  nested `personas/sakthai/sakthai/` directory.
- **Five other personas carry full copies of that package.** After editing any
  `.py` under `personas/sakthai/` outside `skills/`, `config/`, `evolution/` and
  `tests/`, run `make sync-personas` or the parity tests fail CI.
- **Plan in `PLAN.md` first** — see "Workflow: Plan First".
- **Never merge a PR or enable auto-merge** (`AGENTS.md` rule 5). Leave every PR
  open for Beer to review and merge.
- **Counts in this file go stale.** Re-derive before quoting one (commands under
  "Monorepo layout").

## Related repositories

| Repo | Owns | Boundary with this repo |
|---|---|---|
| `beer-sakthai/Sak` | This repo: the `sakthai` package, the six personas, memory, MCP, web API, `training/` HF Jobs definitions. | — |
| `beer-sakthai/openenv-rl-training` | SFT (QLoRA on Qwen2.5) and RL (GRPO over OpenEnv) training, the agentic-eval harness, `FINDINGS.md`. | `training/sakthai-7b-lora/train.py` pushes the adapter that is the GRPO base there. No shared code, deliberately incompatible pins: never cross-import, never restate its benchmark numbers here. |
| `beer-sakthai/codeql-action` | A fork of `github/codeql-action` with local dependency-advisory fixes. | Not used here. Workflows pin **upstream** `github/codeql-action` by SHA; repointing them at the fork would break Scorecard's Pinned-Dependencies check. |

## Monorepo layout

Only `personas/sakthai/` is a build target; the rest is personas, deployment
config, training assets, apps and docs.

```
personas/          six persona dirs; personas/sakthai/ is the installed package, the other five are copies
personas/shared/   skills/ shared by every persona, config/, model_roster
tests/             the pytest suite for the package
library/           curated skills (a live skill root; predates the Sak- naming)
apps/              sak_agent_dashboard (Next.js) with an embedded workflow_engine/
services/          servicequotebot, sak-mcp-gateway, teams-copilot-mcp, patchflow, inference-endpoint, HF dataset publishing
infra/             vm-agents (per-persona systemd/env), cloudflare, pw-poc, servicequotebot, sakthai-training-space
training/          LoRA/model runs and HF Jobs definitions
evaluation_tasks/  lm-evaluation-harness tasks (run-evals.yml)
scripts/           maintenance scripts (sync_personas, compose_persona, export_agent_repo, gen_*)
docs/              architecture, security, ADRs, plans/specs under docs/superpowers/
```

`assets/` holds untracked branding PNGs. The old root `skills/` directory was
removed and is not a skill root.

```bash
find personas/<persona>/skills -maxdepth 1 -mindepth 1 -type d | wc -l    # persona skill count
diff -rq personas/sakthai personas/<persona> -x skills -x config -x '*.md' -x evolution -x __pycache__   # copy drift
ls tests/test_*.py | wc -l                                                 # test files
uv run pytest tests/ --cov=sakthai --cov-branch                            # test count + coverage
```

Measured 2026-12-05 at `3121299`: 274 test files, 5,010 passed / 9 skipped,
97.10% coverage, 35 built-in tools.

### The persona package copies

`personas/sakthai/` is what `import sakthai` resolves to and what
ruff/mypy/bandit/pytest run against. Each of the other five
(`personas/<persona>/`) is a full real copy of the package tree next to its own
`SOUL.md`, `skills/`, `config/` and `evolution/`. Only `personas/sakthai/` is
installed and run. ADR-0001 (`docs/adr/ADR-0001-persona-package-duplication.md`)
records why.

Parity is enforced by `tests/test_persona_package_parity.py` (byte-compares every
`.py` on the parity surface, and flags modules the canonical tree no longer
has), `test_persona_guardrails_parity.py`, `test_persona_web_server_parity.py`
and `test_persona_structure_parity.py`. Sync with `make sync-personas`
(`scripts/sync_personas.py`), never by hand; `python3 scripts/sync_personas.py
--check` reports drift without changing anything.

### Personas

`config.PERSONA_NAMES`: sakking, sakthai, saksee, saksit, sakjules, saktan. Each
persona directory has:

- `SOUL.md` — identity, prepended to the system prompt by `run`/`chat --persona`.
- `skills/` — that persona's flat skill overlay, one directory per skill.
- `config/` — `config.yaml` (default model/provider, read by
  `config.persona_model_defaults()`), `mcp.json`, `gateway_voice_mode.json`,
  sometimes `workspace.yaml`.
- `evolution/` + `evolve_agent.sh` — the self-evolution subproject; CI builds
  only SakThai's (`agent-self-evolution.yml`).
- `PLAN.md`, `CYCLE.md`, `MEMORY.md`, `HANDOFF.md`, `BACKPACK.md` — working
  notes. No code reads them, but the auto-cycle skill dispatches from `PLAN.md`.

`tests/test_soul_consistency.py` fails if a persona lacks one of those notes, if
SOULs drift apart, or if any tells an agent to `npx -y` a package `@latest`. The
Hugging Face router needs the full `org/model` ID and serves only Hub models.
The VM deployment overrides every persona's model with Azure OpenAI in
`infra/vm-agents/sakthai-agent-run.sh`. Skill names use `Sak-` for shared skills
and `Sak<Name>-` per persona, checked by `sakthai skills validate --naming`.

## Commands

```bash
# Setup: Python 3.11 or 3.12 (pyproject pins <3.13; uv picks a matching interpreter)
uv sync --all-extras          # --all-extras is required: hypothesis (dev extra) is needed to collect tests/
uv run sak setup              # provider/key/model wizard → ~/.sakthai/config.toml + ~/.sakthai/.env

# Tests
uv run pytest tests/                                   # full suite
uv run pytest tests/test_memory_store.py               # one file
uv run pytest tests/test_memory_store.py::test_name    # one test
uv run pytest tests/ -m "not integration"              # skip tests that may hit real endpoints
uv run pytest tests/ --cov=sakthai --cov-branch --cov-fail-under=96   # the CI coverage gate

# Lint / format / types / security (what ci.yml runs)
uv run ruff check personas/sakthai tests
uv run ruff format --check personas/sakthai tests      # drop --check to apply
uv run mypy personas/sakthai                           # strict
uv run bandit -c pyproject.toml -r personas/sakthai

# Smoke-test the CLI, agent preflight, web API and MCP server in a throwaway SAKTHAI_HOME
uv run python .claude/skills/run-sakthai-agent-v2/driver.py

# Dashboard (Node 22+)
cd apps/sak_agent_dashboard && npm ci --no-workspaces && npm run lint && npm test
```

- `pyproject.toml` already sets `addopts = "-q"`. Adding another `-q` makes it
  `-qq`, which hides the pass/fail summary line.
- `sakthai` is only on `PATH` inside the venv; use `uv run sakthai …`.
- The driver currently fails one check, `run --dry-run --with-skills`, because
  it asks for a skill (`sakthai-security-red-teaming`) that doesn't exist. No
  workflow runs it.
- Other `make` targets:
  - `compose-personas` — full skill trees into `build/personas/`.
  - `export-agent-repo PERSONA=<name>` / `export-agent-repos` — standalone
    persona repo snapshots.
  - `contract-types` — regenerates the TypeScript types from `web/contracts.py`;
    `ci.yml`'s `contracts` job fails on drift.
  - `system-snapshot` — regenerates the dashboard System view's data. Not a CI
    gate.
  - `readme-metrics`.
  - `mutation` — mutmut. Slow, local only.
  - `dashboard-test` — npm lint → `next build` → tsc → test. `next build` uses
    `next/font/google`, so it needs network.
  - `dashboard-dev` — API on :3001 plus `next dev` on :3000, with CORS and the
    token wired up.
- Git hooks: `.githooks/pre-commit` fails if `uv.lock` is out of sync with
  `pyproject.toml`. `.githooks/pre-push` blocks every non-interactive push unless
  `SAKTHAI_PUSH_ALLOW=1` is set. Don't run `git config core.hooksPath .githooks`
  in agent or CI sessions, where every push is non-interactive.

## CI

About 180 workflows live in `.github/workflows/`. `ci.yml` produces all seven
status checks that ruleset "Heart" requires (`.github/required-checks.json`;
`tests/test_ci_consolidation_guards.py` keeps the two in step). These gate a
change:

| Workflow / job | Runs on | What it does |
|---|---|---|
| `ci.yml` `lint`, `test` | push to `main`, every PR | README-metrics check, ruff + format → mypy + bandit → pytest with the coverage gate on Python 3.11 and 3.12, plus `services/patchflow/tests` |
| `ci.yml` `quality-gates` | same | `Quality gates` (required): fails unless `changes`, `lint` and both `test` legs succeeded |
| `ci.yml` `skill-validation`, `security`, `gitleaks` | same | skill validation + `make compose-personas`; workflow-permission lint, zizmor, tracked-secret check; gitleaks (`.gitleaks.toml`, history baselined in `.gitleaksignore`) |
| `ci.yml` `dependency-review` | PR | runs `dependency-review-action` with `fail-on-severity: high`, but the step has `continue-on-error: true`, so it reports and does not block |
| `ci.yml` `contract` | same | whitespace and persona-mirror-edit checks; agent definition, compose and export suite when persona or contract files change |
| `ci.yml` `dashboard`, `workflow-framework`, `contracts` | push to `main`; PRs that touch `apps/` or `web/contracts.py` | dashboard lint → build → tsc → Vitest; `workflow_engine` pytest; generated-type drift |
| `pylint.yml` | push/PR | pylint over `personas/sakthai` and `tests` |
| `secret-scan.yml` | daily | the nightly gitleaks sweep across branches |
| `dependency-audit.yml` | dependency PRs, weekly | pip-audit over `uv.lock`, the training-space locks and PEP 723 scripts under `training/` |
| `subprojects.yml` | changes under `services/teams-copilot-mcp/` or `services/sak-mcp-gateway/` | each tree's own pytest from its own `uv.lock` |
| `agent-self-evolution.yml` | changes under `personas/sakthai/evolution/`, `personas/sakthai/tests/` | that subproject's suite |
| `codeql.yml`, `bandit.yml`, `ossar.yml`, `scorecard.yml` | push/PR/weekly | code-scanning producers |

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
  artifact of the latest `ossar.yml` run on `main`, via the Actions API (agent
  tokens lack `security_events`). Pinned-Dependencies findings in developer-run
  setup scripts and `infra/` Dockerfiles are left on purpose. Branch-Protection,
  Code-Review, CII and Fuzzing are repository settings, not commits.
- **CodeQL is an advanced setup.** Default setup must stay disabled in
  repository settings, or every run fails.
- **`branch-cleanup.yml`** (manual) treats a branch as eligible when
  `git merge-tree --write-tree main <branch>` resolves to `main`'s own tree.
  Protected branches and open-PR heads are never eligible.

### Coverage

- **Floor:** 96%, with branch coverage, over the `sakthai` package
  (`telegram/bot.py` omitted).
- **Current:** 97.10% on Python 3.11 and 97.09% on 3.12 (2026-12-05), so about
  1.09pp of headroom — roughly 315 statements or branches. CI runs both
  versions, and the lower one decides. Raise coverage; don't lower the floor.
- **The gate is `--cov-fail-under=96` on the command line** in `ci.yml`.
  `[tool.coverage.report] fail_under` on its own printed FAIL but didn't fail
  the step. Keep the two in step.
- **`precision = 4` in `[tool.coverage.report]` makes the check exact.** The
  check rounds the total before comparing: at the default of 0, 95.5% passed,
  and at 2, 95.9996% did. Four decimals hold while the suite has under 80,000
  statements+branches.
- **Home isolation:** `tests/conftest.py` has an autouse `_isolate_home` fixture
  that points `HOME`, `USERPROFILE` and `SAKTHAI_HOME` at a per-test temp
  directory, and `tests/test_home_isolation.py` guards it.
  - **`HOME` is the knob, not `SAKTHAI_HOME`.** `config.persona_memory_db_path()`
    resolves from `Path.home()`.
  - **The sandbox is deliberately not under `tmp_path`.** Skill-discovery tests
    assert on everything under `tmp_path`.
  - **To test the `Path.home()` fallback,** opt out with
    `monkeypatch.delenv("SAKTHAI_HOME")`.

## Runtime entry points

Four ways in, all sharing `~/.sakthai/memory.db` by default (override the root
with `SAKTHAI_HOME`):

1. **CLI.** `sakthai` (alias `sak`; `sakthai.cli:main`). Groups: `learn`/`recall`/`memory`,
   `run`, `chat`, `mcp`, `web`, `cycle`, `skills`, `extensions`, `sessions`, `eval`,
   `team`, `client`, `hf`, `gateway`, `dashboard`, `telegram`, `train`, `lead`,
   `platform`, `repo`, `ci`, `quota`, `wiki`, `write`, plus `doctor`/`setup`/`status`/`tools`.
   `sakthai --help` is authoritative.
2. **Agent loop.** `sakthai run "<task>"`, with providers anthropic, google,
   openai, ollama, gateway and huggingface.
   - `--dry-run` resolves the provider, credentials, model and tools without an
     API call. It exits 1 without a credential; a placeholder key is enough.
   - `--with-skills` fails a dry run on an unknown skill name; a live run warns
     and continues.
   - `--sandbox` re-runs inside the `Dockerfile.sandbox` container with only
     `memory.db` mounted, and can't be combined with `--persona`.
   - Also `--fast`, `--stateless`, `--caveman` and `--persona`.
3. **Chat REPL.** `sakthai chat`, the same loop turn by turn.
4. **MCP server.** `sakthai mcp` over stdio, plus Streamable HTTP at
   `POST /v1/mcp` through the gateway.

Non-obvious behavior:

- **Persona flags.** `--persona` is a *group-level* option on `memory`
  (`sakthai memory --persona X stats`). `memory sync` and `memory pull` reject
  it.
- **External MCP tools** join a run namespaced as `<server>__<tool>`.
- **Slash commands.** A task starting `/plugin:command` resolves
  `<root>/<plugin>/commands/<command>.md` across the skill roots and injects it
  (`_parse_slash_command()` in `agent/loop.py`).
- **The cycle stage is itself a fact** (kind `cycle`), so fact counts include
  it.

## Architecture

Data flows CLI/MCP → agent loop → guardrails → tool registry → `MemoryStore` →
SQLite. [`docs/architecture.md`](docs/architecture.md) has the full diagram. Paths
below are relative to `personas/sakthai/`.

### Seams and core modules

- **`config.py`** is the single source of paths and env-var names, and owns
  secret redaction (`SECRET_PATTERN`, `register_secret()`, `redact_secrets()`).
  New paths and env vars go here.
- **`auth.py`**: always call `resolve_anthropic_client()`, never construct a
  client yourself.
  - Anthropic chain: `ANTHROPIC_API_KEY` → `ANTHROPIC_AUTH_TOKEN` → Claude CLI
    OAuth.
  - Gemini uses the Gemini CLI OAuth token.
  - `resolve_openai_credentials` covers OpenAI-compatible endpoints.
- **`giturl.py`**: every user-supplied URL passed to git goes through
  `validate_git_url()`. It blocks `-` prefixes, `ext::` transports and other
  schemes.
- **`memory/store.py`**: `MemoryStore` is the only code that touches SQLite.
  - It stores facts and observations in WAL mode.
  - Migrations in `_migrate_schema()` are additive only: `ALTER TABLE` under
    `BEGIN IMMEDIATE`.
  - `render_prompt_block()` feeds the system prompt.
  - The rest of `memory/`: `provider` (context limiting), `backup`, `sync` (git
    JSONL and HTTP), `merged` and `session_search`.
- **`agent/tools.py`**: `BUILTIN_TOOLS` is the one tool definition, used by both
  the agent loop and the MCP server.
  - `run_agent_loop` is MCP-only, and guarded by `SAKTHAI_AGENT_ACTIVE` against
    recursion.
  - The Microsoft Graph mail and calendar tools exchange a refresh token for an
    access token on every call. The token comes from env or from
    `~/.sakthai/graph_token.json`, seeded by `scripts/graph_device_login.py`.
- **`agent/registry.py`**: on a name clash the later tool wins, so plugins and
  external MCP tools can shadow built-ins.
- **`agent/loop.py`**: `run_agent()`.
  - `client`, `store`, `guardrail_policy` and `context_filter` are injectable.
  - It appends an `EvalRecord` to `~/.sakthai/eval.jsonl` (`agent/eval.py`) and
    writes session logs to `~/.sakthai/sessions/`.
  - Defaults (model, max tokens, iterations, opt-in wall-clock budget) are at
    the top of the file.
- **`agent/coordinator.py`**: `run_persona_task()` delegates in-process to
  another persona, using that persona's shard, skills, MCP config and model
  defaults.
  - A `ContextVar` chain caps depth at 2 and raises `DelegationDepthError` or
    `DelegationCycleError`.
  - It backs `delegate_to_persona`, `team/engine.py` and `client/verifier.py`.
- **`agent/prompt_builder.py`** is wired into `loop.py:_build_system()` and
  `evolution/prompts/prompt_module.py` (`context_manager.py` removed).
  `loop.py:_build_skills_block()` still imports `render_skills_prompt_block`
  from `skills.py`.
- **`agent/context_filter.py`**: `TurnSummarizationFilter` truncates old long
  turns; it does not summarize them.
- **`agent/chat.py`** keeps terminal I/O injectable at the edges.
- **`agent/providers/`**: `anthropic`, `gemini`, and `openai_provider`.
  - `openai_provider` covers OpenAI-compatible APIs, Ollama (always
    `127.0.0.1`), the `gateway` provider and the Hugging Face router, all over
    httpx.
  - Retries use tenacity, in `base.py`.

### Per-persona memory shards

- **Where shards live.** Each persona has its own shard at
  `~/.sakthai/<persona>/memory.db`, separate from the legacy unscoped
  `~/.sakthai/memory.db`.
- **Two path functions.** `memory_db_path()` honors `SAKTHAI_HOME`; the VM runs
  each persona with `SAKTHAI_HOME=$HOME/.sakthai/$AGENT`.
  `config.persona_memory_db_path()` resolves from `Path.home()`, independent of
  `SAKTHAI_HOME`.
- **`--persona`.** On `learn`, `recall`, `run`, `chat` and `memory`, it selects
  that persona's shard. On `run` and `chat` it also:
  - prepends the persona's `SOUL.md`,
  - resolves skills against its overlay,
  - loads its `config/mcp.json` unless `SAKTHAI_MCP_CONFIG` is set,
  - uses its model defaults when the flags are left at their defaults.
- **Shards appear on first write.**
- **The family view.** `sakthai memory family` (`FamilyMemoryView`) merges every
  shard and the legacy DB into one read-only, deduplicated view. Given a `QUERY`
  or `--tag`, it returns the newest matching facts across shards instead; that
  is how personas read each other's hand-offs.

### Security (`agent/guardrails.py`, `agent/security_hardening.py`)

- **`agent/guardrails.py`**: `GuardrailPolicy` checks every tool call, and
  `DEFAULT_POLICY` is what `run_agent` uses. It blocks:
  - `run_command`, unless `SAKTHAI_SHELL_ALLOW` is set;
  - destructive shell commands;
  - sensitive paths, matched case-insensitively for relative and absolute paths,
    including `make -C`/`-f`;
  - secret-bearing tool output.
- **Hardening modules.** `security_hardening.py` holds `MCPServerValidator`,
  `SecurityLevel`, `SecurityEvent`, and `AuditLogger` (`guardrails_hardened.py`
  removed; Unicode/heredoc/CRLF defenses live in `guardrails.py`).
- **Regression tests.** Every closed bypass gets one (`test_guardrails_*`,
  `test_sentinel_*`, `test_security_*`).
- **`web/server.py`**:
  - **Auth.** Every path except `/health` needs the bearer token, accepted from
    the header, a `token`/`bearer_token` query parameter, or a cookie, and
    compared with `secrets.compare_digest`. The token is stored as a `web_auth`
    fact; manage it with `sakthai web setup` and `web regen-token`.
  - **Cookies.** Build `Set-Cookie` from the server-side token, never from the
    request string (a CodeQL finding).
  - **Binding.** Loopback only, unless `SAKTHAI_WEB_ALLOW_PUBLIC` is `1`, `true`, `yes` or `on`.
  - **CORS.** Only for the one origin in `SAKTHAI_WEB_CORS_ORIGIN`: never `*`,
    and never `Allow-Credentials`.
- **Per-persona copies.** `guardrails.py` and `web/server.py` both have parity
  tests, so run `make sync-personas` after changing either.

### MCP (`mcp/`)

- **`server.py`**: the inbound stdio JSON-RPC server. `handle_request` is a pure
  function that reuses `BUILTIN_TOOLS` and serves tools, resources and prompts.
- **`protocol.py`**: negotiates revisions 2024-11-05 → 2025-11-25, and answers
  2025-11-25 for anything unknown; it never echoes the client's value.
  `2026-07-28` is deliberately excluded: it removes `initialize`, `ping` and
  sessions, so adopting it is a rewrite (`docs/mcp-roadmap.md`).
- **`http.py`**: Streamable HTTP with an `Origin` check. It hides
  `requires_confirmation` tools unless `SAKTHAI_MCP_HTTP_WRITE_ALLOW` is `1`, `true`, `yes` or `on`.
- **`resources.py`**: includes the `ui://` MCP App view, behind
  `SAKTHAI_EXPERIMENTAL`.
- **`registry.py`**: `sakthai mcp registry sync|search|check`. `check` and
  `doctor` flag configured servers that the registry marks deprecated or
  deleted.
- **`lifecycle.py`** generates `docs/mcp-deprecations.md` (through
  `scripts/gen_mcp_deprecations.py`, with a drift test). Never edit that doc by
  hand.
- **Outbound:**
  - `client.py` speaks stdio and remote HTTP/SSE, and namespaces tools.
  - `manager.py`'s `connect_servers()` fails soft.
  - `servers.py`'s `load_server_specs()` reads `~/.sakthai/mcp.json`,
    `SAKTHAI_MCP_CONFIG`, the persona's `config/mcp.json` and extensions.

```json
{
  "mcpServers": {
    "local-server": { "command": "npx", "args": ["-y", "my-mcp-pkg"], "tools": ["tool1"] },
    "remote-server": { "url": "http://127.0.0.1:8000/sse", "transport": "sse" }
  }
}
```

### Other subsystems

- **`cli/`**: Click commands, one file per area. `cli/__init__.py` binds groups
  under `*_cmd` aliases, so `sakthai.cli.<name>` keeps resolving to the module
  rather than the command object.
- **`skills.py`**: skill roots, in order:
  1. the persona's overlay (else `personas/sakthai/skills/`),
  2. `personas/shared/skills/` — listed twice, since `SHARED_SKILLS_DIR` and
     `LIBRARY_DIR` are the same path (harmless),
  3. `library/`,
  4. `~/.sakthai/extensions`,
  5. the Gemini extensions directory.
- **`cycle/`**: the Dream → Hope → Care → Joy → Trust → Growth state machine.
- **`gateway/`**: the Runtime Gateway behind `sakthai gateway`. It serves
  OpenAI-compatible and REST APIs, and the HTTP MCP endpoint.
- **`agent_platform/`**: agent-platform integrations (Antigravity agent, Jules
  worker, harness export).
- **`ci/`**: workflow analytics and health scoring (`ci/audit.py`), behind
  `sakthai ci`.
- **`web/`**:
  - `api.py` builds the dashboard payloads.
  - `contracts.py` defines their shapes, and `scripts/gen_dashboard_types.py`
    generates TypeScript from it.
  - The server runs API-only: no `dashboard/dist/` exists. The UI is
    `apps/sak_agent_dashboard/`.
- **Smaller packages:**
  - `team/` — declarative pipelines run through `run_persona_task`.
  - `client/` — ServiceQuoteBot client provisioning; the root follows
    `SAKTHAI_CLIENTS_DIR`, then `SAKTHAI_HOME`.
  - `extensions/` — git-cloned skill/MCP bundles.
  - `learn/` and `lead/` — fact capture and ingestion.
- **`telegram/`**:
  - `bot.py` runs `run_agent()` in-process.
  - `workflow_executor.get_available_workflows()` lists installed workflow
    skills for `/workflows` and `/workflow`.
  - It is held to a lower bar: mypy ignores it and coverage omits `bot.py`.

## Tests

`tests/` is the package's suite. `conftest.py` holds the fixtures, and
`security_audit.py` is a helper, not a test module.

- **Hermetic.** Tests use no network and no GCP credentials. Tests marked
  `@pytest.mark.integration` self-skip when their credential or endpoint
  (`ANTHROPIC_API_KEY`, `OLLAMA_HOST`, `LOCAL_API_BASE`, …) is unset or
  unreachable, so a set `OLLAMA_HOST` makes `uv run pytest tests/` call a real
  local model. `ci.yml` does not pass `-m "not integration"`; pass it yourself
  for a guaranteed offline run.
- **New tests:** inject `MemoryStore(":memory:")`, mock the provider client at
  the boundary, and use `tmp_path` for files.
- **Repo invariants have tests too:**
  - `test_soul_consistency.py`;
  - `test_persona_security_config.py` (persona `config/`: `npx` servers
    version-pinned, no pre-approved dangerous commands, a fail-closed `security`
    block);
  - `test_compose_persona.py`, `test_export_agent_repo.py`.
- **Other test trees** run only when their paths change, so a green `test` job
  says nothing about them:
  - `apps/sak_agent_dashboard/src/tests` (Vitest) and
    `apps/sak_agent_dashboard/workflow_engine/tests` (pytest, no coverage), run
    by `ci.yml`'s `dashboard` and `workflow-framework` jobs, on PRs only when
    `apps/` or `web/contracts.py` changes;
  - `services/teams-copilot-mcp/tests` and `services/sak-mcp-gateway`'s tests,
    run by `subprojects.yml`;
  - `services/patchflow/tests` is the exception: the `test` job runs it every
    time.

## Conventions

- **The memory store and the tool registry are the seams.** All SQLite access
  goes through `MemoryStore`. Everything an agent or MCP client can do goes
  through `agent/tools.py`.
- **No hard-coded paths.** Use `config.py`.
- **Dependency injection over globals.** `run_agent()` and `handle_request()`
  take injectable clients, stores, policies and filters.
- **Sandbox defaults are deliberate.**
  - `read_file` is limited to the cwd, `~/.sakthai` and `SAKTHAI_READ_ALLOW`.
  - `run_command` is opt-in through `SAKTHAI_SHELL_ALLOW`.
- **Lint and type scope.** CI lints only `personas/sakthai` and `tests`. mypy is
  `strict` over `personas/sakthai`, except `sakthai.telegram.*`, which has
  `ignore_errors`. Don't "fix" lint in other trees.
- **Migrations are additive.** Never drop a column or table.
- **Scripts need `sys.path`.** A script under `scripts/` that runs outside the
  venv must run `sys.path.insert(0, str(REPO_ROOT / "personas" / "sakthai"))`
  first.
- **Never merge or auto-merge PRs.**

## Workflow: Plan First

- **Always read and update `PLAN.md` before starting any work** in this repository.
  - Mark tasks `[ ]` → `[/]` (in progress) at the start of a phase.
  - Mark `[/]` → `[x] YYYY-MM-DD` (done with date) once the work is verified.
- **Never start coding a phase until it is checked off in PLAN.md** as in-progress.
- Terse one-word or short user approvals like `process`, `go`, `do it`, `run` after a plan summary = explicit approval to execute all queued plan steps.

### PLAN.md Safety

- **Never overwrite `PLAN.md` entirely.** Use targeted chunk replacements only.
- When marking tasks complete, find and replace only the specific `- [ ]` or `- [/]` line(s) — not whole sections.
- After any edit to `PLAN.md`, immediately re-read it to verify the surrounding content is intact before continuing.

`PLAN.md` is the master index; sub-plans live in `product/PLAN.md`,
`security/SECURITY_FIXES_PLAN.md`, `personas/*/PLAN.md`, and
`docs/superpowers/plans/`. Link, don't duplicate.

## Environment variables with non-obvious behavior

The full set is defined in `config.py`. These are the ones that surprise people:

| Variable | Behavior |
|---|---|
| `SAKTHAI_HOME` | Moves `~/.sakthai` (memory, sessions, extensions, eval log), but not `--persona` shards, which follow `HOME` |
| `~/.sakthai/.env` · `~/.sakthai/config.toml` | Written by `sak setup` (`user_config.py`). Every `sak` run loads `.env` with `setdefault`, so exported vars win. `config.toml [defaults]` gives `run`/`chat` their provider/model: `flag > SAKTHAI_PROVIDER/SAKTHAI_MODEL > config.toml > persona config.yaml > built-in`. Bare `sak` opens `setup` until `config.toml` exists |
| `SAKTHAI_PERSONA` | Persona identity for systemd/Telegram launches; scopes skill discovery |
| `SAKTHAI_FAST` / `SAKTHAI_STATELESS` / `SAKTHAI_NO_MCP` | Truthy only for exactly `1`, `true`, `yes`, `on` (case-insensitive); `enabled` is false |
| `SAKTHAI_MODEL` / `SAKTHAI_PROVIDER` | Defaults for non-interactive launches; blank means unset |
| `SAKTHAI_WITH_SKILLS` | Comma- or space-separated |
| `SAKTHAI_SHELL_ALLOW` / `SAKTHAI_READ_ALLOW` | Enable `run_command` / extra `read_file` paths (`os.pathsep`-separated) |
| `SAKTHAI_MAIL_ALLOW` | Allowed `send_outlook_mail` recipients; **unset denies all** |
| `SAKTHAI_MCP_SECURITY_LEVEL` / `SAKTHAI_APPROVED_MCP` | `strict` with no approved list denies every external MCP server |
| `SAKTHAI_MCP_HTTP_WRITE_ALLOW` / `SAKTHAI_MCP_HTTP_ORIGIN` | HTTP MCP: expose confirm-required tools (same truthy set as `SAKTHAI_FAST`; `false` keeps them hidden) / extra allowed origins |
| `SAKTHAI_WEB_ALLOW_PUBLIC` / `SAKTHAI_WEB_CORS_ORIGIN` | Web API non-loopback bind (same truthy set as `SAKTHAI_FAST`; `0` keeps it on loopback) / the single CORS origin |
| `SAKTHAI_SANDBOX_NETWORK` | Docker `--network` for `run --sandbox` (e.g. `none`) |
| `SAKTHAI_DEFAULT_MODEL` / `SAKTHAI_DEFAULT_PROVIDER` | Written into provisioned client env files; the package never reads them |

The deployed-persona readers in `config.py` (`SAKTHAI_FAST`, `SAKTHAI_NO_MCP`,
`SAKTHAI_WITH_SKILLS`, `SAKTHAI_MODEL`, …) are tested in
`tests/test_config_deployment_env.py`. Add a case there when you change a
reader.

## Skills

Local Claude Code skills in this repo:

- `run-sakthai-agent-v2` — build, run or smoke-test the CLI, agent loop, MCP
  server and web API.
- `Sak-family-auto-cycle` — dispatch the six personas as a team.

A sakthai skill is a directory with a `SKILL.md`:

```yaml
---
name: my-skill
category: coding
description: One-line summary of what this skill does
version: "1.0"
platforms: [linux, macos, windows]
metadata:
  sakthai:
    tags: [python, testing]
    related_skills: [other-skill]
---

Body, injected into the system prompt when the skill is active.
```

`tags` and `related_skills` belong under `metadata.sakthai`. The parser falls
back to `metadata.hermes`, then to top-level fields. A `commands/<name>.md` file
inside a skill becomes a `/skill:command` slash command. Run `sakthai skills
list` to see what is discovered.

## Adding a built-in tool

1. **Define it.** Add a `Tool(..., annotations=_annotations(...))` to
   `BUILTIN_TOOLS` in `personas/sakthai/agent/tools.py`. `tests/test_mcp_server.py`
   fails if `annotations` is missing.
2. **Sync it.** Run `make sync-personas`.
3. **Done wiring.** It now appears in both `sakthai run` and `sakthai mcp`.
4. **Test it.** Add a test in `tests/test_tools.py` with
   `MemoryStore(":memory:")`.
5. **Guard it.** If it touches the filesystem or network, follow the
   `read_file` / `run_command` sandbox patterns, and check whether
   `agent/guardrails.py` needs a rule.

## Response style

This adopts `.cursor/rules/caveman.mdc`: replies to the user are terse, with all
technical substance kept.

- **Answer first,** then the reason, then the next step. No greeting, hedging,
  recap or sign-off.
- **Keep sentences short:** active voice, one idea each, short words. Drop
  articles only where the sentence still reads in one pass.
- **Keep payloads verbatim:** code, commands, paths, numbers and error strings.
  Never drop "not", "never", "no" or "only".
- **Switch to plain, full prose for:**
  - security warnings,
  - irreversible actions,
  - step-by-step orders,
  - a confused user,
  - questions you ask the user.
- **Write code, comments, commits, PRs and docs normally.** Keep existing
  comments unless asked.
- **Don't announce the mode** (no "caveman mode on"). Switch back to normal
  style when the user says "stop caveman" or "normal mode".

## Docs

| File | Contents |
|---|---|
| `docs/architecture.md` | Layer diagram and SQLite schema |
| `docs/runtimes.md` · `docs/plugins.md` · `docs/replication.md` | CLI/loop/MCP runtimes · skills and MCP extensibility · multi-agent memory sync |
| `docs/mcp-*.md` | MCP support matrix, threat model, registry, roadmap, built-in servers, deprecations (generated) |
| `docs/security-hardening.md` · `docs/SECURITY.md` | Each audit finding with its prevention pattern and regression test · security policy |
| `docs/audits/test-coverage-audit-*.md` | The coverage-audit series; `2026-12-05` is the latest |
| `docs/adr/` | Architecture decisions, including persona package duplication |
| `docs/SOUL.md` · `docs/USER.md` · `docs/OPERATING_CONTRACT.md` | Team identity · Beer's profile · agent operating rules |
| `AGENTS.md` | Repository rules and the SakJules PR protocol |
