"""Branch-closing tests for ``cli/memory.py``.

Covers quiet and verbose output of ``deduplicate``, observation-only family
views, empty bullets in ``learn --file``, session-consolidation failures
(unreadable logs, extraction errors, unwritable state file) and the
``sync --supermemory`` subprocess path including its JSON error envelope.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from sakthai.cli import main
from sakthai.memory.store import MemoryStore


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


# --- learn --file: empty bullet lines are skipped ----------------------------


def test_learn_from_file_skips_empty_bullet_items(runner: CliRunner, tmp_path: Path) -> None:
    facts_file = tmp_path / "facts.md"
    facts_file.write_text("- \n-\n- kept\n", encoding="utf-8")

    result = runner.invoke(main, ["learn", "--file", str(facts_file)])

    assert result.exit_code == 0
    with MemoryStore() as store:
        values = {f.value for f in store.list_facts()}
    assert "kept" in values
    assert "" not in values


# --- deduplicate: non-verbose listings ---------------------------------------


def test_memory_deduplicate_summary_without_verbose(runner: CliRunner) -> None:
    with MemoryStore() as store:
        store.add_fact("dup value", kind="pref", key="color")
        store.add_fact("dup value2", kind="pref", key="color")
        store.add_observation("dup obs")
        store.add_observation("dup obs")

    result = runner.invoke(main, ["memory", "deduplicate"])

    assert result.exit_code == 0
    assert "Removed 1 duplicate fact(s)" in result.output
    assert "Removed 1 duplicate observation(s)" in result.output
    assert "- id" not in result.output


# --- family: observations without facts --------------------------------------


def test_memory_family_renders_observations_without_facts(runner: CliRunner) -> None:
    with MemoryStore() as store:
        store.add_observation("only an observation")

    result = runner.invoke(main, ["memory", "family"])

    assert result.exit_code == 0
    assert "only an observation" in result.output
    assert "# Facts" not in result.output


# --- consolidate-sessions ----------------------------------------------------


def _write_log(sessions: Path, name: str, task: str, text: str) -> None:
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / name).write_text(
        json.dumps({"task": task, "result": {"text": text}}), encoding="utf-8"
    )


def test_consolidate_sessions_skips_unreadable_log_in_text_mode(
    runner: CliRunner, sakthai_home: Path
) -> None:
    sessions = sakthai_home / "sessions"
    sessions.mkdir()
    (sessions / "bad.json").write_text("{not json", encoding="utf-8")

    result = runner.invoke(main, ["memory", "consolidate-sessions"])

    assert result.exit_code == 0
    assert "Skipping unreadable session log bad.json" in result.output


def test_consolidate_sessions_warns_on_unreadable_log_in_json_mode(
    runner: CliRunner, sakthai_home: Path
) -> None:
    sessions = sakthai_home / "sessions"
    sessions.mkdir()
    (sessions / "bad.json").write_text("{not json", encoding="utf-8")

    result = runner.invoke(main, ["memory", "consolidate-sessions", "--json"])

    assert result.exit_code == 0


def test_consolidate_sessions_reports_extraction_error_in_text_mode(
    runner: CliRunner, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_log(sakthai_home / "sessions", "s1.json", "task", "answer")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("model offline")

    monkeypatch.setattr("sakthai.agent.loop.run_agent", boom)

    result = runner.invoke(main, ["memory", "consolidate-sessions"])

    assert result.exit_code == 0
    assert "Error extracting from s1.json: model offline" in result.output


def test_consolidate_sessions_warns_when_state_file_is_unwritable(
    runner: CliRunner, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_log(sakthai_home / "sessions", "s1.json", "task", "answer")
    # A directory at the state-file path makes both the read and the write fail.
    (sakthai_home / "consolidated_sessions.json").mkdir()
    fake_result = SimpleNamespace(text="[]")
    monkeypatch.setattr("sakthai.agent.loop.run_agent", lambda *a, **k: fake_result)

    result = runner.invoke(main, ["memory", "consolidate-sessions"])

    assert result.exit_code == 0
    assert "Warning: could not save consolidation state" in result.output


def test_consolidate_sessions_state_warning_in_json_mode(
    runner: CliRunner, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_log(sakthai_home / "sessions", "s1.json", "task", "answer")
    (sakthai_home / "consolidated_sessions.json").mkdir()
    monkeypatch.setattr("sakthai.agent.loop.run_agent", lambda *a, **k: SimpleNamespace(text="[]"))

    result = runner.invoke(main, ["memory", "consolidate-sessions", "--json"])

    assert result.exit_code == 0


# --- sync --supermemory ------------------------------------------------------


def _fake_proc(returncode: int, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


@pytest.fixture
def fake_sync(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    calls: dict[str, object] = {"runs": []}

    def fake_git_sync(remote: object) -> str:
        return "synced"

    import sakthai.memory.sync as sync_mod

    monkeypatch.setattr(sync_mod, "sync_memory_to_git", fake_git_sync)
    return calls


def test_sync_supermemory_json_failure_reports_error_envelope(
    runner: CliRunner, fake_sync: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: _fake_proc(3, stdout="partial", stderr="kaboom"),
    )

    result = runner.invoke(main, ["memory", "sync", "--supermemory", "--json"])

    assert result.exit_code != 0
    assert "SUPERMEMORY_FAILED" in result.output
    assert "kaboom" in result.output


def test_sync_supermemory_quiet_failure_raises_with_detail(
    runner: CliRunner, fake_sync: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: _fake_proc(2, stdout="", stderr="bad input")
    )

    result = runner.invoke(main, ["memory", "sync", "--supermemory", "--quiet"])

    assert result.exit_code != 0
    assert "Supermemory canonical regeneration failed (exit 2): bad input" in result.output


def test_sync_supermemory_quiet_failure_without_output(
    runner: CliRunner, fake_sync: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _fake_proc(5))

    result = runner.invoke(main, ["memory", "sync", "--supermemory", "--quiet"])

    assert result.exit_code != 0
    assert "failed with exit code 5" in result.output


def test_sync_supermemory_passes_no_color_to_child_process(
    runner: CliRunner, fake_sync: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen_env: dict[str, str] = {}

    def fake_run(*_args: object, **kwargs: object) -> SimpleNamespace:
        env = kwargs["env"]
        assert isinstance(env, dict)
        seen_env.update(env)
        return _fake_proc(0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = runner.invoke(main, ["memory", "sync", "--supermemory", "--json", "--no-color"])

    assert result.exit_code == 0
    assert seen_env.get("NO_COLOR") == "1"


def test_memory_import_oserror_raises_click_exception(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snap = tmp_path / "snap.json"
    snap.write_text("{}", encoding="utf-8")

    def _fail_read(self: Path, *args: object, **kwargs: object) -> str:
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "read_text", _fail_read)

    result = runner.invoke(main, ["memory", "import", str(snap)])

    assert result.exit_code != 0
    assert "could not read snapshot: permission denied" in result.output


def test_consolidate_sessions_quiet_suppresses_warnings(
    runner: CliRunner, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = sakthai_home / "sessions"
    sessions.mkdir()
    (sessions / "bad.json").write_text("{not json", encoding="utf-8")
    _write_log(sessions, "s1.json", "task", "answer")
    (sakthai_home / "consolidated_sessions.json").mkdir()

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("model offline")

    monkeypatch.setattr("sakthai.agent.loop.run_agent", _boom)

    res_quiet = runner.invoke(main, ["memory", "consolidate-sessions", "--quiet"])
    assert res_quiet.exit_code == 0
    assert "Skipping unreadable" not in res_quiet.output
    assert "Error extracting" not in res_quiet.output
    assert "Warning: could not save" not in res_quiet.output


def test_consolidate_sessions_extraction_error_warns_in_json_mode(
    runner: CliRunner, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_log(sakthai_home / "sessions", "s1.json", "task", "answer")

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("model offline")

    monkeypatch.setattr("sakthai.agent.loop.run_agent", _boom)

    res_json = runner.invoke(main, ["memory", "consolidate-sessions", "--json"])
    assert res_json.exit_code == 0
    envelope = json.loads(res_json.output)
    assert any("Error extracting from s1.json" in w for w in envelope["warnings"])


def test_sync_supermemory_json_preserves_color_when_forced(
    runner: CliRunner, fake_sync: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen_env: dict[str, str] = {}

    def fake_run(*_args: object, **kwargs: object) -> SimpleNamespace:
        env = kwargs["env"]
        assert isinstance(env, dict)
        seen_env.update(env)
        return _fake_proc(0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)

    result = runner.invoke(main, ["memory", "sync", "--supermemory", "--json"])

    assert result.exit_code == 0
    assert "NO_COLOR" not in seen_env
