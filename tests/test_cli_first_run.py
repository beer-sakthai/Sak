"""Every `sak` run loads ~/.sakthai/.env; the first bare `sak` opens `sak setup`."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import click
import pytest
from click.testing import CliRunner

import sakthai.cli as cli_module
import sakthai.cli.chat as chat_cli
import sakthai.cli.onboard as onboard
from sakthai import user_config
from sakthai.cli import main

_PROBE = "SAK_FIRST_RUN_PROBE"


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def probe_env(sakthai_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A `.env` that sets the probe variable; the variable is unset afterwards."""
    monkeypatch.setenv(_PROBE, "")
    monkeypatch.delenv(_PROBE)
    (sakthai_home / ".env").write_text(f"{_PROBE}=loaded\n", encoding="utf-8")


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace setup and chat with recorders; bare `sak` thinks it is in a terminal."""
    order: list[str] = []

    def _setup(*args: Any, **kwargs: Any) -> None:
        order.append("setup")
        user_config.write_defaults("ollama", "sakthai")

    def _chat(*args: Any, **kwargs: Any) -> None:
        order.append("chat")

    monkeypatch.setattr(cli_module, "_is_interactive", lambda: True)
    monkeypatch.setattr(onboard, "setup", _setup)
    monkeypatch.setattr(chat_cli, "chat", _chat)
    return order


def test_env_file_loaded_before_subcommand(runner: CliRunner, probe_env: None) -> None:
    result = runner.invoke(main, ["tools"])
    assert result.exit_code == 0, result.output
    assert os.environ.get(_PROBE) == "loaded"


def test_help_and_version_do_not_load_env(runner: CliRunner, probe_env: None) -> None:
    assert runner.invoke(main, ["--version"]).exit_code == 0
    assert runner.invoke(main, ["--help"]).exit_code == 0
    assert _PROBE not in os.environ


def test_first_bare_sak_runs_setup_then_chat(
    runner: CliRunner, sakthai_home: Path, calls: list[str]
) -> None:
    result = runner.invoke(main, [])
    assert result.exit_code == 0, result.output
    assert calls == ["setup", "chat"]


def test_configured_bare_sak_goes_straight_to_chat(
    runner: CliRunner, sakthai_home: Path, calls: list[str]
) -> None:
    user_config.write_defaults("anthropic", "claude-test")
    result = runner.invoke(main, [])
    assert result.exit_code == 0, result.output
    assert calls == ["chat"]


def test_aborted_setup_does_not_open_chat(
    runner: CliRunner, sakthai_home: Path, calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _abort(*args: Any, **kwargs: Any) -> None:
        calls.append("setup")
        raise click.Abort()

    monkeypatch.setattr(onboard, "setup", _abort)
    result = runner.invoke(main, [])
    assert result.exit_code != 0
    assert calls == ["setup"]


def test_non_interactive_bare_sak_never_runs_setup(
    runner: CliRunner, sakthai_home: Path, calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_module, "_is_interactive", lambda: False)
    result = runner.invoke(main, [])
    assert result.exit_code == 0
    assert calls == []
    assert "Usage:" in result.output


def test_first_run_never_mentions_the_deprecated_command(
    runner: CliRunner, sakthai_home: Path, calls: list[str]
) -> None:
    result = runner.invoke(main, [], prog_name="sak")
    assert "Welcome to Sak" in result.output
    assert "sak doctor --fix" in result.output
    assert "deprecated" not in result.output
    assert "sak setup" not in result.output


def test_declined_wizard_and_status_point_at_doctor_fix(
    runner: CliRunner, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(onboard, "_checker", lambda *_a: "no connection")
    declined = runner.invoke(main, ["doctor", "--fix"], input="ollama\n\nn\nn\n", prog_name="sak")
    assert "Run `sak doctor --fix` when ready." in declined.output
    assert "sak setup" not in declined.output

    import sakthai.cli.system as system

    env = system.check_env()
    monkeypatch.setattr(system, "check_env", lambda: {**env, "ready": False})
    status = runner.invoke(main, ["status"], prog_name="sak")
    assert "run `sak doctor --fix`" in status.output
