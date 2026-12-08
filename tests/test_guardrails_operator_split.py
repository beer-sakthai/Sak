"""Regression tests for top-level shell operators in ``agent/guardrails.py``.

The statement splitter must cut a command line on every top-level operator
(``;``, ``&``, ``&&``, ``||``) and the pipeline splitter on ``|`` and ``|&``.
A dangerous command placed after any of these operators must still be denied,
and operator look-alikes (``2>&1``, ``&>``, ``>&``) must not split the line.
"""

from __future__ import annotations

import pytest

from sakthai.agent.guardrails import (
    DEFAULT_POLICY,
    GuardrailAction,
    _split_top_level_statements,
)
from sakthai.agent.tools import Tool
from sakthai.memory.store import MemoryStore

EXTERNAL = "shell__run_command"


def _shell(command: str) -> GuardrailAction:
    tool = Tool(EXTERNAL, "desc", {}, lambda _a, _s: "")
    result = DEFAULT_POLICY.check_pre_execution(tool, {"command": command}, MemoryStore(":memory:"))
    return result.action


@pytest.fixture(autouse=True)
def _shell_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")


@pytest.mark.parametrize(
    "command",
    [
        "echo hi & cat /etc/shadow",
        "echo hi &cat /etc/shadow",
        "echo hi & cat /etc/shadow &",
        "echo hi && cat /etc/shadow",
        "echo hi&&cat /etc/shadow",
        "false || cat /etc/shadow",
        "false||cat /etc/shadow",
        "echo hi |& cat /etc/shadow",
        "ls | cat /etc/shadow",
        "echo hi; cat /etc/shadow",
        "echo a 2>&1 && cat /etc/shadow",
        "echo 'x' && echo y & cat /etc/shadow",
        "! cat /etc/shadow",
    ],
)
def test_dangerous_command_after_top_level_operator_is_denied(command: str) -> None:
    assert _shell(command) is GuardrailAction.DENY


@pytest.mark.parametrize(
    "command",
    [
        "echo hi & cat ~/.ssh/id_rsa",
        "true && rm -rf /",
    ],
)
def test_destructive_or_sensitive_operand_after_operator_is_denied(command: str) -> None:
    assert _shell(command) is GuardrailAction.DENY


@pytest.mark.parametrize("command", ["echo a &> /tmp/x", "echo a >& /tmp/x"])
def test_redirect_look_alikes_do_not_hide_destructive_redirect(command: str) -> None:
    assert _shell(command) is GuardrailAction.DENY


@pytest.mark.parametrize(
    "command",
    [
        "echo hi && ls",
        "echo hi & ls",
        "echo hi || ls",
        "echo a 2>&1 && ls",
    ],
)
def test_benign_operator_chains_are_allowed(command: str) -> None:
    assert _shell(command) is GuardrailAction.ALLOW


@pytest.mark.parametrize(
    ("line", "spans"),
    [
        ("echo hi & cat x", [(0, 8), (9, 15)]),
        ("a && b || c ; d", [(0, 2), (4, 7), (9, 12), (13, 15)]),
        # ``>&`` inside ``2>&1`` is a redirect, not a background split.
        ("a 2>&1 && b", [(0, 7), (9, 11)]),
        # Operators inside quotes are literal text.
        ("echo 'a && b' ; ls", [(0, 14), (15, 18)]),
    ],
)
def test_statement_splitter_spans(line: str, spans: list[tuple[int, int]]) -> None:
    assert _split_top_level_statements(line) == spans
