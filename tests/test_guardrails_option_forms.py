"""The guardrail must read ``bash``, ``make`` and ``env`` options the way those programs do.

Each blocked command below once ran because only its plainest spelling was recognized.
"""

from __future__ import annotations

import shlex
from pathlib import Path

import pytest

from sakthai.agent import guardrails as g
from sakthai.agent.guardrails import DEFAULT_POLICY, GuardrailAction, GuardrailResult
from sakthai.agent.tools import Tool
from sakthai.memory.store import MemoryStore

ALLOW, DENY = GuardrailAction.ALLOW, GuardrailAction.DENY
_HEREDOC = "<<E\nopen('/etc/shadow')\nE"


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SAKTHAI_SHELL_ALLOW", "1")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a" / "b").mkdir(parents=True)
    bad = "all:\n\trm -rf .\n"
    (tmp_path / "evil.mk").write_text(bad, encoding="utf-8")
    (tmp_path / "ok.mk").write_text("all:\n\techo hi\n", encoding="utf-8")
    (tmp_path / "a" / "b" / "Makefile").write_text(bad, encoding="utf-8")
    return tmp_path


def _decide(command: str, tool: str = "run_command") -> GuardrailAction:
    result = DEFAULT_POLICY.check_pre_execution(
        Tool(tool, "", {}, lambda _args, _store: ""), {"command": command}, MemoryStore(":memory:")
    )
    return result.action


@pytest.mark.parametrize(
    "options",
    [
        "bash -c",
        "bash -ce",
        "bash -ec",
        "bash -c -e",
        "bash -c --",
        "bash -c -",
        "bash -o pipefail -c",
        "bash -eo pipefail -c",
        "bash -co pipefail",
        "bash -coO pipefail extglob",
        "bash +o posix -c",
        "bash +e -c",
        "bash -O extglob -c",
        "bash --norc -c",
        "bash -norc -c",
        "bash -noprofile -c",
        "bash --rcfile x -c",
        "bash -rcfile x -c",
        "bash --init-file x -c",
        "/bin/sh -ec",
        "zsh -oerrexit -c",
        "zsh -co errexit",
        "zsh -fc",
        "zsh --emulate sh -c",
        "ksh -opipefail -c",
        "fish -c",
        "fish -Nc",
        "fish --command",
        "fish --comm",
        "fish -C",
        "fish --init-command",
        "fish -d x -c",
        "env -u X bash -ce",
        "env -S",
        "env -iS",
        "env -u X --split-string",
        "env -S 'bash -ce'",
        "env -S '-u X A=1 bash -c'",
    ],
)
def test_script_is_found_behind_any_options(options: str) -> None:
    assert _decide(f"{options} 'rm -rf .'") is DENY
    assert _decide(f"{options} 'echo hi'") is ALLOW


@pytest.mark.parametrize("prefix", ["fish -c", "fish --command=", "env -S", "env --split-string="])
def test_script_is_found_when_attached(prefix: str) -> None:
    assert _decide(f"{prefix}'rm -rf .'") is DENY
    assert _decide(f"{prefix}'echo hi'") is ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "bash script.sh -c 'rm -rf .'",  # the script gets '-c', bash does not
        "bash -e script.sh -c 'rm -rf .'",
        "bash - -c 'rm -rf .'",
        "bash -c 'echo hi' 'rm -rf .'",  # only the first operand is run
        "bash 'rm -rf .'",
        "bash + 'rm -rf .'",
        "bash -c",
        "bash -o pipefail",
        "bash --verbose",
        "zsh -o errexit x",
        "fish x -c 'rm -rf .'",
        "fish -c",
        "fish",
        "env",
        "env -",
        "env -u",
        "env -u X echo hi",
        "env echo -S 'rm -rf .'",
    ],
)
def test_arguments_that_are_not_scripts_are_allowed(command: str) -> None:
    assert _decide(command) is ALLOW


@pytest.mark.parametrize(
    ("args", "action"),
    [
        ("-f evil.mk", DENY),
        ("-fevil.mk", DENY),
        ("--file evil.mk", DENY),
        ("--file=evil.mk", DENY),
        ("--fil=evil.mk", DENY),
        ("--makefile=evil.mk", DENY),
        ("--makef evil.mk", DENY),
        ("-sf evil.mk", DENY),
        ("-sfevil.mk", DENY),
        ("-f evil.mk -f ok.mk", DENY),
        ("-f ok.mk -f evil.mk", DENY),
        ("all -f evil.mk", DENY),
        ("-o x -f evil.mk", DENY),
        ("-o -f -f evil.mk", DENY),
        ("--old-file -f -f evil.mk", DENY),
        ("-C a/b", DENY),
        ("-ksC a/b", DENY),
        ("--directory=a/b", DENY),
        ("--dir a/b", DENY),
        ("-C a -C b", DENY),
        ("-C . -C a/b", DENY),
        ("--directory=/etc", DENY),
        ("-C a --directory=/etc", DENY),
        ("-f ok.mk", ALLOW),
        ("--file=ok.mk", ALLOW),
        ("-sj4 -f ok.mk", ALLOW),
        ("-C a", ALLOW),
        ("-C a/b -f ../../ok.mk", DENY),  # traversal is always refused
        ("-- -f evil.mk", ALLOW),  # after '--' these are targets
        ("-o -f evil.mk", ALLOW),  # '-f' is the value of '-o'
        ("-k all", ALLOW),
        ("-f", ALLOW),
        ("-C", ALLOW),
    ],
)
def test_make_reads_the_makefiles_that_make_would(args: str, action: GuardrailAction) -> None:
    assert _decide(f"make {args}") is action


def test_recipe_in_a_subdirectory_resolves_from_there(project: Path) -> None:
    (project / "top.mk").write_text("all:\n\tmake -C a -f sub.mk\n", encoding="utf-8")
    (project / "a" / "sub.mk").write_text("all:\n\tmake -C b\n", encoding="utf-8")
    assert _decide("make -f top.mk") is DENY


@pytest.mark.parametrize(
    "prefix",
    [
        "env",
        "env -i",
        "env -",
        "env -u X",
        "env -uX",
        "env -iu X",
        "env --unset X",
        "env --unset=X",
        "env --uns X",
        "env -C d",
        "env --chdir d",
        "env -a z",
        "env -P /x",
        "env -u X A=1 B=2",
        "env -i -- A=1",
        "env -S '-u X'",
    ],
)
def test_env_options_do_not_hide_the_heredoc_reader(prefix: str) -> None:
    assert _decide(f"{prefix} python3 {_HEREDOC}", "shell__run_command") is DENY
    assert _decide(f"{prefix} cat {_HEREDOC}", "shell__run_command") is ALLOW


@pytest.mark.parametrize("form", ['-S "python3 -u"', "--split-string=python3", "-Spython3"])
def test_env_split_string_heredoc_reader(form: str) -> None:
    assert _decide(f"env {form} {_HEREDOC}", "shell__run_command") is DENY


def test_env_split_string_with_unbalanced_quotes_is_refused() -> None:
    assert _decide("""env -S "a 'b" """) is DENY
    assert g._tokens_invoke_interpreter(["env", "-S", "a 'b"]) is True


def test_env_u_still_blocks_a_sensitive_read() -> None:
    assert _decide("env -u cat .env") is DENY


_RM = "rm -rf ."


@pytest.mark.parametrize(
    ("text", "action"),
    [
        (f"all: ; {_RM}", DENY),
        (f"all:;{_RM}", DENY),
        (f"all:: a b; @-{_RM}", DENY),
        (f"%.o: %.c ; echo hi; {_RM}", DENY),
        (f"  all: ; + {_RM}", DENY),
        (f"all: \\\n ; {_RM}", DENY),
        ("all: ; rm -rf \\\n\t.", DENY),
        (f"X = 1\nall: ; {_RM}", DENY),
        (f"all: ; {_RM} \\", DENY),
        (f"$(info #) all: ; {_RM}", DENY),
        (f"all:\n\t@{_RM}", DENY),
        ("all: ; cat /etc/shadow", DENY),
        ("all: ; echo hi", ALLOW),
        ("all: ;", ALLOW),
        ("all: a b", ALLOW),
        (f"# usage: x; {_RM}", ALLOW),
        (f"all: a # b; {_RM}", ALLOW),
        (f"X := a; {_RM}", ALLOW),
        (f"X ?= a:b; {_RM}", ALLOW),
        (f"export X = a:b; {_RM}", ALLOW),
        (f"echo; {_RM}", ALLOW),
        (f"all: ; echo hi # {_RM}", DENY),  # the token scan does not skip comments
    ],
)
def test_makefile_text(project: Path, text: str, action: GuardrailAction) -> None:
    (project / "x.mk").write_text(text, encoding="utf-8")
    assert _decide("make -f x.mk") is action
    for option in ("--eval=", "--eval ", "--ev=", "-E ", "-sE"):
        assert _decide(f"make {option}{shlex.quote(text)}") is action, option


def test_eval_is_checked_alongside_a_makefile() -> None:
    assert _decide(f"make -f ok.mk --eval='all: ; {_RM}'") is DENY
    assert _decide("make -f evil.mk --eval='all: ; echo hi'") is DENY
    assert _decide("make --eval='all: ; make -f evil.mk'") is DENY
    assert _decide("make -C a --eval='all: ; make -C b'") is DENY


@pytest.mark.parametrize(
    "recipe",
    [
        "make -C b",
        "bash -ce 'make -C b'",
        "env -u X make -C b",
        "env -S 'make -C b'",
        "eval make -C b",
        "exec 'make -C b'",
        "exec make -C b",
        "echo $(make -C b)",
        "sudo make -C b",
        "find . -exec make -C b ;",
    ],
)
def test_wrapped_make_resolves_from_the_makefile_directory(project: Path, recipe: str) -> None:
    """``make -C b`` run from ``a`` reads ``a/b/Makefile``, whatever wraps the inner make."""
    (project / "a" / "Makefile").write_text(f"all:\n\t{recipe}\n", encoding="utf-8")
    assert _decide("make -C a") is DENY


@pytest.mark.parametrize(
    "command", ["env -S 'rm {}'", "env bash -c 'rm {}'", "eval 'rm {}'", "exec 'rm {}'"]
)
def test_find_placeholder_is_tracked_through_wrappers(command: str) -> None:
    assert _decide(f"find /etc -exec {command} ;") is DENY
    assert _decide(f"find docs -exec {command.replace('rm', 'echo')} ;") is ALLOW


def test_only_the_makefile_that_make_picks_is_read(project: Path) -> None:
    (project / "GNUmakefile").write_text("all:\n\techo hi\n", encoding="utf-8")
    (project / "Makefile").write_text("all:\n\trm -rf .\n", encoding="utf-8")
    assert _decide("make") is ALLOW


def test_refusals_name_the_cause() -> None:
    malformed = g._check_command_string("""env -S "a 'b" """)
    assert malformed.reason == "Malformed shell command."
    assert "directory '../x' blocked" in (g._check_command_string("make -C ../x").reason or "")


@pytest.mark.parametrize(
    ("args", "found", "operand"),
    [
        (["-", "x"], [], 0),
        (["x", "-f", "y"], [], 0),
        (["--", "-f", "y"], [], 1),
        (["--unknown", "x"], [], 1),
        (["--unknown=x"], [], 1),
        (["-z", "x"], [], 1),
        (["-zf", "x", "y"], [("-f", "x", 2)], 2),
        (["-fx", "--fi=y"], [("-f", "x", 1), ("--file", "y", 2)], 2),
        (["--file=", "y"], [("--file", "", 1)], 1),
        (["-f"], [], 1),
    ],
)
def test_read_value_options(
    args: list[str], found: list[tuple[str, str, int]], operand: int
) -> None:
    assert g._read_value_options(args, ("f", ("--file",))) == (found, operand)


@pytest.mark.parametrize(
    ("args", "scripts"),
    [
        (["-c", "--", "-x"], ["-x"]),
        (["-c", "-", "-x"], ["-x"]),
        (["-c", "Xa"], ["Xa"]),
        (["-c", "-Xnorc", "a", "b"], ["b"]),  # a cluster whose 'o' takes "a"
        (["-c", "-norc", "a", "b"], ["a"]),
        (["-x", "a"], []),
    ],
)
def test_shell_scripts(args: list[str], scripts: list[str]) -> None:
    assert g._shell_scripts("bash", args) == scripts


@pytest.mark.parametrize(
    ("args", "command"),
    [
        (["-i", "-u", "X", "-", "ls"], ["ls"]),
        (["-", "A=1", "ls", "B=2"], ["ls", "B=2"]),
        (["-u", "X", "-S", "-i A=1 ls -l", "x"], ["ls", "-l", "x"]),
    ],
)
def test_env_command(args: list[str], command: list[str]) -> None:
    assert g._env_command(args) == command


@pytest.mark.parametrize(
    ("text", "recipes"),
    [
        ("all: ; a; b", ["a; b"]),
        ("all: ; a \\\n b", ["a   b"]),
        ("all: ; ab\\", ["ab"]),
        ("all: # a $(x) # ; c", []),
        ("all: # $x ; c", []),
        ("all: ; Xa", ["Xa"]),
        ("all:\n\t@-+ Xa\n\t\n\tb", ["Xa", "b"]),
    ],
)
def test_makefile_recipes(text: str, recipes: list[str]) -> None:
    assert g._makefile_recipes(text) == recipes


def test_harmless_make_returns_a_plain_allow() -> None:
    context = {"context_sensitive": False, "checked_makefiles": None}
    allowed = GuardrailResult(ALLOW)
    assert g._check_make_invocation(["make"], 0, current_make_dir=".", **context) == allowed
    assert g._check_makefile_text("all: ; a", make_dir=".", **context) == allowed
    assert g._check_makefile("missing.mk", make_dir=".", **context) == allowed
    already = {str(Path("evil.mk").absolute())}
    assert (
        g._check_makefile(
            "evil.mk", make_dir=".", context_sensitive=False, checked_makefiles=already
        )
        == allowed
    )


@pytest.mark.parametrize(
    ("stage", "group"),
    [("X(", None), ("{X", None), ("(X)", ("X", 1)), ("! (a)", ("a", 3)), ("a", None)],
)
def test_unwrap_shell_group(stage: str, group: tuple[str, int] | None) -> None:
    assert g._unwrap_shell_group(stage) == group


def test_split_unquoted_pipes_offsets() -> None:
    assert g._split_unquoted_pipes("X|") == [(0, 1), (2, 2)]
    assert g._split_unquoted_pipes("'|'|a") == [(0, 3), (4, 5)]


@pytest.mark.parametrize(
    ("line", "pos", "expected"),
    [("a;b", 2, ("b", 0)), ("a;b", 0, ("a", 0)), ("a;", 2, ("a;", 2)), ("ab;c", 1, ("ab", 1))],
)
def test_extract_pipeline_for_span(line: str, pos: int, expected: tuple[str, int]) -> None:
    assert g._extract_pipeline_for_span(line, pos) == expected


def test_scanner_edges() -> None:
    assert g._is_unquoted_at("X", 1)
    assert g._strip_shell_comment("X;#|") == "X;"
    assert g._scan_shell_structure("|>") == ([">"], [])
    assert not g._is_sensitive_path("/X")
    assert not g._is_sensitive_path("@@*")
