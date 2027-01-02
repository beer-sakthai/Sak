"""TAB completion: what it offers, what it costs, and that it never fails."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import click
import pytest
from click.shell_completion import ShellComplete

from sakthai import config
from sakthai.cli import _complete, main
from sakthai.cli.completion_cli import SUPPORTED_SHELLS, generate_completion_script


def _tab(*words: str) -> list[str]:
    """Values offered after typing ``sak WORDS`` and pressing TAB on the last word."""
    completer = ShellComplete(main, {}, "sak", "_SAK_COMPLETE")
    return [item.value for item in completer.get_completions(list(words[:-1]), words[-1])]


@pytest.mark.parametrize(
    "words",
    [
        ("run", "--persona", ""),
        ("chat", "--persona", ""),
        ("memory", "--persona", ""),
        ("mcp", "list", "--persona", ""),
        ("mcp", "ping", "--persona", ""),
        ("mcp", "tools", "--persona", ""),
        ("mcp", "registry", "check", "--persona", ""),
        ("gateway", "bench", "--persona", ""),
        ("gateway", "serve", "--default-persona", ""),
        ("serve", "gateway", "--default-persona", ""),
    ],
)
def test_every_persona_option_offers_the_six_personas(words: tuple[str, ...]) -> None:
    assert sorted(_tab(*words)) == sorted(config.PERSONA_NAMES)


def test_provider_names() -> None:
    assert _tab("run", "--provider", "openc") == ["opencode"]
    assert _tab("login", "co") == ["codex", "copilot"]
    assert _tab("auth", "refresh", "hug") == ["huggingface"]
    assert _tab("client", "onboard", "--provider", "anth") == ["anthropic"]


def test_session_ids_come_from_file_names_newest_first(sakthai_home: Path) -> None:
    assert _tab("sessions", "show", "") == []  # no sessions directory yet
    folder = config.sessions_dir()
    folder.mkdir(parents=True)
    for name in ("2026-old.json", "2027-new.json", "2027-half.json.tmp"):
        (folder / name).write_text("not json", encoding="utf-8")
    assert _tab("sessions", "show", "") == ["2027-new", "2026-old"]
    assert _tab("sessions", "show", "2026") == ["2026-old"]


def test_session_list_is_capped(sakthai_home: Path) -> None:
    folder = config.sessions_dir()
    folder.mkdir(parents=True)
    for index in range(_complete._MAX_SESSIONS + 5):
        (folder / f"s{index:03}.json").touch()
    assert len(_tab("sessions", "show", "")) == _complete._MAX_SESSIONS


def test_skill_names_follow_the_persona() -> None:
    assert "Sak-memory-recall" in _tab("skills", "show", "Sak-memory")
    assert "Sak-memory-recall" in _tab("run", "--with-skills", "Sak-memory")
    assert _tab("run", "--with-skills", "SakJules-") == []
    assert _tab("run", "--persona", "sakjules", "--with-skills", "SakJules-")
    assert _tab("chat", "--persona", "sakjules", "--with-skills", "SakJules-")


def test_unreadable_skills_offer_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(*_roots: Path) -> list[object]:
        raise PermissionError("no access")

    monkeypatch.setattr("sakthai.skills.collect_skills", _fail)
    assert _tab("run", "--with-skills", "Sak") == []


def test_command_names_skip_the_deprecated_one() -> None:
    offered = _tab("")
    assert set(offered) == {n for n in main.commands if not main.commands.is_hidden(n)}
    assert "setup" not in offered
    assert _tab("--ver") == ["--version"]


def test_completing_command_names_imports_no_command() -> None:
    probe = (
        "import sys\n"
        "from click.shell_completion import ShellComplete\n"
        "from sakthai.cli import main\n"
        "ShellComplete(main, {}, 'sak', '_SAK_COMPLETE').get_completions([], '')\n"
        "print([m for m in sys.modules if m.startswith('sakthai.cli.')])\n"
    )
    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert result.stdout.strip() == "[]", result.stderr


@pytest.mark.parametrize("words", [("stauts", ""), ("zzzz", "--"), ("run", "--bogus", "")])
def test_a_mistyped_line_does_not_raise(words: tuple[str, ...]) -> None:
    _tab(*words)


def test_an_implicit_task_completes_run_options() -> None:
    assert _tab("explain", "this", "--pers") == ["--persona"]


@pytest.mark.parametrize("shell", SUPPORTED_SHELLS)
def test_script_is_valid_and_repeatable(shell: str, tmp_path: Path) -> None:
    script = generate_completion_script(shell)
    assert generate_completion_script(shell) == script
    binary = shutil.which(shell)
    if binary is None:
        pytest.skip(f"{shell} is not installed")
    path = tmp_path / f"sak.{shell}"
    path.write_text(script, encoding="utf-8")
    checked = subprocess.run([binary, "-n", str(path)], capture_output=True, text=True)
    assert checked.returncode == 0, checked.stderr


def test_callbacks_accept_any_context() -> None:
    ctx = click.Context(main)
    option = click.Option(["--persona"])
    assert _complete.complete_persona(ctx, option, "sakk") == ["sakking"]
