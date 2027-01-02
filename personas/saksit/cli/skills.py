"""Commands to discover and inspect skills."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import click
import yaml

from ..config import LIBRARY_DIR, PERSONAS_DIR, SKILLS_DIR, sakking_skills_dir
from ..sakking_skills import sync_sakking_skills
from ..skills import (
    PERSONA_SKILL_PREFIXES,
    SHARED_SKILL_PREFIX,
    build_catalog,
    collect_skills,
    find_skill,
    naming_violations,
    validate_tree,
)
from ._output import EXIT_ERROR, EXIT_OK, OutputContext, output_options

# A skill name becomes a directory name, so it must not hold a separator or start with a dot.
_SKILL_SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


@click.group()
def skills() -> None:
    """Discover and inspect SakThai skills."""


def _roots(source: str) -> tuple[Path, ...]:
    # Read the module-level dirs so tests can monkeypatch them.
    if source == "skills":
        return (SKILLS_DIR,)
    if source == "library":
        return (LIBRARY_DIR,)
    return (SKILLS_DIR, LIBRARY_DIR)


def _complete_listed_skill(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[str]:
    """Complete the names ``skills show`` can find."""
    try:
        found = collect_skills(*_roots("all"))
    except (OSError, ValueError):
        return []
    return [s.name for s in found if s.name.startswith(incomplete)]


_SOURCE_OPTION = click.option(
    "--source",
    type=click.Choice(["all", "skills", "library"]),
    default="all",
    show_default=True,
    help="Which skill root(s) to scan.",
)


@skills.command("list")
@click.option("--category", default=None, help="Filter by category.")
@_SOURCE_OPTION
@output_options
def skills_list(category: str | None, source: str, out: OutputContext) -> None:
    """List skills grouped by category."""
    catalog = build_catalog(*_roots(source))
    if category:
        catalog = [g for g in catalog if g["category"] == category]
    total = sum(g["count"] for g in catalog)
    flat_skills = [{"category": g["category"], **s} for g in catalog for s in g.get("skills", [])]

    def _render() -> None:
        if not catalog:
            click.echo(f"no skills in category '{category}'" if category else "(no skills found)")
            return
        click.secho(
            f"{total} skill(s) across {len(catalog)} categor{'y' if len(catalog) == 1 else 'ies'}\n",
            bold=True,
        )
        for group in catalog:
            entries: list[dict[str, Any]] = group["skills"]
            name_w = max(max(len(str(s["name"])) for s in entries), 4)
            click.secho(f"{group['category']}  ({group['count']})", fg="cyan", bold=True)
            for s in entries:
                desc = str(s["description"] or "")
                if len(desc) > 60:
                    desc = desc[:59] + "…"
                click.echo(f"  {str(s['name']):<{name_w}}  {str(s['version'] or ''):<8}  {desc}")
            click.echo()

    out.emit(
        {
            "skills": flat_skills,
            "categories": catalog,
            "total": total,
            "category": category,
            "source": source,
        },
        text_fn=_render,
    )


@skills.command("show")
@click.argument("name", shell_complete=_complete_listed_skill)
@output_options
def skills_show(name: str, out: OutputContext) -> None:
    """Show full metadata and body of skill NAME."""
    skill = find_skill(name, *_roots("all"))
    if skill is None:
        if out.json:
            out.error(f"skill '{name}' not found", code="NOT_FOUND", exit_code=EXIT_ERROR)
        raise click.ClickException(f"skill '{name}' not found")

    def _fmt(values: list[str] | None) -> str:
        return ", ".join(values) if values else "(none)"

    source = "library" if LIBRARY_DIR in skill.path.parents else "skills"

    def _render() -> None:
        click.echo(f"name:      {skill.name}")
        click.echo(f"category:  {skill.category or '(none)'}")
        click.echo(f"version:   {skill.version or '(none)'}")
        click.echo(f"source:    {source}")
        click.echo(f"platforms: {_fmt(skill.platforms)}")
        click.echo(f"tags:      {_fmt(skill.tags)}")
        click.echo(f"related:   {_fmt(skill.related_skills)}")
        click.echo(f"path:      {skill.path}")
        if skill.body:
            click.echo()
            click.echo(skill.body)

    out.emit(
        {
            "name": skill.name,
            "category": skill.category,
            "version": skill.version,
            "source": source,
            "platforms": list(skill.platforms or []),
            "tags": list(skill.tags or []),
            "related_skills": list(skill.related_skills or []),
            "path": str(skill.path),
            "body": skill.body,
        },
        text_fn=_render,
    )


@skills.command("validate")
@_SOURCE_OPTION
@click.option(
    "--naming",
    is_flag=True,
    help="Check persona skill names against the convention (shared=Sak-, persona=Sak<Name>-).",
)
@output_options
def skills_validate(source: str, naming: bool, out: OutputContext) -> None:
    """Validate skill frontmatter; exit 1 if any errors are found.

    With ``--naming`` it instead audits the persona trees under ``personas/``
    against the naming convention (folder==name, layer prefix, length cap).
    """
    if naming:
        violations = _naming_violations()
        valid = not violations

        def _render_naming() -> None:
            if valid:
                click.echo("ok  persona skill names follow the convention")
                return
            for path, message in violations:
                click.echo(f"naming: {path}: {message}")
            click.echo(f"\n{len(violations)} naming issue(s) found")

        out.emit(
            {
                "mode": "naming",
                "valid": valid,
                "count": len(violations),
                "violations": [{"path": str(p), "message": m} for p, m in violations],
            },
            text_fn=_render_naming,
            exit_code=EXIT_OK if valid else EXIT_ERROR,
        )
        return

    roots = _roots(source)
    errors = validate_tree(*roots)
    valid = not errors
    validated_count = len(collect_skills(*roots)) if valid else 0

    def _render_frontmatter() -> None:
        if valid:
            click.echo(f"ok  {validated_count} skills validated")
            return
        for path, message in errors:
            click.echo(f"error: {path}: {message}")
        click.echo(f"\n{len(errors)} error(s) found")

    out.emit(
        {
            "mode": "frontmatter",
            "source": source,
            "valid": valid,
            "validated_count": validated_count,
            "count": len(errors),
            "errors": [{"path": str(p), "message": m} for p, m in errors],
        },
        text_fn=_render_frontmatter,
        exit_code=EXIT_OK if valid else EXIT_ERROR,
    )


def _naming_violations() -> list[tuple[Path, str]]:
    """Naming-convention violations across the shared library and every persona overlay.

    ``naming_violations`` skips a SKILL.md it cannot parse (parse errors belong to
    ``validate_tree``), and nothing else validates the persona overlays' frontmatter.
    A skill with broken YAML or no ``name:`` cannot be resolved at all, so it would
    otherwise pass this audit silently; the same roots' parse errors are reported here.
    """
    roots = [(PERSONAS_DIR / "shared" / "skills", SHARED_SKILL_PREFIX)]
    roots += [
        (PERSONAS_DIR / persona / "skills", prefix)
        for persona, prefix in PERSONA_SKILL_PREFIXES.items()
    ]
    found: list[tuple[Path, str]] = []
    for root, prefix in roots:
        found.extend(naming_violations(root, prefix=prefix))
    found.extend(validate_tree(*(root for root, _ in roots)))
    return found


@skills.command("create")
@click.argument("name")
@click.option("--category", default="general", help="Skill category.")
@click.option("--description", default="A new SakThai skill.", help="Skill description.")
@click.option(
    "--persona",
    type=click.Choice(["shared", *PERSONA_SKILL_PREFIXES]),
    default=None,
    help="Apply the naming-convention prefix for this owner (shared=Sak-, persona=Sak<Name>-).",
)
@output_options
def skills_create(
    name: str, category: str, description: str, persona: str | None, out: OutputContext
) -> None:
    """Scaffold a new skill directory with a template SKILL.md under skills/.

    With ``--persona`` the slug is prefixed per the naming convention so the new
    skill passes ``skills validate --naming``.
    """
    slug = name.lower().replace("_", "-").replace(" ", "-")
    if not _SKILL_SLUG_RE.fullmatch(slug):
        raise click.BadParameter(
            "use letters, digits, spaces, '-', '_' and '.', starting with a letter or digit.",
            param_hint="NAME",
        )
    if persona is not None:
        prefix = SHARED_SKILL_PREFIX if persona == "shared" else PERSONA_SKILL_PREFIXES[persona]
        prefix_lower = prefix.lower()
        if slug.startswith(prefix_lower):
            slug = slug[len(prefix_lower) :]
        slug = f"{prefix}{slug}"
    skill_dir = SKILLS_DIR / slug
    if skill_dir.exists():
        raise click.ClickException(f"skill directory '{skill_dir}' already exists")
    skill_dir.mkdir(parents=True, exist_ok=True)
    front_matter = yaml.safe_dump(
        {
            "name": slug,
            "category": category,
            "description": description,
            "version": "1.0.0",
            "platforms": ["python", "shell"],
            "metadata": {"sakthai": {"tags": ["custom"], "related_skills": []}},
        },
        sort_keys=False,
        allow_unicode=True,
    )
    template = f"""---
{front_matter}---

# {name}

Describe how this skill works and its instructions here.
"""
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text(template, encoding="utf-8")
    out.emit(
        {
            "name": slug,
            "category": category,
            "description": description,
            "persona": persona,
            "path": str(skill_md),
        },
        text_fn=lambda: click.secho(f"created skill template → {skill_md}", fg="green"),
    )


@skills.command("sync-sakking")
@click.option(
    "--sakking-home",
    "sakking_root",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="SakKing skills dir (default: $SAKKING_HOME/skills or ~/.sakking/skills).",
)
@click.option("--dry-run", is_flag=True, help="Report what would change without writing.")
@output_options
def skills_sync_sakking(sakking_root: Path | None, dry_run: bool, out: OutputContext) -> None:
    """Import skills SakKing has learned into skills/ as sakthai- skills."""
    source = sakking_root if sakking_root is not None else sakking_skills_dir()
    if not source.is_dir():
        if out.json:
            out.error(
                f"SakKing skills dir not found: {source}",
                code="NOT_FOUND",
                exit_code=EXIT_ERROR,
            )
        raise click.ClickException(f"SakKing skills dir not found: {source}")
    outcome = sync_sakking_skills(source, SKILLS_DIR, dry_run=dry_run)

    def _render() -> None:
        verb = "would sync" if dry_run else "synced"
        click.secho(f"{verb} {outcome.total} learned skill(s) from {source}", bold=True)
        for slug in outcome.created:
            click.secho(f"  + {slug}", fg="green")
        for slug in outcome.updated:
            click.secho(f"  ~ {slug}", fg="yellow")
        if outcome.unchanged:
            click.echo(f"  ({len(outcome.unchanged)} unchanged)")

    out.emit(
        {
            "source": str(source),
            "dry_run": dry_run,
            "total": outcome.total,
            "created": list(outcome.created),
            "updated": list(outcome.updated),
            "unchanged": list(outcome.unchanged),
        },
        text_fn=_render,
    )
