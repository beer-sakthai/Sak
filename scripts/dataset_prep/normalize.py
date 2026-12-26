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
    "CONTROL_TOKENS",
    "SECRET_PII_PATTERNS",
    "canonical_tool",
    "coerce_message_content",
    "detect_secrets_and_pii",
    "find_control_tokens",
    "is_placeholder_tool",
    "normalize_row",
    "normalize_rows",
    "normalize_tool_call_arguments",
    "sanitize_row_control_tokens",
    "scan_row_secrets_and_pii",
    "strip_control_tokens",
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


# --- SEC-37: control-token sanitization & secret/PII detection -------------

#: Qwen/ChatML special tokens that must not appear inside untrusted dataset
#: text, because they can spoof turn boundaries or tool-call/response framing.
CONTROL_TOKENS: tuple[str, ...] = (
    "<|im_start|>",
    "<|im_end|>",
    "<|endoftext|>",
    "<tool_call>",
    "</tool_call>",
    "<tool_response>",
    "</tool_response>",
)

_CONTROL_TOKEN_RE = re.compile("|".join(re.escape(tok) for tok in CONTROL_TOKENS))

#: Common secret and PII signatures rejected from training datasets (SEC-37).
SECRET_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{10,}\b")),
    ("openai_api_key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{16,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}\b")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
)


def find_control_tokens(text: str) -> list[str]:
    """Return every Qwen/ChatML special control token found in ``text``."""
    return _CONTROL_TOKEN_RE.findall(text)


def _strip_control_tokens_counted(value: Any) -> tuple[Any, int]:
    if isinstance(value, str):
        return _CONTROL_TOKEN_RE.subn("", value)
    if isinstance(value, list):
        total = 0
        out_list = []
        for item in value:
            cleaned, count = _strip_control_tokens_counted(item)
            total += count
            out_list.append(cleaned)
        return out_list, total
    if isinstance(value, dict):
        total = 0
        out_dict = {}
        for key, item in value.items():
            cleaned_key, key_count = _strip_control_tokens_counted(key)
            cleaned_item, item_count = _strip_control_tokens_counted(item)
            total += key_count + item_count
            out_dict[cleaned_key] = cleaned_item
        return out_dict, total
    return value, 0


def strip_control_tokens(value: Any) -> Any:
    """Recursively strip all Qwen/ChatML special tokens from strings, lists, and dicts."""
    cleaned, _count = _strip_control_tokens_counted(value)
    return cleaned


def sanitize_row_control_tokens(row: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Return ``(sanitized_row, stripped_count)`` without mutating ``row``."""
    cleaned, count = _strip_control_tokens_counted(row)
    return cleaned, count


def detect_secrets_and_pii(text: str) -> list[str]:
    """Return the matched secret/PII rule names found in ``text`` (never raw values)."""
    return [kind for kind, pattern in SECRET_PII_PATTERNS if pattern.search(text)]


def _scan_value_secrets_and_pii(
    value: Any,
    path: str,
    findings: list[dict[str, str]],
) -> None:
    if isinstance(value, str):
        for kind in detect_secrets_and_pii(value):
            findings.append({"field": path, "kind": kind})
        return
    if isinstance(value, list):
        for idx, item in enumerate(value):
            _scan_value_secrets_and_pii(item, f"{path}[{idx}]", findings)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            key_str = str(key)
            child_path = f"{path}.{key_str}" if path else key_str
            if isinstance(key, str):
                for kind in detect_secrets_and_pii(key):
                    findings.append({"field": f"{child_path}.<key>", "kind": kind})
            _scan_value_secrets_and_pii(item, child_path, findings)


def scan_row_secrets_and_pii(row: dict[str, Any]) -> list[dict[str, str]]:
    """Recursively scan ``row`` for secrets/PII, returning ``[{"field", "kind"}]``."""
    findings: list[dict[str, str]] = []
    _scan_value_secrets_and_pii(row, "", findings)
    return findings
