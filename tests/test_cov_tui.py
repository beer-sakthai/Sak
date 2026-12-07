"""Coverage-closing tests for ``sakthai.agent.tui`` (modal buttons, confirm flow, cancel)."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest
from textual.widgets import Input

import sakthai.agent.tui as tui_mod
from sakthai.agent.loop import AgentResult
from sakthai.agent.tui import SakThaiApp
from sakthai.memory.store import MemoryStore


@pytest.fixture(autouse=True)
def _sandbox_home(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / "home"))


def _app() -> SakThaiApp:
    return SakThaiApp(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="sakthai",
        provider="ollama",
        caveman=None,
        with_skills=(),
        store=MemoryStore(":memory:"),
    )


def _gated_agent(gate: threading.Event):
    def _fake(task: str, **kwargs: Any) -> AgentResult:
        gate.wait(timeout=10)
        return AgentResult(text=task, iterations=1, stop_reason="end", messages=[])

    return _fake


async def _wait_for(pilot: Any, predicate: Any, attempts: int = 300) -> None:
    for _ in range(attempts):
        if predicate():
            return
        await pilot.pause(0.01)
    raise AssertionError("timed out")


@pytest.mark.asyncio
async def test_modal_button_press_maps_ids_to_choices() -> None:
    app = _app()
    async with app.run_test() as pilot:
        results: list[str | None] = []
        for button_id, expected in (
            ("btn_allow", "y"),
            ("btn_always", "a"),
            ("btn_deny", "n"),
        ):
            modal = tui_mod.ConfirmModalScreen("run_command", {"command": "ls"}, "sakthai")
            app.push_screen(modal, results.append)
            await pilot.pause()
            modal.on_button_pressed(SimpleNamespace(button=SimpleNamespace(id=button_id)))  # type: ignore[arg-type]
            await pilot.pause()
            assert results[-1] == expected
        assert results == ["y", "a", "n"]
    app.store.close()


@pytest.mark.asyncio
async def test_tool_widget_finish_without_timer_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    widget = tui_mod.ToolCallWidget("read_file", {"path": "x"}, "sakthai")
    widget._stop_timer()  # timer is None -> no-op branch
    assert widget._timer is None
    rendered: list[object] = []
    monkeypatch.setattr(widget, "update", rendered.append)
    widget.finish({"name": "read_file", "input": {"path": "x"}})
    assert widget._timer is None
    assert len(rendered) == 1


@pytest.mark.asyncio
async def test_unhandled_slash_command_runs_a_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def _fake(task: str, **kwargs: Any) -> AgentResult:
        seen.append(task)
        return AgentResult(text="ok", iterations=1, stop_reason="end", messages=[])

    monkeypatch.setattr(tui_mod, "run_agent", _fake)
    app = _app()
    async with app.run_test() as pilot:
        app._submit("/definitely-not-a-command")
        await _wait_for(pilot, lambda: seen and app._active_reply is None)
        assert seen == ["/definitely-not-a-command"]
    app.store.close()


@pytest.mark.asyncio
async def test_stale_tool_start_is_ignored() -> None:
    app = _app()
    async with app.run_test() as pilot:
        stale = tui_mod.ReplyView("sakthai", None)
        before = len(app.query_one("#conversation").children)
        app._apply_tool_start(stale, {"name": "read_file", "input": {}})
        await pilot.pause()
        assert len(app.query_one("#conversation").children) == before
        assert app._current_tool_widget is None
    app.store.close()


@pytest.mark.asyncio
async def test_cancel_clears_pending_confirm_and_tool_widget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = threading.Event()
    monkeypatch.setattr(tui_mod, "run_agent", _gated_agent(gate))
    app = _app()
    async with app.run_test() as pilot:
        app._submit("hi")
        await pilot.pause()
        event = threading.Event()
        widget = tui_mod.ToolCallWidget("read_file", {}, "sakthai")
        app._pending_confirm_event = event
        app._current_tool_widget = widget
        app.action_cancel_turn()
        await pilot.pause()
        assert event.is_set()
        assert app._pending_confirm_event is None
        assert app._current_tool_widget is None
        assert app._active_reply is None
        assert app.query_one("#compose", Input).disabled is False
        gate.set()
        await pilot.pause(0.05)
    app.store.close()


@pytest.mark.asyncio
async def test_turn_success_and_error_stop_running_tool_widget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = threading.Event()
    monkeypatch.setattr(tui_mod, "run_agent", _gated_agent(gate))
    app = _app()
    async with app.run_test() as pilot:
        app._submit("one")
        await pilot.pause()
        reply = app._active_reply
        assert reply is not None
        app._current_tool_widget = tui_mod.ToolCallWidget("read_file", {}, "sakthai")
        app._apply_turn_success(
            reply,
            AgentResult(text="x", iterations=1, stop_reason="end", messages=[{"role": "ok"}]),
        )
        assert app._current_tool_widget is None
        assert app.prior_messages == [{"role": "ok"}]
        assert app._active_reply is None

        app._submit("two")
        await pilot.pause()
        reply2 = app._active_reply
        assert reply2 is not None
        app._current_tool_widget = tui_mod.ToolCallWidget("read_file", {}, "sakthai")
        app._apply_turn_error(reply2, RuntimeError("bad"))
        assert app._current_tool_widget is None
        assert app._active_reply is None
        assert "bad" in str(reply2.content)  # type: ignore[attr-defined]
        gate.set()
        await pilot.pause(0.05)
    app.store.close()


@pytest.mark.asyncio
async def test_on_confirm_modal_allow_always_deny(monkeypatch: pytest.MonkeyPatch) -> None:
    answers: list[bool] = []
    proceed = threading.Event()

    def _fake(task: str, **kwargs: Any) -> AgentResult:
        confirm = kwargs["on_confirm"]
        answers.append(confirm("run_command", {"command": "ls"}))  # modal -> y
        answers.append(confirm("edit", {"p": 1}))  # modal -> a
        answers.append(confirm("edit", {"p": 2}))  # session-allowed, no modal
        answers.append(confirm("forget", {"id": 1}))  # modal -> n
        proceed.set()
        return AgentResult(text="done", iterations=1, stop_reason="end", messages=[])

    monkeypatch.setattr(tui_mod, "run_agent", _fake)
    app = _app()
    async with app.run_test() as pilot:
        app._submit("go")
        for key in ("y", "a", "n"):
            await _wait_for(pilot, lambda: isinstance(app.screen, tui_mod.ConfirmModalScreen))
            await pilot.press(key)
            await pilot.pause()
        await _wait_for(pilot, proceed.is_set)
        await _wait_for(pilot, lambda: app._active_reply is None)
        assert answers == [True, True, True, False]
        assert app._session_allowed_tools == {"edit"}
        assert app._pending_confirm_event is None
    app.store.close()
