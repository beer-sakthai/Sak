"""Coverage-closing tests for ``sakthai.mcp.client``."""

from __future__ import annotations

import importlib.util
import sys
from types import SimpleNamespace
from typing import Any

import pytest

import sakthai.mcp.client as mcp_client


def test_import_fallback_when_mcp_sdk_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.setitem(sys.modules, "mcp.types", None)
    spec = importlib.util.spec_from_file_location("sakthai.mcp._client_no_sdk", mcp_client.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    assert module.MCP_V2_AVAILABLE is False
    assert module.is_mcp_v2_available() is False
    assert module.mcp is None
    assert module.ClientSession is None


def test_describe_block_and_extract_text_edge_cases() -> None:
    binary_res = mcp_client._describe_block(
        {"type": "resource", "resource": {"uri": "file:///bin.dat"}}
    )
    assert binary_res == "[resource file:///bin.dat, binary, not inlined]"

    malformed_res = mcp_client._describe_block({"type": "resource", "resource": "not-a-dict"})
    assert malformed_res == "[resource returned, malformed]"

    extracted = mcp_client._extract_text(
        ["skip-me", 123, {"type": "text", "text": "hello"}],
        structured=None,
    )
    assert extracted == "hello"


def test_start_stderr_thread_no_proc_or_stderr() -> None:
    client = mcp_client.StdioMCPClient(name="demo", command=["echo"])
    client._proc = None
    client._start_stderr_thread()
    assert client._stderr_thread is None

    client._proc = SimpleNamespace(stderr=None)  # type: ignore[assignment]
    client._start_stderr_thread()
    assert client._stderr_thread is None


def test_http_client_start_skips_tools_when_server_declares_no_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = mcp_client.RemoteMCPClient(name="no-tools", url="http://127.0.0.1:9999/mcp")
    called: list[str] = []

    def _fake_request(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        called.append(method)
        assert method == "initialize"
        return {
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"resources": {}},
            }
        }

    monkeypatch.setattr(client, "_request", _fake_request)
    monkeypatch.setattr(client, "_notify", lambda method, params=None: called.append(method))
    client.start()
    assert client._initialized is True
    assert client._remote_tools == []
    assert called == ["initialize", "notifications/initialized"]


def test_mcp_tool_to_sakthai_tool_non_dict_schema_defaults() -> None:
    tool = mcp_client.mcp_tool_to_sakthai_tool(
        {"name": "ping", "description": "Ping server", "inputSchema": "invalid"},
        lambda name, args: f"{name}:{args}",
        prefix="ext_",
    )
    assert tool.name == "ext_ping"
    assert tool.requires_confirmation is True
    assert tool.input_schema == {"type": "object", "properties": {}}
    assert tool.handler({"x": 1}, None) == "ping:{'x': 1}"  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_name", ["", "../bad", "bad name", "a" * 65, "cmd;rm"])
def test_mcp_tool_to_sakthai_tool_rejects_unsafe_name(bad_name: str) -> None:
    with pytest.raises(ValueError, match="Unsafe MCP tool name"):
        mcp_client.mcp_tool_to_sakthai_tool({"name": bad_name}, lambda _n, _a: "ok")


def test_paginate_tools_skips_non_list_tools_field() -> None:
    tools = mcp_client._paginate_tools(
        lambda method, params: {"result": {"tools": None}},
        server="demo",
    )
    assert tools == []


def test_extract_text_skips_empty_and_non_string_text_blocks() -> None:
    extracted = mcp_client._extract_text(
        [
            {"type": "text", "text": ""},
            {"type": "text", "text": None},
            {"type": "text", "text": "kept"},
        ]
    )
    assert extracted == "kept"


def test_stdio_client_close_handles_missing_stdin() -> None:
    waited: list[float] = []
    client = mcp_client.StdioMCPClient(name="demo", command=["echo"])
    client._proc = SimpleNamespace(  # type: ignore[assignment]
        stdin=None,
        stdout=None,
        stderr=None,
        wait=lambda timeout=None: waited.append(timeout or 0),
    )
    client.close()
    assert waited == [2]
    assert client._proc is None


def test_remote_mcp_client_blocks_private_and_metadata_urls_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SAKTHAI_MCP_ALLOW_PRIVATE", raising=False)
    called = False

    def _should_not_run(*_args: object, **_kwargs: object) -> Any:
        nonlocal called
        called = True
        raise AssertionError("OpenerDirector.open must not be called for unsafe URLs")

    monkeypatch.setattr("urllib.request.OpenerDirector.open", _should_not_run)

    for url in ("http://169.254.169.254/mcp", "http://127.0.0.1:8080/mcp", "http://localhost/mcp"):
        client = mcp_client.RemoteMCPClient(url, name="ssrf")
        with pytest.raises(mcp_client.MCPClientError, match="unsafe remote MCP URL"):
            client._send_http({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert called is False


def test_remote_mcp_client_blocks_unsafe_redirect_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC-28: RemoteMCPClient._send_http must validate redirect hops via _ValidatingRedirectHandler."""
    import io
    import urllib.request
    from email.message import Message

    monkeypatch.delenv("SAKTHAI_MCP_ALLOW_PRIVATE", raising=False)
    monkeypatch.setattr(mcp_client, "assert_public_http_url", lambda _url, **_kw: None)

    captured_handlers: list[Any] = []
    real_build_opener = urllib.request.build_opener

    def _make_redirect_opener(location: str) -> Any:
        class _RedirectingHTTPSHandler(urllib.request.HTTPSHandler):
            def https_open(self, req: urllib.request.Request) -> Any:
                hdrs = Message()
                hdrs["Location"] = location
                return self.parent.error("https", req, io.BytesIO(b""), 302, "Found", hdrs)

        def _spy_build_opener(*handlers: Any) -> urllib.request.OpenerDirector:
            captured_handlers.extend(handlers)
            return real_build_opener(_RedirectingHTTPSHandler(), *handlers)

        return _spy_build_opener

    for bad_location in ("http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"):
        captured_handlers.clear()
        monkeypatch.setattr(urllib.request, "build_opener", _make_redirect_opener(bad_location))
        client = mcp_client.RemoteMCPClient("https://public.example/mcp", name="redir-ssrf")
        with pytest.raises(mcp_client.MCPClientError, match="HTTP error communicating"):
            client._send_http({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert any(
            isinstance(h, mcp_client._ValidatingRedirectHandler) and h._allow_private is False
            for h in captured_handlers
        )


def test_remote_mcp_client_allow_private_opt_in_and_size_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sakthai.netsafe import DEFAULT_MAX_BYTES

    read_sizes: list[int | None] = []

    class _SizedResp:
        def __init__(self, body: bytes) -> None:
            self._body = body
            self.headers: dict[str, str] = {}

        def __enter__(self) -> _SizedResp:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, size: int = -1) -> bytes:
            read_sizes.append(size)
            return self._body[:size] if size >= 0 else self._body

    # 1. Explicit allow_private=True permits loopback
    monkeypatch.delenv("SAKTHAI_MCP_ALLOW_PRIVATE", raising=False)
    monkeypatch.setattr(
        "urllib.request.OpenerDirector.open",
        lambda *_a, **_kw: _SizedResp(b'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}'),
    )
    client_opt_in = mcp_client.RemoteMCPClient(
        "http://127.0.0.1:8080/mcp", name="local-ok", allow_private=True
    )
    res = client_opt_in._send_http({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert res["result"] == {"ok": True}
    assert read_sizes[-1] == DEFAULT_MAX_BYTES + 1

    # 2. Env var SAKTHAI_MCP_ALLOW_PRIVATE=1 also permits loopback
    monkeypatch.setenv("SAKTHAI_MCP_ALLOW_PRIVATE", "1")
    client_env = mcp_client.RemoteMCPClient("http://127.0.0.1:8080/mcp", name="env-ok")
    res_env = client_env._send_http({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert res_env["result"] == {"ok": True}

    # 3. Response exceeding DEFAULT_MAX_BYTES raises MCPClientError
    oversized = b"x" * (DEFAULT_MAX_BYTES + 10)
    monkeypatch.setattr(
        "urllib.request.OpenerDirector.open", lambda *_a, **_kw: _SizedResp(oversized)
    )
    with pytest.raises(mcp_client.MCPClientError, match="response exceeded"):
        client_opt_in._send_http({"jsonrpc": "2.0", "id": 3, "method": "ping"})


def test_stdio_client_start_closes_subprocess_on_handshake_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    closed_called = False

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = io.StringIO()
            self.stdout = io.StringIO("")
            self.stderr = io.StringIO("")

        def wait(self, timeout: float | None = None) -> int:
            return 0

    monkeypatch.setattr(mcp_client.subprocess, "Popen", lambda *_a, **_kw: _FakeProc())
    client = mcp_client.StdioMCPClient("fake-cmd", name="leak-test")
    orig_close = client.close

    def _spy_close() -> None:
        nonlocal closed_called
        closed_called = True
        orig_close()

    monkeypatch.setattr(client, "close", _spy_close)
    monkeypatch.setattr(
        client,
        "_request",
        lambda *_a, **_kw: (_ for _ in ()).throw(mcp_client.MCPClientError("handshake failed")),
    )

    with pytest.raises(mcp_client.MCPClientError, match="handshake failed"):
        client.start()

    assert closed_called is True
    assert client._proc is None


def test_stdio_client_close_reaps_killed_process() -> None:
    import subprocess

    events: list[tuple[str, float | None]] = []

    class _StubbornProc:
        stdin = None
        stdout = None
        stderr = None

        def __init__(self) -> None:
            self._wait_calls = 0

        def wait(self, timeout: float | None = None) -> int:
            events.append(("wait", timeout))
            self._wait_calls += 1
            if self._wait_calls <= 2:
                raise subprocess.TimeoutExpired(cmd="stubborn", timeout=timeout or 0)
            return -9

        def terminate(self) -> None:
            events.append(("terminate", None))

        def kill(self) -> None:
            events.append(("kill", None))

    client = mcp_client.StdioMCPClient("stubborn", name="zombie-test")
    client._proc = _StubbornProc()  # type: ignore[assignment]
    client.close()

    assert events == [
        ("wait", 2),
        ("terminate", None),
        ("wait", 5),
        ("kill", None),
        ("wait", 2),
    ]
    assert client._proc is None


def test_stdio_client_read_response_enforces_total_monotonic_deadline() -> None:
    import threading
    import time

    client = mcp_client.StdioMCPClient("noisy", name="deadline-test", timeout=0.06)
    client._proc = SimpleNamespace()  # type: ignore[assignment]
    client._stderr_lines.append("noisy stderr")
    stop = threading.Event()

    def _spam_noise() -> None:
        while not stop.is_set():
            client._line_queue.put("not-json-noise\n")
            time.sleep(0.01)

    feeder = threading.Thread(target=_spam_noise, daemon=True)
    feeder.start()
    start = time.monotonic()
    try:
        with pytest.raises(mcp_client.MCPClientError, match="timed out after"):
            client._read_response(req_id=42)
    finally:
        stop.set()
        feeder.join(timeout=1.0)
    elapsed = time.monotonic() - start
    assert elapsed < 0.5

    # Also verify zero-remaining branch directly when deadline is already expired
    client_zero = mcp_client.StdioMCPClient("noisy", name="zero-deadline", timeout=0.0)
    client_zero._proc = SimpleNamespace()  # type: ignore[assignment]
    with pytest.raises(mcp_client.MCPClientError, match="timed out after"):
        client_zero._read_response(req_id=1)


def test_stdio_client_request_serializes_concurrent_threads() -> None:
    import json
    import threading
    import time

    client = mcp_client.StdioMCPClient("concurrent", name="lock-test", timeout=2.0)
    client._proc = SimpleNamespace()  # type: ignore[assignment]
    in_flight = 0
    max_in_flight = 0
    guard = threading.Lock()

    def _fake_send(message: dict[str, Any]) -> None:
        nonlocal in_flight, max_in_flight
        with guard:
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
        req_id = message["id"]

        def _respond() -> None:
            time.sleep(0.02)
            client._line_queue.put(
                json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"echo": req_id}}) + "\n"
            )
            with guard:
                nonlocal in_flight
                in_flight -= 1

        threading.Thread(target=_respond, daemon=True).start()

    client._send = _fake_send  # type: ignore[method-assign]

    results: dict[str, dict[str, Any]] = {}
    errors: list[Exception] = []

    def _worker(tag: str) -> None:
        try:
            results[tag] = client._request("ping", {"tag": tag})
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=_worker, args=("a",))
    t2 = threading.Thread(target=_worker, args=("b",))
    t1.start()
    t2.start()
    t1.join(timeout=3.0)
    t2.join(timeout=3.0)

    assert not errors
    assert max_in_flight == 1
    assert results["a"]["id"] == results["a"]["result"]["echo"]
    assert results["b"]["id"] == results["b"]["result"]["echo"]
    assert results["a"]["id"] != results["b"]["id"]
