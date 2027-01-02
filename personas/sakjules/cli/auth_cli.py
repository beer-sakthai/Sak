"""CLI authentication commands: ``sak auth`` and top-level ``sak login`` / ``sak logout``."""

from __future__ import annotations

from typing import Any

import click

from .. import config, user_config
from ..auth import AuthError, normalize_provider
from ..config import redact_secrets
from ..oauth import (
    OAUTH_PROVIDERS,
    all_provider_auth_statuses,
    clear_oauth_store,
    describe_saved_login,
    login_provider,
    refresh_oauth_token,
    remove_oauth_credential,
)
from ._complete import complete_provider
from ._output import EXIT_ERROR, EXIT_OK, EXIT_USAGE, OutputContext, output_options

_MENU_PROVIDERS: tuple[str, ...] = (
    "anthropic",
    "google",
    "codex",
    "opencode",
    "huggingface",
    "gateway",
    "copilot",
    "openai",
)

_CHAT_DEFAULT_PROVIDERS = frozenset(
    {"anthropic", "google", "codex", "openai", "opencode", "huggingface", "gateway"}
)


def _prompt_login_provider() -> str:
    """Interactive provider picker when ``sak login`` is invoked without an argument."""
    click.echo("\nSelect a provider to sign in:")
    choices: list[str] = []
    for idx, name in enumerate(_MENU_PROVIDERS, start=1):
        spec = OAUTH_PROVIDERS[name]
        alias_hint = f" [{', '.join(spec.aliases)}]" if spec.aliases else ""
        click.echo(f"  {idx}) {name:<12} {spec.label}{alias_hint}")
        choices.append(str(idx))
        choices.append(name)
        choices.extend(spec.aliases)

    picked = click.prompt(
        "Provider",
        default="1",
        type=click.Choice(choices, case_sensitive=False),
        show_choices=False,
    )
    if picked.isdigit():
        return _MENU_PROVIDERS[int(picked) - 1]
    return normalize_provider(picked)


def _store_location() -> str:
    return str(config.sakthai_home() / "oauth.json")


def _build_login_summary(canonical: str, default_model: str | None) -> dict[str, Any]:
    meta = describe_saved_login(canonical)
    return {
        "provider": canonical,
        "authenticated": True,
        "source": meta.get("source"),
        "auth_type": meta.get("auth_type"),
        "base_url": meta.get("base_url"),
        "has_account_id": bool(meta.get("has_account_id")),
        "updated_at": meta.get("updated_at"),
        "default_model": default_model,
        "oauth_store": _store_location(),
    }


def _do_login(
    out: OutputContext,
    provider: str | None,
    method: str,
    token: str | None,
    device_auth: bool,
    no_browser: bool,
    set_default: bool,
) -> None:
    if provider is None:
        if out.json:
            out.error(
                "Provider argument is required in --json mode.",
                code="USAGE_ERROR",
                exit_code=EXIT_USAGE,
            )
        provider = _prompt_login_provider()

    canonical = normalize_provider(provider)
    on_info = None if (out.json or out.quiet) else click.echo
    try:
        login_provider(
            provider,
            method=method,
            token=token,
            open_browser=not no_browser,
            device_auth=device_auth,
            stdout_to_stderr=out.json,
            on_info=on_info,
        )
    except AuthError as exc:
        out.error(redact_secrets(str(exc)), code="AUTH_ERROR", exit_code=EXIT_ERROR)

    default_model: str | None = None
    if set_default:
        if canonical in _CHAT_DEFAULT_PROVIDERS:
            from ..agent.loop import resolve_run_model

            resolved_prov, default_model = resolve_run_model(model=None, provider=canonical)
            user_config.write_defaults(resolved_prov or canonical, default_model)
        else:
            out.warn(f"Provider {canonical!r} has no default chat model; skipped config.toml.")

    summary = _build_login_summary(canonical, default_model)

    def _print_human() -> None:
        click.echo(
            click.style(
                f"  ✓ Signed in to {canonical} (source: {summary['source']})",
                fg="green",
                bold=True,
            )
        )
        if default_model:
            click.echo(
                f"  ✓ Saved default {canonical} / {default_model} to {user_config.config_path()}"
            )

    out.emit(summary, text_fn=_print_human, exit_code=EXIT_OK)


def _do_logout(out: OutputContext, provider: str | None, clear_all: bool) -> None:
    if clear_all:
        # int()/bool() keep these plain values out of CodeQL's name-based secret
        # heuristic, which tags every return of an `*oauth*` function as a password.
        count = int(clear_oauth_store())
        payload = {"all": True, "cleared": count, "oauth_store": _store_location()}

        def _print_all() -> None:
            click.echo(f"  ✓ Cleared {count} saved OAuth credential(s).")

        out.emit(payload, text_fn=_print_all, exit_code=EXIT_OK)
        return

    if not provider:
        out.error(
            "Specify a provider (e.g. `sak logout codex`) or pass --all.",
            code="USAGE_ERROR",
            exit_code=EXIT_USAGE,
        )

    canonical = normalize_provider(provider)
    removed = bool(remove_oauth_credential(canonical))
    payload_one = {
        "provider": canonical,
        "removed": removed,
        "oauth_store": _store_location(),
    }

    def _print_one() -> None:
        if removed:
            click.echo(f"  ✓ Removed saved OAuth credentials for {canonical}.")
        else:
            click.echo(f"  ! No saved OAuth credentials found for {canonical}.")

    out.emit(payload_one, text_fn=_print_one, exit_code=EXIT_OK)


_PUBLIC_SOURCE_LABELS: dict[str, str] = {
    "api_key": "api_key",
    "auth_token": "auth_token",  # nosec B105 — metadata label
    "oauth_store": "oauth_store",
    "claude_cli": "claude_cli",
    "gemini_cli": "gemini_cli",
    "openai_api_key": "openai_api_key",
    "openai_api_base": "openai_api_base",
    "ollama_host": "ollama_host",
    "ollama_default": "ollama_default",
    "codex_cli": "codex_cli",
    "opencode_api_key": "opencode_api_key",
    "opencode_cli": "opencode_cli",
    "hf_token": "hf_token",  # nosec B105 — metadata label
    "hf_cli": "hf_cli",
    "gateway_url": "gateway_url",
    "openrouter_oauth": "openrouter_oauth",
    "copilot_cli": "copilot_cli",
}


def _emit_auth_statuses(out: OutputContext) -> None:
    statuses = [
        {
            "provider": str(row["provider"]),
            "label": str(row["label"]),
            "aliases": [str(a) for a in row["aliases"]],
            "authenticated": bool(row["authenticated"]),
            "source": _PUBLIC_SOURCE_LABELS.get(str(row["source"])) if row.get("source") else None,
            "oauth_saved": bool(row["oauth_saved"]),
            "cli_available": bool(row["cli_available"]),
            "cli_command": str(row["cli_command"]) if row.get("cli_command") else None,
            "env_hint": str(row["env_hint"]) if row.get("env_hint") else "",
        }
        for row in all_provider_auth_statuses()
    ]
    payload = {"providers": statuses, "oauth_store": _store_location()}

    def _print_human() -> None:
        out.rainbow_header("Sak Authentication Status", persona="sakthai")
        out.rainbow_rule(width=72)
        for row in statuses:
            ok = bool(row["authenticated"])
            badge = (
                click.style("[+]", fg="green", bold=True) if ok else click.style("[ ]", fg="yellow")
            )
            name = f"{row['provider']:<12}"
            src = row["source"] or "not configured"
            alias_list = row["aliases"]
            aliases = (
                f" ({', '.join(alias_list)})" if isinstance(alias_list, list) and alias_list else ""
            )
            cli_note = ""
            if not ok and row.get("cli_command"):
                cli_note = (
                    f" — run `sak login {row['provider']}`"
                    if row["cli_available"]
                    else f" — `{row['cli_command']}` or `--token`"
                )
            click.echo(f"  {badge} {name} {src}{aliases}{cli_note}")
        click.echo()

    out.emit(payload, text_fn=_print_human, exit_code=EXIT_OK)


@click.group("auth")
def auth_cmd() -> None:
    """Manage OAuth and CLI logins (Claude, Gemini, Codex, OpenCode, HF, Gateway)."""


@auth_cmd.command("status")
@output_options
def auth_status(out: OutputContext) -> None:
    """Show OAuth and CLI login status for every supported provider."""
    _emit_auth_statuses(out)


@auth_cmd.command("list")
@output_options
def auth_list(out: OutputContext) -> None:
    """List OAuth and CLI credential status for every supported provider."""
    _emit_auth_statuses(out)


@auth_cmd.command("login")
@click.argument("provider", required=False, default=None, shell_complete=complete_provider)
@click.option(
    "--method",
    type=click.Choice(["auto", "cli", "import", "pkce", "device", "token"]),
    default="auto",
    show_default=True,
    help="Authentication flow to use.",
)
@click.option(
    "--token", default=None, help="Explicit OAuth/API token to store in ~/.sakthai/oauth.json."
)
@click.option(
    "--device",
    "device_auth",
    is_flag=True,
    help="Use device-code login where supported (e.g. `codex login --device-auth`).",
)
@click.option("--no-browser", is_flag=True, help="Print login URL instead of opening a browser.")
@click.option(
    "--set-default",
    is_flag=True,
    help="Save this provider and its safe default model to ~/.sakthai/config.toml.",
)
@output_options
def auth_login(
    out: OutputContext,
    provider: str | None,
    method: str,
    token: str | None,
    device_auth: bool,
    no_browser: bool,
    set_default: bool,
) -> None:
    """Sign in to a model provider with OAuth or CLI credentials."""
    _do_login(out, provider, method, token, device_auth, no_browser, set_default)


@auth_cmd.command("logout")
@click.argument("provider", required=False, default=None, shell_complete=complete_provider)
@click.option("--all", "clear_all", is_flag=True, help="Remove all saved OAuth credentials.")
@output_options
def auth_logout(out: OutputContext, provider: str | None, clear_all: bool) -> None:
    """Remove saved OAuth credentials for a provider."""
    _do_logout(out, provider, clear_all)


@auth_cmd.command("refresh")
@click.argument("provider", shell_complete=complete_provider)
@click.option("--token-url", required=True, help="OAuth2 token endpoint URL.")
@click.option("--client-id", default=None, help="Optional OAuth2 client_id.")
@output_options
def auth_refresh(
    out: OutputContext,
    provider: str,
    token_url: str,
    client_id: str | None,
) -> None:
    """Refresh a saved OAuth token using its refresh_token."""
    canonical = normalize_provider(provider)
    try:
        refresh_oauth_token(canonical, token_url=token_url, client_id=client_id)
    except AuthError as exc:
        out.error(redact_secrets(str(exc)), code="AUTH_ERROR", exit_code=EXIT_ERROR)

    summary = _build_login_summary(canonical, None)

    def _print_human() -> None:
        click.echo(
            click.style(f"  ✓ Refreshed OAuth token for {canonical}.", fg="green", bold=True)
        )

    out.emit(summary, text_fn=_print_human, exit_code=EXIT_OK)


@click.command("login")
@click.argument("provider", required=False, default=None, shell_complete=complete_provider)
@click.option(
    "--method",
    type=click.Choice(["auto", "cli", "import", "pkce", "device", "token"]),
    default="auto",
    show_default=True,
    help="Authentication flow to use.",
)
@click.option(
    "--token", default=None, help="Explicit OAuth/API token to store in ~/.sakthai/oauth.json."
)
@click.option(
    "--device",
    "device_auth",
    is_flag=True,
    help="Use device-code login where supported (e.g. `codex login --device-auth`).",
)
@click.option("--no-browser", is_flag=True, help="Print login URL instead of opening a browser.")
@click.option(
    "--set-default",
    is_flag=True,
    help="Save this provider and its safe default model to ~/.sakthai/config.toml.",
)
@output_options
def login_cmd(
    out: OutputContext,
    provider: str | None,
    method: str,
    token: str | None,
    device_auth: bool,
    no_browser: bool,
    set_default: bool,
) -> None:
    """Sign in to a model provider with OAuth or CLI credentials."""
    _do_login(out, provider, method, token, device_auth, no_browser, set_default)


@click.command("logout")
@click.argument("provider", required=False, default=None, shell_complete=complete_provider)
@click.option("--all", "clear_all", is_flag=True, help="Remove all saved OAuth credentials.")
@output_options
def logout_cmd(out: OutputContext, provider: str | None, clear_all: bool) -> None:
    """Remove saved OAuth credentials for a provider."""
    _do_logout(out, provider, clear_all)
