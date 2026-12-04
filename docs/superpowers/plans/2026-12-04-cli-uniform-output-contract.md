# `sak` CLI Uniform Output Contract (`sak.cli/v1`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Roll out the `sak.cli/v1` JSON envelope, `-q`/`--quiet`, `--no-color`, `SAK_JSON_LEGACY=1`, and root JSON error handling across all 30 F6.2 core data commands, all 47 F6.3 existing `--json` commands, and all F6.4 passthrough/server commands, documented in `docs/cli-output-contract.md`.

**Architecture:** Extend `personas/sakthai/cli/_output.py` (built in F6.1) with `@passthrough_options` (`-q`, `--no-color`) and a root `SakThaiGroup.main()` error interceptor so Click usage/abort errors emit valid `sak.cli/v1` error envelopes when `--json` is active. Systematically apply `@output_options` to `memory.py` (17 commands), `sessions.py` (4), `skills.py` (5), and `cycle.py` (4), then migrate the 47 existing `--json` commands across 15 CLI modules to `out.emit()` / `out.error()` (respecting `SAK_JSON_LEGACY=1` and `--legacy-json`), wire `@passthrough_options` into subprocess/server commands via `_runner.py`, and add an automated contract exhaustiveness test validating every command against `schemas/cli-envelope.schema.json`.

**Tech Stack:** Python 3.11+, Click 8, Rich, `jsonschema` (Draft 2020-12), `pytest`, `mypy`, `ruff`, `bandit`.

**Spec:** `docs/superpowers/specs/2026-12-04-cli-hardening-roadmap-design.md`

## Global Constraints

- Python 3.11+ (`requires-python = ">=3.11,<3.13"`), 4-space indentation, 100-char line length, strict `mypy` (`uv run --locked mypy`), clean `ruff check` & `ruff format --check` across `personas/sakthai` and `tests`, zero `bandit` findings (`uv run --locked bandit -c pyproject.toml -r personas/sakthai`).
- Core package branch+line coverage MUST remain ≥ 96.0000% (`uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/`).
- Canonical package lives at `personas/sakthai/`; after all Python edits run `make sync-personas` and verify `tests/test_persona_package_parity.py`.
- Adding new `tests/test_*.py` files requires running `make readme-metrics` and verifying `uv run --locked python scripts/gen_readme_metrics.py --check`.
- Every `--json` output MUST validate against `schemas/cli-envelope.schema.json` (`{schema, $schema, ok, data, error, warnings}`) unless `--legacy-json` or `SAK_JSON_LEGACY=1` is active.
- Standard exit codes: `0` (OK), `1` (error), `2` (usage), `3` (not ready), `130` (interrupted).
- Never print secrets in JSON or text output; never auto-merge PRs.

## Review Focus

1. **Click usage error under `--json` (e.g., `sak cycle set invalid-stage --json` or missing required argument):** Must emit a valid `sak.cli/v1` error envelope (`ok: false`, `error.code: "USAGE_ERROR"`) on `stdout` and exit `2`, never print plain text to `stderr` while leaving `stdout` unparseable JSON. (Pinned in Task 1)
2. **Option collision on `sak lead capture` (which already defines `-q`/`--quiet`):** Applying `@output_options` must replace the bespoke `-q` flag without Click duplicate-option errors while keeping quiet behavior identical. (Pinned in Task 5)
3. **Destructive mutations under `-q --json` (e.g., `sak memory forget`, `sak sessions clean --yes`):** Must emit compact single-line JSON envelope on `stdout` and suppress confirmation/banner chatter so pipelines (`jq`) never fail on extra lines. (Pinned in Task 2 & Task 3)
4. **`SAK_JSON_LEGACY=1` on migrated F6.3 commands (e.g., `eval`, `gateway status`, `repo list`):** Must emit the exact pre-migration bare JSON payload (`dict` or `list`) without envelope wrapper keys so existing external scripts never break. (Pinned in Task 4 & Task 5)
5. **Subprocess passthrough with `--no-color` (`sak repo run`, `sak dashboard test`, `sak train sft`):** Must inject `NO_COLOR=1` into the child process environment via `_runner.py` without mutating the parent process's `os.environ`. (Pinned in Task 6)

---

## File Structure

- **Modify:** `personas/sakthai/cli/_output.py` — Add `passthrough_options` decorator, `emit_click_error_json()` helper, and `EXIT_USAGE` envelope formatting.
- **Modify:** `personas/sakthai/cli/__init__.py` — Override `SakThaiGroup.main()` to intercept `click.UsageError` / `click.ClickException` / `click.Abort` when `--json` is present in `args` and emit a `sak.cli/v1` error envelope.
- **Modify:** `personas/sakthai/cli/_runner.py` — Support `quiet: bool = False` and `no_color: bool = False` (injecting `NO_COLOR="1"` into child `env` dict copy).
- **Modify (F6.2):** `personas/sakthai/cli/memory.py`, `personas/sakthai/cli/sessions.py`, `personas/sakthai/cli/skills.py`, `personas/sakthai/cli/cycle.py`.
- **Modify (F6.3):** `personas/sakthai/cli/eval.py`, `personas/sakthai/cli/team.py`, `personas/sakthai/cli/agent.py` (`mcp` subcommands), `personas/sakthai/cli/ci.py`, `personas/sakthai/cli/client.py`, `personas/sakthai/cli/extensions.py`, `personas/sakthai/cli/gateway.py`, `personas/sakthai/cli/hf.py`, `personas/sakthai/cli/lead.py`, `personas/sakthai/cli/platform.py`, `personas/sakthai/cli/quota.py`, `personas/sakthai/cli/repo.py`, `personas/sakthai/cli/train.py`, `personas/sakthai/cli/wiki.py`, `personas/sakthai/cli/write.py`.
- **Modify (F6.4):** `personas/sakthai/cli/dashboard.py`, `personas/sakthai/cli/chat.py`, `personas/sakthai/cli/system.py` (`web serve`), `personas/sakthai/cli/telegram.py` (`telegram serve`), `personas/sakthai/cli/gateway.py` (`gateway serve`), `personas/sakthai/cli/agent.py` (`mcp serve`), `personas/sakthai/cli/repo.py` (`repo run`), `personas/sakthai/cli/train.py` (`train sft`, `train openenv *`).
- **Create:** `docs/cli-output-contract.md`, `tests/test_cli_output_f62.py`, `tests/test_cli_output_f63.py`, `tests/test_cli_output_exhaustiveness.py`.
- **Modify:** `README.md`, `GEMINI.md`, existing CLI tests expecting raw JSON (updating default assertions to envelope + verifying `SAK_JSON_LEGACY=1`).

---

### Task 1: Root JSON Error Boundary & `@passthrough_options`

**Files:**
- Modify: `personas/sakthai/cli/_output.py:240-316`
- Modify: `personas/sakthai/cli/__init__.py`
- Modify: `personas/sakthai/cli/_runner.py`
- Test: `tests/test_cli_output_contract.py`

**Interfaces:**
- Consumes: `OutputContext`, `EXIT_USAGE`, `EXIT_ERROR`, `EXIT_INTERRUPTED`, `schemas/cli-envelope.schema.json`.
- Produces:
  - `passthrough_options(fn: Any) -> Any` in `cli/_output.py` (injects `-q/--quiet`, `--no-color`, passes `out: OutputContext`)
  - `SakThaiGroup.main(self, args=None, prog_name=None, complete_var=None, standalone_mode=True, **extra) -> Any` JSON error wrapper
  - `_runner.run_subprocess(..., quiet: bool = False, no_color: bool = False)`

- [ ] **Step 1: Write the failing tests in `tests/test_cli_output_contract.py`**

```python
def test_usage_error_under_json_emits_envelope_and_exits_2(
    runner: CliRunner, envelope_schema: dict[str, Any]
) -> None:
    res = runner.invoke(main, ["doctor", "--nonexistent-flag", "--json"])
    assert res.exit_code == 2
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=envelope_schema)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "USAGE_ERROR"


def test_passthrough_options_injects_quiet_and_no_color_only() -> None:
    @click.command()
    @passthrough_options
    def sample(out: OutputContext) -> None:
        click.echo(f"{out.quiet}:{out.no_color}")

    opt_names = {o for p in sample.params if isinstance(p, click.Option) for o in p.opts}
    assert {"-q", "--quiet", "--no-color"}.issubset(opt_names)
    assert "--json" not in opt_names
    res = CliRunner().invoke(sample, ["-q", "--no-color"])
    assert res.exit_code == 0 and res.output.strip() == "True:True"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_output_contract.py -k "usage_error_under_json or passthrough_options" -v`
Expected: FAIL (`ImportError: passthrough_options` and non-JSON Click error output).

- [ ] **Step 3: Implement `passthrough_options`, root `SakThaiGroup.main()` JSON error handler, and `_runner.py` `no_color`/`quiet` forwarding**

In `cli/_output.py`, add `passthrough_options` injecting `-q/--quiet` and `--no-color` and constructing `OutputContext(json_output=False, quiet=quiet_output, no_color=no_color)`.
In `cli/__init__.py::SakThaiGroup.main()`, when `"--json"` is in the effective `args` list and `standalone_mode` is True (including `CliRunner` invocation), run with `standalone_mode=False`, catch `click.UsageError` → `out.error(exc.format_message(), code="USAGE_ERROR", exc=exc, exit_code=EXIT_USAGE)`, `click.ClickException` → `out.error(exc.format_message(), code="CLI_ERROR", exc=exc, exit_code=exc.exit_code or EXIT_ERROR)`, and `click.Abort` / `KeyboardInterrupt` → `EXIT_INTERRUPTED`. Respect `--quiet` / `-q` and `--legacy-json` / `SAK_JSON_LEGACY=1` from `args`.
In `cli/_runner.py`, accept `quiet: bool = False` and `no_color: bool = False`; when `no_color=True`, set `env["NO_COLOR"] = "1"` on the copied child env dict; when `quiet=True`, suppress wrapper echo lines.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_output_contract.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/_output.py personas/sakthai/cli/__init__.py personas/sakthai/cli/_runner.py tests/test_cli_output_contract.py
git commit -m "feat(cli): add root JSON error envelope handler and passthrough_options"
```

---

### Task 2: F6.2a — Memory Commands Uniform JSON (`learn`, `recall`, 15 `memory` subcommands)

**Files:**
- Modify: `personas/sakthai/cli/memory.py:50-664`
- Test: `tests/test_cli_output_f62.py`

**Interfaces:**
- Consumes: `output_options`, `OutputContext`, `EXIT_OK`, `EXIT_ERROR` from `cli/_output.py`.
- Produces: Uniform `@output_options` (`--json`, `-q/--quiet`, `--no-color`, `--legacy-json`) on all 17 commands in `cli/memory.py`: `learn`, `recall`, `memory {show,search,stats,family,healthcheck,forget,forget-obs,consolidate,consolidate-sessions,deduplicate,export,import,backup,sync,pull}`.

- [ ] **Step 1: Write the failing tests in `tests/test_cli_output_f62.py`**

```python
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from click.testing import CliRunner

from sakthai.cli import main

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "schemas" / "cli-envelope.schema.json").read_text()
)


def _invoke_json(runner: CliRunner, args: list[str]) -> dict[str, Any]:
    res = runner.invoke(main, [*args, "--json"])
    assert res.exit_code == 0, f"{args} failed ({res.exit_code}): {res.output}"
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["ok"] is True
    return payload


def test_memory_learn_recall_show_search_stats_healthcheck_forget_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()
    learned = _invoke_json(runner, ["learn", "Python 3.12", "--kind", "fact", "--key", "py"])
    fact_id = learned["data"]["id"]
    assert isinstance(fact_id, int)

    recalled = _invoke_json(runner, ["recall", "Python"])
    assert any(f["id"] == fact_id for f in recalled["data"]["facts"])

    _invoke_json(runner, ["memory", "show"])
    _invoke_json(runner, ["memory", "search", "Python"])
    _invoke_json(runner, ["memory", "stats"])
    _invoke_json(runner, ["memory", "healthcheck"])
    _invoke_json(runner, ["memory", "deduplicate", "--dry-run"])
    _invoke_json(runner, ["memory", "consolidate", "--dry-run"])

    # Compact quiet JSON on mutation
    res = runner.invoke(main, ["memory", "forget", str(fact_id), "-q", "--json"])
    assert res.exit_code == 0
    assert len(res.output.strip().splitlines()) == 1
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["data"]["deleted"] is True


def test_memory_stats_legacy_json_compat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    monkeypatch.setenv("SAK_JSON_LEGACY", "1")
    res = CliRunner().invoke(main, ["memory", "stats", "--json"])
    assert res.exit_code == 0
    raw = json.loads(res.output)
    assert "schema" not in raw and "facts" in raw
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_output_f62.py -v`
Expected: FAIL (`No such option: --json` on `learn`, `recall`, `memory show`, etc.).

- [ ] **Step 3: Apply `@output_options` to all 17 commands in `personas/sakthai/cli/memory.py`**

Migrate existing bespoke `--json` flags on `memory stats` and `memory family` to `@output_options` (preserving exact `data` dict shapes for `SAK_JSON_LEGACY=1`). Add structured `data` payloads for `learn` (`{"id": ...}` or `{"ids": [...], "count": N}` for `--file`), `recall` (`{"query": ..., "facts": [...], "observations": [...]}`), `memory show`, `search`, `healthcheck`, `forget`, `forget-obs`, `consolidate`, `consolidate-sessions`, `deduplicate`, `export`, `import`, `backup`, `sync`, and `pull`. Emit errors via `out.error(..., code=..., exit_code=EXIT_ERROR)` when `out.json` is active. Keep TTY output unchanged when `--json` and `-q` are off.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_output_f62.py tests/test_memory_store.py tests/test_memory_merged.py tests/test_cli.py -k "memory or learn or recall" -v`
Expected: PASS (update any existing test asserting bare `memory stats --json` or `memory family --json` to expect envelope + keep a `SAK_JSON_LEGACY=1` assertion).

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/memory.py tests/test_cli_output_f62.py tests/test_cli.py tests/test_memory_merged.py
git commit -m "feat(cli): adopt sak.cli/v1 output contract across memory commands (F6.2a)"
```

---

### Task 3: F6.2b — Sessions, Skills & Cycle Uniform JSON (13 Commands)

**Files:**
- Modify: `personas/sakthai/cli/sessions.py:44-240`
- Modify: `personas/sakthai/cli/skills.py:24-250`
- Modify: `personas/sakthai/cli/cycle.py:11-73`
- Test: `tests/test_cli_output_f62.py`

**Interfaces:**
- Consumes: `output_options`, `OutputContext`, `EXIT_OK`, `EXIT_ERROR` from `cli/_output.py`.
- Produces: `@output_options` on `sessions {list,show,search,clean}`, `skills {list,show,create,validate,sync-sakking}`, and `cycle {status,list,next,set}`.

- [ ] **Step 1: Add failing tests for `sessions`, `skills`, and `cycle` in `tests/test_cli_output_f62.py`**

```python
def test_cycle_sessions_skills_json_envelope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()

    c_status = _invoke_json(runner, ["cycle", "status"])
    assert "stage" in c_status["data"] and "number" in c_status["data"]
    c_list = _invoke_json(runner, ["cycle", "list"])
    assert len(c_list["data"]["stages"]) == 6
    c_next = _invoke_json(runner, ["cycle", "next"])
    assert c_next["data"]["number"] == 2
    c_set = _invoke_json(runner, ["cycle", "set", "dream"])
    assert c_set["data"]["stage"] == "dream"

    s_list = _invoke_json(runner, ["sessions", "list"])
    assert isinstance(s_list["data"]["sessions"], list)
    _invoke_json(runner, ["sessions", "search", "anything"])
    res_clean = runner.invoke(main, ["sessions", "clean", "--older-than", "30d", "--yes", "-q", "--json"])
    assert res_clean.exit_code == 0
    jsonschema.validate(instance=json.loads(res_clean.output), schema=SCHEMA)

    sk_list = _invoke_json(runner, ["skills", "list"])
    assert isinstance(sk_list["data"]["skills"], list)
    _invoke_json(runner, ["skills", "validate", "--source", "library"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_output_f62.py::test_cycle_sessions_skills_json_envelope -v`
Expected: FAIL (`No such option: --json`).

- [ ] **Step 3: Apply `@output_options` to all commands in `cli/sessions.py`, `cli/skills.py`, and `cli/cycle.py`**

Wrap each command's structured dictionary/list payload in `out.emit(data, text_fn=...)`. For `skills validate`, pass `exit_code=EXIT_ERROR` when validation errors exist so `ok: false` and non-zero exit stay aligned. For `sessions clean`, skip interactive `click.confirm` when `--yes` is given and fail with `out.error(..., code="CONFIRMATION_REQUIRED")` when `--json` is passed without `--yes`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_output_f62.py tests/test_sessions_cli.py tests/test_skills.py tests/test_cycle.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/sessions.py personas/sakthai/cli/skills.py personas/sakthai/cli/cycle.py tests/test_cli_output_f62.py
git commit -m "feat(cli): adopt sak.cli/v1 output contract across sessions, skills, and cycle (F6.2b)"
```

---

### Task 4: F6.3a — Core Quality & Agent Operations Envelope Migration (22 Commands)

**Files:**
- Modify: `personas/sakthai/cli/eval.py` (12 commands: `agents`, `audit`, `bench`, `capability`, `extensions`, `personas`, `safety`, `skills`, `soul`, `summary`, `tasks`, `tools`)
- Modify: `personas/sakthai/cli/team.py` (6 commands: `list`, `show`, `run`, `gh audit`, `gh maintenance`, `gh security`)
- Modify: `personas/sakthai/cli/agent.py` (3 commands: `mcp list`, `mcp registry check`, `mcp registry search`)
- Modify: `personas/sakthai/cli/ci.py` (1 command: `ci audit`)
- Test: `tests/test_cli_output_f63.py`, plus envelope updates to `tests/test_cli_eval*.py`, `tests/test_cli_team.py`, `tests/test_cli_mcp_*.py`, `tests/test_cli_ci.py`

**Interfaces:**
- Consumes: `output_options`, `OutputContext` from `cli/_output.py`.
- Produces: All 22 `--json` commands in `eval`, `team`, `mcp`, and `ci` emit `sak.cli/v1` envelopes by default and bare legacy payloads under `SAK_JSON_LEGACY=1` / `--legacy-json`.

- [ ] **Step 1: Write the failing envelope + legacy-compat tests in `tests/test_cli_output_f63.py`**

```python
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from click.testing import CliRunner

from sakthai.cli import main

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[1] / "schemas" / "cli-envelope.schema.json").read_text()
)


@pytest.mark.parametrize(
    "args",
    [
        ["eval", "personas"],
        ["eval", "tasks"],
        ["team", "list"],
        ["mcp", "list"],
        ["ci", "audit"],
    ],
)
def test_f63a_commands_emit_envelope_and_honor_legacy_flag(
    args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = CliRunner()
    res = runner.invoke(main, [*args, "--json"])
    assert res.exit_code in (0, 1, 3), res.output
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["schema"] == "sak.cli/v1"

    monkeypatch.setenv("SAK_JSON_LEGACY", "1")
    legacy = runner.invoke(main, [*args, "--json"])
    raw = json.loads(legacy.output)
    if isinstance(raw, dict):
        assert "schema" not in raw
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_output_f63.py -v`
Expected: FAIL (`ValidationError` — commands currently emit raw JSON without `sak.cli/v1` envelope).

- [ ] **Step 3: Replace bespoke `@click.option("--json", ...)` with `@output_options` across `cli/eval.py`, `cli/team.py`, `cli/agent.py` (`mcp`), and `cli/ci.py`**

In each command, replace `if as_json: click.echo(json.dumps(payload, ...)); return` with `out.emit(payload, exit_code=...)`, keeping `payload` identical so `SAK_JSON_LEGACY=1` and `--legacy-json` return the exact legacy structure. Update existing tests in `tests/test_cli_eval*.py`, `tests/test_cli_team.py`, `tests/test_cli_mcp_*.py`, `tests/test_cli_ci.py` to unwrap `payload["data"]` (or pass `--legacy-json` where testing legacy shape).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_output_f63.py tests/test_cli_eval*.py tests/test_cli_team.py tests/test_cli_mcp_*.py tests/test_cli_ci.py tests/test_eval_*.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/eval.py personas/sakthai/cli/team.py personas/sakthai/cli/agent.py personas/sakthai/cli/ci.py tests/
git commit -m "feat(cli): migrate eval, team, mcp, and ci JSON outputs to sak.cli/v1 (F6.3a)"
```

---

### Task 5: F6.3b — Integrations, Platform & Training Envelope Migration (25 Commands)

**Files:**
- Modify: `personas/sakthai/cli/client.py` (4), `personas/sakthai/cli/extensions.py` (3), `personas/sakthai/cli/gateway.py` (3), `personas/sakthai/cli/hf.py` (2), `personas/sakthai/cli/lead.py` (2 + replace bespoke `-q` on `lead capture`), `personas/sakthai/cli/platform.py` (3), `personas/sakthai/cli/quota.py` (1), `personas/sakthai/cli/repo.py` (2), `personas/sakthai/cli/train.py` (3), `personas/sakthai/cli/wiki.py` (1), `personas/sakthai/cli/write.py` (1)
- Test: `tests/test_cli_output_f63.py`, plus envelope updates to corresponding `tests/test_cli_*.py` / `tests/test_writing_assistant.py` / `tests/test_quota_sentinel.py` / `tests/test_lead_revenue.py`

**Interfaces:**
- Consumes: `output_options`, `OutputContext` from `cli/_output.py`.
- Produces: Remaining 25 legacy `--json` commands migrated to `sak.cli/v1` envelope with `SAK_JSON_LEGACY=1` support.

- [ ] **Step 1: Add failing parametrized tests for F6.3b commands in `tests/test_cli_output_f63.py`**

```python
@pytest.mark.parametrize(
    "args",
    [
        ["client", "list"],
        ["extensions", "list"],
        ["lead", "list"],
        ["platform", "detect-deps", "."],
        ["quota", "status"],
        ["repo", "list"],
        ["repo", "map"],
        ["train", "list"],
        ["write", "--inspect"],
    ],
)
def test_f63b_commands_emit_envelope_and_honor_legacy_flag(
    args: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))
    runner = CliRunner()
    res = runner.invoke(main, [*args, "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    jsonschema.validate(instance=payload, schema=SCHEMA)
    assert payload["ok"] is True

    monkeypatch.setenv("SAK_JSON_LEGACY", "1")
    legacy = runner.invoke(main, [*args, "--json"])
    raw = json.loads(legacy.output)
    if isinstance(raw, dict):
        assert "schema" not in raw
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_output_f63.py::test_f63b_commands_emit_envelope_and_honor_legacy_flag -v`
Expected: FAIL (`ValidationError` on raw JSON payloads).

- [ ] **Step 3: Migrate the 25 commands across the 11 CLI modules to `@output_options`**

Replace each bespoke `--json` option (and bespoke `-q` on `lead capture`) with `@output_options` and emit via `out.emit(payload, exit_code=...)` / `out.error(...)`. Preserve exact inner `data` structures so `SAK_JSON_LEGACY=1` stays 100% compatible. Update existing unit tests to read `payload["data"]`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --locked pytest tests/test_cli_output_f63.py tests/test_cli_client.py tests/test_cli_extensions.py tests/test_cli_gateway.py tests/test_cli_hf.py tests/test_lead_revenue.py tests/test_agent_platform_cli.py tests/test_quota_sentinel.py tests/test_cli_repo.py tests/test_cli_train.py tests/test_cli_wiki.py tests/test_writing_assistant.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add personas/sakthai/cli/ tests/
git commit -m "feat(cli): migrate remaining 25 legacy JSON commands to sak.cli/v1 (F6.3b)"
```

---

### Task 6: F6.4 — Passthrough/Server Flags, Output Contract Docs, Exhaustiveness Guard & 6-Persona Sync

**Files:**
- Modify: `personas/sakthai/cli/repo.py` (`repo run`), `personas/sakthai/cli/dashboard.py` (5 cmds), `personas/sakthai/cli/train.py` (`train sft`, `train openenv *`), `personas/sakthai/cli/chat.py` (`chat`), `personas/sakthai/cli/system.py` (`web serve`), `personas/sakthai/cli/gateway.py` (`gateway serve`), `personas/sakthai/cli/telegram.py` (`telegram serve`), `personas/sakthai/cli/agent.py` (`mcp serve`)
- Create: `docs/cli-output-contract.md`
- Create: `tests/test_cli_output_exhaustiveness.py`
- Modify: `README.md`, `GEMINI.md`, `PLAN.md`
- Sync: `personas/{sakking,saksee,saksit,sakjules,saktan}/`, `docs/metrics-snapshot.json`

**Interfaces:**
- Consumes: `passthrough_options`, `OutputContext`, `_runner.run_subprocess(..., quiet=..., no_color=...)`.
- Produces: Complete `-q`/`--no-color` coverage on all passthrough/server commands, authoritative `docs/cli-output-contract.md`, and an AST/Click introspection test guaranteeing **zero** `--json` commands bypass `@output_options`.

- [ ] **Step 1: Write the failing exhaustiveness test in `tests/test_cli_output_exhaustiveness.py`**

```python
from __future__ import annotations

import click

from sakthai.cli import main


def _walk_leaf_commands(cmd: click.Command, prefix: str = "") -> list[tuple[str, click.Command]]:
    name = f"{prefix} {cmd.name}".strip() if prefix else "sak"
    if isinstance(cmd, click.Group):
        ctx = click.Context(cmd)
        out: list[tuple[str, click.Command]] = []
        for sub_name in cmd.list_commands(ctx):
            sub = cmd.get_command(ctx, sub_name)
            if sub is not None:
                out.extend(_walk_leaf_commands(sub, name))
        return out
    return [(name, cmd)]


def test_every_json_command_uses_output_options_contract() -> None:
    offenders: list[str] = []
    for full_name, cmd in _walk_leaf_commands(main):
        opts = {o for p in cmd.params if isinstance(p, click.Option) for o in p.opts}
        if "--json" in opts and not {"-q", "--no-color", "--legacy-json"}.issubset(opts):
            offenders.append(full_name)
    assert offenders == [], f"Commands with raw --json bypassing @output_options: {offenders}"


def test_passthrough_and_server_commands_support_quiet_and_no_color() -> None:
    required = {
        "sak repo run",
        "sak dashboard dev",
        "sak dashboard build",
        "sak dashboard test",
        "sak chat",
        "sak web serve",
        "sak gateway serve",
        "sak telegram serve",
        "sak mcp serve",
        "sak train sft",
    }
    by_name = dict(_walk_leaf_commands(main))
    missing = [
        name
        for name in sorted(required)
        if not {"-q", "--no-color"}.issubset(
            {o for p in by_name[name].params if isinstance(p, click.Option) for o in p.opts}
        )
    ]
    assert missing == [], f"Missing -q/--no-color on passthrough/server commands: {missing}"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --locked pytest tests/test_cli_output_exhaustiveness.py -v`
Expected: FAIL on `test_passthrough_and_server_commands_support_quiet_and_no_color`.

- [ ] **Step 3: Apply `@passthrough_options` to passthrough/server commands, write `docs/cli-output-contract.md`, and link from `README.md` and `GEMINI.md`**

Decorate `repo run`, all 5 `dashboard` subcommands, `train sft`, `train openenv {a2a,baselines,grpo,test,verify}`, `chat`, `web serve`, `gateway serve`, `telegram serve`, and `mcp serve` with `@passthrough_options` and forward `quiet=out.quiet, no_color=out.no_color` to `_runner` / server startup banners.
Author `docs/cli-output-contract.md` documenting: `sak.cli/v1` JSON schema (`schemas/cli-envelope.schema.json`), exit codes (`0`, `1`, `2`, `3`, `130`), stdout/stderr stream separation, `-q`/`--quiet` behavior, `NO_COLOR`/`FORCE_COLOR`/`--no-color` precedence, and `SAK_JSON_LEGACY=1`/`--legacy-json`. Add a concise contract link and `--json`/`-q`/`--no-color` reference to `README.md` and `GEMINI.md`.

- [ ] **Step 4: Sync 6-persona mirrors, update metrics snapshot, and run full verification gate**

Run:
```bash
make sync-personas
make readme-metrics
uv run --locked python scripts/gen_readme_metrics.py --check
uv run --locked ruff check personas/sakthai tests
uv run --locked ruff format --check personas/sakthai tests
uv run --locked mypy
uv run --locked bandit -c pyproject.toml -r personas/sakthai
uv run --locked pytest --cov=sakthai --cov-fail-under=96 tests/
```
Expected: All commands exit `0`, coverage ≥ 96.0000%, `test_cli_output_exhaustiveness.py` and `test_persona_package_parity.py` pass.

- [ ] **Step 5: Mark F6.2, F6.3, and F6.4 complete in `PLAN.md` and commit**

```bash
git add personas/ docs/cli-output-contract.md docs/metrics-snapshot.json README.md GEMINI.md PLAN.md tests/test_cli_output_exhaustiveness.py
git commit -m "feat(cli): add passthrough/server flags, output contract docs, and exhaustiveness tests (F6.4)"
```
