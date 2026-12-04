# `sak` CLI UX: Sectioned Help, Namespace Cleanup, `config.toml` & Shell Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Organize `sak --help` into clear functional sections, consolidate duplicated entry points (`sak serve`, `sak doctor --fix`, `sak skills`) with hidden one-release deprecated aliases, add `~/.sakthai/config.toml` (with `[persona.<name>]` overrides + `sak config`), and add `sak completion bash|zsh|fish`.

**Architecture:** Extend `LazyCommandSpec` in `personas/sakthai/cli/__init__.py` with `section` and `hidden` fields so `LazyGroup.format_commands()` renders grouped help sections without importing subcommand modules. Introduce a thin `personas/sakthai/cli/serve.py` delegating to existing server commands (`web`, `gateway`, `telegram`, `mcp`, `dashboard`), fold `setup` into `doctor --fix` and `platform skills` into `skills list --path`, keeping hidden deprecated aliases that warn on `stderr` while keeping `sak mcp` / `sak mcp serve` permanent. Add a stdlib `tomllib`-backed `personas/sakthai/user_config.py` (with secret-key/value rejection) wired into `resolve_run_model()` and `sak config`, plus a Click 8 native `personas/sakthai/cli/completion.py`.

**Tech Stack:** Python 3.11+ (`tomllib`, `tempfile` atomic write), Click 8 (`click.shell_completion`), `pytest`, `mypy`, `ruff`, `bandit`.

**Spec:** `docs/superpowers/specs/2026-12-04-cli-hardening-roadmap-design.md`

## Global Constraints

- Python 3.11+ (`requires-python = ">=3.11,<3.13"`), 4-space indentation, 100-char line length, strict `mypy` (`uv run --locked mypy`), clean `ruff check` & `ruff format --check` across `personas/sakthai` and `tests`, zero `bandit` findings (`uv run --locked bandit -c pyproject.toml -r personas/sakthai`).
- Core package branch+line coverage MUST remain ≥ 96.0000% (`uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/`).
- Canonical package lives at `personas/sakthai/`; after all Python edits run `make sync-personas` and verify `tests/test_persona_package_parity.py`.
- Adding new `tests/test_*.py` files requires running `make readme-metrics` and verifying `uv run --locked python scripts/gen_readme_metrics.py --check`.
- `sak --version` and `sak --help` MUST stay < 0.5s with zero heavy module leaks (`tests/test_cli_startup_speed.py`).
- New commands (`sak config *`, `sak doctor --fix`) MUST follow `sak.cli/v1` via `@output_options`.
- Bare `sak mcp` and `sak mcp serve` stay permanent (never deprecated or hidden).
- Never store or echo secrets in `~/.sakthai/config.toml`; never auto-merge PRs.

## Review Focus

1. **Malformed or unreadable `~/.sakthai/config.toml` (syntax error or invalid TOML types):** `load_user_config()` must raise a clear `UserConfigError` for `sak config` commands and degrade safely (warning on `stderr`, falling back to defaults) on `sak run` / `sak status` rather than crashing with a raw `TOMLDecodeError` traceback. (Pinned in Task 3)
2. **Attempting to persist secrets via `sak config set anthropic_api_key sk-...` or embedding a secret pattern in any value:** Must be rejected with non-zero exit and zero writes to disk, matching `config.SECRET_PATTERN`. (Pinned in Task 3)
3. **Deprecated hidden alias under `--json` (e.g., `sak platform skills --json`):** Deprecation warning MUST go to `stderr` (and into envelope `warnings`), never corrupting `stdout` JSON parsing. (Pinned in Task 2)
4. **Precedence conflict between CLI flag, env var, `~/.sakthai/config.toml` `[persona.<name>]`, `[defaults]`, and `personas/<name>/config/config.yaml`:** Must strictly enforce `CLI flag > env var > config.toml [persona.<name>] > config.toml [defaults] > persona config.yaml > built-in defaults`. (Pinned in Task 3)
5. **Shell completion script emitted for `sak` vs `sakthai`:** `sak completion bash|zsh|fish` must output valid shell completion code referencing the active binary name (or `--prog-name`) on `stdout` without banner noise so `eval "$(sak completion bash)"` succeeds cleanly. (Pinned in Task 4)

---

## File Structure

- **Modify:** `personas/sakthai/cli/__init__.py` — Add `section: str` and `hidden: bool = False` to `LazyCommandSpec`; render ordered help sections in `SakThaiGroup.format_commands()`; register `serve`, `config`, `completion` lazily and mark `setup` hidden.
- **Create:** `personas/sakthai/cli/serve.py` — Unified `sak serve {web,gateway,telegram,mcp,dashboard}` group delegating to existing server commands.
- **Modify:** `personas/sakthai/cli/system.py` — Add `--fix` (and `--interactive/--no-interactive`) to `doctor`, delegating `setup` as a hidden deprecated alias emitting a one-line `stderr` warning.
- **Modify:** `personas/sakthai/cli/skills.py` & `personas/sakthai/cli/platform.py` — Support `--path` in `skills list` to cover local directory scanning; mark `platform skills` `hidden=True` with a `stderr` deprecation warning forwarding to `skills list --path`.
- **Create:** `personas/sakthai/user_config.py` — Pure stdlib `tomllib` reader, typed `UserConfig`, precedence resolver `effective_user_config(persona=...)`, secret-guard validator, and atomic writer for `~/.sakthai/config.toml`.
- **Create:** `personas/sakthai/cli/config_cmd.py` — `sak config {path,show,get,set,init}` decorated with `@output_options`.
- **Modify:** `personas/sakthai/cli/agent.py` — Pass `config_defaults` from `user_config.effective_user_config(persona=persona)` into `resolve_run_model()`.
- **Create:** `personas/sakthai/cli/completion.py` — `sak completion {bash,zsh,fish}` using Click 8 `click.shell_completion`.
- **Create:** `tests/test_cli_ux_help_and_aliases.py`, `tests/test_cli_user_config.py`, `tests/test_cli_completion.py`.
- **Sync:** `personas/{sakking,saksee,saksit,sakjules,saktan}/`, `docs/metrics-snapshot.json`, `PLAN.md`.

---

### Task 1: Sectioned `--help` Formatter in `LazyGroup`

**Files:**
- Modify: `personas/sakthai/cli/__init__.py`
- Test: `tests/test_cli_ux_help_and_aliases.py`

**Interfaces:**
- Consumes: `LazyCommandSpec`, `LAZY_SUBCOMMANDS`, `SakThaiGroup.format_commands()` from Plan 1.
- Produces:
  - `HELP_SECTIONS: tuple[str, ...] = ("Core Agent", "Memory & Knowledge", "Persona & Skills", "Evaluation & Training", "Operations & System")`
  - `LazyCommandSpec(module: str, attr: str, short_help: str, section: str, hidden: bool = False)`
  - Sectioned `SakThaiGroup.format_commands(ctx, formatter)` omitting `hidden=True` commands from `--help` while keeping them resolvable via `get_command()`.

- [ ] **Step 1: Write the failing test in `tests/test_cli_ux_help_and_aliases.py`**

```python
from __future__ import annotations

from click.testing import CliRunner

from sakthai.cli import HELP_SECTIONS, main


def test_help_renders_all_sections_in_order_without_hidden_aliases() -> None:
    res = CliRunner().invoke(main, ["--help"], prog_name="sak")
    assert res.exit_code == 0
    positions = [res.output.index(f"{section}:") for section in HELP_SECTIONS]
    assert positions == sorted(positions), "Help sections out of order"
    assert "mcp" in res.output
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_ux_help_and_aliases.py -v`
Expected: FAIL (`ImportError: cannot import name 'HELP_SECTIONS'`).

- [ ] **Step 3: Extend `LazyCommandSpec` and update `SakThaiGroup.format_commands()` in `personas/sakthai/cli/__init__.py`**

Assign every entry in `LAZY_SUBCOMMANDS` to one of the five `HELP_SECTIONS` defined in the spec. In `format_commands()`, group visible commands (`not spec.hidden`) by `HELP_SECTIONS` order and render each non-empty group with `with formatter.section(section): formatter.write_dl(rows)` without importing any subcommand module. Keep `test_cli_modern.py` compatible (if a test checks `"Commands:"`, update that single assertion to check `"Core Agent:"` or preserve an accessible structure).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_ux_help_and_aliases.py tests/test_cli_startup_speed.py tests/test_cli_modern.py -v`
Expected: PASS (and `test_cli_startup_speed.py` still proves `< 0.5s` and zero heavy imports on `--help`).

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/__init__.py tests/test_cli_ux_help_and_aliases.py tests/test_cli_modern.py
git commit -m "feat(cli): group top-level --help commands into functional sections"
```

---

### Task 2: Namespace Cleanup (`sak serve`, `doctor --fix`, `skills`) & Hidden Deprecated Aliases

**Files:**
- Create: `personas/sakthai/cli/serve.py`
- Modify: `personas/sakthai/cli/__init__.py`
- Modify: `personas/sakthai/cli/system.py:75-282`
- Modify: `personas/sakthai/cli/skills.py:47-75`
- Modify: `personas/sakthai/cli/platform.py:120-149`
- Test: `tests/test_cli_ux_help_and_aliases.py`

**Interfaces:**
- Consumes: `web_serve` (`cli/system.py`), `serve_cmd` (`cli/gateway.py`), `telegram_serve` (`cli/telegram.py`), `mcp_serve` (`cli/agent.py`), `dashboard_dev` (`cli/dashboard.py`), `output_options`, `cli_prog_name`.
- Produces:
  - `serve_cmd` Click group in `personas/sakthai/cli/serve.py` with subcommands `web`, `gateway`, `telegram`, `mcp`, `dashboard`
  - `doctor --fix` (with `--interactive/--no-interactive`) in `personas/sakthai/cli/system.py`
  - `skills list --path <dir>` in `personas/sakthai/cli/skills.py`
  - Hidden deprecated aliases: `sak setup` (`hidden=True`, warns `stderr`: `"Deprecated: use 'sak doctor --fix' instead."`), `sak platform skills` (`hidden=True`, warns `stderr` + envelope `warnings`: `"Deprecated: use 'sak skills list --path ...' instead."`)
  - Permanent non-deprecated `sak mcp` and `sak mcp serve`

- [ ] **Step 1: Add failing tests in `tests/test_cli_ux_help_and_aliases.py`**

```python
import json
from pathlib import Path
import pytest


def test_serve_group_lists_all_five_targets() -> None:
    res = CliRunner().invoke(main, ["serve", "--help"])
    assert res.exit_code == 0
    for target in ("web", "gateway", "telegram", "mcp", "dashboard"):
        assert target in res.output


def test_setup_is_hidden_alias_for_doctor_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    help_res = CliRunner().invoke(main, ["--help"])
    assert "\n  setup " not in help_res.output

    alias_res = CliRunner().invoke(main, ["setup"], prog_name="sak")
    assert alias_res.exit_code == 0
    assert "doctor --fix" in alias_res.stderr

    fix_res = CliRunner().invoke(main, ["doctor", "--fix", "--no-interactive"])
    assert fix_res.exit_code in (0, 3)


def test_platform_skills_hidden_alias_keeps_json_stdout_clean(tmp_path: Path) -> None:
    res = CliRunner().invoke(
        main, ["platform", "skills", str(tmp_path), "--json"], prog_name="sak"
    )
    assert res.exit_code == 0
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert any("Deprecated" in w for w in payload["warnings"])
    assert "Deprecated" in res.stderr


def test_mcp_and_mcp_serve_remain_visible_and_not_deprecated() -> None:
    res = CliRunner().invoke(main, ["mcp", "--help"])
    assert res.exit_code == 0
    assert "serve" in res.stdout
    assert "Deprecated" not in res.stderr
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_ux_help_and_aliases.py -v`
Expected: FAIL (`No such command 'serve'`, `setup` still visible in `--help`, `doctor --fix` missing).

- [ ] **Step 3: Implement `cli/serve.py`, `doctor --fix`, `skills list --path`, and hidden deprecated aliases**

Create `personas/sakthai/cli/serve.py` exposing `serve_cmd` (`name="serve"`) whose five subcommands lazily import and delegate via `ctx.invoke(...)` to `web_serve`, `gateway.serve_cmd`, `telegram_serve`, `mcp_serve`, and `dashboard_dev` (preserving each target's exact CLI options).
In `cli/system.py`, extract shared `_run_setup_checks(interactive: bool, prog: str)` invoked by `doctor --fix` (with `--interactive/--no-interactive`) and by the hidden deprecated `setup` command (which writes `Deprecated: use '{prog} doctor --fix' instead.` to `stderr`).
In `cli/skills.py`, add optional `--path` (`click.Path(exists=True, file_okay=False, path_type=Path)`) to `skills list` so callers can scan any directory. In `cli/platform.py`, mark `platform skills` `hidden=True`, call `out.warn(f"Deprecated: use '{prog} skills list --path ...' instead.")` (plus stderr notice when not quiet), and preserve JSON payload compatibility.
Register `serve` in `LAZY_SUBCOMMANDS` under `"Core Agent"` and mark `setup` `hidden=True` in `LAZY_SUBCOMMANDS`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_ux_help_and_aliases.py tests/test_cli_system.py tests/test_agent_platform_cli.py tests/test_skills.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/serve.py personas/sakthai/cli/__init__.py personas/sakthai/cli/system.py personas/sakthai/cli/skills.py personas/sakthai/cli/platform.py tests/test_cli_ux_help_and_aliases.py
git commit -m "feat(cli): add sak serve, doctor --fix, and hidden deprecated aliases"
```

---

### Task 3: User Config (`~/.sakthai/config.toml`) & `sak config` Command Group

**Files:**
- Create: `personas/sakthai/user_config.py`
- Create: `personas/sakthai/cli/config_cmd.py`
- Modify: `personas/sakthai/cli/__init__.py`
- Modify: `personas/sakthai/cli/agent.py`
- Test: `tests/test_cli_user_config.py`

**Interfaces:**
- Consumes: `config.sakthai_home`, `config.PERSONA_NAMES`, `config._SECRET_RE`, `output_options`, `resolve_run_model(..., config_defaults=...)`.
- Produces:
  - `ALLOWED_CONFIG_KEYS: frozenset[str]` (`model`, `provider`, `persona`, `no_color`, `quiet`, `max_tokens`, `max_iterations`, `fast`, `stateless`)
  - `UserConfigError(ValueError)`
  - `user_config_path() -> Path` (`sakthai_home() / "config.toml"`)
  - `load_user_config(path: Path | None = None) -> dict[str, Any]`
  - `effective_user_config(persona: str | None = None, path: Path | None = None) -> dict[str, Any]` (merges `[defaults]` + `[persona.<persona>]`)
  - `set_user_config_value(key: str, raw_value: str, *, persona: str | None = None, path: Path | None = None) -> dict[str, Any]` (rejects unknown keys, secret-like keys, and values matching `config._SECRET_RE`; writes atomically via temp file + `os.replace`)
  - `config_cmd` Click group in `personas/sakthai/cli/config_cmd.py` (`path`, `show`, `get`, `set`, `init`)

- [ ] **Step 1: Write the failing tests in `tests/test_cli_user_config.py`**

```python
from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from sakthai.agent.loop import resolve_run_model
from sakthai.cli import main
from sakthai.user_config import UserConfigError, effective_user_config, load_user_config


def test_config_set_get_show_with_persona_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()
    assert runner.invoke(main, ["config", "set", "model", "gemini-4-hydrogen", "--json"]).exit_code == 0
    assert (
        runner.invoke(
            main, ["config", "set", "model", "qwen2.5-coder:7b", "--persona", "saktan", "--json"]
        ).exit_code
        == 0
    )

    eff_default = effective_user_config()
    eff_saktan = effective_user_config(persona="saktan")
    assert eff_default["model"] == "gemini-4-hydrogen"
    assert eff_saktan["model"] == "qwen2.5-coder:7b"

    show_res = runner.invoke(main, ["config", "show", "--persona", "saktan", "--json"])
    assert show_res.exit_code == 0
    assert json.loads(show_res.output)["data"]["effective"]["model"] == "qwen2.5-coder:7b"


def test_config_set_rejects_secret_keys_and_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()
    r1 = runner.invoke(main, ["config", "set", "anthropic_api_key", "anything", "--json"])
    r2 = runner.invoke(
        main, ["config", "set", "model", "sk-ant-secretvalue123456789012345", "--json"]
    )
    assert r1.exit_code == 1 and r2.exit_code == 1
    assert not (tmp_path / "config.toml").exists()


def test_malformed_config_toml_raises_clean_error_on_config_show(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[defaults\nbad = ???\n", encoding="utf-8")
    with pytest.raises(UserConfigError):
        load_user_config()
    res = CliRunner().invoke(main, ["config", "show", "--json"])
    assert res.exit_code == 1
    payload = json.loads(res.output)
    assert payload["ok"] is False and payload["error"]["code"] == "INVALID_CONFIG"


def test_precedence_flag_beats_config_toml_beats_persona_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        '[defaults]\nmodel = "gemini-4-hydrogen"\nprovider = "google"\n', encoding="utf-8"
    )
    cfg = effective_user_config(persona="sakking")
    assert resolve_run_model(
        model=None,
        provider=None,
        persona="sakking",
        config_defaults=(cfg.get("provider"), cfg.get("model")),
        ollama_probe=lambda: None,
    ) == ("google", "gemini-4-hydrogen")
    assert resolve_run_model(
        model="claude-opus-4-8",
        provider=None,
        persona="sakking",
        config_defaults=(cfg.get("provider"), cfg.get("model")),
        ollama_probe=lambda: None,
    ) == (None, "claude-opus-4-8")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_user_config.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'sakthai.user_config'`).

- [ ] **Step 3: Implement `personas/sakthai/user_config.py`, `personas/sakthai/cli/config_cmd.py`, and wire into `cli/agent.py` & `cli/__init__.py`**

Use stdlib `tomllib.loads()` for reading and a minimal deterministic TOML serializer (booleans, ints, quoted strings under `[defaults]` and `[persona.<name>]` sections) written atomically with `0o600` permissions. Reject unknown keys, unknown persona names, secret-like key substrings (`api_key`, `token`, `secret`, `password`), and any value matching `config._SECRET_RE` or `config._PRIVATE_KEY_RE`. In `cli/agent.py::run`, load `effective_user_config(persona=persona)` catching `UserConfigError` with a `stderr` warning so malformed user config never crashes `sak run`, and pass `(cfg.get("provider"), cfg.get("model"))` as `config_defaults` into `resolve_run_model()`. Register `config` in `LAZY_SUBCOMMANDS` under `"Operations & System"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_user_config.py tests/test_cli_model_resolution.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/user_config.py personas/sakthai/cli/config_cmd.py personas/sakthai/cli/__init__.py personas/sakthai/cli/agent.py tests/test_cli_user_config.py
git commit -m "feat(cli): add ~/.sakthai/config.toml support and sak config commands"
```

---

### Task 4: Shell Completion (`sak completion bash|zsh|fish`)

**Files:**
- Create: `personas/sakthai/cli/completion.py`
- Modify: `personas/sakthai/cli/__init__.py`
- Test: `tests/test_cli_completion.py`

**Interfaces:**
- Consumes: `click.shell_completion.get_completion_class`, `cli_prog_name()`, `main`.
- Produces: `completion_cmd` (`sak completion <bash|zsh|fish> [--prog-name sak|sakthai] [--install-hint]`) emitting raw shell script to `stdout` (and optional setup instructions to `stderr` when `--install-hint` is passed).

- [ ] **Step 1: Write the failing tests in `tests/test_cli_completion.py`**

```python
from __future__ import annotations

import pytest
from click.testing import CliRunner

from sakthai.cli import main


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
@pytest.mark.parametrize("prog", ["sak", "sakthai"])
def test_completion_emits_valid_script_for_shell_and_prog(shell: str, prog: str) -> None:
    res = CliRunner().invoke(main, ["completion", shell], prog_name=prog)
    assert res.exit_code == 0, res.output
    assert f"_{prog.upper()}_COMPLETE" in res.stdout
    assert prog in res.stdout
    assert res.stderr == ""


def test_completion_install_hint_prints_to_stderr() -> None:
    res = CliRunner().invoke(
        main, ["completion", "zsh", "--install-hint"], prog_name="sak"
    )
    assert res.exit_code == 0
    assert "_SAK_COMPLETE" in res.stdout
    assert "sak completion zsh" in res.stderr
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_completion.py -v`
Expected: FAIL (`No such command 'completion'`).

- [ ] **Step 3: Implement `personas/sakthai/cli/completion.py` and register in `LAZY_SUBCOMMANDS`**

Implement `completion_cmd(shell: str, prog_name: str | None, install_hint: bool)` using `click.shell_completion.get_completion_class(shell)` with `cli=ctx.find_root().command`, `prog_name=prog_name or cli_prog_name(ctx)`, `complete_var=f"_{effective_prog.upper()}_COMPLETE"`. Print `comp.source()` verbatim to `stdout`. When `install_hint` is True, emit a concise one-line shell rc instruction to `stderr`. Register `completion` under `"Operations & System"` in `LAZY_SUBCOMMANDS`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_completion.py tests/test_cli_startup_speed.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/completion.py personas/sakthai/cli/__init__.py tests/test_cli_completion.py
git commit -m "feat(cli): add sak completion generator for bash, zsh, and fish"
```

---

### Task 5: 6-Persona Parity Sync & Full Verification Gate

**Files:**
- Sync: `personas/{sakking,saksee,saksit,sakjules,saktan}/`
- Update: `docs/metrics-snapshot.json`
- Modify: `PLAN.md` (mark Phase 3/UX `[x] YYYY-MM-DD`)

**Interfaces:**
- Consumes: `scripts/sync_personas.py`, `scripts/gen_readme_metrics.py`.
- Produces: Synchronized 6-persona mirrors and updated `docs/metrics-snapshot.json`.

- [ ] **Step 1: Sync persona mirrors and refresh metrics snapshot**

Run: `make sync-personas && make readme-metrics`
Expected: Exit `0`.

- [ ] **Step 2: Run full CI quality, parity, startup-speed, and coverage gate**

Run:
```bash
uv run --locked python scripts/gen_readme_metrics.py --check
uv run --locked ruff check personas/sakthai tests
uv run --locked ruff format --check personas/sakthai tests
uv run --locked mypy
uv run --locked bandit -c pyproject.toml -r personas/sakthai
uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/
```
Expected: All commands exit `0`, coverage ≥ 96.0000%, `test_cli_startup_speed.py`, `test_cli_output_exhaustiveness.py`, and `test_persona_package_parity.py` pass.

- [ ] **Step 3: Mark Phase 3/UX complete in `PLAN.md` and commit**

```bash
git add personas/ docs/metrics-snapshot.json PLAN.md
git commit -m "chore(cli): sync 6-persona mirrors and metrics for CLI UX, config, and completion"
```
