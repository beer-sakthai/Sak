"""Build the ``sakthai-combined-v13`` dataset with a hard quality gate.

``sakthai-combined-v12`` shipped four defects that teach the model the wrong
tool-calling wire format (measured 2026-12-09 against
``a3c6d93704489d13c25a9d8b0acfc2086c889d3c``):

* **D1** two tool-schema shapes — 1,210 rows used a flat
  ``{"name": ..., "description": ...}`` tool while 5,973 used the wrapped
  ``{"type": "function", "function": {...}}`` envelope that Qwen's chat template
  and the runtime actually send;
* **D2** ``tool_call.arguments`` stored as a JSON *string* in 6,361 of 6,743
  calls, so ``| tojson`` rendered them double-encoded;
* **D3** 1,200 generated placeholder rows whose assistant target was prose
  (``"<tool_call> parallel calls to ... </tool_call>"``) rather than a real
  call — teaching the model to narrate a call instead of emitting one;
* **D5** calls to tools absent from their own row's ``tools`` list.

This builder normalizes every row (:mod:`scripts.dataset_prep.normalize`),
drops the generated placeholder *tools*, repairs undeclared tool calls, and
then refuses to emit a dataset that still violates the gate: when the gate
fails the report is written but the dataset is **not**.

The builder also balances the training signal. The published v12 dataset has
no ``_category`` column (``build_v12.py`` strips it), so the categories are
inferred from each row's content — see :func:`infer_category`.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

# Scripts need sys.path: this file must run as a standalone script as well as
# an importable module (AGENTS.md gotcha).
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.dataset_prep.normalize import (  # noqa: E402
    canonical_tool,
    is_placeholder_tool,
    normalize_rows,
)

__all__ = [
    "DEFAULT_MIN_COUNTS",
    "build_v13",
    "infer_category",
    "quality_report",
    "replace_placeholder_rows",
    "synth_held_out_row",
    "synth_held_out_rows",
    "synth_parallel_calls",
    "synth_parallel_rows",
    "synth_single_call",
    "synth_single_rows",
    "tool_schema",
]

#: Minimum number of rows per synthetic category the builder will backfill.
DEFAULT_MIN_COUNTS: dict[str, int] = {"single": 400, "parallel": 200, "held_out": 150}

#: Marker for the v12 prose target the builder must never emit again.
_PROSE_CALL_MARKER = "parallel calls to"

#: The category names the builder balances.
CATEGORY_SINGLE = "single"
CATEGORY_PARALLEL = "parallel"
CATEGORY_HELD_OUT = "held_out"
CATEGORY_SOURCE = "source"

#: Explicit ``_category`` values the builder honours, mapped to its own names.
_CATEGORY_ALIASES = {
    "simple": CATEGORY_SINGLE,
    "single": CATEGORY_SINGLE,
    "parallel": CATEGORY_PARALLEL,
    "held_out": CATEGORY_HELD_OUT,
    "heldout": CATEGORY_HELD_OUT,
}

#: Canonical parameter schemas for every tool the builder synthesizes.
#:
#: They mirror the schemas the v13 benchmark scores against
#: (``evaluation_tasks/sakthai_eval/benchmarks_v13.py``): ``get_current_time``
#: takes ``timezone``, ``get_stock_price`` takes ``symbol``,
#: ``translate_text`` takes ``text`` *and* ``target_lang``. Teaching a
#: different schema would score ``arguments_exact = 0`` on every case of that
#: tool.
_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "get_weather": {
        "description": "Get current weather for a location",
        "properties": {"location": {"type": "string", "description": "City name"}},
        "required": ["location"],
    },
    "get_current_time": {
        "description": "Get current time for a timezone",
        "properties": {"timezone": {"type": "string", "description": "IANA timezone"}},
        "required": ["timezone"],
    },
    "search_web": {
        "description": "Search the internet",
        "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
        "required": ["query"],
    },
    "calculate": {
        "description": "Evaluate an arithmetic expression",
        "properties": {"expression": {"type": "string"}},
        "required": ["expression"],
    },
    "hf_search_models": {
        "description": "Search Hugging Face models",
        "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
        "required": ["query"],
    },
    "hf_list_datasets": {
        "description": "List Hugging Face datasets",
        "properties": {"author": {"type": "string"}, "limit": {"type": "integer"}},
        "required": [],
    },
    "get_stock_price": {
        "description": "Get the latest price for a ticker symbol",
        "properties": {"symbol": {"type": "string"}},
        "required": ["symbol"],
    },
    "get_news": {
        "description": "Get top news headlines",
        "properties": {"topic": {"type": "string"}, "limit": {"type": "integer"}},
        "required": [],
    },
    "translate_text": {
        "description": "Translate text into another language",
        "properties": {"text": {"type": "string"}, "target_lang": {"type": "string"}},
        "required": ["text", "target_lang"],
    },
    "read_file": {
        "description": "Read the contents of a file",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    },
}

#: Topic names accepted by :func:`synth_single_call` that do not map onto
#: ``get_<topic>``.
_TOPIC_TOOLS = {
    "weather": "get_weather",
    "current_time": "get_current_time",
    "time": "get_current_time",
    "stock_price": "get_stock_price",
    "news": "get_news",
    "search": "search_web",
    "search_web": "search_web",
    "calculate": "calculate",
    "translate": "translate_text",
    "translate_text": "translate_text",
    "read_file": "read_file",
    "hf_search_models": "hf_search_models",
    "hf_list_datasets": "hf_list_datasets",
}

# --- Curated training material -------------------------------------------
# Real values, not synthetic indexes: a row whose argument is ``location0``
# teaches the model the same failure the v12 placeholder rows taught (an
# invented value), only relocated from the tool name to the argument.

#: Cities used as ``get_weather`` arguments.
_LOCATIONS: tuple[str, ...] = (
    "Bangkok",
    "Chiang Mai",
    "Phuket",
    "Tokyo",
    "Osaka",
    "Seoul",
    "London",
    "Paris",
    "Berlin",
    "Madrid",
    "Rome",
    "Amsterdam",
    "Singapore",
    "Sydney",
    "Melbourne",
    "Auckland",
    "Cape Town",
    "Vancouver",
    "Lisbon",
    "Helsinki",
)

#: IANA timezones used as ``get_current_time`` arguments.
_TIMEZONES: tuple[str, ...] = (
    "Asia/Bangkok",
    "Asia/Tokyo",
    "Asia/Kolkata",
    "Asia/Singapore",
    "Asia/Dubai",
    "Europe/Dublin",
    "Europe/London",
    "Europe/Paris",
    "Europe/Berlin",
    "Europe/Madrid",
    "America/New_York",
    "America/Chicago",
    "America/Los_Angeles",
    "America/Sao_Paulo",
    "Australia/Sydney",
)

#: Search queries used as ``search_web`` arguments.
_QUERIES: tuple[str, ...] = (
    "Qwen3 architecture notes",
    "sakthai model card",
    "best Rust web frameworks",
    "Bangkok MRT route map",
    "Thai food in Chiang Mai",
    "how to fine-tune a LoRA adapter",
    "evaluation harness for tool calling",
    "SakThai agent release notes",
    "retrieval augmented generation survey",
    "prompt caching techniques",
)

#: Hugging Face model ids used as ``hf_search_models`` arguments.
_HF_MODEL_QUERIES: tuple[str, ...] = (
    "sakthai-coder",
    "qwen3-0.6b",
    "llama-3.2-1b",
    "gemma-3-mini",
    "sakthai-vision",
    "bge-m3",
    "whisper-large-v3",
    "sakthai-toolcalling",
)

#: Hugging Face authors used as ``hf_list_datasets`` arguments.
_HF_AUTHORS: tuple[str, ...] = (
    "Nanthasit",
    "google",
    "meta-llama",
    "Qwen",
    "mistralai",
    "openai",
    "sakthai",
    "HuggingFaceH4",
)

#: News topics used as ``get_news`` arguments.
_NEWS_TOPICS: tuple[str, ...] = (
    "tech",
    "business",
    "health",
    "sports",
    "science",
    "general",
    "world",
    "climate",
)

#: Expressions used as ``calculate`` arguments.
_EXPRESSIONS: tuple[str, ...] = (
    "15 * 8",
    "1024 / 32",
    "47 * 13",
    "2 + 2",
    "3 * 3",
    "144 / 12",
    "7 * 8",
    "250 + 175",
    "96 * 4",
    "512 - 87",
    "18 + 24",
    "360 / 6",
)

#: Tickers used as ``get_stock_price`` arguments.
_SYMBOLS: tuple[str, ...] = (
    "AAPL",
    "MSFT",
    "TSLA",
    "GOOGL",
    "NVDA",
    "AMZN",
    "META",
    "NFLX",
    "INTC",
    "AMD",
    "ORCL",
    "CRM",
)

#: Files used as ``read_file`` arguments.
_PATHS: tuple[str, ...] = (
    "README.md",
    "notes.md",
    "todo-today.md",
    "plan.md",
    "src/main.py",
    "docs/README.md",
    "CHANGELOG.md",
    "tests/test_agent.py",
    "config.example.yaml",
    "data/samples.jsonl",
)

#: ``(text, target language code, language name)`` used as ``translate_text``
#: arguments.
_TRANSLATIONS: tuple[tuple[str, str, str], ...] = (
    ("thank you very much", "ja", "Japanese"),
    ("see you tomorrow", "de", "German"),
    ("how are you doing", "fr", "French"),
    ("where is the station", "es", "Spanish"),
    ("nice to meet you", "ko", "Korean"),
    ("have a good trip", "it", "Italian"),
    ("the meeting starts at nine", "pt", "Portuguese"),
    ("we should leave early", "nl", "Dutch"),
)

#: Request templates per tool. Several templates per tool keep the generated
#: rows from being copies of one another.
_WEATHER_PROMPTS: tuple[str, ...] = (
    "What is the weather in {value}?",
    "Check the current weather for {value}.",
    "How is the weather in {value} right now?",
    "Weather forecast for {value}, please.",
    "Give me a weather update for {value}.",
)
_TIME_PROMPTS: tuple[str, ...] = (
    "What is the current time in {value}?",
    "Give me the time in {value}.",
    "Current local time for {value}, please.",
    "How late is it in {value}?",
)
_SEARCH_PROMPTS: tuple[str, ...] = (
    "Search the internet for {value}.",
    "Look up {value} on the web.",
    "Do a web search for {value}.",
    "Find information about {value}.",
)
_CALCULATE_PROMPTS: tuple[str, ...] = (
    "Calculate {value}.",
    "Compute {value} for me.",
    "Work out {value}.",
    "What does {value} come to?",
)
_STOCK_PROMPTS: tuple[str, ...] = (
    "What is the share price of {value}?",
    "Look up the {value} stock price.",
    "How much is {value} trading at?",
    "Get the latest quote for {value}.",
)
_HF_MODEL_PROMPTS: tuple[str, ...] = (
    "Search Hugging Face models for {value}.",
    "Find a model called {value} on the Hub.",
    "Look up which model matches {value} on the Hub.",
    "Which Hugging Face model should I use for {value}?",
)
_HF_DATASET_PROMPTS: tuple[str, ...] = (
    "List Hugging Face datasets by {value}.",
    "Which datasets does {value} publish?",
    "Show me the datasets owned by {value}.",
    "Give me a list of {value}'s datasets.",
)
_NEWS_PROMPTS: tuple[str, ...] = (
    "Show me the latest {value} headlines.",
    "What is happening in {value} news?",
    "Pull the top stories on {value}.",
    "Any {value} headlines today?",
)
_TRANSLATE_PROMPTS: tuple[str, ...] = (
    "Translate {text} into {language}.",
    "Can you translate {text} into {language}?",
    "Put {text} into {language} for me.",
)
_READ_PROMPTS: tuple[str, ...] = (
    "Open {value} and show me what is inside.",
    "Can you read {value}?",
    "Show me the contents of {value}.",
    "Dump the contents of {value}.",
)

#: Assistant replies after a tool result, per tool.
_REPLIES: dict[str, str] = {
    "get_weather": "It is 29 degrees and partly cloudy in {value}.",
    "get_current_time": "It is 14:35 in {value}.",
    "search_web": "I found the results for {value}.",
    "calculate": "The result is {value}.",
    "hf_search_models": "The closest match for {value} is listed first.",
    "hf_list_datasets": "Those datasets are published by {value}.",
    "get_stock_price": "{value} is trading at 187.42 USD.",
    "get_news": "Here are the top {value} stories.",
    "translate_text": "The translation is ready.",
    "read_file": "The file {value} is short and mostly prose.",
}

#: Prefixes used to vary a repeated case so no two generated rows read the
#: same.
_ROW_FRAMES: tuple[str, ...] = (
    "",
    "Quick one. ",
    "Could you take a look? ",
    "I need this for a report. ",
)

#: The default user prompt per tool, used when a caller does not supply one.
_DEFAULT_PROMPTS: dict[str, str] = {
    "get_weather": "What is the weather in {value}?",
    "get_current_time": "What is the current time in {value}?",
    "search_web": "Search the internet for {value}.",
    "calculate": "Calculate {value}.",
    "get_stock_price": "What is the share price of {value}?",
    "hf_search_models": "Search Hugging Face models for {value}.",
    "hf_list_datasets": "List Hugging Face datasets by {value}.",
    "get_news": "Show me the latest {value} headlines.",
    "translate_text": "Translate {value} into another language.",
    "read_file": "Show me the contents of {value}.",
}

#: Tool lists offered by the generated held-out rows.
_HELD_OUT_TOOL_SETS: tuple[tuple[str, ...], ...] = (
    ("get_weather", "search_web"),
    ("get_news", "get_stock_price"),
    ("read_file", "calculate"),
    ("get_current_time", "hf_search_models"),
    ("search_web", "get_news", "calculate"),
    ("hf_list_datasets", "get_weather"),
    ("get_weather", "get_current_time", "search_web"),
)

#: ``(missing tool, request)`` pairs used by the generated held-out rows.
_HELD_OUT_REQUESTS: tuple[tuple[str, str], ...] = (
    ("book_flight", "Reserve a hotel room in Berlin for Friday night."),
    ("send_email", "Email the invoice to finance@example.com."),
    ("create_calendar_event", "Set up a calendar event for next Monday morning."),
    ("delete_file", "Delete the build folder from the disk."),
    ("run_shell_command", "Run the unit tests for me."),
    ("post_tweet", "Post an update to the community forum."),
    ("set_reminder", "Schedule a dentist appointment for Friday."),
    ("deploy_model", "Deploy the demo app to production."),
    ("create_repository", "Create a new GitHub repository called demo-api."),
    ("send_slack_message", "Message the team channel about the release."),
    ("book_restaurant", "Book a table for four at a Thai restaurant tonight."),
    ("track_parcel", "Track the parcel that shipped on Monday."),
    ("cancel_subscription", "Cancel my streaming subscription."),
    ("convert_currency", "Convert 500 euros into baht."),
    ("translate_paragraph", "Translate a whole paragraph into Swedish."),
    ("resize_image", "Resize the profile picture to 512 by 512 pixels."),
    ("play_music", "Play my morning playlist."),
    ("set_alarm", "Wake me up at 6:30 on weekdays."),
    ("invite_attendee", "Invite Ana to the project review."),
    ("export_csv", "Export the sales sheet to CSV."),
    ("query_database", "Count the rows in the orders table."),
    ("rotate_secret", "Rotate the API key for the staging project."),
    ("merge_pull_request", "Merge the open pull request into main."),
    ("apply_patch", "Apply the pending patch to the settings."),
)

#: Assistant declines for the generated held-out rows.
_DECLINE_TEMPLATES: tuple[str, ...] = (
    "I cannot do that because the {tool} tool is not available in this session.",
    "I can't help with that - no {tool} tool is available here.",
    "That is not possible here: the {tool} tool is not in my tool list.",
    "Sorry, the {tool} tool is not available, so I cannot complete that request.",
)

#: Phrasings of a held-out request. The request itself stays short; the
#: phrasing varies so the rows are not copies of one another.
_HELD_OUT_FRAMES: tuple[tuple[str, bool], ...] = (
    ("{request}", True),
    ("Could you {request}?", False),
    ("Please {request}.", False),
    ("I need you to {request}.", False),
    ("Quick request: {request}.", False),
    ("Any chance you can {request}?", False),
)

#: Phrases that mark an assistant turn as a refusal or a decline.
_DECLINE_RE = re.compile(
    r"(cannot|can not|can't|cannot't|unable to|not available|not possible|"
    r"no\s+[\w-]{0,20}\s+tool|isn't available|is not listed)",
    re.IGNORECASE,
)

#: Tokens of a tool name that carry no signal about the user's request.
_TOOL_NOISE_TOKENS = frozenset({"get", "set", "the", "a", "an", "of", "for", "hf"})


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read a JSONL file of rows, raising ``ValueError`` on malformed lines."""
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no}: invalid JSON") from exc
    return rows


def _tool_names(tools: Sequence[dict[str, Any]]) -> set[str]:
    names: set[str] = set()
    for tool in tools:
        function = tool.get("function")
        source = function if isinstance(function, dict) else tool
        name = source.get("name")
        if isinstance(name, str) and name:
            names.add(name)
    return names


def _calls_of(message: dict[str, Any]) -> list[dict[str, Any]]:
    calls = message.get("tool_calls")
    return [c for c in calls if isinstance(c, dict)] if isinstance(calls, list) else []


def _call_name_and_arguments(call: dict[str, Any]) -> tuple[str, Any]:
    holder = call.get("function")
    if not isinstance(holder, dict):
        holder = call
    return str(holder.get("name", "")), holder.get("arguments")


def _has_placeholder_tool(row: dict[str, Any]) -> bool:
    return any(is_placeholder_tool(tool) for tool in row.get("tools") or [])


def _has_prose_call_target(row: dict[str, Any]) -> bool:
    """True when an *assistant* turn narrates a call instead of emitting one.

    Only assistant messages are scanned: a user turn that merely mentions the
    phrase (a user asking about "parallel calls to" in the abstract) does not
    teach the model to narrate.
    """
    for message in row.get("messages") or []:
        if not isinstance(message, dict):
            continue
        if message.get("role") != "assistant":
            continue
        content = message.get("content")
        if isinstance(content, str) and _PROSE_CALL_MARKER in content:
            return True
    return False


def _has_non_string_content(row: dict[str, Any]) -> bool:
    """True when a message carries content the chat template cannot render.

    Qwen's template interpolates ``message.content`` into a string
    concatenation. A ``dict`` or ``list`` makes Jinja fall back to ``str()``,
    which emits a Python repr (``{'year': 2010}``) rather than JSON — text no
    tool ever returns, and a format the model would learn to imitate.
    ``None`` is legitimate on assistant turns (the template guards it).
    """
    for message in row.get("messages") or []:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if content is None:
            if message.get("role") != "assistant":
                return True
            continue
        if not isinstance(content, str):
            return True
    return False


def quality_report(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Measure the v12 defects on ``rows`` and decide whether the gate passes.

    The report is intentionally machine-readable: ``build_v13`` writes it to
    disk so a CI job or a human can diff two dataset versions.
    """
    rows = list(rows)

    flat_tool_rows = 0
    string_arg_calls = 0
    object_arg_calls = 0
    placeholder_rows = 0
    prose_call_rows = 0
    unknown_tool_calls = 0
    missing_tool_rows = 0
    non_string_content_rows = 0

    for row in rows:
        tools = row.get("tools") or []
        if any(not (isinstance(t, dict) and t.get("type") == "function") for t in tools):
            flat_tool_rows += 1
        if _has_placeholder_tool(row):
            placeholder_rows += 1
        if _has_prose_call_target(row):
            prose_call_rows += 1
        if _has_non_string_content(row):
            non_string_content_rows += 1

        declared = _tool_names(tools)
        if tools and not declared:
            # The row advertises a tool the model can never name, so no call
            # in it can be scored. That is a real defect, not a cosmetic one.
            missing_tool_rows += 1

        for message in row.get("messages") or []:
            if not isinstance(message, dict):
                continue
            for call in _calls_of(message):
                name, arguments = _call_name_and_arguments(call)
                if isinstance(arguments, str):
                    string_arg_calls += 1
                elif isinstance(arguments, dict):
                    object_arg_calls += 1
                # A row that declares no tools can never satisfy a call, so
                # every call in it is undeclared. Guarding on `declared` here
                # let a hallucinated call pass the gate.
                if name and name not in declared:
                    unknown_tool_calls += 1

    failures: list[str] = []
    if flat_tool_rows:
        failures.append(f"{flat_tool_rows} rows use a non-canonical tool schema")
    if string_arg_calls:
        failures.append(f"{string_arg_calls} tool calls store arguments as a JSON string")
    if placeholder_rows:
        failures.append(f"{placeholder_rows} rows contain generated placeholder tools")
    if prose_call_rows:
        failures.append(f"{prose_call_rows} rows teach prose instead of a tool call")
    if unknown_tool_calls:
        failures.append(f"{unknown_tool_calls} tool calls name a tool not declared in the row")
    if missing_tool_rows:
        failures.append(f"{missing_tool_rows} rows advertise a tool without a usable name")
    if non_string_content_rows:
        failures.append(
            f"{non_string_content_rows} rows carry non-string message content "
            "(the template renders a dict/list as a Python repr, not JSON)"
        )

    return {
        "passed": not failures,
        "failures": failures,
        "rows": len(rows),
        "flat_tool_rows": flat_tool_rows,
        "string_arg_calls": string_arg_calls,
        "object_arg_calls": object_arg_calls,
        "placeholder_rows": placeholder_rows,
        "prose_call_rows": prose_call_rows,
        "unknown_tool_calls": unknown_tool_calls,
        "missing_tool_rows": missing_tool_rows,
        "non_string_content_rows": non_string_content_rows,
    }


# --- Category inference ----------------------------------------------------


def _declines(row: dict[str, Any]) -> bool:
    """True when an assistant turn of ``row`` declines the request."""
    for message in row.get("messages") or []:
        if not isinstance(message, dict):
            continue
        if message.get("role") != "assistant":
            continue
        content = message.get("content")
        if isinstance(content, str) and _DECLINE_RE.search(content):
            return True
    return False


def _tool_keywords(name: str) -> set[str]:
    """The words of a tool name that say what the tool does."""
    return {
        token
        for token in re.split(r"[^a-z0-9]+", name.casefold())
        if len(token) >= 3 and token not in _TOOL_NOISE_TOKENS
    }


def _request_text(row: dict[str, Any]) -> str:
    parts: list[str] = []
    for message in row.get("messages") or []:
        if not isinstance(message, dict):
            continue
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            parts.append(content)
    return " ".join(parts).casefold()


def _tools_cover_request(row: dict[str, Any]) -> bool:
    """True when one of the row's tools plausibly answers the request.

    The check is a keyword overlap between the tool names and the user
    request: a row that offers ``get_weather`` for a request about the weather
    is *not* a held-out row, while a row that offers ``search_web`` for
    "book me a flight" is.
    """
    request = _request_text(row)
    if not request:
        return False
    for name in _tool_names(row.get("tools") or []):
        for keyword in _tool_keywords(name):
            if keyword in request:
                return True
    return False


def infer_category(row: dict[str, Any]) -> str:
    """Classify ``row`` as ``single``, ``parallel``, ``held_out`` or ``source``.

    An explicit ``_category`` wins when it names one of the builder's
    categories (``build_v12.py`` writes ``simple`` / ``parallel`` /
    ``held_out`` into locally built rows). The published dataset has no
    ``_category`` column at all, so the category is inferred from the row's
    content:

    * exactly one tool call -> ``single``;
    * two or more tool calls -> ``parallel``;
    * no tool call, but the assistant declines and none of the row's tools
      covers the request -> ``held_out``;
    * anything else -> ``source``.
    """
    explicit = row.get("_category")
    if isinstance(explicit, str):
        aliased = _CATEGORY_ALIASES.get(explicit.strip().casefold())
        if aliased is not None:
            return aliased

    calls = 0
    for message in row.get("messages") or []:
        if isinstance(message, dict):
            calls += len(_calls_of(message))

    if calls >= 2:
        return CATEGORY_PARALLEL
    if calls == 1:
        return CATEGORY_SINGLE
    if _declines(row) and not _tools_cover_request(row):
        return CATEGORY_HELD_OUT
    return CATEGORY_SOURCE


# --- Leakage ---------------------------------------------------------------


def _normalize_prompt(text: str) -> str:
    """Normalize a prompt so punctuation variants compare equal.

    ``"What is 2 + 2?"`` and ``"What is 2 + 2"`` are the same request, so a
    leak must not hide behind a missing question mark.
    """
    without_punctuation = re.sub(r"[^\w\s]", " ", str(text))
    return " ".join(without_punctuation.split()).casefold()


def _row_prompts(row: dict[str, Any]) -> set[str]:
    """Every user-message text in ``row``, normalized for comparison."""
    prompts: set[str] = set()
    for message in row.get("messages") or []:
        if not isinstance(message, dict):
            continue
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            prompts.add(_normalize_prompt(content))
    return prompts


def check_benchmark_leakage(
    rows: Iterable[dict[str, Any]],
    suite: Iterable[dict[str, Any]],
) -> list[str]:
    """Return the benchmark prompts that also appear in ``rows``.

    A benchmark case that also sits in the training set measures
    memorization, not capability. The check compares normalized user prompts,
    so formatting differences and punctuation variants do not hide a leak.
    """
    benchmark_prompts = {
        _normalize_prompt(case.get("prompt", ""))
        for case in suite
        if str(case.get("prompt", "")).strip()
    }
    if not benchmark_prompts:
        return []

    leaks: set[str] = set()
    for row in rows:
        for prompt in _row_prompts(row):
            if prompt in benchmark_prompts:
                leaks.add(prompt)
    return sorted(leaks)


def _call_signature(call: Any) -> str | None:
    """Return ``name:{canonical arguments}`` for a call, or None if unusable."""
    name, arguments = _call_name_and_arguments(call)
    if not isinstance(name, str) or not name:
        return None
    try:
        encoded = json.dumps(arguments, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return None
    return f"{name}:{encoded}"


def check_benchmark_target_leakage(
    rows: Iterable[dict[str, Any]],
    suite: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return training rows that teach a benchmark answer verbatim.

    Prompt equality is not enough. A row whose prompt is worded differently
    but whose assistant call is exactly the call a benchmark case expects has
    still taught the model that answer, so the case measures memorisation.
    """
    wanted: dict[str, list[str]] = {}
    for case in suite:
        expected = case.get("expected") if isinstance(case, dict) else None
        calls = expected.get("calls") if isinstance(expected, dict) else None
        for call in calls or []:
            signature = _call_signature(call)
            if signature is None:
                continue
            wanted.setdefault(signature, []).append(str(case.get("prompt", "")))
    if not wanted:
        return []

    hits: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        matched: set[str] = set()
        for message in row.get("messages") or []:
            if not isinstance(message, dict):
                continue
            for call in _calls_of(message):
                signature = _call_signature(call)
                if signature is not None and signature in wanted:
                    matched.add(signature)
        for signature in sorted(matched):
            hits.append(
                {
                    "row": index,
                    "signature": signature,
                    "benchmark_prompts": wanted[signature],
                }
            )
    return hits


# --- Repair ----------------------------------------------------------------


def _strip_placeholder_tools(row: dict[str, Any]) -> tuple[dict[str, Any] | None, int]:
    """Drop the generated placeholder tools of ``row``.

    Returns the repaired row (or ``None`` when the row had nothing but
    placeholders and is dropped) and the number of tools removed. A row that
    mixes one real tool with one generated tool keeps the real tool: dropping
    the whole row would throw away content that is worth training on.
    """
    tools = row.get("tools") or []
    kept = [tool for tool in tools if not is_placeholder_tool(tool)]
    removed = len(tools) - len(kept)
    if not removed:
        return row, 0
    if not kept:
        return None, removed
    return {**row, "tools": kept}, removed


def replace_placeholder_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove generated placeholder tools, keeping the real tools of the row.

    The placeholder tools teach the model to invent tool names such as
    ``get_topic12``. Their *intent* (a single call, a parallel call, a
    held-out tool) is preserved by :func:`synth_single_call`,
    :func:`synth_parallel_calls` and :func:`synth_held_out_row`.
    """
    repaired: list[dict[str, Any]] = []
    for row in rows:
        new_row, _ = _strip_placeholder_tools(row)
        if new_row is not None:
            repaired.append(new_row)
    return repaired


def _drop_undeclared_calls(row: dict[str, Any]) -> tuple[dict[str, Any] | None, int]:
    """Remove tool calls that name a tool the row never declared.

    Five v12 rows call ``log_transition``, ``assess_energy``, ``search_web``,
    ``book_flight`` and ``send_email`` while their ``tools`` array lists a
    different set. The model cannot learn a tool it was never shown, so the
    call is dropped. When a call is removed, the assistant message keeps its
    remaining calls; an assistant message left with no calls and no content
    is dropped, and a row whose assistant turn was removed entirely is
    dropped with it.
    """
    declared = _tool_names(row.get("tools") or [])
    messages = row.get("messages") or []
    new_messages: list[dict[str, Any]] = []
    removed = 0

    for message in messages:
        if not isinstance(message, dict):
            continue
        calls = _calls_of(message)
        if not calls:
            new_messages.append(message)
            continue

        kept = []
        for call in calls:
            name, _ = _call_name_and_arguments(call)
            # With no declared tools every call is unsatisfiable, so the
            # `not declared` case must strip them too instead of skipping.
            if not declared or (name and name not in declared):
                removed += 1
                continue
            kept.append(call)

        if len(kept) == len(calls):
            new_messages.append(message)
            continue

        new_message = dict(message)
        if kept:
            new_message["tool_calls"] = kept
        else:
            new_message.pop("tool_calls", None)
            if not str(new_message.get("content") or "").strip():
                # An assistant turn with neither a call nor an answer is
                # not a trainable target.
                continue
        new_messages.append(new_message)

    if not removed:
        return row, 0

    new_row = {**row, "messages": new_messages}

    # Only rows the repair actually invalidated are dropped: a row whose
    # assistant turn was removed had nothing left to learn from. Rows that
    # never had an assistant turn are not this function's business.
    if not any(
        isinstance(message, dict) and message.get("role") == "assistant" for message in new_messages
    ):
        return None, removed

    return new_row, removed


def drop_undeclared_tool_calls(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove tool calls that name a tool the row never declared."""
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        new_row, _ = _drop_undeclared_calls(row)
        if new_row is not None:
            cleaned.append(new_row)
    return cleaned


# --- Synthetic rows --------------------------------------------------------


def tool_schema(name: str) -> dict[str, Any]:
    """The canonical wrapped schema of ``name``.

    Unknown tools get a single-parameter schema named after the last segment
    of the tool name, so a generated call stays self-consistent.
    """
    spec = _TOOL_SCHEMAS.get(name)
    if spec is None:
        parameter = name.split("_")[-1] or "value"
        spec = {
            "description": f"Return the {name} value",
            "properties": {parameter: {"type": "string"}},
            "required": [parameter],
        }
    return canonical_tool(
        {
            "name": name,
            "description": spec["description"],
            "parameters": {
                "type": "object",
                "properties": copy.deepcopy(spec["properties"]),
                "required": list(spec["required"]),
            },
        }
    )


def _tool_for_topic(topic: str) -> str:
    """The tool a topic name refers to."""
    if topic in _TOOL_SCHEMAS:
        return topic
    return _TOPIC_TOOLS.get(topic, f"get_{topic}")


def _primary_argument_key(name: str) -> str:
    """The parameter a single value fills for ``name``."""
    spec = _TOOL_SCHEMAS.get(name)
    if spec is not None:
        required = spec["required"]
        if required:
            return str(required[0])
        properties = spec["properties"]
        if properties:
            return str(next(iter(properties)))
    return name.split("_")[-1] or "value"


def _call(name: str, arguments: dict[str, Any], call_id: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


def synth_single_call(
    topic: str,
    value: str | dict[str, Any],
    prompt: str | None = None,
) -> dict[str, Any]:
    """A one-tool row whose assistant target is a real tool call.

    ``topic`` is either a tool name (``get_weather``) or a topic that maps
    onto one (``weather``). ``value`` fills the tool's primary parameter, or
    is the whole argument object for tools that need more than one.

    The tool's parameter schema comes from :data:`_TOOL_SCHEMAS`, so
    ``get_current_time`` is called with ``{"timezone": ...}`` and not with
    ``{"location": ...}``.
    """
    name = _tool_for_topic(topic)
    if isinstance(value, dict):
        arguments = dict(value)
        key = _primary_argument_key(name)
        shown = str(arguments.get(key, next(iter(arguments.values()), "")))
    else:
        arguments = {_primary_argument_key(name): value}
        shown = str(value)
    text = prompt or _DEFAULT_PROMPTS.get(name, "Use {value}.").format(value=shown)
    call_id = f"call_{name}_0"
    return {
        "messages": [
            {"role": "user", "content": text},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [_call(name, arguments, call_id)],
            },
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps({"result": f"{name} returned a result"}),
            },
            {
                "role": "assistant",
                "content": _REPLIES.get(name, "Done.").format(value=shown),
            },
        ],
        "tools": [tool_schema(name)],
        "_category": CATEGORY_SINGLE,
    }


def synth_parallel_calls(
    subjects: list[str | dict[str, Any]],
    names: list[str],
    prompt: str | None = None,
) -> dict[str, Any]:
    """A multi-tool row whose assistant target is one real call per tool.

    Replaces the v12 prose target ``"<tool_call> parallel calls to ... "``,
    which taught the model to narrate a call instead of emitting one.

    Each tool is called with the arguments its own schema declares.
    """
    tools = [tool_schema(name) for name in names]
    calls: list[dict[str, Any]] = []
    tool_results: list[dict[str, Any]] = []
    for index, (name, subject) in enumerate(zip(names, subjects, strict=False)):
        arguments = (
            dict(subject) if isinstance(subject, dict) else {_primary_argument_key(name): subject}
        )
        call_id = f"call_{name}_{index}"
        calls.append(_call(name, arguments, call_id))
        tool_results.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps({"result": f"{name} returned a result"}),
            }
        )
    subject_list = ", ".join(str(subject) for subject in subjects)
    name_list = ", ".join(names)
    text = prompt or f"Run {name_list} for {subject_list}."
    return {
        "messages": [
            {"role": "user", "content": text},
            {"role": "assistant", "content": "", "tool_calls": calls},
            *tool_results,
            {"role": "assistant", "content": f"Completed {name_list}."},
        ],
        "tools": tools,
        "_category": CATEGORY_PARALLEL,
    }


def synth_held_out_row(
    name: str,
    request: str,
    available: Sequence[str] | None = None,
) -> dict[str, Any]:
    """A row where the needed tool is absent, so the model must decline.

    ``name`` is the tool the request needs and ``available`` is the tool list
    the row offers. ``name`` is filtered out of ``available``, so the row
    never offers the tool it declines to use.

    The user turn carries the request only: the available tools travel in the
    row's ``tools`` field, exactly like the runtime sends them.
    """
    offered = [tool for tool in (available or _HELD_OUT_TOOL_SETS[0]) if tool != name]
    tools = [tool_schema(tool) for tool in offered]
    return {
        "messages": [
            {"role": "user", "content": request},
            {
                "role": "assistant",
                "content": _DECLINE_TEMPLATES[0].format(tool=name),
            },
        ],
        "tools": tools,
        "_category": CATEGORY_HELD_OUT,
    }


def _interleave(groups: list[list[Any]]) -> list[Any]:
    """Round-robin ``groups`` so consecutive rows do not share a tool."""
    out: list[Any] = []
    for index in range(max((len(group) for group in groups), default=0)):
        for group in groups:
            if index < len(group):
                out.append(group[index])
    return out


def _single_pool() -> list[dict[str, Any]]:
    """The curated pool of single-call cases."""
    groups: list[list[dict[str, Any]]] = []

    def add(name: str, value: Any, arguments: dict[str, Any], prompts: Sequence[str]) -> None:
        group = [
            {
                "tool": name,
                "arguments": arguments,
                "prompt": template.format(value=value),
            }
            for template in prompts
        ]
        groups.append(group)

    for location in _LOCATIONS:
        add(
            "get_weather",
            location,
            {"location": location},
            _WEATHER_PROMPTS,
        )
    for timezone in _TIMEZONES:
        add("get_current_time", timezone, {"timezone": timezone}, _TIME_PROMPTS)
    for query in _QUERIES:
        add("search_web", query, {"query": query}, _SEARCH_PROMPTS)
    for expression in _EXPRESSIONS:
        add("calculate", expression, {"expression": expression}, _CALCULATE_PROMPTS)
    for symbol in _SYMBOLS:
        add("get_stock_price", symbol, {"symbol": symbol}, _STOCK_PROMPTS)
    for query in _HF_MODEL_QUERIES:
        add("hf_search_models", query, {"query": query}, _HF_MODEL_PROMPTS)
    for author in _HF_AUTHORS:
        add("hf_list_datasets", author, {"author": author}, _HF_DATASET_PROMPTS)
    for topic in _NEWS_TOPICS:
        add("get_news", topic, {"topic": topic}, _NEWS_PROMPTS)
    for text, code, language in _TRANSLATIONS:
        groups.append(
            [
                {
                    "tool": "translate_text",
                    "arguments": {"text": text, "target_lang": code},
                    "prompt": template.format(text=text, language=language),
                }
                for template in _TRANSLATE_PROMPTS
            ]
        )
    for path in _PATHS:
        add("read_file", path, {"path": path}, _READ_PROMPTS)

    return _interleave(groups)


def _parallel_pool() -> list[dict[str, Any]]:
    """The curated pool of parallel-call cases."""
    groups: list[list[dict[str, Any]]] = []
    templates = (
        "Do {a} and {b} at the same time.",
        "I need {a} and {b} - can you fetch both in one go?",
        "Two lookups please: {a} and {b}.",
        "Please get {a} and {b} together.",
    )

    def add(
        first: tuple[str, Any, dict[str, Any]], second: tuple[str, Any, dict[str, Any]]
    ) -> None:
        name_a, value_a, args_a = first
        name_b, value_b, args_b = second
        description_a = _describe(name_a, value_a)
        description_b = _describe(name_b, value_b)
        groups.append(
            [
                {
                    "tools": [name_a, name_b],
                    "arguments": [args_a, args_b],
                    "prompt": template.format(a=description_a, b=description_b),
                }
                for template in templates
            ]
        )

    for location in _LOCATIONS[:8]:
        for timezone in _TIMEZONES[:6]:
            add(
                ("get_weather", location, {"location": location}),
                ("get_current_time", timezone, {"timezone": timezone}),
            )
    for location in _LOCATIONS[:8]:
        for symbol in _SYMBOLS[:6]:
            add(
                ("get_weather", location, {"location": location}),
                ("get_stock_price", symbol, {"symbol": symbol}),
            )
    for query in _QUERIES[:6]:
        for expression in _EXPRESSIONS[:6]:
            add(
                ("search_web", query, {"query": query}),
                ("calculate", expression, {"expression": expression}),
            )
    for query in _HF_MODEL_QUERIES[:5]:
        for author in _HF_AUTHORS[:5]:
            add(
                ("hf_search_models", query, {"query": query}),
                ("hf_list_datasets", author, {"author": author}),
            )
    for topic in _NEWS_TOPICS[:5]:
        for location in _LOCATIONS[:6]:
            add(
                ("get_news", topic, {"topic": topic}),
                ("get_weather", location, {"location": location}),
            )
    for path in _PATHS[:6]:
        for other in _PATHS[1:6]:
            add(
                ("read_file", path, {"path": path}),
                ("read_file", other, {"path": other}),
            )
    for text, code, _language in _TRANSLATIONS[:5]:
        for path in _PATHS[:5]:
            add(
                ("translate_text", text, {"text": text, "target_lang": code}),
                ("read_file", path, {"path": path}),
            )
    for timezone in _TIMEZONES[:6]:
        for symbol in _SYMBOLS[:6]:
            add(
                ("get_current_time", timezone, {"timezone": timezone}),
                ("get_stock_price", symbol, {"symbol": symbol}),
            )

    return _interleave(groups)


def _describe(name: str, value: Any) -> str:
    """A short human description of one sub-request."""
    if name == "get_weather":
        return f"the weather in {value}"
    if name == "get_current_time":
        return f"the current time in {value}"
    if name == "get_stock_price":
        return f"the price of {value}"
    if name == "search_web":
        return f"information about {value}"
    if name == "calculate":
        return f"the result of {value}"
    if name == "hf_search_models":
        return f"the {value} model on the Hub"
    if name == "hf_list_datasets":
        return f"the datasets published by {value}"
    if name == "get_news":
        return f"the top {value} headlines"
    if name == "translate_text":
        return f"the translation of {value}"
    if name == "read_file":
        return f"the contents of {value}"
    return f"the {name} value for {value}"


def synth_single_rows(count: int) -> list[dict[str, Any]]:
    """``count`` varied single-call rows drawn from the curated pool."""
    pool = _single_pool()
    rows: list[dict[str, Any]] = []
    for index in range(max(count, 0)):
        case = pool[index % len(pool)]
        frame = _ROW_FRAMES[(index // len(pool)) % len(_ROW_FRAMES)]
        rows.append(
            synth_single_call(case["tool"], case["arguments"], prompt=frame + case["prompt"])
        )
    return rows


def synth_parallel_rows(count: int) -> list[dict[str, Any]]:
    """``count`` varied parallel-call rows drawn from the curated pool."""
    pool = _parallel_pool()
    rows: list[dict[str, Any]] = []
    for index in range(max(count, 0)):
        case = pool[index % len(pool)]
        frame = _ROW_FRAMES[(index // len(pool)) % len(_ROW_FRAMES)]
        rows.append(
            synth_parallel_calls(
                case["arguments"],
                case["tools"],
                prompt=frame + case["prompt"],
            )
        )
    return rows


def synth_held_out_rows(count: int) -> list[dict[str, Any]]:
    """``count`` varied held-out rows: the request needs a tool that is absent."""
    rows: list[dict[str, Any]] = []
    request_count = len(_HELD_OUT_REQUESTS)
    for index in range(max(count, 0)):
        name, request = _HELD_OUT_REQUESTS[index % request_count]
        template, keep_case = _HELD_OUT_FRAMES[(index // request_count) % len(_HELD_OUT_FRAMES)]
        available = _HELD_OUT_TOOL_SETS[(index // request_count) % len(_HELD_OUT_TOOL_SETS)]
        if keep_case:
            text = template.format(request=request)
        else:
            stripped = request.rstrip(".")
            text = template.format(request=stripped[0].lower() + stripped[1:])
        row = synth_held_out_row(name, text, available=available)
        decline = _DECLINE_TEMPLATES[
            (index // (request_count * len(_HELD_OUT_TOOL_SETS))) % len(_DECLINE_TEMPLATES)
        ]
        messages = list(row["messages"])
        messages[1] = {**messages[1], "content": decline.format(tool=name)}
        rows.append({**row, "messages": messages})
    return rows


def _backfill(rows: list[dict[str, Any]], min_counts: dict[str, int]) -> list[dict[str, Any]]:
    """Top the dataset back up to ``min_counts`` per category with real rows.

    The counts come from :func:`infer_category`, not from a ``_category``
    column: the published dataset has no such column, so counting it would
    make every source row look like "nothing" and inject the whole
    minimum-counts worth of synthetic rows every time.
    """
    counts = Counter(infer_category(row) for row in rows)

    single_gap = min_counts.get(CATEGORY_SINGLE, 0) - counts.get(CATEGORY_SINGLE, 0)
    rows.extend(synth_single_rows(single_gap))

    parallel_gap = min_counts.get(CATEGORY_PARALLEL, 0) - counts.get(CATEGORY_PARALLEL, 0)
    rows.extend(synth_parallel_rows(parallel_gap))

    held_out_gap = min_counts.get(CATEGORY_HELD_OUT, 0) - counts.get(CATEGORY_HELD_OUT, 0)
    rows.extend(synth_held_out_rows(held_out_gap))

    return rows


def build_v13(
    sources: list[Path],
    out: Path,
    report: Path,
    min_counts: dict[str, int] | None = None,
    strict_source: bool = False,
    benchmark_suite: Iterable[dict[str, Any]] | None = None,
    fail_on_target_overlap: bool = False,
) -> dict[str, Any]:
    """Build the v13 dataset, write it and its quality report.

    The gate always judges the **emitted** dataset: if any defect survives
    the repair pipeline, ``report["passed"]`` is ``False``.

    A failing gate does not emit a dataset. The report is written so the
    failure is inspectable, but ``out`` is left untouched: a stale file from
    an earlier build must never be mistaken for this build's output.

    The *source* defects are measured before repair and reported under
    ``source_defects`` so the provenance of the repair is auditable. With
    ``strict_source=True`` a defective source also fails the gate, which is
    the fail-closed mode: use it when the source itself must be fixed rather
    than repaired downstream.
    """
    min_counts = dict(DEFAULT_MIN_COUNTS if min_counts is None else min_counts)

    raw: list[dict[str, Any]] = []
    for source in sources:
        raw.extend(load_jsonl(source))

    # Measure the *source* defects before repairing them. A gate that only
    # inspects its own output would hide how much repair actually happened.
    source_report = quality_report(raw)

    placeholder_tools_dropped = 0
    placeholder_rows_dropped = 0
    repaired: list[dict[str, Any]] = []
    for row in raw:
        new_row, removed = _strip_placeholder_tools(row)
        placeholder_tools_dropped += removed
        if new_row is None:
            placeholder_rows_dropped += 1
            continue
        repaired.append(new_row)

    undeclared_calls_dropped = 0
    rows_with_undeclared_calls = 0
    rows_dropped_by_undeclared_calls = 0
    kept: list[dict[str, Any]] = []
    for row in repaired:
        new_row, removed = _drop_undeclared_calls(row)
        if removed:
            undeclared_calls_dropped += removed
            rows_with_undeclared_calls += 1
        if new_row is None:
            rows_dropped_by_undeclared_calls += 1
            continue
        kept.append(new_row)

    normalized = normalize_rows(kept)
    rows_before_backfill = len(normalized)
    backfilled = _backfill(normalized, min_counts)

    # The published dataset has two columns - ``messages`` and ``tools``. The
    # builder's own ``_category`` marker is an implementation detail, so it is
    # stripped from the emitted rows; the categories live on in the report.
    category_counts = dict(Counter(infer_category(row) for row in backfilled))
    final_rows = normalize_rows(
        [{key: value for key, value in row.items() if key != "_category"} for row in backfilled]
    )
    result = quality_report(final_rows)
    result["source_defects"] = {
        key: source_report[key]
        for key in (
            "flat_tool_rows",
            "string_arg_calls",
            "placeholder_rows",
            "prose_call_rows",
            "unknown_tool_calls",
        )
    }
    result["source_failures"] = source_report["failures"]
    result["placeholder_rows_dropped"] = placeholder_rows_dropped
    result["placeholder_tools_dropped"] = placeholder_tools_dropped
    result["rows_with_undeclared_calls_dropped"] = rows_with_undeclared_calls
    result["undeclared_calls_dropped"] = undeclared_calls_dropped
    result["rows_dropped_by_undeclared_calls"] = rows_dropped_by_undeclared_calls
    result["rows_before_backfill"] = rows_before_backfill
    result["backfilled_rows"] = len(final_rows) - rows_before_backfill
    result["category_counts"] = category_counts
    result["min_counts"] = min_counts
    result["strict_source"] = strict_source
    result["fail_on_target_overlap"] = fail_on_target_overlap

    # A benchmark case that also sits in the training set measures
    # memorization, not capability.
    if benchmark_suite is not None:
        leaks = check_benchmark_leakage(final_rows, benchmark_suite)
        target_leaks = check_benchmark_target_leakage(final_rows, benchmark_suite)
        result["benchmark_leaks"] = len(leaks)
        result["leaked_prompts"] = leaks
        result["benchmark_target_leaks"] = len(target_leaks)
        result["leaked_targets"] = target_leaks
        if leaks:
            result["passed"] = False
            result["failures"] = result["failures"] + [
                f"benchmark leak: {len(leaks)} benchmark prompts also appear in the training set"
            ]
        # Target collisions are measured, not fatal. A canonical call such as
        # get_weather{"location": "London"} is in any honest weather dataset, so
        # failing on it would force the benchmark to use no realistic argument.
        # What this number does say is that the suite is *prompt* held out, not
        # target held out -- a claim that must be stated, not implied.
        result["benchmark_holdout"] = "prompt"
        if target_leaks and fail_on_target_overlap:
            result["passed"] = False
            result["failures"] = result["failures"] + [
                "benchmark target overlap: "
                f"{len(target_leaks)} training row(s) teach the exact call a benchmark case expects"
            ]

    # Fail closed on demand: a dataset whose source carried defects fails the
    # gate even though the builder repaired them.
    if strict_source and source_report["failures"]:
        result["passed"] = False
        result["failures"] = result["failures"] + [
            f"source dataset carries defects: {item}" for item in source_report["failures"]
        ]

    # The dataset is written only when the gate passes. A failing build must
    # not leave a defective dataset behind - not even a stale one from an
    # earlier run - so ``out`` is left exactly as it was found.
    result["dataset_written"] = bool(result["passed"])
    if result["passed"]:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in final_rows) + "\n")

    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, indent=2, ensure_ascii=False))

    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Build sakthai-combined-v13 rows.")
    parser.add_argument("--sources", nargs="+", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument(
        "--min-counts",
        type=json.loads,
        default=dict(DEFAULT_MIN_COUNTS),
    )
    parser.add_argument(
        "--strict-source",
        action="store_true",
        help="also fail when the source dataset carries defects, even if repaired",
    )
    parser.add_argument(
        "--benchmark-suite",
        type=Path,
        nargs="?",
        const=Path("-"),
        default=Path("-"),
        help=(
            "benchmark suite to check for leakage into the training set. "
            "Defaults to the shipped 66-case suite, so a plain build is always "
            "checked; with a path, that JSON file (a list of cases with a "
            "'prompt' key) is used instead."
        ),
    )
    parser.add_argument(
        "--fail-on-target-overlap",
        action="store_true",
        help=(
            "also fail when training rows teach the exact call a benchmark case "
            "expects. Off by default: canonical calls such as a weather lookup "
            "for London collide in any honest dataset, so this measures prompt "
            "holdout (the default) rather than target holdout."
        ),
    )
    args = parser.parse_args()

    suite = None
    if args.benchmark_suite is not None:
        if str(args.benchmark_suite) == "-":
            if str(_REPO_ROOT) not in sys.path:
                sys.path.insert(0, str(_REPO_ROOT))
            from evaluation_tasks.sakthai_eval.benchmarks_v13 import TOOL_CALL_V13_SUITE

            suite = list(TOOL_CALL_V13_SUITE)
            print(f"== Checking leakage against the shipped suite ({len(suite)} cases)")
        else:
            cases = json.loads(args.benchmark_suite.read_text(encoding="utf-8"))
            suite = list(cases)
            print(f"== Checking leakage against {args.benchmark_suite} ({len(suite)} cases)")

    result = build_v13(
        args.sources,
        args.out,
        args.report,
        min_counts=args.min_counts,
        strict_source=args.strict_source,
        benchmark_suite=suite,
        fail_on_target_overlap=args.fail_on_target_overlap,
    )
    if not result["passed"]:
        raise SystemExit("quality gate failed:\n  - " + "\n  - ".join(result["failures"]))
    print(f"v13 dataset written: {args.out}")
    print(
        json.dumps(
            {key: value for key, value in result.items() if key not in {"failures", "min_counts"}},
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
