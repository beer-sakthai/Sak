"""Regression tests for the Telegram findings of the 2026-12-22 security audit."""

from __future__ import annotations

import importlib
import logging
from unittest.mock import MagicMock

import pytest
from telegram import Update, User
from telegram.ext import ApplicationBuilder


def test_bot_keeps_request_urls_out_of_the_logs() -> None:
    """httpx logs each URL at INFO, and a Bot API URL contains the bot token."""
    httpx_logger = logging.getLogger("httpx")
    root = logging.getLogger()
    previous = (httpx_logger.level, root.level)
    httpx_logger.setLevel(logging.NOTSET)
    root.setLevel(logging.INFO)
    try:
        import sakthai.telegram.bot as bot

        importlib.reload(bot)
        assert not httpx_logger.isEnabledFor(logging.INFO)
        assert httpx_logger.isEnabledFor(logging.WARNING)
    finally:
        httpx_logger.setLevel(previous[0])
        root.setLevel(previous[1])


@pytest.mark.parametrize(
    ("chat_type", "answered"),
    [("private", True), ("group", False), ("supergroup", False), ("channel", False)],
)
@pytest.mark.parametrize("text", ["/status", "/workflow x", "hello"])
def test_only_private_chats_reach_the_handlers(
    monkeypatch: pytest.MonkeyPatch, chat_type: str, answered: bool, text: str
) -> None:
    """In a group, everyone would read an allowed user's private answer."""
    import sakthai.telegram.bot as bot

    app = ApplicationBuilder().token("1:x").build()
    monkeypatch.setattr(app, "run_polling", lambda: None)
    builder = MagicMock()
    builder.token.return_value.concurrent_updates.return_value.build.return_value = app
    monkeypatch.setattr(bot, "ApplicationBuilder", lambda: builder)
    monkeypatch.setattr(bot, "telegram_bot_token", lambda: "1:x")
    bot.main()

    entities = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
    message = {
        "message_id": 1,
        "date": 0,
        "chat": {"id": 5, "type": chat_type, "title": "t"},
        "from": {"id": 7, "is_bot": False, "first_name": "Beer"},
        "text": text,
        "entities": entities if text.startswith("/") else [],
    }
    kind = "channel_post" if chat_type == "channel" else "message"
    app.bot._bot_user = User(id=1, is_bot=True, first_name="b", username="b")
    update = Update.de_json({"update_id": 1, kind: message}, app.bot)
    first = next(h for h in app.handlers[0] if h.check_update(update) not in (None, False))
    assert (first.callback is not bot.ignore_non_private) is answered
