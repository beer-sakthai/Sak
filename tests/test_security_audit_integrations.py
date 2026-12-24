"""Regression tests for the integration findings of the 2026-12-22 security audit."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import click
import pytest

from sakthai.cli.telegram import telegram_cmd

REPO_ROOT = Path(__file__).resolve().parents[1]
N8N_EXPORT = REPO_ROOT / "automation" / "n8n" / "issue-triage.json"
TELEGRAM_UNIT = REPO_ROOT / "infra" / "vm-agents" / "systemd" / "sakthai-telegram@.service"


BUS_AGENTS = ("sakthai", "sakjules", "saksee")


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
    for agent in BUS_AGENTS:
        monkeypatch.setenv(f"A2A_BUS_TOKEN_{agent.upper()}", f"{agent}-token")
    server = ThreadingHTTPServer(("127.0.0.1", 0), bus.A2AHandler)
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
        {"Content-Type": "text/plain", "Authorization": "Bearer sakthai-token"},
    ],
)
def test_a2a_bus_refuses_unauthenticated_requests(bus_port: int, headers: dict[str, str]) -> None:
    assert _send(bus_port, headers).status == 401


def test_a2a_bus_accepts_its_token_and_sends_no_cors_header(bus_port: int) -> None:
    response = _send(bus_port, {**JSON_TYPE, "Authorization": "Bearer sakthai-token"})
    assert response.status == 200
    assert response.getheader("Access-Control-Allow-Origin") is None


def test_a2a_bus_without_a_configured_token_refuses_everyone(
    bus_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    for agent in BUS_AGENTS:
        monkeypatch.delenv(f"A2A_BUS_TOKEN_{agent.upper()}")
    monkeypatch.setenv("A2A_BUS_TOKEN", "old-shared-token")
    monkeypatch.setenv("A2A_BUS_TOKEN_SAKKING", "")
    for sent in ("Bearer ", "Bearer old-shared-token", "Bearer sakthai-token"):
        assert _send(bus_port, {**JSON_TYPE, "Authorization": sent}).status == 401


def test_a2a_bus_refuses_a_token_two_agents_share(
    bus_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("A2A_BUS_TOKEN_SAKSEE", "sakthai-token")
    headers = {**JSON_TYPE, "Authorization": "Bearer sakthai-token"}
    assert _send(bus_port, headers).status == 401


def test_a2a_bus_takes_the_sender_and_inbox_from_the_token(bus_port: int) -> None:
    message = {"from": "sakthai", "to": "sakjules", "content": "hi"}
    assert _post_bus(bus_port, "/send", message, agent="saksee")[0] == 200

    _, inbox = _post_bus(bus_port, "/inbox", {}, agent="sakjules")
    assert [m["from"] for m in inbox["messages"]] == ["saksee"]
    _, other = _post_bus(bus_port, "/inbox", {"agent": "sakjules"}, agent="saksee")
    assert other["messages"] == []


def test_a2a_bus_lets_only_the_claimant_complete_a_shard(bus_port: int) -> None:
    shard = {"task_id": "t1", "shard_id": 0}
    _post_bus(bus_port, "/task/create", {"task_id": "t1", "shards": ["work"]})

    def post(path: str, agent: str) -> dict[str, Any]:
        # Naming the claimant in the body must not help.
        body = {**shard, "from": "sakjules", "agent": "sakjules", "result": agent}
        return _post_bus(bus_port, path, body, agent=agent)[1]

    assert post("/task/complete", "sakjules")["status"] == "error"  # not claimed yet
    assert post("/task/claim", "sakjules")["status"] == "ok"
    assert post("/task/complete", "saksee")["message"] == "shard is not claimed by you"
    assert post("/task/complete", "sakjules")["all_done"] is True
    assert post("/task/claim", "saksee")["message"] == "shard already completed"
    _, current = _post_bus(bus_port, "/task/status", {"task_id": "t1"})
    done = current["task"]["shards"][0]
    assert (done["completed_by"], done["result"]) == ("sakjules", "sakjules")


def test_a2a_bus_script_survives_an_idle_connection(tmp_path: Path) -> None:
    """Run the script itself, so the server class it starts is what is tested."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "A2A_BUS_PORT": str(port), "A2A_BUS_HOST": "127.0.0.1"}
    proc = subprocess.Popen(
        [sys.executable, str(REPO_ROOT / "scripts/a2a-bus.py")],
        env=env,
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                idle = socket.create_connection(("127.0.0.1", port), timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("the bus did not start")
        with idle:
            time.sleep(0.2)  # let the server accept the idle connection first
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/status", "{}", JSON_TYPE)
            assert conn.getresponse().status == 401
            conn.close()
    finally:
        proc.kill()
        proc.wait()


def test_a2a_bus_times_out_idle_connections() -> None:
    spec = importlib.util.spec_from_file_location("_a2a_bus", REPO_ROOT / "scripts/a2a-bus.py")
    assert spec and spec.loader
    bus = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bus)
    assert 0 < bus.A2AHandler.timeout <= 60


def _raw_bus_post(port: int, path: str, content_length: str) -> int:
    req = (
        f"POST {path} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        "Authorization: Bearer sakthai-token\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {content_length}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(req)
        status_line = sock.recv(1024).split(b"\r\n", 1)[0].decode("ascii")
    return int(status_line.split()[1])


def _post_bus(
    port: int, path: str, payload: dict[str, Any], agent: str = "sakthai"
) -> tuple[int, dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request(
        "POST",
        path,
        json.dumps(payload),
        {**JSON_TYPE, "Authorization": f"Bearer {agent}-token"},
    )
    resp = conn.getresponse()
    body: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
    return resp.status, body


def test_a2a_bus_rejects_oversized_content_length_with_413(bus_port: int) -> None:
    assert _raw_bus_post(bus_port, "/send", "10000000") == 413


@pytest.mark.parametrize("bad_length", ["-1", "not-a-number"])
def test_a2a_bus_rejects_invalid_or_negative_content_length_with_400(
    bus_port: int, bad_length: str
) -> None:
    assert _raw_bus_post(bus_port, "/send", bad_length) == 400


def test_a2a_bus_rejects_cross_agent_task_overwrite_with_403(bus_port: int) -> None:
    status, created = _post_bus(
        bus_port,
        "/task/create",
        {"from": "sakthai", "task_id": "t-own", "description": "original", "shards": ["s0"]},
    )
    assert status == 200
    assert created["status"] == "ok"

    status, rejected = _post_bus(
        bus_port,
        "/task/create",
        # The body claims to be the owner; the token says otherwise.
        {"from": "sakthai", "task_id": "t-own", "description": "hijacked", "shards": []},
        agent="sakjules",
    )
    assert status == 403
    assert rejected["status"] == "error"

    status, current = _post_bus(bus_port, "/task/status", {"task_id": "t-own"})
    assert status == 200
    assert current["task"]["from"] == "sakthai"
    assert current["task"]["description"] == "original"

    status, updated = _post_bus(
        bus_port,
        "/task/create",
        {"from": "sakthai", "task_id": "t-own", "description": "updated", "shards": ["s0"]},
    )
    assert status == 200
    assert updated["status"] == "ok"


def test_a2a_bus_serializes_concurrent_shard_claims(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    spec = importlib.util.spec_from_file_location(
        "_audit_a2a_bus_threaded", REPO_ROOT / "scripts/a2a-bus.py"
    )
    assert spec and spec.loader
    bus = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bus)
    monkeypatch.setattr(bus, "MSG_FILE", str(tmp_path / "msgs.json"))
    monkeypatch.setattr(bus, "TASKS_FILE", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("A2A_BUS_TOKEN_SAKTHAI", "sakthai-token")

    server = ThreadingHTTPServer(("127.0.0.1", 0), bus.A2AHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_port
        status, _ = _post_bus(
            port,
            "/task/create",
            {
                "from": "sakthai",
                "task_id": "race-task",
                "shards": [{"shard_id": "s0", "input": "work"}],
            },
        )
        assert status == 200

        workers = 8
        barrier = threading.Barrier(workers)
        results: list[dict[str, Any]] = []
        results_lock = threading.Lock()

        def _claim(idx: int) -> None:
            barrier.wait()
            _, body = _post_bus(
                port,
                "/task/claim",
                {"task_id": "race-task", "shard_id": "s0", "agent": f"worker-{idx}"},
            )
            with results_lock:
                results.append(body)

        threads = [threading.Thread(target=_claim, args=(i,)) for i in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert len(results) == workers
        winners = [r for r in results if r.get("status") == "ok"]
        losers = [r for r in results if r.get("status") == "error"]
        assert len(winners) == 1
        assert len(losers) == workers - 1
        assert all("already claimed" in r.get("message", "") for r in losers)
    finally:
        server.shutdown()
        server.server_close()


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
    assert _node("Request Webhook Retry")["parameters"]["options"]["responseCode"] == 503
    assert completed[0]["position"][0] > _node("Post Triage Comment")["position"][0]
    assert "sak-triage:${" in _node("Post Triage Comment")["parameters"]["jsonBody"]
    assert "Validate GitHub Event" in _node("Classify Issue with AI")["parameters"]["jsonBody"]


def test_n8n_new_issue_without_comments_still_gets_one() -> None:
    """n8n drops an empty list, so without this the flow would stop at the lookup."""
    assert _node("Load Recent Triage Comments")["alwaysOutputData"] is True


def test_n8n_claim_outlives_a_run_but_not_by_hours() -> None:
    """A failed run keeps its claim, so the expiry decides when a redelivery works."""
    nodes = json.loads(N8N_EXPORT.read_text(encoding="utf-8"))["nodes"]
    requests = [n for n in nodes if n["type"] == "n8n-nodes-base.httpRequest"]
    slowest_run = sum(n["parameters"]["options"]["timeout"] for n in requests) / 1000
    assert 2 * slowest_run < _node("Claim Payload")["parameters"]["ttl"] <= 900


@needs_node
def test_n8n_classifier_reads_the_issue_not_the_redis_reply() -> None:
    """The node before it is Redis, so ``$json`` holds only the claim counter."""
    expression = _node("Classify Issue with AI")["parameters"]["jsonBody"]
    harness = """
const [code, event] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const node = (name) => ({ first: () => ({ json: name === 'Validate GitHub Event' ? event : {} }) });
const body = new Function('$json', '$env', '$', 'return (' + code + ')')({ claim: 1 }, {}, node);
console.log(JSON.parse(body).messages[1].content);
"""
    event = {
        "issue": {"title": "Crash", "body": "It broke", "user": {"login": "ann"}},
        "repository": {"full_name": "beer-sakthai/Sak"},
    }
    code = expression.removeprefix("={{").removesuffix("}}")
    done = subprocess.run(
        ["node", "-e", harness], input=json.dumps([code, event]), capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {
        "title": "Crash",
        "body": "It broke",
        "author": "ann",
        "repository": "beer-sakthai/Sak",
    }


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
    # Older images set SAKTHAI_SHELL_ALLOW=1; a bot must not inherit it.
    assert "-e SAKTHAI_SHELL_ALLOW= " in unit


def test_telegram_unit_is_confined_and_can_be_pinned() -> None:
    unit = TELEGRAM_UNIT.read_text(encoding="utf-8")
    for flag in (
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        "--pids-limit 256",
        "--memory 1g",
    ):
        assert f"  {flag} \\\n" in unit
    # Settings from a file override Environment=; the "-" makes the file optional.
    assert "EnvironmentFile=-%h/.config/sak-family-agents/image.env" in unit


def test_telegram_unit_starts_the_bot() -> None:
    """The image's entrypoint is bare `sakthai`, so the unit has to name the command."""
    unit = TELEGRAM_UNIT.read_text(encoding="utf-8").replace("\\\n", " ")
    start = next(line for line in unit.splitlines() if line.startswith("ExecStart="))
    argv = start.split("${IMAGE_NAME}")[1].split()
    assert argv == ["telegram", "serve"]
    assert telegram_cmd.get_command(click.Context(telegram_cmd), argv[1]) is not None


def test_telegram_unit_mounts_only_its_own_agents_memory() -> None:
    unit = TELEGRAM_UNIT.read_text(encoding="utf-8")
    assert re.findall(r"-v (\S*\.sakthai\S*)", unit) == ["%h/.sakthai/%i:%h/.sakthai/%i"]
    # The memory root has to sit inside that mount, or writes die with the container.
    assert "-e SAKTHAI_HOME=%h/.sakthai/%i " in unit


def test_telegram_unit_runs_as_the_vm_user() -> None:
    """The image's own user could not write the VM user's 0700 memory directory."""
    unit = TELEGRAM_UNIT.read_text(encoding="utf-8")
    assert "--user %U:%G " in unit
    # That uid has no passwd entry in the image, so HOME would be `/`.
    assert "-e HOME=/tmp " in unit
    # Docker creates a missing mount source as root, which that user cannot write.
    assert unit.index("ExecStartPre=/usr/bin/mkdir -p %h/.sakthai/%i") < unit.index("ExecStart=")


@needs_node
def test_n8n_triage_comment_is_plain_text() -> None:
    hostile = (
        "@beer-sakthai see [log in](https://evil.test) www.evil.test "
        "![x](//e.test/p.png) <img src=x> fixes #1 &#64;org `a`\n# Big"
    )
    reply = {"choices": [{"message": {"content": json.dumps({"summary": hostile})}}]}
    harness = """
const [code, reply] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const source = () => ({ first: () => ({ json: {} }) });
console.log(JSON.stringify(new Function('$json', '$', code)(reply, source)[0].json.triage));
"""
    code = _node("Normalize Triage Result")["parameters"]["jsCode"]
    done = subprocess.run(
        ["node", "-e", harness], input=json.dumps([code, reply]), capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    summary = json.loads(done.stdout)["summary"]
    assert not re.search(r"@\w|#\d|://|www\.|&#|\n", summary)
    assert not re.search(r"(?<!\\)[\[\]()<>!`]", summary)
    assert "log in" in summary


@pytest.mark.parametrize(
    ("env_file", "message"),
    [
        (None, "vm.env"),
        ("TELEGRAM_ALLOWED_USER_IDS=1\n", "AZURE_KEY_VAULT_NAME"),
        ("AZURE_KEY_VAULT_NAME=v\n", "TELEGRAM_ALLOWED_USER_IDS"),
    ],
)
def test_vm_launcher_needs_its_settings_file(
    tmp_path: Path, env_file: str | None, message: str
) -> None:
    if env_file is not None:
        config = tmp_path / ".config" / "sak-family-agents"
        config.mkdir(parents=True)
        (config / "vm.env").write_text(env_file, encoding="utf-8")
    done = subprocess.run(
        ["bash", str(REPO_ROOT / "infra/vm-agents/sakthai-agent-run.sh"), "sakthai"],
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert done.returncode != 0
    assert message in done.stderr


def test_no_script_runs_code_from_a_model_repo() -> None:
    for tree in ("scripts/workbench", "training"):
        for path in (REPO_ROOT / tree).rglob("*"):
            if path.suffix in {".py", ".ipynb"}:
                assert "trust_remote_code=True" not in path.read_text(encoding="utf-8"), path


def test_deploy_downloads_are_pinned() -> None:
    circleci = (REPO_ROOT / ".circleci/config.yml").read_text(encoding="utf-8")
    assert not re.search(r"curl[^\n]*\|\s*(ba)?sh\b", circleci)
    assert "sha256sum -c" in circleci
    # CI and the image it builds use the same uv.
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    match = re.search(r"version=(\d+\.\d+\.\d+)", circleci)
    assert match and f"astral-sh/uv:{match[1]}@" in dockerfile
    endpoint = (REPO_ROOT / "training/serving/deploy_hf_endpoint.py").read_text(encoding="utf-8")
    assert re.search(r"text-generation-inference:\d+\.\d+\.\d+", endpoint)


def test_telegram_send_does_not_print_a_malformed_token(
    capsys: pytest.CaptureFixture[str],
) -> None:
    spec = importlib.util.spec_from_file_location(
        "_audit_telegram_send", REPO_ROOT / "scripts/telegram_send.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.discover_chat_id("12345:not a token") is None
    captured = capsys.readouterr()
    assert "invalid TELEGRAM_BOT_TOKEN" in captured.err
    assert "not a token" not in captured.err + captured.out
