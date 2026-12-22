"""Gated Dual-Channel Outbound Dispatcher for Telegram and Discord."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class DispatchResult:
    draft_id: str
    channels_dispatched: list[str]
    dry_run: bool
    success: bool
    errors: dict[str, str] = field(default_factory=dict)
    payloads: dict[str, Any] = field(default_factory=dict)


DEFAULT_CHANNELS = ("telegram", "discord")


def _approval_mac(
    draft_id: str, content: str, channels: Sequence[str] | None, expires: str, secret: str
) -> str:
    message = json.dumps([draft_id, content, sorted(channels or DEFAULT_CHANNELS), expires])
    return hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_approval_token(
    draft_id: str,
    content: str,
    secret: str,
    *,
    channels: Sequence[str] | None = None,
    ttl_seconds: int = 86_400,
) -> str:
    """Approve exactly this content for these channels: ``<expiry>.<HMAC SHA256>``."""
    expires = str(int(time.time()) + ttl_seconds)
    return f"{expires}.{_approval_mac(draft_id, content, channels, expires, secret)}"


def verify_approval_token(
    draft_id: str,
    content: str,
    token: str,
    secret: str,
    *,
    channels: Sequence[str] | None = None,
) -> bool:
    """Verify an unexpired approval token for this draft, content and channels."""
    if not token or not secret:
        return False
    expires, _, mac = token.partition(".")
    expected = _approval_mac(draft_id, content, channels, expires, secret)
    # The expiry is signed, so it is a number once the MAC matches.
    return hmac.compare_digest(expected.encode(), mac.encode()) and time.time() <= int(expires)


def dispatch_social_post(
    draft_id: str,
    content: str,
    approval_token: str,
    channels: list[str] | None = None,
    dry_run: bool = False,
    secret: str | None = None,
    telegram_bot_token: str | None = None,
    telegram_chat_id: str | None = None,
    discord_webhook_url: str | None = None,
    timeout: float = 10.0,
) -> DispatchResult:
    """Dispatch an approved social post to Telegram and Discord channels."""
    auth_secret = secret or os.environ.get("SAKTHAI_APPROVAL_SECRET", "")
    if not auth_secret or not verify_approval_token(
        draft_id, content, approval_token, auth_secret, channels=channels
    ):
        raise PermissionError("Invalid or unauthorized HMAC approval token for social dispatch")

    target_channels = channels or list(DEFAULT_CHANNELS)
    payloads: dict[str, Any] = {}
    errors: dict[str, str] = {}
    dispatched: list[str] = []

    # Prepare payloads
    if "telegram" in target_channels:
        chat_id = telegram_chat_id or os.environ.get("TELEGRAM_BROADCAST_CHAT_ID", "")
        payloads["telegram"] = {
            "chat_id": chat_id,
            "text": content,
            "parse_mode": "Markdown",
        }

    if "discord" in target_channels:
        payloads["discord"] = {
            "content": content,
        }

    if dry_run:
        return DispatchResult(
            draft_id=draft_id,
            channels_dispatched=target_channels,
            dry_run=True,
            success=True,
            payloads=payloads,
        )

    # Live dispatch
    if "telegram" in target_channels:
        token = telegram_bot_token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = telegram_chat_id or os.environ.get("TELEGRAM_BROADCAST_CHAT_ID", "")
        if not token or not chat_id:
            errors["telegram"] = "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_BROADCAST_CHAT_ID"
        else:
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            try:
                resp = httpx.post(url, json=payloads["telegram"], timeout=timeout)
                if resp.status_code == 200:
                    dispatched.append("telegram")
                else:
                    errors["telegram"] = f"HTTP {resp.status_code}: {resp.text}"
            except Exception as exc:
                from ..config import redact_secrets

                errors["telegram"] = redact_secrets(str(exc).replace(token, "[REDACTED]"))

    if "discord" in target_channels:
        webhook_url = discord_webhook_url or os.environ.get("DISCORD_ANNOUNCEMENT_WEBHOOK_URL", "")
        if not webhook_url:
            errors["discord"] = "Missing DISCORD_ANNOUNCEMENT_WEBHOOK_URL"
        else:
            try:
                resp = httpx.post(webhook_url, json=payloads["discord"], timeout=timeout)
                if resp.status_code in (200, 204):
                    dispatched.append("discord")
                else:
                    errors["discord"] = f"HTTP {resp.status_code}: {resp.text}"
            except Exception as exc:
                from ..config import redact_secrets

                errors["discord"] = redact_secrets(str(exc).replace(webhook_url, "[REDACTED]"))

    success = len(errors) == 0 and len(dispatched) == len(target_channels)
    return DispatchResult(
        draft_id=draft_id,
        channels_dispatched=dispatched,
        dry_run=False,
        success=success,
        errors=errors,
        payloads=payloads,
    )
