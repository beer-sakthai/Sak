"""Cloudflare DNS and Nameserver management automation.

Provides account nameserver set creation and DNS record provisioning
adapting the Cloudflare Python SDK.
"""

from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


class CloudflareUnavailableError(RuntimeError):
    """The Cloudflare API cannot be called, so nothing was changed."""


def get_cloudflare_client(api_token: str | None = None) -> Any:
    """Return a Cloudflare client, or raise CloudflareUnavailableError."""
    token = api_token or os.environ.get("CLOUDFLARE_API_TOKEN")
    if not token:
        raise CloudflareUnavailableError("Set CLOUDFLARE_API_TOKEN or pass api_token.")
    try:
        from cloudflare import Cloudflare
    except ImportError as exc:
        raise CloudflareUnavailableError(
            "The Cloudflare SDK is not installed: pip install cloudflare"
        ) from exc
    return Cloudflare(api_token=token)


def create_nameserver_set(
    account_id: str,
    name: str,
    nameservers: list[dict[str, str]],
    client: Any | None = None,
    api_token: str | None = None,
) -> dict[str, Any]:
    """Create a custom nameserver set under a Cloudflare account."""
    if not account_id:
        raise ValueError("account_id is required")
    if not name:
        raise ValueError("name is required")
    if not nameservers:
        raise ValueError("nameservers list cannot be empty")

    cf = client or get_cloudflare_client(api_token)
    try:
        res = cf.dns.settings.account.nameserver_sets.create(
            account_id=account_id,
            name=name,
            nameservers=nameservers,
        )
        return (
            dict(res)
            if isinstance(res, dict)
            else {"id": res.id, "name": name, "nameservers": nameservers}
        )
    except Exception as exc:
        logger.error("Cloudflare nameserver set creation failed: %s", exc)
        raise


def list_nameserver_sets(
    account_id: str,
    client: Any | None = None,
    api_token: str | None = None,
) -> list[dict[str, Any]]:
    """List configured nameserver sets for an account."""
    if not account_id:
        raise ValueError("account_id is required")

    cf = client or get_cloudflare_client(api_token)
    try:
        res = cf.dns.settings.account.nameserver_sets.list(account_id=account_id)
        return list(res)
    except Exception as exc:
        logger.error("Cloudflare nameserver list failed: %s", exc)
        raise


def upsert_dns_record(
    zone_id: str,
    record_type: str,
    name: str,
    content: str,
    ttl: int = 1,
    proxied: bool = False,
    client: Any | None = None,
    api_token: str | None = None,
) -> dict[str, Any]:
    """Create a DNS record. Despite the name, an existing record is not updated."""
    if not zone_id:
        raise ValueError("zone_id is required")
    if not name or not content:
        raise ValueError("name and content are required")

    cf = client or get_cloudflare_client(api_token)
    try:
        res = cf.dns.records.create(
            zone_id=zone_id,
            type=record_type.upper(),
            name=name,
            content=content,
            ttl=ttl,
            proxied=proxied,
        )
        return (
            dict(res)
            if isinstance(res, dict)
            else {"id": res.id, "name": name, "content": content}
        )
    except Exception as exc:
        logger.error("Cloudflare DNS record create failed: %s", exc)
        raise
