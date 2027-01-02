"""Text output for ``sak recall`` and ``sak memory``.

Each function prints rows that :mod:`sakthai.cli.memory` has already read.
Nothing here opens a store, decides an exit code or changes a ``--json`` payload.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import click

from ..memory.store import Fact, Observation

if TYPE_CHECKING:
    from ..memory.merged import ShardedFact, ShardedObservation


def fact_line(f: Fact) -> str:
    head = f"[{f.kind}] {f.key}: " if f.key else f"[{f.kind}] "
    tags = f"  #{' #'.join(f.tags)}" if f.tags else ""
    return f"  {f.id:>4}  {head}{f.value}{tags}"


def obs_line(o: Observation) -> str:
    return f"  {o.id:>4}  ({o.weight:.2f}) {o.summary}"


def render_rows(
    facts: Sequence[Fact],
    obs: Sequence[Observation],
    *,
    empty: str,
    label: str = "",
    counts: bool = True,
) -> None:
    """Facts, then observations, each under a heading; EMPTY when there are neither.

    LABEL goes before the noun in each heading, and COUNTS adds the row count.
    """
    if not facts and not obs:
        click.echo(empty)
        return
    if facts:
        click.echo(f"# {label}Facts" + (f" ({len(facts)})" if counts else ""))
        for f in facts:
            click.echo(fact_line(f))
    if obs:
        click.echo(f"# {label}Observations" + (f" ({len(obs)})" if counts else ""))
        for o in obs:
            click.echo(obs_line(o))


def render_family(
    facts: Sequence[ShardedFact], obs: Sequence[ShardedObservation], *, empty: str
) -> None:
    """Like :func:`render_rows`, with the persona each row came from."""
    if not facts and not obs:
        click.echo(empty)
        return
    if facts:
        click.echo(f"# Facts ({len(facts)})")
        for sf in facts:
            click.echo(f"  [{sf.persona}] {fact_line(sf.fact).strip()}")
    if obs:
        click.echo(f"# Observations ({len(obs)})")
        for so in obs:
            click.echo(f"  [{so.persona}] {obs_line(so.observation).strip()}")


def _day(value: int | None) -> str:
    return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%d") if value else "—"


def render_stats(data: dict[str, Any]) -> None:
    """Counts, date ranges and distributions from ``MemoryStore.stats()``."""
    facts, obs = data["facts"], data["observations"]
    click.echo("# Memory stats")
    click.echo(f"  db: {data['db_path']}")
    click.echo(f"  facts: {facts['total']}  ({_day(facts['oldest'])} → {_day(facts['newest'])})")
    if facts["by_kind"]:
        click.echo("  by kind:")
        for kind, n in facts["by_kind"].items():
            click.echo(f"    {n:>4}  {kind}")
    if data["tags"]:
        click.echo("  tags:")
        for tag, n in data["tags"].items():
            click.echo(f"    {n:>4}  #{tag}")
    click.echo(f"  observations: {obs['total']}  ({_day(obs['oldest'])} → {_day(obs['newest'])})")
    if obs["total"]:
        click.echo(f"    avg weight: {obs['avg_weight']}  avg confidence: {obs['avg_confidence']}")


def render_duplicates(
    facts: Sequence[Fact], obs: Sequence[Observation], *, dry_run: bool, verbose: bool
) -> None:
    """How many duplicates were found or removed, and each of them with VERBOSE."""
    verb = "Found" if dry_run else "Removed"
    if facts:
        click.echo(f"{verb} {len(facts)} duplicate fact(s)")
        if verbose:
            for f in sorted(facts, key=lambda x: (x.kind, x.key or "", x.id)):
                click.echo(f"  - id {f.id} [{f.kind}] ({f.key or 'no-key'}): {f.value}")
    else:
        click.echo("No duplicate facts found.")
    if obs:
        click.echo(f"{verb} {len(obs)} duplicate observation(s)")
        if verbose:
            for o in sorted(obs, key=lambda x: (x.summary, x.id)):
                click.echo(f"  - id {o.id} ({o.summary[:60]}) [w={o.weight}, c={o.confidence}]")
    else:
        click.echo("No duplicate observations found.")
