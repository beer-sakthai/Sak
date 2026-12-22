"""OpenAI-compatible / Ollama provider backend."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ..tools import Tool
from ..usage import extract_usage
from .base import AgentError, Block, Response, block_field, logger, with_retry


def _convert_assistant_message(content: list[dict[str, Any]]) -> dict[str, Any]:
    """Convert an assistant message with block content to OpenAI format."""
    text_content = ""
    tool_calls = []
    # Unknown block types are deliberately skipped (forward-compatible no-op).
    for block in content:
        block_type = block_field(block, "type")
        if block_type == "text":
            text_content += block_field(block, "text")
        elif block_type == "tool_use":
            tool_calls.append(
                {
                    "id": block_field(block, "id"),
                    "type": "function",
                    "function": {
                        "name": block_field(block, "name"),
                        "arguments": json.dumps(block_field(block, "input", {})),
                    },
                }
            )
    item: dict[str, Any] = {"role": "assistant", "content": text_content or None}
    if tool_calls:
        item["tool_calls"] = tool_calls
    elif item["content"] is None:
        # OpenAI rejects an assistant message with null content and no
        # tool_calls (400). When a message carried only unknown blocks, fall
        # back to an empty string so the payload stays schema-compliant.
        item["content"] = ""
    return item


def _convert_non_assistant_message(
    role: str, content: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Convert a non-assistant message with block content to OpenAI format."""
    msgs = []
    for block in content:
        block_type = block_field(block, "type")
        if block_type == "tool_result":
            msgs.append(
                {
                    "role": "tool",
                    "tool_call_id": block_field(block, "tool_use_id"),
                    "content": block_field(block, "content"),
                }
            )
        else:
            text = block_field(block, "text")
            if text:
                msgs.append({"role": "user", "content": text})
    return msgs


def to_openai_messages(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adapt the provider-agnostic message list to the OpenAI chat schema."""
    openai_msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]

    for msg in messages:
        role = msg["role"]
        content = msg["content"]

        # Content that is neither a str nor a list is dropped (no message
        # emitted) — a deliberate, forward-compatible no-op.
        if isinstance(content, str):
            openai_msgs.append({"role": role, "content": content})
        elif isinstance(content, list):
            if role == "assistant":
                openai_msgs.append(_convert_assistant_message(content))
            else:
                openai_msgs.extend(_convert_non_assistant_message(role, content))
    return openai_msgs


def _process_stream_chunk(
    chunk: dict[str, Any],
    content_parts: list[str],
    tool_calls: dict[int, dict[str, Any]],
    on_token: Callable[[str], None],
) -> tuple[str | None, dict[str, Any] | None]:
    """Process a single chunk from the OpenAI stream."""
    finish_reason = None
    usage = chunk.get("usage")

    for choice in chunk.get("choices") or []:
        delta = choice.get("delta") or {}
        text = delta.get("content")
        if text:
            content_parts.append(text)
            on_token(text)

        for tc in delta.get("tool_calls") or []:
            index = tc.get("index", 0)
            slot = tool_calls.setdefault(
                index, {"id": "", "function": {"name": "", "arguments": ""}}
            )
            if tc.get("id"):
                slot["id"] = tc["id"]

            fn = tc.get("function") or {}
            if fn.get("name"):
                slot["function"]["name"] = fn["name"]
            if fn.get("arguments"):
                slot["function"]["arguments"] += fn["arguments"]

        if choice.get("finish_reason"):
            finish_reason = choice["finish_reason"]

    return finish_reason, usage


def _stream_chat(
    client: Any, payload: dict[str, Any], on_token: Callable[[str], None]
) -> dict[str, Any]:
    """Consume an OpenAI-compatible SSE stream into a non-streaming response dict."""
    stream_payload = {**payload, "stream": True, "stream_options": {"include_usage": True}}
    content_parts: list[str] = []
    tool_calls: dict[int, dict[str, Any]] = {}
    finish_reason: str | None = None
    usage: dict[str, Any] = {}

    with client.stream("POST", "/chat/completions", json=stream_payload) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            data_str = line[len("data:") :].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except Exception:  # nosec B112
                continue

            if not isinstance(chunk, dict):
                continue

            f_reason, chunk_usage = _process_stream_chunk(
                chunk, content_parts, tool_calls, on_token
            )
            if f_reason:
                finish_reason = f_reason
            if chunk_usage:
                usage = chunk_usage

    message: dict[str, Any] = {"content": "".join(content_parts) or None}
    if tool_calls:
        message["tool_calls"] = [tool_calls[i] for i in sorted(tool_calls)]
    return {"choices": [{"message": message, "finish_reason": finish_reason}], "usage": usage}


def _format_openai_tools(tools: tuple[Tool, ...]) -> list[dict[str, Any]]:
    """Convert internal Tool objects to OpenAI function schema."""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
            },
        }
        for t in tools
    ]


def _get_request_executor(
    client: Any,
    payload: dict[str, Any],
    on_token: Callable[[str], None] | None = None,
) -> Callable[[], dict[str, Any]]:
    """Determine and return the appropriate request execution function."""
    if on_token is not None and hasattr(client, "stream"):
        # Narrow the type of on_token for the lambda.
        callback = on_token
        return lambda: _stream_chat(client, payload, callback)

    if hasattr(client, "post"):

        def _do_post() -> dict[str, Any]:
            resp = client.post("/chat/completions", json=payload)
            resp.raise_for_status()
            return resp.json()  # type: ignore[no-any-return]

        return _do_post

    if hasattr(client, "chat") and hasattr(client.chat, "completions"):

        def _do_openai() -> dict[str, Any]:
            raw = client.chat.completions.create(**payload)
            return raw.model_dump()  # type: ignore[no-any-return]

        return _do_openai

    raise AgentError(f"Unsupported client type: {type(client)}")


def _parse_tool_arguments(fn_name: str, raw_args: Any) -> dict[str, Any]:
    """Parse and validate tool-call arguments as a JSON object (dict)."""
    if raw_args is None or raw_args == "":
        return {}
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
        except json.JSONDecodeError as exc:
            raise AgentError(f"Malformed JSON arguments for tool {fn_name!r}: {exc}") from exc
    else:
        parsed = raw_args
    if not isinstance(parsed, dict):
        raise AgentError(
            f"Tool {fn_name!r} arguments must be a JSON object, got {type(parsed).__name__}."
        )
    return dict(parsed)


def _parse_tool_call(tc: dict[str, Any], iteration: int, idx: int) -> Block:
    """Parse a single OpenAI tool call into a Block."""
    fn = tc.get("function") or {}
    fn_name = fn.get("name")
    if not isinstance(fn_name, str):
        fn_name = ""

    fn_args = _parse_tool_arguments(fn_name, fn.get("arguments"))
    tool_id = tc.get("id") or f"call_{fn_name}_{iteration}_{idx}"
    return Block("tool_use", id=tool_id, name=fn_name, input=fn_args)


def _parse_openai_response(data: dict[str, Any], iteration: int) -> Response:
    """Convert raw OpenAI response dictionary to a Response object."""
    choices = data.get("choices") or []
    if not choices:
        raise AgentError("OpenAI returned no choices.")

    choice = choices[0]
    message_data = choice.get("message") or {}
    content_text = message_data.get("content") or ""
    tool_calls_data = message_data.get("tool_calls") or []
    finish_reason = choice.get("finish_reason")

    blocks: list[Any] = []
    if content_text:
        blocks.append(Block("text", text=content_text))

    for idx, tc in enumerate(tool_calls_data):
        blocks.append(_parse_tool_call(tc, iteration, idx))

    if tool_calls_data:
        stop_reason = "tool_use"
    elif finish_reason == "length":
        stop_reason = "max_tokens"
    else:
        stop_reason = "end_turn"

    return Response(stop_reason=stop_reason, content=blocks, usage=extract_usage(data))


def _is_codex_responses_client(client: Any) -> bool:
    """True when ``client`` targets the ChatGPT Codex ``/backend-api/codex`` backend."""
    return "/backend-api/codex" in str(getattr(client, "base_url", ""))


def _format_responses_tools(tools: tuple[Tool, ...]) -> list[dict[str, Any]]:
    """Convert internal Tool objects to OpenAI Responses API function tool schema."""
    return [
        {
            "type": "function",
            "name": t.name,
            "description": t.description,
            "parameters": t.input_schema,
        }
        for t in tools
    ]


def _to_responses_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert internal chat messages into OpenAI Responses API ``input`` items."""
    items: list[dict[str, Any]] = []
    for msg in messages:
        role = msg["role"]
        content = msg["content"]
        if isinstance(content, str):
            items.append({"role": role, "content": content})
            continue
        if not isinstance(content, list):
            continue
        if role == "assistant":
            texts = [
                str(block_field(b, "text"))
                for b in content
                if block_field(b, "type") == "text" and block_field(b, "text")
            ]
            if texts:
                items.append({"role": "assistant", "content": "".join(texts)})
            for b in content:
                if block_field(b, "type") == "tool_use":
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": block_field(b, "id"),
                            "name": block_field(b, "name"),
                            "arguments": json.dumps(block_field(b, "input", {})),
                        }
                    )
        else:
            for b in content:
                if block_field(b, "type") == "tool_result":
                    raw_out = block_field(b, "content", "")
                    out_str = raw_out if isinstance(raw_out, str) else json.dumps(raw_out)
                    items.append(
                        {
                            "type": "function_call_output",
                            "call_id": block_field(b, "tool_use_id"),
                            "output": out_str,
                        }
                    )
                else:
                    text = block_field(b, "text")
                    if text:
                        items.append({"role": "user", "content": text})
    return items


def _parse_responses_payload(data: dict[str, Any], iteration: int) -> Response:
    """Normalize a ChatGPT Codex ``/responses`` payload into :class:`Response`."""
    output = data.get("output") or []
    blocks: list[Any] = []
    has_tool_call = False
    for idx, item in enumerate(output):
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "message":
            for part in item.get("content") or []:
                if (
                    isinstance(part, dict)
                    and part.get("type") in ("output_text", "text")
                    and part.get("text")
                ):
                    blocks.append(Block("text", text=str(part["text"])))
        elif itype == "function_call":
            has_tool_call = True
            fn_name = str(item.get("name") or "")
            fn_args = _parse_tool_arguments(fn_name, item.get("arguments"))
            call_id = str(
                item.get("call_id") or item.get("id") or f"call_{fn_name}_{iteration}_{idx}"
            )
            blocks.append(Block("tool_use", id=call_id, name=fn_name, input=fn_args))

    if not blocks and isinstance(data.get("output_text"), str) and data["output_text"]:
        blocks.append(Block("text", text=data["output_text"]))
    if not blocks and not output:
        raise AgentError("Codex Responses API returned no output.")

    incomplete = data.get("incomplete_details")
    if has_tool_call:
        stop_reason = "tool_use"
    elif isinstance(incomplete, dict) and incomplete.get("reason") == "max_output_tokens":
        stop_reason = "max_tokens"
    else:
        stop_reason = "end_turn"
    return Response(stop_reason=stop_reason, content=blocks, usage=extract_usage(data))


def _stream_responses(
    client: Any,
    payload: dict[str, Any],
    on_token: Callable[[str], None] | None,
) -> dict[str, Any]:
    """Consume a Codex ``/responses`` SSE stream into a single response dict."""
    text_parts: list[str] = []
    done_items: list[dict[str, Any]] = []
    completed: dict[str, Any] | None = None

    with client.stream("POST", "/responses", json=payload) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            data_str = line[len("data:") :].strip()
            if data_str == "[DONE]":
                break
            try:
                event = json.loads(data_str)
            except Exception:  # nosec B112
                continue
            if not isinstance(event, dict):
                continue
            etype = event.get("type")
            if etype == "response.output_text.delta":
                delta = event.get("delta")
                if isinstance(delta, str) and delta:
                    text_parts.append(delta)
                    if on_token is not None:
                        on_token(delta)
            elif etype == "response.output_item.done":
                item = event.get("item")
                if isinstance(item, dict):
                    done_items.append(item)
            elif etype in ("response.failed", "error"):
                resp_raw = event.get("response")
                resp_err: dict[str, Any] = resp_raw if isinstance(resp_raw, dict) else {}
                err_obj = event.get("error") or resp_err.get("error")
                if isinstance(err_obj, dict):
                    msg = str(err_obj.get("message") or err_obj.get("code") or err_obj)
                else:
                    msg = str(err_obj or event.get("message") or "unknown Codex stream error")
                raise AgentError(f"Codex Responses API stream failed: {msg}")
            elif etype in ("response.completed", "response.done", "response.incomplete"):
                resp_obj = event.get("response")
                if isinstance(resp_obj, dict):
                    completed = resp_obj

    if completed is not None:
        if not completed.get("output"):
            if done_items:
                completed = {**completed, "output": done_items}
            elif text_parts:
                completed = {
                    **completed,
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": "".join(text_parts)}],
                        }
                    ],
                }
        return completed

    fallback_output = done_items or (
        [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": "".join(text_parts)}],
            }
        ]
        if text_parts
        else []
    )
    return {"output": fallback_output, "usage": {}}


def _call_codex_responses(
    client: Any,
    model: str,
    system: str,
    tools: tuple[Tool, ...],
    messages: list[dict[str, Any]],
    iteration: int,
    on_token: Callable[[str], None] | None = None,
) -> Response:
    """Invoke the ChatGPT Codex ``/responses`` endpoint."""
    use_stream = hasattr(client, "stream")
    payload: dict[str, Any] = {
        "model": model,
        "instructions": system,
        "input": _to_responses_input(messages),
        "store": False,
        "stream": use_stream,
    }
    if tools:
        payload["tools"] = _format_responses_tools(tools)

    _do_request: Callable[[], dict[str, Any]]
    if use_stream:

        def _do_stream() -> dict[str, Any]:
            return _stream_responses(client, payload, on_token)

        _do_request = _do_stream
    elif hasattr(client, "post"):

        def _do_post() -> dict[str, Any]:
            resp = client.post("/responses", json=payload)
            resp.raise_for_status()
            return resp.json()  # type: ignore[no-any-return]

        _do_request = _do_post
    else:
        raise AgentError(f"Unsupported client type: {type(client)}")

    try:
        data = with_retry(_do_request)
    except AgentError:
        raise
    except Exception as exc:
        logger.error("Codex Responses API call failed: %s", exc)
        raise AgentError(f"Codex Responses API call failed: {exc}") from exc

    return _parse_responses_payload(data, iteration)


def call_openai_compat(
    client: Any,
    model: str,
    system: str,
    tools: tuple[Tool, ...],
    messages: list[dict[str, Any]],
    iteration: int,
    on_token: Callable[[str], None] | None = None,
) -> Response:
    """Make one OpenAI-compatible chat completion, normalised to :class:`Response`.

    When ``on_token`` is set and the client supports streaming (``client.stream``),
    the reply is consumed as Server-Sent Events and text deltas are forwarded to
    the callback; otherwise a single non-streaming request is made.
    """
    if _is_codex_responses_client(client):
        return _call_codex_responses(client, model, system, tools, messages, iteration, on_token)

    openai_tools = _format_openai_tools(tools)

    payload: dict[str, Any] = {
        "model": model,
        "messages": to_openai_messages(system, messages),
        "stream": False,
    }
    if openai_tools:
        payload["tools"] = openai_tools

    _do_request = _get_request_executor(client, payload, on_token)

    try:
        data = with_retry(_do_request)
    except Exception as exc:
        logger.error("OpenAI-compatible API call failed: %s", exc)
        raise AgentError(f"OpenAI-compatible API call failed: {exc}") from exc

    return _parse_openai_response(data, iteration)
