"""Tests for sakthai.agent.chat — persona identity, rendering, and the chat loop."""

from __future__ import annotations

import io
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from rich.console import Console

import sakthai.cli.chat as chat_cli
from sakthai import config
from sakthai.agent import chat as chat_agent
from sakthai.agent.loop import AgentError, AgentResult
from sakthai.cli import main
from sakthai.memory.store import MemoryStore


@pytest.fixture(autouse=True)
def _isolated_home(sakthai_home: Path) -> Path:
    return sakthai_home


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_load_persona_soul_reads_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    persona_dir = tmp_path / "saksee"
    persona_dir.mkdir()
    (persona_dir / "SOUL.md").write_text("  SakSee identity text.  \n", encoding="utf-8")
    monkeypatch.setattr(config, "PERSONAS_DIR", tmp_path)
    assert chat_agent.load_persona_soul("saksee") == "SakSee identity text."


def test_load_persona_soul_missing_file_returns_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(config, "PERSONAS_DIR", tmp_path)
    with caplog.at_level(logging.WARNING):
        result = chat_agent.load_persona_soul("ghost")
    assert result == ""
    assert "ghost" in caplog.text


def test_persona_labels_and_colors_cover_all_six_personas() -> None:
    assert set(chat_agent.PERSONA_LABELS) == set(config.PERSONA_NAMES)
    assert set(chat_agent.PERSONA_COLORS) == set(config.PERSONA_NAMES)


def _console() -> Console:
    return Console(file=io.StringIO(), force_terminal=False, width=100)


def test_render_user_turn_prints_the_text() -> None:
    console = _console()
    chat_agent.render_user_turn(console, "what's in memory?")
    assert "what's in memory?" in console.file.getvalue()  # type: ignore[union-attr]


def test_tool_renderer_prints_name_input_and_output_preview() -> None:
    console = _console()
    on_event = chat_agent.make_tool_renderer(console)
    on_event(
        "tool_call",
        {
            "name": "recall",
            "input": {"query": "*"},
            "is_error": False,
            "output_preview": "3 facts found",
        },
    )
    output = console.file.getvalue()  # type: ignore[union-attr]
    assert "recall" in output
    assert "3 facts found" in output


def test_tool_renderer_ignores_non_tool_events() -> None:
    console = _console()
    on_event = chat_agent.make_tool_renderer(console)
    on_event("iteration", {"n": 1, "stop_reason": "tool_use"})
    assert console.file.getvalue() == ""  # type: ignore[union-attr]


def test_token_renderer_prints_persona_label_once_then_streams_tokens() -> None:
    console = _console()
    on_token = chat_agent.make_token_renderer(console, "sakking")
    on_token("Hello")
    on_token(" there")
    output = console.file.getvalue()  # type: ignore[union-attr]
    assert output.count("SakKing") == 1
    assert "Hello there" in output


def test_render_error_prints_the_exception_message() -> None:
    console = _console()
    chat_agent.render_error(console, RuntimeError("no credentials"))
    assert "no credentials" in console.file.getvalue()  # type: ignore[union-attr]


def test_render_cancelled_prints_a_marker() -> None:
    console = _console()
    chat_agent.render_cancelled(console)
    assert "cancelled" in console.file.getvalue().lower()  # type: ignore[union-attr]


def test_tool_renderer_emits_no_ansi_codes_when_not_a_terminal() -> None:
    console = _console()
    assert console.is_terminal is False
    on_event = chat_agent.make_tool_renderer(console)
    on_event(
        "tool_call",
        {"name": "recall", "input": {}, "is_error": False, "output_preview": "ok"},
    )
    output = console.file.getvalue()  # type: ignore[union-attr]
    assert "\x1b[" not in output


def test_status_line_reports_model_tools_and_fact_count(store: MemoryStore) -> None:
    store.add_fact("v1", kind="note", key="k1")
    line = chat_agent.status_line(store, "claude-opus-4-8", 5)
    assert "claude-opus-4-8" in line
    assert "5 tools" in line
    assert "1 facts" in line


def _make_scripted_input(lines: list[str | None]) -> Callable[[], str | None]:
    it = iter(lines)

    def _read() -> str | None:
        try:
            return next(it)
        except StopIteration:
            return None

    return _read


def test_run_chat_threads_history_across_turns(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    seen_history: list[list[dict[str, Any]]] = []

    def fake_run_agent(
        task: str, *, history: list[dict[str, Any]] | None = None, **kwargs: Any
    ) -> AgentResult:
        seen_history.append(list(history) if history else [])
        return AgentResult(
            text=f"reply to {task}",
            iterations=1,
            stop_reason="end_turn",
            messages=[
                *(history or []),
                {"role": "user", "content": task},
                {"role": "assistant", "content": f"reply to {task}"},
            ],
        )

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="claude-opus-4-8",
        provider="anthropic",
        caveman=None,
        with_skills=(),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["hi", "again", None]),
    )
    assert seen_history[0] == []
    assert seen_history[1][-2] == {"role": "user", "content": "hi"}
    assert seen_history[1][-1] == {"role": "assistant", "content": "reply to hi"}


def test_run_chat_exits_on_slash_exit(monkeypatch: pytest.MonkeyPatch, store: MemoryStore) -> None:
    calls: list[str] = []

    def fake_run_agent(task: str, **kwargs: Any) -> AgentResult:
        calls.append(task)
        return AgentResult(text="ok", iterations=1, stop_reason="end_turn", messages=[])

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="m",
        provider=None,
        caveman=None,
        with_skills=(),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["hello", "/exit", "should not run"]),
    )
    assert calls == ["hello"]


def test_run_chat_stops_on_eof(monkeypatch: pytest.MonkeyPatch, store: MemoryStore) -> None:
    calls: list[str] = []

    def fake_run_agent(task: str, **kwargs: Any) -> AgentResult:
        calls.append(task)
        return AgentResult(text="ok", iterations=1, stop_reason="end_turn", messages=[])

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="m",
        provider=None,
        caveman=None,
        with_skills=(),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["hello", None]),
    )
    assert calls == ["hello"]


def test_run_chat_skips_blank_input(monkeypatch: pytest.MonkeyPatch, store: MemoryStore) -> None:
    calls: list[str] = []

    def fake_run_agent(task: str, **kwargs: Any) -> AgentResult:
        calls.append(task)
        return AgentResult(text="ok", iterations=1, stop_reason="end_turn", messages=[])

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="m",
        provider=None,
        caveman=None,
        with_skills=(),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["   ", "hi", None]),
    )
    assert calls == ["hi"]


def test_run_chat_survives_agent_error(monkeypatch: pytest.MonkeyPatch, store: MemoryStore) -> None:
    calls: list[str] = []

    def fake_run_agent(task: str, **kwargs: Any) -> AgentResult:
        calls.append(task)
        if task == "bad":
            raise AgentError("no credentials")
        return AgentResult(text="ok", iterations=1, stop_reason="end_turn", messages=[])

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="m",
        provider=None,
        caveman=None,
        with_skills=(),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["bad", "good", None]),
    )
    assert calls == ["bad", "good"]


def test_run_chat_preserves_history_after_a_failed_turn(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    calls: list[str] = []
    seen_history: list[list[dict[str, Any]] | None] = []
    results: dict[str, AgentResult] = {}

    def fake_run_agent(
        task: str, *, history: list[dict[str, Any]] | None = None, **kwargs: Any
    ) -> AgentResult:
        calls.append(task)
        seen_history.append(history)
        if task == "bad":
            raise AgentError("boom")
        result = AgentResult(
            text=f"reply to {task}",
            iterations=1,
            stop_reason="end_turn",
            messages=[
                *(history or []),
                {"role": "user", "content": task},
                {"role": "assistant", "content": f"reply to {task}"},
            ],
        )
        results[task] = result
        return result

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="m",
        provider=None,
        caveman=None,
        with_skills=(),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["good1", "bad", "good2", None]),
    )
    assert calls == ["good1", "bad", "good2"]
    # The "bad" turn raised before reassigning prior_messages, so the history
    # seen by "good2" must still be exactly what "good1" returned — untouched
    # by the intervening failure.
    assert seen_history[2] == results["good1"].messages


def test_run_chat_survives_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    calls: list[str] = []

    def fake_run_agent(task: str, **kwargs: Any) -> AgentResult:
        calls.append(task)
        if task == "cancel-me":
            raise KeyboardInterrupt
        return AgentResult(text="ok", iterations=1, stop_reason="end_turn", messages=[])

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="m",
        provider=None,
        caveman=None,
        with_skills=(),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["cancel-me", "next", None]),
    )
    assert calls == ["cancel-me", "next"]


def test_run_chat_forwards_persona_and_skills_to_run_agent(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    received: dict[str, Any] = {}

    def fake_run_agent(task: str, **kwargs: Any) -> AgentResult:
        received.update(kwargs)
        return AgentResult(text="ok", iterations=1, stop_reason="end_turn", messages=[])

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakking",
        soul_text="SakKing Agent · Runner.",
        tools=(),
        model="claude-opus-4-8",
        provider="anthropic",
        caveman="lite",
        with_skills=("some-skill",),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["hi", None]),
    )
    assert received["system_prompt_prefix"] == "SakKing Agent · Runner."
    assert received["caveman"] == "lite"
    assert received["skills"] == ["some-skill"]
    assert received["store"] is store


def test_chat_loads_persona_soul_and_invokes_run_chat(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    persona_dir = tmp_path / "sakking"
    persona_dir.mkdir()
    (persona_dir / "SOUL.md").write_text("SakKing Agent · Runner.", encoding="utf-8")
    monkeypatch.setattr(config, "PERSONAS_DIR", tmp_path)

    calls: list[dict[str, Any]] = []

    def fake_run_chat(**kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(chat_cli, "run_chat", fake_run_chat)
    monkeypatch.setattr(chat_cli, "_make_read_input", lambda: lambda: None)

    result = runner.invoke(main, ["chat", "--persona", "sakking", "--no-mcp"])

    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    assert calls[0]["persona"] == "sakking"
    assert calls[0]["soul_text"] == "SakKing Agent · Runner."
    assert calls[0]["with_skills"] == ()


def test_chat_defaults_to_sakthai_persona(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    persona_dir = tmp_path / "sakthai"
    persona_dir.mkdir()
    (persona_dir / "SOUL.md").write_text("SakThai identity.", encoding="utf-8")
    monkeypatch.setattr(config, "PERSONAS_DIR", tmp_path)

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(chat_cli, "run_chat", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(chat_cli, "_make_read_input", lambda: lambda: None)

    result = runner.invoke(main, ["chat", "--no-mcp"])

    assert result.exit_code == 0, result.output
    assert calls[0]["persona"] == "sakthai"


def test_chat_rejects_invalid_persona(runner: CliRunner) -> None:
    result = runner.invoke(main, ["chat", "--persona", "notreal", "--no-mcp"])
    assert result.exit_code != 0
    assert "notreal" in result.output


def test_chat_forwards_model_provider_caveman_and_skills(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    persona_dir = tmp_path / "sakthai"
    persona_dir.mkdir()
    (persona_dir / "SOUL.md").write_text("id", encoding="utf-8")
    monkeypatch.setattr(config, "PERSONAS_DIR", tmp_path)

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(chat_cli, "run_chat", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(chat_cli, "_make_read_input", lambda: lambda: None)

    result = runner.invoke(
        main,
        [
            "chat",
            "--no-mcp",
            "--model",
            "gpt-4o",
            "--provider",
            "openai",
            "--caveman",
            "lite",
            "--with-skills",
            "skill-a",
            "--with-skills",
            "skill-b",
        ],
    )

    assert result.exit_code == 0, result.output
    assert calls[0]["model"] == "gpt-4o"
    assert calls[0]["provider"] == "openai"
    assert calls[0]["caveman"] == "lite"
    assert calls[0]["with_skills"] == ("skill-a", "skill-b")


def test_chat_accepts_huggingface_provider(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    persona_dir = tmp_path / "sakthai"
    persona_dir.mkdir()
    (persona_dir / "SOUL.md").write_text("id", encoding="utf-8")
    monkeypatch.setattr(config, "PERSONAS_DIR", tmp_path)

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(chat_cli, "run_chat", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(chat_cli, "_make_read_input", lambda: lambda: None)

    result = runner.invoke(
        main,
        [
            "chat",
            "--no-mcp",
            "--model",
            "meta-llama/Llama-3.1-8B-Instruct",
            "--provider",
            "huggingface",
        ],
    )

    assert result.exit_code == 0, result.output
    assert calls[0]["provider"] == "huggingface"


# ---------------------------------------------------------------------------
# _make_read_input — the prompt_toolkit-backed REPL reader
# ---------------------------------------------------------------------------


def test_make_read_input_returns_prompt_value(monkeypatch: pytest.MonkeyPatch) -> None:
    import prompt_toolkit

    class _FakeSession:
        def prompt(self, text: str) -> str:
            assert text == "> "
            return "hello"

    monkeypatch.setattr(prompt_toolkit, "PromptSession", _FakeSession)
    read = chat_cli._make_read_input()
    assert read() == "hello"


def test_make_read_input_eof_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    import prompt_toolkit

    class _EOFSession:
        def prompt(self, text: str) -> str:
            raise EOFError

    monkeypatch.setattr(prompt_toolkit, "PromptSession", _EOFSession)
    read = chat_cli._make_read_input()
    assert read() is None


def test_tool_running_trace_and_elapsed_trace() -> None:
    running = chat_agent.tool_running_trace(
        {"name": "run_command", "input": {"command": "ls"}}, persona="sakthai"
    )
    assert "run_command" in running.plain
    assert "running" in running.plain

    finished = chat_agent.tool_trace(
        {
            "name": "run_command",
            "input": {"command": "ls"},
            "is_error": False,
            "elapsed": 0.35,
            "output_preview": "file1.txt",
        },
        persona="sakthai",
    )
    assert "run_command" in finished.plain
    assert "0.35s" in finished.plain
    assert "✓" in finished.plain
    assert "file1.txt" in finished.plain


def test_make_confirm_tool_options(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Test "y" allows once
    monkeypatch.setattr("rich.console.Console.input", lambda self, prompt: "y")
    session_allowed: set[str] = set()
    confirm = chat_cli._make_confirm_tool("sakthai", session_allowed)
    assert confirm("run_command", {"command": "ls"}) is True
    assert "run_command" not in session_allowed

    # 2. Test "n" denies
    monkeypatch.setattr("rich.console.Console.input", lambda self, prompt: "n")
    assert confirm("run_command", {"command": "ls"}) is False

    # 3. Test "a" allows and adds to session_allowed
    monkeypatch.setattr("rich.console.Console.input", lambda self, prompt: "a")
    assert confirm("run_command", {"command": "ls"}) is True
    assert "run_command" in session_allowed

    # 4. Subsequent call for cached tool returns True immediately without calling input
    def _fail_input(self, prompt: str) -> str:
        raise AssertionError("Input should not be called for cached tool")

    monkeypatch.setattr("rich.console.Console.input", _fail_input)
    assert confirm("run_command", {"command": "another command"}) is True


def test_run_chat_shell_escape_persona_switch_and_in_repl_commands(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore, tmp_path: Path
) -> None:
    import subprocess
    from unittest.mock import MagicMock

    console = _console()
    switched: list[str] = []

    def _fake_subprocess_run(argv: list[str], **kwargs: Any) -> MagicMock:
        if argv == ["explode"]:
            raise OSError("binary missing")
        return MagicMock(stdout="out-line\n", stderr="err-line\n", returncode=2)

    monkeypatch.setattr(subprocess, "run", _fake_subprocess_run)
    monkeypatch.setattr(chat_agent, "load_persona_soul", lambda p: f"SOUL:{p}")

    chat_agent.run_chat(
        persona="sakthai",
        soul_text="SOUL:sakthai",
        tools=(),
        model="gemini-4-neon",
        provider="google",
        caveman=None,
        with_skills=(),
        store=store,
        console=console,
        on_persona_change=switched.append,
        read_input=_make_scripted_input(
            [
                "!",
                "!echo hi",
                "!explode",
                "/clear",
                "/reset",
                "/model custom-model",
                "/provider openai",
                "/learn",
                "/learn Beer prefers terse diffs",
                "/persona unknown_persona",
                "/persona sakjules",
                "/persona sakking",
                "/status",
                "/unknowncmd",
                "/exit",
            ]
        ),
    )

    out = console.file.getvalue()  # type: ignore[union-attr]
    assert "Usage: !<command>" in out
    assert "out-line" in out
    assert "err-line" in out
    assert "(exit 2)" in out
    assert "Error executing command:" in out
    assert "Conversation history reset" in out
    assert "custom-model" in out
    assert "openai" in out
    assert "Usage: /learn" in out
    assert "Fact stored in sakthai memory" in out
    assert "Unknown persona" in out
    assert switched == ["sakjules", "sakking"]
    assert any("Beer prefers terse diffs" in f.value for f in store.list_facts())


def test_chat_helpers_goal_prompt_matched_chip_and_slash_result(store: MemoryStore) -> None:
    from rich.console import Console

    # goal_prompt_prefix (empty vs active goal)
    assert chat_agent.goal_prompt_prefix("Base soul", None) == "Base soul"
    with_goal = chat_agent.goal_prompt_prefix("Base soul", "Ship PR #16")
    assert "Base soul" in with_goal
    assert "Ship PR #16" in with_goal

    # reply_panel with matched persona badge (L494)
    panel = chat_agent.reply_panel(
        ["All checks passed."],
        persona="sakjules",
        matched=("sakjules", "CI workflows"),
        streaming=False,
    )
    c = Console(file=io.StringIO(), force_terminal=False, width=100)
    c.print(panel)
    assert "best matched:" in c.file.getvalue()  # type: ignore[union-attr]

    # slash_result branches: non-slash, /tools, /skills, /memory (None vs store), /clear, /reset, /goal, /status
    assert chat_agent.slash_result("plain text", persona="sakthai", goal=None, store=store) == (
        False,
        None,
        [],
    )
    handled_tools, _, r_tools = chat_agent.slash_result(
        "/tools", persona="sakthai", goal=None, store=store
    )
    assert handled_tools is True and len(r_tools) == 1

    handled_skills, _, r_skills = chat_agent.slash_result(
        "/skills", persona="sakthai", goal=None, store=store
    )
    assert handled_skills is True and len(r_skills) == 1

    handled_mem_none, _, r_mem_none = chat_agent.slash_result(
        "/memory", persona="sakthai", goal=None, store=None
    )
    assert handled_mem_none is True and r_mem_none == []

    handled_mem, _, r_mem = chat_agent.slash_result(
        "/memory", persona="sakthai", goal=None, store=store
    )
    assert handled_mem is True and len(r_mem) == 1

    assert chat_agent.slash_result("/clear", persona="sakthai", goal="g", store=store) == (
        True,
        None,
        [],
    )
    handled_reset, goal_after_reset, r_reset = chat_agent.slash_result(
        "/reset", persona="sakthai", goal="keep-me", store=store
    )
    assert handled_reset is True and goal_after_reset == "keep-me" and len(r_reset) == 1

    handled_g_usage, g_none, r_g_usage = chat_agent.slash_result(
        "/goal", persona="sakthai", goal=None, store=store
    )
    assert handled_g_usage is True and g_none is None
    assert "usage: /goal" in str(r_g_usage[0])

    handled_g_set, g_set, r_g_set = chat_agent.slash_result(
        "/goal Lift coverage to 96.8%", persona="sakthai", goal=None, store=store
    )
    assert handled_g_set is True and g_set == "Lift coverage to 96.8%"
    assert "goal set:" in str(r_g_set[0])

    handled_g_clr, g_clr, r_g_clr = chat_agent.slash_result(
        "/goal", persona="sakthai", goal=g_set, store=store
    )
    assert handled_g_clr is True and g_clr is None
    assert "goal cleared" in str(r_g_clr[0])

    handled_st, _, r_st = chat_agent.slash_result(
        "/status", persona="sakthai", goal=None, store=store, turns=3
    )
    assert handled_st is True and len(r_st) == 1

    # /persona (bare, valid, invalid), /model, /provider, /doctor, /learn, unknown verb (L594-L648)
    assert chat_agent.slash_result("/persona", persona="sakthai", goal=None, store=store)[0] is True
    h_p_ok, _, r_p_ok = chat_agent.slash_result(
        "/persona sakjules", persona="sakthai", goal=None, store=store
    )
    assert h_p_ok is True and "SakJules" in str(r_p_ok[0])
    h_p_bad, _, r_p_bad = chat_agent.slash_result(
        "/persona bogus", persona="sakthai", goal=None, store=store
    )
    assert h_p_bad is True and "Unknown persona" in str(r_p_bad[0])

    h_m0, _, r_m0 = chat_agent.slash_result(
        "/model", persona="sakthai", goal=None, store=store, model="gemini-4-neon"
    )
    assert h_m0 is True and "gemini-4-neon" in str(r_m0[0])
    h_m1, _, r_m1 = chat_agent.slash_result(
        "/model gpt-4o", persona="sakthai", goal=None, store=store
    )
    assert h_m1 is True and "gpt-4o" in str(r_m1[0])

    h_pr0, _, r_pr0 = chat_agent.slash_result(
        "/provider", persona="sakthai", goal=None, store=store, provider=None
    )
    assert h_pr0 is True and "default" in str(r_pr0[0])
    h_pr1, _, r_pr1 = chat_agent.slash_result(
        "/provider anthropic", persona="sakthai", goal=None, store=store
    )
    assert h_pr1 is True and "anthropic" in str(r_pr1[0])

    h_doc, _, r_doc = chat_agent.slash_result("/doctor", persona="sakthai", goal=None, store=store)
    assert h_doc is True and len(r_doc) == 1

    h_l0, _, r_l0 = chat_agent.slash_result("/learn", persona="sakthai", goal=None, store=store)
    assert h_l0 is True and "Usage: /learn" in str(r_l0[0])
    h_l1, _, r_l1 = chat_agent.slash_result(
        "/learn Slash result stores facts", persona="sakthai", goal=None, store=store
    )
    assert h_l1 is True and "Fact stored" in str(r_l1[0])

    assert chat_agent.slash_result("/nope", persona="sakthai", goal="g", store=store) == (
        False,
        "g",
        [],
    )


def test_run_chat_reset_starts_a_new_opencode_session(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    """/reset starts a new conversation, so the OpenCode session ID must change too."""
    from sakthai.agent.providers import _OPENCODE_SESSION

    seen: list[str | None] = []

    def fake_run_agent(task: str, **kwargs: Any) -> AgentResult:
        seen.append(_OPENCODE_SESSION.get())
        return AgentResult(text="ok", iterations=1, stop_reason="end_turn", messages=[])

    monkeypatch.setattr(chat_agent, "run_agent", fake_run_agent)
    chat_agent.run_chat(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="m",
        provider=None,
        caveman=None,
        with_skills=(),
        store=store,
        console=_console(),
        read_input=_make_scripted_input(["one", "two", "/reset", "three", None]),
    )
    assert seen[0] is not None and seen[0] == seen[1]  # stable within a conversation
    assert seen[2] is not None and seen[2] != seen[0]  # new after /reset
