"""CLI configuration commands: ``sak config {path,show,get,set,unset}``.

Manages non-secret settings in ``~/.sakthai/config.toml`` (``[defaults]`` and
``[persona.<name>]`` overrides). Secrets belong strictly in ``~/.sakthai/.env``
and are rejected here.
"""

from __future__ import annotations

from typing import Any

import click

from .. import user_config
from ..config import PERSONA_NAMES, sakthai_default_model, sakthai_default_provider
from ._output import EXIT_ERROR, EXIT_OK, EXIT_USAGE, OutputContext, output_options


def _persona_option(fn: Any) -> Any:
    return click.option(
        "--persona",
        "persona",
        type=click.Choice(PERSONA_NAMES, case_sensitive=False),
        default=None,
        help="Target a specific Sak persona override ([persona.<name>]).",
    )(fn)


def _env_overrides() -> dict[str, str]:
    overrides: dict[str, str] = {}
    env_provider = sakthai_default_provider()
    env_model = sakthai_default_model()
    if env_provider:
        overrides["provider"] = env_provider
    if env_model:
        overrides["model"] = env_model
    return overrides


def _section_for(persona: str | None) -> str:
    return f"persona.{persona.lower()}" if persona else "defaults"


def _resolve_key_source(
    key: str,
    *,
    persona: str | None,
    defaults: dict[str, str],
    personas: dict[str, dict[str, str]],
    env_overrides: dict[str, str],
) -> str | None:
    if key in env_overrides:
        return "env"
    if persona is not None:
        normalized = persona.lower()
        if key in personas.get(normalized, {}):
            return f"persona.{normalized}"
    if key in defaults:
        return "defaults"
    return None


@click.group("config")
def config_cmd() -> None:
    """Inspect and edit non-secret Sak configuration (~/.sakthai/config.toml)."""


@config_cmd.command("path")
@output_options
def config_path_cmd(out: OutputContext) -> None:
    """Print the path to ``config.toml``."""
    cfg_path = user_config.config_path()
    payload = {
        "path": str(cfg_path),
        "exists": cfg_path.is_file(),
    }

    def _print_human() -> None:
        click.echo(str(cfg_path))

    out.emit(payload, text_fn=_print_human, exit_code=EXIT_OK)


@config_cmd.command("show")
@_persona_option
@output_options
def config_show_cmd(persona: str | None, out: OutputContext) -> None:
    """Show merged effective non-secret configuration."""
    cfg_path = user_config.config_path()
    exists = cfg_path.is_file()
    normalized = persona.lower() if persona else None
    full = user_config.load_full_config()
    defaults: dict[str, str] = full["defaults"]
    personas: dict[str, dict[str, str]] = full["persona"]
    env_overrides = _env_overrides()
    effective = user_config.effective_config(persona=normalized)

    payload: dict[str, Any] = {
        "path": str(cfg_path),
        "exists": exists,
        "persona": normalized,
        "defaults": defaults,
        "env_overrides": env_overrides,
        "effective": effective,
    }
    if normalized is not None:
        payload["persona_overrides"] = personas.get(normalized, {})
    else:
        payload["personas"] = personas

    def _print_human() -> None:
        title = f"Sak Configuration ({normalized})" if normalized else "Sak Configuration"
        out.rainbow_header(title, persona=normalized or "sakthai")
        status_note = "exists" if exists else "not created yet"
        click.echo(f"  File: {cfg_path} ({status_note})")
        click.echo("  [effective]")
        if effective:
            for key, value in effective.items():
                src = _resolve_key_source(
                    key,
                    persona=normalized,
                    defaults=defaults,
                    personas=personas,
                    env_overrides=env_overrides,
                )
                click.echo(f"    {key} = {value}  ({src})")
        else:
            click.echo("    (empty)")
        if normalized is None and personas:
            for name in sorted(personas):
                click.echo(f"  [persona.{name}]")
                for key, value in personas[name].items():
                    click.echo(f"    {key} = {value}")

    out.emit(payload, text_fn=_print_human, exit_code=EXIT_OK)


@config_cmd.command("get")
@click.argument("key")
@_persona_option
@output_options
def config_get_cmd(key: str, persona: str | None, out: OutputContext) -> None:
    """Get an effective non-secret configuration value."""
    cleaned_key = key.strip()
    if user_config.is_secret_key(cleaned_key):
        out.error(
            f"Refusing to read secret key {cleaned_key!r} from config.toml; secrets live in .env.",
            code="SECRET_KEY_FORBIDDEN",
            exit_code=EXIT_USAGE,
        )
    else:
        normalized = persona.lower() if persona else None
        full = user_config.load_full_config()
        env_overrides = _env_overrides()
        effective = user_config.effective_config(persona=normalized)
        value = effective.get(cleaned_key)
        source = _resolve_key_source(
            cleaned_key,
            persona=normalized,
            defaults=full["defaults"],
            personas=full["persona"],
            env_overrides=env_overrides,
        )
        if value is None:
            out.error(
                f"Config key {cleaned_key!r} is not set.",
                code="KEY_NOT_FOUND",
                exit_code=EXIT_ERROR,
            )
        else:
            payload = {
                "key": cleaned_key,
                "value": value,
                "persona": normalized,
                "source": source,
            }

            def _print_human() -> None:
                click.echo(value)

            out.emit(payload, text_fn=_print_human, exit_code=EXIT_OK)


@config_cmd.command("set")
@click.argument("key")
@click.argument("value")
@_persona_option
@output_options
def config_set_cmd(key: str, value: str, persona: str | None, out: OutputContext) -> None:
    """Set a non-secret configuration value in ``[defaults]`` or ``[persona.<name>]``."""
    section = _section_for(persona)
    normalized = persona.lower() if persona else None
    try:
        target = user_config.write_config_value(section, key, value)
    except ValueError as exc:
        out.error(str(exc), code="INVALID_CONFIG", exc=exc, exit_code=EXIT_USAGE)
    else:
        cleaned_key = key.strip()
        payload = {
            "section": section,
            "persona": normalized,
            "key": cleaned_key,
            "value": value,
            "path": str(target),
        }

        def _print_human() -> None:
            click.echo(f"Set [{section}] {cleaned_key} = {value} ({target})")

        out.emit(payload, text_fn=_print_human, exit_code=EXIT_OK)


@config_cmd.command("unset")
@click.argument("key")
@_persona_option
@output_options
def config_unset_cmd(key: str, persona: str | None, out: OutputContext) -> None:
    """Remove a key from ``[defaults]`` or ``[persona.<name>]``."""
    section = _section_for(persona)
    normalized = persona.lower() if persona else None
    try:
        removed = user_config.unset_config_value(section, key)
    except ValueError as exc:
        out.error(str(exc), code="INVALID_CONFIG", exc=exc, exit_code=EXIT_USAGE)
    else:
        cleaned_key = key.strip()
        payload = {
            "section": section,
            "persona": normalized,
            "key": cleaned_key,
            "removed": removed,
            "path": str(user_config.config_path()),
        }

        def _print_human() -> None:
            if removed:
                click.echo(f"Unset [{section}] {cleaned_key}")
            else:
                click.echo(f"[{section}] {cleaned_key} was not set")

        out.emit(payload, text_fn=_print_human, exit_code=EXIT_OK)


__all__ = ["config_cmd"]
