"""Tests for cost-safe model resolution in ``sak run`` and ``agent.loop``."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from click.testing import CliRunner

from sakthai.agent.loop import (
    DEFAULT_HUGGINGFACE_MODEL,
    DEFAULT_SAFE_ANTHROPIC_MODEL,
    preflight,
    probe_local_ollama,
    resolve_run_model,
)
from sakthai.cli import main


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
    monkeypatch.setattr("sakthai.agent.loop.gemini_credential_source", lambda: None)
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
        config_defaults=("google", "gemini-4-hydrogen"),
        ollama_probe=lambda: ["sakthai"],
    )
    assert model == "claude-opus-4-8"
    assert provider == "anthropic"


def test_config_defaults_beats_persona_ollama_and_cloud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    provider, model = resolve_run_model(
        model=None,
        provider=None,
        persona="sakking",
        config_defaults=("google", "gemini-4-hydrogen"),
        ollama_probe=lambda: ["sakthai"],
    )
    assert (provider, model) == ("google", "gemini-4-hydrogen")


def test_persona_config_beats_ollama_and_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("sakthai.agent.loop.gemini_credential_source", lambda: "api_key")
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
    monkeypatch.setattr("sakthai.agent.loop.anthropic_credential_source", lambda: "api_key")
    provider, model = resolve_run_model(
        model=None, provider=None, ollama_probe=lambda: ["sakthai:latest", "llama3"]
    )
    assert (provider, model) == ("ollama", "sakthai")


def test_reachable_ollama_without_sakthai_uses_default_local_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    provider, model = resolve_run_model(
        model=None, provider=None, ollama_probe=lambda: ["qwen2.5-coder:7b"]
    )
    assert (provider, model) == ("ollama", "qwen2.5-coder:7b")


def test_offline_ollama_falls_back_by_credential_priority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("sakthai.agent.loop.gemini_credential_source", lambda: "api_key")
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

    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("sakthai.agent.loop.openai_credential_source", lambda: "env")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "openai",
        "gpt-4o-mini",
    )

    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("sakthai.agent.loop.gateway_credential_source", lambda: "env")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "gateway",
        "gpt-4o-mini",
    )


@pytest.mark.parametrize(
    ("explicit_provider", "expected_model"),
    [
        ("google", "gemini-4-neon"),
        ("anthropic", "claude-haiku-4-5"),
        ("huggingface", DEFAULT_HUGGINGFACE_MODEL),
        ("openai", "gpt-4o-mini"),
        ("gateway", "gpt-4o-mini"),
        ("ollama", "qwen2.5-coder:7b"),
    ],
)
def test_explicit_provider_without_model_picks_safe_provider_default(
    monkeypatch: pytest.MonkeyPatch, explicit_provider: str, expected_model: str
) -> None:
    _clear_provider_env(monkeypatch)
    provider, model = resolve_run_model(
        model=None,
        provider=explicit_provider,
        ollama_probe=lambda: None,
    )
    assert (provider, model) == (explicit_provider, expected_model)


def test_opus_never_chosen_implicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_provider_env(monkeypatch)
    provider, model = resolve_run_model(model=None, provider=None, ollama_probe=lambda: None)
    assert provider == "anthropic"
    assert model == DEFAULT_SAFE_ANTHROPIC_MODEL
    assert "opus" not in model.lower()


def test_probe_local_ollama_returns_models_and_handles_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _timeout(*_a: Any, **_kw: Any) -> Any:
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(httpx, "get", _timeout)
    assert probe_local_ollama("http://127.0.0.1:11434", timeout=0.05) is None

    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"models": [{"name": "sakthai:latest"}, {"name": "llama3"}]}
    monkeypatch.setattr(httpx, "get", lambda *_a, **_kw: ok_resp)
    assert probe_local_ollama("http://127.0.0.1:11434/") == ["sakthai:latest", "llama3"]

    bad_resp = MagicMock()
    bad_resp.status_code = 500
    monkeypatch.setattr(httpx, "get", lambda *_a, **_kw: bad_resp)
    assert probe_local_ollama("http://127.0.0.1:11434") is None

    malformed = MagicMock()
    malformed.status_code = 200
    malformed.json.return_value = {"models": "not-a-list"}
    monkeypatch.setattr(httpx, "get", lambda *_a, **_kw: malformed)
    assert probe_local_ollama("http://127.0.0.1:11434") is None

    assert probe_local_ollama("ftp://127.0.0.1:11434") is None


def test_cli_run_uses_cost_safe_resolved_model_when_flag_omitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def _fake_run(task: str, **kwargs: Any) -> Any:
        captured.update(kwargs)
        res = MagicMock()
        res.text = "ok"
        return res

    monkeypatch.setattr("sakthai.cli.agent.run_agent", _fake_run)
    monkeypatch.setattr(
        "sakthai.cli.agent.resolve_run_model",
        lambda **_kw: ("google", "gemini-4-hydrogen"),
    )
    res = CliRunner().invoke(main, ["run", "hello world", "--no-mcp"])
    assert res.exit_code == 0
    assert captured["provider"] == "google"
    assert captured["model"] == "gemini-4-hydrogen"


def test_explicit_claude_opus_preserved_in_preflight_with_multi_provider_creds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #1: explicit --model claude-opus-4-8 without --provider must not be hijacked by Gemini/HF."""
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("HF_TOKEN", "test-hf-token")
    monkeypatch.setattr("sakthai.agent.loop.anthropic_credential_source", lambda: "api_key")
    monkeypatch.setattr("sakthai.agent.loop.gemini_credential_source", lambda: "api_key")
    monkeypatch.setattr("sakthai.agent.loop.huggingface_credential_source", lambda: "env")

    provider, model = resolve_run_model(
        model="claude-opus-4-8",
        provider=None,
        persona="saktan",
        ollama_probe=lambda: ["sakthai"],
    )
    assert (provider, model) == ("anthropic", "claude-opus-4-8")
    report = preflight(model=model, provider=provider, tools=())
    assert report["provider"] == "anthropic"
    assert report["model"] == "claude-opus-4-8"

    # Explicit --model claude-sonnet-* also infers anthropic; explicit --provider wins.
    assert resolve_run_model(model="claude-sonnet-4-5", provider=None) == (
        "anthropic",
        "claude-sonnet-4-5",
    )
    assert resolve_run_model(model="claude-opus-4-8", provider="gateway") == (
        "gateway",
        "claude-opus-4-8",
    )


def test_explicit_provider_ignores_foreign_persona_and_config_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #2: --provider anthropic must not pair with a Hugging Face or Google default model."""
    _clear_provider_env(monkeypatch)
    assert resolve_run_model(
        model=None,
        provider="anthropic",
        persona="sakking",
        ollama_probe=lambda: None,
    ) == ("anthropic", DEFAULT_SAFE_ANTHROPIC_MODEL)

    assert resolve_run_model(
        model=None,
        provider="anthropic",
        config_defaults=("google", "gemini-4-neon"),
        ollama_probe=lambda: None,
    ) == ("anthropic", DEFAULT_SAFE_ANTHROPIC_MODEL)

    # Matching explicit provider keeps persona's model.
    assert resolve_run_model(
        model=None,
        provider="huggingface",
        persona="sakking",
        ollama_probe=lambda: None,
    ) == ("huggingface", "Qwen/Qwen3-Coder-30B-A3B-Instruct")

    # Provider-only config_defaults and persona defaults are honored instead of dropped.
    assert resolve_run_model(
        model=None,
        provider=None,
        config_defaults=("google", None),
        ollama_probe=lambda: None,
    ) == ("google", "gemini-4-neon")

    monkeypatch.setattr("sakthai.config.persona_model_defaults", lambda _p: ("google", None))
    assert resolve_run_model(
        model=None,
        provider=None,
        persona="sakking",
        ollama_probe=lambda: None,
    ) == ("google", "gemini-4-neon")


def test_offline_ollama_host_does_not_leak_via_openai_credential_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #3: offline OLLAMA_HOST must not fall through as openai/gpt-4o-mini."""
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:19999")
    monkeypatch.setattr("sakthai.agent.loop.openai_credential_source", lambda: "ollama_host")
    monkeypatch.setattr("sakthai.agent.loop.gateway_credential_source", lambda: "env")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "gateway",
        "gpt-4o-mini",
    )

    monkeypatch.setattr("sakthai.agent.loop.gateway_credential_source", lambda: None)
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "anthropic",
        DEFAULT_SAFE_ANTHROPIC_MODEL,
    )


def test_reachable_ollama_selects_installed_model_when_default_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #4: reachable Ollama without sakthai or qwen2.5-coder:7b must pick an installed tag."""
    _clear_provider_env(monkeypatch)
    assert resolve_run_model(
        model=None, provider=None, ollama_probe=lambda: ["llama3.2:latest"]
    ) == ("ollama", "llama3.2:latest")
    assert resolve_run_model(
        model=None,
        provider=None,
        ollama_probe=lambda: ["llama3.2:latest", "qwen2.5-coder:7b"],
    ) == ("ollama", "qwen2.5-coder:7b")


def test_cli_run_does_not_hit_real_loopback_ollama_in_tests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #5: conftest autouse isolation prevents real loopback HTTP calls during CLI unit tests."""

    def _forbid_http(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("Unexpected real HTTP call to local Ollama in unit test")

    monkeypatch.setattr(httpx, "get", _forbid_http)
    monkeypatch.setattr(
        "sakthai.cli.agent.run_agent",
        lambda *_a, **_kw: MagicMock(text="hermetic"),
    )
    res = CliRunner().invoke(main, ["run", "hello", "--no-mcp"])
    assert res.exit_code == 0
    assert "hermetic" in res.output


def test_gemini_cli_oauth_without_gcp_project_falls_through_to_anthropic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Devin #2: Gemini CLI OAuth without a GCP project must not block working Anthropic creds."""
    _clear_provider_env(monkeypatch)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.setattr("sakthai.agent.loop.gemini_credential_source", lambda: "gemini_cli")
    monkeypatch.setattr("sakthai.agent.loop.anthropic_credential_source", lambda: "api_key")
    monkeypatch.setattr("sakthai.agent.providers.resolve_gcp_project", lambda: None)

    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "anthropic",
        DEFAULT_SAFE_ANTHROPIC_MODEL,
    )

    # With a resolved GCP project, Gemini CLI OAuth is usable and selected.
    monkeypatch.setattr("sakthai.agent.providers.resolve_gcp_project", lambda: "my-gcp-proj")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "google",
        "gemini-4-neon",
    )

    # Explicit --provider google still selects Google even without a project.
    monkeypatch.setattr("sakthai.agent.providers.resolve_gcp_project", lambda: None)
    assert resolve_run_model(model=None, provider="google", ollama_probe=lambda: None) == (
        "google",
        "gemini-4-neon",
    )


def test_persona_model_override_preserves_huggingface_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Devin #3: --persona sakking --model Qwen/... must keep huggingface instead of routing to openai."""
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("HF_TOKEN", "test-hf-token")
    monkeypatch.setattr("sakthai.agent.loop.huggingface_credential_source", lambda: "hf_token")

    captured: dict[str, Any] = {}

    def _fake_run(task: str, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return MagicMock(text="ok")

    monkeypatch.setattr("sakthai.cli.agent.run_agent", _fake_run)
    res = CliRunner().invoke(
        main,
        [
            "run",
            "--persona",
            "sakking",
            "--model",
            "Qwen/Qwen3-Coder-30B-A3B-Instruct",
            "hello",
            "--no-mcp",
        ],
    )
    assert res.exit_code == 0, res.output
    assert captured["provider"] == "huggingface"
    assert captured["model"] == "Qwen/Qwen3-Coder-30B-A3B-Instruct"

    # Unambiguous cross-provider models still override the persona provider.
    assert resolve_run_model(model="gemini-4-neon", provider=None, persona="sakking") == (
        None,
        "gemini-4-neon",
    )
    assert resolve_run_model(model="claude-opus-4-8", provider=None, persona="sakking") == (
        "anthropic",
        "claude-opus-4-8",
    )


def test_openai_provider_default_respects_ollama_host_and_offline_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Devin #4 + Codex #9: --provider openai with OLLAMA_HOST keeps qwen2.5-coder:7b; unreachable OLLAMA_HOST + OPENAI_API_KEY skips openai."""
    _clear_provider_env(monkeypatch)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:19999")

    assert resolve_run_model(model=None, provider="openai", ollama_probe=lambda: None) == (
        "openai",
        "qwen2.5-coder:7b",
    )

    # With an explicit OpenAI base URL, OpenAI no longer targets Ollama.
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    assert resolve_run_model(model=None, provider="openai", ollama_probe=lambda: None) == (
        "openai",
        "gpt-4o-mini",
    )

    # Automatic selection with OPENAI_API_KEY + unreachable OLLAMA_HOST (no base URL) skips openai.
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setattr("sakthai.agent.loop.openai_credential_source", lambda: "openai_api_key")
    monkeypatch.setattr("sakthai.agent.loop.gateway_credential_source", lambda: "gateway_url")
    assert resolve_run_model(model=None, provider=None, ollama_probe=lambda: None) == (
        "gateway",
        "gpt-4o-mini",
    )


def test_reachable_ollama_preserves_non_latest_sakthai_tag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Devin #5 + Codex #10: non-latest sakthai:* tags must be preserved instead of stripped to sakthai."""
    _clear_provider_env(monkeypatch)
    assert resolve_run_model(
        model=None,
        provider=None,
        ollama_probe=lambda: ["sakthai:7b", "llama3.2:latest"],
    ) == ("ollama", "sakthai:7b")

    assert resolve_run_model(
        model=None,
        provider=None,
        ollama_probe=lambda: ["sakthai:custom", "sakthai:latest"],
    ) == ("ollama", "sakthai")
