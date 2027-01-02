"""Unified ``serve`` command group for SakThai server entrypoints."""

from __future__ import annotations

import click

from ._complete import complete_persona
from ._output import OutputContext, passthrough_options


@click.group(name="serve")
def serve_cmd() -> None:
    """Start SakThai server and daemon entrypoints (web, gateway, telegram, mcp, dashboard)."""


@serve_cmd.command("web")
@click.option("--host", default="127.0.0.1", show_default=True, help="Interface to bind.")
@click.option(
    "--port",
    default=3001,
    show_default=True,
    type=click.IntRange(0, 65535),
    help="Port to listen on.",
)
@passthrough_options
@click.pass_context
def serve_web(ctx: click.Context, host: str, port: int, out: OutputContext) -> None:
    """Serve the read-only web API."""
    from .system import web_serve

    ctx.invoke(
        web_serve,
        host=host,
        port=port,
        quiet_output=out.quiet,
        no_color=out.no_color,
    )


@serve_cmd.command("gateway")
@click.option("--host", "-h", default="127.0.0.1", help="Host address to bind.")
@click.option("--port", "-p", default=8080, type=int, help="Port number to bind.")
@click.option("--token", "-t", default=None, help="Bearer token for API authentication.")
@click.option("--cors", default=None, help="Allowed CORS origin header.")
@click.option(
    "--default-persona",
    default="sakthai",
    shell_complete=complete_persona,
    help="Default persona for unrouted chat requests.",
)
@passthrough_options
@click.pass_context
def serve_gateway(
    ctx: click.Context,
    host: str,
    port: int,
    token: str | None,
    cors: str | None,
    default_persona: str,
    out: OutputContext,
) -> None:
    """Start the live Runtime Gateway HTTP server."""
    from .gateway import serve_cmd as gateway_serve

    ctx.invoke(
        gateway_serve,
        host=host,
        port=port,
        token=token,
        cors=cors,
        default_persona=default_persona,
        quiet_output=out.quiet,
        no_color=out.no_color,
    )


@serve_cmd.command("telegram")
@passthrough_options
@click.pass_context
def serve_telegram(ctx: click.Context, out: OutputContext) -> None:
    """Run the live Telegram bot gateway."""
    from .telegram import telegram_serve

    ctx.invoke(
        telegram_serve,
        quiet_output=out.quiet,
        no_color=out.no_color,
    )


@serve_cmd.command("mcp")
@passthrough_options
@click.pass_context
def serve_mcp(ctx: click.Context, out: OutputContext) -> None:
    """Serve the memory tools over MCP (stdio JSON-RPC)."""
    from .agent import mcp_serve

    ctx.invoke(
        mcp_serve,
        quiet_output=out.quiet,
        no_color=out.no_color,
    )


@serve_cmd.command("dashboard")
@click.option("--dry-run", is_flag=True, help="Print command without executing.")
@passthrough_options
@click.pass_context
def serve_dashboard(ctx: click.Context, dry_run: bool, out: OutputContext) -> None:
    """Start the Next.js development server for the dashboard."""
    from .dashboard import dashboard_dev

    ctx.invoke(
        dashboard_dev,
        dry_run=dry_run,
        quiet_output=out.quiet,
        no_color=out.no_color,
    )


__all__ = [
    "serve_cmd",
    "serve_dashboard",
    "serve_gateway",
    "serve_mcp",
    "serve_telegram",
    "serve_web",
]
