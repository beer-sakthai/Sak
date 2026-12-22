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
    assert tool.input_schema == {"type": "object", "properties": {}}
    assert tool.handler({"x": 1}, None) == "ping:{'x': 1}"  # type: ignore[arg-type]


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
