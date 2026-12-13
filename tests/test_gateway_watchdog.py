"""Tests for the phone-hosted gateway watchdog (``scripts/gateway_watchdog.sh``).

The watchdog is the only scheduler on this box, so it has to distinguish
"process is up" from "the API actually works". A gateway with no bearer token
serves /health with 200 while every API route answers 401 — a status-code-only
probe cannot see that, so the watchdog reads the ``auth_configured`` flag the
gateway reports.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
WATCHDOG = REPO_ROOT / "scripts" / "gateway_watchdog.sh"


class _HealthHandler(BaseHTTPRequestHandler):
    payload: dict[str, object] = {}

    def do_GET(self) -> None:  # noqa: N802
        body = json.dumps(type(self).payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def health_server() -> Generator[tuple[str, int], None, None]:
    server = HTTPServer(("127.0.0.1", 0), _HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = str(server.server_address[0])
    port = int(server.server_address[1])
    yield host, port
    server.shutdown()
    server.server_close()


def _run_watchdog(
    tmp_path: Path, host: str, port: int, *, strip_jq: bool = False
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.update(
        {
            "GATEWAY_HOST": host,
            "GATEWAY_PORT": str(port),
            "STATE_DIR": str(tmp_path / "state"),
            "HOME": str(tmp_path),
        }
    )
    if strip_jq:
        # A PATH without jq forces the substring fallback in the script.
        env["PATH"] = str(tmp_path / "bin")
        (tmp_path / "bin").mkdir(exist_ok=True)
        for tool in ("bash", "curl", "awk", "cat", "date", "mkdir", "printf", "pgrep", "sleep", "tr"):
            found = subprocess.run(["which", tool], capture_output=True, text=True, check=False)
            if found.returncode == 0 and found.stdout.strip():
                target = tmp_path / "bin" / tool
                if not target.exists():
                    target.symlink_to(found.stdout.strip())
    return subprocess.run(
        ["bash", str(WATCHDOG)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def test_watchdog_flags_fail_closed_gateway(health_server: tuple[str, int], tmp_path: Path) -> None:
    host, port = health_server
    _HealthHandler.payload = {"status": "healthy", "auth_configured": False}

    result = _run_watchdog(tmp_path, host, port)

    assert result.returncode == 2, result.stdout + result.stderr
    log = (tmp_path / "state" / "watchdog.log").read_text(encoding="utf-8")
    assert "NO bearer token" in log
    assert "fail-closed" in log


def test_watchdog_passes_when_auth_is_configured(
    health_server: tuple[str, int], tmp_path: Path
) -> None:
    host, port = health_server
    _HealthHandler.payload = {"status": "healthy", "auth_configured": True}

    result = _run_watchdog(tmp_path, host, port)

    assert result.returncode == 0, result.stdout + result.stderr


def test_watchdog_fallback_without_jq(health_server: tuple[str, int], tmp_path: Path) -> None:
    """The guard must still work on a box without jq."""
    host, port = health_server
    _HealthHandler.payload = {"status": "healthy", "auth_configured": False}

    result = _run_watchdog(tmp_path, host, port, strip_jq=True)

    assert result.returncode == 2, result.stdout + result.stderr
