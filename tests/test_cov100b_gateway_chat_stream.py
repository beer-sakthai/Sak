"""Branch-closing tests for the streaming path of ``sakthai gateway chat``.

Covers SSE chunk parsing: non-``data:`` lines are skipped, chunks without
choices or content are ignored, malformed JSON is tolerated, and the
``[DONE]`` sentinel ends the stream. Transport failures exit non-zero.
"""

from __future__ import annotations

import io
import urllib.request
from typing import Any

import pytest
from click.testing import CliRunner

from sakthai.cli import main


class _FakeResponse(io.BytesIO):
    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def _sse(*lines: str) -> _FakeResponse:
    return _FakeResponse("".join(f"{line}\n" for line in lines).encode("utf-8"))


def test_stream_skips_noise_and_prints_content_deltas(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _sse(
        ": keep-alive",
        'data: {"choices": [{"delta": {"content": "Hel"}}]}',
        'data: {"choices": []}',
        'data: {"choices": [{"delta": {}}]}',
        "data: not-json",
        'data: {"choices": [{"delta": {"content": "lo"}}]}',
        "data: [DONE]",
        'data: {"choices": [{"delta": {"content": "ignored"}}]}',
    )
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: body)

    result = CliRunner().invoke(main, ["gateway", "chat", "hi", "--stream"])

    assert result.exit_code == 0
    assert "Hello" in result.output
    assert "ignored" not in result.output


def test_stream_sends_bearer_token_when_given(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_urlopen(req: urllib.request.Request, **_kw: object) -> _FakeResponse:
        seen["auth"] = req.get_header("Authorization")
        return _sse("data: [DONE]")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    result = CliRunner().invoke(main, ["gateway", "chat", "hi", "--stream", "--token", "tok-123"])

    assert result.exit_code == 0
    assert seen["auth"] == "Bearer tok-123"


def test_stream_reports_transport_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object, **_kw: object) -> None:
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)

    result = CliRunner().invoke(main, ["gateway", "chat", "hi", "--stream"])

    assert result.exit_code != 0
    assert "Streaming error: connection refused" in result.output


def test_stream_ends_cleanly_without_done_sentinel(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _sse('data: {"choices": [{"delta": {"content": "partial"}}]}')
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: body)

    result = CliRunner().invoke(main, ["gateway", "chat", "hi", "--stream"])

    assert result.exit_code == 0
    assert "partial" in result.output
