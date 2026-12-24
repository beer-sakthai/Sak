"""Unit tests for multi-agent goal delegation and dispatch in agent/tools.py."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from sakthai.agent.tools import Tool, tool_by_name
from sakthai.memory.store import MemoryStore


def test_decompose_and_dispatch_tool_metadata() -> None:
    tool = tool_by_name("decompose_and_dispatch")
    assert tool is not None
    assert isinstance(tool, Tool)
    assert tool.name == "decompose_and_dispatch"
    schema = tool.schema()
    assert "goal" in schema["input_schema"]["properties"]
    assert "stages" in schema["input_schema"]["properties"]
    assert "dry_run" in schema["input_schema"]["properties"]
    assert "goal" in schema["input_schema"]["required"]


def test_decompose_and_dispatch_dry_run_auto(tmp_path: Any) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    tool = tool_by_name("decompose_and_dispatch")
    assert tool is not None

    goal = "Release fine-tuned Qwen model with CI verification, model card, and web benchmarks"
    out = tool.handler({"goal": goal, "dry_run": True}, store)
    data = json.loads(out)
    assert data["status"] == "ok"
    assert data["dry_run"] is True
    assert data["goal"] == goal
    stages = data["stages"]
    assert len(stages) >= 3
    personas = [s["persona"] for s in stages]
    # Check that appropriate personas are assigned based on goal keywords
    assert "sakthai" in personas or "sakking" in personas

    # A dry run only reports the plan
    assert store.search_by_tag("delegation", limit=10) == []
    assert store.top_observations() == []


def test_decompose_and_dispatch_custom_stages(tmp_path: Any) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    tool = tool_by_name("decompose_and_dispatch")
    assert tool is not None

    stages = [
        {"persona": "sakking", "task": "Run tests and benchmark execution"},
        {"persona": "sakjules", "task": "Verify CI workflows and bandit security scans"},
    ]

    mock_result1 = MagicMock()
    mock_result1.text = "All tests passed with 98% coverage."
    mock_result1.iterations = 3
    mock_result1.usage = {"total_tokens": 150}

    mock_result2 = MagicMock()
    mock_result2.text = "GitHub Actions workflows green and clean."
    mock_result2.iterations = 2
    mock_result2.usage = {"total_tokens": 120}

    with patch("sakthai.agent.coordinator.run_persona_task") as mock_run:
        mock_run.side_effect = [mock_result1, mock_result2]
        out = tool.handler(
            {
                "goal": "Verify code quality and CI pipeline",
                "stages": stages,
                "dry_run": False,
            },
            store,
        )
        data = json.loads(out)
        assert data["status"] == "ok"
        assert data["dry_run"] is False
        assert len(data["dispatched_stages"]) == 2
        assert mock_run.call_count == 2

        # Check memory recorded
        obs = store.search_by_tag("delegation", limit=10)
        assert len(obs) >= 2


def _stages(count: int) -> list[dict[str, str]]:
    return [{"persona": "sakking", "task": "t"}] * count


def test_decompose_and_dispatch_rejects_too_many_stages() -> None:
    tool = tool_by_name("decompose_and_dispatch")
    assert tool is not None
    assert tool.schema()["input_schema"]["properties"]["stages"]["maxItems"] == 6
    with (
        patch("sakthai.agent.coordinator.run_persona_task") as run,
        MemoryStore(":memory:") as store,
        pytest.raises(ValueError, match="at most 6"),
    ):
        tool.handler({"goal": "g", "stages": _stages(7)}, store)
    run.assert_not_called()


def test_decompose_and_dispatch_stages_share_one_time_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr("sakthai.agent.tools.time.monotonic", lambda: now[0])
    budgets: list[float] = []

    def fake_run(**kwargs: Any) -> MagicMock:
        budgets.append(kwargs["max_seconds"])
        now[0] += 200
        return MagicMock(text="ok", iterations=1, usage={})

    monkeypatch.setattr("sakthai.agent.coordinator.run_persona_task", fake_run)
    tool = tool_by_name("decompose_and_dispatch")
    assert tool is not None
    with MemoryStore(":memory:") as store:
        result = json.loads(tool.handler({"goal": "g", "stages": _stages(6)}, store))

    assert budgets == [300.0, 100.0]
    assert result["status"] == "partial"
    assert [s.get("status") for s in result["dispatched_stages"]] == [None, None] + [
        "skipped: time budget"
    ] * 4
