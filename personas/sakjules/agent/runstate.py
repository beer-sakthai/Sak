"""Run state shared between the agent loop and its tools.

The nested-loop recursion guard used to live in the process environment
(``SAKTHAI_AGENT_ACTIVE``). Environment variables are process-global, so with
the gateway's ``ThreadingHTTPServer`` one thread's active run tripped another
thread's guard. A :class:`~contextvars.ContextVar` keeps the flag scoped to the
context (thread / task) actually executing the loop.

The environment variable is still honored as a read-only fallback by the
recursion guard so external callers can mark a run explicitly, but nothing in
this package writes it anymore.
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from pathlib import Path

_agent_active: ContextVar[bool] = ContextVar("sakthai_agent_active", default=False)


def agent_is_active() -> bool:
    """True when a ``run_agent`` loop is executing in the current context."""
    return _agent_active.get()


def mark_agent_active() -> Token[bool]:
    """Mark the current context as running an agent loop; return a reset token."""
    return _agent_active.set(True)


def reset_agent_active(token: Token[bool]) -> None:
    """Restore the prior agent-active state from the token set by :func:`mark_agent_active`."""
    _agent_active.reset(token)


_session_owner_db: ContextVar[Path | None] = ContextVar("sakthai_session_owner_db", default=None)


def session_owner_db() -> Path | None:
    """Memory database of the outermost run in this context; None outside a run.

    Session logs belong to it, not to the store a delegated run uses: all chats
    share one shard per persona.
    """
    return _session_owner_db.get()


def claim_session_owner(db_path: Path) -> Token[Path | None]:
    """Make ``db_path`` the session owner unless an outer run already is one."""
    return _session_owner_db.set(_session_owner_db.get() or db_path)


def reset_session_owner(token: Token[Path | None]) -> None:
    """Restore the prior owner from the token set by :func:`claim_session_owner`."""
    _session_owner_db.reset(token)
