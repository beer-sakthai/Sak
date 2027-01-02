"""Search across past agent session logs by content."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import memory_db_path
from ..config import sessions_dir as default_sessions_dir

_SNIPPET_RADIUS = 40


@dataclass(frozen=True)
class SessionMatch:
    """One session whose content matched the query."""

    session_id: str
    timestamp: float | None
    task: str
    matched_snippet: str


def _searchable_text(data: dict[str, Any]) -> str:
    """Flatten the searched parts of a session record into one string."""
    parts: list[str] = [str(data.get("task", ""))]
    result = data.get("result") or {}
    if isinstance(result, dict):
        parts.append(str(result.get("text", "")))
        for call in result.get("tool_calls", []) or []:
            if isinstance(call, dict):
                parts.append(str(call.get("name", "")))
                call_input = call.get("input")
                if call_input is not None:
                    parts.append(json.dumps(call_input, ensure_ascii=False, default=str))
    return "\n".join(parts)


def _snippet(haystack: str, term: str) -> str:
    """Return a short context window around the first occurrence of `term`."""
    lower = haystack.lower()
    idx = lower.find(term)
    if idx == -1:
        return haystack[: _SNIPPET_RADIUS * 2].replace("\n", " ")
    start = max(0, idx - _SNIPPET_RADIUS)
    end = min(len(haystack), idx + len(term) + _SNIPPET_RADIUS)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(haystack) else ""
    return (prefix + haystack[start:end].replace("\n", " ") + suffix).strip()


def session_files(directory: Path) -> list[Path]:
    """Return the session logs in DIRECTORY, oldest name first.

    The agent writes plain files. A symlink could point anywhere the user can
    read, and its content would reach a model (``search_sessions``,
    ``memory consolidate-sessions``) or the web API, so links are left out.
    """
    return sorted(path for path in directory.glob("*.json") if not path.is_symlink())


def session_log_path(directory: Path, session_id: str) -> Path:
    """Return the path of SESSION_ID's log in DIRECTORY; the file may not exist.

    Raises ``ValueError`` when the ID is a path rather than a name, so ``../x``
    cannot leave DIRECTORY, or when it names a symlink.
    """
    target = directory / f"{session_id}.json"
    # `./x` has the same parent as `x`, so the separators are checked as well.
    if "/" in session_id or "\\" in session_id or target.parent != directory:
        raise ValueError("must be a session ID, not a path.")
    if target.is_symlink():
        raise ValueError("is a symlink, not a session log.")
    return target


def read_session_text(path: Path) -> str:
    """Read one session log, raising ``OSError`` if PATH is a symlink.

    The open itself refuses the link, so a file swapped for one after
    :func:`session_files` listed it is caught too. Windows has no such flag and
    relies on the listing.
    """
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with open(fd, encoding="utf-8") as log:
        return log.read()


def search_sessions(
    query: str,
    limit: int = 20,
    sessions_dir: Path | None = None,
    memory_db: Path | None = None,
) -> list[SessionMatch]:
    """Search past session logs for `query` (case-insensitive AND of terms).

    Read-only: never writes to the sessions directory. Corrupt or unreadable
    files are skipped. Missing directory returns an empty list.

    With `memory_db`, only sessions that ran on that database are returned. Logs
    that name no database count as the default one's: they may be any chat's.
    """
    if not query or not query.strip():
        raise ValueError("`query` is required and must be a non-empty string.")

    directory = sessions_dir if sessions_dir is not None else default_sessions_dir()
    if not directory.is_dir():
        return []

    wanted_db = str(memory_db.resolve()) if memory_db else None
    default_db = str(memory_db_path().resolve())
    terms = query.strip().lower().split()
    matches: list[SessionMatch] = []
    for path in session_files(directory):
        try:
            data = json.loads(read_session_text(path))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        if wanted_db and (data.get("memory_db") or default_db) != wanted_db:
            continue
        text = _searchable_text(data)
        lower = text.lower()
        if all(term in lower for term in terms):
            timestamp = data.get("timestamp")
            matches.append(
                SessionMatch(
                    session_id=path.stem,
                    timestamp=float(timestamp) if isinstance(timestamp, (int, float)) else None,
                    task=str(data.get("task", "")),
                    matched_snippet=_snippet(text, terms[0]),
                )
            )

    matches.sort(key=lambda m: (m.timestamp or 0, m.session_id), reverse=True)
    return matches[:limit]
