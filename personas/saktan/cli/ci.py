"""The ``ci`` command group: audit, validate, and report on GitHub Actions workflows."""

from __future__ import annotations

from pathlib import Path

import click

from ..ci.audit import audit_workflows
from ._output import EXIT_ERROR, EXIT_OK, OutputContext, output_options


@click.group("ci")
def ci_cmd() -> None:
    """CI/CD pipeline and GitHub Actions workflow management."""


@ci_cmd.command("audit")
@click.option(
    "--repo-root",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=Path("."),
    help="Repository root directory containing .github/workflows.",
)
@click.option(
    "--report",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Write markdown audit report to specified file path.",
)
@click.option(
    "--strict",
    is_flag=True,
    default=False,
    help="Exit with code 1 if health score < 90 or auto-merge violations exist.",
)
@output_options
def audit_command(
    repo_root: Path,
    report: Path | None,
    strict: bool,
    out: OutputContext,
) -> None:
    """Audit all GitHub Actions workflows for security, concurrency, and performance."""
    result = audit_workflows(repo_root)

    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(result.to_markdown(), encoding="utf-8")
        if not out.json and not out.quiet:
            click.echo(f"Report written to: {report}")

    failed_strict = strict and (result.health_score < 90.0 or len(result.auto_merge_violations) > 0)
    exit_code = EXIT_ERROR if failed_strict else EXIT_OK

    def _render() -> None:
        click.echo("=" * 64)
        click.echo("  ⚙️  House of Sak — GitHub Actions CI/CD Audit")
        click.echo("=" * 64)
        click.echo(f"Total Workflows:          {result.total_workflows}")
        click.echo(f"Pull Request Triggers:    {result.pr_workflows_count}")
        click.echo(f"Scheduled (Cron) Triggers:{result.schedule_workflows_count}")
        click.echo(f"Push Triggers:            {result.push_workflows_count}")
        click.echo(f"Auto-Merge Violations:    {len(result.auto_merge_violations)}")
        click.echo(f"Unpinned Action Usages:   {len(result.unpinned_actions)}")
        click.echo("-" * 64)
        click.echo(f"Overall Health Score:     {result.health_score:.1f}%")
        click.echo("=" * 64)

        if result.auto_merge_violations:
            click.secho(
                f"\n⚠️  {len(result.auto_merge_violations)} auto-merge violation(s) detected! "
                "(Beer manual review mandated)",
                fg="red",
                bold=True,
            )

    out.emit(result.to_dict(), text_fn=_render, exit_code=exit_code)
