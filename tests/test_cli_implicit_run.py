"""Tests for implicit-run gating, SAK_NO_IMPLICIT_RUN opt-out, and unknown flags."""

from __future__ import annotations

import json
import subprocess
import sys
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


def test_single_unknown_word_without_match_fails_with_usage_error() -> None:
    res = CliRunner().invoke(main, ["zzzznotacmd"], prog_name="sak")
    assert res.exit_code == 2
    assert "No such command 'zzzznotacmd'" in res.output
    assert 'sak run "zzzznotacmd"' in res.output


def test_single_unknown_flag_fails_without_importing_agent_module() -> None:
    probe = (
        "import json, sys; from sakthai.cli import main; "
        "code = None\n"
        "try:\n"
        "    main(['--unknown-flag'], prog_name='sak')\n"
        "except SystemExit as exc:\n"
        "    code = exc.code\n"
        "print(json.dumps({'code': code, 'agent_loaded': 'sakthai.cli.agent' in sys.modules}))"
    )
    proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["code"] == 2
    assert data["agent_loaded"] is False
    assert "No such option" in proc.stderr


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


@pytest.mark.parametrize("env_val", ["1", "true", "YES"])
def test_sak_no_implicit_run_opt_out_blocks_fallthrough(
    monkeypatch: pytest.MonkeyPatch, env_val: str
) -> None:
    monkeypatch.setenv("SAK_NO_IMPLICIT_RUN", env_val)
    res_multi = CliRunner().invoke(main, ["explain", "the", "repo"], prog_name="sak")
    res_quoted = CliRunner().invoke(main, ["explain the repo"], prog_name="sak")
    res_opt = CliRunner().invoke(main, ["--persona", "sakjules", "check", "ci"], prog_name="sak")
    assert res_multi.exit_code == 2 and "No such command 'explain'" in res_multi.output
    assert res_quoted.exit_code == 2 and "No such command 'explain the repo'" in res_quoted.output
    assert res_opt.exit_code == 2 and "No such option" in res_opt.output


def test_sak_no_implicit_run_still_allows_explicit_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[str] = []

    def _fake_run(task: str, **_kw: Any) -> Any:
        captured.append(task)
        m = MagicMock()
        m.text = "explicit ok"
        return m

    monkeypatch.setenv("SAK_NO_IMPLICIT_RUN", "1")
    monkeypatch.setattr("sakthai.cli.agent.run_agent", _fake_run)
    res = CliRunner().invoke(main, ["run", "explain", "the", "repo", "--no-mcp"])
    assert res.exit_code == 0
    assert captured == ["explain the repo"]


def test_implicit_run_accepts_double_dash_and_attached_short_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str | None]] = []

    def _fake_run(task: str, **kwargs: Any) -> Any:
        calls.append((task, kwargs.get("provider")))
        m = MagicMock()
        m.text = "ok"
        return m

    monkeypatch.setattr("sakthai.cli.agent.run_agent", _fake_run)
    r1 = CliRunner().invoke(main, ["--", "explain the repo"], prog_name="sak")
    r2 = CliRunner().invoke(main, ["--", "-starts-with-dash"], prog_name="sak")
    r3 = CliRunner().invoke(main, ["-pollama", "explain the repo", "--no-mcp"], prog_name="sak")
    assert r1.exit_code == 0, r1.output
    assert r2.exit_code == 0, r2.output
    assert r3.exit_code == 0, r3.output
    r4 = CliRunner().invoke(main, ["-v", "--", "-dash-after-flag"], prog_name="sak")
    assert r4.exit_code == 0, r4.output
    assert calls == [
        ("explain the repo", calls[0][1]),
        ("-starts-with-dash", calls[1][1]),
        ("explain the repo", "ollama"),
        ("-dash-after-flag", calls[3][1]),
    ]

    # Lone -- does not dispatch to run; option-only args and unknown flags fail with usage error.
    r_lone_dd = CliRunner().invoke(main, ["--"], prog_name="sak")
    assert r_lone_dd.exit_code == 0
    assert len(calls) == 4
    assert CliRunner().invoke(main, ["-pollama"], prog_name="sak").exit_code == 2
    assert CliRunner().invoke(main, ["-v", "--no-mcp"], prog_name="sak").exit_code == 2
    r_bad = CliRunner().invoke(main, ["--bogus", "explain the repo"], prog_name="sak")
    assert r_bad.exit_code == 2
    assert "No such option" in r_bad.output
