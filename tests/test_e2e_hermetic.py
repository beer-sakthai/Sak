"""Hermetic offline end-to-end tests that run on every CI build (no network, no skips).

Exercises:
1. Real subprocess ``sak login codex --method cli --json`` against an executable
   fake ``codex`` binary on PATH, followed by ``sak auth status --json``.
2. Real OS subprocess MCP stdio round-trip via ``StdioMCPClient``
   (``initialize`` -> ``tools/list`` -> ``tools/call``).
3. Real loopback HTTP ``RuntimeGatewayServer`` on an ephemeral port
   (``/health`` and authenticated ``/v1/models``).
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from sakthai.gateway.config import GatewayConfig
from sakthai.gateway.server import RuntimeGatewayServer
from sakthai.mcp.client import StdioMCPClient


def test_e2e_sak_login_cli_method_with_fake_binary(tmp_path: Path) -> None:
    """End-to-end subprocess `sak login codex --method cli --json` with a fake CLI on PATH."""
    sak_home = tmp_path / "sak_home"
    codex_home = tmp_path / "codex_home"
    bin_dir = tmp_path / "bin"
    sak_home.mkdir()
    codex_home.mkdir()
    bin_dir.mkdir()

    fake_codex = bin_dir / "codex"
    fake_codex.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "home = pathlib.Path(os.environ['CODEX_HOME'])\n"
        "home.mkdir(parents=True, exist_ok=True)\n"
        "(home / 'auth.json').write_text(json.dumps({\n"
        "    'auth_mode': 'chatgpt',\n"
        "    'tokens': {\n"
        "        'access_token': 'e2e_codex_access_tok_123456',\n"
        "        'refresh_token': 'e2e_codex_refresh_tok_123456',\n"
        "        'account_id': 'acct_e2e_test',\n"
        "    },\n"
        "}), encoding='utf-8')\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    fake_codex.chmod(fake_codex.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    env = os.environ.copy()
    env["SAKTHAI_HOME"] = str(sak_home)
    env["CODEX_HOME"] = str(codex_home)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    for var in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        env.pop(var, None)

    login_proc = subprocess.run(
        [sys.executable, "-m", "sakthai", "login", "codex", "--method", "cli", "--json"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert login_proc.returncode == 0, login_proc.stderr or login_proc.stdout
    payload = json.loads(login_proc.stdout)
    assert payload["ok"] is True
    assert payload["data"]["provider"] == "codex"
    assert payload["data"]["authenticated"] is True
    assert (sak_home / "oauth.json").is_file()

    status_proc = subprocess.run(
        [sys.executable, "-m", "sakthai", "auth", "status", "--json"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert status_proc.returncode == 0, status_proc.stderr or status_proc.stdout
    status_data = json.loads(status_proc.stdout)["data"]
    codex_row = next(p for p in status_data["providers"] if p["provider"] == "codex")
    assert codex_row["authenticated"] is True
    assert codex_row["oauth_saved"] is True


def test_e2e_mcp_stdio_subprocess_roundtrip(tmp_path: Path) -> None:
    """Real OS subprocess stdio MCP server round-trip: initialize -> list -> call."""
    server_script = tmp_path / "echo_mcp_server.py"
    server_script.write_text(
        "import json, sys\n"
        "for raw in sys.stdin:\n"
        "    raw = raw.strip()\n"
        "    if not raw:\n"
        "        continue\n"
        "    msg = json.loads(raw)\n"
        "    req_id = msg.get('id')\n"
        "    method = msg.get('method')\n"
        "    if method == 'initialize':\n"
        "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {\n"
        "            'protocolVersion': '2025-03-26',\n"
        "            'capabilities': {'tools': {}},\n"
        "            'serverInfo': {'name': 'e2e-echo', 'version': '1.0'},\n"
        "        }}\n"
        "    elif method == 'tools/list':\n"
        "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {\n"
        "            'tools': [{'name': 'echo', 'description': 'Echo text', 'inputSchema': {\n"
        "                'type': 'object', 'properties': {'msg': {'type': 'string'}}\n"
        "            }}]\n"
        "        }}\n"
        "    elif method == 'tools/call':\n"
        "        args = (msg.get('params') or {}).get('arguments') or {}\n"
        "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {\n"
        "            'content': [{'type': 'text', 'text': f\"echo:{args.get('msg', '')}\"}]\n"
        "        }}\n"
        "    else:\n"
        "        continue\n"
        "    sys.stdout.write(json.dumps(resp) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )

    client = StdioMCPClient(
        command=sys.executable,
        args=[str(server_script)],
        name="e2e-echo",
        timeout=10.0,
    )
    client.start()
    try:
        tools = client.as_tools(prefix="e2e__")
        assert [t.name for t in tools] == ["e2e__echo"]
        out = client.call_tool("echo", {"msg": "hermetic-ok"})
        assert out == "echo:hermetic-ok"
    finally:
        client.close()


def test_e2e_loopback_http_gateway_health_and_auth(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Real loopback HTTP RuntimeGatewayServer on an ephemeral port."""
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path))

    cfg = GatewayConfig(host="127.0.0.1", port=0, bearer_token="e2e-gw-secret-token")
    gw = RuntimeGatewayServer(config=cfg)
    gw.start(background=True)
    try:
        base = f"http://127.0.0.1:{gw.port}"

        with urllib.request.urlopen(f"{base}/health", timeout=5) as resp:  # nosec B310
            assert resp.status == 200
            health = json.loads(resp.read().decode("utf-8"))
            assert health.get("status") in ("ok", "healthy")

        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"{base}/v1/models", timeout=5)  # nosec B310
        assert exc.value.code == 401

        req = urllib.request.Request(
            f"{base}/v1/models",
            headers={"Authorization": "Bearer e2e-gw-secret-token"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:  # nosec B310
            assert resp.status == 200
            models_payload = json.loads(resp.read().decode("utf-8"))
            assert "data" in models_payload
    finally:
        gw.shutdown()
