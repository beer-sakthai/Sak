"""Parser-level regressions for the shell structure scanner in ``agent/guardrails.py``.

Each case targets a branch the token checks depend on: quote and escape handling
inside substitutions, ``( ... )`` and ``{ ... }`` group unwrapping (including a
heredoc opened inside a group), heredoc delimiter quote removal, wrapper flags
that consume an argument before the interpreter, and wildcard paths that prefix
a critical root. Commands run through an external shell tool, where operators,
substitutions and heredocs are interpreted by a shell.
"""

from __future__ import annotations

import pytest

from sakthai.agent.guardrails import (
    DEFAULT_POLICY,
    GuardrailAction,
    _check_command_string,
    _is_sensitive_path,
    _unwrap_shell_group,
)
from sakthai.agent.tools import Tool
from sakthai.memory.store import MemoryStore

EXTERNAL = "shell__run_command"


def _tool(name: str) -> Tool:
    return Tool(name, "desc", {}, lambda _a, _s: "")


def _shell(command: str, tool: str = EXTERNAL) -> GuardrailAction:
    result = DEFAULT_POLICY.check_pre_execution(
        _tool(tool), {"command": command}, MemoryStore(":memory:")
    )
    return result.action


@pytest.fixture(autouse=True)
def _shell_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")


# --- group unwrapping: ( ... ) and { ... } ----------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "( cat /etc/shadow )",
        "{ cat /etc/shadow; }",
        "! cat /etc/shadow",
        "! ( cat /etc/shadow )",
        "{ echo hi; cat /etc/shadow; }",
        "( echo 'x)'; cat /etc/shadow )",
        '( echo "a)b"; cat ~/.ssh/id_rsa )',
        "( echo \\) ; cat /etc/shadow )",
        "( true | cat /etc/shadow )",
        "( true && ( cat /etc/shadow ) )",
        "{ true; ( cat /etc/shadow ); }",
        "echo ok | { cat /etc/shadow; }",
    ],
)
def test_sensitive_command_inside_group_is_denied(command: str) -> None:
    assert _shell(command) == GuardrailAction.DENY


@pytest.mark.parametrize(
    "command",
    [
        "( echo hi )",
        "{ echo hi; }",
        "( ls -la )",
        "( echo 'a)b' )",
    ],
)
def test_benign_group_is_allowed(command: str) -> None:
    assert _shell(command) == GuardrailAction.ALLOW


@pytest.mark.parametrize(
    ("stage", "inner"),
    [
        ("( echo a )", " echo a "),
        ("{ echo a; }", " echo a; "),
        ("! ( echo a )", " echo a "),
        ("(echo ')' ; cat x)", "echo ')' ; cat x"),
        ("(echo \\)) ", "echo \\)"),
    ],
)
def test_unwrap_shell_group_returns_inner_script(stage: str, inner: str) -> None:
    unwrapped = _unwrap_shell_group(stage)
    assert unwrapped is not None
    text, offset = unwrapped
    assert text == inner
    assert stage[offset : offset + len(text)] == inner


@pytest.mark.parametrize("stage", ["echo a", "{echo a}", "  "])
def test_unwrap_shell_group_ignores_non_groups(stage: str) -> None:
    assert _unwrap_shell_group(stage) is None


def test_unwrap_shell_group_unclosed_returns_remainder() -> None:
    # An unclosed group yields everything after its opener; the scanner checks that text.
    assert _unwrap_shell_group("{ echo a") == (" echo a", 1)


# --- heredocs opened inside a group --------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "( sh <<EOF\ncat /etc/shadow\nEOF\n)",
        "{ sh <<EOF\ncat /etc/shadow\nEOF\n}",
    ],
)
def test_interpreter_heredoc_opened_inside_group_is_scanned(command: str) -> None:
    assert _shell(command) == GuardrailAction.DENY


def test_non_interpreter_heredoc_inside_group_is_allowed() -> None:
    assert _shell("( cat <<EOF\nhello\nEOF\n)") == GuardrailAction.ALLOW


# --- heredoc delimiter quote removal ------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        'sh <<"E\\"OF"\ncat /etc/shadow\nE"OF\n',
        'sh <<"E\\\\X"\ncat /etc/shadow\nE\\X\n',
        "sh <<'E\"X'\ncat /etc/shadow\nE\"X\n",
        'sh <<E\\"X\ncat /etc/shadow\nE"X\n',
    ],
)
def test_quoted_heredoc_delimiters_still_scan_their_body(command: str) -> None:
    assert _shell(command) == GuardrailAction.DENY


# --- wrapper flags that consume an argument before the interpreter ------------


@pytest.mark.parametrize(
    "header",
    [
        "sudo -u root sh",
        "sudo -E sh",
        "doas -u root sh",
        "nice -n 5 sh",
        "nice --adjustment=5 sh",
        "timeout -s KILL 5 sh",
        "timeout -k 1 5 bash",
        "timeout --signal=KILL 5 sh",
        "ionice -c 3 sh",
        "stdbuf -o L sh",
        "pkexec --user root sh",
        "nsenter -t 1 sh",
        "unshare --map-user 0 sh",
        "env FOO=1 sh",
        "busybox sh",
        "exec sh",
        "uv run sh",
    ],
)
def test_interpreter_behind_wrapper_flags_scans_heredoc(header: str) -> None:
    assert _shell(f"{header} <<EOF\ncat /etc/shadow\nEOF\n") == GuardrailAction.DENY


@pytest.mark.parametrize(
    "command",
    [
        "echo hi <<EOF\nhello\nEOF\n",
        "command -v sh <<EOF\nhello\nEOF\n",
        "npm test <<EOF\nhello\nEOF\n",
    ],
)
def test_heredoc_to_non_interpreter_is_allowed(command: str) -> None:
    assert _shell(command) == GuardrailAction.ALLOW


# --- substitutions: quotes and escapes around $(...) ---------------------------


@pytest.mark.parametrize(
    "command",
    [
        'echo "\\"$(cat /etc/shadow)\\""',
        "echo '\\'; cat /etc/shadow",
        'echo "\\\\" ; cat /etc/shadow',
        'echo "$(echo ")"; cat /etc/shadow)"',
        "echo \\$(cat /etc/shadow)x",
    ],
)
def test_substitution_quoting_and_escapes_do_not_hide_sensitive_read(command: str) -> None:
    assert _shell(command) == GuardrailAction.DENY


def test_escaped_dollar_is_literal_and_allowed() -> None:
    assert _shell("echo \\$HOME") == GuardrailAction.ALLOW


# --- wildcard paths that prefix a critical root --------------------------------


@pytest.mark.parametrize("path", ["/et*/shadow", "/e?c/shadow", "/et[c]/shadow"])
def test_wildcard_path_expanding_to_critical_root_is_denied(path: str) -> None:
    assert _shell(f"cat {path}") == GuardrailAction.DENY


def test_wildcard_prefix_of_critical_root_is_sensitive() -> None:
    assert _is_sensitive_path("/et*", allow_local=True)


def test_relative_wildcard_path_is_allowed() -> None:
    assert _shell("cat notes*.txt") == GuardrailAction.ALLOW


# --- direct checker, for branches the policy wrapper does not reach -----------


def test_check_command_string_reports_malformed_shell() -> None:
    result = _check_command_string('echo "unterminated', shell_syntax=False)
    assert result.action == GuardrailAction.DENY
    assert result.reason == "Malformed shell command."
