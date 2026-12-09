"""Store customer leads in the memory database."""

from __future__ import annotations

import json
import math
from typing import Any

from ..memory.store import MemoryStore

VALID_LEAD_STATUSES: tuple[str, ...] = ("NEW", "QUOTED", "WON", "LOST")


def validate_amount(name: str, value: float | None) -> float | None:
    """Return ``value`` as a float, rejecting ``nan``, ``inf`` and negatives.

    ``None`` means "not provided" and passes through. The check lives here, not
    in Click: ``FloatRange(min=0)`` lets ``nan`` through because ``nan < 0`` is
    false.
    """
    if value is None:
        return None
    amount = float(value)
    if not math.isfinite(amount) or amount < 0:
        raise ValueError(f"`{name}` must be a finite, non-negative number.")
    return amount


def capture_lead(
    *,
    name: str | None = None,
    phone: str | None = None,
    email: str | None = None,
    query: str,
    status: str | None = None,
    deal_value: float | None = None,
    monthly_recurring_revenue: float | None = None,
    notes: str | None = None,
    store: MemoryStore | None = None,
) -> int:
    """Store a lead as a structured fact and return its id."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("`query` is required and must be a non-empty string.")

    payload: dict[str, Any] = {"query": query.strip()}
    for field_name, raw in (("name", name), ("phone", phone), ("email", email)):
        if isinstance(raw, str) and raw.strip():
            payload[field_name] = raw.strip()

    if "name" not in payload and "phone" not in payload and "email" not in payload:
        raise ValueError("At least one of `name`, `phone`, or `email` is required.")

    if status is not None:
        st = status.upper().strip()
        payload["status"] = st if st in VALID_LEAD_STATUSES else "NEW"
    deal = validate_amount("deal_value", deal_value)
    if deal is not None:
        payload["deal_value"] = deal
    mrr = validate_amount("monthly_recurring_revenue", monthly_recurring_revenue)
    if mrr is not None:
        payload["monthly_recurring_revenue"] = mrr
    if isinstance(notes, str) and notes.strip():
        payload["notes"] = notes.strip()

    lead_key = payload.get("name") or payload.get("email") or payload.get("phone")
    encoded = json.dumps(payload, ensure_ascii=False)
    if store is not None:
        return store.add_fact(encoded, kind="lead", key=lead_key)
    with MemoryStore() as memory_store:
        return memory_store.add_fact(encoded, kind="lead", key=lead_key)
