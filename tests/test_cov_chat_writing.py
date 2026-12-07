"""Coverage-closing tests for ``sakthai.agent.chat`` and ``sakthai.agent.writing_assistant``."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from rich.console import Console

import sakthai.agent.chat as chat
import sakthai.agent.writing_assistant as wa
from sakthai import config
from sakthai.agent.loop import AgentResult
from sakthai.memory.store import MemoryStore


@pytest.fixture(autouse=True)
def _sandbox_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_HOME", str(tmp_path / "home"))


def _console() -> tuple[Console, io.StringIO]:
    buf = io.StringIO()
    return Console(file=buf, force_terminal=False, width=200), buf


def _inputs(*items: Any):
    queue = list(items)

    def _read() -> str | None:
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    return _read


def _run(read_input: Any, console: Console, store: MemoryStore, **kw: Any) -> None:
    chat.run_chat(
        persona="sakthai",
        soul_text="soul",
        tools=(),
        model="m",
        provider="ollama",
        caveman=None,
        with_skills=(),
        store=store,
        console=console,
        read_input=read_input,
        **kw,
    )


# --------------------------------------------------------------------- chat.py


def test_tool_renderer_start_and_no_preview() -> None:
    console, buf = _console()
    on_event = chat.make_tool_renderer(console)
    on_event("tool_call_start", {"name": "read_file", "input": {"path": "a"}})
    on_event("tool_call", {"name": "read_file", "input": {}, "is_error": False})
    on_event("other", {})
    out = buf.getvalue()
    assert "running read_file" in out
    assert "tool read_file" in out
    assert "→" not in out


def test_run_chat_keyboard_interrupt_then_exit() -> None:
    console, buf = _console()
    store = MemoryStore(":memory:")
    _run(_inputs(KeyboardInterrupt(), "/exit"), console, store)
    assert "(cancelled)" in buf.getvalue()
    assert "Goodbye" in buf.getvalue()
    store.close()


def test_run_chat_shell_escape_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    console, buf = _console()
    store = MemoryStore(":memory:")
    results = iter(
        [
            subprocess.CompletedProcess(["a"], 0, stdout="", stderr=""),
            subprocess.CompletedProcess(["b"], 0, stdout="out\n", stderr="warn\n"),
            subprocess.CompletedProcess(["c"], 3, stdout="", stderr=""),
        ]
    )
    monkeypatch.setattr(chat.subprocess, "run", lambda *a, **k: next(results))
    real_split = chat.shlex.split
    monkeypatch.setattr(
        chat.shlex,
        "split",
        lambda s, posix=True: [] if s == "EMPTY" else real_split(s, posix=posix),
    )
    _run(
        _inputs("!", "!EMPTY", "!a", "!b", "!c", "/exit"),
        console,
        store,
    )
    out = buf.getvalue()
    assert "Usage: !<command>" in out
    assert "out" in out and "warn" in out
    assert "(exit 3)" in out
    assert "(exit 0)" not in out
    store.close()


def test_run_chat_persona_switch_without_defaults_or_callback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    console, buf = _console()
    store = MemoryStore(":memory:")
    monkeypatch.setattr(config, "persona_model_defaults", lambda name: (None, None))
    _run(_inputs("/persona saksee", "/exit"), console, store)
    out = buf.getvalue()
    assert "Switched to SakSee" in out
    assert "m (ollama)" in out  # model/provider unchanged
    store.close()


def test_run_chat_persona_switch_with_defaults_and_callback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    console, buf = _console()
    store = MemoryStore(":memory:")
    monkeypatch.setattr(config, "persona_model_defaults", lambda name: ("prov", "mod"))
    seen: list[str] = []
    _run(
        _inputs("/persona saksee", "/persona saksit", "/exit"),
        console,
        store,
        on_persona_change=seen.append,
    )
    assert seen == ["saksee", "saksit"]
    assert "mod (prov)" in buf.getvalue()
    store.close()


def test_run_chat_turn_success_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    console, buf = _console()
    store = MemoryStore(":memory:")
    outcomes: list[Any] = [
        AgentResult(text="hi", iterations=1, stop_reason="end", messages=[{"role": "x"}]),
        chat.AgentError("boom"),
        KeyboardInterrupt(),
    ]
    histories: list[Any] = []

    def _fake(task: str, **kwargs: Any) -> AgentResult:
        histories.append(list(kwargs["history"]))
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(chat, "run_agent", _fake)
    _run(_inputs("one", "two", "three", "/exit"), console, store)
    out = buf.getvalue()
    assert "error: boom" in out
    assert "(cancelled)" in out
    assert histories == [[], [{"role": "x"}], [{"role": "x"}]]
    store.close()


def test_run_chat_slash_flows() -> None:
    console, buf = _console()
    store = MemoryStore(":memory:")
    _run(
        _inputs(
            "/clear",
            "/new",
            "/model other",
            "/provider prov",
            "/learn",
            "/learn remember milk",
            "/persona bogus",
            "/help",
            "",
            None,
        ),
        console,
        store,
    )
    out = buf.getvalue()
    assert "Conversation history reset" in out
    assert "Model changed to" in out
    assert "Provider changed to" in out
    assert "Usage: /learn" in out
    assert "Fact stored in sakthai memory" in out
    assert "Unknown persona 'bogus'" in out
    assert any("remember milk" in f.value for f in store.list_facts(limit=5))
    store.close()


def test_tool_args_summary_branches() -> None:
    assert chat.tool_args_summary("grep_search", {"pattern": "x", "glob": "*.py"}) == (
        "pattern='x', glob='*.py'"
    )
    assert chat.tool_args_summary("grep_search", {"pattern": "x"}) == "pattern='x'"
    assert chat.tool_args_summary("glob_files", {"pattern": "*.md"}) == "pattern='*.md'"
    assert chat.tool_args_summary("run_command", {"command": "ls"}) == "'ls'"
    assert chat.tool_args_summary("other", {"a": 1}) == "{'a': 1}"
    assert chat.tool_args_summary("write_file", {"path": "p", "content": "abc"}) == (
        "path='p', 3 chars"
    )
    assert chat.tool_args_summary("read_file", {"path": "p"}) == "path='p'"
    long_summary = chat.tool_args_summary("edit_file", {"path": "p", "old_text": "z" * 40})
    assert long_summary.endswith("…")


def test_tool_trace_error_and_preview() -> None:
    text = chat.tool_trace(
        {
            "name": "read_file",
            "input": {"path": "p"},
            "is_error": True,
            "elapsed": 1.5,
            "output_preview": "nope",
        },
        persona="sakthai",
    )
    plain = text.plain
    assert chat.GLYPH_ERROR in plain
    assert chat.GLYPH_SUCCESS not in plain
    assert "1.50s" in plain
    assert "nope" in plain


# ------------------------------------------------------ writing_assistant.py


def test_ensure_env_loaded_parses_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text(
        "# comment\n\nNOEQUALS\nCOV_WA_KEY = value1\nCOV_WA_OTHER=a=b\n", encoding="utf-8"
    )
    monkeypatch.setattr(wa, "REPO_ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "environ", dict(os.environ))
    wa._ensure_env_loaded()
    assert os.environ["COV_WA_KEY"] == "value1"
    assert os.environ["COV_WA_OTHER"] == "a=b"
    assert "NOEQUALS" not in os.environ
    assert "# comment" not in os.environ


def test_extract_text_content_fallbacks() -> None:
    class HasIntContent:
        content = 42

        def __str__(self) -> str:
            return "stringified"

    # content neither str nor list, not a dict -> str(response)
    assert wa._extract_text_content(HasIntContent()) == "stringified"
    # plain unknown object
    assert wa._extract_text_content(7) == "7"
    # dict without any known key -> str(dict)
    assert wa._extract_text_content({"x": 1}) == "{'x': 1}"


def _fake_modules(monkeypatch: pytest.MonkeyPatch, *, openai: bool, agent_fails: bool) -> None:
    claude = types.ModuleType("launchdarkly_ai_claude_messages")
    handler = MagicMock(_fn=MagicMock(), _stream_fn=MagicMock())
    claude.create_claude_messages_handler = MagicMock(return_value=handler)  # type: ignore[attr-defined]
    server = types.ModuleType("launchdarkly_ai_server")
    if agent_fails:
        server.create_handler = MagicMock(side_effect=RuntimeError("no agent"))  # type: ignore[attr-defined]
    else:
        server.create_handler = MagicMock(return_value="agent-handler")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "launchdarkly_ai_claude_messages", claude)
    monkeypatch.setitem(sys.modules, "launchdarkly_ai_server", server)
    if openai:
        oa = types.ModuleType("launchdarkly_ai_openai_messages")
        oa.create_openai_messages_handler = MagicMock(return_value="openai-handler")  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "launchdarkly_ai_openai_messages", oa)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    else:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def test_registered_handlers_agent_handler_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_modules(monkeypatch, openai=False, agent_fails=True)
    handlers = wa._get_registered_handlers()
    assert len(handlers) == 1  # claude messages only


def test_registered_handlers_include_agent_and_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_modules(monkeypatch, openai=True, agent_fails=False)
    handlers = wa._get_registered_handlers()
    assert handlers[1:] == ["agent-handler", "openai-handler"]
