"""Canonical tool-calling normalization for SakThai SFT datasets.

Qwen2.5's chat template renders a tool schema verbatim::

    <tools>
    {"type": "function", "function": {"name": ..., "parameters": {...}}}
    </tools>

and renders assistant tool calls as::

    <tool_call>
    {"name": "write_file", "arguments": {"path": "todo.md"}}
    </tool_call>

Two properties therefore matter for a dataset to teach the *runtime* format:

1. Every tool must be the wrapped ``{"type": "function", "function": {...}}``
   envelope. A flat ``{"name": ..., "description": ...}`` tool renders as a
   different string inside ``<tools>``, so the model sees two incompatible
   schema formats and cannot know which one the runtime will send.
2. Every ``tool_call.arguments`` must be a JSON **object**. The template
   applies ``| tojson`` to it, so a JSON *string* renders double-encoded
   (``"{\\"path\\": ...}"``) and teaches the model to emit escaped argument
   blobs instead of argument objects.

This module is stdlib-only and free of I/O so it can be unit tested directly.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable
from typing import Any

__all__ = [
    "canonical_tool",
    "coerce_message_content",
    "is_placeholder_tool",
    "normalize_row",
    "normalize_rows",
    "normalize_tool_call_arguments",
]

#: Placeholder tools emitted by ``scripts/dataset_prep/build_v12.py`` all carry a
#: numeric index in the tool name and a generated description:
#:
#: * ``synthesize_simple``    -> ``get_topic0``   / "returns the topic0"
#: * ``synthesize_parallel``  -> ``get_a_0``      / "a"   (and ``get_b_0`` / "b")
#: * ``synthesize_held_out``  -> ``get_x_0``      / "x"
#:
#: The plan describes the family generically as ``get_<stem>_<N>``. The published
#: dataset also carries the ``get_<stem><N>`` spelling (``get_topic12``), so
#: both are recognised. The stem is *not* an allow-list: ``get_stock_12`` is a
#: placeholder exactly like ``get_a_163`` is.
#:
#: Real tools such as ``get_weather`` also match a generic ``get_<word>`` shape,
#: so the name alone is not enough: the name must carry the builder's index
#: suffix *and* the description must look generated. Both the
#: ``synthesize_simple`` description (``"returns the topic0"``) and the short
#: one-character descriptions used by ``synthesize_parallel`` /
#: ``synthesize_held_out`` are recognised.
_PLACEHOLDER_NAME = re.compile(r"^get_[a-z][a-z0-9]*_?\d+$")
#: The ``synthesize_simple`` boilerplate description, e.g. "returns the topic12".
_PLACEHOLDER_DESC = re.compile(r"^returns the [a-z][a-z0-9]*_?\d+$")
#: ``synthesize_parallel`` / ``synthesize_held_out`` use one- or two-character
#: descriptions ("a", "b", "x").
_PLACEHOLDER_DESC_MAX = 2


def canonical_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """Return ``tool`` in the canonical wrapped function-schema form.

    Already-wrapped tools are returned unchanged apart from filling in a
    missing ``parameters`` object, so the function is idempotent.

    Unknown function-level keys (a ``strict`` flag, say) are preserved: the
    runtime forwards the whole function object to the provider, and dropping a
    key would change the schema the model is trained on. ``parameters`` is
    deep-copied so the result shares no mutable state with the input.
    """
    function = tool.get("function")
    source: dict[str, Any] = function if isinstance(function, dict) else tool

    parameters = source.get("parameters")
    if not isinstance(parameters, dict):
        parameters = {"type": "object"}

    # A flat tool may carry the envelope's own ``"type": "function"`` marker.
    # That key belongs to the envelope, not the function object, so copying it
    # into ``function`` would render a bogus ``function.type`` in ``<tools>``.
    extra = {
        key: copy.deepcopy(value)
        for key, value in source.items()
        if key not in {"name", "description", "parameters"}
        and not (source is tool and key == "type")
    }

    return {
        "type": "function",
        "function": {
            **extra,
            "name": source.get("name", ""),
            "description": source.get("description", ""),
            "parameters": copy.deepcopy(parameters),
        },
    }


def normalize_tool_call_arguments(call: dict[str, Any]) -> dict[str, Any]:
    """Return ``call`` with ``arguments`` as a JSON object.

    Accepts the wrapped ``{"function": {...}}`` envelope and the flat
    ``{"name": ..., "arguments": ...}`` shape. Arguments that arrive as a JSON
    string are parsed; unparseable strings become an empty object rather than
    being silently dropped, so the row still renders.
    """
    normalized = dict(call)
    holder = normalized.get("function")
    if not isinstance(holder, dict):
        holder = {k: v for k, v in normalized.items() if k not in {"id", "type"}}
        normalized = {"id": normalized.get("id"), "type": normalized.get("type", "function")}
        normalized["function"] = holder

    holder = dict(holder)
    arguments = holder.get("arguments")

    if isinstance(arguments, str):
        try:
            parsed = json.loads(arguments)
        except (json.JSONDecodeError, TypeError):
            parsed = {}
        arguments = parsed if isinstance(parsed, dict) else {}

    if not isinstance(arguments, dict):
        arguments = {}

    holder["arguments"] = arguments
    normalized["function"] = holder
    return normalized


def coerce_message_content(value: Any, role: str = "") -> Any:
    """Return ``value`` as the string (or ``None``) the chat template can render.

    Qwen2.5's template interpolates ``message.content`` directly::

        {{- '<|im_start|>' + message.role + '\n' + message.content + '<|im_end|>' }}

    and, for a tool response::

        {{- '\n<tool_response>\n' }}{{- message.content }}{{- '\n</tool_response>' }}

    A ``dict`` or ``list`` content therefore does **not** render as JSON. Jinja
    formats it with ``str()``, so ``{"year": 2010}`` becomes the Python repr
    ``{'year': 2010}`` and an array becomes ``['a', 'b']`` — single quotes, no
    valid JSON. A model trained on that learns to read a format no tool ever
    returns. Twenty published v12 rows carry this defect (8 dict, 12 list).

    Non-string content is JSON-encoded, which is what a tool actually returns.
    ``None`` is kept for assistant turns because the template guards their
    content with ``{%- if message.content %}``; for every other role it becomes
    ``""`` because ``None + str`` raises inside the template.
    """
    if isinstance(value, str):
        return value
    if value is None:
        return None if role == "assistant" else ""
    return json.dumps(value, ensure_ascii=False)


def normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``row`` with canonical tools and tool-call arguments."""
    out = {k: v for k, v in row.items() if k != "messages"}

    tools = row.get("tools")
    if isinstance(tools, list):
        out["tools"] = [canonical_tool(t) for t in tools if isinstance(t, dict)]
    else:
        out["tools"] = []

    messages = []
    for message in row.get("messages") or []:
        if not isinstance(message, dict):
            continue
        new_message = dict(message)
        role = str(message.get("role") or "")
        if "content" in new_message:
            new_message["content"] = coerce_message_content(new_message["content"], role)
        calls = message.get("tool_calls")
        if isinstance(calls, list) and calls:
            new_message["tool_calls"] = [
                normalize_tool_call_arguments(c) for c in calls if isinstance(c, dict)
            ]
        messages.append(new_message)
    out["messages"] = messages

    return out


def normalize_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize every row without mutating the inputs."""
    return [normalize_row(row) for row in rows]


def is_placeholder_tool(tool: dict[str, Any]) -> bool:
    """True when ``tool`` is a generated filler rather than a real schema.

    ``build_v12.py`` pads the dataset with ``get_topic0`` / ``get_a_0`` /
    ``get_x_0`` tools whose descriptions are generated boilerplate. Those rows
    teach the model to invent tool names, so the v13 builder drops them.

    The rule is generic: any ``get_<stem>_<N>`` (or ``get_<stem><N>``) name
    whose description looks generated is a placeholder. Real tools
    (``get_weather``, ``get_current_time``, ``get_stock_price``, ``get_news``,
    ``get_weather_today``) carry no index in their name, so they are never
    flagged no matter how short their description is.
    """
    function = tool.get("function")
    source = function if isinstance(function, dict) else tool
    name = str(source.get("name", ""))
    description = str(source.get("description", "")).strip()

    if not _PLACEHOLDER_NAME.match(name):
        return False

    if _PLACEHOLDER_DESC.match(description):
        # ``synthesize_simple`` names the tool after the topic, so a matching
        # topic index in the description confirms the pair is generated.
        return True

    # ``synthesize_parallel`` / ``synthesize_held_out`` use one- or
    # two-character descriptions ("a", "b", "x").
    return len(description) <= _PLACEHOLDER_DESC_MAX
