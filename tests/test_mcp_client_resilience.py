"""Real-subprocess resilience tests for the outbound MCP stdio client.

The existing ``test_mcp_client.py`` suite either drives SakThai's own well-behaved
MCP server or stubs ``_readline`` with a lambda. Neither exercises the
``select``-based read loop in :meth:`StdioMCPClient._readline` /
``_read_response`` against a *real* OS pipe feeding *misbehaving* output — which
is exactly where the dependency-free, hand-rolled JSON-RPC plumbing is most
likely to break (line buffering, EOF detection, id matching, timeouts).

Each test launches a tiny fake MCP server (this same interpreter running an
inline script) whose behaviour is selected by the ``FAKE_MODE`` env var, then
asserts the client copes. No network; the only process spawned is ``python``.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from sakthai.mcp.client import MCPClientError, StdioMCPClient

# A minimal JSON-RPC-over-stdio MCP server. It completes the handshake, then
# misbehaves on tools/call according to FAKE_MODE so each test can target one
# failure mode. Kept dependency-free and synchronous to mirror the client.
FAKE_SERVER = r"""
import sys, json, os, time

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

mode = os.environ.get("FAKE_MODE", "ok")
TOOL = {"name": "echo", "description": "echo", "inputSchema": {"type": "object"}}

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid,
              "result": {"protocolVersion": "2024-11-05", "capabilities": {}}})
        if mode == "die_after_init":
            sys.exit(0)
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [TOOL]}})
    elif method == "tools/call":
        if mode == "garbage_then_valid":
            sys.stdout.write("this is not json at all\n")
            sys.stdout.write("   \n")
            sys.stdout.write("<<< more noise >>>\n")
            sys.stdout.flush()
            send({"jsonrpc": "2.0", "id": mid,
                  "result": {"content": [{"type": "text", "text": "recovered"}]}})
        elif mode == "wrong_id_then_right":
            send({"jsonrpc": "2.0", "id": 99999,
                  "result": {"content": [{"type": "text", "text": "stale"}]}})
            send({"jsonrpc": "2.0", "id": mid,
                  "result": {"content": [{"type": "text", "text": "correct"}]}})
        elif mode == "notifications_flood":
            for i in range(25):
                send({"jsonrpc": "2.0", "method": "notifications/progress",
                      "params": {"n": i}})
            send({"jsonrpc": "2.0", "id": mid,
                  "result": {"content": [{"type": "text", "text": "after-flood"}]}})
        elif mode == "hang":
            time.sleep(60)
        elif mode == "orphan_holds_stdout":
            # Like a launcher (npx, uvx) whose child outlives it: the grandchild
            # inherits stdout and keeps the pipe open after this process dies.
            import subprocess
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            with open(os.environ["FAKE_PIDFILE"], "w") as fh:
                fh.write(str(child.pid))
            time.sleep(60)
        elif mode == "die_mid_call":
            sys.exit(0)
        elif mode == "partial_then_die":
            # A complete JSON-RPC response but with NO trailing newline, then EOF.
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid,
                  "result": {"content": [{"type": "text", "text": "unterminated"}]}}))
            sys.stdout.flush()
            sys.exit(0)
        else:
            send({"jsonrpc": "2.0", "id": mid,
                  "result": {"content": [{"type": "text", "text": "ok"}]}})

if mode == "cleanup_on_eof":
    # A well-behaved server that flushes state after stdin closes, then exits.
    time.sleep(0.5)
    with open(os.environ["FAKE_MARKER"], "w") as fh:
        fh.write("clean")
"""


def _client(
    tmp_path: Path, mode: str, *, timeout: float = 10.0, env: dict[str, str] | None = None
) -> StdioMCPClient:
    script = tmp_path / "fake_mcp_server.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    return StdioMCPClient(
        sys.executable,
        [str(script)],
        env={"FAKE_MODE": mode, **(env or {})},
        name="fake",
        timeout=timeout,
    )


def _timed_close(client: StdioMCPClient) -> float:
    start = time.monotonic()
    client.close()
    return time.monotonic() - start


def test_handshake_against_real_fake_server(tmp_path: Path) -> None:
    with _client(tmp_path, "ok") as client:
        assert [t["name"] for t in client.list_tools()] == ["echo"]
        assert client.call_tool("echo", {"x": 1}) == "ok"


def test_non_json_noise_before_response_is_skipped(tmp_path: Path) -> None:
    # The real readline loop must drop garbage lines and keep reading until the
    # matching JSON-RPC response arrives on the pipe.
    with _client(tmp_path, "garbage_then_valid") as client:
        assert client.call_tool("echo", {}) == "recovered"


def test_unrelated_id_is_skipped_until_matching_reply(tmp_path: Path) -> None:
    # A response for a different id must not be mistaken for ours.
    with _client(tmp_path, "wrong_id_then_right") as client:
        assert client.call_tool("echo", {}) == "correct"


def test_notification_flood_before_response(tmp_path: Path) -> None:
    # Interleaved notifications (no id) must be ignored, not blocked on.
    with _client(tmp_path, "notifications_flood") as client:
        assert client.call_tool("echo", {}) == "after-flood"


def test_hung_server_times_out(tmp_path: Path) -> None:
    # A server that never replies must trip the select timeout, not block forever.
    with (
        _client(tmp_path, "hang", timeout=1.0) as client,
        pytest.raises(MCPClientError, match="timed out"),
    ):
        client.call_tool("echo", {})


def test_close_does_not_wait_for_a_hung_server(tmp_path: Path) -> None:
    # The server sleeps for 60 s. close() must stop it, not wait for it to finish.
    client = _client(tmp_path, "hang", timeout=1.0).start()
    with pytest.raises(MCPClientError, match="timed out"):
        client.call_tool("echo", {})
    assert _timed_close(client) < 10


def test_close_returns_when_a_grandchild_keeps_stdout_open(tmp_path: Path) -> None:
    # Killing the server does not close the pipe while its child still holds it,
    # so the reader thread never sees EOF. close() must not block on that stream.
    pidfile = tmp_path / "grandchild.pid"
    client = _client(
        tmp_path, "orphan_holds_stdout", timeout=1.0, env={"FAKE_PIDFILE": str(pidfile)}
    ).start()
    try:
        with pytest.raises(MCPClientError, match="timed out"):
            client.call_tool("echo", {})
        assert _timed_close(client) < 10
    finally:
        if pidfile.exists():
            with contextlib.suppress(ProcessLookupError, ValueError):
                os.kill(int(pidfile.read_text()), signal.SIGKILL)


def test_close_lets_a_server_finish_its_shutdown_on_eof(tmp_path: Path) -> None:
    # MCP stdio shutdown: close stdin, wait for the server to exit, and only
    # then SIGTERM. A server that cleans up on EOF must not be killed mid-way.
    marker = tmp_path / "cleaned-up"
    client = _client(tmp_path, "cleanup_on_eof", env={"FAKE_MARKER": str(marker)}).start()
    client.close()
    assert marker.read_text() == "clean"


def test_server_death_mid_call_fails_loudly(tmp_path: Path) -> None:
    # EOF on stdout while awaiting a reply must raise, not hang or return empty.
    with (
        _client(tmp_path, "die_mid_call") as client,
        pytest.raises(MCPClientError, match="closed before responding"),
    ):
        client.call_tool("echo", {})


def test_unterminated_final_line_is_recovered_at_eof(tmp_path: Path) -> None:
    # A server that writes a complete response with no trailing newline and then
    # closes stdout must have that trailing partial line flushed and parsed at
    # EOF, not silently dropped as "closed before responding".
    with _client(tmp_path, "partial_then_die") as client:
        assert client.call_tool("echo", {}) == "unterminated"


def test_server_death_mid_handshake_fails_to_start(tmp_path: Path) -> None:
    # Dying right after initialize (before tools/list) must fail start(), not
    # leave a half-initialised client.
    client = _client(tmp_path, "die_after_init", timeout=5.0)
    with pytest.raises(MCPClientError):
        client.start()
    client.close()
