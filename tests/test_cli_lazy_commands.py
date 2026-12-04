"""The root ``sak`` group imports a command's module only when that command runs.

``sak --version`` and ``sak --help`` used to import every command module, the
agent loop, the gateway and the Anthropic SDK first: about 2.5 s before any
output.
"""

from __future__ import annotations

import json
import subprocess
import sys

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


def _commands_section(group: click.Group) -> str:
    output = CliRunner().invoke(group, ["--help"], prog_name="sak").output
    return output.split("Commands:\n", 1)[1]


def test_help_lists_each_command_with_its_own_help() -> None:
    """The stored help in the lazy table must match each command's docstring."""
    eager = click.Group("sak", commands={name: main.commands[name] for name in main.commands})
    assert _commands_section(main) == _commands_section(eager)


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
        assert "Answer pong." in _commands_section(main)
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

