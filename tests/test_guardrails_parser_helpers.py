"""Exact-result tests for the shell scanner helpers in ``agent/guardrails.py``.

These pin the spans and tokens the scanner hands to the policy checks. They
exist because mutation testing (``make mutation``) left surviving mutants in
``_split_unquoted_pipes``, ``_unwrap_shell_group`` and ``_tokens_invoke_interpreter``:
flipping an escape length, a quote comparison or a start-of-command flag went
unnoticed. Each expected value below follows POSIX shell reading, not the
current implementation's output.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sakthai.agent.guardrails import (
    GuardrailAction,
    _check_nested_wrapper_commands,
    _check_transparent_wrapper,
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


_CTX = {"context_sensitive": True, "checked_makefiles": None, "current_make_dir": "."}


@pytest.mark.parametrize(
    "parts",
    [
        ["bash", "-c", "cat .env"],
        ["sh", "-xc", "cat .env"],
        ["bash", "-v", "-c", "cat .env"],
        ["bash", "-c", "cat .env", "extra"],
        ["eval", "cat .env"],
        ["eval", "cat", ".env"],
        ["exec", "cat .env"],
    ],
)
def test_nested_shell_and_eval_wrappers_deny_sensitive_reads(parts: list[str]) -> None:
    assert _check_nested_wrapper_commands(parts, **_CTX).action is GuardrailAction.DENY


@pytest.mark.parametrize(
    "parts",
    [
        ["-c", "cat .env"],  # no shell binary before the flag
        ["cat", "-c", "cat .env"],  # a non-shell binary is not a wrapper
        ["bash", "-c"],  # no script argument
        ["bash", "--c", "cat .env"],  # long options are not -c
        ["bash", "-c", "echo hi"],
        ["eval", "echo hi"],
    ],
)
def test_nested_shell_and_eval_wrappers_allow_non_matches(parts: list[str]) -> None:
    assert _check_nested_wrapper_commands(parts, **_CTX).action is GuardrailAction.ALLOW


@pytest.mark.parametrize(
    ("parts", "binary"),
    [
        (["python", "-c", "print(open('.env').read())"], "python"),
        (["python", "-v", "-c", "print(open('.env').read())"], "python"),
        (["python3", "-c", "print(open('.env').read())"], "python3"),
        (["node", "-e", "require('fs').readFileSync('.env')"], "node"),
        (["perl", "-e", "open(F,'.env')"], "perl"),
        (["python", "-pe", "open('.env')"], "python"),
        (["python", "-E", "open('.env')"], "python"),
        (["python", "-ce", "open('.env')"], "python"),
    ],
)
def test_interpreter_eval_flags_deny_sensitive_scripts_and_name_binary(
    parts: list[str], binary: str
) -> None:
    result = _check_nested_wrapper_commands(parts, **_CTX)
    assert result.action is GuardrailAction.DENY
    assert f"{binary!r} script targeting '.env'" in (result.reason or "")


@pytest.mark.parametrize(
    "parts",
    [
        ["python", "-c", "print(1)"],
        ["python", "-c"],  # no script argument
        ["python", "-m", "x"],  # -m is not an eval flag
        ["ls", "-c", "print(open('.env').read())"],  # not an interpreter
        ["ruby", "-r", "x"],
        ["python", "-c", "print(1)", ".env"],  # the .env is a trailing argument, not the script
    ],
)
def test_interpreter_eval_flags_allow_non_matches(parts: list[str]) -> None:
    assert _check_nested_wrapper_commands(parts, **_CTX).action is GuardrailAction.ALLOW


@pytest.mark.parametrize("parts", [["bash", "-c", "rm {}"], ["eval", "rm {}"]])
def test_nested_wrappers_pass_context_sensitive_to_placeholders(parts: list[str]) -> None:
    assert _check_nested_wrapper_commands(parts, **_CTX).action is GuardrailAction.DENY
    off = {**_CTX, "context_sensitive": False}
    assert _check_nested_wrapper_commands(parts, **off).action is GuardrailAction.ALLOW


@pytest.mark.parametrize(
    "parts",
    [["-v", "-c", "cat .env", "bash"], ["python", "--c", "open('.env')"]],
)
def test_nested_wrappers_ignore_non_shell_prefixes_and_long_options(parts: list[str]) -> None:
    assert _check_nested_wrapper_commands(parts, **_CTX).action is GuardrailAction.ALLOW


@pytest.mark.parametrize("flag", ["-r", "-p"])
def test_interpreter_eval_flags_include_r_and_p(flag: str) -> None:
    parts = ["python", flag, "open('.env')"]
    assert _check_nested_wrapper_commands(parts, **_CTX).action is GuardrailAction.DENY


@pytest.mark.xfail(
    strict=True,
    reason="Known gap: eval joins its arguments and re-parses them, but a multi-argument "
    "eval with a quoted command string skips the command-string scan.",
)
def test_eval_multi_argument_command_string_is_scanned() -> None:
    assert (
        _check_nested_wrapper_commands(["eval", "cat .env", "x"], **_CTX).action
        is GuardrailAction.DENY
    )


_TW_CTX = {"context_sensitive": True, "checked_makefiles": None, "current_make_dir": "."}


@pytest.mark.parametrize(
    ("parts", "i"),
    [
        (["npm", "run", "cat", ".env"], 0),
        (["uv", "run", "cat", ".env"], 0),
        (["uv", "exec", "cat", ".env"], 0),
        (["npm", "node", "cat", ".env"], 0),
        (["npx", "cat", ".env"], 0),
        (["sudo", "cat", ".env"], 0),
        (["sudo", "-u", "root", "cat", ".env"], 0),
        (["timeout", "5", "cat", ".env"], 0),
        (["timeout", "-s", "9", "5", "cat", ".env"], 0),
        (["timeout", "--signal=9", "5", "cat", ".env"], 0),
        (["timeout", "--", "-s", "cat", ".env"], 0),
        (["env", "A=1", "cat", ".env"], 0),
        (["env", "cat", ".env"], 0),
        (["nice", "-n", "5", "cat", ".env"], 0),
        (["busybox", "cat", ".env"], 0),
        (["chroot", "x", "cat", ".env"], 0),
    ],
)
def test_transparent_wrappers_deny_wrapped_sensitive_commands(parts: list[str], i: int) -> None:
    assert _check_transparent_wrapper(parts, i, **_TW_CTX).action is GuardrailAction.DENY


@pytest.mark.parametrize(
    ("parts", "i", "fragment"),
    [
        (["bun", "eval", "open('.env')"], 0, "'bun' eval script targeting '.env'"),
        (["deno", "eval", "open('.env')"], 0, "'deno' eval script targeting '.env'"),
        (["unshare", "--root=/etc", "ls"], 0, "'unshare --root' on '/etc'"),
        (["unshare", "--root", "/etc", "ls"], 0, "'unshare --root' on '/etc'"),
        (["chroot", "/etc", "ls"], 0, "'chroot' on '/etc'"),
    ],
)
def test_transparent_wrappers_name_the_blocked_target(
    parts: list[str], i: int, fragment: str
) -> None:
    result = _check_transparent_wrapper(parts, i, **_TW_CTX)
    assert result.action is GuardrailAction.DENY
    assert fragment in (result.reason or "")


@pytest.mark.parametrize(
    ("parts", "i"),
    [
        (["npm", "install", "cat", ".env"], 0),  # no run/eval/exec/node subcommand
        (["bun", "eval", "print(1)"], 0),
        (["npx", "cat", "x"], 0),
        (["sudo", "-u", "x", "ls"], 0),
        (["unshare", "--root", "x", "ls"], 0),
        (["env", "A=1"], 0),  # only assignments, no command left
        (["run", "npm", "cat", ".env"], 1),  # "run" before the wrapper is not a subcommand
    ],
)
def test_transparent_wrappers_allow_safe_or_unmatched_commands(parts: list[str], i: int) -> None:
    assert _check_transparent_wrapper(parts, i, **_TW_CTX).action is GuardrailAction.ALLOW


@pytest.mark.parametrize(
    ("parts", "fragment"),
    [
        (["unshare", "--root=/etc=x", "ls"], "'unshare --root' on '/etc=x'"),
        (["unshare", "--root=x=/etc", "ls"], "'unshare --root' on 'x=/etc'"),
        (["env", "-u", "cat", ".env"], "'cat' command on '.env'"),
    ],
)
def test_transparent_wrappers_split_flag_values_on_first_equals_only(
    parts: list[str], fragment: str
) -> None:
    result = _check_transparent_wrapper(parts, 0, **_TW_CTX)
    assert result.action is GuardrailAction.DENY
    assert fragment in (result.reason or "")


@pytest.mark.parametrize(
    "parts",
    [
        ["bun", "run", "open('.env')"],  # only "eval" carries a script to scan
        ["bun", "eval"],  # eval without a script
        ["unshare", "--root"],  # flag at the end, no value
        ["timeout"],
        ["chroot"],
        ["unshare", "-S=/etc", "ls"],  # -S is not a path flag
        ["unshare", "--root=.", "ls"],  # local paths are allowed
        ["unshare", "--root", ".", "ls"],
    ],
)
def test_transparent_wrappers_allow_edge_arguments(parts: list[str]) -> None:
    assert _check_transparent_wrapper(parts, 0, **_TW_CTX).action is GuardrailAction.ALLOW


def test_transparent_wrapper_forwards_context_sensitive_placeholders() -> None:
    parts = ["sudo", "rm", "{}"]
    assert _check_transparent_wrapper(parts, 0, **_TW_CTX).action is GuardrailAction.DENY
    off = {**_TW_CTX, "context_sensitive": False}
    assert _check_transparent_wrapper(parts, 0, **off).action is GuardrailAction.ALLOW


def test_transparent_wrapper_forwards_make_directory_to_make_check() -> None:
    denied = _check_transparent_wrapper(
        ["sudo", "make"], 0, **{**_TW_CTX, "current_make_dir": "/etc"}
    )
    assert denied.action is GuardrailAction.DENY
    assert "'make' command in sensitive directory '/etc'" in (denied.reason or "")


@pytest.mark.parametrize(
    ("text", "spans"),
    [
        ("a|b;c", [(0, 3), (4, 5)]),
        ("a||b;c", [(0, 1), (3, 4), (5, 6)]),
        ("a\\", [(0, 2)]),
        ("\\", [(0, 1)]),
        ("(;)", [(0, 3)]),
        ("a(b)c;d", [(0, 5), (6, 7)]),
        ("()", [(0, 2)]),
        ("{a}", [(0, 3)]),
        ("{ }", [(0, 3)]),
        ("{}", [(0, 2)]),
        ("a{ b; }c;d", [(0, 4), (5, 8), (9, 10)]),
        ("!a; b", [(0, 2), (3, 5)]),
        ("a ! b; c", [(0, 5), (6, 8)]),
        ("! ! x; y", [(0, 5), (6, 8)]),
        ("a'b;c'd;e", [(0, 7), (8, 9)]),
        ('a"b;c"d;e', [(0, 7), (8, 9)]),
        ("echo $(a; b); c", [(0, 12), (13, 15)]),
        ("a\n;b", [(0, 2), (3, 4)]),
        ("x={ a; }; y", [(0, 5), (6, 8), (9, 11)]),
        ("(a){ b; }; c", [(0, 6), (7, 9), (10, 12)]),
        ("if true; then a; fi", [(0, 7), (8, 15), (16, 19)]),
    ],
)
def test_split_top_level_statements_more_quoting_and_group_cases(
    text: str, spans: list[tuple[int, int]]
) -> None:
    assert _split_top_level_statements(text) == spans


_MAKE_DENY_RECIPE = "all:\n\trm /etc\n"
_MAKE_PLACEHOLDER_RECIPE = "all:\n\trm {}\n"


def _make_proj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recipe: str) -> str:
    """chdir into an empty tmp dir and create ``proj/Makefile``; return its abs path."""
    monkeypatch.chdir(tmp_path)
    sub = tmp_path / "proj"
    sub.mkdir()
    (sub / "Makefile").write_text(recipe, encoding="utf-8")
    return os.path.abspath(sub / "Makefile")


@pytest.mark.parametrize(
    "parts",
    [
        ["make", "-C", "proj"],
        ["bash", "-c", "make -C proj"],
        ["sh", "-xc", "make -C proj"],
        ["eval", "make -C proj"],
        ["exec", "make -C proj"],
    ],
)
def test_nested_wrappers_skip_already_checked_makefiles(
    parts: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    abs_mk = _make_proj(tmp_path, monkeypatch, _MAKE_DENY_RECIPE)
    # A makefile already in the checked set is skipped wholesale...
    checked = {**_CTX, "checked_makefiles": {abs_mk}}
    assert _check_nested_wrapper_commands(parts, **checked).action is GuardrailAction.ALLOW
    # ...while the same invocation without the seed scans the recipe and denies.
    assert _check_nested_wrapper_commands(parts, **_CTX).action is GuardrailAction.DENY


@pytest.mark.parametrize(
    "parts",
    [["bash", "-c", "make x"], ["sh", "-xc", "make x"], ["eval", "make x"]],
)
def test_nested_wrappers_forward_current_make_dir(
    parts: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The 'make' runs inside the wrapper script, so only the forwarded
    # current_make_dir can put it in a sensitive directory.  cwd has no
    # Makefile, so a forwarded "." would be allowed instead.
    monkeypatch.chdir(tmp_path)
    ctx = {**_CTX, "current_make_dir": "/etc"}
    res = _check_nested_wrapper_commands(parts, **ctx)
    assert res.action is GuardrailAction.DENY
    assert "'make' command in sensitive directory '/etc'" in (res.reason or "")


def test_make_branch_forwards_context_sensitive_to_recipes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_proj(tmp_path, monkeypatch, _MAKE_PLACEHOLDER_RECIPE)
    parts = ["make", "-C", "proj"]
    # With context_sensitive the '{}' placeholder in the recipe is a sensitive target.
    assert _check_nested_wrapper_commands(parts, **_CTX).action is GuardrailAction.DENY
    off = {**_CTX, "context_sensitive": False}
    assert _check_nested_wrapper_commands(parts, **off).action is GuardrailAction.ALLOW


def test_transparent_wrapper_skips_already_checked_makefiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    abs_mk = _make_proj(tmp_path, monkeypatch, _MAKE_DENY_RECIPE)
    parts = ["sudo", "make", "-C", "proj"]
    checked = {**_TW_CTX, "checked_makefiles": {abs_mk}}
    assert _check_transparent_wrapper(parts, 0, **checked).action is GuardrailAction.ALLOW
    assert _check_transparent_wrapper(parts, 0, **_TW_CTX).action is GuardrailAction.DENY


@pytest.mark.parametrize(
    "parts",
    [
        ["npm"],  # subcommand wrapper with no tokens after it
        ["npm", "cat", ".env", "-u"],  # trailing flag: still no run/eval/exec/node
        ["timeout", "--", "cat", ".env"],  # '--' ends flag parsing; 'cat' is the duration
        ["env", "A=>/etc", "ls"],  # assignment-looking token is skipped, not a redirect
        ["timeout", "cat", ".env"],  # first non-flag token is the duration
        ["timeout", "-s", "9", "cat", ".env"],  # flag value consumed, 'cat' is the duration
        ["chroot", "-x", "cat", ".env"],  # flag, then the NEWROOT token is 'cat'
        ["chroot", ".", "ls"],  # local NEWROOT is allowed
    ],
)
def test_transparent_wrappers_allow_wrapper_edge_arguments(parts: list[str]) -> None:
    assert _check_transparent_wrapper(parts, 0, **_TW_CTX).action is GuardrailAction.ALLOW
