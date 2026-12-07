"""Coverage-closing tests for remaining branches in ``sakthai.agent.guardrails``."""

from __future__ import annotations

import pytest

import sakthai.agent.guardrails as guardrails
from sakthai.agent.guardrails import DEFAULT_POLICY, GuardrailAction, _check_command_string
from sakthai.agent.tools import Tool
from sakthai.memory.store import MemoryStore


def _shell(command: str) -> GuardrailAction:
    tool = Tool("shell__run_command", "desc", {}, lambda _a, _s: "")
    store = MemoryStore(":memory:")
    try:
        return DEFAULT_POLICY.check_pre_execution(tool, {"command": command}, store).action
    finally:
        store.close()


def test_is_sensitive_path_wildcard_base_and_leading_wildcard() -> None:
    assert guardrails._is_sensitive_path("/etc/*") is True
    assert guardrails._is_sensitive_path("*.env", allow_local=False) is True


def test_shell_parser_escapes_delimiters_groups_and_interpreters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
    # Backslash escape and closing quote inside _is_unquoted_at -> lines 1082, 1085
    assert guardrails._is_unquoted_at('echo "a\\"b" ok', 13) is True
    assert guardrails._is_unquoted_at('echo "a\\"b" ok', 7) is False

    # `&&`, `&`, `|&`, and out-of-range pos fallback -> lines 1177-1182, 1202-1204, 1221
    cmd_and, _ = guardrails._extract_pipeline_for_span("echo a && echo b", 10)
    assert cmd_and.strip() == "echo b"
    cmd_bg, _ = guardrails._extract_pipeline_for_span("sleep 1 & echo hi", 10)
    assert cmd_bg.strip() == "echo hi"
    cmd_pipe_amp, _ = guardrails._extract_pipeline_for_span("cmd1 |& cmd2", 8)
    assert "cmd2" in cmd_pipe_amp
    fallback_line, fallback_pos = guardrails._extract_pipeline_for_span("echo hi", 999)
    assert fallback_line == "echo hi" and fallback_pos == 999

    # Pipeline negation `!` and nested subshell / brace groups -> lines 1293, 1340-1364
    assert _shell("! true | cat /etc/shadow") == GuardrailAction.DENY
    assert _shell("( (cat /etc/shadow) )") == GuardrailAction.DENY
    assert _shell("{ { cat /etc/shadow; }; }") == GuardrailAction.DENY
    assert _shell("{ ! cat /etc/shadow; }") == GuardrailAction.DENY

    # Redirection prefix before command, empty tokens after redir, `--` end-of-flags,
    # bun/deno eval, wrapper `--`, and unclosed quote ValueError -> lines 1382-1456
    assert guardrails._tokens_invoke_interpreter(["<", "in.txt", "sh"]) is True
    assert guardrails._tokens_invoke_interpreter(["<", "in.txt"]) is False
    assert guardrails._tokens_invoke_interpreter(["command", "--", "sh"]) is True
    assert guardrails._tokens_invoke_interpreter(["bun", "eval", "console.log(1)"]) is True
    assert guardrails._tokens_invoke_interpreter(["deno", "eval", "console.log(1)"]) is True
    assert guardrails._tokens_invoke_interpreter(["env", "--", "python3"]) is True
    assert guardrails._stage_invokes_interpreter("sh 'unclosed") is True


def test_chroot_sensitive_newroot_and_find_dash_f_flag() -> None:
    res_chroot = _check_command_string("chroot /etc /bin/true")
    assert res_chroot.action == GuardrailAction.DENY
    assert "chroot" in (res_chroot.reason or "")

    res_find = _check_command_string("find -f /etc -delete")
    assert res_find.action == GuardrailAction.DENY
