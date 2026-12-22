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
from sakthai import __version__, oauth, user_config
from sakthai.agent.chat import slash_result
from sakthai.agent.loop import preflight, resolve_run_model, run_agent
from sakthai.agent.providers import AgentError, build_client, detect_provider, opencode_session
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

    def _mock_menu_login(provider: str, **_kw: Any) -> dict[str, Any]:
        oauth.save_oauth_credential(provider, "menu-tok-123", source=f"{provider}_cli")
        return oauth.get_saved_oauth_entry(provider) or {}

    monkeypatch.setattr("sakthai.cli.auth_cli.login_provider", _mock_menu_login)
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
    # OpenCode Go needs a stable per-conversation session ID and a client identity.
    session_id = client_oc.headers["x-opencode-session"]
    assert session_id
    assert client_oc.headers["User-Agent"] == f"sakthai-agent/{__version__}"
    client_oc.close()
    other = build_client("opencode-go", None)
    assert other.headers["x-opencode-session"] != session_id  # standalone run = new conversation
    other.close()
    with opencode_session("conv-a"):
        first = build_client("opencode-go", None)
        second = build_client("opencode-go", None)
    assert first.headers["x-opencode-session"] == "conv-a"  # stable across turns
    assert second.headers["x-opencode-session"] == "conv-a"
    with opencode_session("conv-b"):
        third = build_client("opencode-go", None)
    assert third.headers["x-opencode-session"] == "conv-b"  # chats never share
    after = build_client("opencode-go", None)
    assert after.headers["x-opencode-session"] not in {"conv-a", "conv-b"}  # scope restored
    for c in (first, second, third, after):
        c.close()
    monkeypatch.setenv("SAKTHAI_OPENCODE_SESSION", "fixed-session")
    pinned = build_client("opencode-go", None)
    assert pinned.headers["x-opencode-session"] == "fixed-session"
    pinned.close()
    monkeypatch.delenv("SAKTHAI_OPENCODE_SESSION")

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


def test_opencode_session_rotation_and_env_override_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/reset and /new re-pin a fresh OpenCode session ID; the env var beats any pin.

    The chat REPL and the TUI rotate the pinned ``x-opencode-session`` by calling
    ``opencode_session()`` with a new ID on /reset and /new. While
    ``SAKTHAI_OPENCODE_SESSION`` is set, that one value overrides every
    per-conversation ID in the process (documented opt-in).
    """
    oauth.save_oauth_credential("opencode", "tok-oc")

    # Re-pinning a new conversation ID (what /reset and /new do) rotates the header.
    with opencode_session("conv-1"):
        first = build_client("opencode-go", None)
    with opencode_session("conv-2"):
        second = build_client("opencode-go", None)
    assert first.headers["x-opencode-session"] == "conv-1"
    assert second.headers["x-opencode-session"] == "conv-2"
    assert first.headers["User-Agent"] == f"sakthai-agent/{__version__}"
    first.close()
    second.close()

    # The env override wins over a pinned per-conversation ID.
    monkeypatch.setenv("SAKTHAI_OPENCODE_SESSION", "fixed-session")
    with opencode_session("conv-pinned"):
        pinned = build_client("opencode-go", None)
    assert pinned.headers["x-opencode-session"] == "fixed-session"
    pinned.close()
    unpinned = build_client("opencode-go", None)
    assert unpinned.headers["x-opencode-session"] == "fixed-session"
    unpinned.close()

    # Once unset, a pinned conversation uses its own ID again.
    monkeypatch.delenv("SAKTHAI_OPENCODE_SESSION")
    with opencode_session("conv-pinned"):
        repinned = build_client("opencode-go", None)
    assert repinned.headers["x-opencode-session"] == "conv-pinned"
    repinned.close()
    fresh = build_client("opencode-go", None)
    assert fresh.headers["x-opencode-session"] not in {"fixed-session", "conv-pinned"}
    fresh.close()


def test_cli_auth_human_output_and_error_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()

    # Interactive prompt picking by alias name ("claude") + non-chat --set-default warning (copilot)
    def _mock_alias_login(provider: str, **_kw: Any) -> dict[str, Any]:
        oauth.save_oauth_credential(provider, "alias-tok-123", source=f"{provider}_cli")
        return oauth.get_saved_oauth_entry(provider) or {}

    monkeypatch.setattr("sakthai.cli.auth_cli.login_provider", _mock_alias_login)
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


def test_codex_chatgpt_responses_backend_and_streaming() -> None:
    from sakthai.agent.providers.openai_provider import call_openai_compat
    from sakthai.agent.tools import Tool

    oauth.save_oauth_credential(
        "codex",
        "chatgpt-sub-tok",
        account_id="acct-sub-9",
        auth_type="chatgpt_oauth",
        source="codex_cli",
    )
    built = build_client("codex", None)
    assert str(built.base_url).rstrip("/") == "https://chatgpt.com/backend-api/codex"
    assert built.headers["ChatGPT-Account-Id"] == "acct-sub-9"
    assert built.headers["OpenAI-Beta"] == "responses=experimental"
    assert built.headers["originator"] == "codex_cli_rs"
    built.close()

    # Streaming SSE Responses API call + tool call conversion
    sse_lines = [
        'data: {"type": "response.output_text.delta", "delta": "Hel"}',
        'data: {"type": "response.output_text.delta", "delta": "lo!"}',
        'data: {"type": "response.output_item.done", "item": {"type": "function_call", "call_id": "fc_1", "name": "echo", "arguments": "{\\"x\\": 1}"}}',
        'data: {"type": "response.completed", "response": {"usage": {"input_tokens": 5, "output_tokens": 3}}}',
        "data: [DONE]",
    ]
    sse_body = "\n".join(sse_lines) + "\n"

    def _sse_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/responses")
        body = json.loads(request.content.decode("utf-8"))
        assert body["store"] is False
        assert body["stream"] is True
        assert body["instructions"] == "sys prompt"
        return httpx.Response(200, text=sse_body, headers={"content-type": "text/event-stream"})

    streamed: list[str] = []
    client = httpx.Client(
        transport=httpx.MockTransport(_sse_handler),
        base_url="https://chatgpt.com/backend-api/codex",
    )
    dummy_tool = Tool(
        name="echo",
        description="Echo",
        input_schema={"type": "object", "properties": {"x": {"type": "integer"}}},
        handler=lambda args, _store: str(args),
    )
    msgs: list[dict[str, Any]] = [
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "thinking"},
                {"type": "tool_use", "id": "fc_0", "name": "echo", "input": {"x": 0}},
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "fc_0", "content": "0"}],
        },
    ]
    resp = call_openai_compat(
        client,
        "codex-mini-latest",
        "sys prompt",
        (dummy_tool,),
        msgs,
        0,
        on_token=streamed.append,
    )
    assert "".join(streamed) == "Hello!"
    assert resp.stop_reason == "tool_use"
    assert any(
        b.type == "tool_use" and b.name == "echo" and b.input == {"x": 1} for b in resp.content
    )
    assert resp.usage == {"input_tokens": 5, "output_tokens": 3}
    client.close()

    # Non-streaming post()-only client against /backend-api/codex
    class _PostOnlyClient:
        base_url = "https://chatgpt.com/backend-api/codex"

        def post(self, path: str, json: dict[str, Any]) -> Any:
            assert path == "/responses"
            assert json["stream"] is False
            m = MagicMock()
            m.raise_for_status.return_value = None
            m.json.return_value = {
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "post-ok"}]}
                ],
                "usage": {"input_tokens": 4, "output_tokens": 2},
            }
            return m

    resp2 = call_openai_compat(
        _PostOnlyClient(),
        "codex-mini-latest",
        "sys",
        (),
        [{"role": "user", "content": "hi"}],
        0,
    )
    assert resp2.stop_reason == "end_turn"
    assert resp2.content[0].text == "post-ok"


def test_chat_provider_selects_cloud_default_and_setup_rolls_back_oauth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sakthai.cli.chat as chat_cli

    captured: list[tuple[str | None, str]] = []
    monkeypatch.setattr(chat_cli, "_resolve_ui", lambda _ui: "inline")
    monkeypatch.setattr(chat_cli, "_make_read_input", lambda: lambda: "/exit")
    monkeypatch.setattr(
        chat_cli,
        "run_chat",
        lambda **kw: captured.append((kw["provider"], kw["model"])),
    )

    res1 = CliRunner().invoke(main, ["chat", "--ui", "inline", "--no-mcp", "--provider", "codex"])
    assert res1.exit_code == 0, res1.output
    res2 = CliRunner().invoke(
        main, ["chat", "--ui", "inline", "--no-mcp", "--provider", "opencode"]
    )
    assert res2.exit_code == 0, res2.output
    res3 = CliRunner().invoke(main, ["chat", "--ui", "inline", "--no-mcp", "--provider", "ollama"])
    assert res3.exit_code == 0, res3.output
    assert captured == [
        ("codex", "codex-mini-latest"),
        ("opencode", "deepseek-v4-flash"),
        ("ollama", "sakthai"),
    ]

    # BUG_0007: declined Save anyway rolls back OAuth credentials created during failed setup
    oauth.save_oauth_credential("codex", "pre-existing-tok")
    monkeypatch.setattr(onboard, "_checker", lambda *_a: "network blocked")

    def _failing_setup_login(provider: str, **_kw: Any) -> dict[str, Any]:
        oauth.save_oauth_credential(provider, "aborted-new-tok")
        return {"access_token": "aborted-new-tok"}

    monkeypatch.setattr(oauth, "login_provider", _failing_setup_login)
    # Choose provider 7 (codex), decline "Found a key or login for it. Use it?" -> n,
    # type "oauth", accept model, Try again? -> n, Save anyway? -> n
    res_cancel = CliRunner().invoke(main, ["setup"], input="7\nn\noauth\n\nn\nn\n")
    assert res_cancel.exit_code == 1
    assert oauth.load_saved_oauth_token("codex") == "pre-existing-tok"

    # BUG_0008: --method cli --json passes stdout_to_stderr=True and emits pure JSON
    cli_calls: list[bool] = []

    def _fake_json_cli_login(provider: str, **kw: Any) -> dict[str, Any]:
        cli_calls.append(bool(kw.get("stdout_to_stderr")))
        oauth.save_oauth_credential(provider, "json-cli-tok", source="opencode_cli")
        return oauth.get_saved_oauth_entry(provider) or {}

    monkeypatch.setattr("sakthai.cli.auth_cli.login_provider", _fake_json_cli_login)
    res_cli_json = CliRunner().invoke(main, ["login", "opencode", "--method", "cli", "--json"])
    assert res_cli_json.exit_code == 0, res_cli_json.output
    assert cli_calls == [True]
    parsed = json.loads(res_cli_json.output)
    assert parsed["ok"] is True
    assert parsed["data"]["provider"] == "opencode"


def test_codex_responses_edge_cases_and_setup_unlink_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sakthai.agent.providers import openai_provider

    # _to_responses_input edge shapes: user text block, non-string tool_result, non-list content
    inp = openai_provider._to_responses_input(
        [
            {"role": "user", "content": [{"type": "text", "text": "hello"}]},
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "t1", "content": {"a": 1}}],
            },
            {"role": "user", "content": 123},
        ]
    )
    assert inp[0] == {"role": "user", "content": "hello"}
    assert json.loads(inp[1]["output"]) == {"a": 1}

    # _parse_responses_payload: invalid tool JSON args, output_text fallback, max_output_tokens, empty error
    with pytest.raises(AgentError, match="Malformed JSON arguments"):
        openai_provider._parse_responses_payload(
            {
                "output": [
                    "not-a-dict",
                    {"type": "function_call", "call_id": "c1", "name": "fn", "arguments": "{bad"},
                ],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
            0,
        )

    parsed_max = openai_provider._parse_responses_payload(
        {
            "output": [],
            "output_text": "cut-short",
            "incomplete_details": {"reason": "max_output_tokens"},
        },
        0,
    )
    assert parsed_max.stop_reason == "max_tokens"
    assert parsed_max.content[0].text == "cut-short"

    with pytest.raises(AgentError, match="returned no output"):
        openai_provider._parse_responses_payload({"output": []}, 0)

    # _stream_responses: blank lines, bad JSON, completed without output (text_parts), no-completed fallback
    stream1 = "\n".join(
        [
            "",
            "event: ping",
            "data: {not-json",
            'data: ["not-a-dict"]',
            'data: {"type": "response.output_text.delta", "delta": "hi"}',
            'data: {"type": "response.completed", "response": {"usage": {"input_tokens": 2, "output_tokens": 1}}}',
            "data: [DONE]",
        ]
    )
    c1 = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=stream1)),
        base_url="https://chatgpt.com/backend-api/codex",
    )
    r1 = openai_provider.call_openai_compat(
        c1, "m", "sys", (), [{"role": "user", "content": "x"}], 0
    )
    assert r1.content[0].text == "hi"
    c1.close()

    stream2 = 'data: {"type": "response.output_text.delta", "delta": "tail"}\n'
    c2 = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=stream2)),
        base_url="https://chatgpt.com/backend-api/codex",
    )
    r2 = openai_provider.call_openai_compat(
        c2, "m", "sys", (), [{"role": "user", "content": "x"}], 0
    )
    assert r2.content[0].text == "tail"
    c2.close()

    # Unsupported client & exception wrapping in _call_codex_responses
    class _BadBase:
        base_url = "https://chatgpt.com/backend-api/codex"

    with pytest.raises(AgentError, match="Unsupported client type"):
        openai_provider._call_codex_responses(_BadBase(), "m", "s", (), [], 0)

    class _FailingPost:
        base_url = "https://chatgpt.com/backend-api/codex"

        def post(self, *_a: Any, **_kw: Any) -> Any:
            raise RuntimeError("boom")

    with pytest.raises(AgentError, match="Codex Responses API call failed"):
        openai_provider._call_codex_responses(_FailingPost(), "m", "s", (), [], 0)

    # BUG_0007 rollback removes oauth.json completely when it did not exist beforehand
    oauth.clear_oauth_store()
    assert not oauth.oauth_store_path().exists()
    monkeypatch.setattr(onboard, "_checker", lambda *_a: "bad endpoint")

    def _new_setup_login(provider: str, **_kw: Any) -> dict[str, Any]:
        oauth.save_oauth_credential(provider, "should-be-unlinked")
        return {"access_token": "should-be-unlinked"}

    monkeypatch.setattr(oauth, "login_provider", _new_setup_login)
    res = CliRunner().invoke(main, ["setup"], input="7\noauth\n\nn\nn\n")
    assert res.exit_code == 1
    assert not oauth.oauth_store_path().exists()

    # Codex SSE response.failed / error events raise AgentError instead of returning partial text
    fail_stream = "\n".join(
        [
            'data: {"type": "response.output_text.delta", "delta": "partial"}',
            'data: {"type": "response.failed", "response": {"error": {"message": "rate limited"}}}',
        ]
    )
    c_fail = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=fail_stream)),
        base_url="https://chatgpt.com/backend-api/codex",
    )
    with pytest.raises(AgentError, match="rate limited"):
        openai_provider.call_openai_compat(
            c_fail, "m", "sys", (), [{"role": "user", "content": "x"}], 0
        )
    c_fail.close()

    # Codex SSE response.incomplete preserves incomplete_details -> stop_reason == "max_tokens"
    inc_stream = "\n".join(
        [
            'data: {"type": "response.output_text.delta", "delta": "truncated"}',
            'data: {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}}',
        ]
    )
    c_inc = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=inc_stream)),
        base_url="https://chatgpt.com/backend-api/codex",
    )
    r_inc = openai_provider.call_openai_compat(
        c_inc, "m", "sys", (), [{"role": "user", "content": "x"}], 0
    )
    assert r_inc.stop_reason == "max_tokens"
    assert r_inc.content[0].text == "truncated"
    c_inc.close()
