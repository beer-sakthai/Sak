"""Regression tests for the gateway findings of the 2026-12-22 security audit."""

from __future__ import annotations

import http.client
import inspect
import json
import socket
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from sakthai.agent.tools import Tool
from sakthai.client.gateway import GatewayClient
from sakthai.gateway.config import GatewayConfig, resolve_gateway_config
from sakthai.gateway.router import GatewayRouter
from sakthai.gateway.server import RuntimeGatewayServer
from sakthai.mcp.http import http_tools
from sakthai.team.gateway import GatewayTeamOrchestrator

WRITE_CALL = {"tool": "write_file", "arguments": {"path": "made.txt", "content": "x"}}


def test_tools_execute_refuses_confirmation_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SAKTHAI_MCP_HTTP_WRITE_ALLOW", raising=False)
    res = GatewayRouter().handle_tools_execute(WRITE_CALL)
    assert res["status"] == "blocked"
    assert "SAKTHAI_MCP_HTTP_WRITE_ALLOW" in res["reason"]
    assert not (tmp_path / "made.txt").exists()


def test_tools_execute_runs_confirmation_tools_when_opted_in(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SAKTHAI_MCP_HTTP_WRITE_ALLOW", "1")
    assert GatewayRouter().handle_tools_execute(WRITE_CALL)["status"] == "success"
    assert (tmp_path / "made.txt").read_text(encoding="utf-8") == "x"


def test_team_requests_cannot_choose_the_gateway_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """A caller-chosen URL was an SSRF that also received the env gateway token."""
    seen: list[Any] = []

    def _execute(self: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs.get("gateway_url"))
        return {}

    def _stream(self: Any, **kwargs: Any) -> list[dict[str, Any]]:
        seen.append(kwargs.get("gateway_url"))
        return []

    monkeypatch.setattr(GatewayTeamOrchestrator, "execute_pipeline", _execute)
    monkeypatch.setattr(GatewayTeamOrchestrator, "stream_pipeline", _stream)
    body = {"pipeline": "code-review", "task": "x", "gateway_url": "https://attacker.example"}
    router = GatewayRouter()
    router.handle_team_run(body)
    list(router.handle_team_stream(body))
    assert seen == [None, None]


def test_http_mcp_hides_delegating_and_family_write_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SAKTHAI_MCP_HTTP_WRITE_ALLOW", raising=False)
    exposed = {t.name for t in http_tools()}
    assert not exposed & {
        "delegate_to_persona",
        "decompose_and_dispatch",
        "resolve_family_conflict",
        "vacuum_family_databases",
    }


@pytest.fixture
def gateway() -> Iterator[RuntimeGatewayServer]:
    config = resolve_gateway_config(
        host="127.0.0.1",
        port=0,
        bearer_token="tok",  # noqa: S106
        request_timeout=0.3,
        rate_limit_per_minute=2,
    )
    server = RuntimeGatewayServer(config)
    with server:
        yield server


def _post(port: int, token: str = "tok") -> int:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(
            "POST",
            "/v1/tools/execute",
            json.dumps({"tool": "nope"}),
            {"Authorization": f"Bearer {token}"},
        )
        return conn.getresponse().status
    finally:
        conn.close()


def test_gateway_drops_a_stalled_connection(gateway: RuntimeGatewayServer) -> None:
    with socket.create_connection(("127.0.0.1", gateway.port), timeout=10) as stalled:
        stalled.sendall(b"POST /v1/tools/execute HTTP/1.1\r\nHost: x\r\n")
        assert stalled.recv(1) == b""


def test_gateway_enforces_the_rate_limit(gateway: RuntimeGatewayServer) -> None:
    # Rejected callers must not use up the authenticated caller's allowance.
    assert [_post(gateway.port, "wrong") for _ in range(3)] == [401, 401, 401]
    assert [_post(gateway.port) for _ in range(3)] == [400, 400, 429]


def test_rate_limit_window_slides_and_zero_disables(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr("time.monotonic", lambda: now)
    server = RuntimeGatewayServer(resolve_gateway_config(rate_limit_per_minute=1))
    assert server.allow_request()
    assert not server.allow_request()
    now = 160.0
    assert server.allow_request()

    unlimited = RuntimeGatewayServer(resolve_gateway_config(rate_limit_per_minute=0))
    assert all(unlimited.allow_request() for _ in range(5))


@pytest.mark.parametrize("opted_in", [False, True])
def test_maintenance_route_vacuums_only_when_opted_in(
    monkeypatch: pytest.MonkeyPatch, opted_in: bool
) -> None:
    seen: list[bool] = []

    async def _pipeline(*, vacuum: bool, run_audit: bool) -> SimpleNamespace:
        seen.append(vacuum)
        return SimpleNamespace(
            workflow_id="w",
            phases_completed=[],
            open_prs_audited=0,
            details=[],
            auto_merge_blocked=True,
        )

    monkeypatch.setattr("sakthai.team.github_subagents.run_github_maintenance_pipeline", _pipeline)
    if opted_in:
        monkeypatch.setenv("SAKTHAI_MCP_HTTP_WRITE_ALLOW", "1")
    else:
        monkeypatch.delenv("SAKTHAI_MCP_HTTP_WRITE_ALLOW", raising=False)
    result = GatewayRouter().handle_github_maintenance({"vacuum": "true"})
    assert seen == [opted_in]
    assert ("SAKTHAI_MCP_HTTP_WRITE_ALLOW" in result.get("vacuum_refused", "")) is not opted_in


def test_operator_can_change_the_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_GATEWAY_RATE_LIMIT", "7")
    assert resolve_gateway_config().rate_limit_per_minute == 7
    monkeypatch.setenv("SAKTHAI_GATEWAY_RATE_LIMIT", "0")
    assert resolve_gateway_config().rate_limit_per_minute == 0
    assert resolve_gateway_config(rate_limit_per_minute=3).rate_limit_per_minute == 3


@pytest.mark.parametrize(
    "path", ["/v1/team/pipelines/stream", "/team/github-subagents/audit", "/v1/models"]
)
def test_rate_limit_counts_gets_that_do_work(
    monkeypatch: pytest.MonkeyPatch, gateway: RuntimeGatewayServer, path: str
) -> None:
    monkeypatch.setattr(gateway, "allow_request", lambda: False)
    monkeypatch.setattr(GatewayRouter, "handle_team_stream", lambda *_a: iter(()))
    monkeypatch.setattr(GatewayRouter, "handle_github_audit", lambda *_a: {})
    conn = http.client.HTTPConnection("127.0.0.1", gateway.port, timeout=5)
    conn.request("GET", path, headers={"Authorization": f"Bearer {gateway.config.bearer_token}"})
    status = conn.getresponse().status
    conn.close()
    # Plain reads stay free, so dashboard polling cannot use up the budget.
    assert status == (200 if path == "/v1/models" else 429)


def test_client_does_not_offer_a_gateway_url_the_server_ignores() -> None:
    assert "gateway_url" not in inspect.signature(GatewayClient.run_team_pipeline).parameters


def test_tools_execute_checks_arguments_against_the_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[object] = []
    tool = Tool(
        name="typed_tool",
        description="",
        input_schema={
            "type": "object",
            "properties": {"n": {"type": "integer"}},
            "required": ["n"],
        },
        handler=lambda args, _store: called.append(args) or "ran",  # type: ignore[func-returns-value]
    )
    monkeypatch.setattr("sakthai.gateway.router.BUILTIN_TOOLS", (tool,))
    router = GatewayRouter()
    for arguments in ({}, {"n": "x"}, {"n": None}):
        res = router.handle_tools_execute({"tool": "typed_tool", "arguments": arguments})
        assert res["status"] == "error"
        assert "Invalid arguments" in res["error"]
    assert called == []
    assert (
        router.handle_tools_execute({"tool": "typed_tool", "arguments": {"n": 1}})["status"]
        == "success"
    )


def _post_webhook(port: int, secret: str | None, content_length: int) -> int:
    """Send headers only: an answer proves the server did not wait for the body."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.putrequest("POST", "/v1/webhooks/huggingface")
    conn.putheader("Content-Length", str(content_length))
    if secret is not None:
        conn.putheader("X-Webhook-Secret", secret)
    conn.endheaders()
    status = conn.getresponse().status
    conn.close()
    return status


def test_hf_webhook_checks_the_secret_before_reading_the_body() -> None:
    cfg = GatewayConfig(host="127.0.0.1", port=0, hf_webhook_secret="s", rate_limit_per_minute=1)
    with RuntimeGatewayServer(config=cfg) as server:
        assert _post_webhook(server.port, None, 1000) == 401
        assert _post_webhook(server.port, "wrong", 1000) == 401
        # Refused calls did not use up the one allowed request.
        assert _post_webhook(server.port, "s", 0) == 400
        assert _post_webhook(server.port, "s", 0) == 429


def test_hf_webhook_without_a_configured_secret_refuses_everyone() -> None:
    cfg = GatewayConfig(host="127.0.0.1", port=0, hf_webhook_secret=None)
    with RuntimeGatewayServer(config=cfg) as server:
        assert _post_webhook(server.port, "", 0) == 401
