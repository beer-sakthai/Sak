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
