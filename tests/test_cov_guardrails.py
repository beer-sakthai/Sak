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


def test_heredoc_unwrap_command_flag_and_unterminated_heredoc() -> None:
    # Quoted heredoc operator is preserved (1230 -> 1229)
    assert guardrails._strip_unquoted_heredocs("echo '<<EOF' | cat") == "echo '<<EOF' | cat"

    # Stage containing only '!' exhausts loop at 1306 -> 1313
    assert guardrails._unwrap_shell_group("!") is None

    # `command -p python3`: flag is neither `--` nor `-v`/`-V` (1400 -> 1395)
    assert guardrails._tokens_invoke_interpreter(["command", "-p", "python3"]) is True

    # Unterminated heredoc exhausts `while i < n` (1497 -> 1505)
    res = guardrails._check_heredoc_bodies("python3 <<EOF\nprint('hello')")
    assert res.action == GuardrailAction.ALLOW


def test_makefile_dd_bun_eval_and_list_safe_paths(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Makefile containing a regex-matched but non-sensitive path (1632 -> 1630)
    monkeypatch.chdir(tmp_path)
    makefile = tmp_path / "Makefile"
    makefile.write_text("all:\n\techo /workspace/safe_build_output.txt\n", encoding="utf-8")
    res_make = _check_command_string("make -f Makefile")
    assert res_make.action == GuardrailAction.ALLOW

    # Safe dd operands (1823 -> 1817)
    res_dd = _check_command_string("dd if=local_input.bin of=/workspace/output.bin")
    assert res_dd.action == GuardrailAction.ALLOW

    # bun eval script with regex-matched non-sensitive path (1986 -> 1984)
    res_bun = _check_command_string("bun eval 'console.log(\"/workspace/safe.txt\")'")
    assert res_bun.action == GuardrailAction.ALLOW

    # List containing only safe paths returns None (2280 -> 2292)
    assert guardrails._contains_sensitive_path(["safe_a.txt", "safe_b.txt"]) is None
