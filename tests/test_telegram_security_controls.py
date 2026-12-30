"""Telegram ``/persona`` and ``/model`` gates (2026-12-30 audit, SEC-03 and SEC-04)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from sakthai.telegram import bot

USER = 123


def _send(handler: str, arg: str | None = None) -> tuple[str, bot.TelegramSession]:
    """Run one command as USER; return the reply and the chat's session."""
    replies: list[str] = []

    async def reply_text(text: str, **_: Any) -> None:
        replies.append(text)

    update: Any = SimpleNamespace(
        effective_user=SimpleNamespace(id=USER),
        effective_chat=SimpleNamespace(id=USER),
        message=SimpleNamespace(reply_text=reply_text),
    )
    context: Any = SimpleNamespace(
        args=[arg] if arg else [], application=SimpleNamespace(bot_data={})
    )
    asyncio.run(getattr(bot, handler)(update, context))
    return replies[-1], bot._get_chat_session(context, USER)


@pytest.mark.parametrize(
    ("allowed", "admins", "may_switch"),
    [
        ("123", None, True),
        ("123, 123", None, True),
        ("123", "  ", True),
        ("123,456", None, False),
        ("123,456", "456", False),
        ("123,456", "456 123", True),
        ("123", "456", False),
        # A typo in the admin list must not fall back to single-operator mode.
        ("123", "not-an-id", False),
    ],
)
def test_only_admins_switch_persona(
    monkeypatch: pytest.MonkeyPatch, allowed: str, admins: str | None, may_switch: bool
) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", allowed)
    monkeypatch.delenv("TELEGRAM_ADMIN_USER_IDS", raising=False)
    if admins is not None:
        monkeypatch.setenv("TELEGRAM_ADMIN_USER_IDS", admins)

    reply, session = _send("set_persona", "sakking")

    assert session.persona == ("sakking" if may_switch else None)
    assert ("restricted to bot admins" in reply) is not may_switch


def test_admin_id_alone_does_not_grant_access(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "456")
    monkeypatch.setenv("TELEGRAM_ADMIN_USER_IDS", str(USER))
    reply, session = _send("set_persona", "sakking")
    assert "not authorized" in reply
    assert session.persona is None


def test_missing_user_id_is_never_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TELEGRAM_ADMIN_USER_IDS", raising=False)
    assert bot._is_admin(None) is False
    monkeypatch.setenv("TELEGRAM_ADMIN_USER_IDS", str(USER))
    assert bot._is_admin(None) is False


@pytest.mark.parametrize(
    ("configured", "model", "accepted"),
    [
        (None, bot.RECOMMENDED_MODELS[0], True),
        (None, "claude-opus-4-8", False),
        (" , ", "claude-opus-4-8", False),
        ("org/one, org/two", "org/two", True),
        ("org/one, org/two", bot.RECOMMENDED_MODELS[0], False),
    ],
)
def test_model_must_be_on_the_allowlist(
    monkeypatch: pytest.MonkeyPatch, configured: str | None, model: str, accepted: bool
) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", str(USER))
    monkeypatch.delenv("TELEGRAM_ALLOWED_MODELS", raising=False)
    if configured is not None:
        monkeypatch.setenv("TELEGRAM_ALLOWED_MODELS", configured)

    reply, session = _send("set_model", model)

    assert session.model == (model if accepted else None)
    assert ("is not permitted" in reply) is not accepted


def test_models_lists_what_model_accepts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", str(USER))
    monkeypatch.setenv("TELEGRAM_ALLOWED_MODELS", "org/one")
    reply, _ = _send("list_models")
    assert "org/one" in reply
    assert bot.RECOMMENDED_MODELS[0] not in reply
