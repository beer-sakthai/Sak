"""Hugging Face CLI commands: info, download, card validation, and scaffolding."""

from __future__ import annotations

from pathlib import Path

import click

from ..hf import (
    hf_download,
    hf_info,
    hf_scaffold_card,
    hf_validate_any_card,
)
from ._output import EXIT_ERROR, EXIT_OK, OutputContext, output_options


@click.group("hf")
def hf_cmd() -> None:
    """Hugging Face Hub operations."""


@hf_cmd.command("info")
@click.argument("repo_id")
def hf_info_cmd(repo_id: str) -> None:
    """Show HF model info for REPO_ID."""
    click.echo(hf_info(repo_id))


@hf_cmd.command("download")
@click.argument("repo_id")
@click.option(
    "--revision",
    required=True,
    type=str,
    help="Immutable 40-character hexadecimal commit SHA to download.",
)
def hf_download_cmd(repo_id: str, revision: str) -> None:
    """Download HF model REPO_ID at pinned REVISION into local SakThai cache."""
    click.echo(hf_download(repo_id, revision=revision))


@hf_cmd.command("validate-card")
@click.argument("card_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--type",
    "card_type",
    type=click.Choice(["auto", "model", "dataset", "space"]),
    default="auto",
    show_default=True,
    help="Target repository type for validation.",
)
@output_options
def hf_validate_card_cmd(card_path: Path, card_type: str, out: OutputContext) -> None:
    """Validate YAML frontmatter metadata in a Hugging Face README card."""
    target_type = None if card_type == "auto" else card_type
    result = hf_validate_any_card(card_path, repo_type=target_type)
    valid = bool(result.get("valid", False))

    def _render() -> None:
        if valid:
            click.echo(f"Card metadata for '{card_path}' is VALID ({result.get('card_type')}).")
            warnings = result.get("warnings", [])
            if warnings:
                click.echo("Warnings:")
                for w in warnings:
                    click.echo(f"  - {w}")
        else:
            click.echo(
                f"Card metadata for '{card_path}' is INVALID ({result.get('card_type')}):",
                err=True,
            )
            for e in result.get("errors", []):
                click.echo(f"  - {e}", err=True)
            warnings = result.get("warnings", [])
            if warnings:
                click.echo("Warnings:", err=True)
                for w in warnings:
                    click.echo(f"  - {w}", err=True)

    out.emit(
        result,
        text_fn=_render,
        exit_code=EXIT_OK if valid else EXIT_ERROR,
    )


@hf_cmd.command("scaffold-card")
@click.option(
    "--type",
    "repo_type",
    type=click.Choice(["dataset", "space", "model"]),
    default="dataset",
    show_default=True,
    help="Repository asset type to scaffold.",
)
@click.option(
    "--preset",
    type=str,
    default="instruction-tuning",
    show_default=True,
    help="Domain preset (e.g. instruction-tuning, dpo-preference, gradio-demo, streamlit-app, text-generation).",
)
@click.option(
    "--title",
    type=str,
    default="My Project",
    show_default=True,
    help="Human-readable title of the asset.",
)
@click.option(
    "--license",
    "license_id",
    type=str,
    default="apache-2.0",
    show_default=True,
    help="License identifier (e.g. apache-2.0, mit).",
)
@click.option(
    "--languages",
    "-l",
    type=str,
    default="th,en",
    show_default=True,
    help="Comma-separated language codes.",
)
@click.option(
    "--tags",
    "-t",
    type=str,
    default="",
    help="Comma-separated custom tags.",
)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Output file path to write generated card README.",
)
@output_options
def hf_scaffold_card_cmd(
    repo_type: str,
    preset: str,
    title: str,
    license_id: str,
    languages: str,
    tags: str,
    output_path: Path | None,
    out: OutputContext,
) -> None:
    """Scaffold a production-grade Hugging Face card with valid YAML frontmatter."""
    lang_list = [ln.strip() for ln in languages.split(",") if ln.strip()]
    tag_list = [tg.strip() for tg in tags.split(",") if tg.strip()] if tags else None

    content = hf_scaffold_card(
        repo_type=repo_type,
        preset=preset,
        title=title,
        license=license_id,
        languages=lang_list,
        tags=tag_list,
        output_path=output_path,
    )

    report = {
        "valid": True,
        "repo_type": repo_type,
        "preset": preset,
        "title": title,
        "output_path": str(output_path) if output_path else None,
        "char_count": len(content),
    }

    def _render() -> None:
        if output_path:
            click.echo(f"Scaffolded {repo_type} card ({preset}) successfully to {output_path}")
        else:
            click.echo(content)

    out.emit(report, text_fn=_render)
