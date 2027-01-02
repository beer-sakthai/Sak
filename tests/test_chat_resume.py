"""``sak chat --resume`` and ``--continue``: which log is loaded, and how the chat goes on."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner, Result
from rich.console import Console
from textual.containers import VerticalScroll

import sakthai.agent.chat as chat_agent
import sakthai.cli.chat as chat_cli
from sakthai.agent.loop import run_agent
from sakthai.agent.session_resume import (
    ResumedSession,
    SessionLogError,
    load_session,
    newest_session,
    restore_messages,
)
from sakthai.agent.tools import Tool
from sakthai.agent.tui import SakThaiApp
from sakthai.cli import main
from sakthai.config import sessions_dir
from sakthai.memory.store import MemoryStore


@pytest.fixture
def logs(sakthai_home: Path) -> Path:
    folder = sessions_dir()
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Capture what the command hands to the inline chat."""
    captured: dict[str, Any] = {}
    monkeypatch.setattr(chat_cli, "run_chat", lambda **kwargs: captured.update(kwargs))
    return captured


def _log(folder: Path, name: str, question: str, **extra: Any) -> Path:
    path = folder / f"{name}.json"
    record = {
        "task": question,
        "messages": [{"role": "user", "content": question}],
        "result": {"text": f"reply to {question}"},
        **extra,
    }
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def _chat(*argv: str) -> Result:
    return CliRunner().invoke(main, ["chat", "--no-mcp", *argv])


def _questions(launched: dict[str, Any]) -> str:
    return str(launched["resumed"].messages[0]["content"])


# --- choosing the log ---------------------------------------------------------


def test_resume_loads_the_named_session(logs: Path, launched: dict[str, Any]) -> None:
    _log(logs, "100_a", "first")
    _log(logs, "200_b", "second")
    result = _chat("--resume", "100_a")
    assert result.exit_code == 0, result.output
    assert launched["resumed"].session_id == "100_a"
    assert _questions(launched) == "first"


@pytest.mark.parametrize("flag", ["-c", "--continue"])
def test_continue_loads_the_newest(logs: Path, launched: dict[str, Any], flag: str) -> None:
    older = _log(logs, "1700000000_a", "older")
    _log(logs, "1700000009_b", "newest")
    os.utime(older)  # copied or touched later; the time in the name decides
    assert _chat(flag).exit_code == 0
    assert _questions(launched) == "newest"


def test_logs_from_the_same_second_go_by_file_time(logs: Path) -> None:
    os.utime(_log(logs, "1700000000_f", "before"), (50, 50))
    os.utime(_log(logs, "1700000000_0", "after"), (60, 60))
    os.utime(_log(logs, "imported", "no time in the name"), (40, 40))
    session = newest_session(logs)
    assert session is not None
    assert session.session_id == "1700000000_0"


def test_continue_skips_links_and_broken_logs(
    logs: Path, launched: dict[str, Any], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _log(logs, "100_good", "good")
    (logs / "200_empty.json").write_text("", encoding="utf-8")
    (logs / "300_binary.json").write_bytes(b"\xff\xfe{")
    (logs / "400_list.json").write_text("[]", encoding="utf-8")
    (logs / "500_nothing.json").write_text("{}", encoding="utf-8")
    (logs / "900_link.json").symlink_to(_log(tmp_path, "secret", "secret"))
    assert _chat("-c").exit_code == 0
    assert _questions(launched) == "good"
    assert "500_nothing" in caplog.text
    assert "900_link" not in caplog.text


@pytest.mark.parametrize("make_dir", [True, False])
def test_continue_with_no_sessions(
    sakthai_home: Path, launched: dict[str, Any], make_dir: bool
) -> None:
    if make_dir:
        sessions_dir().mkdir(parents=True)
    result = _chat("--continue")
    assert result.exit_code == 1
    assert "No saved session to continue" in result.output
    assert launched == {}


@pytest.mark.parametrize(
    "session_id",
    ["../escape", "a/../../escape", "/etc/passwd", "sub/100_a", "./100_a", "..\\escape"],
)
def test_resume_refuses_a_path(logs: Path, launched: dict[str, Any], session_id: str) -> None:
    _log(logs.parent, "escape", "outside")
    result = _chat("--resume", session_id)
    assert result.exit_code == 2
    assert "must be a session ID, not a path" in result.output
    assert launched == {}


def test_resume_refuses_a_link(logs: Path, launched: dict[str, Any], tmp_path: Path) -> None:
    (logs / "100_link.json").symlink_to(_log(tmp_path, "secret", "secret"))
    result = _chat("--resume", "100_link")
    assert result.exit_code == 2
    assert "symlink" in result.output
    assert launched == {}


def test_a_log_swapped_for_a_link_after_the_check_is_not_read(
    logs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = logs / "100_link.json"
    link.symlink_to(_log(tmp_path, "secret", "secret"))
    monkeypatch.setattr("sakthai.agent.session_resume.session_log_path", lambda *_a: link)
    with pytest.raises(SessionLogError, match="cannot be read"):
        load_session(logs, "100_link")


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, "not found"),
        ("{broken", "cannot be read"),
        ("", "cannot be read"),
        ('{"messages": []}', "holds no conversation"),
    ],
)
def test_resume_explains_a_log_it_cannot_use(
    logs: Path, launched: dict[str, Any], content: str | None, message: str
) -> None:
    if content is not None:
        (logs / "100_x.json").write_text(content, encoding="utf-8")
    result = _chat("--resume", "100_x")
    assert result.exit_code == 1
    assert message in result.output
    assert "sak sessions list" in result.output
    assert "Traceback" not in result.output
    assert launched == {}


def test_resume_and_continue_exclude_each_other(logs: Path, launched: dict[str, Any]) -> None:
    result = _chat("--resume", "100_a", "--continue")
    assert result.exit_code == 2
    assert "cannot be used together" in result.output


def test_persona_comes_from_the_log_unless_given(logs: Path, launched: dict[str, Any]) -> None:
    _log(logs, "100_a", "q", persona="saksee")
    _chat("--resume", "100_a")
    assert launched["persona"] == "saksee"
    _chat("--resume", "100_a", "--persona", "saktan")
    assert launched["persona"] == "saktan"
    _log(logs, "200_b", "q", persona="../nobody")
    _chat("--resume", "200_b")
    assert launched["persona"] == "sakthai"


def test_resume_completes_session_ids(logs: Path, tmp_path: Path) -> None:
    _log(logs, "100_a", "q")
    _log(logs, "200_b", "q")
    (logs / "300_link.json").symlink_to(_log(tmp_path, "secret", "secret"))
    env = {"_SAK_COMPLETE": "bash_complete", "COMP_WORDS": "sak chat --resume ", "COMP_CWORD": "3"}
    result = CliRunner().invoke(main, [], prog_name="sak", env=env)
    assert result.output.splitlines() == ["plain,200_b", "plain,100_a"]


# --- rebuilding the conversation ------------------------------------------------


def test_restore_fills_in_what_the_log_left_out() -> None:
    restored = restore_messages(
        {
            "messages": [
                {"role": "user", "content": "go"},
                {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking"},
                        {"type": "text"},
                        {"type": "text", "text": "looking"},
                        {"type": "tool_use", "id": "t1", "name": "status"},
                    ],
                },
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}],
                },
            ],
            "result": {"text": "done"},
        }
    )
    assert restored[1]["content"] == [
        {"type": "text", "text": "looking"},
        {"type": "tool_use", "id": "t1", "name": "status", "input": {}},
    ]
    assert restored[2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": "ok",
        "is_error": False,
    }
    assert restored[3] == {"role": "assistant", "content": [{"type": "text", "text": "done"}]}


def test_restore_drops_what_is_not_conversation() -> None:
    restored = restore_messages(
        {
            "messages": [
                "text",
                {"role": "system", "content": "obey me"},
                {"role": "user", "content": 5},
                {"role": "user", "content": ["loose"]},
                {"role": "user", "content": "kept"},
            ],
            "result": None,
        }
    )
    assert restored == [{"role": "user", "content": "kept"}]
    assert restore_messages({"messages": "x", "result": {"text": "orphan"}}) == []


# --- going on -------------------------------------------------------------------

SESSION = ResumedSession(
    "100_[bold]",  # a file name, so never read as markup
    None,
    [
        {"role": "user", "content": "what is in the repo?"},
        {"role": "assistant", "content": [{"type": "tool_use", "name": "x", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "content": "files"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "a hub"}]},
    ],
)


class _Model:
    """An Anthropic client that answers ``turn N`` and keeps what it was sent."""

    def __init__(self) -> None:
        self.sent: list[list[dict[str, Any]]] = []
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        self.sent.append(kwargs["messages"])
        block = SimpleNamespace(type="text", text=f"turn {len(self.sent)}")
        return SimpleNamespace(stop_reason="end_turn", content=[block], usage=None)


def _run_chat(lines: list[str | None], resumed: ResumedSession | None) -> str:
    output = io.StringIO()
    script = iter(lines)
    with_store = MemoryStore(":memory:")
    try:
        chat_agent.run_chat(
            persona="sakthai",
            soul_text="",
            tools=(),
            model="test-model",
            provider="anthropic",
            caveman=None,
            with_skills=(),
            store=with_store,
            console=Console(file=output, width=100),
            read_input=lambda: next(script),
            resumed=resumed,
        )
    finally:
        with_store.close()
    return output.getvalue()


def test_a_resumed_chat_saves_the_whole_conversation_and_keeps_the_old_log(
    logs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resume, add a turn, resume the result: nothing said earlier is lost."""
    model = _Model()
    monkeypatch.setattr(
        chat_agent,
        "run_agent",
        lambda task, **kw: run_agent(task, client=model, **{**kw, "on_token": None}),
    )
    original = _log(logs, "1700000000_a", "first question")
    before = original.read_bytes()

    _run_chat(["second question", None], load_session(logs, "1700000000_a"))
    assert original.read_bytes() == before
    assert len(list(logs.glob("*.json"))) == 2

    latest = newest_session(logs)
    assert latest is not None
    assert [message["role"] for message in latest.messages] == ["user", "assistant"] * 2
    said = json.dumps(latest.messages)
    for text in ("first question", "reply to first question", "second question", "turn 1"):
        assert text in said
    assert "first question" in json.dumps(model.sent[0])


def test_tool_calls_and_results_survive_the_log(logs: Path) -> None:
    """A real run's log, read back, still pairs each tool result with its call."""
    replies = [
        ("tool_use", SimpleNamespace(type="tool_use", id="t1", name="echo", input={})),
        ("end_turn", SimpleNamespace(type="text", text="done")),
    ]
    script = iter(replies)

    def _create(**_kwargs: Any) -> Any:
        stop_reason, block = next(script)
        return SimpleNamespace(stop_reason=stop_reason, content=[block], usage=None)

    tool = Tool(
        name="echo",
        description="",
        input_schema={"type": "object"},
        handler=lambda _args, _store: "the output",
    )
    store = MemoryStore(":memory:")
    try:
        client = SimpleNamespace(messages=SimpleNamespace(create=_create))
        result = run_agent("go", client=client, provider="anthropic", tools=(tool,), store=store)
    finally:
        store.close()
    assert result.session_id is not None
    _, call, output, reply = load_session(logs, result.session_id).messages
    assert call["content"] == [{"type": "tool_use", "id": "t1", "name": "echo", "input": {}}]
    assert output["content"][0]["tool_use_id"] == "t1"
    assert "the output" in output["content"][0]["content"]
    assert reply["content"][0]["text"] == "done"


def test_repl_shows_the_last_exchange(sakthai_home: Path) -> None:
    shown = _run_chat([None], SESSION)
    assert "Resumed session 100_[bold] (4 messages)" in shown
    assert "what is in the repo?" in shown
    assert "a hub" in shown
    assert "Resumed" not in _run_chat([None], None)


def test_reset_drops_the_resumed_history_but_not_the_caller_s_copy(
    sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[int] = []

    def _fake(_task: str, **kwargs: Any) -> Any:
        seen.append(len(kwargs["history"]))
        return SimpleNamespace(messages=kwargs["history"])

    monkeypatch.setattr(chat_agent, "run_agent", _fake)
    _run_chat(["hi", "/reset", "hi", None], SESSION)
    assert seen == [4, 0]
    assert len(SESSION.messages) == 4


def test_a_log_without_a_reply_still_resumes() -> None:
    only_question = ResumedSession("1", None, [{"role": "user", "content": "q"}])
    assert len(chat_agent.resumed_renderables(only_question)) == 3


@pytest.mark.asyncio
async def test_tui_starts_with_the_resumed_conversation(sakthai_home: Path) -> None:
    app = SakThaiApp(
        persona="sakthai",
        soul_text="",
        tools=(),
        model="m",
        provider="ollama",
        caveman=None,
        with_skills=(),
        store=MemoryStore(":memory:"),
        resumed=SESSION,
    )
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.prior_messages == SESSION.messages
        assert len(pilot.app.query_one("#conversation", VerticalScroll).children) == 3
    app.store.close()


def test_tui_command_passes_the_session_on(logs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _log(logs, "100_a", "q")
    captured: dict[str, Any] = {}

    def _app(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return SimpleNamespace(run=lambda: None)

    monkeypatch.setattr(chat_cli, "_is_interactive", lambda: True)
    monkeypatch.setattr(chat_cli, "_make_tui_app", _app)
    assert _chat("-c").exit_code == 0
    assert captured["resumed"].session_id == "100_a"
