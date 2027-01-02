"""Load a saved session log so ``sak chat --resume`` and ``--continue`` can go on from it.

A log is a snapshot: each finished turn writes a new file holding the whole
conversation so far. Resuming only reads; the next turn adds another file and the
one resumed from stays as it was.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import PERSONA_NAMES
from ..memory.session_search import read_session_text, session_files, session_log_path

logger = logging.getLogger(__name__)


class SessionLogError(RuntimeError):
    """A session log is missing, unreadable, or holds no conversation."""


@dataclass(frozen=True)
class ResumedSession:
    """The conversation in one session log, in the form ``run_agent(history=...)`` takes."""

    session_id: str
    persona: str | None
    messages: list[dict[str, Any]]


def _restore_block(block: Any) -> dict[str, Any] | None:
    """Return BLOCK as a provider-neutral dict, or ``None`` when it cannot be sent again.

    The log leaves out empty fields, such as the input of a tool that takes no
    arguments, so they are filled back in here.
    """
    if not isinstance(block, dict):
        return None
    kind = block.get("type")
    if kind == "text" and block.get("text"):
        return {"type": "text", "text": str(block["text"])}
    if kind == "tool_use" and block.get("name"):
        return {
            "type": "tool_use",
            "id": block.get("id", ""),
            "name": block["name"],
            "input": block.get("input") or {},
        }
    if kind == "tool_result":
        return {
            "type": "tool_result",
            "tool_use_id": block.get("tool_use_id", ""),
            "content": block.get("content", ""),
            "is_error": bool(block.get("is_error")),
        }
    return None


def restore_messages(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Rebuild the conversation from the log record DATA.

    Only user and assistant messages come back, so a log cannot supply
    instructions in the system role. The log keeps the final reply under
    ``result``, not in ``messages``.
    """
    messages: list[dict[str, Any]] = []
    logged = data.get("messages")
    for message in logged if isinstance(logged, list) else []:
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = [block for block in map(_restore_block, content) if block is not None]
        elif not isinstance(content, str):
            continue
        if content:
            messages.append({"role": message["role"], "content": content})
    result = data.get("result")
    reply = result.get("text") if isinstance(result, dict) else None
    if messages and isinstance(reply, str) and reply:
        messages.append({"role": "assistant", "content": [{"type": "text", "text": reply}]})
    return messages


def _load(path: Path) -> ResumedSession:
    try:
        data = json.loads(read_session_text(path))
    except FileNotFoundError as exc:
        raise SessionLogError(f"Session '{path.stem}' not found.") from exc
    except (OSError, ValueError) as exc:  # ValueError covers bad JSON and bad UTF-8
        raise SessionLogError(f"Session '{path.stem}' cannot be read: {exc}") from exc
    messages = restore_messages(data) if isinstance(data, dict) else []
    if not messages:
        raise SessionLogError(f"Session '{path.stem}' holds no conversation to resume.")
    persona = data.get("persona")
    return ResumedSession(path.stem, persona if persona in PERSONA_NAMES else None, messages)


def load_session(directory: Path, session_id: str) -> ResumedSession:
    """Load SESSION_ID from DIRECTORY.

    Raises ``ValueError`` when the ID is a path or names a symlink, and
    :class:`SessionLogError` when the log cannot be resumed.
    """
    return _load(session_log_path(directory, session_id))


def _age_key(path: Path) -> tuple[float, float]:
    """Order logs by the time in their name; the file time breaks a tie within a second."""
    modified = path.lstat().st_mtime
    started = path.stem.partition("_")[0]
    return (float(started) if started.isdecimal() else modified, modified)


def newest_session(directory: Path) -> ResumedSession | None:
    """Load the newest log in DIRECTORY that can be resumed, or ``None`` if there is none."""
    for path in sorted(session_files(directory), key=_age_key, reverse=True):
        try:
            return _load(path)
        except SessionLogError as exc:
            logger.warning("Skipped: %s", exc)
    return None


__all__ = [
    "ResumedSession",
    "SessionLogError",
    "load_session",
    "newest_session",
    "restore_messages",
]
