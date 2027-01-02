"""The setup wizard: choose a provider, key and model, check them, and save them.

Saves the provider and model to ``~/.sakthai/config.toml`` and any key or URL
typed in to ``~/.sakthai/.env`` (owner-only); see :mod:`sakthai.user_config`.
Bare ``sak`` runs this once on a machine that has never been set up;
``sak doctor --fix`` runs it again. ``sak setup`` is its deprecated name.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import click

from .. import user_config
from ..auth import get_credential_source
from ..config import redact_secrets
from . import cli_prog_name


@dataclass(frozen=True)
class ProviderSpec:
    """One choice in the provider menu and the variables it needs."""

    name: str
    label: str
    key_var: str | None
    url_var: str | None = None


PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec("anthropic", "Claude", "ANTHROPIC_API_KEY"),
    ProviderSpec("openai", "OpenAI", "OPENAI_API_KEY"),
    ProviderSpec("google", "Gemini", "GEMINI_API_KEY"),
    ProviderSpec("huggingface", "Hugging Face router", "HF_TOKEN"),
    ProviderSpec("ollama", "local Ollama, no key", None),
    ProviderSpec(
        "gateway",
        "OpenRouter, LiteLLM, ... (URL + key)",
        "SAKTHAI_GATEWAY_API_KEY",
        url_var="SAKTHAI_GATEWAY_URL",
    ),
    ProviderSpec("codex", "OpenAI Codex (OAuth / key)", "OPENAI_API_KEY"),
    ProviderSpec("opencode", "OpenCode Go / Zen (OAuth / key)", "OPENCODE_API_KEY"),
)

_CHECK_TASK = "Reply with the single word OK."


def check_model(provider: str, model: str) -> str | None:
    """Make one real call to PROVIDER/MODEL. Return ``None``, or why it failed.

    The error text is passed through :func:`redact_secrets`, so a key echoed
    back by a provider's error message is not printed.
    """
    from ..agent.loop import run_agent
    from ..agent.tools import BUILTIN_TOOLS
    from ..memory.store import MemoryStore

    store = MemoryStore(Path(":memory:"))
    # The failure is shown to the user once, below; keep provider logs quiet.
    logging.disable(logging.CRITICAL)
    try:
        run_agent(
            _CHECK_TASK,
            model=model,
            provider=provider,
            tools=tuple(t for t in BUILTIN_TOOLS if t.name == "recall"),
            store=store,
            max_iterations=2,
            max_tokens=256,
            stateless=True,
            fast=True,
        )
    except Exception as exc:  # noqa: BLE001 — any failure is reported to the user
        return redact_secrets(str(exc)) or type(exc).__name__
    finally:
        logging.disable(logging.NOTSET)
        store.close()
    return None


# Tests replace this to avoid a real model call.
_checker = check_model


def _has_credentials(spec: ProviderSpec) -> bool:
    if spec.name == "ollama":
        return False
    source = get_credential_source(spec.name)
    return source is not None and source != "ollama_host"


def _default_index(saved_provider: str | None) -> int:
    names = [p.name for p in PROVIDERS]
    if saved_provider in names:
        return names.index(saved_provider) + 1
    for index, spec in enumerate(PROVIDERS, start=1):
        if _has_credentials(spec):
            return index
    return 1


def _ask_provider(saved_provider: str | None) -> ProviderSpec:
    click.echo()
    for index, spec in enumerate(PROVIDERS, start=1):
        found = click.style("  (key found)", fg="green") if _has_credentials(spec) else ""
        click.echo(f"  {index}) {spec.name:<12} {spec.label}{found}")
    names = [p.name for p in PROVIDERS]
    choice = click.prompt(
        "Provider",
        default=str(_default_index(saved_provider)),
        type=click.Choice([str(i) for i in range(1, len(PROVIDERS) + 1)] + names),
        show_choices=False,
    )
    return PROVIDERS[int(choice) - 1] if choice.isdigit() else PROVIDERS[names.index(choice)]


def _shell_value(var: str) -> str | None:
    """The value of VAR that did not come from ``~/.sakthai/.env``, if any."""
    current = os.environ.get(var)
    if not current:
        return None
    try:
        saved = user_config.parse_env(user_config.env_path().read_text(encoding="utf-8"))
    except OSError:
        saved = {}
    return current if saved.get(var) != current else None


def _ask_credentials(spec: ProviderSpec) -> dict[str, str]:
    """Prompt for what SPEC needs; return only values that changed."""
    entered: dict[str, str] = {}
    if spec.url_var is not None:
        url = str(click.prompt(spec.url_var, default=os.environ.get(spec.url_var) or None))
        entered[spec.url_var] = url.strip()
        if spec.key_var is not None:
            key = click.prompt(
                f"{spec.key_var} (Enter for none)",
                default=os.environ.get(spec.key_var, ""),
                hide_input=True,
                show_default=False,
            )
            if key:
                entered[spec.key_var] = str(key).strip()
    elif spec.key_var is not None:
        if _has_credentials(spec) and click.confirm(
            "  Found a key or login for it. Use it?", default=True
        ):
            return {}
        shadowing = _shell_value(spec.key_var)
        raw_val = str(
            click.prompt(f"{spec.key_var} (or type 'oauth' to login)", hide_input=True)
        ).strip()
        if raw_val.lower() in ("oauth", "login"):
            from ..auth import AuthError
            from ..oauth import login_provider

            try:
                login_provider(spec.name, on_info=click.echo)
            except AuthError as exc:
                raise click.ClickException(str(exc)) from exc
            return {}
        entered[spec.key_var] = raw_val
        if shadowing:
            click.secho(
                f"  Note: {spec.key_var} is also exported in your shell, and that value "
                "wins until you remove it there.",
                fg="yellow",
            )
    return {k: v for k, v in entered.items() if v and os.environ.get(k) != v}


def _ask_model(spec: ProviderSpec, saved: tuple[str | None, str | None]) -> str:
    from ..agent.loop import resolve_run_model

    saved_provider, saved_model = saved
    if saved_provider == spec.name and saved_model:
        default = saved_model
    else:
        default = resolve_run_model(model=None, provider=spec.name)[1]
    return str(click.prompt("Model", default=default)).strip()


def _restore(previous: dict[str, str | None]) -> None:
    for var, value in previous.items():
        if value is None:
            os.environ.pop(var, None)
        else:
            os.environ[var] = value


def _snapshot_oauth_store() -> tuple[bool, str | None]:
    from ..oauth import oauth_store_path

    path = oauth_store_path()
    if not path.is_file():
        return False, None
    try:
        return True, path.read_text(encoding="utf-8")
    except OSError:
        return True, None


def _restore_oauth_store(snapshot: tuple[bool, str | None]) -> None:
    from ..oauth import oauth_store_path

    existed, raw = snapshot
    path = oauth_store_path()
    if not existed:
        path.unlink(missing_ok=True)
    elif raw is not None:
        user_config._write_private(path, raw)


@click.command()
def setup() -> None:
    """Choose a provider, key and model, check them, and save them."""
    prog = cli_prog_name()
    saved = user_config.read_defaults()
    click.secho("\nSak setup", bold=True)
    click.echo(f"  Provider and model go to {user_config.config_path()}")
    click.echo(f"  Keys go to {user_config.env_path()} (readable only by you)")

    previous: dict[str, str | None] = {}
    oauth_snapshot = _snapshot_oauth_store()
    try:
        while True:
            spec = _ask_provider(saved[0])
            entered = _ask_credentials(spec)
            for var, value in entered.items():
                previous.setdefault(var, os.environ.get(var))
                os.environ[var] = value
            model = _ask_model(spec, saved)

            click.echo(f"  Checking {spec.name} / {model} ... ", nl=False)
            error = _checker(spec.name, model)
            if error is None:
                click.secho("ok", fg="green")
                break
            click.secho("failed", fg="red")
            click.echo(f"  {error}")
            if click.confirm("Try again?", default=True):
                _restore(previous)
                _restore_oauth_store(oauth_snapshot)
                previous.clear()
                oauth_snapshot = _snapshot_oauth_store()
                continue
            if click.confirm("Save anyway?", default=False):
                break
            _restore(previous)
            _restore_oauth_store(oauth_snapshot)
            click.echo(f"Nothing saved. Run `{prog} doctor --fix` when ready.")
            raise click.exceptions.Exit(1)
    except click.Abort:
        _restore(previous)
        _restore_oauth_store(oauth_snapshot)
        raise

    if entered:
        path = user_config.update_env_file(entered)
        click.echo(f"  {click.style('✓', fg='green')} Saved {path}")
    path = user_config.write_defaults(spec.name, model)
    click.echo(f"  {click.style('✓', fg='green')} Saved {path}")
    click.secho(f"\nReady. Start chatting: {prog}", bold=True)
    click.echo(f'Or run one task: {prog} "summarize README.md"')
