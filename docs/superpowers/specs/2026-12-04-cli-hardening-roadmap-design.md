# `sak` CLI Hardening Roadmap — Design Specification

**Date:** 2026-12-04
**Status:** Draft (pending maintainer review)
**Tracks:** `PLAN.md` §12 open CLI phases (Phase 1, Phase 2, Phase 3/F6.2–F6.4, Phase 3/UX, Phase 4)
**Canonical Package:** `personas/sakthai/` (`sakthai` / `sak` Click 8 CLI)

---

## 1. Intent & Why

The `sak` / `sakthai` CLI has grown to **127 leaf commands** across **24 modules** under `personas/sakthai/cli/`. That growth created four compounding operational problems measured directly on `main` (`713b72d`):

1. **Slow startup and unsafe fallthrough (`cli/__init__.py`, `cli/agent.py`, `agent/loop.py`):**
   - `personas/sakthai/cli/__init__.py` eagerly imports all 24 CLI submodules on every invocation. Measured via `python -X importtime`: `import sakthai.cli` takes **4.30s warm** (**10.59s cold** for `sak --version`), with `sakthai.cli.agent` (`anthropic`, 2.31s) and `sakthai.cli.gateway` (`mcp` + `google.antigravity`, 1.72s) accounting for **94%** of startup latency while `click` + `sakthai` itself is **48ms**.
   - `SakThaiGroup.parse_args()` routes *any* unknown first argument to `run`, turning typos like `sak stauts` into live agent executions.
   - `agent/loop.py` sets `DEFAULT_MODEL = "claude-opus-4-8"`, so bare `sak run "..."` defaults to the most expensive model instead of resolving a cost-safe model from persona config, local Ollama, or available credentials.
2. **Inconsistent machine-readable output (`cli/_output.py` vs 49 legacy `--json` and 75 non-JSON commands):**
   - Phase 3/F6.1 established `personas/sakthai/cli/_output.py` (`@output_options`, `OutputContext`, `sak.cli/v1` envelope, `-q`, `--no-color`, `--legacy-json`, `SAK_JSON_LEGACY=1`) and `schemas/cli-envelope.schema.json`, but only 3 commands (`doctor`, `status`, `tools`) use it today.
   - 49 commands still emit ad-hoc raw JSON without the `sak.cli/v1` envelope, and core data commands (`learn`, `recall`, `memory *`, `sessions *`, `skills *`, `cycle *`) lack uniform `--json`, `-q`, and `--no-color`.
3. **Flat, duplicated UX without user config or shell completion:**
   - `sak --help` dumps 30+ top-level commands in one flat list, duplicates server entry points (`web serve`, `gateway serve`, `telegram serve`, `mcp serve`, `dashboard dev`), duplicates `platform skills` vs `skills`, and splits `setup` from `doctor`.
   - Users have no `~/.sakthai/config.toml` for persistent defaults or per-persona overrides, and no `sak completion bash|zsh|fish` generator.
4. **PR review noise from ADR-0001 persona mirrors:**
   - Every canonical edit in `personas/sakthai/` must be mirrored into five sibling directories (`sakking`, `saksee`, `saksit`, `sakjules`, `saktan`) via `make sync-personas`. GitHub PR diffs currently expand all ~900 mirrored files by default, and no CI check specifically rejects hand-edits to mirrored copies that were not made in canonical `personas/sakthai/`.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals

- Cut `sak --version` and `sak --help` startup time from ~4.3s warm to **< 0.5s** with deterministic `sys.modules` guards.
- Prevent typo-triggered LLM runs while preserving natural multi-word prompts (`sak "explain architecture"`, `sak --persona sakjules check ci status`).
- Make `sak run` cost-safe by default: never silently pick `claude-opus-4-8`; require explicit `--model` (or explicit config) for Opus.
- Make help/status output reflect the invoked binary name (`sak` vs `sakthai`) while preserving `~/.sakthai`, `SAKTHAI_*` env vars, and Python package name `sakthai`.
- Roll out the `sak.cli/v1` envelope, `-q`/`--quiet`, `--no-color`, and `SAK_JSON_LEGACY=1` across all data, integration, quality, ops, platform, passthrough, and server commands, backed by `docs/cli-output-contract.md`.
- Organize `--help` into clear sections, consolidate duplicate entry points (`serve`, `skills`, `doctor --fix`) with hidden one-release deprecated aliases, add `~/.sakthai/config.toml` + `sak config`, and add `sak completion bash|zsh|fish`.
- Collapse mirrored persona diffs on GitHub via `.gitattributes` (`linguist-generated=true`) and reject hand-edits to mirrored copies in CI without increasing the PR workflow fan-out budget (`PR_FANOUT_BUDGET = 33`).

### Non-Goals

- Deleting the five committed persona package copies (ADR-0001 Option C remains deferred until standalone persona repos retire).
- Renaming the Python package (`sakthai`), home directory (`~/.sakthai`), or `SAKTHAI_*` environment variables.
- Removing backward-compatible `sakthai` binary, `sak mcp`, `sak mcp serve`, or `SAK_JSON_LEGACY=1` escape hatches.
- Changing dashboard frontend behavior (`apps/sak_agent_dashboard/`).

### Anti-Goals (Failure Modes Even If Technically Working)

- **Silent cost escalation:** Any default path resolving to `claude-opus-4-8` without an explicit caller request.
- **Offline stall:** Probing Ollama with a long HTTP timeout (> 300ms) that hangs every `sak run` when Ollama is not running.
- **Silent JSON regression for existing scripts:** Migrating the 47 existing `--json` commands without preserving raw payload output under `SAK_JSON_LEGACY=1` and `--legacy-json`.
- **Broken monkeypatch / import surface:** Breaking `import sakthai.cli.<submodule>` or `tests/test_cli_modern.py` (`monkeypatch.setattr(cli_module, "chat_cmd", ...)`) when introducing `LazyGroup`.
- **CI fan-out bloat:** Adding a new PR-triggered workflow file that breaches `tests/test_ci_consolidation_guards.py` (`PR_FANOUT_BUDGET = 33`).
- **Coverage or parity regression:** Dropping below the 96% branch+line coverage floor (`--cov-fail-under=96`), introducing mypy/ruff/bandit findings, or leaving the five persona copies out of sync (`make sync-personas`).

---

## 3. Global Constraints

Every implementation plan in this roadmap MUST satisfy these project-wide invariants:

1. **Python & Toolchain:** Python 3.11+ (`requires-python = ">=3.11,<3.13"`), 4-space indent, 100-char line length, strict `mypy` (`uv run --locked mypy`), clean `ruff check` & `ruff format --check` across `personas/sakthai` and `tests`, zero `bandit` findings (`uv run --locked bandit -c pyproject.toml -r personas/sakthai`).
2. **Coverage Floor:** Core package branch+line coverage MUST remain **≥ 96.0000%** (`uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/`).
3. **6-Persona Parity (ADR-0001):** Canonical code lives at `personas/sakthai/`. After any Python change under `personas/sakthai/`, run `make sync-personas` and verify `tests/test_persona_package_parity.py` passes.
4. **Metrics Snapshot Sync:** Adding or removing any `tests/test_*.py` file changes `pytest_files` in `docs/metrics-snapshot.json`; run `make readme-metrics` and verify `uv run --locked python scripts/gen_readme_metrics.py --check`.
5. **CI Consolidation Guards:** `tests/test_ci_consolidation_guards.py` enforces `PR_FANOUT_BUDGET = 33` and required-check uniqueness (`.github/required-checks.json`). Never add an unfiltered `pull_request` workflow.
6. **Security Rules:** Zero secrets logged or echoed in JSON/text/config output; use `redact_secrets` where appropriate; never install packages at runtime; validate file paths against traversal.
7. **Manual PR Merge Policy:** Never auto-merge PRs (`gh pr merge` / `--auto`); keep each plan on its own branch and PR for manual review.

---

## 4. Architecture & Approaches Considered

### Track 1 — Safety, Branding & Startup Speed (`Phase 1` + `Phase 2`)

- **Approaches considered:**
  1. *Defer heavy third-party imports inside function bodies only* — helps a little, but still imports 24 CLI modules, Click definitions, and `sakthai.agent.tools` (~1.2s), and is brittle as new commands are added.
  2. *Subprocess shim in C/Rust* — violates pure-Python packaging and adds build complexity.
  3. **Chosen: `LazyGroup` (`click.Group` subclass) with static `LAZY_SUBCOMMANDS` registry (`name -> (module_path, attr_name, short_help, section)`) + smart implicit-run parser + dedicated `resolve_run_model()` helper.**
- **Key architectural calls:**
  - **Lazy registry:** `SakThaiGroup` extends `click.Group`, overrides `list_commands()`, `get_command()`, and `format_commands()` using stored `short_help` metadata so `--help` and `--version` never import subcommand modules. Module-level `chat_cmd: Any = None` preserves `monkeypatch.setattr(cli_module, "chat_cmd", ...)` while resolving lazily via `get_command(ctx, "chat")` when `None`.
  - **Implicit-run heuristic (`_should_implicit_run(args, known_commands)`):**
    - Disabled completely when `SAK_NO_IMPLICIT_RUN` is truthy (`"1"`, `"true"`, `"yes"`).
    - Never intercepts `--help`, `-h`, `--version`, `-V`, or any registered command (including hidden deprecated aliases).
    - Treats args as a prompt when: (a) a single arg contains whitespace (quoted sentence like `"explain architecture"`), (b) multiple positional/flag args are passed where the first token is a valid `run` option (e.g., `--persona sakjules check ci status`) OR there are ≥ 2 non-flag tokens (e.g., `explain the repo`), OR (c) the single arg ends with `?`.
    - Rejects a single bare word without whitespace or `?` (e.g., `sak stauts`, `sak memroy`, `sak foobar`) with Click usage error (exit code `2`) and `difflib.get_close_matches` suggestion: `No such command 'stauts'. Did you mean 'status'? (To run an agent prompt, pass 'sak run <prompt>' or quote a multi-word prompt.)`.
  - **Cost-safe model resolution (`resolve_run_model` in `personas/sakthai/agent/loop.py`):**
    - Precedence when caller leaves `--model` unspecified (`model=None` in CLI; `DEFAULT_MODEL` kept as legacy symbol or updated cleanly for programmatic callers):
      1. Explicit `--model` CLI flag (only path that permits `claude-opus-4-8` without config override).
      2. User config `~/.sakthai/config.toml` (wired in Track 3; optional hook parameter in Track 1 so Track 1 has no dependency on Track 3).
      3. Persona `personas/<persona>/config/config.yaml` (`model.provider` / `model.default`) when `--persona` is given.
      4. Reachable local Ollama (`127.0.0.1:11434` or `OLLAMA_HOST`, fast HTTP `GET /api/tags` probe with **200ms** timeout, injectable probe for hermetic unit tests) → `("ollama", "sakthai")` if `"sakthai"` model tag is present, else `("ollama", "qwen2.5-coder:7b")` if reachable.
      5. Available cloud credentials in cost-safe priority:
         - Google (`GEMINI_API_KEY` / `GOOGLE_API_KEY` / Gemini CLI OAuth): `gemini-4-hydrogen` if `GEMINI_FREE_ONLY` in `("1", "true", "yes")`, else `gemini-4-neon`.
         - Anthropic (`ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN` / Claude CLI): `claude-haiku-4-5` (never Opus implicitly).
         - Hugging Face (`HF_TOKEN`): `Nanthasit/sakthai-context-1.5b-merged` (`DEFAULT_HUGGINGFACE_MODEL`).
         - OpenAI (`OPENAI_API_KEY`): `gpt-4o-mini`.
         - Gateway (`SAKTHAI_GATEWAY_URL`): `gpt-4o-mini`.
      6. Fallback when no credentials exist (so `preflight`/`--dry-run` still reports cleanly): `("anthropic", "claude-haiku-4-5")`.
    - `DEFAULT_SAFE_ANTHROPIC_MODEL = "claude-haiku-4-5"` defined in `agent/loop.py`; `DEFAULT_MODEL` retained as `"claude-opus-4-8"` for backwards-compatible direct `run_agent()` library calls unless explicitly changed, while `sak run` uses `model: str | None = None` and resolves via `resolve_run_model()`.
  - **Program-name-aware branding:** Helper `cli_prog_name(ctx: click.Context | None = None) -> str` returning `"sakthai"` when invoked as `sakthai`, otherwise `"sak"`. Used in `--version`, `status`/`doctor`/`setup` hints, `cycle set` hints, and implicit-run hints. Never renames `~/.sakthai`, `SAKTHAI_*`, or `import sakthai`.

### Track 2 — Uniform JSON Output Contract (`Phase 3/F6.2`, `F6.3`, `F6.4`)

- **Approaches considered:**
  1. *Hand-roll `json.dumps` per command* — repeats envelope keys, diverges on error codes and `-q` compaction.
  2. **Chosen: Centralize on `@output_options` + `OutputContext` in `cli/_output.py`, add `@passthrough_options` (`-q`/`--quiet`, `--no-color`) for streaming/server/subprocess commands, and add a root `SakThaiGroup.main()` JSON error boundary for Click usage/abort errors when `--json` is in `args`.**
- **Key architectural calls:**
  - Every data/query/mutation command in F6.2 (`memory.py`: 17 commands, `sessions.py`: 4, `skills.py`: 5, `cycle.py`: 4 → 30 commands) and F6.3 (the 47 existing `--json` commands across `eval`, `team`, `client`, `extensions`, `gateway`, `lead`, `quota`, `repo`, `platform`, `train`, `write`, `mcp`, `hf`, `wiki`, `ci`) adopts `@output_options`.
  - Existing `--json` tests are updated to assert `sak.cli/v1` envelope structure by default AND verify `SAK_JSON_LEGACY=1` / `--legacy-json` preserves legacy bare payloads.
  - Note on `cli/lead.py`: `lead capture` already has `-q` (`--quiet`) — verify no Click option collision when applying `@output_options` (replace bespoke `-q` with `@output_options`).
  - Note on `cli/memory.py`: `memory family` and `memory stats` already have `--json`; migrating them under F6.2 aligns all 17 commands in `memory.py` in one pass.
  - Passthrough & server commands (`repo run`, `dashboard *`, `train sft`, `train openenv *`, `chat`, `web serve`, `gateway serve`, `telegram serve`, `mcp serve`) gain `-q`/`--quiet` and `--no-color` via `@passthrough_options` (which propagates `NO_COLOR=1` into child subprocesses via `_runner.py`).
  - Authoritative spec document `docs/cli-output-contract.md` documents the `sak.cli/v1` schema, exit codes (`0`, `1`, `2`, `3`, `130`), stream separation (`stdout` = payload, `stderr` = warnings/diagnostics), `NO_COLOR`/`FORCE_COLOR`, and `SAK_JSON_LEGACY=1`, with links synced into `README.md` and `GEMINI.md`.

### Track 3 — CLI UX, User Config & Shell Completion (`Phase 3/UX`)

- **Approaches considered:**
  1. *YAML user config (`~/.sakthai/config.yaml`)* — requires PyYAML on the startup hot path and drifts from `pyproject.toml`.
  2. **Chosen: Stdlib `tomllib` reader + minimal atomic writer for `~/.sakthai/config.toml` (zero third-party dependency; zero startup overhead), sectioned `LazyGroup.format_commands()`, `sak serve` group, `doctor --fix`, hidden deprecated aliases, and Click 8 native `shell_completion` backend.**
- **Key architectural calls:**
  - **Help sections:** Fixed ordered groups in `LazyGroup.format_commands()`:
    1. `Core Agent` (`chat`, `run`, `write`, `serve`)
    2. `Memory & Knowledge` (`learn`, `recall`, `memory`, `sessions`, `wiki`)
    3. `Persona & Skills` (`skills`, `cycle`, `extensions`, `team`, `lead`)
    4. `Evaluation & Training` (`eval`, `train`, `quota`, `hf`)
    5. `Operations & System` (`status`, `doctor`, `tools`, `config`, `completion`, `ci`, `repo`, `client`, `mcp`, `platform`, `dashboard`, `gateway`, `telegram`, `web`)
  - **Deduplicated commands + hidden one-release deprecated aliases:**
    - `sak serve {web,gateway,telegram,mcp,dashboard}` delegates to the exact underlying command implementations.
    - `sak doctor --fix` absorbs `setup`'s interactive/non-interactive repair checks; `sak setup` stays as a hidden deprecated alias (`hidden=True`, emits one-line deprecation warning to `stderr`).
    - `sak skills` absorbs `platform skills` (via `sak skills list --path <dir>` or merged discovery); `sak platform skills` stays as a hidden deprecated alias emitting a `stderr` deprecation notice.
    - `sak mcp` and `sak mcp serve` stay **permanent, non-deprecated** (used by MCP client configs).
  - **User config (`~/.sakthai/config.toml`):**
    - Schema: `[defaults]` (`model`, `provider`, `persona`, `no_color`, `quiet`, `max_tokens`, `max_iterations`, `fast`, `stateless`) and `[persona.<name>]` overrides for any of the 6 `PERSONA_NAMES`.
    - Strict precedence: `CLI flag > env var > ~/.sakthai/config.toml [persona.<name>] > ~/.sakthai/config.toml [defaults] > personas/<name>/config/config.yaml > built-in cost-safe defaults`.
    - Never stores secrets: `sak config set` rejects secret-like keys (`*api_key*`, `*token*`, `*secret*`, `*password*`) and secret-matching values (`config.SECRET_PATTERN`).
    - Subcommands (`@output_options`): `sak config path`, `sak config show [--persona <name>]`, `sak config get <key> [--persona <name>]`, `sak config set <key> <value> [--persona <name>]`, `sak config init`.
  - **Shell completion (`sak completion bash|zsh|fish`):**
    - Uses Click 8's built-in `click.shell_completion.get_completion_class(shell)` for both `sak` and `sakthai` (`--prog-name sak|sakthai`, default derived from `cli_prog_name`), emitting valid completion scripts to `stdout` and optional setup instructions via `--install-hint`.

### Track 4 — Mirror Noise Reduction (`Phase 4`)

- **Approaches considered:**
  1. *Delete mirrors now (ADR-0001 Option C)* — explicitly deferred in `PLAN.md` §12 Phase 4 until standalone persona repos retire.
  2. *Add a new GitHub Actions workflow `.github/workflows/mirror-guard.yml`* — breaches `tests/test_ci_consolidation_guards.py` (`PR_FANOUT_BUDGET = 33`).
  3. **Chosen: Keep ADR-0001 Option B; mark all mirrored package paths `linguist-generated=true` in `.gitattributes`, add `scripts/check_persona_mirror_edits.py` (git-diff guard rejecting hand-edits to mirrored copies without a corresponding canonical edit and full `sync_personas.py --check` match), and run it as a step inside `.github/workflows/ci.yml`.**
- **Key architectural calls:**
  - `.gitattributes` marks mirrored package code under `personas/{sakking,saksee,saksit,sakjules,saktan}/` as `linguist-generated=true` while explicitly keeping per-persona overlays (`SOUL.md`, `*.md`, `skills/**`, `config/**`, `evolution/**`, `reports/**`) as normal human-reviewed diffs (`-linguist-generated`).
  - `scripts/check_persona_mirror_edits.py --base <ref> --head <ref>`:
    1. Runs `sync_personas.py --check` (rejects any drift).
    2. Inspects `git diff --name-only <base>...<head>`: if any parity-surface `.py` file under `personas/<copy>/<rel>` changed without `personas/sakthai/<rel>` also changing in the same diff, exits `1` with actionable error (`Hand-edited mirror detected; edit personas/sakthai/<rel> and run make sync-personas`).
  - Wired into `.github/workflows/ci.yml` on `pull_request` (zero new workflow files → `PR_FANOUT_BUDGET = 33` unchanged).

---

## 5. Dependency Order & Implementation Plans

Execute the four plans in dependency order (each produces an independently mergeable, fully tested PR):

| Order | Track | Plan File | Depends On |
|-------|-------|-----------|------------|
| 1 | Phase 1 & 2: Safety, Branding & `LazyGroup` Startup Speed | `docs/superpowers/plans/2026-12-04-cli-safety-and-startup-speed.md` | None |
| 2 | Phase 3/F6.2–F6.4: Uniform JSON Output Contract Rollout | `docs/superpowers/plans/2026-12-04-cli-uniform-output-contract.md` | Plan 1 |
| 3 | Phase 3/UX: Sectioned Help, Namespace Cleanup, `config.toml` & Completion | `docs/superpowers/plans/2026-12-04-cli-ux-config-and-completion.md` | Plan 1, Plan 2 |
| 4 | Phase 4: Mirror Noise Reduction (`.gitattributes` + CI Guard) | `docs/superpowers/plans/2026-12-04-cli-mirror-noise-reduction.md` | Independent (can run first to collapse Plans 1–3 mirror diffs, or last) |
