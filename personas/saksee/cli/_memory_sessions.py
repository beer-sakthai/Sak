"""Finding facts in text, for ``sak learn --file`` and ``sak memory consolidate-sessions``."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import click

from .. import config
from ..memory.session_search import read_session_text, session_files
from ..memory.store import MemoryStore
from ._output import OutputContext

CONSOLIDATE_PROMPT = (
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


def parse_fact_file(text: str) -> list[str]:
    """One fact per line of a text or Markdown file, without its bullet or number.

    Blank lines and lines that start with ``#`` are left out.
    """
    facts: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        number, dot, rest = line.partition(".")
        if line.startswith(("- ", "* ", "+ ")):
            line = line[2:].strip()
        elif dot and number.isdigit() and rest.startswith(" "):
            line = rest.strip()
        facts.append(line)
    return facts


def parse_extracted_facts(reply: str) -> list[str]:
    """The facts in a model's answer to :data:`CONSOLIDATE_PROMPT`."""
    lines = (raw.strip().lstrip("-*+ ").strip() for raw in reply.strip().splitlines())
    return [line for line in lines if line and line.lower() != "none" and not line.startswith("#")]


def load_processed(state_file: Path) -> set[str]:
    """Names of the logs already mined; empty when STATE_FILE is missing or damaged."""
    try:
        return set(json.loads(state_file.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):  # TypeError: JSON, but not a list of names
        return set()


def mine_sessions(
    logs: list[Path], store: MemoryStore, *, model: str | None, report: Callable[[str], None]
) -> tuple[list[str], int]:
    """Ask a model for the facts in each of LOGS and add them to STORE.

    Returns the names of the logs that were mined and the number of facts
    learned. A log that fails is passed to REPORT and left for the next run.
    """
    from ..agent.loop import DEFAULT_MODEL, run_agent

    mined: list[str] = []
    learned = 0
    for log in logs:
        try:
            data = json.loads(read_session_text(log))
        except (OSError, ValueError) as exc:
            report(f"Skipping unreadable session log {log.name}: {exc}")
            continue
        answer = (data.get("result") or {}).get("text", "")
        trace = f"User: {data.get('task', '')}\nAgent: {answer}"
        try:
            reply = run_agent(
                CONSOLIDATE_PROMPT.format(trace=trace),
                model=model or DEFAULT_MODEL,
                max_iterations=1,
                tools=(),
            )
        except Exception as exc:  # noqa: BLE001 - report and continue, never abort the batch
            report(f"Error extracting from {log.name}: {exc}")
            continue
        for fact in parse_extracted_facts(reply.text):
            store.add_fact(fact, kind="consolidated", tags=["consolidated"])
            learned += 1
        mined.append(log.name)
    return mined, learned


def _note(out: OutputContext, message: str) -> None:
    """Report a problem that does not stop the command."""
    if out.json:
        out.warn(message)
    elif not out.quiet:
        click.echo(message)


def consolidate_sessions(
    out: OutputContext,
    open_store: Callable[[], MemoryStore],
    *,
    persona: str | None,
    limit: int,
    model: str | None,
) -> None:
    """Mine up to LIMIT session logs that no earlier run has mined, and remember which."""
    directory = config.sessions_dir()
    logs = session_files(directory) if directory.is_dir() else []
    if not logs:
        out.emit(
            {"sessions_processed": 0, "facts_learned": 0, "persona": persona, "status": "no_logs"},
            text_fn=lambda: click.echo("No local session logs found."),
        )
        return

    state_file = config.sakthai_home() / "consolidated_sessions.json"
    processed = load_processed(state_file)
    pending = [log for log in logs if log.name not in processed][:limit]
    if not pending:
        out.emit(
            {
                "sessions_processed": 0,
                "facts_learned": 0,
                "persona": persona,
                "status": "already_consolidated",
            },
            text_fn=lambda: click.echo("All local sessions have already been consolidated."),
        )
        return

    if not out.json and not out.quiet:
        click.echo(f"Consolidating {len(pending)} session(s)...")
    with open_store() as store:
        mined, learned = mine_sessions(
            pending, store, model=model, report=lambda message: _note(out, message)
        )
    try:
        state_file.write_text(
            json.dumps(sorted(processed.union(mined)), indent=2), encoding="utf-8"
        )
    except OSError as exc:
        _note(out, f"Warning: could not save consolidation state: {exc}")

    out.emit(
        {
            "sessions_processed": len(mined),
            "pending_count": len(pending),
            "facts_learned": learned,
            "persona": persona,
        },
        text_fn=lambda: click.secho(
            f"consolidated {len(pending)} session(s), learned {learned} new fact(s)",
            fg="green",
            bold=True,
        ),
    )
