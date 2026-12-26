"""Focused unit tests for family recall/search, delegation, and goal decomposition tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from sakthai.agent import tools as agent_tools
from sakthai.memory.store import MemoryStore


@pytest.fixture(autouse=True)
def _isolated_home(sakthai_home: Path) -> Path:
    return sakthai_home


def test_family_recall_and_search_format_facts_and_observations(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    fact_with_key = MagicMock(
        persona="sakthai",
        fact=MagicMock(id=1, kind="fact", key="hub_org", value="beer-sakthai"),
    )
    fact_no_key = MagicMock(
        persona="sakjules",
        fact=MagicMock(id=2, kind="note", key=None, value="ci floor is 96%"),
    )
    obs = MagicMock(
        persona="saktan",
        observation=MagicMock(id=7, weight=0.92, summary="Daily vacuum completed"),
    )

    class _FakeFamilyView:
        def __init__(self, personas: tuple[str, ...] | None = None) -> None:
            self.personas = personas

        def __enter__(self) -> _FakeFamilyView:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def list_facts(self, limit: int = 50) -> list[Any]:
            return [fact_with_key, fact_no_key]

        def top_observations(self, limit: int = 50) -> list[Any]:
            return [obs]

        def search(self, query: str, limit: int = 50) -> tuple[list[Any], list[Any]]:
            if query == "empty":
                return [], []
            return [fact_with_key, fact_no_key], [obs]

    monkeypatch.setattr("sakthai.memory.merged.FamilyMemoryView", _FakeFamilyView)

    recall_out = agent_tools._family_recall({"personas": ["sakthai", "sakjules"]}, store)
    assert "Family Facts (2):" in recall_out
    assert "[sakthai] [fact] hub_org: beer-sakthai" in recall_out
    assert "[sakjules] [note] ci floor is 96%" in recall_out
    assert "Family Observations (1):" in recall_out
    assert "[saktan] (0.92) Daily vacuum completed" in recall_out

    search_out = agent_tools._family_search({"query": "ci", "limit": 10}, store)
    assert "Matching Family Facts (2):" in search_out
    assert "[sakthai] [fact] hub_org: beer-sakthai" in search_out
    assert "[sakjules] [note] ci floor is 96%" in search_out
    assert "Matching Family Observations (1):" in search_out
    assert "[saktan] (0.92) Daily vacuum completed" in search_out

    miss_out = agent_tools._family_search({"query": "empty"}, store)
    assert "No family memory matches found for 'empty'" in miss_out

    with pytest.raises(ValueError, match="`query` is required"):
        agent_tools._family_search({"query": "   "}, store)

    class _EmptyFamilyView(_FakeFamilyView):
        def list_facts(self, limit: int = 50) -> list[Any]:
            return []

        def top_observations(self, limit: int = 50) -> list[Any]:
            return []

    monkeypatch.setattr("sakthai.memory.merged.FamilyMemoryView", _EmptyFamilyView)
    assert agent_tools._family_recall({}, store) == "Family memory is empty."


def test_delegate_to_persona_validation_and_options(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    captured: list[dict[str, Any]] = []

    def _fake_run_persona_task(**kwargs: Any) -> MagicMock:
        captured.append(kwargs)
        return MagicMock(text="Completed delegation", iterations=2, usage={"total_tokens": 321})

    monkeypatch.setattr("sakthai.agent.coordinator.run_persona_task", _fake_run_persona_task)

    with pytest.raises(ValueError, match="`persona` is required"):
        agent_tools._delegate_to_persona({"persona": "", "task": "do it"}, store)
    with pytest.raises(ValueError, match="`task` is required"):
        agent_tools._delegate_to_persona({"persona": "sakking", "task": "  "}, store)

    out_valid = agent_tools._delegate_to_persona(
        {
            "persona": " SakKing ",
            "task": "Run tests",
            "with_skills": ["SakKing-runner"],
            "max_iterations": "4",
            "allow_mcp": False,
        },
        store,
    )
    assert "Delegated Task Result ( SAKKING ):" in out_valid
    assert "Completed delegation" in out_valid
    assert "[Iterations: 2, Tokens: 321]" in out_valid
    assert captured[-1] == {
        "persona": "sakking",
        "task": "Run tests",
        "with_skills": ("SakKing-runner",),
        "max_iterations": 4,
        "allow_mcp": False,
        "caller_store": store,
        "untrusted_task": True,
    }

    # Invalid max_iterations is suppressed to None without raising
    agent_tools._delegate_to_persona(
        {"persona": "sakjules", "task": "Audit CI", "max_iterations": "not-an-int"},
        store,
    )
    assert captured[-1]["max_iterations"] is None
    assert "allow_mcp" not in captured[-1]


def test_decompose_and_dispatch_all_branches(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    with pytest.raises(ValueError, match="`goal` is required"):
        agent_tools._decompose_and_dispatch({"goal": "   "}, store)

    # 1. All 6 keyword categories hit in one dry_run goal
    broad_goal = (
        "Release HF model, implement code test, verify GitHub CI security, "
        "web benchmark research, update README model card, and run SQLite ops cron"
    )
    dry_all = json.loads(
        agent_tools._decompose_and_dispatch({"goal": broad_goal, "dry_run": True}, store)
    )
    assert dry_all["status"] == "ok"
    assert dry_all["dry_run"] is True
    assert dry_all["total_stages"] == 6
    assert [s["persona"] for s in dry_all["stages"]] == [
        "sakthai",
        "sakking",
        "sakjules",
        "saksee",
        "saksit",
        "saktan",
    ]

    # 2. Fewer than 3 keyword matches falls back to standard 3-stage core pipeline
    fallback_dry = json.loads(
        agent_tools._decompose_and_dispatch(
            {"goal": "Clean up backlog items", "dry_run": True}, store
        )
    )
    assert fallback_dry["total_stages"] == 3
    assert [s["persona"] for s in fallback_dry["stages"]] == ["sakthai", "sakking", "sakjules"]

    # 3. Explicit stages (with malformed entries skipped) executed live via run_persona_task
    dispatched: list[dict[str, Any]] = []

    def _fake_run(**kwargs: Any) -> MagicMock:
        dispatched.append(kwargs)
        return MagicMock(text=f"done:{kwargs['persona']}", iterations=1, usage={"total_tokens": 50})

    monkeypatch.setattr("sakthai.agent.coordinator.run_persona_task", _fake_run)

    live_res = json.loads(
        agent_tools._decompose_and_dispatch(
            {
                "goal": "Custom two-stage workflow",
                "dry_run": False,
                "stages": [
                    "malformed-entry",
                    {"persona": "saksee"},  # missing task
                    {
                        "persona": "SakSee",
                        "task": "Inspect docs",
                        "skills": ["web"],
                        "max_iterations": 2,
                    },
                    {"stage": 9, "persona": "saksit", "task": "Draft summary"},
                ],
            },
            store,
        )
    )
    assert live_res["status"] == "ok"
    assert live_res["dry_run"] is False
    assert live_res["total_stages"] == 2
    assert len(dispatched) == 2
    assert dispatched[0]["persona"] == "saksee"
    assert dispatched[0]["max_iterations"] == 2
    assert live_res["dispatched_stages"][1]["stage"] == 9
    assert live_res["dispatched_stages"][1]["result_summary"] == "done:saksit"
