"""CLI commands for ServiceQuoteBot client provisioning, management, and verification."""

from __future__ import annotations

import sys
from typing import Any

import click
from rich.table import Table

from ..client.manager import (
    get_client_dir,
    list_clients,
    load_client,
    onboard_client,
)
from ..client.models import ClientConfig
from ..client.verifier import run_client_verification
from ._output import EXIT_ERROR, EXIT_OK, EXIT_USAGE, OutputContext, output_options


@click.group(name="client")
def client_cmd() -> None:
    """ServiceQuoteBot client provisioning, management, and verification."""


@client_cmd.command(name="list")
@output_options
def list_cmd(out: OutputContext) -> None:
    """List all provisioned ServiceQuoteBot clients."""
    clients = list_clients()
    payload = [c.mask_sensitive() for c in clients]

    def _render() -> None:
        if not clients:
            out.console.print(
                "[yellow]No clients provisioned yet. Run 'sakthai client onboard' to provision one.[/yellow]"
            )
            return

        table = Table(
            title="Provisioned ServiceQuoteBot Clients", show_header=True, header_style="bold cyan"
        )
        table.add_column("Client ID", style="bold green")
        table.add_column("Company Name", style="white")
        table.add_column("Currency", style="cyan")
        table.add_column("Model / Provider", style="magenta")
        table.add_column("Port", style="yellow")
        table.add_column("Created", style="dim")

        for c in clients:
            model_str = f"{c.provider}:{c.model}"
            created_str = c.created_at[:10] if len(c.created_at) >= 10 else c.created_at
            table.add_row(
                c.client_id, c.company_name, c.currency, model_str, str(c.port), created_str
            )

        out.console.print(table)

    out.emit(payload, text_fn=_render)


@client_cmd.command(name="show")
@click.argument("client_id")
@output_options
def show_cmd(client_id: str, out: OutputContext) -> None:
    """Show details and paths for a provisioned client."""
    try:
        cfg = load_client(client_id)
    except Exception as exc:
        if out.json:
            out.error(str(exc), code="NOT_FOUND")
            return
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    client_dir = get_client_dir(cfg.client_id)
    payload = cfg.mask_sensitive()
    payload["workspace_dir"] = str(client_dir)
    payload["memory_db"] = str(client_dir / "data" / "memory.db")
    payload["env_file"] = str(client_dir / "client.env")

    def _render() -> None:
        out.console.print(
            f"\n[bold cyan]Client Workspace:[/bold cyan] [bold green]{cfg.client_id}[/bold green]"
        )
        out.console.print(f"[bold]Company Name:[/bold] {cfg.company_name}")
        out.console.print(f"[bold]Currency:[/bold] {cfg.currency}")
        out.console.print(f"[bold]Model / Provider:[/bold] {cfg.model} ({cfg.provider})")
        out.console.print(f"[bold]Port:[/bold] {cfg.port}")
        out.console.print(f"[bold]Price Book Source:[/bold] {cfg.price_book_path or '(None)'}")
        out.console.print(f"[bold]Workspace Dir:[/bold] {client_dir}")
        out.console.print(f"[bold]Memory Database:[/bold] {client_dir / 'data' / 'memory.db'}")
        out.console.print(f"[bold]Env File:[/bold] {client_dir / 'client.env'}\n")

    out.emit(payload, text_fn=_render)


@client_cmd.command(name="onboard")
@click.option("--client-id", help="Unique client slug identifier.")
@click.option("--company", "company_name", help="Company or business display name.")
@click.option(
    "--currency", default="USD", show_default=True, help="Currency code (USD, EUR, etc.)."
)
@click.option("--price-book", "price_book_path", help="Path to Markdown or CSV price book.")
@click.option("--telegram-token", default="", help="Telegram bot token.")
@click.option("--allowed-users", default="", help="Comma-separated Telegram user IDs.")
@click.option(
    "--model", default="anthropic/claude-3-5-sonnet", show_default=True, help="LLM model."
)
@click.option("--provider", default="anthropic", show_default=True, help="LLM provider.")
@click.option("--port", default=8080, type=int, show_default=True, help="Container/webhook port.")
@output_options
def onboard_cmd(
    client_id: str | None,
    company_name: str | None,
    currency: str,
    price_book_path: str | None,
    telegram_token: str,
    allowed_users: str,
    model: str,
    provider: str,
    port: int,
    out: OutputContext,
) -> None:
    """Provision a new client workspace and ingest their price book."""
    if not client_id:
        if out.json:
            out.error(
                "Missing required '--client-id' option when using --json.",
                code="USAGE_ERROR",
                exit_code=EXIT_USAGE,
            )
            return
        client_id = click.prompt("Client ID (slug, e.g. acme-plumbing)", type=str)
    if not company_name:
        if out.json:
            out.error(
                "Missing required '--company' option when using --json.",
                code="USAGE_ERROR",
                exit_code=EXIT_USAGE,
            )
            return
        company_name = click.prompt("Company Display Name", type=str)

    user_ids: tuple[int, ...] = ()
    if allowed_users.strip():
        try:
            user_ids = tuple(int(uid.strip()) for uid in allowed_users.split(",") if uid.strip())
        except ValueError:
            if out.json:
                out.error(
                    "allowed-users must be a comma-separated list of integers.",
                    code="USAGE_ERROR",
                    exit_code=EXIT_USAGE,
                )
                return
            click.echo("Error: allowed-users must be a comma-separated list of integers.", err=True)
            sys.exit(1)

    try:
        config = ClientConfig(
            client_id=client_id,
            company_name=company_name,
            currency=currency,
            price_book_path=price_book_path or "",
            telegram_bot_token=telegram_token,
            telegram_allowed_user_ids=user_ids,
            model=model,
            provider=provider,
            port=port,
        )
        res = onboard_client(config)
    except Exception as exc:
        if out.json:
            out.error(f"Error onboarding client: {exc}", code="CLI_ERROR")
            return
        click.echo(f"Error onboarding client: {exc}", err=True)
        sys.exit(1)

    payload: dict[str, Any] = {
        "client_id": res.client_id,
        "workspace_dir": res.workspace_dir,
        "env_file": res.env_file,
        "memory_db": res.memory_db,
        "ingested_facts_count": res.ingested_facts_count,
        "service_file": res.service_file,
        "compose_file": res.compose_file,
        "success": res.success,
    }

    def _render() -> None:
        out.console.print(
            f"\n[bold green]✅ Successfully Onboarded Client:[/bold green] [bold cyan]{res.client_id}[/bold cyan]"
        )
        out.console.print(f"  • [bold]Workspace:[/bold] {res.workspace_dir}")
        out.console.print(f"  • [bold]Memory DB:[/bold] {res.memory_db}")
        out.console.print(f"  • [bold]Price Facts Ingested:[/bold] {res.ingested_facts_count}")
        out.console.print(f"  • [bold]Systemd Unit:[/bold] {res.service_file}")
        out.console.print(f"  • [bold]Docker Compose:[/bold] {res.compose_file}\n")

    out.emit(payload, text_fn=_render)


@client_cmd.command(name="test")
@click.argument("client_id")
@click.option("-v", "--verbose", is_flag=True, help="Verbose logging during testing.")
@output_options
def test_cmd(client_id: str, verbose: bool, out: OutputContext) -> None:
    """Run pre-flight verification tests for a provisioned client."""
    try:
        cfg = load_client(client_id)
    except Exception as exc:
        if out.json:
            out.error(str(exc), code="NOT_FOUND")
            return
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    if not out.json and not out.quiet:
        out.console.print(
            f"\n[bold cyan]🧪 Running Pre-Flight Verification for:[/bold cyan] [bold green]{cfg.company_name}[/bold green] (`{cfg.client_id}`)..."
        )

    result = run_client_verification(client_id, verbose=verbose)
    payload = {
        "client_id": result.client_id,
        "all_passed": result.all_passed,
        "total_tests": result.total_tests,
        "passed_tests": result.passed_tests,
        "failed_tests": result.failed_tests,
        "results": [
            {
                "test_name": r.test_name,
                "passed": r.passed,
                "details": r.details,
                "response": r.response_text,
            }
            for r in result.results
        ],
        "summary": result.summary,
    }

    def _render() -> None:
        out.console.print("\n" + "=" * 60)
        out.console.print(result.summary)
        out.console.print("=" * 60 + "\n")

    out.emit(
        payload,
        text_fn=_render,
        exit_code=EXIT_OK if result.all_passed else EXIT_ERROR,
    )
