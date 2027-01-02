"""The ``chat`` command: an interactive multi-turn session with a Sak Family persona.

Two frontends: the full-screen Textual app (:class:`sakthai.agent.tui.SakThaiApp`,
ported from the standalone ``sakthai-chat-cli``) and the inline prompt_toolkit
REPL (:func:`sakthai.agent.chat.run_chat`). ``--ui auto`` picks the TUI on a real
terminal and the inline REPL otherwise, so pipes and CI keep working.
"""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Callable
from typing import Any

import click
from rich.console import Console

from .. import config, user_config
from ..agent.chat import load_persona_soul, run_chat
from ..agent.session_resume import (
    ResumedSession,
    SessionLogError,
    load_session,
    newest_session,
)
from ..memory.store import MemoryStore
from ._complete import complete_session, complete_skill
from ._output import OutputContext, passthrough_options
from .agent import _tool_context

# Default chat to the fine-tuned SakThai model served locally by Ollama (model
# tag "sakthai"), so `sakthai chat` runs free/offline. Override with
# --provider/--model for cloud backends.
DEFAULT_CHAT_PROVIDER = "ollama"
DEFAULT_CHAT_MODEL = "sakthai"

UI_CHOICES = ("auto", "tui", "inline")


def _is_interactive() -> bool:
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def _resolve_ui(ui: str) -> str:
    """Map ``--ui`` to the concrete frontend: ``"tui"`` or ``"inline"``."""
    if ui == "auto":
        return "tui" if _is_interactive() else "inline"
    if ui == "tui" and not _is_interactive():
        raise click.ClickException(
            "--ui tui needs an interactive terminal. Use --ui inline, or for "
            'non-interactive use try: sakthai run "<task>".'
        )
    return ui


def _make_tui_app(**kwargs: Any) -> Any:
    # Lazy import keeps Textual off the CLI's startup path for other commands.
    from ..agent.tui import SakThaiApp

    return SakThaiApp(**kwargs)


def _make_read_input(prompt: str = "> ") -> Callable[[], str | None]:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import WordCompleter
    from prompt_toolkit.history import FileHistory

    history_file = config.sakthai_home() / "cli_history"
    with contextlib.suppress(OSError):
        history_file.parent.mkdir(parents=True, exist_ok=True)

    completer = WordCompleter(
        [
            "/help",
            "/status",
            "/persona",
            "/model",
            "/provider",
            "/tools",
            "/skills",
            "/memory",
            "/learn",
            "/doctor",
            "/auth",
            "/login",
            "/goal",
            "/clear",
            "/reset",
            "/exit",
            "/quit",
        ],
        ignore_case=True,
    )

    try:
        session: PromptSession[str] = PromptSession(
            history=FileHistory(str(history_file)),
            completer=completer,
        )
    except TypeError:
        session = PromptSession()
    except Exception:
        session = PromptSession()

    def _read() -> str | None:
        try:
            return str(session.prompt(prompt))
        except EOFError:
            return None
        except KeyboardInterrupt:
            return ""

    return _read


def _make_confirm_tool(
    persona: str, session_allowed: set[str] | None = None
) -> Callable[[str, dict[str, Any]], bool]:
    from ..agent import theme
    from ..agent.chat import format_diff_renderable
    from ..agent.tools import build_file_diff_preview

    allowed = session_allowed if session_allowed is not None else set()
    accent = theme.PERSONA_ACCENTS.get(persona, "cyan")

    def _confirm(name: str, args: dict[str, Any]) -> bool:
        if name in allowed:
            return True
        console = Console()
        if name in ("edit_file", "write_file"):
            diff_text, added, removed = build_file_diff_preview(name, args)
            if diff_text:
                console.print(
                    format_diff_renderable(
                        diff_text, added, removed, path=str(args.get("path", ""))
                    )
                )
            else:
                console.print(
                    f"[bold {accent}]⚠ {name}[/bold {accent}] wants to run with: [dim]{args}[/dim]"
                )
        else:
            console.print(
                f"[bold {accent}]⚠ {name}[/bold {accent}] wants to run with: [dim]{args}[/dim]"
            )
        try:
            answer = (
                console.input("[bold]Allow this? [y=yes, n=no, a=always for session] [/bold]")
                .strip()
                .lower()
            )
        except (EOFError, KeyboardInterrupt):
            return False
        if answer in ("a", "always"):
            allowed.add(name)
            return True
        return answer in ("y", "yes")

    return _confirm


def _session_to_resume(session_id: str | None, continue_last: bool) -> ResumedSession | None:
    """Load the session ``--resume`` or ``--continue`` names; ``None`` when neither is given."""
    if session_id is not None and continue_last:
        raise click.UsageError("--resume and --continue cannot be used together.")
    hint = "List saved sessions with `sak sessions list`."
    try:
        if session_id is not None:
            return load_session(config.sessions_dir(), session_id)
        session = newest_session(config.sessions_dir()) if continue_last else None
    except SessionLogError as exc:
        raise click.ClickException(f"{exc} {hint}") from exc
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="'--resume'") from exc
    if continue_last and session is None:
        raise click.ClickException("No saved session to continue. Start one with `sak chat`.")
    return session


@click.command()
@click.option(
    "--persona",
    type=click.Choice(config.PERSONA_NAMES),
    default="sakthai",
    show_default=True,
    help="Which Sak Family persona to chat with.",
)
@click.option("--model", default=DEFAULT_CHAT_MODEL, show_default=True, help="Model identifier.")
@click.option(
    "--provider",
    "-p",
    type=click.Choice(
        [
            "anthropic",
            "claude",
            "google",
            "gemini",
            "openai",
            "codex",
            "opencode",
            "ollama",
            "gateway",
            "huggingface",
        ]
    ),
    default=DEFAULT_CHAT_PROVIDER,
    show_default=True,
    help="LLM provider backend.",
)
@click.option(
    "--no-mcp",
    is_flag=True,
    help="Don't load external MCP servers (from ~/.sakthai/mcp.json and extensions).",
)
@click.option(
    "--with-skills",
    "with_skills",
    multiple=True,
    shell_complete=complete_skill,
    help="Inject the named skill's instructions into the system prompt (repeatable).",
)
@click.option(
    "--caveman",
    type=click.Choice(["lite", "full", "ultra", "wenyan-lite", "wenyan-full", "wenyan-ultra"]),
    help="Enable Caveman token compression at the specified intensity level.",
)
@click.option(
    "--ui",
    type=click.Choice(UI_CHOICES),
    default="auto",
    show_default=True,
    help="auto = full-screen TUI on a terminal, inline REPL otherwise.",
)
@click.option(
    "--resume",
    "resume_id",
    metavar="SESSION_ID",
    shell_complete=complete_session,
    help="Go on from a saved session (see `sak sessions list`).",
)
@click.option(
    "-c", "--continue", "continue_last", is_flag=True, help="Go on from the newest saved session."
)
@passthrough_options
def chat(
    persona: str,
    model: str,
    provider: str | None,
    no_mcp: bool,
    with_skills: tuple[str, ...],
    caveman: str | None,
    ui: str,
    resume_id: str | None,
    continue_last: bool,
    out: OutputContext,
) -> None:
    """Open an interactive multi-turn chat session with a Sak Family persona.

    Type /exit or press Ctrl+D to end the session. A new session starts without
    earlier conversations; only persistent memory carries over. To go on from one,
    pass --resume SESSION_ID or --continue. It keeps that session's persona unless
    you pass --persona. The saved session is not changed: each turn saves a new one.
    """
    ctx = click.get_current_context()
    resumed = _session_to_resume(resume_id, continue_last)
    persona_given = ctx.get_parameter_source("persona") is not click.core.ParameterSource.DEFAULT
    if resumed is not None and resumed.persona is not None and not persona_given:
        persona = resumed.persona

    # Like `run --persona`, the persona's own config.yaml picks the model when
    # the caller did not. Unlike `run`, the pair is taken whole and only when
    # neither flag was passed (asked of click, not inferred from the value):
    # `--provider ollama` alone keeps the CLI's own pair rather than sending a
    # Hub model name to Ollama, and `--provider ollama --model sakthai` still
    # means local Ollama even though those are also the defaults.
    model_given = ctx.get_parameter_source("model") is not click.core.ParameterSource.DEFAULT
    provider_given = ctx.get_parameter_source("provider") is not click.core.ParameterSource.DEFAULT
    if not model_given and not provider_given:
        # What `sak setup` saved (or SAKTHAI_PROVIDER/SAKTHAI_MODEL) outranks the
        # persona's own pair; a half-set pair is not usable and falls through.
        default_provider, default_model = user_config.default_model_pair()
        if not (default_provider and default_model):
            default_provider, default_model = config.persona_model_defaults(persona)
        if default_provider and default_model:
            provider, model = default_provider, default_model
    elif provider_given and not model_given and provider is not None:
        from ..auth import normalize_provider

        provider = normalize_provider(provider)
        if provider != "ollama":
            from ..agent.loop import resolve_run_model

            resolved_provider, model = resolve_run_model(
                model=None,
                provider=provider,
                config_defaults=user_config.default_model_pair(),
            )
            provider = resolved_provider or provider

    frontend = _resolve_ui(ui)
    soul_text = load_persona_soul(persona)
    # Each persona gets its own memory shard (~/.sakthai/<persona>/memory.db),
    # matching the SAKTHAI_HOME-per-persona convention used in production.
    store = MemoryStore(config.persona_memory_db_path(persona))
    try:
        with _tool_context(no_mcp=no_mcp, verbose=False, persona=persona) as tools:
            if frontend == "tui":
                _make_tui_app(
                    persona=persona,
                    soul_text=soul_text,
                    tools=tools,
                    model=model,
                    provider=provider,
                    caveman=caveman,
                    with_skills=with_skills,
                    store=store,
                    resumed=resumed,
                ).run()
                return
            active_p = [persona]
            session_allowed: set[str] = set()
            confirm_tool = _make_confirm_tool(persona, session_allowed)
            run_chat(
                persona=persona,
                soul_text=soul_text,
                tools=tools,
                model=model,
                provider=provider,
                caveman=caveman,
                with_skills=with_skills,
                store=store,
                console=Console(no_color=out.no_color),
                read_input=_make_read_input(),
                on_persona_change=lambda new_p: active_p.__setitem__(0, new_p),
                confirm_tool=confirm_tool,
                resumed=resumed,
            )
    finally:
        store.close()
