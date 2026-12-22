"""Regression tests for the Telegram findings of the 2026-12-22 security audit."""

from __future__ import annotations

import importlib
import logging

import pytest

from sakthai.telegram import dispatcher
from sakthai.telegram.dispatcher import (
    dispatch_social_post,
    generate_approval_token,
    verify_approval_token,
)

SECRET = "test-approval-secret"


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


def test_approved_content_cannot_be_swapped() -> None:
    token = generate_approval_token("d1", "approved text", SECRET)
    with pytest.raises(PermissionError):
        dispatch_social_post("d1", "attacker text", token, secret=SECRET, dry_run=True)
    assert dispatch_social_post("d1", "approved text", token, secret=SECRET, dry_run=True).success


def test_approval_covers_the_channels() -> None:
    token = generate_approval_token("d1", "text", SECRET, channels=["telegram"])
    assert verify_approval_token("d1", "text", token, SECRET, channels=["telegram"])
    assert not verify_approval_token("d1", "text", token, SECRET)


def test_approval_expires_and_its_expiry_is_signed(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1000.0
    monkeypatch.setattr(dispatcher.time, "time", lambda: now)
    token = generate_approval_token("d1", "text", SECRET, ttl_seconds=60)
    assert verify_approval_token("d1", "text", token, SECRET)
    now = 1061.0
    assert not verify_approval_token("d1", "text", token, SECRET)
    extended = "9999999999." + token.partition(".")[2]
    assert not verify_approval_token("d1", "text", extended, SECRET)


@pytest.mark.parametrize("token", ["garbage", "abc.def", "9999999999.é", "."])
def test_malformed_approval_tokens_are_refused(token: str) -> None:
    assert not verify_approval_token("d1", "text", token, SECRET)
