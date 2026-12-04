"""Authorization on every Telegram bot handler.

``telegram/bot.py`` is omitted from coverage and runs ``run_agent()``
in-process, so a handler registered without the ``_is_authorized`` check would
hand the agent to anyone who finds the bot. These tests collect the handlers
``main()`` registers, rather than a hand-kept list, so a new one is covered the
moment it is added.
"""

from __future__ import annotations

import asyncio
import types
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

bot = pytest.importorskip("sakthai.telegram.bot")

ALLOWED_ID = 111
STRANGER_ID = 999
DENIED = "Sorry, you are not authorized to use this bot."

# Handlers that answer anyone, on purpose. ``/help`` prints static usage text.
PUBLIC_HANDLERS = {"help_command"}


def _registered_callbacks(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Run ``main()`` against a fake application and return its handlers."""
    added: list[Any] = []
    app = types.SimpleNamespace(add_handler=added.append, run_polling=lambda: None)
    builder = MagicMock()
    builder.return_value.token.return_value.build.return_value = app
    monkeypatch.setattr(bot, "ApplicationBuilder", builder)
    monkeypatch.setattr(bot, "_ensure_main_thread_event_loop", lambda: None)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    bot.main()
    return {handler.callback.__name__: handler.callback for handler in added}


def _update(user_id: int) -> tuple[Any, Any]:
    message = types.SimpleNamespace(text="hello there", reply_text=AsyncMock())
    update = types.SimpleNamespace(
        effective_user=types.SimpleNamespace(id=user_id),
        effective_chat=types.SimpleNamespace(id=42),
        message=message,
    )
    context = types.SimpleNamespace(
        args=["sakking"], application=types.SimpleNamespace(bot_data={})
    )
    return update, context


@pytest.fixture
def agent(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", str(ALLOWED_ID))
    fake = MagicMock(return_value=types.SimpleNamespace(text="agent reply"))
    monkeypatch.setattr(bot, "run_agent", fake)
    return fake


def test_every_handler_is_registered_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    callbacks = _registered_callbacks(monkeypatch)
    assert "handle_text" in callbacks
    assert set(callbacks) >= PUBLIC_HANDLERS


def test_every_non_public_handler_rejects_a_stranger(
    monkeypatch: pytest.MonkeyPatch, agent: MagicMock
) -> None:
    workflows = MagicMock()
    monkeypatch.setattr(bot, "workflow_executor", workflows)
    callbacks = _registered_callbacks(monkeypatch)

    checked = []
    for name, callback in sorted(callbacks.items()):
        if name in PUBLIC_HANDLERS:
            continue
        update, context = _update(STRANGER_ID)
        asyncio.run(callback(update, context))
        update.message.reply_text.assert_awaited_once_with(DENIED)
        assert context.application.bot_data == {}, f"{name} opened a session"
        checked.append(name)

    assert len(checked) >= 8
    agent.assert_not_called()
    assert workflows.mock_calls == []


def test_a_missing_user_is_rejected(agent: MagicMock) -> None:
    update, context = _update(STRANGER_ID)
    update.effective_user = None
    asyncio.run(bot.handle_text(update, context))
    update.message.reply_text.assert_awaited_once_with(DENIED)
    agent.assert_not_called()


def test_an_allowed_user_reaches_the_agent(agent: MagicMock) -> None:
    # The control for the rejection tests: the same fakes do reach run_agent.
    update, context = _update(ALLOWED_ID)
    asyncio.run(bot.handle_text(update, context))
    agent.assert_called_once()
    assert agent.call_args.args[0] == "hello there"
    update.message.reply_text.assert_awaited_once_with("agent reply")
    for session in context.application.bot_data["telegram_sessions"].values():
        session.store.close()
