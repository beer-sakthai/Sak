# One-line install and `sak setup` wizard

Date: 2026-12-05 · Status: approved ("Yes process") · Owner: Beer

## Intent

Beer sets Sak up on new machines. Today that takes a clone, a pre-installed
`uv`, `scripts/bootstrap.sh`, hand-editing `.env`, and `sak` only works inside
the venv. The goal is the Hermes / OpenClaw experience: one command on a fresh
machine, a short guided setup, and **chat working right away**.

## Goals

- `curl -fsSL https://raw.githubusercontent.com/beer-sakthai/Sak/main/install.sh | bash`
  installs everything and drops into the setup wizard.
- `sak` and `sakthai` are on `PATH` from any directory afterwards.
- `sak setup` asks for provider → key → model, checks them with one real call,
  and saves them where every later `sak` run reads them.
- Bare `sak` on a machine that was never set up opens the wizard first, then
  chat.
- The provider and model chosen in the wizard are what `sak` (chat) and
  `sak "task"` (run) actually use.

## Non-goals (v1)

- Telegram, MCP, web token, background service (systemd/launchd) steps.
- A default-persona step.
- Native Windows installer (`bootstrap.ps1` stays as is).
- `sak config get/set`, `[persona.<name>]` overrides, shell completion: these
  stay with `docs/superpowers/plans/2026-12-04-cli-ux-config-and-completion.md`.

## Anti-goals

- Saving a key the CLI never reads (today's `setup --interactive` writes
  `./.env`, which nothing loads).
- Secrets in `config.toml`, or a secrets file readable by other users.
- Overriding a real exported env var or an explicit `--provider/--model` flag.
- Slowing `sak --help` / `--version`, or adding a dependency.

## What exists today (constraints)

- The package resolves personas, `SOUL.md` and skills from the checkout
  (`config.REPO_ROOT`), so the install must keep a full clone on disk and
  install it editable.
- Bare `sak` in a terminal invokes `chat`, which uses persona `sakthai`; with no
  flags, chat takes the persona's `config/config.yaml` pair (Hugging Face
  DeepSeek), ignoring any saved choice.
- `resolve_run_model()` already has an unused `config_defaults` slot ranked above
  persona defaults; its docstring names `~/.sakthai/config.toml`.
- The 2026-12-04 CLI UX plan (unstarted) designs `~/.sakthai/config.toml`
  (`[defaults]`, no secrets) with precedence
  `flag > env var > config.toml > persona config.yaml > built-in`. It also
  planned to turn `setup` into a hidden alias of `doctor --fix`.

## Approaches considered

1. **Curl installer + editable `uv tool install` + Python wizard** — chosen. One
   command on a bare machine; reuses the existing clone layout.
2. Smarter `bootstrap.sh` + wizard only — still needs `git clone`, a
   pre-installed `uv`, and `sak` stays venv-only.
3. `uv tool install git+https://…` without a clone — rejected: personas and
   skills live outside the installed package and would disappear.

## Design

### Storage (`personas/sakthai/user_config.py`, stdlib only)

- `~/.sakthai/config.toml` (under `config.sakthai_home()`):
  `[defaults] provider = "…"`, `model = "…"`. No secrets. Written whole by the
  wizard (nothing else writes it yet).
- `~/.sakthai/.env`: `KEY=value` lines for secrets and endpoint URLs, written
  atomically with mode `0600`, other lines preserved.
- `load_env_file()` runs in the root `sak` group callback (after `--help` /
  `--version` have exited). It uses `os.environ.setdefault`, so real env vars
  win. Loaded keys are redacted automatically (`config.redact_secrets` reads
  them from the environment).
- `default_model_pair()` returns `(provider, model)`: `SAKTHAI_PROVIDER` /
  `SAKTHAI_MODEL` env vars first, else `config.toml [defaults]`. A malformed
  `config.toml` logs a warning and counts as unset.
- `is_configured()` is true once `config.toml` exists.

### Precedence wiring

- `run`: pass `config_defaults=default_model_pair()` into `resolve_run_model()`.
- `chat`: when neither `--provider` nor `--model` is given, use
  `default_model_pair()` if both halves are set, else the persona pair as today.
- Result: `flag > env var > config.toml > persona config.yaml > built-in`,
  matching the 2026-12-04 plan.

### `sak setup` (new `personas/sakthai/cli/onboard.py`)

Replaces the old checklist `setup` (which wrote `./.env`). Flow:

```
Sak setup
  Saves provider/model to ~/.sakthai/config.toml and keys to ~/.sakthai/.env

  1) anthropic     Claude              (key found)
  2) openai        OpenAI
  3) google        Gemini
  4) huggingface   Hugging Face router
  5) ollama        local, no key
  6) gateway       OpenRouter, LiteLLM, … (URL + key)
Provider [1]:
  Found a key (ANTHROPIC_API_KEY). Use it? [Y/n]
Model [claude-haiku-4-5]:
  Checking anthropic / claude-haiku-4-5 … ✓
  ✓ Saved ~/.sakthai/config.toml
  ✓ Saved ~/.sakthai/.env (owner-only)
Ready. Start chatting: sak
```

- Default provider: the saved one, else the first with a detected credential,
  else `anthropic`.
- Keys per provider: anthropic `ANTHROPIC_API_KEY` (Claude CLI login counts as
  found); openai `OPENAI_API_KEY`; google `GEMINI_API_KEY` (Gemini CLI login
  counts); huggingface `HF_TOKEN`; ollama none; gateway `SAKTHAI_GATEWAY_URL`
  (visible) + optional `SAKTHAI_GATEWAY_API_KEY` (hidden). Keys use hidden
  input. A found key is offered for reuse and not rewritten.
- Default model: the saved one when the provider is unchanged, else
  `resolve_run_model(model=None, provider=…)` (cost-safe; probes Ollama).
- Check: one `run_agent` call ("Reply with OK") with an in-memory store, only
  the `recall` tool, `stateless`/`fast`. On failure: show the (redacted) error,
  "Try again?" (back to provider), else "Save anyway?", else abort with nothing
  saved.
- Entered values go into `os.environ` straight away so the check and the chat
  that follows use them.

### First run

Root group callback: load `.env`; if no subcommand and interactive and
`not is_configured()`, invoke `setup`, then `chat`. Ctrl+C in the wizard exits
without opening chat.

### `install.sh` (repo root, bash)

1. Require `git`; install `uv` with its official installer if missing.
2. Source: the checkout the script runs from, else `${SAK_INSTALL_DIR:-~/Sak}`
   (`git pull --ff-only` if it is a clone, error if it is something else), else
   clone `${SAK_BRANCH:-main}`.
3. `uv tool install --force --editable <checkout>` (uv fetches a matching
   Python); run `uv tool update-shell` and print a PATH hint when the tool bin
   dir is not on `PATH`.
4. Unless `--skip-setup`: run `sak setup </dev/tty` when a terminal exists,
   else print `run: sak setup`. A failed/aborted setup does not fail the
   install.

### Other changes

- Remove the old `setup` body from `cli/system.py`, its tests, and its mutmut
  `--deselect` lines; update `_COMMANDS["setup"]` help.
- README: one-line install. CLAUDE.md: document the two files.
- `make sync-personas`, `make readme-metrics`.

## Testing

- `user_config`: env parsing (comments, `export`, quotes), setdefault, atomic
  0600 write preserving lines, TOML round-trip and malformed file, precedence.
- Wizard via `CliRunner` with an injected checker: each provider path, reuse of
  a found key, failure → retry / save anyway / abort, re-run keeps saved values.
- First run: bare interactive `sak` runs setup then chat; configured → chat only.
- Precedence: chat and run honour saved defaults; flags and env vars beat them.
- `install.sh`: `bash -n`, and a hermetic run with fake `uv`/`git` on `PATH`.
- Manual: real `install.sh --skip-setup` in the container, then `sak setup`.

## Left to the builder

Exact wording, colours, and helper names.
