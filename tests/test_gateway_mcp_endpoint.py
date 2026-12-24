"""End-to-end: the MCP Streamable HTTP endpoint over a real socket.

`tests/test_mcp_http.py` covers the transport logic as a pure function. This
covers the wiring — that the gateway routes `/v1/mcp`, carries the session and
protocol headers both ways, enforces its bearer token, and honors DELETE.

It is hosted on the gateway rather than `web/server.py` because the gateway is
already a `ThreadingHTTPServer` with POST and DELETE, while the web API serves
GET and HEAD only and is byte-parity copied into all six personas.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest

from sakthai.gateway.config import GatewayConfig
from sakthai.gateway.server import RuntimeGatewayServer
from sakthai.mcp.http import SESSION_HEADER
from sakthai.mcp.protocol import LATEST_PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER

TOKEN = "mcp-endpoint-test-token"  # nosec B105 — test fixture, not a credential


def _post(
    url: str,
    body: Any,
    headers: dict[str, str] | None = None,
    method: str = "POST",
) -> tuple[int, Any, dict[str, str]]:
    req_headers = {"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"}
    if headers:
        req_headers.update(headers)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:  # nosec B310
            raw = resp.read().decode("utf-8")
            out_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, (json.loads(raw) if raw else None), out_headers
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        out_headers = {k.lower(): v for k, v in err.headers.items()}
        try:
            return err.code, json.loads(raw), out_headers
        except json.JSONDecodeError:
            return err.code, raw, out_headers


@pytest.fixture
def mcp_server() -> Iterator[RuntimeGatewayServer]:
    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token=TOKEN)
    server = RuntimeGatewayServer(config=cfg)
    server.start(background=True)
    yield server
    server.shutdown()


@pytest.fixture
def mcp_url(mcp_server: RuntimeGatewayServer) -> str:
    return f"http://127.0.0.1:{mcp_server.port}/v1/mcp"


def test_initialize_over_http(mcp_url: str) -> None:
    status, body, headers = _post(
        mcp_url,
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert status == 200
    assert body["result"]["protocolVersion"] == LATEST_PROTOCOL_VERSION
    assert body["result"]["serverInfo"]["name"] == "sakthai"
    assert headers[SESSION_HEADER.lower()]


def test_tools_list_over_http(mcp_url: str) -> None:
    _, _, headers = _post(mcp_url, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    session = headers[SESSION_HEADER.lower()]

    status, body, _ = _post(
        mcp_url,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {SESSION_HEADER: session, PROTOCOL_VERSION_HEADER: LATEST_PROTOCOL_VERSION},
    )
    assert status == 200
    names = {t["name"] for t in body["result"]["tools"]}
    assert {"recall", "search"} <= names
    # The confirmation filter is on by default over HTTP.
    assert "run_command" not in names


def test_a_tool_call_round_trips(mcp_url: str) -> None:
    _, _, headers = _post(mcp_url, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    session = headers[SESSION_HEADER.lower()]

    status, body, _ = _post(
        mcp_url,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "recall", "arguments": {"limit": 1}},
        },
        {SESSION_HEADER: session},
    )
    assert status == 200
    assert body["result"]["isError"] is False


def test_an_unknown_session_is_404(mcp_url: str) -> None:
    status, body, _ = _post(
        mcp_url,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        {SESSION_HEADER: "fabricated"},
    )
    assert status == 404
    assert body["error"] == "session_not_found"


def test_delete_terminates_the_session(mcp_url: str) -> None:
    _, _, headers = _post(mcp_url, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    session = headers[SESSION_HEADER.lower()]

    status, _, _ = _post(mcp_url, None, {SESSION_HEADER: session}, method="DELETE")
    assert status == 204

    status, _, _ = _post(
        mcp_url, {"jsonrpc": "2.0", "id": 2, "method": "ping"}, {SESSION_HEADER: session}
    )
    assert status == 404


def test_an_unsupported_protocol_header_is_400(mcp_url: str) -> None:
    status, body, _ = _post(
        mcp_url,
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {PROTOCOL_VERSION_HEADER: "2026-07-28"},
    )
    assert status == 400
    assert body["error"] == "unsupported_protocol_version"


def test_a_foreign_origin_is_403(mcp_url: str) -> None:
    """DNS-rebinding defense: a page on another domain must not reach this."""
    status, _, _ = _post(
        mcp_url,
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"Origin": "https://evil.example"},
    )
    assert status == 403


def test_a_notification_is_202(mcp_url: str) -> None:
    _, _, headers = _post(mcp_url, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    session = headers[SESSION_HEADER.lower()]
    status, body, _ = _post(
        mcp_url,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {SESSION_HEADER: session},
    )
    assert status == 202
    assert body is None


def test_the_endpoint_requires_the_bearer_token(mcp_url: str) -> None:
    req = urllib.request.Request(
        mcp_url,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(req, timeout=5.0)  # nosec B310
    assert caught.value.code == 401


def test_the_bare_mcp_path_also_routes(mcp_server: RuntimeGatewayServer) -> None:
    bare_url = f"http://127.0.0.1:{mcp_server.port}/mcp"
    _, _, headers = _post(bare_url, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    session = headers[SESSION_HEADER.lower()]
    status, body, _ = _post(
        bare_url,
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {SESSION_HEADER: session},
    )
    assert status == 200
    assert body["result"] == {}


def test_delete_with_foreign_origin_is_403(mcp_url: str) -> None:
    _, _, headers = _post(mcp_url, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    session = headers[SESSION_HEADER.lower()]
    status, body, _ = _post(
        mcp_url,
        None,
        {SESSION_HEADER: session, "Origin": "https://evil.example"},
        method="DELETE",
    )
    assert status == 403
    assert body["error"] == "forbidden"


def test_delete_enforces_rate_limit() -> None:
    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token=TOKEN, rate_limit_per_minute=1)
    with RuntimeGatewayServer(config=cfg) as server:
        url = f"http://127.0.0.1:{server.port}/v1/mcp"
        s1, _, _ = _post(url, None, {SESSION_HEADER: "missing"}, method="DELETE")
        s2, body2, _ = _post(url, None, {SESSION_HEADER: "missing"}, method="DELETE")
        assert s1 == 404
        assert s2 == 429
        assert "Too many requests" in body2["error"]


def test_memory_facts_limit_is_clamped(mcp_server: RuntimeGatewayServer) -> None:
    captured: list[int] = []

    def _fake_facts(
        persona: str, *, kind: Any = None, tag: Any = None, limit: int = 100
    ) -> dict[str, Any]:
        captured.append(limit)
        return {"ok": True, "facts": []}

    mcp_server.router.handle_memory_facts = _fake_facts  # type: ignore[method-assign]
    base = f"http://127.0.0.1:{mcp_server.port}/v1/memory/facts"

    s_high, _, _ = _post(f"{base}?limit=999999", None, method="GET")
    s_low, _, _ = _post(f"{base}?limit=0", None, method="GET")
    s_neg, _, _ = _post(f"{base}?limit=-50", None, method="GET")
    assert (s_high, s_low, s_neg) == (200, 200, 200)
    assert captured == [500, 1, 1]


def test_non_chat_post_and_webhook_return_structured_500_on_error() -> None:
    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token=TOKEN, hf_webhook_secret="wh-sec")
    with RuntimeGatewayServer(config=cfg) as server:

        def _boom(*_a: Any, **_k: Any) -> Any:
            raise RuntimeError("unexpected failure")

        server.router.handle_tools_execute = _boom  # type: ignore[method-assign]
        server.router.handle_webhook_huggingface = _boom  # type: ignore[method-assign]

        status, body, _ = _post(
            f"http://127.0.0.1:{server.port}/v1/tools/execute",
            {"tool": "recall"},
        )
        assert status == 500
        assert body["status"] == "error"
        assert "unexpected failure" not in body["error"]

        wh_status, wh_body, _ = _post(
            f"http://127.0.0.1:{server.port}/v1/webhooks/huggingface",
            {"event": {"action": "update", "scope": "repo"}},
            headers={"X-Webhook-Secret": "wh-sec"},
        )
        assert wh_status == 500
        assert wh_body["status"] == "error"
        assert "unexpected failure" not in wh_body["error"]


def test_sse_stream_handles_disconnect_and_errors(mcp_server: RuntimeGatewayServer) -> None:
    # 1. Mid-stream generator error after headers sent (logged, no crash)
    def _mid_stream_fail(_body: Any) -> Iterator[str]:
        yield "data: first\n\n"
        raise RuntimeError("mid-stream boom")

    mcp_server.router.handle_team_stream = _mid_stream_fail  # type: ignore[method-assign]
    req = urllib.request.Request(
        f"http://127.0.0.1:{mcp_server.port}/v1/team/pipelines/stream",
        data=b"{}",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5.0) as resp:  # nosec B310
        assert resp.status == 200
        assert b"data: first" in resp.read()

    # 2. Error before headers sent (non-iterable stream) -> structured 500
    mcp_server.router.handle_team_stream = lambda _body: 123  # type: ignore[method-assign,return-value,assignment]
    status, body, _ = _post(
        f"http://127.0.0.1:{mcp_server.port}/v1/team/pipelines/stream",
        {},
    )
    assert status == 500
    assert body["status"] == "error"


def test_sse_stream_handles_broken_pipe_cleanly() -> None:
    from sakthai.gateway.server import GatewayRequestHandler

    class _DummyWFile:
        def write(self, _data: bytes) -> int:
            raise BrokenPipeError("client closed")

        def flush(self) -> None:
            return None

    handler = object.__new__(GatewayRequestHandler)
    handler.wfile = _DummyWFile()  # type: ignore[assignment]
    handler.send_response = lambda _code: None  # type: ignore[method-assign]
    handler.send_header = lambda _k, _v: None  # type: ignore[method-assign]
    handler._send_cors_headers = lambda: None  # type: ignore[method-assign]
    handler.end_headers = lambda: None  # type: ignore[method-assign]

    # Must return cleanly without propagating BrokenPipeError.
    handler._write_sse_stream(["data: chunk\n\n"])
