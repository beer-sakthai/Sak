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

import contextlib
import threading
import time
from collections.abc import Iterator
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


#: Wall-clock limit for a pipeline or a parallel fan-out, queued work included.
MAX_FANOUT_SECONDS = 1800.0

#: Most delegated runs one top-level run or pipeline may start, nested ones included.
MAX_DELEGATED_RUNS = 32


class RunBudget:
    """Delegated runs and wall-clock time shared by everything under one parent run.

    Thread-safe. ``deadline`` is a ``time.monotonic()`` value, or None for a parent
    without a time limit. Both limits are checked before a run starts and between
    its iterations; a model call already in flight is not interrupted. Tokens are
    only counted after a call returns, so they are not part of the budget.
    """

    def __init__(
        self, max_seconds: float | None = None, max_runs: int = MAX_DELEGATED_RUNS
    ) -> None:
        self.deadline = None if max_seconds is None else time.monotonic() + max_seconds
        self.max_runs = max_runs
        self._runs = 0
        self._lock = threading.Lock()

    def clip(self, max_seconds: float | None) -> float | None:
        """Return ``max_seconds`` or the time left, whichever is shorter."""
        if self.deadline is None:
            return max_seconds
        remaining = self.deadline - time.monotonic()
        return remaining if max_seconds is None else min(max_seconds, remaining)

    def refuse_reason(self) -> str | None:
        """Take one run from the budget; return why not when it is used up."""
        if self.deadline is not None and time.monotonic() >= self.deadline:
            return "shared time budget exhausted"
        with self._lock:
            if self._runs >= self.max_runs:
                return f"shared limit of {self.max_runs} delegated runs reached"
            self._runs += 1
        return None


_run_budget: ContextVar[RunBudget | None] = ContextVar("sakthai_run_budget", default=None)


def current_run_budget() -> RunBudget | None:
    """Budget of the outermost run in this context; None outside a run."""
    return _run_budget.get()


@contextlib.contextmanager
def shared_run_budget(
    max_seconds: float | None = None, max_runs: int = MAX_DELEGATED_RUNS
) -> Iterator[RunBudget]:
    """Yield the enclosing run's budget, or a new one when there is none.

    A nested caller cannot raise the limits: inside a run its arguments are ignored.
    """
    existing = _run_budget.get()
    if existing is not None:
        yield existing
        return
    budget = RunBudget(max_seconds, max_runs)
    token = _run_budget.set(budget)
    try:
        yield budget
    finally:
        _run_budget.reset(token)
