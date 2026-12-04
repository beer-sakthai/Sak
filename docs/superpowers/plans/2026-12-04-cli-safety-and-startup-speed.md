# `sak` CLI Safety, Branding & Startup Speed Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Drop `sak --version`/`--help` startup latency from 4.30s warm to < 0.5s via `LazyGroup`, block typo-triggered implicit `run` calls with typo suggestions, switch `sak run` to cost-safe model resolution (Opus explicit-only), and make CLI help/status branding reflect the invoked binary (`sak` vs `sakthai`).

**Architecture:** Replace the 24 eager top-level imports in `personas/sakthai/cli/__init__.py` with a `LazyGroup` subclass of `click.Group` backed by a static `LAZY_SUBCOMMANDS` registry (`name -> LazyCommandSpec(module, attr, short_help)`), preserving `cli_module.chat_cmd` monkeypatching. Add a pure `_should_implicit_run()` classifier + `difflib.get_close_matches()` suggestion path inside `SakThaiGroup.parse_args()`, extract `resolve_run_model()` in `personas/sakthai/agent/loop.py` with a 200ms local Ollama probe, and centralize binary-name resolution in `cli_prog_name()`.

**Tech Stack:** Python 3.11+, Click 8, `importlib`, `difflib`, `httpx` (lazy inside Ollama probe), `pytest`, `mypy`, `ruff`, `bandit`.

**Spec:** `docs/superpowers/specs/2026-12-04-cli-hardening-roadmap-design.md`

## Global Constraints

- Python 3.11+ (`requires-python = ">=3.11,<3.13"`), 4-space indentation, 100-char line length, strict `mypy` (`uv run --locked mypy`), clean `ruff check` & `ruff format --check` across `personas/sakthai` and `tests`, zero `bandit` findings (`uv run --locked bandit -c pyproject.toml -r personas/sakthai`).
- Core package branch+line coverage MUST remain ≥ 96.0000% (`uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/`).
- Canonical package lives at `personas/sakthai/`; after all Python edits run `make sync-personas` and verify `tests/test_persona_package_parity.py`.
- Adding new `tests/test_*.py` files requires running `make readme-metrics` and verifying `uv run --locked python scripts/gen_readme_metrics.py --check`.
- Preserve `~/.sakthai`, `SAKTHAI_*` env vars, `import sakthai`, and `sakthai` binary alias unchanged.
- Never auto-merge PRs (`gh pr merge` / `--auto`).

## Review Focus

1. **Single unknown flag without prompt (`sak --unknown-flag` or `sak -z`):** Must fail with Click exit code `2` ("No such option"), never treat a lone unknown flag as a task prompt or invoke `run_agent`. (Pinned in Task 2)
2. **Offline / hung Ollama port (`127.0.0.1:11434` refuses connection or times out):** Must time out within 200ms and fall through cleanly to available cloud credentials without raising or stalling `sak run`. (Pinned in Task 3)
3. **Existing `monkeypatch.setattr(cli_module, "chat_cmd", ...)` and `from sakthai.cli import main` callers:** `LazyGroup` must never import `sakthai.cli.chat` on module load yet still honor a monkeypatched `sakthai.cli.chat_cmd` during interactive no-args launch. (Pinned in Task 1)
4. **`--persona` combined with explicit `--model claude-opus-4-8`:** Explicit `--model` flag must beat persona `config.yaml`, Ollama, and cost-safe defaults so Opus remains reachable when explicitly requested. (Pinned in Task 3)
5. **`SAK_NO_IMPLICIT_RUN=1` with multi-word prompt (`sak explain the repo`):** Must reject with Click usage error (exit code `2`) instead of dispatching to `run`, while explicit `sak run explain the repo` still works. (Pinned in Task 2)

---

## File Structure

- **Modify:** `personas/sakthai/cli/__init__.py` — Replace eager subcommand imports with `LazyCommandSpec`, `LAZY_SUBCOMMANDS`, `LazyGroup`/`SakThaiGroup`, `cli_prog_name()`, `_should_implicit_run()`, and lazy `chat_cmd` hook.
- **Modify:** `personas/sakthai/agent/loop.py` — Add `DEFAULT_SAFE_ANTHROPIC_MODEL = "claude-haiku-4-5"`, `_probe_ollama_models()`, and `resolve_run_model()`.
- **Modify:** `personas/sakthai/cli/agent.py` — Change `run` `--model` default to `None` (`show_default="auto (cost-safe)"`), wire `resolve_run_model()`, and use `cli_prog_name()` in hints.
- **Modify:** `personas/sakthai/cli/system.py` — Replace hard-coded `sakthai` command hints in `doctor`, `setup`, `status` with `cli_prog_name()` while preserving `~/.sakthai` and `SAKTHAI_*`.
- **Modify:** `personas/sakthai/cli/cycle.py` — Replace hard-coded `sakthai cycle next` hints with `cli_prog_name()`.
- **Create:** `tests/test_cli_startup_speed.py` — Deterministic subprocess `sys.modules` guard and startup latency test (< 0.5s).
- **Create:** `tests/test_cli_implicit_run.py` — Tests for prompt-like vs typo fallthrough, `difflib` suggestions, unknown flags, and `SAK_NO_IMPLICIT_RUN`.
- **Create:** `tests/test_cli_model_resolution.py` — Full precedence matrix for `resolve_run_model()`, offline/timeout Ollama fallback, `GEMINI_FREE_ONLY=true`, and explicit Opus override.
- **Modify:** `tests/test_cli_modern.py` — Add program-name-aware help/status assertions for `sak` vs `sakthai`.
- **Sync:** `personas/{sakking,saksee,saksit,sakjules,saktan}/` (via `make sync-personas`) and `docs/metrics-snapshot.json` (via `make readme-metrics`).

---

### Task 1: `LazyGroup` Command Registry & Startup Import Guard

**Files:**
- Modify: `personas/sakthai/cli/__init__.py:1-145`
- Test: `tests/test_cli_startup_speed.py`

**Interfaces:**
- Consumes: `click.Group`, `importlib.import_module`, `sakthai.__version__`.
- Produces:
  - `LazyCommandSpec(NamedTuple)`: `(module: str, attr: str, short_help: str)`
  - `LAZY_SUBCOMMANDS: dict[str, LazyCommandSpec]` (maps all 30 registered top-level command names to relative module + attribute + short help)
  - `SakThaiGroup.list_commands(self, ctx: click.Context) -> list[str]`
  - `SakThaiGroup.get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None`
  - `SakThaiGroup.format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None` (renders stored `short_help` without calling `get_command`)
  - `cli_prog_name(ctx: click.Context | None = None) -> str`
  - Module-level `chat_cmd: Any = None` hook in `sakthai.cli`

- [ ] **Step 1: Write the failing tests in `tests/test_cli_startup_speed.py`**

```python
from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import Any

from click.testing import CliRunner

import sakthai.cli as cli_module
from sakthai.cli import main

FORBIDDEN_STARTUP_MODULES = (
    "anthropic",
    "sakthai.gateway",
    "sakthai.mcp.http",
    "textual",
    "google.antigravity",
)


def _fresh_python_loaded_modules(code: str) -> tuple[list[str], float]:
    script = (
        "import json, sys, time; "
        "t0 = time.perf_counter(); "
        f"{code}; "
        "dt = time.perf_counter() - t0; "
        "print(json.dumps({'mods': sorted(sys.modules), 'dt': dt}))"
    )
    out = subprocess.check_output([sys.executable, "-c", script], text=True)
    payload = json.loads(out.strip().splitlines()[-1])
    return payload["mods"], float(payload["dt"])


def test_cli_import_and_version_do_not_load_heavy_modules() -> None:
    mods, dt = _fresh_python_loaded_modules(
        "from click.testing import CliRunner; from sakthai.cli import main; "
        "r = CliRunner().invoke(main, ['--version']); assert r.exit_code == 0"
    )
    leaked = [m for m in FORBIDDEN_STARTUP_MODULES if m in mods]
    assert leaked == [], f"Heavy modules leaked on --version: {leaked}"
    assert dt < 0.5, f"Startup too slow: {dt:.3f}s >= 0.5s"


def test_cli_help_does_not_load_heavy_modules() -> None:
    mods, _ = _fresh_python_loaded_modules(
        "from click.testing import CliRunner; from sakthai.cli import main; "
        "r = CliRunner().invoke(main, ['--help']); assert r.exit_code == 0 and 'status' in r.output"
    )
    leaked = [m for m in FORBIDDEN_STARTUP_MODULES if m in mods]
    assert leaked == [], f"Heavy modules leaked on --help: {leaked}"


def test_lazy_chat_cmd_hook_honors_monkeypatch(monkeypatch: Any) -> None:
    called = False

    def _fake_chat() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(cli_module, "_is_interactive", lambda: True)
    monkeypatch.setattr(cli_module, "chat_cmd", _fake_chat)
    res = CliRunner().invoke(main, [])
    assert res.exit_code == 0
    assert called is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_startup_speed.py -v`
Expected: FAIL on `test_cli_import_and_version_do_not_load_heavy_modules` and `test_cli_help_does_not_load_heavy_modules` (leaks `anthropic`, `sakthai.gateway`, `sakthai.mcp.http`, `google.antigravity`; `dt` ~4s).

- [ ] **Step 3: Implement `LazyCommandSpec`, `LAZY_SUBCOMMANDS`, `cli_prog_name()`, and lazy `SakThaiGroup` in `personas/sakthai/cli/__init__.py`**

Replace the 24 eager `from .<mod> import ...` lines with a `LAZY_SUBCOMMANDS` dictionary covering all 30 existing command names (`learn`, `recall`, `memory`, `doctor`, `setup`, `status`, `tools`, `web`, `run`, `mcp`, `chat`, `skills`, `cycle`, `extensions`, `sessions`, `hf`, `eval`, `team`, `client`, `platform`, `quota`, `lead`, `repo`, `dashboard`, `gateway`, `telegram`, `train`, `wiki`, `write`, `ci`). Implement `list_commands()` returning `sorted(set(self.commands) | set(self._lazy_subcommands))`, `get_command()` importing via `importlib.import_module(spec.module, package=__package__)` and caching into `self._loaded_cache` (checking `self.commands` first so programmatic `add_command()` still works), and `format_commands()` using stored `short_help` for unloaded lazy commands. Keep module-level `chat_cmd: Any = None`; in `main()`, invoke `chat_cmd` if set, otherwise resolve via `ctx.command.get_command(ctx, "chat")`. Define `cli_prog_name(ctx: click.Context | None = None) -> str` returning `"sakthai"` if root `info_name == "sakthai"` else `"sak"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_startup_speed.py tests/test_cli_modern.py tests/test_cli_output_contract.py -v`
Expected: PASS (`dt < 0.5s`, zero leaked modules, existing `test_cli_modern.py` passes).

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/__init__.py tests/test_cli_startup_speed.py
git commit -m "perf(cli): make SakThaiGroup lazily load all CLI subcommands"
```

---

### Task 2: Smart Implicit-Run Fallthrough & Typo Suggestions

**Files:**
- Modify: `personas/sakthai/cli/__init__.py`
- Test: `tests/test_cli_implicit_run.py`

**Interfaces:**
- Consumes: `SakThaiGroup.list_commands()`, `cli_prog_name()` from Task 1.
- Produces:
  - `_RUN_OPTIONS: frozenset[str]` (static set of `run` option flags so `parse_args` classifies `--persona sakjules check ci` without importing `cli/agent.py`)
  - `_should_implicit_run(args: list[str], known_commands: set[str]) -> bool`
  - `_suggest_command(token: str, known_commands: set[str], prog: str) -> str`

- [ ] **Step 1: Write the failing tests in `tests/test_cli_implicit_run.py`**

```python
from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from sakthai.cli import main


def test_single_typo_suggests_command_and_does_not_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _must_not_run(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("run_agent must not be called for a typo")

    monkeypatch.setattr("sakthai.cli.agent.run_agent", _must_not_run)
    res = CliRunner().invoke(main, ["stauts"], prog_name="sak")
    assert res.exit_code == 2
    assert "No such command 'stauts'" in res.output
    assert "Did you mean 'status'" in res.output
    assert "sak run" in res.output


def test_single_unknown_word_without_match_fails_with_usage_error() -> None:
    res = CliRunner().invoke(main, ["zzzznotacmd"], prog_name="sak")
    assert res.exit_code == 2
    assert "No such command 'zzzznotacmd'" in res.output


def test_single_unknown_flag_fails_with_usage_error() -> None:
    res = CliRunner().invoke(main, ["--unknown-flag"], prog_name="sak")
    assert res.exit_code == 2
    assert "No such option" in res.output


def test_quoted_sentence_and_question_still_dispatch_to_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[str] = []

    def _fake_run(task: str, **_kw: Any) -> Any:
        captured.append(task)
        m = MagicMock()
        m.text = "ok"
        return m

    monkeypatch.setattr("sakthai.cli.agent.run_agent", _fake_run)
    r1 = CliRunner().invoke(main, ["explain the architecture", "--no-mcp"])
    r2 = CliRunner().invoke(main, ["hello?", "--no-mcp"])
    assert r1.exit_code == 0 and r2.exit_code == 0
    assert captured == ["explain the architecture", "hello?"]


def test_sak_no_implicit_run_opt_out_blocks_fallthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SAK_NO_IMPLICIT_RUN", "1")
    res = CliRunner().invoke(main, ["explain", "the", "repo"], prog_name="sak")
    assert res.exit_code == 2
    assert "No such command 'explain'" in res.output
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_implicit_run.py -v`
Expected: FAIL (`stauts`, `zzzznotacmd`, `--unknown-flag`, and `SAK_NO_IMPLICIT_RUN=1` currently rewrite `args = ["run", *args]`).

- [ ] **Step 3: Implement `_should_implicit_run()` and `_suggest_command()` in `personas/sakthai/cli/__init__.py`**

Rules for `_should_implicit_run(args: list[str], known_commands: set[str]) -> bool`:
- Return `False` if `not args` or `os.environ.get("SAK_NO_IMPLICIT_RUN", "").strip().lower() in ("1", "true", "yes")`.
- Return `False` if any arg is in `("--help", "-h", "--version", "-V")` or `args[0] in known_commands`.
- If `args[0].startswith("-")`: return `True` ONLY when `args[0].split("=", 1)[0] in _RUN_OPTIONS` and at least one positional token exists in `args[1:]` (so `--persona sakjules check ci status` routes to `run`, while `--unknown-flag` lets Click report `No such option`).
- For non-flag `args[0]`: return `True` if `any(ch.isspace() for ch in args[0])`, `args[0].endswith("?")`, or at least two positional/non-flag tokens exist (`len([a for a in args if not a.startswith("-")]) >= 2`). Otherwise return `False`.
In `SakThaiGroup.resolve_command()`, when Click fails to find a non-flag unknown command, raise `click.UsageError(_suggest_command(cmd_name, known_commands, cli_prog_name(ctx)), ctx=ctx)` using `difflib.get_close_matches(token, sorted(known_commands), n=3, cutoff=0.6)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_implicit_run.py tests/test_cli_modern.py -v`
Expected: PASS (all new implicit-run guards and existing multi-token/flag-forwarding prompt tests pass).

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/__init__.py tests/test_cli_implicit_run.py
git commit -m "feat(cli): gate implicit-run fallthrough with typo suggestions and opt-out"
```

---

### Task 3: Cost-Safe `run` Model Resolution

**Files:**
- Modify: `personas/sakthai/agent/loop.py:35-45,213-240`
- Modify: `personas/sakthai/cli/agent.py:146-295`
- Test: `tests/test_cli_model_resolution.py`

**Interfaces:**
- Consumes: `config.persona_model_defaults`, `auth.{anthropic_credential_source, gateway_credential_source, huggingface_credential_source, openai_credential_source}`, `providers.detect_provider`.
- Produces:
  - `DEFAULT_SAFE_ANTHROPIC_MODEL = "claude-haiku-4-5"` in `personas/sakthai/agent/loop.py`
  - `probe_local_ollama(host: str | None = None, timeout: float = 0.2) -> list[str] | None` in `personas/sakthai/agent/loop.py` (returns list of installed model base names if reachable, `None` on timeout/connection error)
  - `resolve_run_model(*, model: str | None, provider: str | None, persona: str | None = None, config_defaults: tuple[str | None, str | None] = (None, None), ollama_probe: Callable[[], list[str] | None] | None = None) -> tuple[str | None, str]` in `personas/sakthai/agent/loop.py`

- [ ] **Step 1: Write the failing tests in `tests/test_cli_model_resolution.py`**

```python
from __future__ import annotations

import pytest

from sakthai.agent.loop import (
    DEFAULT_HUGGINGFACE_MODEL,
    DEFAULT_SAFE_ANTHROPIC_MODEL,
    resolve_run_model,
)


def _clear_provider_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_FREE_ONLY",
        "OPENAI_API_KEY",
        "HF_TOKEN",
        "OLLAMA_HOST",
        "SAKTHAI_GATEWAY_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("sakthai.agent.loop.anthropic_credential_source", lambda: None)
    monkeypatch.setattr("sakthai.agent.loop.openai_credential_source", lambda: None)
    monkeypatch.setattr("sakthai.agent.loop.huggingface_credential_source", lambda: None)
    monkeypatch.setattr("sakthai.agent.loop.gateway_credential_source", lambda: None)


def test_explicit_model_flag_wins_including_opus(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_provider_env(monkeypatch)
    provider, model = resolve_run_model(
        model="claude-opus-4-8",
        provider=None,
        persona="saktan",
        ollama_probe=lambda: ["sakthai"],
    )
    assert model == "claude-opus-4-8"
    assert provider is None


def test_persona_config_beats_ollama_and_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    provider, model = resolve_run_model(
        model=None,
        provider=None,
        persona="sakking",
        ollama_probe=lambda: ["sakthai"],
    )
    assert provider == "huggingface"
    assert model == "Qwen/Qwen3-Coder-30B-A3B-Instruct"


def test_reachable_ollama_sakthai_preferred_when_no_flag_or_persona(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    provider, model = resolve_run_model(
        model=None, provider=None, ollama_probe=lambda: ["sakthai:latest", "llama3"]
    )
    assert (provider, model) == ("ollama", "sakthai")


def test_offline_ollama_falls_back_to_gemini_then_haiku_then_hf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "google",
        "gemini-4-neon",
    )

    monkeypatch.setenv("GEMINI_FREE_ONLY", "true")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "google",
        "gemini-4-hydrogen",
    )

    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("sakthai.agent.loop.anthropic_credential_source", lambda: "api_key")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "anthropic",
        DEFAULT_SAFE_ANTHROPIC_MODEL,
    )

    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("sakthai.agent.loop.huggingface_credential_source", lambda: "env")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "huggingface",
        DEFAULT_HUGGINGFACE_MODEL,
    )


def test_opus_never_chosen_implicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_provider_env(monkeypatch)
    _, model = resolve_run_model(model=None, provider=None, ollama_probe=lambda: None)
    assert "opus" not in model.lower()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_model_resolution.py -v`
Expected: FAIL (`ImportError: cannot import name 'DEFAULT_SAFE_ANTHROPIC_MODEL'`).

- [ ] **Step 3: Implement `probe_local_ollama()` and `resolve_run_model()` in `personas/sakthai/agent/loop.py` and wire into `personas/sakthai/cli/agent.py`**

Import `anthropic_credential_source`, `gateway_credential_source`, `huggingface_credential_source`, and `openai_credential_source` from `..auth` at module level in `personas/sakthai/agent/loop.py` (alongside `get_credential_source`) so tests can monkeypatch them cleanly on `sakthai.agent.loop`. Implement `probe_local_ollama(host: str | None = None, timeout: float = 0.2) -> list[str] | None` using a lazy `import httpx` `GET {base}/api/tags` catching all network/timeout/JSON errors and returning `None`.
Implement `resolve_run_model()` following exact precedence:
1. Explicit `model` flag (return `(provider, model)`).
2. `config_defaults` `(cfg_provider, cfg_model)` when supplied (hook for Track 3 `~/.sakthai/config.toml`).
3. `persona` `config.persona_model_defaults(persona)` when `persona` is set.
4. If `provider is None` or `provider == "ollama"`, run `probe = ollama_probe or probe_local_ollama`: if reachable and any model name starts with `"sakthai"` (exact or `"sakthai:"`), return `("ollama", "sakthai")`; else if reachable and non-empty, return `("ollama", "qwen2.5-coder:7b")`.
5. Credential priority when `provider` is unset (or matches an explicit `--provider` without `--model`):
   - `google`: `"gemini-4-hydrogen"` if `GEMINI_FREE_ONLY` in `("1", "true", "yes")` else `"gemini-4-neon"`.
   - `anthropic`: `DEFAULT_SAFE_ANTHROPIC_MODEL` (`"claude-haiku-4-5"`).
   - `huggingface`: `DEFAULT_HUGGINGFACE_MODEL`.
   - `openai`: `"gpt-4o-mini"`.
   - `gateway`: `"gpt-4o-mini"`.
6. Fallback when no credentials exist: `(provider or "anthropic", DEFAULT_SAFE_ANTHROPIC_MODEL)`.
Update `cli/agent.py::run` to set `@click.option("--model", default=None, ...)` and resolve `(provider, resolved_model) = resolve_run_model(model=model, provider=provider, persona=persona)` before sandbox/dry-run/optimize/run_agent. Add a unit test verifying `probe_local_ollama` returns `None` cleanly on `httpx.ConnectTimeout`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_model_resolution.py tests/test_cli.py tests/test_cli_modern.py -v`
Expected: PASS (update any existing test in `tests/test_cli.py` that asserted bare `sak run` passed `claude-opus-4-8` without `--model`).

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/agent/loop.py personas/sakthai/cli/agent.py tests/test_cli_model_resolution.py tests/test_cli.py
git commit -m "feat(cli): add cost-safe model resolution for sak run"
```

---

### Task 4: Program-Name-Aware Help & Status Strings

**Files:**
- Modify: `personas/sakthai/cli/system.py:182-360`
- Modify: `personas/sakthai/cli/cycle.py:36-65`
- Modify: `personas/sakthai/cli/agent.py:79-90,254-261`
- Test: `tests/test_cli_modern.py`

**Interfaces:**
- Consumes: `cli_prog_name(ctx: click.Context | None = None) -> str` from `personas/sakthai/cli/__init__.py`.
- Produces: Binary-aware hints in `status`, `doctor`, `setup`, `cycle set`, and `--help` (showing `sak` when invoked as `sak`, `sakthai` when invoked as `sakthai`, while keeping `~/.sakthai`, `SAKTHAI_*`, and package `sakthai` intact).

- [ ] **Step 1: Write the failing tests in `tests/test_cli_modern.py`**

```python
@pytest.mark.parametrize("prog", ["sak", "sakthai"])
def test_setup_and_cycle_hints_match_prog_name(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prog: str
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-test-12345678901234567890\n")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-12345678901234567890")
    res = runner.invoke(main, ["setup"], prog_name=prog)
    assert f'`{prog} run "hello"`' in res.output
    assert "~/.sakthai" not in res.output or "sakthai" in res.output


def test_doctor_preserves_sakthai_paths_when_invoked_as_sak(runner: CliRunner) -> None:
    res = runner.invoke(main, ["doctor"], prog_name="sak")
    assert "sakthai home" in res.output
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_modern.py -k "prog_name" -v`
Expected: FAIL (`setup` prints hard-coded `` `sakthai run "hello"` `` even when `prog_name="sak"`).

- [ ] **Step 3: Wire `cli_prog_name()` into command hint strings in `cli/system.py`, `cli/cycle.py`, and `cli/agent.py`**

Use `prog = cli_prog_name()` for user-facing invocation hints (e.g., ``f'Try `{prog} run "hello"`.'``, ``f"Use `{prog} cycle next`"``, ``f"Run `{prog} doctor`"``). Keep filesystem paths (`~/.sakthai`), env var names (`SAKTHAI_*`), and Python module names (`sakthai`) unchanged.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_modern.py tests/test_cli_system.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/system.py personas/sakthai/cli/cycle.py personas/sakthai/cli/agent.py tests/test_cli_modern.py
git commit -m "feat(cli): make CLI help and status hints program-name aware"
```

---

### Task 5: 6-Persona Parity Sync & Full Verification Gate

**Files:**
- Sync: `personas/{sakking,saksee,saksit,sakjules,saktan}/`
- Update: `docs/metrics-snapshot.json`
- Modify: `PLAN.md` (mark Phase 1 and Phase 2 `[x] YYYY-MM-DD`)

**Interfaces:**
- Consumes: `scripts/sync_personas.py`, `scripts/gen_readme_metrics.py`.
- Produces: Synchronized 6-persona mirrors and up-to-date `docs/metrics-snapshot.json`.

- [ ] **Step 1: Sync persona mirrors and refresh metrics snapshot**

Run: `make sync-personas && make readme-metrics`
Expected: Exit `0`, all 5 persona copies synced to `personas/sakthai/`, `docs/metrics-snapshot.json` updated with new `pytest_files` count.

- [ ] **Step 2: Run full CI quality, parity, and coverage gate**

Run:
```bash
uv run --locked python scripts/gen_readme_metrics.py --check
uv run --locked ruff check personas/sakthai tests
uv run --locked ruff format --check personas/sakthai tests
uv run --locked mypy
uv run --locked bandit -c pyproject.toml -r personas/sakthai
uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/
```
Expected: All commands exit `0`, coverage ≥ 96.0000%, `tests/test_persona_package_parity.py` and `tests/test_cli_startup_speed.py` pass.

- [ ] **Step 3: Mark Phase 1 and Phase 2 complete in `PLAN.md` and commit**

```bash
git add personas/ docs/metrics-snapshot.json PLAN.md
git commit -m "chore(cli): sync 6-persona mirrors and metrics for safety and lazy startup"
```
