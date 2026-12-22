"""`sak setup`: the provider → key → model wizard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import sakthai.cli.onboard as onboard
from sakthai import user_config
from sakthai.agent.loop import resolve_run_model
from sakthai.cli import main

_CREDENTIAL_VARS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_API_BASE",
    "OLLAMA_HOST",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "HF_TOKEN",
    "SAKTHAI_GATEWAY_URL",
    "SAKTHAI_GATEWAY_API_KEY",
    "SAKTHAI_PROVIDER",
    "SAKTHAI_MODEL",
)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture(autouse=True)
def clean_env(sakthai_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No credentials, and whatever the wizard sets is undone after the test."""
    for var in _CREDENTIAL_VARS:
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("GEMINI_HOME", str(tmp_path / "gemini"))


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Record each model check; every check passes."""
    calls: list[tuple[str, str]] = []

    def _check(provider: str, model: str) -> str | None:
        calls.append((provider, model))
        return None

    monkeypatch.setattr(onboard, "_checker", _check)
    return calls


def _failing_then(monkeypatch: pytest.MonkeyPatch, *results: str | None) -> None:
    queue = list(results)
    monkeypatch.setattr(onboard, "_checker", lambda provider, model: queue.pop(0))


def _env_file() -> Path:
    return user_config.env_path()


def test_setup_anthropic_new_key_saves_both_files(
    runner: CliRunner, checks: list[tuple[str, str]]
) -> None:
    result = runner.invoke(main, ["setup"], input="1\nsk-ant-xyz\n\n")
    assert result.exit_code == 0, result.output
    default_model = resolve_run_model(model=None, provider="anthropic")[1]
    assert user_config.read_defaults() == ("anthropic", default_model)
    assert user_config.parse_env(_env_file().read_text())["ANTHROPIC_API_KEY"] == "sk-ant-xyz"
    assert checks == [("anthropic", default_model)]
    assert "Ready" in result.output
    assert "sk-ant-xyz" not in result.output


def test_setup_reuses_found_key_without_writing_it(
    runner: CliRunner, checks: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-shell")
    result = runner.invoke(main, ["setup"], input="\n\n\n")
    assert result.exit_code == 0, result.output
    assert "key found" in result.output
    assert user_config.read_defaults()[0] == "anthropic"
    assert not _env_file().exists()


def test_setup_ollama_by_name_needs_no_key(
    runner: CliRunner, checks: list[tuple[str, str]]
) -> None:
    result = runner.invoke(main, ["setup"], input="ollama\n\n")
    assert result.exit_code == 0, result.output
    assert user_config.read_defaults() == resolve_run_model(model=None, provider="ollama")
    assert not _env_file().exists()


def test_setup_gateway_prompts_url_and_optional_key(
    runner: CliRunner, checks: list[tuple[str, str]]
) -> None:
    result = runner.invoke(
        main, ["setup"], input="6\nhttps://gw.example/v1\ngw-key-123\nmy-model\n"
    )
    assert result.exit_code == 0, result.output
    saved = user_config.parse_env(_env_file().read_text())
    assert saved == {
        "SAKTHAI_GATEWAY_URL": "https://gw.example/v1",
        "SAKTHAI_GATEWAY_API_KEY": "gw-key-123",
    }
    assert user_config.read_defaults() == ("gateway", "my-model")


def test_setup_gateway_key_is_optional(runner: CliRunner, checks: list[tuple[str, str]]) -> None:
    result = runner.invoke(main, ["setup"], input="6\nhttps://gw.example/v1\n\nm\n")
    assert result.exit_code == 0, result.output
    assert user_config.parse_env(_env_file().read_text()) == {
        "SAKTHAI_GATEWAY_URL": "https://gw.example/v1"
    }


def test_setup_rerun_defaults_to_saved_values(
    runner: CliRunner, checks: list[tuple[str, str]]
) -> None:
    first = runner.invoke(main, ["setup"], input="4\nhf_abc\norg/m\n")
    assert first.exit_code == 0, first.output
    second = runner.invoke(main, ["setup"], input="\n\n\n")
    assert second.exit_code == 0, second.output
    assert user_config.read_defaults() == ("huggingface", "org/m")
    assert _env_file().read_text().count("HF_TOKEN=") == 1


def test_setup_declined_found_key_warns_when_shell_value_wins(
    runner: CliRunner, checks: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-old")
    result = runner.invoke(main, ["setup"], input="1\nn\nsk-ant-new\n\n")
    assert result.exit_code == 0, result.output
    assert user_config.parse_env(_env_file().read_text())["ANTHROPIC_API_KEY"] == "sk-ant-new"
    assert "exported in your shell" in result.output


def test_setup_failed_check_retry_then_success(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    _failing_then(monkeypatch, "401 bad key", None)
    result = runner.invoke(main, ["setup"], input="1\nsk-bad\n\ny\n1\nsk-good\n\n")
    assert result.exit_code == 0, result.output
    assert "401 bad key" in result.output
    assert user_config.parse_env(_env_file().read_text()) == {"ANTHROPIC_API_KEY": "sk-good"}


def test_setup_failed_check_save_anyway(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    _failing_then(monkeypatch, "connection refused")
    result = runner.invoke(main, ["setup"], input="5\n\nn\ny\n")
    assert result.exit_code == 0, result.output
    assert "connection refused" in result.output
    assert user_config.read_defaults()[0] == "ollama"


def test_setup_failed_check_abort_saves_nothing(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    _failing_then(monkeypatch, "401 bad key")
    result = runner.invoke(main, ["setup"], input="1\nsk-x\n\nn\nn\n")
    assert result.exit_code == 1
    assert "Nothing saved" in result.output
    assert not user_config.config_path().exists()
    assert not _env_file().exists()
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_setup_end_of_input_aborts_without_saving(
    runner: CliRunner, checks: list[tuple[str, str]]
) -> None:
    result = runner.invoke(main, ["setup"], input="")
    assert result.exit_code != 0
    assert not user_config.config_path().exists()


@pytest.mark.parametrize("prog", ["sak", "sakthai"])
def test_setup_hint_matches_prog_name(
    runner: CliRunner, checks: list[tuple[str, str]], prog: str
) -> None:
    result = runner.invoke(main, ["setup"], input="5\n\n", prog_name=prog)
    assert result.exit_code == 0, result.output
    assert f"Start chatting: {prog}" in result.output


def test_check_model_success_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def _fake_run_agent(task: str, **kwargs: Any) -> None:
        captured.update(kwargs, task=task)

    monkeypatch.setattr("sakthai.agent.loop.run_agent", _fake_run_agent)
    assert onboard.check_model("anthropic", "claude-test") is None
    assert captured["provider"] == "anthropic"
    assert captured["model"] == "claude-test"
    assert [t.name for t in captured["tools"]] == ["recall"]
    assert captured["stateless"] is True


def test_check_model_keeps_provider_logging_quiet(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The wizard prints the failure once; the provider's own error log stays out."""
    import logging

    def _fail(task: str, **kwargs: Any) -> None:
        logging.getLogger("sakthai.agent.providers.anthropic_provider").error("API call failed")
        raise RuntimeError("API call failed")

    monkeypatch.setattr("sakthai.agent.loop.run_agent", _fail)
    with caplog.at_level(logging.DEBUG):
        assert onboard.check_model("anthropic", "claude-test") == "API call failed"
        logging.getLogger("sakthai").error("after")
    messages = [r.getMessage() for r in caplog.records]
    assert "API call failed" not in messages
    assert "after" in messages  # logging is back on once the check is done


def test_check_model_reports_redacted_error(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-ant-secret-1234567890"
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)

    def _fail(task: str, **kwargs: Any) -> None:
        raise RuntimeError(f"401 invalid x-api-key {secret}")

    monkeypatch.setattr("sakthai.agent.loop.run_agent", _fail)
    message = onboard.check_model("anthropic", "claude-test")
    assert message is not None
    assert "401 invalid" in message
    assert secret not in message


def test_ask_credentials_url_only_provider_skips_key_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = onboard.ProviderSpec("custom", "Custom", key_var=None, url_var="CUSTOM_URL")
    monkeypatch.delenv("CUSTOM_URL", raising=False)
    monkeypatch.setattr("click.prompt", lambda *_a, **_kw: "http://127.0.0.1:9999")
    assert onboard._ask_credentials(spec) == {"CUSTOM_URL": "http://127.0.0.1:9999"}


def test_restore_oauth_store_unreadable_existing_file_is_noop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store_file = tmp_path / "oauth.json"
    store_file.write_text('{"keep": true}', encoding="utf-8")
    monkeypatch.setattr("sakthai.oauth.oauth_store_path", lambda: store_file)
    onboard._restore_oauth_store((True, None))
    assert store_file.read_text(encoding="utf-8") == '{"keep": true}'
