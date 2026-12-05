# One-line Install and `sak setup` Wizard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One `curl … | bash` on a fresh machine installs `sak` on `PATH`, runs a provider → key → model wizard, and leaves chat working.

**Architecture:** A stdlib-only `sakthai/user_config.py` owns `~/.sakthai/config.toml` (provider/model) and `~/.sakthai/.env` (keys). The root `sak` group loads the `.env` on every run and opens the wizard on first bare `sak`. `run` and `chat` read the saved pair through one helper. `install.sh` clones, `uv tool install --editable`s and launches `sak setup`.

**Tech Stack:** Python 3.11+ (`tomllib`, `os.replace`), Click 8, pytest + `CliRunner`, bash.

**Spec:** `docs/superpowers/specs/2026-12-05-install-and-setup-wizard-design.md`

## Global Constraints

- Canonical package is `personas/sakthai/`; after Python edits run `make sync-personas`.
- No new dependency. `user_config.py` imports stdlib + `sakthai.config` only.
- `ruff check`, `ruff format --check`, strict `mypy personas/sakthai`, `bandit` clean; coverage ≥ 96 % (`--cov-fail-under=96`).
- New `tests/test_*.py` files ⇒ `make readme-metrics`.
- Secrets never go in `config.toml`; `.env` is written mode `0600`.
- Precedence: `flag > env var > config.toml [defaults] > persona config.yaml > built-in`.
- Real env vars always beat `.env` values (`os.environ.setdefault`).

## Review Focus

1. `.env` value containing `=`, surrounding quotes, `export ` prefix or CRLF endings → parsed to the bare value. (Task 1)
2. Re-running `sak setup` on a configured machine → saved provider/model are the defaults; a key is updated in place, never duplicated. (Tasks 1, 3)
3. Malformed `config.toml` → warning, treated as unset; `run`/`chat` still work. (Task 1)
4. Ctrl+C / EOF inside the wizard on first bare `sak` → nothing saved, chat not opened, non-zero exit. (Task 4)
5. `SAK_INSTALL_DIR` exists but is not a git clone → install stops with a clear message, nothing overwritten. (Task 5)

---

### Task 1: `user_config` storage

**Files:**
- Create: `personas/sakthai/user_config.py`
- Test: `tests/test_user_config.py`

**Interfaces:**
- Produces:
  - `config_path() -> Path` → `config.sakthai_home() / "config.toml"`
  - `env_path() -> Path` → `config.sakthai_home() / ".env"`
  - `parse_env(text: str) -> dict[str, str]`
  - `load_env_file(path: Path | None = None) -> list[str]` (names newly set)
  - `update_env_file(values: Mapping[str, str], path: Path | None = None) -> Path`
  - `read_defaults(path: Path | None = None) -> tuple[str | None, str | None]`
  - `write_defaults(provider: str, model: str, path: Path | None = None) -> Path`
  - `default_model_pair() -> tuple[str | None, str | None]`
  - `is_configured() -> bool`

- [ ] **Step 1: Write failing tests** — `test_parse_env_handles_comments_export_quotes_crlf` (`"# c\r\nexport A=1\r\nB=\"x=y\"\r\nC='q'\r\n\r\n"` → `{"A": "1", "B": "x=y", "C": "q"}`); `test_load_env_file_does_not_override_real_env`; `test_load_env_file_missing_is_noop` (returns `[]`); `test_update_env_file_preserves_lines_and_is_owner_only` (existing comment + `OTHER=1` kept, `HF_TOKEN` replaced not duplicated, `stat().st_mode & 0o777 == 0o600`); `test_write_then_read_defaults_round_trip` (model with `/` and `"`); `test_read_defaults_malformed_toml_is_unset` (returns `(None, None)` and logs a warning); `test_default_model_pair_env_beats_file`; `test_is_configured_follows_config_toml`; `test_paths_follow_sakthai_home`.
- [ ] **Step 2: Run** `uv run pytest tests/test_user_config.py` → FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement.** Atomic write: `tempfile.mkstemp(dir=parent)` → `os.fchmod(fd, 0o600)` → write → `os.replace`. TOML written as `[defaults]\nprovider = <json.dumps>\nmodel = <json.dumps>\n` (JSON strings are valid TOML basic strings). `read_defaults` catches `tomllib.TOMLDecodeError`/`OSError`, ignores non-string values.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(config): add ~/.sakthai config.toml and .env user config`

### Task 2: `run` and `chat` honour the saved pair

**Files:**
- Modify: `personas/sakthai/cli/agent.py` (the `resolve_run_model(...)` call)
- Modify: `personas/sakthai/cli/chat.py` (the `flags_given` block)
- Test: `tests/test_cli_user_defaults.py`

**Interfaces:**
- Consumes: `user_config.default_model_pair()`, `user_config.write_defaults()`.

- [ ] **Step 1: Write failing tests** — `test_run_dry_run_uses_saved_defaults` (saved `openai`/`gpt-test`, `OPENAI_API_KEY` set → dry-run output names `gpt-test`); `test_run_flag_beats_saved_defaults` (`--model claude-x` wins); `test_chat_uses_saved_defaults_over_persona` (patch the chat frontend to capture `provider, model`; saved `anthropic`/`claude-test` → captured); `test_chat_flags_beat_saved_defaults`; `test_chat_without_saved_defaults_keeps_persona_pair`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** `run`: `config_defaults=user_config.default_model_pair()`. `chat`: when no flag given, `saved = default_model_pair()`; use it if both halves set, else the persona pair.
- [ ] **Step 4: Run** new tests + `tests/test_cli_chat*.py tests/test_cli_agent*.py tests/test_agent_loop.py` → PASS.
- [ ] **Step 5: Commit** `feat(cli): run and chat use the saved provider/model`

### Task 3: `sak setup` wizard

**Files:**
- Create: `personas/sakthai/cli/onboard.py`
- Modify: `personas/sakthai/cli/__init__.py` (`_COMMANDS["setup"]` → `(".onboard", "setup", "Choose a provider, key and model, check them, and save them.")`)
- Modify: `personas/sakthai/cli/system.py` (delete old `setup` and imports it alone used)
- Modify: `tests/test_cli_system.py`, `tests/test_cli_modern.py` (drop old-setup tests / the setup part of the prog-name test), `pyproject.toml` (drop the nine old-setup `--deselect` lines)
- Test: `tests/test_cli_onboard.py`

**Interfaces:**
- Consumes: Task 1 API; `auth.get_credential_source(provider)`; `agent.loop.resolve_run_model`, `run_agent`, `BUILTIN_TOOLS`; `MemoryStore(":memory:")`.
- Produces:
  - `PROVIDERS: tuple[ProviderSpec, ...]` — order anthropic, openai, google, huggingface, ollama, gateway; `ProviderSpec(name, label, key_var: str | None, url_var: str | None = None)`; key vars `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `HF_TOKEN`, `None`, `SAKTHAI_GATEWAY_API_KEY` (gateway `url_var="SAKTHAI_GATEWAY_URL"`).
  - `check_model(provider: str, model: str) -> str | None` — `None` on success, else a redacted error string.
  - `setup` click command; module-level `_checker = check_model` so tests patch it.

- [ ] **Step 1: Write failing tests** (all with `_checker` patched) — `test_setup_anthropic_new_key_saves_both_files` (input `1\nsk-ant-xyz\n\n` → `.env` has `ANTHROPIC_API_KEY=sk-ant-xyz`, config has `anthropic` + default model, output contains `Ready`); `test_setup_reuses_found_key_without_writing_it`; `test_setup_ollama_needs_no_key` (no `.env` written); `test_setup_gateway_prompts_url_and_optional_key`; `test_setup_rerun_defaults_to_saved_values` (Enter, Enter → same pair, key not duplicated); `test_setup_failed_check_retry_then_success`; `test_setup_failed_check_save_anyway`; `test_setup_failed_check_abort_saves_nothing` (exit ≠ 0, no files); `test_check_model_reports_redacted_error` (patched `run_agent` raises with the key in the message → key absent from result); `test_check_model_success_returns_none`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the flow in the spec's "`sak setup`" section. Default provider: saved → first with `get_credential_source(name)` not `None` (skip ollama's always-present default) → `anthropic`. Default model: saved model if provider unchanged, else `resolve_run_model(model=None, provider=name)[1]`. `check_model`: `run_agent("Reply with the single word OK.", model=…, provider=…, tools=<recall only>, store=MemoryStore(":memory:"), max_iterations=2, max_tokens=64, stateless=True, fast=True)` inside `try/except Exception` → `redact_secrets(str(exc))`.
- [ ] **Step 4: Run** `tests/test_cli_onboard.py tests/test_cli_system.py tests/test_cli_modern.py tests/test_cli_lazy_commands.py` → PASS.
- [ ] **Step 5: Commit** `feat(cli): replace setup checklist with a provider/key/model wizard`

### Task 4: Load `.env` on every run, wizard on first bare `sak`

**Files:**
- Modify: `personas/sakthai/cli/__init__.py` (`main` callback)
- Modify: `tests/test_cli_modern.py::test_main_no_args_interactive_launches_chat` (pre-write config so it stays chat-only)
- Test: `tests/test_cli_first_run.py`

**Interfaces:**
- Consumes: `user_config.load_env_file()`, `user_config.is_configured()`, `setup` command.

- [ ] **Step 1: Write failing tests** — `test_env_file_loaded_before_subcommand` (`.env` has `HF_TOKEN=hf_x`; a subcommand sees it); `test_first_bare_sak_runs_setup_then_chat` (order captured `["setup", "chat"]`); `test_configured_bare_sak_goes_straight_to_chat`; `test_aborted_setup_does_not_open_chat` (setup raises `click.Abort` → chat not called, exit ≠ 0); `test_help_and_version_do_not_load_env`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** in `main`: `user_config.load_env_file()` first; in the bare-interactive branch, `ctx.invoke(main.commands["setup"])` when `not user_config.is_configured()`, then chat.
- [ ] **Step 4: Run** new tests + `tests/test_cli_modern.py tests/test_cli_lazy_commands.py tests/test_home_isolation.py` → PASS.
- [ ] **Step 5: Commit** `feat(cli): load ~/.sakthai/.env and run setup on first launch`

### Task 5: `install.sh`

**Files:**
- Create: `install.sh` (executable)
- Test: `tests/test_install_script.py`

- [ ] **Step 1: Write failing tests** — `test_install_script_syntax` (`bash -n`); `test_install_from_checkout_calls_uv_tool_install` (fake `uv` on `PATH` logs args; run `bash install.sh --skip-setup` → log has `tool install --force --editable <repo root>`); `test_install_refuses_non_git_install_dir` (script piped on stdin, `SAK_INSTALL_DIR` = plain dir → exit ≠ 0, message names the dir); `test_install_rejects_unknown_option`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** per the spec's `install.sh` section. Terminal check: `{ : </dev/tty; } 2>/dev/null`.
- [ ] **Step 4: Run** → PASS. Manual: `bash install.sh --skip-setup` in the container, then `sak --version` from `/`.
- [ ] **Step 5: Commit** `feat: add one-line install.sh`

### Task 6: Docs, sync, full verification

**Files:** `README.md` (install section), `CLAUDE.md` (env-var table: the two files), `PLAN.md`, persona copies, `docs/metrics-snapshot.json`.

- [ ] **Step 1:** Docs edits; `make sync-personas`; `make readme-metrics`.
- [ ] **Step 2:** `uv run ruff check personas/sakthai tests && uv run ruff format --check personas/sakthai tests && uv run mypy personas/sakthai && uv run bandit -c pyproject.toml -r personas/sakthai` → clean.
- [ ] **Step 3:** `uv run pytest tests/ -m "not integration" --cov=sakthai --cov-branch --cov-fail-under=96` → pass.
- [ ] **Step 4:** Manual wizard run (ollama, check fails → save anyway) and bare `sak` first-run in a scratch `HOME`.
- [ ] **Step 5: Commit** `docs: one-line install and sak setup`
