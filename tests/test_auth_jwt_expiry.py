"""Tests for ``auth._jwt_expiry_ms``: reading ``exp`` from an unverified JWT.

The helper runs on tokens from external CLI credential files. Anything that is
not a well-formed JWT with a positive numeric ``exp`` must return ``None`` so
the caller falls back to "no known expiry" instead of crashing or trusting a
bogus value.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from sakthai.auth import _jwt_expiry_ms


def _jwt(payload: Any) -> str:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return f"header.{body}.signature"


def test_valid_exp_is_returned_in_milliseconds() -> None:
    assert _jwt_expiry_ms(_jwt({"exp": 1_700_000_000})) == 1_700_000_000_000


def test_fractional_exp_is_truncated_to_whole_milliseconds() -> None:
    assert _jwt_expiry_ms(_jwt({"exp": 1_700_000_000.5})) == 1_700_000_000_500


@pytest.mark.parametrize(
    "token",
    [
        "",
        "only-one-part",
        "two.parts",
        "four.parts.are.too.many",
        "header..signature",
    ],
)
def test_wrong_shape_returns_none(token: str) -> None:
    assert _jwt_expiry_ms(token) is None


def test_undecodable_payload_returns_none() -> None:
    assert _jwt_expiry_ms("header.!!!not-base64!!!.signature") is None


def test_non_utf8_payload_returns_none() -> None:
    assert _jwt_expiry_ms(_jwt(b"\xff\xfe\x00")) is None


def test_non_json_payload_returns_none() -> None:
    assert _jwt_expiry_ms(_jwt(b"{not json")) is None


@pytest.mark.parametrize("payload", [["exp", 1], "exp", 42, None])
def test_non_object_payload_returns_none(payload: Any) -> None:
    assert _jwt_expiry_ms(_jwt(payload)) is None


@pytest.mark.parametrize(
    "claims",
    [
        {},
        {"exp": None},
        {"exp": "1700000000"},
        {"exp": True},
        {"exp": 0},
        {"exp": -5},
    ],
)
def test_missing_or_invalid_exp_returns_none(claims: dict[str, Any]) -> None:
    assert _jwt_expiry_ms(_jwt(claims)) is None
