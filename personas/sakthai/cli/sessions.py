"""CLI commands to inspect and clean up past agent sessions."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

import click

from ..config import sessions_dir
from ..memory.session_search import read_session_text, search_sessions, session_files
from ._complete import complete_session
from ._output import EXIT_ERROR, EXIT_USAGE, OutputContext, output_options


def _fmt_dt(ts: float | None) -> str:
    """Format a session timestamp for table output, or empty string."""
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")


def parse_duration(val: str) -> float:
    """Parse duration string like '30d' or '12h' into seconds."""
    if not val:
        raise ValueError("Empty duration")
    unit = val[-1].lower()
    try:
        amount = float(val[:-1])
    except ValueError as exc:
        raise ValueError(f"Invalid duration format: '{val}'") from exc

    if unit == "d":
        return amount * 86400
    elif unit == "h":
        return amount * 3600
    elif unit == "m":
        return amount * 60
    elif unit == "s":
        return amount
    else:
        raise ValueError(f"Unknown duration unit '{unit}' (use d, h, m, s)")


@click.group()
def sessions() -> None:
    """Manage past agent sessions."""


@sessions.command("list")
@click.option(
    "--limit",
    default=20,
    show_default=True,
    type=click.IntRange(min=1),
    help="Limit number of sessions shown.",
)
@output_options
def sessions_list(limit: int, out: OutputContext) -> None:
    """List past agent sessions."""
    dir_path = sessions_dir()
    files = (
        sorted(session_files(dir_path), key=lambda p: p.name, reverse=True)
        if dir_path.exists()
        else []
    )

    items: list[dict[str, Any]] = []
    for f in files:
        if len(items) >= limit:
            break
        try:
            data = json.loads(read_session_text(f))
        except (json.JSONDecodeError, OSError):
            continue
        usage = data.get("usage") or {}
        items.append(
            {
                "session_id": f.stem,
                "timestamp": data.get("timestamp"),
                "datetime": _fmt_dt(data.get("timestamp")),
                "model": data.get("model", ""),
                "total_tokens": usage.get("total_tokens", 0) or 0,
                "task": data.get("task", ""),
            }
        )

    def _render() -> None:
        if not files:
            click.echo("No sessions found.")
            return
        click.secho(
            f"{'Session ID':<45} {'Date/Time':<19} {'Model':<18} {'Tokens':<10} {'Task':<50}",
            bold=True,
        )
        click.echo("-" * 140)
        for item in items:
            task = str(item["task"])
            if len(task) > 50:
                task = task[:47] + "..."
            model = str(item["model"])
            if len(model) > 18:
                model = model[:15] + "..."
            click.echo(
                f"{item['session_id']:<45} {item['datetime']:<19} "
                f"{model:<18} {str(item['total_tokens']):<10} {task:<50}"
            )

    out.emit({"sessions": items, "count": len(items)}, text_fn=_render)


@sessions.command("show")
@click.argument("session_id", shell_complete=complete_session)
@output_options
def sessions_show(session_id: str, out: OutputContext) -> None:
    """Show detailed log of a session by its ID."""
    dir_path = sessions_dir()
    target = dir_path / f"{session_id}.json"
    if target.parent != dir_path:
        raise click.BadParameter("must be a session ID, not a path.", param_hint="SESSION_ID")
    if target.is_symlink():
        raise click.BadParameter("is a symlink, not a session log.", param_hint="SESSION_ID")
    if not target.exists():
        if out.json:
            out.error(f"Session '{session_id}' not found.", code="NOT_FOUND", exit_code=EXIT_ERROR)
        raise click.ClickException(f"Session '{session_id}' not found.")

    try:
        data = json.loads(read_session_text(target))
    except Exception as exc:
        raise click.ClickException(f"Failed to read session file: {exc}") from exc

    dt_str = _fmt_dt(data.get("timestamp"))

    def _render() -> None:
        click.secho("=== Session Summary ===", bold=True, fg="cyan")
        click.echo(f"ID:         {session_id}")
        click.echo(f"Date/Time:  {dt_str}")
        click.echo(f"Model:      {data.get('model', '')}")

        usage = data.get("usage") or {}
        click.echo(
            f"Tokens:     {usage.get('total_tokens', 0)} "
            f"(Input: {usage.get('input_tokens', 0)}, Output: {usage.get('output_tokens', 0)})"
        )
        click.echo(f"Task:       {data.get('task', '')}")

        result = data.get("result") or {}
        click.echo()
        click.secho("=== Result ===", bold=True, fg="cyan")
        click.echo(f"Iterations:  {result.get('iterations', 0)}")
        click.echo(f"Stop Reason: {result.get('stop_reason', '')}")
        click.echo("Response:")
        click.echo(result.get("text", ""))

        click.echo()
        click.secho("=== Messages Trace ===", bold=True, fg="cyan")
        for msg in data.get("messages", []):
            role = msg.get("role")
            click.secho(
                f"\n=== {role.upper()} ===",
                fg="blue" if role == "user" else "green",
                bold=True,
            )
            content = msg.get("content")
            if isinstance(content, list):
                for block in content:
                    b_type = block.get("type")
                    if b_type == "text":
                        click.echo(block.get("text", ""))
                    elif b_type == "tool_use":
                        name = block.get("name", "")
                        args = block.get("input", {})
                        tool_id = block.get("id", "")
                        click.secho(f"  Tool Use: {name}({args}) [id: {tool_id}]", fg="yellow")
                    elif b_type == "tool_result":
                        tool_id = block.get("tool_use_id", "")
                        result_text = block.get("content", "")
                        is_error = block.get("is_error", False)
                        fg_color = "red" if is_error else "magenta"
                        click.secho(f"  Tool Result [id: {tool_id}]:", fg=fg_color)
                        click.echo(f"    {result_text}")
            else:
                click.echo(content)

    out.emit({"session_id": session_id, "datetime": dt_str, **data}, text_fn=_render)


@sessions.command("search")
@click.argument("query")
@click.option(
    "--limit",
    default=20,
    show_default=True,
    type=click.IntRange(min=1),
    help="Maximum sessions to show.",
)
@output_options
def sessions_search(query: str, limit: int, out: OutputContext) -> None:
    """Search past sessions by content (task, final answer, and tool calls)."""
    try:
        matches = search_sessions(query, limit=limit)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    def _render() -> None:
        if not matches:
            click.echo("No matching sessions found.")
            return
        click.secho(f"{'Session ID':<45} {'Date/Time':<19} {'Snippet':<70}", bold=True)
        click.echo("-" * 140)
        for m in matches:
            click.echo(f"{m.session_id:<45} {_fmt_dt(m.timestamp):<19} {m.matched_snippet:<70}")

    out.emit(
        {
            "query": query,
            "matches": [
                {
                    "session_id": m.session_id,
                    "timestamp": m.timestamp,
                    "datetime": _fmt_dt(m.timestamp),
                    "matched_snippet": m.matched_snippet,
                }
                for m in matches
            ],
            "count": len(matches),
        },
        text_fn=_render,
    )


@sessions.command("clean")
@click.option(
    "--older-than",
    default="30d",
    show_default=True,
    help="Clean sessions older than duration (e.g. 30d, 12h, 60m).",
)
@click.option("--yes", "-y", is_flag=True, help="Confirm deletion without prompting.")
@output_options
def sessions_clean(older_than: str, yes: bool, out: OutputContext) -> None:
    """Delete old session log files."""
    try:
        cutoff_seconds = parse_duration(older_than)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    dir_path = sessions_dir()
    if not dir_path.exists():
        out.emit(
            {
                "older_than": older_than,
                "matched": 0,
                "deleted": 0,
                "failed": 0,
                "aborted": False,
            },
            text_fn=lambda: click.echo("No sessions directory found."),
        )
        return

    now = time.time()
    cutoff_ts = now - cutoff_seconds

    files_to_delete = []
    for p in dir_path.glob("*.json"):
        try:
            ts_part = p.stem.split("_")[0]
            ts = float(ts_part)
        except Exception:
            ts = p.stat().st_mtime

        if ts < cutoff_ts:
            files_to_delete.append(p)

    if not files_to_delete:
        out.emit(
            {
                "older_than": older_than,
                "matched": 0,
                "deleted": 0,
                "failed": 0,
                "aborted": False,
            },
            text_fn=lambda: click.echo("No sessions matched the clean criteria."),
        )
        return

    if not out.json and not out.quiet:
        click.echo(f"Found {len(files_to_delete)} session(s) older than {older_than}.")
    if not yes:
        if out.json:
            out.error(
                "Confirmation required; pass --yes with --json.",
                code="CONFIRMATION_REQUIRED",
                exit_code=EXIT_USAGE,
            )
        if not click.confirm("Are you sure you want to delete them?"):
            out.emit(
                {
                    "older_than": older_than,
                    "matched": len(files_to_delete),
                    "deleted": 0,
                    "failed": 0,
                    "aborted": True,
                },
                text_fn=lambda: click.echo("Aborted."),
            )
            return

    deleted = 0
    failed = 0
    for p in files_to_delete:
        try:
            p.unlink()
            deleted += 1
        except Exception as exc:
            failed += 1
            msg = f"Failed to delete {p.name}: {exc}"
            if out.json:
                out.warn(msg)
            elif not out.quiet:
                click.echo(msg)

    out.emit(
        {
            "older_than": older_than,
            "matched": len(files_to_delete),
            "deleted": deleted,
            "failed": failed,
            "aborted": False,
        },
        text_fn=lambda: click.echo(f"Successfully deleted {deleted} session log file(s)."),
    )
