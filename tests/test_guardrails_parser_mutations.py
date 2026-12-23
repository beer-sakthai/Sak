"""Mutation-hardening tests for shell parser seams in ``agent/guardrails.py``.

Targets the three parser helpers tracked in ``PLAN.md``:

- ``_split_unquoted_pipes``
- ``_unwrap_shell_group``
- ``_tokens_invoke_interpreter``

Each test case pins exact span offsets, boolean outcomes, or end-to-end
``DEFAULT_POLICY.check_pre_execution`` decisions so off-by-one indices,
quote/escape toggles, operator precedence flips, and wrapper-stripping
regressions fail deterministically.
"""

from __future__ import annotations

import pytest

from sakthai.agent.guardrails import (
    DEFAULT_POLICY,
    GuardrailAction,
    _split_unquoted_pipes,
    _tokens_invoke_interpreter,
    _unwrap_shell_group,
)
from sakthai.agent.tools import Tool
from sakthai.memory.store import MemoryStore


@pytest.fixture
def run_command_tool() -> Tool:
    return Tool("run_command", "desc", {}, lambda _a, _s: "")


# ---------------------------------------------------------------------------
# _split_unquoted_pipes
# ---------------------------------------------------------------------------


class TestSplitUnquotedPipesMutations:
    """Exact-span tests killing mutants in ``_split_unquoted_pipes``."""

    @pytest.mark.parametrize(
        ("pipeline", "expected_spans"),
        [
            # Empty, whitespace-only, and single-stage inputs
            ("", [(0, 0)]),
            ("   ", [(0, 3)]),
            ("\t", [(0, 1)]),
            ("echo hi", [(0, 7)]),
            # Leading, trailing, and consecutive pipes
            ("| a", [(0, 0), (1, 3)]),
            ("|>", [(0, 0), (1, 2)]),  # i == 0 must not read pipeline[-1] == ">"
            ("a |", [(0, 2), (3, 3)]),
            ("a |&", [(0, 2), (4, 4)]),
            ("a | | b", [(0, 2), (3, 4), (5, 7)]),
            # Top-level || splits at each '|' (higher-level statement split precedes pipe split)
            ("a || b", [(0, 2), (3, 3), (4, 6)]),
            # |& vs | vs '| &' spacing and off-by-one slice bounds
            ("a |&b", [(0, 2), (4, 5)]),
            ("a |b", [(0, 2), (3, 4)]),
            ("a | &b", [(0, 2), (3, 6)]),
            # Clobber redirect >| is NOT a pipe, while following | IS a pipe
            ("a >| b", [(0, 6)]),
            ("a >| b | c", [(0, 7), (8, 10)]),
            # Backslash escaping outside quotes and inside double vs single quotes
            ("a\\", [(0, 2)]),
            ("\\", [(0, 1)]),
            ("a \\| b | c", [(0, 7), (8, 10)]),
            ('echo "a\\"|b" | c', [(0, 13), (14, 16)]),
            ('echo "a\\\\" | b', [(0, 11), (12, 14)]),
            ("echo 'a\\' | b", [(0, 10), (11, 13)]),
            # Escaped token clears at_cmd_start so following '{' is not a brace group
            ("\\a { b | c; }", [(0, 7), (8, 13)]),
            # Double and single quote nesting / mismatch and unclosed quotes
            ('echo "x|y" | z', [(0, 11), (12, 14)]),
            ('echo "a\'b|c" | d', [(0, 13), (14, 16)]),
            ("echo 'a\"b|c' | d", [(0, 13), (14, 16)]),
            ('echo "unclosed | pipe', [(0, 21)]),
            ("echo 'unclosed | pipe", [(0, 21)]),
            # Opening quote clears at_cmd_start so following '{' is not a brace group
            ("'' { a | b; }", [(0, 7), (8, 13)]),
            ('"" { a | b; }', [(0, 7), (8, 13)]),
            # Pipe / |& resets at_cmd_start so following '{' opens a brace group
            ("a | { b | c; }", [(0, 2), (3, 14)]),
            ("a |& { b | c; }", [(0, 2), (4, 15)]),
            # Leading whitespace preserves at_cmd_start
            ("   { a | b; }", [(0, 13)]),
            ("\t{ a | b; }", [(0, 11)]),
        ],
    )
    def test_exact_spans_quotes_escapes_and_pipes(
        self, pipeline: str, expected_spans: list[tuple[int, int]]
    ) -> None:
        assert _split_unquoted_pipes(pipeline) == expected_spans

    @pytest.mark.parametrize(
        ("pipeline", "expected_spans"),
        [
            # Nested parens and braces keep inner pipes intact
            ("((a | b) | c) | d", [(0, 14), (15, 17)]),
            ("{ { a | b; }; } | c", [(0, 16), (17, 19)]),
            # '(' sets at_cmd_start=True -> '{' opens brace group that survives ')'
            ("a({ b; ) | d", [(0, 12)]),
            # ')' sets at_cmd_start=False -> following '{' is NOT a brace group
            ("(a) { b | c; }", [(0, 8), (9, 14)]),
            # Unmatched ')' does not underflow paren_depth below 0
            (") | b", [(0, 2), (3, 5)]),
            (") { a | b; }", [(0, 6), (7, 12)]),
            # '}' sets at_cmd_start=False -> following '{' is NOT a brace group
            ("{ a; } { b | c; }", [(0, 11), (12, 17)]),
            # Unmatched '}' does not underflow brace_depth below 0
            ("} | b", [(0, 2), (3, 5)]),
            # '{' not at command start does not open a brace group
            ("echo { a | b; }", [(0, 9), (10, 15)]),
            # '{' followed by tab, semicolon, newline, or EOF
            ("{\ta | b; } | c", [(0, 11), (12, 14)]),
            ("{;a | b; } | c", [(0, 11), (12, 14)]),
            ("{\na | b; } | c", [(0, 11), (12, 14)]),
            ("{", [(0, 1)]),
            # ';' and '&&' and '||' reset at_cmd_start with exact stride (1 vs 2)
            ("a; { b | c; }", [(0, 13)]),
            ("a;{ b | c; }", [(0, 12)]),
            ("a && { b | c; }", [(0, 15)]),
            ("a &&{ b | c; }", [(0, 14)]),
            ("(a || { b; ) | c", [(0, 16)]),
            ("(a ||{ b; ) | c", [(0, 15)]),
            ("(a && { b; ) | c", [(0, 16)]),
            # Single '&' resets at_cmd_start only when not part of redirect (>&, <&, |&, &>)
            ("a & { b | c; }", [(0, 14)]),
            ("& { b | c; }", [(0, 12)]),
            ("a >& { b | c; }", [(0, 9), (10, 15)]),
            ("a <& { b | c; }", [(0, 9), (10, 15)]),
            ("a &> { b | c; }", [(0, 9), (10, 15)]),
            ("(a |& { b; ) | c", [(0, 13), (14, 16)]),
            # '!' resets at_cmd_start only at command start and followed by space/tab/EOF
            ("! { a | b; }", [(0, 12)]),
            ("!\t{ a | b; }", [(0, 12)]),
            ("!{ a | b; }", [(0, 5), (6, 11)]),
            ("a ! { b | c; }", [(0, 8), (9, 14)]),
            ("!", [(0, 1)]),
            ("a; !", [(0, 4)]),
        ],
    )
    def test_exact_spans_groups_and_operators(
        self, pipeline: str, expected_spans: list[tuple[int, int]]
    ) -> None:
        assert _split_unquoted_pipes(pipeline) == expected_spans


# ---------------------------------------------------------------------------
# _unwrap_shell_group
# ---------------------------------------------------------------------------


class TestUnwrapShellGroupMutations:
    """Exact ``(inner, offset)`` tests killing mutants in ``_unwrap_shell_group``."""

    @pytest.mark.parametrize(
        ("stage", "expected"),
        [
            # Non-groups and empty/bang-only stages
            ("", None),
            ("   \t  ", None),
            ("!", None),
            ("!   ", None),
            ("! !", None),
            ("echo hi", None),
            ("!(ls)", None),
            ("!{ ls; }", None),
            ("{ls; }", None),
            ("{}", None),
            # Leading spaces, tabs, and chained '!' prefixes
            ("\t(a)", ("a", 2)),
            ("  (a)", ("a", 3)),
            ("! ! (a)", ("a", 5)),
            ("!\t(a)", ("a", 3)),
            ("! { a; }", (" a; ", 3)),
            # Empty and boundary group openings
            ("(", ("", 1)),
            ("()", ("", 1)),
            ("{", ("", 1)),
            ("{\ta; }", ("\ta; ", 1)),
            ("{;a; }", (";a; ", 1)),
            ("{\na; }", ("\na; ", 1)),
            # Trailing content after closing delimiter is excluded from inner slice
            ("(a) && b", ("a", 1)),
            ("{ a; } | b", (" a; ", 1)),
            # Escapes and quoting inside groups
            ('(echo ")") trailing', ('echo ")"', 1)),
            ("(echo ')') trailing", ("echo ')'", 1)),
            ('(echo "\'") trailing', ('echo "\'"', 1)),
            ("(echo '\"') trailing", ("echo '\"'", 1)),
            ('("a\\")b") trailing', ('"a\\")b"', 1)),
            ('("a\\\\") trailing', ('"a\\\\"', 1)),
            ("('a\\') trailing", ("'a\\'", 1)),
            ("(echo 'unclosed)", ("echo 'unclosed)", 1)),
            # Backslash and quotes clear at_cmd_start so '{' does not open brace group
            ("(\\a { b; ) trailing", ("\\a { b; ", 1)),
            ("('' { b; ) trailing", ("'' { b; ", 1)),
            ('("" { b; ) trailing', ('"" { b; ', 1)),
        ],
    )
    def test_prefix_delimiters_quotes_and_escapes(
        self, stage: str, expected: tuple[str, int] | None
    ) -> None:
        assert _unwrap_shell_group(stage) == expected

    @pytest.mark.parametrize(
        ("stage", "expected"),
        [
            # Nested groups and crossed/unbalanced delimiters
            ("( (a) ) trailing", (" (a) ", 1)),
            ("{ { a; }; } trailing", (" { a; }; ", 1)),
            ("({ a; }) trailing", ("{ a; }", 1)),
            ("{ (a); } trailing", (" (a); ", 1)),
            # Closing outer delimiter while inner opposite delimiter is still open must NOT return
            ("({ a; ) trailing", ("{ a; ) trailing", 1)),
            ("{ (a } trailing", (" (a } trailing", 1)),
            # Unmatched opposite closing delimiter must NOT underflow depth
            ("{ a ) ; } trailing", (" a ) ; ", 1)),
            ("( a } ) trailing", (" a } ", 1)),
            # at_cmd_start transitions on '(', ')', '{', '}'
            ("(a({ b; ) ) trailing", ("a({ b; ) ) trailing", 1)),
            ("((a) { b; ) trailing", ("(a) { b; ", 1)),
            ("( { { a; } ) trailing", (" { { a; } ) trailing", 1)),
            ("( { a; } { b; ) trailing", (" { a; } { b; ", 1)),
            # Operators with exact stride and at_cmd_start transitions
            ("(a;{ b; ) trailing", ("a;{ b; ) trailing", 1)),
            ("(a&&{ b; ) trailing", ("a&&{ b; ) trailing", 1)),
            ("(a||{ b; ) trailing", ("a||{ b; ) trailing", 1)),
            ("(a|&{ b; ) trailing", ("a|&{ b; ) trailing", 1)),
            ("(a|{ b; ) trailing", ("a|{ b; ) trailing", 1)),
            ("(a>|{ b; ) trailing", ("a>|{ b; ", 1)),
            ("(a&{ b; ) trailing", ("a&{ b; ) trailing", 1)),
            ("(a>&{ b; ) trailing", ("a>&{ b; ", 1)),
            ("(a<&{ b; ) trailing", ("a<&{ b; ", 1)),
            ("(a&>{ b; ) trailing", ("a&>{ b; ", 1)),
            ("(! { b; ) trailing", ("! { b; ) trailing", 1)),
            ("(!\t{ b; ) trailing", ("!\t{ b; ) trailing", 1)),
            ("(!{ b; ) trailing", ("!{ b; ", 1)),
            ("(a ! { b; ) trailing", ("a ! { b; ", 1)),
            ("(!", ("!", 1)),
            ("( \t{ b; ) trailing", (" \t{ b; ) trailing", 1)),
        ],
    )
    def test_nested_groups_unbalanced_and_operators(
        self, stage: str, expected: tuple[str, int] | None
    ) -> None:
        assert _unwrap_shell_group(stage) == expected


# ---------------------------------------------------------------------------
# _tokens_invoke_interpreter
# ---------------------------------------------------------------------------


class TestTokensInvokeInterpreterMutations:
    """Boolean decision tests killing mutants in ``_tokens_invoke_interpreter``."""

    @pytest.mark.parametrize(
        ("tokens", "expected"),
        [
            # Empty and assignment-only token lists
            ([], False),
            (["FOO=bar", "BAZ=qux"], False),
            (["FOO=bar", "BAZ=qux", "python", "-c", "1"], True),
            (["-e=1", "python"], False),
            # Leading redirections: separate target vs attached target vs dangling
            (["<", "in.txt", "python"], True),
            ([">", "out.txt", "python"], True),
            (["2>", "err.txt", "python"], True),
            (["<in.txt", "python"], True),
            ([">out.txt", "python"], True),
            ([">", "python", "ls"], False),  # 'python' is redirect target, not command
            ([">"], False),
            (["A=1", "2>&1", ">", "out", "python3"], True),
            # Path-qualified & versioned interpreters
            (["/usr/bin/python3.12", "-c", "print(1)"], True),
            (["/bin/sh", "-c", "id"], True),
            (["/bin/bash", "-xc", "id"], True),
            (["/usr/bin/zsh", "-c", "id"], True),
            (["/usr/local/bin/node", "-e", "1"], True),
            (["perl", "-e", "1"], True),
            (["ruby", "-e", "1"], True),
            (["php", "-r", "1"], True),
            (["awk", "{print}"], True),
            # Non-interpreter lookalikes
            (["pythonista"], False),
            (["mypython"], False),
            (["python3.12a"], False),
            (["node_exporter"], False),
            (["shellcheck"], False),
            (["bashful"], False),
            (["echo", "python3"], False),
        ],
    )
    def test_assignments_redirections_and_binaries(self, tokens: list[str], expected: bool) -> None:
        assert _tokens_invoke_interpreter(tokens) is expected

    @pytest.mark.parametrize(
        "keyword",
        ["eval", "exec", "!", "if", "then", "elif", "else", "do", "while", "until"],
    )
    def test_shell_keyword_prefixes(self, keyword: str) -> None:
        assert _tokens_invoke_interpreter([keyword, "python"]) is True
        assert _tokens_invoke_interpreter([keyword, "ls"]) is False
        assert _tokens_invoke_interpreter([keyword]) is False

    @pytest.mark.parametrize(
        ("tokens", "expected"),
        [
            # Chained keywords
            (["if", "!", "exec", "python"], True),
            (["if", "!", "exec", "ls"], False),
            # 'command' and 'time' flag handling
            (["command"], False),
            (["command", "ls"], False),
            (["command", "-p", "python"], True),
            (["command", "-v", "python"], False),
            (["command", "-V", "python"], False),
            (["command", "-pv", "python"], False),
            (["command", "-pV", "python"], False),
            (["command", "--", "python"], True),
            (["command", "-p", "--", "python"], True),
            (["command", "--", "-v", "python"], False),
            (["time", "python"], True),
            (["time", "-p", "python"], True),
            (["time", "-v", "python"], True),  # -v/-V early-return applies only to 'command'
            (["time", "-V", "python"], True),
            (["time", "--", "python"], True),
            (["time", "--", "-v", "python"], False),
            (["time", "ls"], False),
        ],
    )
    def test_command_time_and_chained_keywords(self, tokens: list[str], expected: bool) -> None:
        assert _tokens_invoke_interpreter(tokens) is expected

    @pytest.mark.parametrize(
        ("tokens", "expected"),
        [
            # Transparent wrappers without subcommands
            (["nohup", "python", "-c", "1"], True),
            (["nohup", "ls"], False),
            (["/usr/bin/env", "FOO=1", "/usr/bin/python3.12", "-c", "1"], True),
            (["env", "FOO=1", "BAR=2", "python"], True),
            (["env", "-i", "FOO=1", "python"], True),
            (["env", "A=1", "-x=1", "python"], True),  # env takes any leading X=Y as an assignment
            (["env", "FOO=1"], False),
            # Wrapper flags, '--', and _WRAPPER_ARG_FLAGS
            (["sudo", "--", "python"], True),
            (["sudo", "--", "-u", "python"], False),
            (["sudo", "-u", "root", "python"], True),
            (["sudo", "-u", "python", "ls"], False),  # 'python' is -u argument
            (["sudo", "-u=root", "python"], True),
            (["nice", "--adjustment=5", "python"], True),  # '=' flag must NOT consume next token
            (["sudo", "-n", "python"], True),  # '-n' takes an arg for nice, NOT sudo
            (["sudo", "-u"], False),
            # timeout and chroot positional arg skipping
            (["timeout", "10", "python"], True),
            (["timeout", "python", "ls"], False),  # 'python' is duration
            (["timeout", "-s", "9", "10", "python"], True),
            (["timeout", "-s", "9", "python", "ls"], False),
            (["timeout", "--", "10", "python"], True),
            (["timeout", "--", "-5", "python"], False),  # leading '-' is not skipped as duration
            (["timeout"], False),
            (["timeout", "10"], False),
            (["chroot", "/mnt", "python"], True),
            (["chroot", "python", "ls"], False),  # 'python' is NEWROOT
            (["chroot", "--", "-x", "python"], False),
            (["chroot"], False),
            # Subcommand wrappers (uv, npm, bun, deno)
            (["uv", "run", "python"], True),
            (["uv", "run", "ls"], False),
            (["uv", "--directory", "/tmp", "run", "python"], True),
            (["uv", "exec", "python"], True),
            (["npm", "exec", "python"], True),
            (["npm", "node", "python"], True),
            (["npm", "node", "ls"], False),
            (["npm", "eval", "python"], True),
            (["npm", "eval", "ls"], False),  # eval short-circuit is only for bun/deno
            (["bun", "eval", "console.log(1)"], True),
            (["deno", "eval", "console.log(1)"], True),
            (["bun", "run", "ls"], False),
            (["deno", "run", "ls"], True),  # deno is itself in _INTERPRETER_BINARIES
            (["npm", "install", "python"], False),
            (["uv"], False),
        ],
    )
    def test_transparent_and_subcommand_wrappers(self, tokens: list[str], expected: bool) -> None:
        assert _tokens_invoke_interpreter(tokens) is expected


# ---------------------------------------------------------------------------
# End-to-end DEFAULT_POLICY.check_pre_execution assertions
# ---------------------------------------------------------------------------


class TestDefaultPolicyParserEndToEnd:
    """End-to-end ``DEFAULT_POLICY.check_pre_execution`` checks across parser seams."""

    @pytest.mark.parametrize(
        "command",
        [
            # Heredoc piped to path-qualified/versioned interpreter via wrappers and groups
            "cat <<EOF | /usr/bin/python3.12 -\nopen('/etc/passwd').read()\nEOF",
            "cat <<EOF | env FOO=1 /usr/bin/python3.12 -\nopen('.env').read()\nEOF",
            "cat <<EOF | nohup sh\ncat /etc/passwd\nEOF",
            "cat <<EOF | time -- bash\ncat /etc/passwd\nEOF",
            "cat <<EOF | command python3 -\nopen('/etc/shadow').read()\nEOF",
            "cat <<EOF | (exec python3 -)\nopen('/etc/passwd').read()\nEOF",
            "cat <<EOF | { env A=1 perl -; }\nopen(F, '/etc/passwd');\nEOF",
            # Direct interpreter eval flags with wrappers
            "env FOO=bar /usr/bin/python3.12 -c \"open('/etc/passwd').read()\"",
            "nohup node -e \"require('fs').readFileSync('.env')\"",
            "timeout 5 ruby -e \"File.read('/etc/passwd')\"",
            "exec php -r \"file_get_contents('/etc/passwd');\"",
            "awk '{print}' /etc/passwd",
        ],
    )
    def test_default_policy_denies_sensitive_interpreter_pipelines(
        self,
        command: str,
        run_command_tool: Tool,
        store: MemoryStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
        result = DEFAULT_POLICY.check_pre_execution(run_command_tool, {"command": command}, store)
        assert result.action is GuardrailAction.DENY

    @pytest.mark.parametrize(
        "command",
        [
            "echo 'safe | text' | wc -l",
            "command -v python3",
            "echo ok || echo fallback",
            "(echo hello) | tr a-z A-Z",
            "{ echo one; echo two; } | wc -l",
            "FOO=bar env echo hello",
            "pythonista --version",
        ],
    )
    def test_default_policy_allows_safe_commands_and_lookalikes(
        self,
        command: str,
        run_command_tool: Tool,
        store: MemoryStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
        result = DEFAULT_POLICY.check_pre_execution(run_command_tool, {"command": command}, store)
        assert result.action is GuardrailAction.ALLOW
