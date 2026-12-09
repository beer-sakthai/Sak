"""Exact-result tests for the shell scanner helpers in ``agent/guardrails.py``.

These pin the spans and tokens the scanner hands to the policy checks. They
exist because mutation testing (``make mutation``) left surviving mutants in
``_split_unquoted_pipes``, ``_unwrap_shell_group`` and ``_tokens_invoke_interpreter``:
flipping an escape length, a quote comparison or a start-of-command flag went
unnoticed. Each expected value below follows POSIX shell reading, not the
current implementation's output.
"""

from __future__ import annotations

import pytest

from sakthai.agent.guardrails import (
    _split_top_level_statements,
    _split_unquoted_pipes,
    _tokens_invoke_interpreter,
    _unwrap_shell_group,
)


def _stages(pipeline: str) -> list[str]:
    return [pipeline[a:b] for a, b in _split_unquoted_pipes(pipeline)]


@pytest.mark.parametrize(
    ("pipeline", "expected"),
    [
        ("a | b", ["a ", " b"]),
        ("a |& b", ["a ", " b"]),
        ("a && b | c", ["a && b ", " c"]),
        ("a >| b", ["a >| b"]),
        ("a \\| b", ["a \\| b"]),
        ("a\\b|c", ["a\\b", "c"]),
        ("'a\\' | b", ["'a\\' ", " b"]),
        ("echo 'x|y' | z", ["echo 'x|y' ", " z"]),
        ("(a | b) | c", ["(a | b) ", " c"]),
        ("{ a | b; } | c", ["{ a | b; } ", " c"]),
    ],
)
def test_split_unquoted_pipes_exact_stages(pipeline: str, expected: list[str]) -> None:
    assert _stages(pipeline) == expected


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        ("(ls -l)", ("ls -l", 1)),
        ("{ ls; }", (" ls; ", 1)),
        ("! (ls)", ("ls", 3)),
        ("( (a) )", (" (a) ", 1)),
        ("(a \\) b)", ("a \\) b", 1)),
        ("(echo ')')", ("echo ')'", 1)),
        ("(ls", ("ls", 1)),
        ("ls", None),
        ("{ls; }", None),
    ],
)
def test_unwrap_shell_group_exact_inner_and_offset(
    stage: str, expected: tuple[str, int] | None
) -> None:
    assert _unwrap_shell_group(stage) == expected


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [
        (["python", "-c", "x"], True),
        (["FOO=1", "python"], True),
        (["ls"], False),
        (["ls", "python"], False),
        (["FOO=1"], False),
        (["-x=1", "python"], False),
        (["eval", "python"], True),
        (["command", "python"], True),
        (["command", "-v", "python"], False),
        (["x=1", "command", "-V", "python"], False),
        (["time", "--", "python"], True),
    ],
)
def test_tokens_invoke_interpreter_exact(tokens: list[str], expected: bool) -> None:
    assert _tokens_invoke_interpreter(tokens) is expected


@pytest.mark.parametrize(
    ("text", "spans"),
    [
        ("a;b", [(0, 1), (2, 3)]),
        ("a;", [(0, 1), (2, 2)]),
        ("", [(0, 0)]),
        ("a && b", [(0, 2), (4, 6)]),
        ("a || b", [(0, 2), (4, 6)]),
        ("a & b", [(0, 2), (3, 5)]),
        ("a&b", [(0, 1), (2, 3)]),
        ("a >& b", [(0, 6)]),
        ("a &> b", [(0, 6)]),
        ("a |& b", [(0, 6)]),
        ("a | b", [(0, 5)]),
        ("a >| b", [(0, 6)]),
        ("a 2>&1; b", [(0, 6), (7, 9)]),
        ("(a; b); c", [(0, 6), (7, 9)]),
        ("'a;b'; c", [(0, 5), (6, 8)]),
        ('"a\\";b"', [(0, 7)]),
        ("'a\\';b", [(0, 4), (5, 6)]),
        ("a\\;;b", [(0, 3), (4, 5)]),
        ("echo {a;b}", [(0, 7), (8, 10)]),
        ("echo; { a; }", [(0, 4), (5, 12)]),
    ],
)
def test_split_top_level_statements_exact_spans(text: str, spans: list[tuple[int, int]]) -> None:
    assert _split_top_level_statements(text) == spans


@pytest.mark.parametrize(
    ("text", "spans"),
    [
        ("! { a; }; b", [(0, 8), (9, 11)]),
        ("!{ a; }; b", [(0, 4), (5, 7), (8, 10)]),
        ("a; !", [(0, 1), (2, 4)]),
        ("a | { b; }; c", [(0, 10), (11, 13)]),
        ("a >| { b; }; c", [(0, 8), (9, 11), (12, 14)]),
        ("a |& { b; }; c", [(0, 11), (12, 14)]),
        ("a |&;b", [(0, 4), (5, 6)]),
        ("{ { a; }; b; }; c", [(0, 14), (15, 17)]),
        ("(a (b); c) ; d", [(0, 11), (12, 14)]),
        ("a); b", [(0, 2), (3, 5)]),
        ("'a';b", [(0, 3), (4, 5)]),
        ("aX;b", [(0, 2), (3, 4)]),
        ("aX&b", [(0, 2), (3, 4)]),
        ("a>&b", [(0, 4)]),
        ("& b", [(0, 3)]),
        ("X { a;b}", [(0, 5), (6, 8)]),
        ("a;b;c", [(0, 1), (2, 3), (4, 5)]),
    ],
)
def test_split_top_level_statements_boundary_cases(text: str, spans: list[tuple[int, int]]) -> None:
    assert _split_top_level_statements(text) == spans


@pytest.mark.parametrize(
    ("text", "spans"),
    [
        ("\\x{ a; }; b", [(0, 5), (6, 8), (9, 11)]),
        ("'x'{ a; }; b", [(0, 6), (7, 9), (10, 12)]),
        ("(a) { b; }; c", [(0, 7), (8, 10), (11, 13)]),
        ("{ a; } { b; }; c", [(0, 10), (11, 13), (14, 16)]),
        ("'' ; x", [(0, 3), (4, 6)]),
        ("| { a; }; b>", [(0, 8), (9, 12)]),
    ],
)
def test_split_top_level_statements_state_after_escape_quote_and_group(
    text: str, spans: list[tuple[int, int]]
) -> None:
    assert _split_top_level_statements(text) == spans


def test_split_top_level_statements_group_opened_inside_parens_persists() -> None:
    # A brace group opened inside parentheses stays open after the ")", so the
    # ";" after it is not a top-level delimiter.
    assert _split_top_level_statements("( { a; ) ; b }") == [(0, 14)]
