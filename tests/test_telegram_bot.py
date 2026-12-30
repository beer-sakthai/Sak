"""Tests for the Telegram bot refactor."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

import pytest

from sakthai.telegram import bot


@dataclass
class _User:
    id: int


class _Message:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.replies: list[str] = []
        self.parse_modes: list[str | None] = []

    async def reply_text(self, text: str, parse_mode: str | None = None) -> None:
        self.replies.append(text)
        self.parse_modes.append(parse_mode)


class _Update:
    def __init__(self, user_id: int, text: str = "hello") -> None:
        self.effective_user = _User(user_id)
        self.effective_chat = type("Chat", (), {"id": user_id})()
        self.message = _Message(text)


class _Context:
    def __init__(self, args: list[str] | None = None) -> None:
        self.args = args or []
        self.application = type("App", (), {"bot_data": {}})()


class _FakeStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def close(self) -> None:
        pass

    def __enter__(self) -> _FakeStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def test_session_store_is_persistent_per_chat(
    sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    context = _Context()
    first = bot._get_chat_session(context, 123)
    second = bot._get_chat_session(context, 123)

    assert first is second
    assert first.db_path == sakthai_home / "telegram" / "123" / "memory.db"


def test_set_model_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    update = _Update(123)
    context = _Context(args=["gemini-4-carbon"])

    asyncio.run(bot.set_model(update, context))

    assert "Model set to 'gemini-4-carbon'" in update.message.replies[-1]
    session = bot._get_chat_session(context, 123)
    assert session.model == "gemini-4-carbon"


def test_set_persona_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    update = _Update(123)
    context = _Context(args=["sakking"])

    asyncio.run(bot.set_persona(update, context))

    assert "Persona set to 'Sakking'" in update.message.replies[-1]
    session = bot._get_chat_session(context, 123)
    assert session.persona == "sakking"


def test_session_status_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    update = _Update(123)
    context = _Context()

    session = bot._get_chat_session(context, 123)
    session.model = "qwen2.5-coder"
    session.persona = "saksee"

    asyncio.run(bot.session_status(update, context))

    assert "qwen2.5-coder" in update.message.replies[-1]
    assert "Saksee" in update.message.replies[-1]


_REFUSAL = "Sorry, you are not authorized to use this bot."
_GATED_HANDLERS = (
    "start",
    "set_model",
    "set_persona",
    "list_models",
    "session_status",
    "workflow",
    "workflows",
    "help_command",
    "handle_text",
)


@pytest.mark.parametrize("handler", _GATED_HANDLERS)
@pytest.mark.parametrize("allowlist", ["123", ""], ids=["unlisted-user", "empty-allowlist"])
def test_unauthorized_user_gets_only_the_refusal(
    monkeypatch: pytest.MonkeyPatch, handler: str, allowlist: str
) -> None:
    """A user missing from the allowlist gets the refusal and the agent never runs.

    The six bots are public on Telegram, so this gate is all that stands between
    a stranger and the agent. An empty allowlist must refuse everyone, not admit
    everyone.
    """
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", allowlist)
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    ran: list[str] = []

    def fake_run_agent(task: str, **_: object) -> object:
        ran.append(task)
        return type("Result", (), {"text": "agent ran"})()

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    update = _Update(999, text="read my memory")
    context = _Context(args=["sakking"])

    asyncio.run(getattr(bot, handler)(update, context))

    assert update.message.replies == [_REFUSAL]
    assert ran == []


def test_agent_run_is_time_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody watches a Telegram run, so it gets the unattended wall-clock budget."""
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "999")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    seen: dict[str, object] = {}

    def fake_run_agent(task: str, **kwargs: object) -> object:
        seen.update(kwargs)
        return type("Result", (), {"text": "agent ran"})()

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    update = _Update(999, text="hello")
    asyncio.run(bot._reply_with_agent_result(update, _Context(), "hello"))

    assert seen["max_seconds"] == bot.DEFAULT_UNATTENDED_MAX_SECONDS
    assert update.message.replies == ["agent ran"]


@pytest.mark.parametrize("text", ["", "  \n", "x" * 5000, "\U0001f600" * 5000])
def test_every_agent_reply_is_one_telegram_accepts(
    monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    """Telegram refuses empty messages and anything over 4096 UTF-16 units."""
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "999")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    monkeypatch.setattr(bot, "run_agent", lambda *_, **__: type("Result", (), {"text": text})())
    update = _Update(999)
    asyncio.run(bot._reply_with_agent_result(update, _Context(), "hello"))

    replies = update.message.replies
    assert replies
    assert all(r.strip() and len(r.encode("utf-16-le")) // 2 <= 4096 for r in replies)
    if text.strip():
        assert "".join(replies) == text


def test_bot_processes_updates_concurrently(monkeypatch: pytest.MonkeyPatch) -> None:
    """One slow agent run must not hold up every other chat."""
    built: list[object] = []

    def capture(app: object, *_: object, **__: object) -> None:
        built.append(app)

    monkeypatch.setattr(bot, "telegram_bot_token", lambda: "123:test")
    monkeypatch.setattr("telegram.ext.Application.run_polling", capture)
    bot.main()
    assert built[0].concurrent_updates > 1  # type: ignore[attr-defined]


def test_agent_run_uses_store_from_worker_thread(
    sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a real sqlite store must not cross from the event loop to the worker thread."""
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "777")
    context = _Context()
    # Open the chat session on this (event-loop) thread first, as the bot does.
    bot._get_chat_session(context, 777)

    def fake_run_agent(task: str, **kwargs: object) -> object:
        store = kwargs["store"]
        store.list_facts()  # type: ignore[attr-defined]  # raises ProgrammingError if cross-thread
        return type("Result", (), {"text": "memory ok"})()

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    update = _Update(777, text="hello")
    asyncio.run(bot._reply_with_agent_result(update, context, "hello"))

    assert update.message.replies == ["memory ok"]


def test_agent_error_is_reported_to_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run that exhausts its budget raises AgentError; the user gets told, not silence."""
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "999")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)

    def fake_run_agent(task: str, **_: object) -> object:
        raise bot.AgentError("Agent time budget exhausted (max_seconds=300.0).")

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    update = _Update(999, text="hello")
    asyncio.run(bot._reply_with_agent_result(update, _Context(), "hello"))

    assert len(update.message.replies) == 1
    assert "time budget exhausted" in update.message.replies[0]


def test_env_bool_and_session_key_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEST_TG_BOOL", raising=False)
    assert bot._env_bool("TEST_TG_BOOL", default=False) is False
    assert bot._env_bool("TEST_TG_BOOL", default=True) is True
    for truthy in ("1", "true", "YES", " on "):
        monkeypatch.setenv("TEST_TG_BOOL", truthy)
        assert bot._env_bool("TEST_TG_BOOL") is True
    monkeypatch.setenv("TEST_TG_BOOL", "0")
    assert bot._env_bool("TEST_TG_BOOL") is False
    assert bot._session_key(100, 42) == 100
    assert bot._session_key(None, 42) == 42
    assert bot._session_key(None, None) is None


def test_start_help_models_and_command_validation_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    ctx = _Context()

    u_start = _Update(123)
    asyncio.run(bot.start(u_start, ctx))
    assert "Welcome" in u_start.message.replies[-1]

    u_help = _Update(123)
    asyncio.run(bot.help_command(u_help, ctx))
    assert "/workflow" in u_help.message.replies[-1]

    u_models = _Update(123)
    asyncio.run(bot.list_models(u_models, ctx))
    assert "Recommended Models" in u_models.message.replies[-1]

    u_m_empty = _Update(123)
    asyncio.run(bot.set_model(u_m_empty, _Context(args=[])))
    assert "Please specify a model" in u_m_empty.message.replies[-1]

    u_p_empty = _Update(123)
    asyncio.run(bot.set_persona(u_p_empty, _Context(args=[])))
    assert "Please specify a persona" in u_p_empty.message.replies[-1]

    u_p_bad = _Update(123)
    asyncio.run(bot.set_persona(u_p_bad, _Context(args=["unknown"])))
    assert "Unknown persona" in u_p_bad.message.replies[-1]


def test_workflows_handle_text_and_missing_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    ctx = _Context()

    monkeypatch.setattr(bot.workflow_executor, "get_available_workflows", list)
    u_w0 = _Update(123)
    asyncio.run(bot.workflows(u_w0, ctx))
    assert "No workflows found" in u_w0.message.replies[-1]

    u_wmissing = _Update(123)
    asyncio.run(bot.workflow(u_wmissing, _Context(args=["missing"])))
    assert "No workflows are installed" in u_wmissing.message.replies[-1]

    monkeypatch.setattr(bot.workflow_executor, "get_available_workflows", lambda: ["daily-audit"])
    u_w1 = _Update(123)
    asyncio.run(bot.workflows(u_w1, ctx))
    assert "daily-audit" in u_w1.message.replies[-1]

    u_wnoarg = _Update(123)
    asyncio.run(bot.workflow(u_wnoarg, _Context(args=[])))
    assert "Usage: /workflow" in u_wnoarg.message.replies[-1]

    u_wbad = _Update(123)
    asyncio.run(bot.workflow(u_wbad, _Context(args=["other"])))
    assert "Available workflows are: daily-audit" in u_wbad.message.replies[-1]

    captured: dict[str, object] = {}

    def _fake_run(task: str, **kwargs: object) -> object:
        captured["task"] = task
        captured.update(kwargs)
        return type("Result", (), {"text": "workflow ok"})()

    monkeypatch.setattr(bot, "run_agent", _fake_run)
    session = bot._get_chat_session(ctx, 123)
    session.persona = "sakjules"

    u_wok = _Update(123)
    ctx_ok = _Context(args=["daily-audit"])
    ctx_ok.application.bot_data = ctx.application.bot_data
    asyncio.run(bot.workflow(u_wok, ctx_ok))
    assert "daily-audit" in captured["skills"]  # type: ignore[operator]
    assert "Active Persona: Sakjules" in str(captured["system_prompt_prefix"])
    assert u_wok.message.replies[-1] == "workflow ok"

    # Empty message is ignored; missing chat reports session error
    u_empty = _Update(123, text="")
    asyncio.run(bot.handle_text(u_empty, ctx))
    assert u_empty.message.replies == []

    u_nochat = _Update(123, text="hi")
    u_nochat.effective_chat = None  # type: ignore[assignment]
    asyncio.run(bot.handle_text(u_nochat, ctx))
    assert "could not determine the chat session" in u_nochat.message.replies[-1]


def test_bot_main_token_validation_and_handler_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import MagicMock

    monkeypatch.setattr(bot, "telegram_bot_token", lambda: None)
    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN"):
        bot.main()

    monkeypatch.setattr(bot, "telegram_bot_token", lambda: "test-tg-token")
    fake_app = MagicMock()
    fake_builder = MagicMock()
    fake_builder.token.return_value = fake_builder
    fake_builder.concurrent_updates.return_value = fake_builder
    fake_builder.build.return_value = fake_app
    monkeypatch.setattr(bot, "ApplicationBuilder", lambda: fake_builder)
    monkeypatch.setattr(bot, "_ensure_main_thread_event_loop", lambda: None)

    bot.main()
    assert fake_app.add_handler.call_count == 12
    fake_app.run_polling.assert_called_once_with()


def test_every_registered_handler_except_help_enforces_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Any new handler registered in bot.main() must pass _is_authorized or explicitly be help."""
    from unittest.mock import MagicMock

    registered: list[object] = []
    fake_app = MagicMock()
    fake_app.add_handler.side_effect = registered.append
    fake_builder = MagicMock()
    fake_builder.token.return_value = fake_builder
    fake_builder.concurrent_updates.return_value = fake_builder
    fake_builder.build.return_value = fake_app

    monkeypatch.setattr(bot, "telegram_bot_token", lambda: "test-tg-token")
    monkeypatch.setattr(bot, "ApplicationBuilder", lambda: fake_builder)
    monkeypatch.setattr(bot, "_ensure_main_thread_event_loop", lambda: None)
    bot.main()

    assert len(registered) >= 11

    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    ran: list[str] = []
    monkeypatch.setattr(
        bot,
        "run_agent",
        lambda task, **_: ran.append(task) or type("Result", (), {"text": "ok"})(),
    )

    seen_callbacks: set[object] = set()
    for handler in registered:
        callback = getattr(handler, "callback", None)
        assert callback is not None, f"Registered handler {handler!r} lacks .callback"
        if callback in seen_callbacks:
            continue
        seen_callbacks.add(callback)
        # ignore_non_private never replies to anyone, allowed or not.
        if callback is bot.ignore_non_private:
            continue
        update = _Update(999, text="untrusted command")
        context = _Context(args=["sakking"])
        asyncio.run(callback(update, context))
        assert update.message.replies == [_REFUSAL], (
            f"Registered Telegram handler {callback!r} did not refuse unauthorized user"
        )
        assert ran == []


def test_same_chat_runs_are_serialized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two quick messages from one chat must not run (and open the DB) concurrently."""
    import threading
    import time

    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "999")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    active = 0
    peak = 0
    guard = threading.Lock()

    def fake_run_agent(task: str, **_: object) -> object:
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with guard:
            active -= 1
        return type("Result", (), {"text": "ok"})()

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    context = _Context()

    async def both() -> None:
        await asyncio.gather(
            bot._reply_with_agent_result(_Update(999, text="a"), context, "a"),
            bot._reply_with_agent_result(_Update(999, text="b"), context, "b"),
        )

    asyncio.run(both())

    assert peak == 1


def test_database_error_is_logged_and_reported_generically(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A sqlite error reaches the user as a generic reply and the operator as a traceback."""
    import sqlite3

    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "999")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)

    def fake_run_agent(task: str, **_: object) -> object:
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    update = _Update(999, text="hello")
    with caplog.at_level("ERROR"):
        asyncio.run(bot._reply_with_agent_result(update, _Context(), "hello"))

    assert len(update.message.replies) == 1
    assert "memory database is unavailable" in update.message.replies[0]
    assert "unable to open database file" not in update.message.replies[0]
    assert any(r.exc_info for r in caplog.records)  # traceback recorded


def test_second_message_is_told_it_is_queued(monkeypatch: pytest.MonkeyPatch) -> None:
    """A message that arrives while a run is in progress gets an acknowledgement."""
    import time

    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "999")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)

    def fake_run_agent(task: str, **_: object) -> object:
        time.sleep(0.05)
        return type("Result", (), {"text": f"done {task}"})()

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    context = _Context()
    first, second = _Update(999, text="a"), _Update(999, text="b")

    async def both() -> None:
        await asyncio.gather(
            bot._reply_with_agent_result(first, context, "a"),
            bot._reply_with_agent_result(second, context, "b"),
        )

    asyncio.run(both())

    assert first.message.replies == ["done a"]
    assert second.message.replies[0].startswith("Still working on your previous message")
    assert second.message.replies[-1] == "done b"


@pytest.mark.parametrize(
    "handler_name",
    [
        "start",
        "set_model",
        "set_persona",
        "list_models",
        "session_status",
        "workflow",
        "workflows",
        "help_command",
    ],
)
def test_command_handlers_ignore_none_message(
    monkeypatch: pytest.MonkeyPatch, handler_name: str
) -> None:
    """QUAL-04: Non-message updates (update.message is None) return cleanly without AttributeError."""
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    update = _Update(123)
    update.message = None  # type: ignore[assignment]
    asyncio.run(getattr(bot, handler_name)(update, _Context(args=["sakking"])))


def test_reply_with_agent_result_ignores_none_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """QUAL-04: _reply_with_agent_result returns cleanly when update.message is None."""
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    update = _Update(123)
    update.message = None  # type: ignore[assignment]
    asyncio.run(bot._reply_with_agent_result(update, _Context(), "hello"))


def test_reply_with_agent_result_forwards_persona_and_catches_unexpected_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """QUAL-04: persona=session.persona is forwarded to run_agent; unexpected errors reply safely."""
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    captured: dict[str, object] = {}

    def fake_run_agent(task: str, **kwargs: object) -> object:
        captured.update(kwargs)
        return type("Result", (), {"text": "ok"})()

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    ctx = _Context()
    session = bot._get_chat_session(ctx, 123)
    session.persona = "saksee"
    update = _Update(123, text="hello")
    asyncio.run(bot._reply_with_agent_result(update, ctx, "hello"))
    assert captured["persona"] == "saksee"

    def crashing_run_agent(task: str, **_: object) -> object:
        raise RuntimeError("sensitive internal crash detail")

    monkeypatch.setattr(bot, "run_agent", crashing_run_agent)
    u_err = _Update(123, text="boom")
    with caplog.at_level("ERROR"):
        asyncio.run(bot._reply_with_agent_result(u_err, ctx, "boom"))
    assert len(u_err.message.replies) == 1
    assert "unexpected error" in u_err.message.replies[0].lower()
    assert "sensitive internal crash detail" not in u_err.message.replies[0]
    assert any(r.exc_info for r in caplog.records)


def test_session_status_avoids_unescaped_markdown(monkeypatch: pytest.MonkeyPatch) -> None:
    """SEC-23 / QUAL-04: session_status sends plain text so special chars in model name never break Markdown."""
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "123")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    ctx = _Context()
    session = bot._get_chat_session(ctx, 123)
    session.model = "my_model`bad*_[x]"
    update = _Update(123)

    asyncio.run(bot.session_status(update, ctx))

    assert "my_model`bad*_[x]" in update.message.replies[-1]
    assert update.message.parse_modes[-1] is None


def test_messages_past_the_queue_limit_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """One user cannot queue unlimited runs; the queue opens again once it drains."""
    import time

    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "999")
    monkeypatch.setattr(bot, "MemoryStore", _FakeStore)
    ran: list[str] = []

    def fake_run_agent(task: str, **_: object) -> object:
        ran.append(task)
        time.sleep(0.02)
        return type("Result", (), {"text": f"done {task}"})()

    monkeypatch.setattr(bot, "run_agent", fake_run_agent)
    context = _Context()
    updates = [_Update(999, text=str(i)) for i in range(bot.MAX_PENDING_MESSAGES + 2)]

    async def flood() -> None:
        await asyncio.gather(
            *(bot._reply_with_agent_result(u, context, str(i)) for i, u in enumerate(updates))
        )

    asyncio.run(flood())
    assert len(ran) == bot.MAX_PENDING_MESSAGES
    for update in updates[bot.MAX_PENDING_MESSAGES :]:
        assert update.message.replies == [
            "Too many messages are waiting. Please send this one again later."
        ]

    later = _Update(999, text="later")
    asyncio.run(bot._reply_with_agent_result(later, context, "later"))
    assert later.message.replies == ["done later"]
