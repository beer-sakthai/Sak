"""Unit and integration tests for the live Runtime Gateway HTTP server."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from dataclasses import replace
from typing import Any

import pytest

from sakthai.gateway.config import GatewayConfig
from sakthai.gateway.server import RuntimeGatewayServer


def _http_request(
    url: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    raw_body: bytes | None = None,
) -> tuple[int, dict[str, Any] | str, dict[str, str]]:
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)

    data = (
        raw_body
        if raw_body is not None
        else (json.dumps(body).encode("utf-8") if body is not None else None)
    )
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:  # nosec B310
            resp_headers = {k: v for k, v in resp.headers.items()}
            raw = resp.read().decode("utf-8")
            try:
                return resp.status, json.loads(raw), resp_headers
            except json.JSONDecodeError:
                return resp.status, raw, resp_headers
    except urllib.error.HTTPError as err:
        resp_headers = {k: v for k, v in err.headers.items()}
        raw = err.read().decode("utf-8")
        try:
            return err.code, json.loads(raw), resp_headers
        except Exception:
            return err.code, raw, resp_headers


@pytest.fixture
def running_server() -> RuntimeGatewayServer:
    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token="test-secret-token")
    server = RuntimeGatewayServer(config=cfg)
    server.router.chat_executor = lambda prompt, **_: f"echo: {prompt}"
    server.start(background=True)
    yield server
    server.shutdown()


def test_server_health_unauthenticated(running_server: RuntimeGatewayServer) -> None:
    url = f"http://127.0.0.1:{running_server.port}/health"
    status, data, _ = _http_request(url)
    assert status == 200
    assert isinstance(data, dict)
    assert data["status"] == "healthy"
    assert data["gateway"] == "running"


def test_server_auth_enforcement(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"

    # Missing auth -> 401
    status, data, _ = _http_request(f"{base}/v1/models")
    assert status == 401

    # Valid Bearer header -> 200
    status, data, _ = _http_request(
        f"{base}/v1/models",
        headers={"Authorization": "Bearer test-secret-token"},
    )
    assert status == 200
    assert isinstance(data, dict)
    assert "data" in data

    # Query-string tokens are rejected to prevent URL leakage.
    status, data, _ = _http_request(f"{base}/v1/models?token=test-secret-token")
    assert status == 401


def test_server_personas_and_details(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    # List personas
    status, data, _ = _http_request(f"{base}/v1/personas", headers=headers)
    assert status == 200
    assert isinstance(data, dict)
    assert data["count"] == 6

    # Detail valid
    status, data, _ = _http_request(f"{base}/v1/personas/sakking", headers=headers)
    assert status == 200
    assert isinstance(data, dict)
    assert data["name"] == "SakKing"

    # Detail invalid -> 404
    status, data, _ = _http_request(f"{base}/v1/personas/unknown", headers=headers)
    assert status == 404


def test_server_tools_and_execution(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    # List tools
    status, data, _ = _http_request(f"{base}/v1/tools", headers=headers)
    assert status == 200
    assert isinstance(data, dict)
    assert "tools" in data

    # Execute tool (blocked by guardrail)
    status, data, _ = _http_request(
        f"{base}/v1/tools/execute",
        method="POST",
        body={"tool": "run_command", "arguments": {"command": "rm -rf /"}},
        headers=headers,
    )
    assert status == 200
    assert isinstance(data, dict)
    assert data["status"] == "blocked"


def test_server_chat_completions_non_streaming(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    body = {
        "model": "sakthai",
        "messages": [{"role": "user", "content": "Hello!"}],
        "stream": False,
    }
    status, data, _ = _http_request(
        f"{base}/v1/chat/completions",
        method="POST",
        body=body,
        headers=headers,
    )
    assert status == 200
    assert isinstance(data, dict)
    assert data["object"] == "chat.completion"
    assert "choices" in data


def test_server_chat_completions_streaming(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    body = {
        "model": "sakthai",
        "messages": [{"role": "user", "content": "Count to three"}],
        "stream": True,
    }
    status, data, resp_headers = _http_request(
        f"{base}/v1/chat/completions",
        method="POST",
        body=body,
        headers=headers,
    )
    assert status == 200
    assert "text/event-stream" in resp_headers.get("Content-Type", "")
    assert isinstance(data, str)
    assert "data: " in data
    assert "[DONE]" in data


@pytest.mark.parametrize("stream", [False, True])
def test_server_chat_without_a_backend_is_501(
    running_server: RuntimeGatewayServer, stream: bool
) -> None:
    running_server.router.chat_executor = None
    status, data, _ = _http_request(
        f"http://127.0.0.1:{running_server.port}/v1/chat/completions",
        method="POST",
        body={"messages": [{"role": "user", "content": "hi"}], "stream": stream},
        headers={"Authorization": "Bearer test-secret-token"},
    )
    assert status == 501
    assert isinstance(data, dict) and "no model backend" in data["error"]


def test_server_cors_options(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    status, _, headers = _http_request(f"{base}/v1/chat/completions", method="OPTIONS")
    assert status == 204
    assert "Access-Control-Allow-Origin" not in headers


def test_server_rejects_oversized_request_body() -> None:
    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token="t", max_request_body_bytes=8)
    with RuntimeGatewayServer(config=cfg) as server:
        status, data, _ = _http_request(
            f"http://127.0.0.1:{server.port}/v1/chat/completions",
            method="POST",
            raw_body=b"{" + b"x" * 32,
            headers={"Authorization": "Bearer t"},
        )
        assert status == 413
        assert "too large" in str(data).lower()


def test_server_error_cases(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    # Unknown path GET
    status, _, _ = _http_request(f"{base}/unknown/path", headers=headers)
    assert status == 404

    # Unknown path POST
    status, _, _ = _http_request(f"{base}/unknown/post", method="POST", body={}, headers=headers)
    assert status == 404

    # Malformed JSON
    status, data, _ = _http_request(
        f"{base}/v1/chat/completions",
        method="POST",
        raw_body=b"{malformed json",
        headers=headers,
    )
    assert status == 400
    assert "Malformed JSON" in str(data)

    # Missing messages
    status, data, _ = _http_request(
        f"{base}/v1/chat/completions",
        method="POST",
        body={"model": "sakthai"},
        headers=headers,
    )
    assert status == 400
    assert "messages" in str(data)


def test_server_context_manager() -> None:
    cfg = GatewayConfig(host="127.0.0.1", port=0)
    with RuntimeGatewayServer(config=cfg) as s:
        assert s.is_running
        assert s.port > 0
        # start when already running is no-op
        s.start(background=True)
    assert not s.is_running
    # shutdown when already stopped is no-op
    s.shutdown()


def test_server_chat_completions_unexpected_error(
    running_server: RuntimeGatewayServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    def failing_chat(body: Any) -> Any:
        raise RuntimeError("Unexpected failure")

    monkeypatch.setattr(running_server.router, "handle_chat_completion", failing_chat)

    body = {"model": "sakthai", "messages": [{"role": "user", "content": "hello"}]}
    status, data, _ = _http_request(
        f"{base}/v1/chat/completions", method="POST", body=body, headers=headers
    )
    assert status == 500
    assert "Internal execution error" in str(data)
    assert "Unexpected failure" not in str(data)


def test_server_tools_execute_error_status(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    status, data, _ = _http_request(
        f"{base}/v1/tools/execute", method="POST", body={}, headers=headers
    )
    assert status == 400
    assert "Missing required field" in str(data)


def test_server_without_token_fails_closed() -> None:
    """Regression: no configured token used to mean open access to every route,
    including /v1/tools/execute. Now only /health answers."""
    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token=None)
    with RuntimeGatewayServer(config=cfg) as server:
        base = f"http://127.0.0.1:{server.port}"
        status, _, _ = _http_request(f"{base}/v1/models")
        assert status == 401
        status, _, _ = _http_request(
            f"{base}/v1/tools/execute",
            method="POST",
            body={"tool": "recall", "arguments": {}},
        )
        assert status == 401
        status, _, _ = _http_request(f"{base}/health")
        assert status == 200


def test_server_refuses_public_bind_without_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_GATEWAY_ALLOW_PUBLIC", raising=False)
    cfg = GatewayConfig(host="0.0.0.0", port=0, bearer_token="t")  # nosec B104
    server = RuntimeGatewayServer(config=cfg)
    with pytest.raises(PermissionError, match="SAKTHAI_GATEWAY_ALLOW_PUBLIC"):
        server.start(background=True)
    assert not server.is_running


def test_server_allows_public_bind_with_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_GATEWAY_ALLOW_PUBLIC", "1")
    cfg = GatewayConfig(host="0.0.0.0", port=0, bearer_token="t")  # nosec B104
    with RuntimeGatewayServer(config=cfg) as server:
        assert server.is_running


@pytest.mark.parametrize("value", ["0", "false", "FALSE", "no", "off", "  ", "enabled"])
def test_server_refuses_public_bind_for_non_truthy_opt_in(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Same truthy set as SAKTHAI_FAST: "0" or "false" must not expose the gateway.
    monkeypatch.setenv("SAKTHAI_GATEWAY_ALLOW_PUBLIC", value)
    cfg = GatewayConfig(host="0.0.0.0", port=0, bearer_token="t")  # nosec B104
    server = RuntimeGatewayServer(config=cfg)
    with pytest.raises(PermissionError, match="SAKTHAI_GATEWAY_ALLOW_PUBLIC"):
        server.start(background=True)
    assert not server.is_running


@pytest.mark.parametrize("value", ["true", "Yes", "ON", " 1 "])
def test_server_accepts_truthy_public_bind_opt_in(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SAKTHAI_GATEWAY_ALLOW_PUBLIC", value)
    cfg = GatewayConfig(host="0.0.0.0", port=0, bearer_token="t")  # nosec B104
    with RuntimeGatewayServer(config=cfg) as server:
        assert server.is_running


def test_server_root_path_and_unauthenticated_post(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    # Root path GET -> 404
    status, _, _ = _http_request(f"{base}/", headers=headers)
    assert status == 404

    # Unauthenticated POST -> 401
    status, _, _ = _http_request(
        f"{base}/v1/chat/completions",
        method="POST",
        body={"model": "sakthai", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert status == 401


def test_server_api_compatibility_endpoints(running_server: RuntimeGatewayServer) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}

    # /api/status
    status, data, _ = _http_request(f"{base}/api/status", headers=headers)
    assert status == 200
    assert isinstance(data, dict)
    assert data.get("status") == "ok"

    # /api/saksee/status
    status, data, _ = _http_request(f"{base}/api/saksee/status", headers=headers)
    assert status == 200
    assert isinstance(data, dict)
    assert data.get("telegram") == "unknown"

    # /api/model/chat
    status, data, _ = _http_request(
        f"{base}/api/model/chat",
        method="POST",
        body={"prompt": "Ping"},
        headers=headers,
    )
    assert status == 200
    assert isinstance(data, dict)
    assert "Ping" in data["response"]

    status, _, _ = _http_request(f"{base}/api/model/chat", method="POST", body={}, headers=headers)
    assert status == 400

    running_server.router.chat_executor = None
    status, _, _ = _http_request(
        f"{base}/api/model/chat", method="POST", body={"prompt": "Ping"}, headers=headers
    )
    assert status == 501


@pytest.mark.parametrize("path", ["/v1/bench", "/v1/webhooks/huggingface"])
def test_post_without_a_body_is_an_empty_object(
    running_server: RuntimeGatewayServer, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """An empty POST used to be refused as an incomplete body."""
    seen: list[Any] = []

    def bench(body: Any) -> dict[str, Any]:
        seen.append(body)
        return {"ok": True}

    def webhook(body: Any, headers: Any = None) -> tuple[int, dict[str, Any]]:
        return 200, bench(body)

    monkeypatch.setattr(running_server.router, "handle_benchmark", bench)
    monkeypatch.setattr(running_server.router, "handle_webhook_huggingface", webhook)
    monkeypatch.setattr("sakthai.gateway.server.verify_webhook_secret", lambda *_: True)
    connection = http.client.HTTPConnection("127.0.0.1", running_server.port, timeout=10)
    connection.request("POST", path, headers={"Authorization": "Bearer test-secret-token"})
    assert connection.getresponse().status == 200
    connection.close()
    assert seen == [{}]


def test_server_start_foreground_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = GatewayConfig(host="127.0.0.1", port=0)
    server = RuntimeGatewayServer(config=cfg)

    def mock_serve_forever(self_httpd: Any) -> None:
        return

    monkeypatch.setattr(
        "sakthai.gateway.server._GatewayHTTPServer.serve_forever", mock_serve_forever
    )
    server.start(background=False)
    assert not server.is_running


def test_request_handler_log_message(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    from unittest.mock import MagicMock

    from sakthai.gateway.server import GatewayRequestHandler

    handler = GatewayRequestHandler.__new__(GatewayRequestHandler)
    handler.address_string = MagicMock(return_value="127.0.0.1")  # type: ignore[method-assign]
    handler.log_date_time_string = MagicMock(return_value="01/Jan/2026:00:00:00")  # type: ignore[method-assign]
    with caplog.at_level(logging.DEBUG, logger="sakthai.gateway.server"):
        handler.log_message("GET %s %d", "/test", 200)
    assert any("/test" in r.getMessage() for r in caplog.records)


def test_server_webhook_errors_subagents_and_delete_edge_paths(
    running_server: RuntimeGatewayServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = f"http://127.0.0.1:{running_server.port}"
    headers = {"Authorization": "Bearer test-secret-token"}
    hook = {"X-Webhook-Secret": "hook-secret"}
    monkeypatch.setattr(
        running_server,
        "config",
        replace(running_server.config, hf_webhook_secret="hook-secret"),
    )

    # Webhook oversized payload -> 413 (via dedicated frozen config with small limit)
    tiny_srv = RuntimeGatewayServer(
        config=GatewayConfig(
            host="127.0.0.1",
            port=0,
            bearer_token="test-secret-token",
            max_request_body_bytes=16,
            hf_webhook_secret="hook-secret",
        )
    )
    tiny_srv.start(background=True)
    try:
        st_413, data_413, _ = _http_request(
            f"http://127.0.0.1:{tiny_srv.port}/v1/webhooks/huggingface",
            method="POST",
            raw_body=b'{"event":"' + b"x" * 40 + b'"}',
            headers=hook,
        )
        assert st_413 == 413
        assert isinstance(data_413, dict)
    finally:
        tiny_srv.shutdown()

    st_bad_json, _, _ = _http_request(
        f"{base}/v1/webhooks/huggingface",
        method="POST",
        raw_body=b"{not-valid-json",
        headers=hook,
    )
    assert st_bad_json == 400

    monkeypatch.setattr(
        running_server.router,
        "handle_webhook_huggingface",
        lambda body, headers=None: (202, {"ok": True, "event": body.get("event")}),
    )
    st_wh_ok, data_wh_ok, _ = _http_request(
        f"{base}/v1/webhooks/huggingface",
        method="POST",
        body={"event": "repo.update"},
        headers=hook,
    )
    assert st_wh_ok == 202 and isinstance(data_wh_ok, dict) and data_wh_ok["event"] == "repo.update"

    # Stub GitHub subagent handlers so GET & POST routes stay fast and hermetic
    monkeypatch.setattr(
        running_server.router, "handle_github_maintenance", lambda p=None: {"ok": True, "p": p}
    )
    monkeypatch.setattr(
        running_server.router, "handle_github_audit", lambda: {"ok": True, "kind": "audit"}
    )
    monkeypatch.setattr(
        running_server.router, "handle_github_security", lambda: {"ok": True, "kind": "security"}
    )
    monkeypatch.setattr(
        running_server.router,
        "handle_team_stream",
        lambda payload: iter(['data: {"stage": 1}\n\n', "data: [DONE]\n\n"]),
    )

    st_sse_get, body_sse_get, hdrs_sse_get = _http_request(
        f"{base}/v1/team/pipelines/stream?pipeline=daily-sync", headers=headers
    )
    assert st_sse_get == 200
    assert "text/event-stream" in hdrs_sse_get.get("Content-Type", "")
    assert isinstance(body_sse_get, str) and "[DONE]" in body_sse_get

    st_sse_post, body_sse_post, hdrs_sse_post = _http_request(
        f"{base}/v1/team/pipelines/stream",
        method="POST",
        body={"pipeline": "daily-sync"},
        headers=headers,
    )
    assert st_sse_post == 200
    assert "text/event-stream" in hdrs_sse_post.get("Content-Type", "")
    assert isinstance(body_sse_post, str) and "[DONE]" in body_sse_post

    for sub in ("maintenance?limit=5", "audit", "security"):
        st_g, data_g, _ = _http_request(f"{base}/v1/team/github-subagents/{sub}", headers=headers)
        assert st_g == 200 and isinstance(data_g, dict) and data_g["ok"] is True

    for sub in ("maintenance", "audit", "security"):
        st_p, data_p, _ = _http_request(
            f"{base}/v1/team/github-subagents/{sub}", method="POST", body={}, headers=headers
        )
        assert st_p == 200 and isinstance(data_p, dict) and data_p["ok"] is True

    # GET /v1/memory/facts with non-integer limit falls back cleanly to 100
    st_lim, data_lim, _ = _http_request(
        f"{base}/v1/memory/facts?persona=sakthai&limit=notanint", headers=headers
    )
    assert st_lim == 200 and isinstance(data_lim, dict)

    # POST /v1/memory/facts/delete -> 400 (needs confirmation) & 404 (not_found)
    st_del_unconf, _, _ = _http_request(
        f"{base}/v1/memory/facts/delete",
        method="POST",
        body={"id": 999999, "persona": "sakthai", "confirmed": False},
        headers=headers,
    )
    assert st_del_unconf == 400

    st_del_404, _, _ = _http_request(
        f"{base}/v1/memory/facts/delete",
        method="POST",
        body={"id": 999999, "persona": "sakthai", "confirmed": True},
        headers=headers,
    )
    assert st_del_404 == 404

    # DELETE unauthenticated -> 401; unknown DELETE path -> 404
    st_del_401, _, _ = _http_request(f"{base}/v1/memory/facts/1", method="DELETE")
    assert st_del_401 == 401

    st_del_unknown, _, _ = _http_request(
        f"{base}/v1/does-not-exist", method="DELETE", headers=headers
    )
    assert st_del_unknown == 404
