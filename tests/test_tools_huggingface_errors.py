"""Error-path tests for the ``huggingface_inference`` tool in ``agent/tools.py``.

The happy path is covered in ``test_tools.py``. These cases pin how HTTP
failures, network failures and malformed router responses surface to the
agent: as a ``RuntimeError`` with a useful message, never as a silent empty
result.
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from typing import Any

import pytest

from sakthai.agent.tools import _huggingface_inference
from sakthai.memory.store import MemoryStore


class _Response:
    def __init__(self, body: Any) -> None:
        self._body = json.dumps(body).encode("utf-8")

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


@pytest.fixture(autouse=True)
def _hf_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "sakthai.auth.resolve_huggingface_credentials",
        lambda: ("https://router.huggingface.co/v1", "hf_test_token"),
    )


def _call(monkeypatch: pytest.MonkeyPatch, response_or_exc: Any) -> None:
    def fake_urlopen(request: object, timeout: int) -> Any:
        del request, timeout
        if isinstance(response_or_exc, BaseException):
            raise response_or_exc
        return _Response(response_or_exc)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


def _run() -> str:
    return _huggingface_inference({"prompt": "hello"}, MemoryStore(":memory:"))


def test_http_error_reports_status_and_body(monkeypatch: pytest.MonkeyPatch) -> None:
    exc = urllib.error.HTTPError(
        "https://router.huggingface.co/v1/chat/completions",
        429,
        "Too Many Requests",
        None,
        io.BytesIO(b"rate limited"),
    )
    _call(monkeypatch, exc)

    with pytest.raises(RuntimeError, match=r"failed: HTTP 429: rate limited") as info:
        _run()
    assert isinstance(info.value.__cause__, urllib.error.HTTPError)


def test_http_error_body_is_truncated_to_500_chars(monkeypatch: pytest.MonkeyPatch) -> None:
    exc = urllib.error.HTTPError(
        "https://router.huggingface.co/v1/chat/completions",
        500,
        "Server Error",
        None,
        io.BytesIO(b"x" * 900),
    )
    _call(monkeypatch, exc)

    with pytest.raises(RuntimeError) as info:
        _run()
    message = str(info.value)
    assert "HTTP 500: " in message
    assert message.count("x") == 500


@pytest.mark.parametrize(
    "exc",
    [urllib.error.URLError("name resolution failed"), TimeoutError("timed out")],
)
def test_network_failure_is_wrapped_as_runtime_error(
    monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    _call(monkeypatch, exc)

    with pytest.raises(RuntimeError, match="request failed") as info:
        _run()
    assert info.value.__cause__ is exc


@pytest.mark.parametrize(
    "body",
    [
        {"choices": []},
        {"choices": ["not-a-dict"]},
        {},
    ],
)
def test_response_without_choice_is_rejected(
    monkeypatch: pytest.MonkeyPatch, body: dict[str, Any]
) -> None:
    _call(monkeypatch, body)

    with pytest.raises(RuntimeError, match="no completion choices"):
        _run()


@pytest.mark.parametrize(
    "message",
    [
        {"content": None},
        {"content": "   "},
        {},
        "plain string message",
    ],
)
def test_empty_or_non_text_completion_is_rejected(
    monkeypatch: pytest.MonkeyPatch, message: Any
) -> None:
    _call(monkeypatch, {"choices": [{"message": message}]})

    with pytest.raises(RuntimeError, match="empty completion"):
        _run()


def test_completion_text_is_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    _call(monkeypatch, {"choices": [{"message": {"content": "  hi there \n"}}]})

    assert _run() == "hi there"
