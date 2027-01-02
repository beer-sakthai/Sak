"""Shell-completion callbacks: personas, providers, session IDs and skill names.

Each runs in a new process every time the user presses TAB, so these read only
local files, never the network or the memory database, and never raise: an
error would print over the command line being typed.
"""

from __future__ import annotations

import os
from collections.abc import Iterable

import click

from ..config import PERSONA_NAMES, sessions_dir

_MAX_SESSIONS = 50


def _matching(names: Iterable[str], incomplete: str) -> list[str]:
    return [name for name in names if name.startswith(incomplete)]


def complete_persona(_ctx: click.Context, _param: click.Parameter, incomplete: str) -> list[str]:
    """Names of the Sak Family personas."""
    return _matching(PERSONA_NAMES, incomplete)


def complete_persona_list(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    """Comma-separated persona names: completes the last one, leaving out those already typed."""
    typed, comma, last = incomplete.rpartition(",")
    used = {name.strip() for name in typed.split(",")}
    left = [name for name in PERSONA_NAMES if name not in used]
    return [f"{typed}{comma}{name}" for name in _matching(left, last)]


def complete_provider(_ctx: click.Context, _param: click.Parameter, incomplete: str) -> list[str]:
    """Names of the providers ``sak login`` supports."""
    from ..oauth import OAUTH_PROVIDERS

    return _matching(sorted(OAUTH_PROVIDERS), incomplete)


def complete_session(_ctx: click.Context, _param: click.Parameter, incomplete: str) -> list[str]:
    """IDs of the newest saved sessions. Reads file names only, not the logs."""
    try:
        with os.scandir(sessions_dir()) as entries:
            files = [entry.name for entry in entries if not entry.is_symlink()]
    except OSError:
        return []
    ids = sorted((name[:-5] for name in files if name.endswith(".json")), reverse=True)
    return _matching(ids, incomplete)[:_MAX_SESSIONS]


def complete_skill(ctx: click.Context, _param: click.Parameter, incomplete: str) -> list[str]:
    """Skill names ``--with-skills`` accepts, for ``--persona`` when it is already typed."""
    from ..skills import collect_skills, default_skill_roots

    try:
        found = collect_skills(*default_skill_roots(ctx.params.get("persona")))
    except (OSError, ValueError):
        return []
    return _matching((skill.name for skill in found), incomplete)


__all__ = [
    "complete_persona",
    "complete_persona_list",
    "complete_provider",
    "complete_session",
    "complete_skill",
]
