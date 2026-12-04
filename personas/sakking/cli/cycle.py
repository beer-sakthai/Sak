"""Commands for the 6-stage Dream → Growth cycle."""

from __future__ import annotations

import click

from ..cycle import STAGES, Stage, advance_stage, get_current_stage, set_stage, stage_info
from ..memory.store import MemoryStore
from . import cli_prog_name
from ._output import OutputContext, output_options


@click.group()
def cycle() -> None:
    """Track and advance the 6-stage Dream → Growth cycle."""


@cycle.command("status")
@output_options
def cycle_status(out: OutputContext) -> None:
    """Show the current stage and its guidance."""
    with MemoryStore() as store:
        stage = get_current_stage(store)
    info = stage_info(stage)

    def _render() -> None:
        click.echo(f"Stage {info.number}/6  [{stage.value.upper()}]  {info.goal}")
        click.echo(f"  guidance : {info.guidance}")
        click.echo(f"  commands : {', '.join(info.commands)}")

    out.emit(
        {
            "stage": stage.value,
            "number": info.number,
            "total": len(STAGES),
            "goal": info.goal,
            "guidance": info.guidance,
            "commands": list(info.commands),
        },
        text_fn=_render,
    )


@cycle.command("next")
@output_options
def cycle_next(out: OutputContext) -> None:
    """Advance to the next stage."""
    with MemoryStore() as store:
        upcoming = advance_stage(store)
    info = stage_info(upcoming)
    out.emit(
        {
            "stage": upcoming.value,
            "number": info.number,
            "total": len(STAGES),
            "goal": info.goal,
        },
        text_fn=lambda: click.echo(
            f"→ Stage {info.number}/6  [{upcoming.value.upper()}]  {info.goal}"
        ),
    )


@cycle.command("set")
@click.argument("stage_name", metavar="STAGE")
@click.option("-f", "--force", is_flag=True, help="Allow skipping forward over stages.")
@output_options
def cycle_set(stage_name: str, force: bool, out: OutputContext) -> None:
    """Jump to a specific STAGE (dream, hope, care, joy, trust, growth).

    Going back to an earlier stage or advancing by exactly one is always
    allowed; skipping *forward* over stages requires --force. Use
    `sakthai cycle next` for the normal sequential flow.
    """
    try:
        stage = Stage(stage_name.lower())
    except ValueError:
        valid = ", ".join(s.value for s in Stage)
        raise click.ClickException(f"Unknown stage '{stage_name}'. Valid: {valid}") from None
    with MemoryStore() as store:
        current = get_current_stage(store)
        skipped = stage_info(stage).number - stage_info(current).number - 1
        if skipped > 0 and not force:
            prog = cli_prog_name()
            raise click.ClickException(
                f"Refusing to skip from {current.value.upper()} to {stage.value.upper()} "
                f"({skipped} stage(s) skipped). Use `{prog} cycle next` to advance one "
                "stage, or pass --force to jump."
            )
        set_stage(store, stage)
    info = stage_info(stage)
    out.emit(
        {
            "stage": stage.value,
            "number": info.number,
            "total": len(STAGES),
            "goal": info.goal,
            "previous_stage": current.value,
            "forced": force,
        },
        text_fn=lambda: click.echo(
            f"Set to Stage {info.number}/6  [{stage.value.upper()}]  {info.goal}"
        ),
    )


@cycle.command("list")
@output_options
def cycle_list(out: OutputContext) -> None:
    """List all six stages, marking the current one."""
    with MemoryStore() as store:
        current = get_current_stage(store)

    def _render() -> None:
        for info in STAGES:
            marker = "▶" if info.stage == current else " "
            click.echo(f"  {marker} {info.number}. {info.stage.value.upper():<8}  {info.goal}")

    out.emit(
        {
            "current": current.value,
            "stages": [
                {
                    "stage": info.stage.value,
                    "number": info.number,
                    "goal": info.goal,
                    "current": info.stage == current,
                }
                for info in STAGES
            ],
        },
        text_fn=_render,
    )
