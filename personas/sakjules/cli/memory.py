"""Memory commands: ``learn``, ``recall``, and the ``memory`` subgroup."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import click

from .. import config
from ..learn.capture import learn as learn_fact
from ..memory.backup import backup_memory
from ..memory.merged import FamilyMemoryView
from ..memory.store import Fact, MemoryStore, Observation, snapshot_to_csv, snapshot_to_jsonl
from ._output import EXIT_ERROR, EXIT_OK, EXIT_USAGE, OutputContext, output_options

_PERSONA_OPTION_HELP = (
    "Scope this command to a specific persona's memory shard "
    "(~/.sakthai/<persona>/memory.db). Omit to use the default, unscoped memory.db."
)

_IMPORT_HINT = (
    "Only `memory export --format json` files can be imported; csv and jsonl exports are one-way."
)


def _non_blank_kind(_ctx: click.Context, _param: click.Parameter, value: str) -> str:
    kind = value.strip()
    if not kind:
        raise click.BadParameter("must not be blank.")
    return kind


def _open_store(persona: str | None) -> MemoryStore:
    """Open PERSONA's memory shard, or the default unscoped store if None."""
    return MemoryStore(config.persona_memory_db_path(persona)) if persona else MemoryStore()


def _fact_line(f: Fact) -> str:
    head = f"[{f.kind}] {f.key}: " if f.key else f"[{f.kind}] "
    tags = f"  #{' #'.join(f.tags)}" if getattr(f, "tags", None) else ""
    return f"  {f.id:>4}  {head}{f.value}{tags}"


def _obs_line(o: Observation) -> str:
    return f"  {o.id:>4}  ({o.weight:.2f}) {o.summary}"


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
@click.option(
    "--persona", type=click.Choice(config.PERSONA_NAMES), default=None, help=_PERSONA_OPTION_HELP
)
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

    learned: list[int] = []
    with _open_store(persona) as store:
        for raw in file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith(("- ", "* ", "+ ")):
                line = line[2:].strip()
            elif (
                "." in line
                and line.split(".", 1)[0].isdigit()
                and line.split(".", 1)[1].startswith(" ")
            ):
                line = line.split(".", 1)[1].strip()
            if line:
                learned.append(store.add_fact(line, kind=kind, key=key, tags=tag_list))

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
@click.option(
    "--persona", type=click.Choice(config.PERSONA_NAMES), default=None, help=_PERSONA_OPTION_HELP
)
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

    def _render() -> None:
        if not facts and not obs:
            click.echo(f"no matches found for {f'tag {tag!r}' if tag else repr(query)}")
            return
        if facts:
            click.echo(f"# Facts ({len(facts)})")
            for f in facts:
                click.echo(_fact_line(f))
        if obs:
            click.echo(f"# Observations ({len(obs)})")
            for o in obs:
                click.echo(_obs_line(o))

    out.emit(
        {
            "query": query,
            "tag": tag,
            "persona": persona,
            "facts": [vars(f) for f in facts],
            "observations": [vars(o) for o in obs],
        },
        text_fn=_render,
    )


@click.group()
@click.option(
    "--persona", type=click.Choice(config.PERSONA_NAMES), default=None, help=_PERSONA_OPTION_HELP
)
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

    def _render() -> None:
        if not facts and not obs:
            click.echo('(memory is empty — try `sakthai learn "..."`)')
            return
        if facts:
            click.echo("# Facts")
            for f in facts:
                click.echo(_fact_line(f))
        if obs:
            click.echo("# Observations")
            for o in obs:
                click.echo(_obs_line(o))

    out.emit(
        {
            "persona": ctx.obj,
            "facts": [vars(f) for f in facts],
            "observations": [vars(o) for o in obs],
        },
        text_fn=_render,
    )


@memory.command("stats")
@click.pass_context
@output_options
def memory_stats(ctx: click.Context, out: OutputContext) -> None:
    """Show aggregate counts and distributions over memory."""
    with _open_store(ctx.obj) as store:
        data = store.stats()

    def _render() -> None:
        def _ts(value: int | None) -> str:
            return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%d") if value else "—"

        facts, obs = data["facts"], data["observations"]
        click.echo("# Memory stats")
        click.echo(f"  db: {data['db_path']}")
        click.echo(f"  facts: {facts['total']}  ({_ts(facts['oldest'])} → {_ts(facts['newest'])})")
        if facts["by_kind"]:
            click.echo("  by kind:")
            for kind, n in facts["by_kind"].items():
                click.echo(f"    {n:>4}  {kind}")
        if data["tags"]:
            click.echo("  tags:")
            for tag, n in data["tags"].items():
                click.echo(f"    {n:>4}  #{tag}")
        click.echo(f"  observations: {obs['total']}  ({_ts(obs['oldest'])} → {_ts(obs['newest'])})")
        if obs["total"]:
            click.echo(
                f"    avg weight: {obs['avg_weight']}  avg confidence: {obs['avg_confidence']}"
            )

    out.emit(data, text_fn=_render)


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

    def _render() -> None:
        if not facts and not obs:
            click.echo(f"no matches found for '{query}'")
            return
        if facts:
            click.echo(f"# Matching Facts ({len(facts)})")
            for f in facts:
                click.echo(_fact_line(f))
        if obs:
            click.echo(f"# Matching Observations ({len(obs)})")
            for o in obs:
                click.echo(_obs_line(o))

    out.emit(
        {
            "query": query,
            "persona": ctx.obj,
            "facts": [vars(f) for f in facts],
            "observations": [vars(o) for o in obs],
        },
        text_fn=_render,
    )


@memory.command("forget")
@click.argument("fact_id", type=int)
@click.pass_context
@output_options
def memory_forget(ctx: click.Context, fact_id: int, out: OutputContext) -> None:
    """Delete a fact by id."""
    with _open_store(ctx.obj) as store:
        ok = store.forget_fact(fact_id)
    if not ok:
        if out.json:
            out.error(f"no fact with id {fact_id}", code="NOT_FOUND", exit_code=EXIT_ERROR)
        raise click.ClickException(f"no fact with id {fact_id}")
    out.emit(
        {"id": fact_id, "deleted": True, "persona": ctx.obj},
        text_fn=lambda: click.echo("forgotten"),
    )


@memory.command("forget-obs")
@click.argument("obs_id", type=int)
@click.pass_context
@output_options
def memory_forget_obs(ctx: click.Context, obs_id: int, out: OutputContext) -> None:
    """Delete an observation by id."""
    with _open_store(ctx.obj) as store:
        ok = store.forget_observation(obs_id)
    if not ok:
        if out.json:
            out.error(f"no observation with id {obs_id}", code="NOT_FOUND", exit_code=EXIT_ERROR)
        raise click.ClickException(f"no observation with id {obs_id}")
    out.emit(
        {"id": obs_id, "deleted": True, "persona": ctx.obj},
        text_fn=lambda: click.echo("forgotten"),
    )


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
    if fmt == "csv":
        payload = snapshot_to_csv(snapshot)
    elif fmt == "jsonl":
        payload = snapshot_to_jsonl(snapshot)
    else:
        payload = json.dumps(snapshot, indent=2, ensure_ascii=False)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload, encoding="utf-8")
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
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise click.ClickException(f"could not read snapshot: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise click.ClickException(f"could not read snapshot: {exc}. {_IMPORT_HINT}") from exc
    # A one-record jsonl export parses as JSON too; only a json snapshot has a version.
    if not isinstance(data, dict) or "version" not in data:
        raise click.ClickException(
            f"could not read snapshot: {path.name} is not a JSON snapshot. {_IMPORT_HINT}"
        )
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


_CONSOLIDATE_PROMPT = (
    "You are a memory-extraction tool. Below is a trace of one session between a user and "
    "their personal agent. Pull out any new, concrete, durable facts about the *user* worth "
    "remembering long-term (preferences, habits, environment, identity, recurring goals).\n\n"
    "Rules:\n"
    "- Only facts about the human user, not the agent or the task mechanics.\n"
    "- One fact per line, concise and declarative (e.g. 'User prefers dark mode', "
    "'User timezone is GMT+7').\n"
    "- No preamble, bullets, numbering, or commentary.\n"
    "- If there is nothing worth keeping, output exactly: None\n\n"
    "Session trace:\n{trace}"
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
    from ..agent.loop import DEFAULT_MODEL, run_agent
    from ..config import sakthai_home, sessions_dir

    s_dir = sessions_dir()
    logs = sorted(s_dir.glob("*.json")) if s_dir.is_dir() else []
    if not logs:
        out.emit(
            {"sessions_processed": 0, "facts_learned": 0, "persona": ctx.obj, "status": "no_logs"},
            text_fn=lambda: click.echo("No local session logs found."),
        )
        return

    state_file = sakthai_home() / "consolidated_sessions.json"
    processed: set[str] = set()
    if state_file.exists():
        try:
            processed = set(json.loads(state_file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            processed = set()

    pending = [f for f in logs if f.name not in processed][:limit]
    if not pending:
        out.emit(
            {
                "sessions_processed": 0,
                "facts_learned": 0,
                "persona": ctx.obj,
                "status": "already_consolidated",
            },
            text_fn=lambda: click.echo("All local sessions have already been consolidated."),
        )
        return

    if not out.json and not out.quiet:
        click.echo(f"Consolidating {len(pending)} session(s)...")
    extraction_model = model or DEFAULT_MODEL
    learned = 0
    sessions_processed = 0

    with _open_store(ctx.obj) as store:
        for f in pending:
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                msg = f"Skipping unreadable session log {f.name}: {exc}"
                if out.json:
                    out.warn(msg)
                elif not out.quiet:
                    click.echo(msg)
                continue

            task = data.get("task", "")
            result_text = (data.get("result") or {}).get("text", "")
            trace = f"User: {task}\nAgent: {result_text}"

            try:
                res = run_agent(
                    _CONSOLIDATE_PROMPT.format(trace=trace),
                    model=extraction_model,
                    max_iterations=1,
                    tools=(),
                )
            except Exception as exc:  # noqa: BLE001 - report and continue, never abort the batch
                msg = f"Error extracting from {f.name}: {exc}"
                if out.json:
                    out.warn(msg)
                elif not out.quiet:
                    click.echo(msg)
                continue

            for raw in res.text.strip().splitlines():
                line = raw.strip().lstrip("-*+ ").strip()
                if not line or line.lower() == "none" or line.startswith("#"):
                    continue
                store.add_fact(line, kind="consolidated", tags=["consolidated"])
                learned += 1

            processed.add(f.name)
            sessions_processed += 1

    try:
        state_file.write_text(json.dumps(sorted(processed), indent=2), encoding="utf-8")
    except OSError as exc:
        msg = f"Warning: could not save consolidation state: {exc}"
        if out.json:
            out.warn(msg)
        elif not out.quiet:
            click.echo(msg)

    out.emit(
        {
            "sessions_processed": sessions_processed,
            "pending_count": len(pending),
            "facts_learned": learned,
            "persona": ctx.obj,
        },
        text_fn=lambda: click.secho(
            f"consolidated {len(pending)} session(s), learned {learned} new fact(s)",
            fg="green",
            bold=True,
        ),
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
    from ..memory.store import Fact, Observation

    with _open_store(ctx.obj) as store:
        facts = cast(list[Fact], store.deduplicate_facts(detailed=True, dry_run=dry_run))
        obs = cast(
            list[Observation], store.deduplicate_observations(detailed=True, dry_run=dry_run)
        )

    def _render() -> None:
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

    out.emit(
        {
            "dry_run": dry_run,
            "facts_count": len(facts),
            "observations_count": len(obs),
            "duplicate_facts": [vars(f) for f in facts],
            "duplicate_observations": [vars(o) for o in obs],
            "persona": ctx.obj,
        },
        text_fn=_render,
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

    def _render() -> None:
        if not facts and not obs:
            click.echo("no matches found" if filtered else "(no persona has any memory yet)")
            return
        if facts:
            click.echo(f"# Facts ({len(facts)})")
            for sf in facts:
                click.echo(f"  [{sf.persona}] {_fact_line(sf.fact).strip()}")
        if obs:
            click.echo(f"# Observations ({len(obs)})")
            for so in obs:
                click.echo(f"  [{so.persona}] {_obs_line(so.observation).strip()}")

    out.emit(
        {
            "facts": [{"persona": sf.persona, **vars(sf.fact)} for sf in facts],
            "observations": [{"persona": so.persona, **vars(so.observation)} for so in obs],
        },
        text_fn=_render,
    )


def _redact_url(url: str | None) -> str | None:
    """A remote/endpoint URL safe to echo: embedded credentials and secret query values masked."""
    return config.redact_secrets(url) if url else url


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
    from ..memory.sync import sync_memory_to_git, sync_memory_via_http

    try:
        if supermemory:
            if not out.json and not out.quiet:
                click.echo("Running supermemory canonical regeneration...")
            import os
            import subprocess
            import sys

            from ..config import REPO_ROOT

            script = REPO_ROOT / "scripts" / "regenerate-supermemory-canonicals.py"
            cmd = [sys.executable, str(script), "--apply", "--quiet"]
            if out.json or out.quiet:
                child_env = os.environ.copy()
                if out.no_color:
                    child_env["NO_COLOR"] = "1"
                proc = subprocess.run(
                    cmd,
                    env=child_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    detail = "\n".join(
                        s for s in ((proc.stderr or "").strip(), (proc.stdout or "").strip()) if s
                    )
                    msg = (
                        f"Supermemory canonical regeneration failed (exit {proc.returncode}): "
                        f"{detail}"
                        if detail
                        else f"Supermemory canonical regeneration failed with exit code "
                        f"{proc.returncode}"
                    )
                    if out.json:
                        out.error(
                            msg,
                            code="SUPERMEMORY_FAILED",
                            details={
                                "returncode": proc.returncode,
                                "stdout": proc.stdout or "",
                                "stderr": proc.stderr or "",
                            },
                            exit_code=EXIT_ERROR,
                        )
                        return
                    raise click.ClickException(msg)
            else:
                subprocess.run(cmd, check=True)
                click.echo("Supermemory deduplication complete.")

        if not out.json and not out.quiet:
            click.echo("Syncing memory...")
        if http_url:
            result = sync_memory_via_http(http_url, api_key=http_key)
        else:
            result = sync_memory_to_git(remote)
        out.emit(
            {
                "mode": "http" if http_url else "git",
                "remote": _redact_url(http_url or remote),
                "supermemory": supermemory,
                "result": result,
            },
            text_fn=lambda: click.echo(result),
        )
    except click.ClickException:
        raise
    except Exception as exc:
        raise click.ClickException(f"Sync failed: {exc}") from exc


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
    from ..memory.sync import pull_memory_from_git

    try:
        if not out.json and not out.quiet:
            click.echo("Pulling memory...")
        result = pull_memory_from_git(remote)
        out.emit(
            {"remote": _redact_url(remote), "result": result},
            text_fn=lambda: click.echo(result),
        )
    except Exception as exc:
        raise click.ClickException(f"Pull failed: {exc}") from exc
