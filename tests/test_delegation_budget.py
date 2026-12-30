"""Delegated runs share one budget across threads and nesting (2026-12-30 audit, SEC-05)."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from sakthai.agent import coordinator, runstate
from sakthai.agent.loop import AgentError, AgentResult, run_agent
from sakthai.agent.runstate import (
    MAX_DELEGATED_RUNS,
    RunBudget,
    current_run_budget,
    shared_run_budget,
)
from sakthai.agent.tools import Tool, tool_by_name
from sakthai.memory.store import MemoryStore
from sakthai.team.engine import run_pipeline, stream_pipeline_events
from sakthai.team.models import PipelineDefinition, PipelineStep


def _result(text: str = "ok") -> AgentResult:
    return AgentResult(text=text, iterations=1, stop_reason="end_turn", tool_calls=[], usage={})


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Replace the model run; record what each delegated run was started with."""
    seen: list[dict[str, Any]] = []

    def fake(**kwargs: Any) -> AgentResult:
        seen.append(
            {
                "persona": kwargs["persona"],
                "chain": coordinator.get_delegation_chain(),
                "budget": current_run_budget(),
            }
        )
        return _result()

    monkeypatch.setattr(coordinator, "run_agent", fake)
    return seen


def _pipeline(count: int, *, parallel: bool, persona: str = "saksee") -> PipelineDefinition:
    steps = tuple(
        PipelineStep(
            name=f"s{i}",
            persona=persona,
            prompt_template="{task}",
            parallel_group="g" if parallel else None,
        )
        for i in range(count)
    )
    return PipelineDefinition(name="p", description="", steps=steps)


# -- the budget itself ----------------------------------------------------


def test_run_count_is_exact_under_threads() -> None:
    budget = RunBudget(max_runs=50)
    granted: list[bool] = []

    def take() -> None:
        for _ in range(20):
            granted.append(budget.refuse_reason() is None)

    threads = [threading.Thread(target=take) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(granted) == 50


def test_clip_returns_the_shorter_time() -> None:
    assert RunBudget().clip(None) is None
    assert RunBudget().clip(5) == 5
    assert RunBudget(max_seconds=100).clip(5) == 5
    for asked in (None, 500):
        clipped = RunBudget(max_seconds=100).clip(asked)
        assert clipped is not None and 90 < clipped <= 100


def test_nested_scope_reuses_the_outer_budget() -> None:
    with shared_run_budget(10, max_runs=1) as outer:
        with shared_run_budget(10_000, max_runs=99) as inner:
            assert inner is outer
        assert current_run_budget() is outer
    assert current_run_budget() is None


# -- delegation -----------------------------------------------------------


def test_refused_run_does_no_work(
    runs: list[dict[str, Any]], store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolved: list[str] = []
    original = coordinator.resolve_persona_agent_kwargs

    def spy(persona: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        resolved.append(persona)
        return original(persona, *args, **kwargs)

    monkeypatch.setattr(coordinator, "resolve_persona_agent_kwargs", spy)
    with shared_run_budget(max_runs=1):
        coordinator.run_persona_task("saksee", "a", store=store)
        with pytest.raises(coordinator.DelegationBudgetError, match="limit of 1"):
            coordinator.run_persona_task("saksit", "b", store=store)
    with (
        shared_run_budget(max_seconds=0),
        pytest.raises(coordinator.DelegationBudgetError, match="time budget"),
    ):
        coordinator.run_persona_task("saksit", "c", store=store)
    assert resolved == ["saksee"]
    assert len(runs) == 1


def _text_client() -> Any:
    response = SimpleNamespace(
        stop_reason="end_turn", content=[SimpleNamespace(type="text", text="ok")], usage=None
    )
    return SimpleNamespace(messages=SimpleNamespace(create=lambda **_: response))


def _tool_then_text_client(name: str) -> Any:
    block = SimpleNamespace(type="tool_use", id="t", name=name, input={})
    responses = [
        SimpleNamespace(stop_reason="tool_use", content=[block, block], usage=None),
        _text_client().messages.create(),
    ]
    return SimpleNamespace(messages=SimpleNamespace(create=lambda **_: responses.pop(0)))


def test_sibling_delegations_of_one_run_share_its_budget(store: MemoryStore) -> None:
    budgets: list[RunBudget | None] = []

    def probe(_args: dict[str, Any], _store: MemoryStore) -> str:
        budgets.append(current_run_budget())
        return "x"

    tool = Tool("probe", "p", {"type": "object", "properties": {}}, probe)
    run_agent(
        "t",
        client=_tool_then_text_client("probe"),
        store=store,
        provider="anthropic",
        tools=(tool,),
        max_seconds=60,
    )
    assert len(budgets) == 2
    assert budgets[0] is budgets[1]
    assert budgets[0] is not None and budgets[0].deadline is not None
    assert current_run_budget() is None


def test_child_run_gets_only_the_time_its_parent_has_left(store: MemoryStore) -> None:
    kwargs: dict[str, Any] = {"client": _text_client(), "store": store, "provider": "anthropic"}
    with (
        shared_run_budget(max_seconds=0),
        pytest.raises(AgentError, match="time budget exhausted"),
    ):
        run_agent("t", max_seconds=600, **kwargs)
    with shared_run_budget(max_seconds=60):
        assert run_agent("t", max_seconds=600, **kwargs).text == "ok"


def test_decompose_keeps_finished_stages_when_the_budget_runs_out(
    runs: list[dict[str, Any]], store: MemoryStore
) -> None:
    tool = tool_by_name("decompose_and_dispatch")
    assert tool is not None
    stages = [{"persona": p, "task": "t"} for p in ("saksee", "saksit")]
    with shared_run_budget(max_runs=1):
        payload = json.loads(tool.handler({"goal": "g", "stages": stages}, store))
    assert payload["status"] == "partial"
    first, second = payload["dispatched_stages"]
    assert first["result_summary"] == "ok"
    assert second["status"].startswith("skipped:")
    assert len(runs) == 1


# -- fan-out --------------------------------------------------------------


def test_parallel_tasks_share_a_budget_and_a_worker_cap(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    lock = threading.Lock()
    active = peak = 0
    budgets: set[int] = set()

    def fake(**_: Any) -> AgentResult:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            budgets.add(id(current_run_budget()))
        time.sleep(0.01)
        with lock:
            active -= 1
        return _result()

    monkeypatch.setattr(coordinator, "run_agent", fake)
    tasks = [{"persona": "saksee", "task": "t"}] * (MAX_DELEGATED_RUNS + 3)
    results = coordinator.run_parallel_persona_tasks(tasks, max_workers=100, store=store)

    assert peak <= coordinator.MAX_PARALLEL_RUNS
    assert len(budgets) == 1
    assert [r.stop_reason for r in results].count("error") == 3


@pytest.mark.parametrize("parallel", [True, False])
def test_pipeline_steps_share_one_budget(
    runs: list[dict[str, Any]], store: MemoryStore, parallel: bool
) -> None:
    assert run_pipeline(_pipeline(3, parallel=parallel), "t", store=store).success
    assert len({id(r["budget"]) for r in runs}) == 1
    assert runs[0]["budget"].deadline is not None


@pytest.mark.parametrize("parallel", [True, False])
def test_pipeline_out_of_time_starts_no_step(
    runs: list[dict[str, Any]], store: MemoryStore, parallel: bool
) -> None:
    result = run_pipeline(_pipeline(2, parallel=parallel), "t", store=store, max_seconds=0)
    assert not result.success
    assert runs == []
    assert "time budget" in (result.steps[0].error_message or "")


def test_pipeline_with_too_many_steps_is_refused(runs: list[dict[str, Any]]) -> None:
    with pytest.raises(ValueError, match="at most"):
        run_pipeline(_pipeline(MAX_DELEGATED_RUNS + 1, parallel=True), "t")
    assert runs == []


def test_pipeline_worker_cap(monkeypatch: pytest.MonkeyPatch, store: MemoryStore) -> None:
    import concurrent.futures

    sizes: list[int] = []
    original = concurrent.futures.ThreadPoolExecutor

    def spy(max_workers: int) -> Any:
        sizes.append(max_workers)
        return original(max_workers=max_workers)

    monkeypatch.setattr(concurrent.futures, "ThreadPoolExecutor", spy)
    monkeypatch.setattr(coordinator, "run_agent", lambda **_: _result())
    run_pipeline(_pipeline(20, parallel=True), "t", store=store)
    assert sizes == [coordinator.MAX_PARALLEL_RUNS]


@pytest.mark.parametrize("streaming", [True, False])
def test_delegation_chain_survives_the_thread_boundary(
    runs: list[dict[str, Any]], store: MemoryStore, streaming: bool
) -> None:
    """A step may not call a persona that is already delegating, whatever thread it is on."""
    token = coordinator._DELEGATION_CHAIN.set(("saksee",))
    try:
        with runstate.shared_run_budget() as budget:
            for persona, allowed in (("saksee", False), ("saksit", True)):
                pipeline = _pipeline(2, parallel=True, persona=persona)
                if streaming:
                    events = list(stream_pipeline_events(pipeline, "t", store=store))
                    assert events[-1]["success"] is allowed
                else:
                    assert run_pipeline(pipeline, "t", store=store).success is allowed
    finally:
        coordinator._DELEGATION_CHAIN.reset(token)
    assert [r["chain"] for r in runs] == [("saksee", "saksit")] * 2
    assert all(r["budget"] is budget for r in runs)
