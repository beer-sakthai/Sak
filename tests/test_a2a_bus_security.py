"""Security regression tests for scripts/a2a-bus.py (SEC-33)."""

from __future__ import annotations

import http.client
import importlib.util
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "a2a-bus.py"


def _load_bus_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def bus_server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Any, int]:
    bus = _load_bus_module(f"_a2a_bus_sec_{tmp_path.name}")
    monkeypatch.setattr(bus, "MSG_FILE", str(tmp_path / "msgs.json"))
    monkeypatch.setattr(bus, "TASKS_FILE", str(tmp_path / "tasks.json"))
    monkeypatch.setenv("A2A_BUS_TOKEN_SAKTHAI", "sakthai-tok")
    monkeypatch.setenv("A2A_BUS_TOKEN_SAKJULES", "sakjules-tok")
    monkeypatch.setenv("A2A_BUS_TOKEN_SAKSEE", "saksee-tok")

    server = ThreadingHTTPServer(("127.0.0.1", 0), bus.A2AHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield bus, server.server_port
    finally:
        server.shutdown()
        server.server_close()


def _post(port: int, path: str, payload: dict[str, Any], agent: str) -> tuple[int, dict[str, Any]]:
    raw = json.dumps(payload).encode("utf-8")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(
            "POST",
            path,
            body=raw,
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(len(raw)),
                "Authorization": f"Bearer {agent}-tok",
            },
        )
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        return resp.status, body
    finally:
        conn.close()


def test_task_claim_enforces_targets_and_returns_403(bus_server: tuple[Any, int]) -> None:
    _, port = bus_server
    status, _ = _post(
        port,
        "/task/create",
        {
            "task_id": "targeted-1",
            "targets": ["sakjules"],
            "shards": [{"shard_id": "s0", "input": "work"}],
        },
        agent="sakthai",
    )
    assert status == 200

    # Non-target agent is rejected with 403.
    status, body = _post(
        port,
        "/task/claim",
        {"task_id": "targeted-1", "shard_id": "s0"},
        agent="saksee",
    )
    assert status == 403
    assert body["status"] == "error"

    # Creator who is not in non-empty targets is also rejected with 403.
    status, _ = _post(
        port,
        "/task/claim",
        {"task_id": "targeted-1", "shard_id": "s0"},
        agent="sakthai",
    )
    assert status == 403

    # Listed target can claim the shard.
    status, body = _post(
        port,
        "/task/claim",
        {"task_id": "targeted-1", "shard_id": "s0"},
        agent="sakjules",
    )
    assert status == 200
    assert body["status"] == "ok"


def test_task_claim_allows_any_caller_when_targets_empty(bus_server: tuple[Any, int]) -> None:
    _, port = bus_server
    status, _ = _post(
        port,
        "/task/create",
        {
            "task_id": "open-1",
            "targets": [],
            "shards": [{"shard_id": "s0", "input": "work"}],
        },
        agent="sakthai",
    )
    assert status == 200

    status, body = _post(
        port,
        "/task/claim",
        {"task_id": "open-1", "shard_id": "s0"},
        agent="saksee",
    )
    assert status == 200
    assert body["status"] == "ok"


def test_task_list_and_status_are_scoped_to_caller(bus_server: tuple[Any, int]) -> None:
    _, port = bus_server
    _post(
        port,
        "/task/create",
        {"task_id": "t-jules", "targets": ["sakjules"], "shards": ["a"]},
        agent="sakthai",
    )
    _post(
        port,
        "/task/create",
        {"task_id": "t-open", "targets": [], "shards": ["b"]},
        agent="sakthai",
    )

    # Creator sees both tasks.
    status, creator_list = _post(port, "/task/list", {}, agent="sakthai")
    assert status == 200
    assert {t["task_id"] for t in creator_list["tasks"]} == {"t-jules", "t-open"}
    assert creator_list["count"] == 2

    # Target sees both the targeted task and the open task.
    status, target_list = _post(port, "/task/list", {}, agent="sakjules")
    assert status == 200
    assert {t["task_id"] for t in target_list["tasks"]} == {"t-jules", "t-open"}

    # Unrelated agent only sees the open task.
    status, other_list = _post(port, "/task/list", {}, agent="saksee")
    assert status == 200
    assert [t["task_id"] for t in other_list["tasks"]] == ["t-open"]
    assert other_list["count"] == 1

    # /task/status enforces the same visibility rule with 403.
    status, _ = _post(port, "/task/status", {"task_id": "t-jules"}, agent="sakthai")
    assert status == 200
    status, _ = _post(port, "/task/status", {"task_id": "t-jules"}, agent="sakjules")
    assert status == 200
    status, body = _post(port, "/task/status", {"task_id": "t-jules"}, agent="saksee")
    assert status == 403
    assert body["status"] == "error"
    status, _ = _post(port, "/task/status", {"task_id": "t-open"}, agent="saksee")
    assert status == 200


def test_save_tasks_caps_stored_tasks_keeping_most_recent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bus = _load_bus_module(f"_a2a_bus_cap_{tmp_path.name}")
    tasks_file = tmp_path / "tasks.json"
    monkeypatch.setattr(bus, "TASKS_FILE", str(tasks_file))

    assert bus.MAX_STORED_TASKS == 500
    total = bus.MAX_STORED_TASKS + 25
    tasks = [{"task_id": f"task-{i}"} for i in range(total)]
    bus.save_tasks(tasks)

    stored = bus.load_tasks()
    assert len(stored) == bus.MAX_STORED_TASKS
    assert stored[0]["task_id"] == "task-25"
    assert stored[-1]["task_id"] == f"task-{total - 1}"


def test_per_caller_sliding_window_rate_limit(
    bus_server: tuple[Any, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    bus, port = bus_server
    monkeypatch.setattr(bus, "RATE_LIMIT_MAX_REQUESTS", 3)
    monkeypatch.setattr(bus, "RATE_LIMIT_WINDOW_SECONDS", 60.0)

    now = [1000.0]
    monkeypatch.setattr(bus.time, "monotonic", lambda: now[0])

    # First 3 requests from sakthai succeed.
    for _ in range(3):
        status, _ = _post(port, "/status", {}, agent="sakthai")
        assert status == 200

    # 4th request within window returns 429.
    status, body = _post(port, "/status", {}, agent="sakthai")
    assert status == 429
    assert body["status"] == "error"

    # A different caller has an independent bucket and is unaffected.
    status, _ = _post(port, "/status", {}, agent="sakjules")
    assert status == 200

    # Advancing time past the window allows sakthai again.
    now[0] += 61.0
    status, _ = _post(port, "/status", {}, agent="sakthai")
    assert status == 200
