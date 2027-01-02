"""``sak gateway status|models|chat``: URL checks, JSON envelopes, hints and redaction."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from io import BytesIO
from typing import Any

import pytest
from click.testing import CliRunner, Result

import sakthai.cli.gateway as cli_gateway
from sakthai.cli import main

_REPLY = {"choices": [{"message": {"role": "assistant", "content": "sawasdee"}}]}
_TOKEN = "gw-" + "x" * 20


def _run(*argv: str) -> Result:
    return CliRunner().invoke(main, ["gateway", *argv])


def _answer(monkeypatch: pytest.MonkeyPatch, code: int, data: Any) -> list[str]:
    """Have the gateway give this answer; returns the URLs requested."""
    urls: list[str] = []

    def fake(url: str, **_kw: Any) -> tuple[int, Any]:
        urls.append(url)
        return code, data

    monkeypatch.setattr(cli_gateway, "_make_request", fake)
    return urls


def _fail(monkeypatch: pytest.MonkeyPatch, message: str) -> None:
    def fake(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError(message)

    monkeypatch.setattr(cli_gateway, "_make_request", fake)


@pytest.mark.parametrize("argv", [["status"], ["models"], ["chat", "hi"], ["chat", "hi", "-s"]])
@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "ftp://host/x", "localhost:8080", "http://", "http://[::1", ""]
)
def test_url_must_be_http(monkeypatch: pytest.MonkeyPatch, argv: list[str], url: str) -> None:
    def refuse(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("a request was sent")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    res = _run(*argv, "--url", url)
    assert res.exit_code == 2
    assert "must be an http:// or https:// URL" in res.output


def test_rejected_url_is_a_usage_error_envelope() -> None:
    res = _run("status", "--url", "file:///etc/passwd", "--json")
    assert res.exit_code == 2
    assert json.loads(res.stdout)["error"]["code"] == "USAGE_ERROR"


@pytest.mark.parametrize("url", ["https://gw.example", "HTTP://gw.example/"])
def test_http_urls_are_accepted(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    urls = _answer(monkeypatch, 200, {"status": "healthy"})
    assert _run("status", "--url", url, "--json").exit_code == 0
    assert urls == [f"{url.rstrip('/')}/health"]


@pytest.mark.parametrize(
    "argv", [["gateway", "chat", "hi", "--json"], ["--json", "gateway", "chat", "hi"]]
)
def test_chat_json_wraps_the_response(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:
    _answer(monkeypatch, 200, _REPLY)
    res = CliRunner().invoke(main, argv)
    assert res.exit_code == 0
    envelope = json.loads(res.stdout)
    assert envelope["schema"] == "sak.cli/v1"
    assert envelope["ok"] is True
    assert envelope["data"] == _REPLY


def test_chat_prints_the_reply_even_when_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    _answer(monkeypatch, 200, _REPLY)
    assert _run("chat", "hi", "--quiet").stdout == "sawasdee\n"


def test_chat_json_refuses_stream() -> None:
    res = _run("chat", "hi", "--json", "--stream")
    assert res.exit_code == 2
    error = json.loads(res.stdout)["error"]
    assert error["code"] == "USAGE_ERROR"
    assert "--stream" in error["message"]


@pytest.mark.parametrize("argv", [["status"], ["models"], ["chat", "hi"]])
def test_errors_carry_a_hint(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:
    _fail(monkeypatch, "connection refused")
    res = _run(*argv, "--json")
    assert res.exit_code == 1
    error = json.loads(res.stdout)["error"]
    assert error["code"] == "GATEWAY_UNREACHABLE"
    assert "sak gateway serve" in error["hint"]

    _answer(monkeypatch, 503, "overloaded")
    res = _run(*argv, "--json")
    assert res.exit_code == 1
    error = json.loads(res.stdout)["error"]
    assert error["code"] == "GATEWAY_ERROR"
    assert "--token" in error["hint"]
    assert error["details"] == {"status_code": 503, "response": "overloaded"}


@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_errors_hide_the_token_and_url_credentials(
    monkeypatch: pytest.MonkeyPatch, flags: list[str]
) -> None:
    url = "http://beer:" + "hunter2pass@gw.example"
    _fail(monkeypatch, f"bad header {_TOKEN}")
    res = _run("status", "--url", url, "--token", _TOKEN, *flags)
    assert res.exit_code == 1
    assert _TOKEN not in res.output
    assert "hunter2pass" not in res.output

    _answer(monkeypatch, 401, {"error": f"invalid token {_TOKEN}"})
    res = _run("chat", "hi", "--token", _TOKEN, *flags)
    assert res.exit_code == 1
    assert _TOKEN not in res.output


def test_models_heading_hides_url_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    _answer(monkeypatch, 200, {"data": []})
    res = _run("models", "--url", "http://beer:" + "hunter2pass@gw.example")
    assert res.exit_code == 0
    assert "hunter2pass" not in res.output


class _Broken:
    """A stream that stops after one token."""

    def __enter__(self) -> _Broken:
        return self

    def __exit__(self, *_a: object) -> None: ...

    def __iter__(self) -> Iterator[bytes]:
        yield b'data: {"choices": [{"delta": {"content": "half"}}]}\n'
        raise OSError("connection reset")


def test_interrupted_stream_keeps_errors_off_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_kw: _Broken())
    res = _run("chat", "hi", "--stream")
    assert res.exit_code == 1
    assert res.stdout == "half"
    assert "GATEWAY_UNREACHABLE" in res.stderr
    assert "connection reset" in res.stderr


def test_refused_stream_reports_a_gateway_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any, **_kw: Any) -> Any:
        raise urllib.error.HTTPError("http://gw", 401, "Unauthorized", {}, BytesIO(b""))  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    res = _run("chat", "hi", "--stream")
    assert res.exit_code == 1
    assert res.stdout == ""
    assert "GATEWAY_ERROR" in res.stderr


def test_stream_without_done_marker_ends_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    body = BytesIO(b'data: {"choices": [{"delta": {"content": "done"}}]}\n')
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_kw: body)
    res = _run("chat", "hi", "--stream")
    assert res.exit_code == 0
    assert res.stdout == "done\n"
