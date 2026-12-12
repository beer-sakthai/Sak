"""The nested-loop recursion guard must be context-scoped, not process-global."""

from __future__ import annotations

import threading

from sakthai.agent.runstate import (
    agent_is_active,
    mark_agent_active,
    reset_agent_active,
)


def test_marked_context_reports_active_then_resets() -> None:
    assert not agent_is_active()
    token = mark_agent_active()
    try:
        assert agent_is_active()
    finally:
        reset_agent_active(token)
    assert not agent_is_active()


def test_active_flag_does_not_leak_across_threads() -> None:
    token = mark_agent_active()
    try:
        seen: list[bool] = []

        thread = threading.Thread(target=lambda: seen.append(agent_is_active()))
        thread.start()
        thread.join()

        assert seen == [False]
        assert agent_is_active()
    finally:
        reset_agent_active(token)
    assert not agent_is_active()
