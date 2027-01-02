"""The root ``sak`` group imports a command's module only when that command runs.

``sak --version`` and ``sak --help`` used to import every command module, the
agent loop, the gateway and the Anthropic SDK first: about 2.5 s before any
output.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from sakthai.cli import main

# Run in a fresh interpreter: the test process has already imported everything.
_PROBE = """
import json, sys
from sakthai.cli import main
for argv in (["--version"], ["--help"]):
    try:
        main(argv, prog_name="sak")
    except SystemExit:
        pass
heavy = ("anthropic", "textual", "sakthai.gateway", "sakthai.mcp.http", "sakthai.agent.loop")
loaded = [m for m in sys.modules if m in heavy or m.startswith("sakthai.cli.")]
print(json.dumps(sorted(loaded)))
"""


def test_version_and_help_import_no_command_modules() -> None:
    result = subprocess.run(
        [sys.executable, "-c", _PROBE], capture_output=True, text=True, check=True
    )
    loaded = json.loads(result.stdout.strip().splitlines()[-1])
    assert loaded == []


def _help_output(group: click.Group) -> str:
    return CliRunner().invoke(group, ["--help"], prog_name="sak").output


def test_help_lists_each_command_with_its_own_help() -> None:
    """The stored help in the lazy table must match each visible command's docstring."""
    help_text = _help_output(main)
    limit = 60
    for name in main.commands:
        cmd = main.commands[name]
        if main.commands.is_hidden(name):
            assert f"\n  {name} " not in help_text
            continue
        assert main.commands.short_help(name, limit) == cmd.get_short_help_str(limit)
        assert f"\n  {name} " in help_text


def test_added_command_runs_and_can_be_removed() -> None:
    @click.command()
    def ping() -> None:
        """Answer pong."""
        click.echo("pong")

    before = len(main.commands)
    main.add_command(ping)
    try:
        assert len(main.commands) == before + 1
        assert CliRunner().invoke(main, ["ping"]).output == "pong\n"
        assert "Answer pong." in _help_output(main)
    finally:
        del main.commands["ping"]
    assert "ping" not in main.commands
    with pytest.raises(KeyError):
        del main.commands["ping"]


def test_cli_prog_name_resolves_sak_and_sakthai() -> None:
    from sakthai.cli import cli_prog_name

    assert cli_prog_name(None) == "sak"
    with click.Context(main, info_name="sak") as ctx:
        assert cli_prog_name(ctx) == "sak"
        assert cli_prog_name() == "sak"
    with click.Context(main, info_name="sakthai") as ctx:
        assert cli_prog_name(ctx) == "sakthai"
        assert cli_prog_name() == "sakthai"
    with click.Context(main, info_name="python -m sakthai") as ctx:
        assert cli_prog_name(ctx) == "sak"


def test_run_options_match_the_real_run_command() -> None:
    """`_RUN_OPTIONS` is a hand-written copy, so that `sak -p x "task"` needs no import."""
    from sakthai.cli import _RUN_OPTIONS
    from sakthai.cli.agent import run

    actual = {
        name
        for param in run.params
        if isinstance(param, click.Option)
        for name in (*param.opts, *param.secondary_opts)
    }
    assert actual == _RUN_OPTIONS


# Loading any of these costs 30 to 600 ms, which is the whole start-up budget.
_HEAVY = ("anthropic", "google.genai", "httpx", "mcp", "pydantic", "textual")


def _loaded_after(argv: list[str], candidates: tuple[str, ...]) -> list[str]:
    """Run ``sak ARGV`` in a fresh interpreter and report which CANDIDATES it imported."""
    probe = (
        "import json, sys\n"
        "from sakthai.cli import main\n"
        "try:\n"
        f"    main({argv!r}, prog_name='sak')\n"
        "except SystemExit:\n"
        "    pass\n"
        f"print(json.dumps([m for m in {candidates!r} if m in sys.modules]))\n"
    )
    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    loaded: list[str] = json.loads(result.stdout.strip().splitlines()[-1])
    return loaded


@pytest.mark.parametrize("flag", ["--help", "--version"])
def test_root_flags_load_no_third_party_library_but_click(flag: str) -> None:
    assert _loaded_after([flag], (*_HEAVY, "rich", "yaml")) == []


@pytest.mark.parametrize("command", ["run", "chat", "mcp", "memory", "sessions"])
def test_command_help_loads_no_model_sdk(command: str) -> None:
    """Completing an option costs the same imports as ``--help``, on every TAB."""
    assert _loaded_after([command, "--help"], _HEAVY) == []


def test_completing_a_session_to_resume_loads_no_model_sdk(
    sakthai_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = sakthai_home / "sessions"
    folder.mkdir()
    (folder / "100_a.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("_SAK_COMPLETE", "bash_complete")
    monkeypatch.setenv("COMP_WORDS", "sak chat --resume ")
    monkeypatch.setenv("COMP_CWORD", "3")
    assert _loaded_after([], _HEAVY) == []


@pytest.mark.parametrize("module", ["sakthai", "sakthai.cli"])
def test_python_dash_m_entry_points(module: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", module, "--version"], capture_output=True, text=True, check=True
    )
    assert result.stdout.startswith("sak, version ")


def test_cli_package_runs_as_a_module(monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy

    monkeypatch.setattr(sys, "argv", ["sak", "--version"])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_module("sakthai.cli", run_name="__main__")
    assert stopped.value.code == 0
    runpy.run_module("sakthai.cli.__main__", run_name="imported")  # importing it runs nothing
