"""Regression tests for the integration findings of the 2026-12-22 security audit."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import importlib.util
import json
import shutil
import subprocess
import threading
from collections.abc import Iterator
from http.server import HTTPServer
from pathlib import Path
from typing import Any

import click
import pytest

from sakthai.cli.telegram import telegram_cmd

REPO_ROOT = Path(__file__).resolve().parents[1]
N8N_EXPORT = REPO_ROOT / "automation" / "n8n" / "issue-triage.json"
TELEGRAM_UNIT = REPO_ROOT / "infra" / "vm-agents" / "systemd" / "sakthai-telegram@.service"


@pytest.fixture
def bus_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[int]:
    spec = importlib.util.spec_from_file_location(
        "_audit_a2a_bus", REPO_ROOT / "scripts/a2a-bus.py"
    )
    assert spec and spec.loader
    bus = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bus)
    monkeypatch.setattr(bus, "MSG_FILE", str(tmp_path / "msgs.json"))
    monkeypatch.setattr(bus, "TASKS_FILE", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("A2A_BUS_TOKEN", "bus-token")
    server = HTTPServer(("127.0.0.1", 0), bus.A2AHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()
    server.server_close()


def _send(port: int, headers: dict[str, str]) -> http.client.HTTPResponse:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/send", json.dumps({"from": "sakthai", "content": "hi"}), headers)
    return conn.getresponse()


JSON_TYPE = {"Content-Type": "application/json"}


@pytest.mark.parametrize(
    "headers",
    [
        JSON_TYPE,
        {**JSON_TYPE, "Authorization": "Bearer wrong"},
        # A browser page can send this without a CORS preflight.
        {"Content-Type": "text/plain", "Authorization": "Bearer bus-token"},
    ],
)
def test_a2a_bus_refuses_unauthenticated_requests(bus_port: int, headers: dict[str, str]) -> None:
    assert _send(bus_port, headers).status == 401


def test_a2a_bus_accepts_its_token_and_sends_no_cors_header(bus_port: int) -> None:
    response = _send(bus_port, {**JSON_TYPE, "Authorization": "Bearer bus-token"})
    assert response.status == 200
    assert response.getheader("Access-Control-Allow-Origin") is None


def test_a2a_bus_without_a_configured_token_refuses_everyone(
    bus_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("A2A_BUS_TOKEN")
    assert _send(bus_port, {**JSON_TYPE, "Authorization": "Bearer "}).status == 401


def _node(name: str) -> dict[str, Any]:
    nodes = json.loads(N8N_EXPORT.read_text(encoding="utf-8"))["nodes"]
    return next(n for n in nodes if n["name"] == name)


def _run_validate_node(
    body: bytes,
    signature: str | None,
    secret: str,
    *,
    repository: str = "beer-sakthai/Sak",
    delivery_id: str = "delivery-1",
) -> dict[str, Any]:
    """Run the export's own validation code the way an n8n Code node would."""
    headers = {"x-github-delivery": delivery_id}
    if signature is not None:
        headers["x-hub-signature-256"] = signature
    harness = """
const [code, input] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const AsyncFunction = (async () => {}).constructor;
const self = { helpers: { getBinaryDataBuffer: async () => Buffer.from(input.body, 'utf8') } };
new AsyncFunction('$json', '$env', 'require', code)
  .call(
    self,
    { headers: input.headers },
    { GITHUB_WEBHOOK_SECRET: input.secret, GITHUB_REPOSITORY: input.repository },
    require,
  )
  .then((out) => console.log(JSON.stringify({ ok: out[0].json })))
  .catch((err) => console.log(JSON.stringify({ error: err.message })));
"""
    payload = [
        _node("Validate GitHub Event")["parameters"]["jsCode"],
        {
            "body": body.decode(),
            "headers": headers,
            "secret": secret,
            "repository": repository,
        },
    ]
    done = subprocess.run(
        ["node", "-e", harness], input=json.dumps(payload), capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    result: dict[str, Any] = json.loads(done.stdout)
    return result


def _event(repository: str = "beer-sakthai/Sak") -> bytes:
    return json.dumps(
        {
            "action": "opened",
            "issue": {"number": 1, "title": "é"},
            "repository": {"full_name": repository},
        },
        ensure_ascii=False,
    ).encode()


def _sign(body: bytes, secret: str = "hook-secret") -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@needs_node
def test_n8n_webhook_accepts_a_signed_event() -> None:
    result = _run_validate_node(_event(), _sign(_event()), "hook-secret")
    assert result["ok"]["shouldTriage"] is True
    assert result["ok"]["webhookFingerprint"].startswith("sha256=")


def test_n8n_webhook_uses_atomic_redis_claims_and_completion_markers() -> None:
    claims = [_node("Claim Payload")]
    assert all(node["type"] == "n8n-nodes-base.redis" for node in claims)
    assert all(node["parameters"]["operation"] == "incr" for node in claims)
    assert all(node["parameters"]["expire"] is True for node in claims)
    assert all(node["parameters"]["ttl"] >= 300 for node in claims)
    assert "webhookFingerprint" in claims[0]["parameters"]["key"]

    lock = _node("Lock Acquired?")
    expression = lock["parameters"]["conditions"]["conditions"][0]["leftValue"]
    assert "Claim Payload" in expression
    assert "=== 1" in expression
    completed_replay = _node("Completed Replay?")
    replay_expression = completed_replay["parameters"]["conditions"]["conditions"][0]["leftValue"]
    assert ">= 1000000" in replay_expression

    completed = [_node("Mark Payload Complete"), _node("Refresh Payload Complete")]
    assert all(node["parameters"]["operation"] == "set" for node in completed)
    assert all(node["parameters"]["value"] == "1000000" for node in completed)
    assert all(node["parameters"]["ttl"] == 604800 for node in completed)
    assert _node("Release Failed Claim")["parameters"]["operation"] == "delete"
    assert _node("Request Webhook Retry")["parameters"]["options"]["responseCode"] == 503
    assert completed[0]["position"][0] > _node("Post Triage Comment")["position"][0]
    assert "sak-triage:${" in _node("Post Triage Comment")["parameters"]["jsonBody"]


@needs_node
def test_n8n_webhook_reconciles_an_existing_triage_comment() -> None:
    harness = """
const [code, input] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const AsyncFunction = (async () => {}).constructor;
const source = { webhookFingerprint: input.fingerprint };
const sourceSelector = () => ({ first: () => ({ json: source }) });
const items = input.comments.map((body) => ({ json: { body } }));
new AsyncFunction('$', '$input', code)
  .call({}, sourceSelector, { all: () => items })
  .then((out) => console.log(JSON.stringify(out[0].json)))
  .catch((err) => { console.error(err); process.exit(1); });
"""
    fingerprint = "sha256=abc123"
    marker = f"<!-- sak-triage:{fingerprint} -->"
    code = _node("Find Existing Triage Comment")["parameters"]["jsCode"]
    done = subprocess.run(
        ["node", "-e", harness],
        input=json.dumps([code, {"fingerprint": fingerprint, "comments": [marker]}]),
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["triageCommentExists"] is True


@needs_node
@pytest.mark.parametrize(
    ("body", "signature", "secret"),
    [
        (_event(), None, "hook-secret"),
        (_event(), "sha256=" + "0" * 64, "hook-secret"),
        (_event(), "sha256=" + "é" * 64, "hook-secret"),
        (_event(), _sign(_event(), ""), ""),
        (_event("victim/repo"), _sign(_event("victim/repo")), "hook-secret"),
    ],
    ids=["unsigned", "bad-signature", "non-ascii", "no-secret-configured", "other-repository"],
)
def test_n8n_webhook_refuses_forged_events(body: bytes, signature: str | None, secret: str) -> None:
    assert "error" in _run_validate_node(body, signature, secret)


def test_n8n_webhook_keeps_the_raw_body_for_the_signature() -> None:
    assert _node("GitHub Issue Webhook")["parameters"]["options"] == {"rawBody": True}


def test_telegram_unit_runs_the_promoted_image_without_shell_access() -> None:
    unit = TELEGRAM_UNIT.read_text(encoding="utf-8")
    assert "ghcr.io/beer-sakthai/sak:stable" in unit
    assert ":latest" not in unit
    # The image sets SAKTHAI_SHELL_ALLOW=1 for `run --sandbox`; a bot must not inherit it.
    assert "-e SAKTHAI_SHELL_ALLOW= " in unit


def test_telegram_unit_starts_the_bot() -> None:
    """The image's entrypoint is bare `sakthai`, so the unit has to name the command."""
    unit = TELEGRAM_UNIT.read_text(encoding="utf-8").replace("\\\n", " ")
    start = next(line for line in unit.splitlines() if line.startswith("ExecStart="))
    argv = start.split("${IMAGE_NAME}")[1].split()
    assert argv == ["telegram", "serve"]
    assert telegram_cmd.get_command(click.Context(telegram_cmd), argv[1]) is not None
