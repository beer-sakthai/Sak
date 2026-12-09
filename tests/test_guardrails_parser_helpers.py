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
