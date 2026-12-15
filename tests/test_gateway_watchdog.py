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
    payload: dict[str, object] | bytes = {}

    def do_GET(self) -> None:  # noqa: N802
        payload = type(self).payload
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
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
    tmp_path: Path,
    host: str,
    port: int,
    *,
    strip_jq: bool = False,
    extra_env: dict[str, str] | None = None,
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
        for tool in (
            "bash",
            "curl",
            "awk",
            "cat",
            "date",
            "mkdir",
            "printf",
            "pgrep",
            "python3",
            "sleep",
            "tr",
        ):
            found = subprocess.run(["which", tool], capture_output=True, text=True, check=False)
            if found.returncode == 0 and found.stdout.strip():
                target = tmp_path / "bin" / tool
                if not target.exists():
                    target.symlink_to(found.stdout.strip())
    if extra_env:
        env.update(extra_env)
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


@pytest.mark.parametrize(("configured", "expected"), [(False, 2), (True, 0)])
def test_watchdog_fallback_without_jq(
    health_server: tuple[str, int], tmp_path: Path, configured: bool, expected: int
) -> None:
    """The guard must still work on a box without jq."""
    host, port = health_server
    _HealthHandler.payload = {"status": "healthy", "auth_configured": configured}

    result = _run_watchdog(tmp_path, host, port, strip_jq=True)

    assert result.returncode == expected, result.stdout + result.stderr


@pytest.mark.parametrize("strip_jq", [False, True])
@pytest.mark.parametrize(
    "payload",
    [{}, {"auth_configured": None}, {"auth_configured": "true"}, b'{"auth_configured":true'],
)
def test_watchdog_rejects_unknown_auth(
    health_server: tuple[str, int],
    tmp_path: Path,
    strip_jq: bool,
    payload: dict[str, object] | bytes,
) -> None:
    host, port = health_server
    _HealthHandler.payload = payload

    result = _run_watchdog(tmp_path, host, port, strip_jq=strip_jq)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "auth_configured is unknown" in (tmp_path / "state" / "watchdog.log").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize(
    ("payload", "expected"),
    [({"auth_configured": True}, 0), ({"auth_configured": False}, 2), ({}, 1)],
)
def test_watchdog_checks_auth_after_restart(
    tmp_path: Path, payload: dict[str, object], expected: int
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "health.json").write_text(json.dumps(payload), encoding="utf-8")
    scripts = {
        "curl": (
            'if [ ! -f "$HOME/probed" ]; then touch "$HOME/probed"; exit 1; fi\n'
            'cat "$HOME/health.json"\n'
        ),
        "pgrep": "exit 1\n",
        "sleep": "exit 0\n",
        "setsid": "exit 0\n",
    }
    for name, script in scripts.items():
        path = bin_dir / name
        path.write_text(f"#!/bin/bash\n{script}", encoding="utf-8")
        path.chmod(0o755)

    result = _run_watchdog(
        tmp_path,
        "127.0.0.1",
        8080,
        extra_env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "REPO_ROOT": str(tmp_path),
            "MIN_FREE_MB": "0",
        },
    )

    assert result.returncode == expected, result.stdout + result.stderr
    log = (tmp_path / "state" / "watchdog.log").read_text(encoding="utf-8")
    assert ("and now healthy" in log) == (expected == 0)
