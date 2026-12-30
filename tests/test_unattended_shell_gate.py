"""An unattended ``run_command`` needs both shell keys (2026-12-30 audit, SEC-01)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from sakthai.agent.guardrails import DEFAULT_POLICY
from sakthai.agent.loop import _allowed_unattended, _execute_tool_with_guardrails
from sakthai.agent.tools import tool_by_name
from sakthai.memory.store import MemoryStore


def _set_keys(monkeypatch: pytest.MonkeyPatch, shell: str | None, unattended: str | None) -> None:
    for name, value in (
        ("SAKTHAI_SHELL_ALLOW", shell),
        ("SAKTHAI_UNATTENDED_ALLOW", unattended),
    ):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)


@pytest.mark.parametrize(
    ("shell", "unattended", "allowed"),
    [
        ("1", None, False),
        ("git:ls", None, False),
        ("1", "0", False),
        (None, "1", False),
        ("  ", "1", False),
        ("1", "1", True),
        ("git:ls", "yes", True),
    ],
)
def test_run_command_needs_both_keys(
    monkeypatch: pytest.MonkeyPatch, shell: str | None, unattended: str | None, allowed: bool
) -> None:
    _set_keys(monkeypatch, shell, unattended)
    assert _allowed_unattended("run_command") is allowed


def test_mail_tool_does_not_imply_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_keys(monkeypatch, None, "1")
    assert _allowed_unattended("send_outlook_mail") is True
    assert _allowed_unattended("run_command") is False


def _run(store: MemoryStore, on_confirm: Callable[[str, dict[str, Any]], bool] | None) -> Any:
    tool = tool_by_name("run_command")
    assert tool is not None
    fake = replace(tool, handler=lambda _args, _store: "ran")
    return _execute_tool_with_guardrails(
        fake, {"command": "echo hi"}, store, DEFAULT_POLICY, on_confirm
    )


def test_unattended_refusal_names_the_missing_key(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    _set_keys(monkeypatch, "1", None)
    output, is_error = _run(store, None)
    assert is_error
    assert "SAKTHAI_UNATTENDED_ALLOW" in output


def test_interactive_run_still_needs_only_the_shell_key(
    monkeypatch: pytest.MonkeyPatch, store: MemoryStore
) -> None:
    _set_keys(monkeypatch, "1", None)
    assert _run(store, lambda _name, _args: True) == ("ran", False)
