"""Branch-closing tests for ``gateway/server.py``.

Covers the CORS origin header, MCP results without a payload, truncated request
bodies, and shutdown of a server that reports running without an HTTP handle.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Any

import pytest

from sakthai.gateway.config import GatewayConfig
from sakthai.gateway.server import RuntimeGatewayServer

TOKEN = "test-secret-token"


def _http_request(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> tuple[int, Any, dict[str, str]]:
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:  # nosec B310
            raw = resp.read().decode("utf-8")
            return resp.status, _maybe_json(raw), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return exc.code, _maybe_json(raw), dict(exc.headers.items())


def _maybe_json(raw: str) -> Any:
    try:
        return json.loads(raw) if raw else None
    except json.JSONDecodeError:
        return raw


def _start(**config_kwargs: Any) -> RuntimeGatewayServer:
    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token=TOKEN, **config_kwargs)
    server = RuntimeGatewayServer(config=cfg)
    server.start(background=True)
    return server


def test_cors_origin_header_is_sent_when_configured() -> None:
    server = _start(cors_origin="http://localhost:3000")
    try:
        url = f"http://127.0.0.1:{server.port}/health"
        _status, _data, headers = _http_request(url, headers={"Origin": "http://localhost:3000"})

        assert headers.get("Access-Control-Allow-Origin") == "http://localhost:3000"
    finally:
        server.shutdown()


def test_mcp_delete_without_payload_relays_status_and_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sakthai.gateway.server as gw_server
    from sakthai.mcp.http import HttpResult

    def fake_delete(session_id: str | None, sessions: Any) -> HttpResult:
        return HttpResult(status=204, payload=None, headers={"X-Session-Closed": "yes"})

    monkeypatch.setattr(gw_server, "handle_http_delete", fake_delete)
    server = _start()
    try:
        url = f"http://127.0.0.1:{server.port}/v1/mcp"
        status, _data, headers = _http_request(
            url, method="DELETE", headers={"Authorization": f"Bearer {TOKEN}"}
        )

        assert status == 204
        assert headers.get("X-Session-Closed") == "yes"
    finally:
        server.shutdown()


def test_truncated_request_body_is_rejected() -> None:
    server = _start()
    try:
        with socket.create_connection(("127.0.0.1", server.port), timeout=5) as sock:
            request = (
                "POST /v1/chat/completions HTTP/1.1\r\n"
                "Host: 127.0.0.1\r\n"
                f"Authorization: Bearer {TOKEN}\r\n"
                "Content-Type: application/json\r\n"
                "Content-Length: 50\r\n"
                "Connection: close\r\n\r\n"
                '{"partial":'
            ).encode()
            sock.sendall(request)
            sock.shutdown(socket.SHUT_WR)
            response = b""
            while chunk := sock.recv(4096):
                response += chunk

        assert b"400" in response.split(b"\r\n", 1)[0]
        assert b"Incomplete request body" in response
    finally:
        server.shutdown()


def test_shutdown_tolerates_running_flag_without_http_handle() -> None:
    server = RuntimeGatewayServer(config=GatewayConfig(host="127.0.0.1", port=0))
    server.is_running = True
    server._httpd = None
    server._thread = None

    server.shutdown()

    assert server.is_running is False


@pytest.mark.xfail(
    strict=True,
    reason="GET /v1/personas/<name>/<extra>/memory matches the memory route but its "
    "shape check fails, so no response is written and the client sees an invalid status line.",
)
def test_get_under_personas_path_with_extra_segments_returns_404() -> None:
    server = _start()
    try:
        url = f"http://127.0.0.1:{server.port}/v1/personas/a/extra/memory"
        status, _data, _headers = _http_request(url, headers={"Authorization": f"Bearer {TOKEN}"})

        assert status == 404
    finally:
        server.shutdown()


def test_health_reports_auth_configured_and_api_fails_closed_without_token() -> None:
    """Without a bearer token only /health is served — /health must say so."""
    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token=None)
    server = RuntimeGatewayServer(config=cfg)
    server.start(background=True)
    try:
        base = f"http://127.0.0.1:{server.port}"

        status, data, _headers = _http_request(f"{base}/health")
        assert status == 200
        assert data["auth_configured"] is False

        # The API is fail-closed: every authenticated route answers 401.
        status, _data, _headers = _http_request(f"{base}/v1/personas")
        assert status == 401
    finally:
        server.shutdown()


def test_health_reports_auth_configured_true_with_token() -> None:
    server = _start()
    try:
        url = f"http://127.0.0.1:{server.port}/health"
        status, data, _headers = _http_request(url)
        assert status == 200
        assert data["auth_configured"] is True
    finally:
        server.shutdown()
