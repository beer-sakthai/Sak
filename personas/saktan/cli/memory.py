"""Memory commands: ``learn``, ``recall``, and the ``memory`` subgroup."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import cast

import click

from .. import config
from ..learn.capture import learn as learn_fact
from ..memory.backup import backup_memory
from ..memory.merged import FamilyMemoryView
from ..memory.store import Fact, MemoryStore, Observation
from ._complete import complete_persona_list
from ._memory_render import render_duplicates, render_family, render_rows, render_stats
from ._memory_sessions import consolidate_sessions, parse_fact_file
from ._memory_sync import pull_memory, read_snapshot, snapshot_text, sync_memory
from ._output import EXIT_ERROR, EXIT_OK, EXIT_USAGE, OutputContext, output_options

_persona_option = click.option(
    "--persona",
    type=click.Choice(config.PERSONA_NAMES),
    default=None,
    help="Scope this command to a specific persona's memory shard "
    "(~/.sakthai/<persona>/memory.db). Omit to use the default, unscoped memory.db.",
)


def _non_blank_kind(_ctx: click.Context, _param: click.Parameter, value: str) -> str:
    kind = value.strip()
    if not kind:
        raise click.BadParameter("must not be blank.")
    return kind


def _open_store(persona: str | None) -> MemoryStore:
    """Open PERSONA's memory shard, or the default unscoped store if None."""
    return MemoryStore(config.persona_memory_db_path(persona)) if persona else MemoryStore()


@click.command()
@click.argument("value", required=False)
@click.option(
    "--kind", default="note", show_default=True, callback=_non_blank_kind, help="Fact category."
)
@click.option("--key", default=None, help="Optional key/name for the fact.")
@click.option(
    "--tag",
    "tags",
    multiple=True,
    help="Attach a tag (repeatable, e.g. --tag work --tag urgent).",
)
@click.option(
    "--file",
    "-f",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Read facts from a text/markdown file (one per line/bullet).",
)
@_persona_option
@output_options
def learn(
    value: str | None,
    kind: str,
    key: str | None,
    tags: tuple[str, ...],
    file: Path | None,
    persona: str | None,
    out: OutputContext,
) -> None:
    """Add a fact (or a file of facts) to persistent memory."""
    if bool(value) == bool(file):
        raise click.UsageError("Provide exactly one of VALUE or --file / -f.")
    tag_list = list(tags) or None

    if file is None:
        if persona:
            with _open_store(persona) as store:
                fact_id = store.add_fact(cast(str, value), kind=kind, key=key, tags=tag_list)
        else:
            fact_id = learn_fact(cast(str, value), kind=kind, key=key, tags=tag_list)
        out.emit(
            {
                "id": fact_id,
                "kind": kind,
                "key": key,
                "tags": tag_list or [],
                "persona": persona,
            },
            text_fn=lambda: click.echo(f"learned (id={fact_id})"),
        )
        return

    with _open_store(persona) as store:
        learned = [
            store.add_fact(fact, kind=kind, key=key, tags=tag_list)
            for fact in parse_fact_file(file.read_text(encoding="utf-8"))
        ]

    def _render_file() -> None:
        if not learned:
            click.echo("No valid facts found in file.")
        else:
            click.echo(f"learned {len(learned)} facts (ids: {learned})")

    out.emit(
        {
            "ids": learned,
            "count": len(learned),
            "file": str(file),
            "kind": kind,
            "persona": persona,
        },
        text_fn=_render_file,
    )


@click.command()
@click.argument("query", required=False)
@click.option("--tag", "tag", default=None, help="Recall facts carrying this exact tag.")
@click.option(
    "--limit",
    default=20,
    show_default=True,
    type=click.IntRange(min=1),
    help="Max results to display.",
)
@_persona_option
@output_options
def recall(
    query: str | None,
    tag: str | None,
    limit: int,
    persona: str | None,
    out: OutputContext,
) -> None:
    """Recall facts (and observations) matching QUERY, or filter by --tag."""
    if bool(query) == bool(tag):
        raise click.UsageError("Provide exactly one of QUERY or --tag.")
    with _open_store(persona) as store:
        if tag:
            facts = store.search_by_tag(tag, limit=limit)
            obs: list[Observation] = []
        else:
            facts, obs = store.search_memory(cast(str, query), limit=limit)

    out.emit(
        {
            "query": query,
            "tag": tag,
            "persona": persona,
            "facts": [vars(f) for f in facts],
            "observations": [vars(o) for o in obs],
        },
        text_fn=lambda: render_rows(
            facts,
            obs,
            empty=f"no matches found for {f'tag {tag!r}' if tag else repr(query)}",
        ),
    )


@click.group()
@_persona_option
@click.pass_context
def memory(ctx: click.Context, persona: str | None) -> None:
    """Inspect and manage persistent memory."""
    ctx.obj = persona


@memory.command("show")
@click.option("--limit", default=50, show_default=True, type=click.IntRange(min=1))
@click.pass_context
@output_options
def memory_show(ctx: click.Context, limit: int, out: OutputContext) -> None:
    """List recent facts and top observations."""
    with _open_store(ctx.obj) as store:
        facts = store.list_facts(limit=limit)
        obs = store.top_observations(limit=limit)

    out.emit(
        {
            "persona": ctx.obj,
            "facts": [vars(f) for f in facts],
            "observations": [vars(o) for o in obs],
        },
        text_fn=lambda: render_rows(
            facts, obs, empty='(memory is empty — try `sakthai learn "..."`)', counts=False
        ),
    )


@memory.command("stats")
@click.pass_context
@output_options
def memory_stats(ctx: click.Context, out: OutputContext) -> None:
    """Show aggregate counts and distributions over memory."""
    with _open_store(ctx.obj) as store:
        data = store.stats()

    out.emit(data, text_fn=lambda: render_stats(data))


@memory.command("search")
@click.argument("query")
@click.option(
    "--limit",
    default=50,
    show_default=True,
    type=click.IntRange(min=1),
    help="Max results per section.",
)
@click.pass_context
@output_options
def memory_search(ctx: click.Context, query: str, limit: int, out: OutputContext) -> None:
    """Search facts and observations for QUERY."""
    with _open_store(ctx.obj) as store:
        facts, obs = store.search_memory(query, limit=limit)

    out.emit(
        {
            "query": query,
            "persona": ctx.obj,
            "facts": [vars(f) for f in facts],
            "observations": [vars(o) for o in obs],
        },
        text_fn=lambda: render_rows(
            facts, obs, empty=f"no matches found for '{query}'", label="Matching "
        ),
    )


def _forget(
    persona: str | None,
    out: OutputContext,
    row_id: int,
    delete: Callable[[MemoryStore, int], bool],
    *,
    noun: str,
) -> None:
    with _open_store(persona) as store:
        found = delete(store, row_id)
    if not found:
        if out.json:
            out.error(f"no {noun} with id {row_id}", code="NOT_FOUND", exit_code=EXIT_ERROR)
        raise click.ClickException(f"no {noun} with id {row_id}")
    out.emit(
        {"id": row_id, "deleted": True, "persona": persona},
        text_fn=lambda: click.echo("forgotten"),
    )


@memory.command("forget")
@click.argument("fact_id", type=int)
@click.pass_context
@output_options
def memory_forget(ctx: click.Context, fact_id: int, out: OutputContext) -> None:
    """Delete a fact by id."""
    _forget(ctx.obj, out, fact_id, MemoryStore.forget_fact, noun="fact")


@memory.command("forget-obs")
@click.argument("obs_id", type=int)
@click.pass_context
@output_options
def memory_forget_obs(ctx: click.Context, obs_id: int, out: OutputContext) -> None:
    """Delete an observation by id."""
    _forget(ctx.obj, out, obs_id, MemoryStore.forget_observation, noun="observation")


@memory.command("backup")
@click.pass_context
@output_options
def memory_backup(ctx: click.Context, out: OutputContext) -> None:
    """Write a timestamped backup of the memory database."""
    try:
        dest = backup_memory(db_path=config.persona_memory_db_path(ctx.obj) if ctx.obj else None)
    except FileNotFoundError as exc:
        if out.json:
            out.error(str(exc), code="NOT_FOUND", exc=exc, exit_code=EXIT_ERROR)
        raise click.ClickException(str(exc)) from exc
    out.emit(
        {"backup_path": str(dest), "persona": ctx.obj},
        text_fn=lambda: click.echo(f"backup created: {dest}"),
    )


@memory.command("healthcheck")
@click.pass_context
@output_options
def memory_healthcheck(ctx: click.Context, out: OutputContext) -> None:
    """Run a SQLite integrity check."""
    with _open_store(ctx.obj) as store:
        status = store.healthcheck()
    exit_code = EXIT_OK if status == "ok" else EXIT_ERROR
    out.emit(
        {"integrity": status, "ok": status == "ok", "persona": ctx.obj},
        text_fn=lambda: click.echo(f"integrity check: {status}"),
        exit_code=exit_code,
    )


@memory.command("export")
@click.argument("path", type=click.Path(dir_okay=False, path_type=Path))
@click.option("--force", is_flag=True, help="Overwrite PATH if it already exists.")
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["json", "csv", "jsonl"]),
    default="json",
    show_default=True,
    help="json restores via `memory import`; csv/jsonl are flat exports.",
)
@click.pass_context
@output_options
def memory_export(
    ctx: click.Context, path: Path, force: bool, fmt: str, out: OutputContext
) -> None:
    """Write a snapshot of facts + observations to PATH."""
    if path.exists() and not force:
        raise click.ClickException(f"{path} already exists. Pass --force to overwrite.")
    with _open_store(ctx.obj) as store:
        snapshot = store.export_to_dict()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(snapshot_text(snapshot, fmt), encoding="utf-8")
    except OSError as exc:
        raise click.ClickException(f"could not write snapshot: {exc}") from exc
    n_facts = len(snapshot["facts"])
    n_obs = len(snapshot["observations"])
    out.emit(
        {
            "path": str(path),
            "format": fmt,
            "facts_count": n_facts,
            "observations_count": n_obs,
            "persona": ctx.obj,
        },
        text_fn=lambda: click.echo(
            f"exported {n_facts} facts, {n_obs} observations -> {path} ({fmt})"
        ),
    )


@memory.command("import")
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--replace", is_flag=True, help="Wipe memory first (preserves snapshot IDs).")
@click.option("--yes", is_flag=True, help="Skip the --replace confirmation prompt.")
@click.pass_context
@output_options
def memory_import(
    ctx: click.Context, path: Path, replace: bool, yes: bool, out: OutputContext
) -> None:
    """Restore facts + observations from a JSON snapshot at PATH."""
    data = read_snapshot(path)
    if replace and not yes:
        if out.json:
            out.error(
                "--replace requires --yes in --json mode.",
                code="CONFIRMATION_REQUIRED",
                exit_code=EXIT_USAGE,
            )
        click.confirm(
            "--replace will delete all existing facts and observations. Continue?",
            abort=True,
        )
    mode = "replace" if replace else "merge"
    try:
        with _open_store(ctx.obj) as store:
            n_facts, n_obs = store.import_from_dict(data, mode=mode)
    except ValueError as exc:
        raise click.ClickException(f"invalid snapshot: {exc}") from exc
    out.emit(
        {
            "path": str(path),
            "mode": mode,
            "facts_imported": n_facts,
            "observations_imported": n_obs,
            "persona": ctx.obj,
        },
        text_fn=lambda: click.echo(f"imported {n_facts} facts, {n_obs} observations ({mode} mode)"),
    )


@memory.command("consolidate")
@click.option(
    "--age",
    default=86400,
    show_default=True,
    type=click.IntRange(min=0),
    help="Fold facts older than AGE seconds.",
)
@click.pass_context
@output_options
def memory_consolidate(ctx: click.Context, age: int, out: OutputContext) -> None:
    """Fold older facts into a single observation."""
    with _open_store(ctx.obj) as store:
        n = store.consolidate_facts(age_seconds=age)
    out.emit(
        {"consolidated_facts": n, "age_seconds": age, "persona": ctx.obj},
        text_fn=lambda: click.echo(
            f"consolidated {n} older fact(s) into a new observation"
            if n
            else "no older facts found to consolidate"
        ),
    )


@memory.command("consolidate-sessions")
@click.option(
    "--limit",
    default=10,
    show_default=True,
    type=click.IntRange(min=1),
    help="Max sessions to process.",
)
@click.option("--model", default=None, help="Model override for the extraction LLM.")
@click.pass_context
@output_options
def memory_consolidate_sessions(
    ctx: click.Context, limit: int, model: str | None, out: OutputContext
) -> None:
    """Mine local session logs for durable facts and learn them.

    Reads agent session logs from ``sessions_dir()``, asks an LLM to extract
    long-term facts about the user, and stores each as a ``consolidated`` fact.
    Already-processed logs are tracked so re-runs are idempotent.
    """
    consolidate_sessions(
        out, lambda: _open_store(ctx.obj), persona=ctx.obj, limit=limit, model=model
    )


@memory.command("deduplicate")
@click.option("--dry-run", "-n", is_flag=True, help="Report duplicates without deleting.")
@click.option("--verbose", "-v", is_flag=True, help="Print every pruned row.")
@click.pass_context
@output_options
def memory_deduplicate(
    ctx: click.Context, dry_run: bool, verbose: bool, out: OutputContext
) -> None:
    """Find and remove duplicate facts and observations."""
    with _open_store(ctx.obj) as store:
        facts = cast(list[Fact], store.deduplicate_facts(detailed=True, dry_run=dry_run))
        obs = cast(
            list[Observation], store.deduplicate_observations(detailed=True, dry_run=dry_run)
        )

    out.emit(
        {
            "dry_run": dry_run,
            "facts_count": len(facts),
            "observations_count": len(obs),
            "duplicate_facts": [vars(f) for f in facts],
            "duplicate_observations": [vars(o) for o in obs],
            "persona": ctx.obj,
        },
        text_fn=lambda: render_duplicates(facts, obs, dry_run=dry_run, verbose=verbose),
    )


@memory.command("family")
@click.argument("query", required=False)
@click.option(
    "--tag",
    "tags",
    multiple=True,
    help="Only facts carrying this exact tag (repeatable; all must match).",
)
@click.option(
    "--limit",
    default=50,
    show_default=True,
    type=click.IntRange(min=1),
    help="Max facts/observations to display.",
)
@click.option(
    "--personas",
    "personas",
    default=None,
    shell_complete=complete_persona_list,
    help="Comma-separated personas to include (default: all six).",
)
@click.option(
    "--max-age",
    "max_age_seconds",
    type=click.IntRange(min=1),
    default=None,
    help="Filter facts and observations newer than this age in seconds (e.g. 1800 for 30m).",
)
@output_options
def memory_family(
    query: str | None,
    tags: tuple[str, ...],
    limit: int,
    personas: str | None,
    max_age_seconds: int | None,
    out: OutputContext,
) -> None:
    """Show the merged, deduplicated view across every persona's memory shard.

    Read-only: opens each persona's own shard (skipping any that don't exist
    yet) plus the legacy unscoped memory.db for backward compatibility, and
    merges facts/observations across all of them, tagging each with its
    origin persona. To write, use `sakthai learn --persona <name>` against a
    specific persona's own shard instead.

    Give QUERY and/or --tag to find the newest matching facts in any shard
    instead, e.g. a note a sibling wrote to its own memory. As with
    `recall`, observations are only searched by QUERY alone.
    """
    persona_list = [p.strip() for p in personas.split(",") if p.strip()] if personas else None
    unknown = [p for p in persona_list or [] if p not in config.PERSONA_NAMES]
    if unknown:
        raise click.BadParameter(
            f"unknown persona(s) {', '.join(unknown)}; "
            f"expected one of {', '.join(config.PERSONA_NAMES)}.",
            param_hint="'--personas'",
        )
    filtered = bool(query) or any(t.strip() for t in tags)
    with FamilyMemoryView(personas=persona_list) as view:
        if not filtered:
            facts = view.list_facts(limit=limit, max_age_seconds=max_age_seconds)
            obs = view.top_observations(limit=limit, max_age_seconds=max_age_seconds)
        else:
            facts = view.find_facts(query, tags, limit=limit, max_age_seconds=max_age_seconds)
            obs = (
                view.search(query, limit=limit, max_age_seconds=max_age_seconds)[1]
                if query and not tags
                else []
            )

    empty = "no matches found" if filtered else "(no persona has any memory yet)"
    out.emit(
        {
            "facts": [{"persona": sf.persona, **vars(sf.fact)} for sf in facts],
            "observations": [{"persona": so.persona, **vars(so.observation)} for so in obs],
        },
        text_fn=lambda: render_family(facts, obs, empty=empty),
    )


@memory.command("sync")
@click.option("--remote", default=None, help="Git remote URL to push the snapshot to.")
@click.option("--http-url", default=None, help="HTTP URL to POST the snapshot to (fallback mode).")
@click.option("--http-key", default=None, help="Bearer token for HTTP authentication.")
@click.option(
    "--supermemory",
    is_flag=True,
    help="Regenerate supermemory canonicals (near-dedup) before syncing.",
)
@click.pass_context
@output_options
def memory_sync(
    ctx: click.Context,
    remote: str | None,
    http_url: str | None,
    http_key: str | None,
    supermemory: bool,
    out: OutputContext,
) -> None:
    """Synchronize memory to a remote Git repository or HTTP endpoint."""
    if ctx.obj:
        raise click.UsageError(
            "--persona is not supported with `memory sync` yet "
            "(git/HTTP sync always targets the unscoped memory.db)."
        )
    sync_memory(out, remote=remote, http_url=http_url, http_key=http_key, supermemory=supermemory)


@memory.command("pull")
@click.option("--remote", default=None, help="Git remote URL to fetch the snapshot from.")
@click.pass_context
@output_options
def memory_pull(ctx: click.Context, remote: str | None, out: OutputContext) -> None:
    """Fetch a Git remote and merge its facts/observations into local memory."""
    if ctx.obj:
        raise click.UsageError(
            "--persona is not supported with `memory pull` yet "
            "(git sync always targets the unscoped memory.db)."
        )
    pull_memory(out, remote=remote)
