"""Shell completion script generator for the SakThai CLI."""

from __future__ import annotations

import click
import click.shell_completion as shell_completion

from ._output import OutputContext, output_options

SUPPORTED_SHELLS: tuple[str, ...] = ("bash", "zsh", "fish")


def _complete_var(prog_name: str) -> str:
    """Return Click's completion env-var name for ``prog_name``."""
    return f"_{prog_name.replace('-', '_').upper()}_COMPLETE"


def generate_completion_script(shell: str, prog_name: str = "sak") -> str:
    """Generate a shell completion script for ``prog_name`` using Click's built-in engine."""
    comp_cls = shell_completion.get_completion_class(shell)
    if comp_cls is None:
        raise click.ClickException(f"Unsupported shell: {shell}")

    from . import main as root_cli

    complete_var = _complete_var(prog_name)
    comp = comp_cls(root_cli, {}, prog_name, complete_var)
    return comp.source()


@click.command(name="completion")
@click.argument("shell", type=click.Choice(SUPPORTED_SHELLS, case_sensitive=False))
@click.option(
    "--prog-name",
    default="sak",
    show_default=True,
    help="Program name to generate completions for (e.g. sak or sakthai).",
)
@output_options
def completion_cmd(shell: str, prog_name: str, out: OutputContext) -> None:
    """Generate shell completion scripts for bash, zsh, or fish."""
    normalized_shell = shell.lower()
    script = generate_completion_script(normalized_shell, prog_name=prog_name)
    payload = {
        "shell": normalized_shell,
        "prog_name": prog_name,
        "script": script,
    }
    out.emit(payload, text_fn=lambda: click.echo(script, nl=False))


__all__ = ["SUPPORTED_SHELLS", "completion_cmd", "generate_completion_script"]
