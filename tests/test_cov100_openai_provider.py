"""Branch-closing tests for ``agent/providers/openai_provider.py``.

Each case targets a branch the rest of the suite never takes: SSE streams that
end without ``[DONE]``, Codex Responses events of unexpected shape, empty or
malformed content blocks, and function-call arguments given as objects.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest

from sakthai.agent.providers.base import AgentError
from sakthai.agent.providers.openai_provider import (
    _parse_responses_payload,
    _stream_chat,
    _stream_responses,
    _to_responses_input,
    to_openai_messages,
)


class _FakeStreamResponse:
    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    def raise_for_status(self) -> None:
        return None

    def iter_lines(self) -> list[str]:
        return self._lines

    def __enter__(self) -> _FakeStreamResponse:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _client(lines: list[str]) -> Any:
    client = MagicMock(spec=["stream"])
    client.stream.return_value = _FakeStreamResponse(lines)
    return client


def _sse(event: Any) -> str:
    return "data: " + json.dumps(event)


# --- _stream_chat -----------------------------------------------------------


def test_stream_chat_without_done_marker_returns_collected_message() -> None:
    """A stream that ends without ``[DONE]`` falls through to the response build."""
    lines = [_sse({"choices": [{"delta": {"content": "partial"}}]})]

    out = _stream_chat(_client(lines), {}, lambda _t: None)

    assert out["choices"][0]["message"]["content"] == "partial"


# --- to_openai_messages -----------------------------------------------------


def test_assistant_tool_use_without_text_emits_no_text_item() -> None:
    msgs = [
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": "learn", "input": {}}],
        }
    ]

    out = to_openai_messages("sys", msgs)

    assert out[1]["content"] is None
    assert out[1]["tool_calls"][0]["id"] == "t1"


def test_assistant_with_only_empty_text_gets_empty_string_content() -> None:
    msgs = [{"role": "assistant", "content": [{"type": "text", "text": ""}]}]

    out = to_openai_messages("sys", msgs)

    assert out[1] == {"role": "assistant", "content": ""}


def test_user_block_with_empty_text_is_skipped() -> None:
    msgs = [{"role": "user", "content": [{"type": "text", "text": ""}]}]

    out = to_openai_messages("sys", msgs)

    assert out == [{"role": "system", "content": "sys"}]


def test_non_string_non_list_content_is_dropped() -> None:
    msgs = [{"role": "user", "content": 42}]

    out = to_openai_messages("sys", msgs)

    assert out == [{"role": "system", "content": "sys"}]


# --- _parse_responses_payload ----------------------------------------------


def test_responses_function_call_with_object_arguments_is_used_directly() -> None:
    data = {
        "output": [
            {
                "type": "function_call",
                "name": "learn",
                "arguments": {"text": "x"},
                "call_id": "c1",
            }
        ]
    }

    resp = _parse_responses_payload(data, 0)

    assert resp.stop_reason == "tool_use"
    assert resp.content[0].input == {"text": "x"}


def test_responses_message_part_that_is_not_a_text_dict_is_ignored() -> None:
    data = {
        "output": [
            {
                "type": "message",
                "content": [
                    "not-a-dict",
                    {"type": "refusal", "text": "no"},
                    {"type": "output_text", "text": "hi"},
                ],
            }
        ]
    }

    resp = _parse_responses_payload(data, 0)

    assert [b.text for b in resp.content] == ["hi"]


def test_responses_unknown_item_type_is_ignored() -> None:
    data = {"output": [{"type": "reasoning", "summary": []}]}

    resp = _parse_responses_payload(data, 0)

    assert resp.content == []
    assert resp.stop_reason == "end_turn"


def test_responses_non_dict_output_item_is_skipped() -> None:
    data = {
        "output": [
            "junk",
            {"type": "message", "content": [{"type": "output_text", "text": "ok"}]},
        ]
    }

    resp = _parse_responses_payload(data, 0)

    assert [b.text for b in resp.content] == ["ok"]


# --- _stream_responses ------------------------------------------------------


def test_stream_responses_without_done_marker_uses_collected_text() -> None:
    lines = [
        _sse({"type": "response.output_text.delta", "delta": "Hi"}),
        _sse({"type": "response.created"}),
    ]

    out = _stream_responses(_client(lines), {}, None)

    assert out["output"][0]["content"][0]["text"] == "Hi"


@pytest.mark.parametrize(
    "event",
    [
        {"type": "response.output_text.delta", "delta": ""},
        {"type": "response.output_text.delta", "delta": 7},
        {"type": "response.output_item.done", "item": "not-a-dict"},
        {"type": "response.completed", "response": "not-a-dict"},
    ],
)
def test_stream_responses_ignores_malformed_events(event: dict[str, Any]) -> None:
    lines = [_sse(event), _sse({"type": "response.completed", "response": {"output": []}})]

    out = _stream_responses(_client(lines), {}, None)

    assert out == {"output": []}


def test_stream_responses_completed_with_output_is_returned_unchanged() -> None:
    output = [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}]
    lines = [
        _sse({"type": "response.output_text.delta", "delta": "ignored"}),
        _sse({"type": "response.completed", "response": {"output": output}}),
    ]

    out = _stream_responses(_client(lines), {}, None)

    assert out["output"] == output


def test_stream_responses_completed_without_any_text_keeps_empty_output() -> None:
    lines = [_sse({"type": "response.completed", "response": {"id": "r1"}})]

    out = _stream_responses(_client(lines), {}, None)

    assert out == {"id": "r1"}


def test_stream_responses_error_with_nested_dict_error_uses_message() -> None:
    lines = [_sse({"type": "response.failed", "response": {"error": {"code": "rate_limited"}}})]

    with pytest.raises(AgentError, match="rate_limited"):
        _stream_responses(_client(lines), {}, None)


def test_stream_responses_error_with_scalar_error_uses_it_as_message() -> None:
    lines = [_sse({"type": "error", "error": "bad-thing"})]

    with pytest.raises(AgentError, match="bad-thing"):
        _stream_responses(_client(lines), {}, None)


def test_stream_responses_error_with_top_level_message_is_reported() -> None:
    lines = [_sse({"type": "error", "message": "boom"})]

    with pytest.raises(AgentError, match="boom"):
        _stream_responses(_client(lines), {}, None)


def test_stream_responses_error_without_detail_uses_generic_text() -> None:
    lines = [_sse({"type": "error"})]

    with pytest.raises(AgentError, match="unknown Codex stream error"):
        _stream_responses(_client(lines), {}, None)


def test_stream_responses_sends_tokens_to_callback() -> None:
    seen: list[str] = []
    lines = [
        _sse({"type": "response.output_text.delta", "delta": "a"}),
        _sse({"type": "response.output_text.delta", "delta": "b"}),
        "data: [DONE]",
    ]

    _stream_responses(_client(lines), {}, seen.append)

    assert seen == ["a", "b"]


# --- _to_responses_input (Codex Responses input) ----------------------------


def test_responses_input_assistant_tool_use_without_text_emits_only_call() -> None:
    msgs = [
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": "learn", "input": {"a": 1}}],
        }
    ]

    items = _to_responses_input(msgs)

    assert items == [
        {"type": "function_call", "call_id": "t1", "name": "learn", "arguments": '{"a": 1}'}
    ]


def test_responses_input_user_empty_text_block_is_skipped() -> None:
    msgs = [{"role": "user", "content": [{"type": "text", "text": ""}]}]

    assert _to_responses_input(msgs) == []
