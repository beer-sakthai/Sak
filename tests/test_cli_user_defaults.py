"""`run` and `chat` use the provider/model `sak setup` saved, below flags and env vars."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import sakthai.cli.chat as chat_cli
from sakthai import user_config
from sakthai.cli import main


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def no_env_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_PROVIDER", raising=False)
    monkeypatch.delenv("SAKTHAI_MODEL", raising=False)


def _chat_pair(runner: CliRunner, monkeypatch: pytest.MonkeyPatch, *args: str) -> tuple[Any, Any]:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(chat_cli, "run_chat", lambda **kw: captured.update(kw))
    result = runner.invoke(main, ["chat", "--ui", "inline", "--no-mcp", *args])
    assert result.exit_code == 0, result.output
    return captured["provider"], captured["model"]


def test_run_dry_run_uses_saved_defaults(
    runner: CliRunner, sakthai_home: Path, no_env_defaults: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai")
    user_config.write_defaults("openai", "gpt-test")
    result = runner.invoke(main, ["run", "hi", "--dry-run", "--no-mcp"])
    assert "[dry-run] provider:    openai" in result.output
    assert "[dry-run] model:       gpt-test" in result.output


def test_run_flag_beats_saved_defaults(
    runner: CliRunner, sakthai_home: Path, no_env_defaults: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    user_config.write_defaults("openai", "gpt-test")
    result = runner.invoke(main, ["run", "hi", "--dry-run", "--no-mcp", "--model", "claude-x"])
    assert "[dry-run] model:       claude-x" in result.output


def test_chat_uses_saved_defaults_over_persona(
    runner: CliRunner, sakthai_home: Path, no_env_defaults: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_config.write_defaults("anthropic", "claude-test")
    assert _chat_pair(runner, monkeypatch) == ("anthropic", "claude-test")


def test_chat_env_vars_beat_saved_defaults(
    runner: CliRunner, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_config.write_defaults("anthropic", "claude-test")
    monkeypatch.setenv("SAKTHAI_PROVIDER", "openai")
    monkeypatch.setenv("SAKTHAI_MODEL", "gpt-env")
    assert _chat_pair(runner, monkeypatch) == ("openai", "gpt-env")


def test_chat_flags_beat_saved_defaults(
    runner: CliRunner, sakthai_home: Path, no_env_defaults: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_config.write_defaults("anthropic", "claude-test")
    pair = _chat_pair(runner, monkeypatch, "--provider", "ollama", "--model", "qwen")
    assert pair == ("ollama", "qwen")


def test_chat_without_saved_defaults_keeps_persona_pair(
    runner: CliRunner, sakthai_home: Path, no_env_defaults: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sakthai import config

    assert _chat_pair(runner, monkeypatch) == config.persona_model_defaults("sakthai")


def test_chat_half_saved_pair_keeps_persona_pair(
    runner: CliRunner, sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provider without a model (or vice versa) is not a usable pair."""
    from sakthai import config

    monkeypatch.setenv("SAKTHAI_PROVIDER", "openai")
    monkeypatch.delenv("SAKTHAI_MODEL", raising=False)
    assert _chat_pair(runner, monkeypatch) == config.persona_model_defaults("sakthai")
