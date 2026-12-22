"""``eval`` joins all its arguments with spaces and re-parses them as shell.

The guardrail scanned the arguments as a command string only when exactly one
followed ``eval``. A second argument sent them to the token check instead,
which read ``'rm -rf .'`` as a single unknown program, so
``sh -c "eval 'rm -rf .' x"`` passed while ``rm -rf .`` was denied. ``sh`` is a
real program, so ``run_command`` (no shell of its own) would run it.
"""

from __future__ import annotations

import pytest

from sakthai.agent.guardrails import DEFAULT_POLICY, GuardrailAction
from sakthai.agent.tools import Tool
from sakthai.memory.store import MemoryStore


@pytest.fixture
def run_command_tool() -> Tool:
    return Tool("run_command", "desc", {}, lambda _a, _s: "")


@pytest.fixture(autouse=True)
def _shell_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")


@pytest.mark.parametrize(
    "command",
    [
        # Executable through run_command: the shell runs eval.
        "sh -c \"eval 'rm -rf .' x\"",
        "bash -c \"eval 'rm -rf *' x\"",
        "sh -c \"eval 'rm -rf ..' x\"",
        "sh -c \"eval 'find . -delete' x\"",
        # Top-level shapes: an argument or an operator after the quoted string.
        "eval 'cat .env' x",
        'eval "cat .env" ; true',
        'eval "cat .env" && true',
        'eval "cat .env" | head',
    ],
)
def test_eval_with_more_than_one_argument_is_scanned(
    command: str, run_command_tool: Tool, store: MemoryStore
) -> None:
    result = DEFAULT_POLICY.check_pre_execution(run_command_tool, {"command": command}, store)
    assert result.action is GuardrailAction.DENY, command


@pytest.mark.parametrize(
    "command",
    [
        "sh -c \"eval 'echo hi' x\"",
        "eval 'echo hi' there",
        "sh -c \"eval 'printf %s\\\\n ok' done\"",
    ],
)
def test_harmless_multi_argument_eval_is_allowed(
    command: str, run_command_tool: Tool, store: MemoryStore
) -> None:
    result = DEFAULT_POLICY.check_pre_execution(run_command_tool, {"command": command}, store)
    assert result.action is GuardrailAction.ALLOW, (command, result.reason)
