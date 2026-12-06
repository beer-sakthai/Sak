"""CLI and provider wiring tests for `sak auth`, `sak login`, `sak logout`, `codex`, and `opencode`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from click.testing import CliRunner

import sakthai.cli.onboard as onboard
from sakthai import oauth, user_config
from sakthai.agent.chat import slash_result
from sakthai.agent.loop import preflight, resolve_run_model, run_agent
from sakthai.agent.providers import AgentError, build_client, detect_provider
from sakthai.cli import main


@pytest.fixture(autouse=True)
def _clean_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "CODEX_API_BASE",
        "CODEX_ACCOUNT_ID",
        "OPENCODE_API_KEY",
        "SAKTHAI_OPENCODE_API_BASE",
        "HF_TOKEN",
        "SAKTHAI_GATEWAY_URL",
        "SAKTHAI_GATEWAY_API_KEY",
        "OLLAMA_HOST",
        "SAKTHAI_PROVIDER",
        "SAKTHAI_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)
    for sub, env_var in (
        ("claude", "CLAUDE_CONFIG_DIR"),
        ("gemini", "GEMINI_HOME"),
        ("codex", "CODEX_HOME"),
        ("opencode", "OPENCODE_DATA_DIR"),
        ("hf", "HF_HOME"),
        ("copilot", "COPILOT_CONFIG_DIR"),
    ):
        p = tmp_path / sub
        p.mkdir()
        monkeypatch.setenv(env_var, str(p))


def test_cli_login_token_set_default_and_logout(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    res = runner.invoke(
        main,
        ["login", "codex", "--method", "token", "--token", "codex-cli-tok-999", "--set-default"],
    )
    assert res.exit_code == 0, res.output
    assert "Signed in to codex" in res.output
    assert "codex-cli-tok-999" not in res.output
    assert user_config.read_defaults() == ("codex", "codex-mini-latest")

    # JSON login & auth status
    res_json = runner.invoke(
        main,
        ["auth", "login", "opencode", "--token", "oc-cli-tok-999", "--json"],
    )
    assert res_json.exit_code == 0, res_json.output
    data = json.loads(res_json.output)
    assert data["ok"] is True
    assert data["data"]["provider"] == "opencode"
    assert "oc-cli-tok-999" not in res_json.output

    res_status = runner.invoke(main, ["auth", "status", "--json"])
    assert res_status.exit_code == 0, res_status.output
    status_data = json.loads(res_status.output)["data"]
    by_prov = {row["provider"]: row for row in status_data["providers"]}
    assert by_prov["codex"]["authenticated"] is True
    assert by_prov["opencode"]["authenticated"] is True

    res_list = runner.invoke(main, ["auth", "list"])
    assert res_list.exit_code == 0, res_list.output
    assert "codex" in res_list.output
    assert "opencode" in res_list.output

    # Logout one, then all
    res_out1 = runner.invoke(main, ["logout", "codex", "--json"])
    assert res_out1.exit_code == 0, res_out1.output
    assert json.loads(res_out1.output)["data"]["removed"] is True

    res_out_all = runner.invoke(main, ["auth", "logout", "--all", "--json"])
    assert res_out_all.exit_code == 0, res_out_all.output
    assert json.loads(res_out_all.output)["data"]["cleared"] == 1


def test_cli_login_interactive_menu_and_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    res_missing = runner.invoke(main, ["login", "--json"])
    assert res_missing.exit_code == 2
    assert json.loads(res_missing.output)["error"]["code"] == "USAGE_ERROR"

    monkeypatch.setattr(
        "sakthai.cli.auth_cli.login_provider",
        lambda provider, **_kw: {"source": f"{provider}_cli", "auth_type": "oauth"},
    )
    res_menu = runner.invoke(main, ["login"], input="4\n")
    assert res_menu.exit_code == 0, res_menu.output
    assert "Signed in to opencode" in res_menu.output


def test_cli_auth_refresh_and_logout_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    res_err = runner.invoke(main, ["logout"])
    assert res_err.exit_code == 2

    oauth.save_oauth_credential("codex", "old", refresh_token="ref-123")

    def _fake_post(url: str, **kwargs: Any) -> Any:
        m = MagicMock()
        m.raise_for_status.return_value = None
        m.json.return_value = {"access_token": "refreshed-tok", "expires_in": 3600}
        return m

    monkeypatch.setattr(httpx, "post", _fake_post)
    res_ref = runner.invoke(
        main,
        ["auth", "refresh", "codex", "--token-url", "https://auth.example/token", "--json"],
    )
    assert res_ref.exit_code == 0, res_ref.output
    assert json.loads(res_ref.output)["data"]["source"] == "oauth_refresh"


def test_setup_wizard_supports_codex_and_oauth_keyword(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(onboard, "_checker", lambda provider, model: None)
    calls: list[str] = []

    def _fake_login(provider: str, **_kw: Any) -> dict[str, Any]:
        calls.append(provider)
        oauth.save_oauth_credential(provider, "oauth-wizard-tok")
        return {"access_token": "oauth-wizard-tok"}

    monkeypatch.setattr(oauth, "login_provider", _fake_login)
    result = CliRunner().invoke(main, ["setup"], input="7\noauth\n\n")
    assert result.exit_code == 0, result.output
    assert calls == ["codex"]
    assert user_config.read_defaults() == ("codex", "codex-mini-latest")


def test_doctor_and_repl_auth_slash_commands() -> None:
    oauth.save_oauth_credential("codex", "codex-doc-tok")
    oauth.save_oauth_credential("opencode", "oc-doc-tok")

    res = CliRunner().invoke(main, ["doctor"])
    assert res.exit_code == 0, res.output
    assert "Codex CLI" in res.output
    assert "OpenCode" in res.output

    handled, goal, renderables = slash_result("/auth", persona="sakthai", goal=None, store=None)
    assert handled is True
    assert goal is None
    assert len(renderables) == 1

    handled2, _, renderables2 = slash_result("/login", persona="sakthai", goal=None, store=None)
    assert handled2 is True
    assert len(renderables2) == 1


def test_codex_and_opencode_provider_detection_and_run_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert detect_provider(None, "codex/gpt-5") == "codex"
    assert detect_provider(None, "opencode/deepseek-v4-flash") == "opencode"

    oauth.save_oauth_credential("codex", "tok-codex", account_id="acct-header-1")
    client_codex = build_client("openai-codex", None)
    assert isinstance(client_codex, httpx.Client)
    assert client_codex.headers["Authorization"] == "Bearer tok-codex"
    assert client_codex.headers["ChatGPT-Account-Id"] == "acct-header-1"
    client_codex.close()

    oauth.save_oauth_credential("opencode", "tok-oc")
    client_oc = build_client("opencode-go", None)
    assert isinstance(client_oc, httpx.Client)
    assert client_oc.headers["Authorization"] == "Bearer tok-oc"
    client_oc.close()

    # Dry-run preflight works with aliases
    res_dry = CliRunner().invoke(
        main, ["run", "hello", "--provider", "codex", "--dry-run", "--no-mcp"]
    )
    assert res_dry.exit_code == 0, res_dry.output
    assert "[dry-run] provider:    codex" in res_dry.output
    assert "[dry-run] runnable:    yes" in res_dry.output

    # Model resolution strips prefix and resolves defaults
    assert resolve_run_model(model=None, provider="codex", ollama_probe=lambda: None) == (
        "codex",
        "codex-mini-latest",
    )
    assert resolve_run_model(model=None, provider="opencode", ollama_probe=lambda: None) == (
        "opencode",
        "deepseek-v4-flash",
    )
    pf = preflight(provider="opencode-go", model="opencode/glm-5", tools=())
    assert pf["provider"] == "opencode"
    assert pf["model"] == "glm-5"
    assert pf["runnable"] is True

    # End-to-end mocked HTTP call through run_agent for codex & opencode
    def _mock_transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok-from-codex"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 2},
            },
        )

    transport_client = httpx.Client(
        transport=httpx.MockTransport(_mock_transport), base_url="https://api.openai.com/v1"
    )
    result = run_agent(
        "say hi",
        provider="codex",
        model="codex/gpt-5",
        client=transport_client,
        tools=(),
        stateless=True,
    )
    assert result.text == "ok-from-codex"
    transport_client.close()

    # Missing creds surface as AgentError
    oauth.clear_oauth_store()
    with pytest.raises(AgentError, match="No Codex credentials found"):
        build_client("codex", None)
    with pytest.raises(AgentError, match="No OpenCode credentials found"):
        build_client("opencode", None)


def test_cli_auth_human_output_and_error_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()

    # Interactive prompt picking by alias name ("claude") + non-chat --set-default warning (copilot)
    monkeypatch.setattr(
        "sakthai.cli.auth_cli.login_provider",
        lambda provider, **_kw: {"source": f"{provider}_cli", "auth_type": "oauth"},
    )
    res_alias = runner.invoke(main, ["login"], input="claude\n")
    assert res_alias.exit_code == 0, res_alias.output
    assert "Signed in to anthropic" in res_alias.output

    res_copilot = runner.invoke(
        main, ["login", "copilot", "--token", "ghu-tok-123", "--set-default"]
    )
    assert res_copilot.exit_code == 0, res_copilot.output
    assert "no default chat model" in res_copilot.output

    # AuthError propagation during login and refresh
    monkeypatch.setattr(
        "sakthai.cli.auth_cli.login_provider",
        lambda *_a, **_kw: (_ for _ in ()).throw(oauth.AuthError("bad login")),
    )
    res_fail = runner.invoke(main, ["login", "codex"])
    assert res_fail.exit_code == 1
    assert "bad login" in res_fail.output

    res_ref_fail = runner.invoke(
        main, ["auth", "refresh", "codex", "--token-url", "https://auth.example/tok"]
    )
    assert res_ref_fail.exit_code == 1

    # Human-mode refresh success
    oauth.save_oauth_credential("codex", "old", refresh_token="ref-1")
    ok_resp = MagicMock()
    ok_resp.raise_for_status.return_value = None
    ok_resp.json.return_value = {"access_token": "new-human-tok"}
    monkeypatch.setattr(httpx, "post", lambda *_a, **_kw: ok_resp)
    res_ref_ok = runner.invoke(
        main, ["auth", "refresh", "codex", "--token-url", "https://auth.example/tok"]
    )
    assert res_ref_ok.exit_code == 0, res_ref_ok.output
    assert "Refreshed OAuth token" in res_ref_ok.output

    # Human-mode logout (found, not found, --all)
    res_out_hit = runner.invoke(main, ["logout", "codex"])
    assert res_out_hit.exit_code == 0
    assert "Removed saved OAuth" in res_out_hit.output

    res_out_miss = runner.invoke(main, ["logout", "codex"])
    assert res_out_miss.exit_code == 0
    assert "No saved OAuth" in res_out_miss.output

    res_out_all = runner.invoke(main, ["logout", "--all"])
    assert res_out_all.exit_code == 0
    assert "Cleared" in res_out_all.output
