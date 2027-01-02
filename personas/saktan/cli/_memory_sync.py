"""Snapshot files and remotes, for ``sak memory export``, ``import``, ``sync`` and ``pull``."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import click

from .. import config
from ..memory.store import snapshot_to_csv, snapshot_to_jsonl
from ._output import EXIT_ERROR, OutputContext

_IMPORT_HINT = (
    "Only `memory export --format json` files can be imported; csv and jsonl exports are one-way."
)


def snapshot_text(snapshot: dict[str, Any], fmt: str) -> str:
    """SNAPSHOT as ``csv``, ``jsonl`` or, for any other FMT, the JSON that can be imported."""
    if fmt == "csv":
        return snapshot_to_csv(snapshot)
    if fmt == "jsonl":
        return snapshot_to_jsonl(snapshot)
    return json.dumps(snapshot, indent=2, ensure_ascii=False)


def read_snapshot(path: Path) -> dict[str, Any]:
    """Load a JSON snapshot, or say why PATH is not one."""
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
    return data


def redact_url(url: str | None) -> str | None:
    """A remote/endpoint URL safe to echo: embedded credentials and secret query values masked."""
    return config.redact_secrets(url) if url else url


def regenerate_canonicals(out: OutputContext) -> None:
    """Run the supermemory near-dedup script, keeping its output off a ``--json`` stdout."""
    script = config.REPO_ROOT / "scripts" / "regenerate-supermemory-canonicals.py"
    cmd = [sys.executable, str(script), "--apply", "--quiet"]
    if not out.json and not out.quiet:
        click.echo("Running supermemory canonical regeneration...")
        subprocess.run(cmd, check=True)
        click.echo("Supermemory deduplication complete.")
        return

    child_env = os.environ.copy()
    if out.no_color:
        child_env["NO_COLOR"] = "1"
    proc = subprocess.run(cmd, env=child_env, capture_output=True, text=True, check=False)
    if proc.returncode == 0:
        return
    stdout, stderr = proc.stdout or "", proc.stderr or ""
    detail = "\n".join(text for text in (stderr.strip(), stdout.strip()) if text)
    message = (
        f"Supermemory canonical regeneration failed (exit {proc.returncode}): {detail}"
        if detail
        else f"Supermemory canonical regeneration failed with exit code {proc.returncode}"
    )
    if out.json:
        out.error(
            message,
            code="SUPERMEMORY_FAILED",
            details={"returncode": proc.returncode, "stdout": stdout, "stderr": stderr},
            exit_code=EXIT_ERROR,
        )
    raise click.ClickException(message)


def sync_memory(
    out: OutputContext,
    *,
    remote: str | None,
    http_url: str | None,
    http_key: str | None,
    supermemory: bool,
) -> None:
    """Push a snapshot to HTTP_URL, or to the git REMOTE when none is given."""
    from ..memory.sync import sync_memory_to_git, sync_memory_via_http

    try:
        if supermemory:
            regenerate_canonicals(out)
        if not out.json and not out.quiet:
            click.echo("Syncing memory...")
        result = (
            sync_memory_via_http(http_url, api_key=http_key)
            if http_url
            else sync_memory_to_git(remote)
        )
    except click.ClickException:
        raise
    except Exception as exc:
        raise click.ClickException(f"Sync failed: {exc}") from exc
    out.emit(
        {
            "mode": "http" if http_url else "git",
            "remote": redact_url(http_url or remote),
            "supermemory": supermemory,
            "result": result,
        },
        text_fn=lambda: click.echo(result),
    )


def pull_memory(out: OutputContext, *, remote: str | None) -> None:
    """Merge the snapshot in the git REMOTE into local memory."""
    from ..memory.sync import pull_memory_from_git

    if not out.json and not out.quiet:
        click.echo("Pulling memory...")
    try:
        result = pull_memory_from_git(remote)
    except Exception as exc:
        raise click.ClickException(f"Pull failed: {exc}") from exc
    out.emit(
        {"remote": redact_url(remote), "result": result},
        text_fn=lambda: click.echo(result),
    )
