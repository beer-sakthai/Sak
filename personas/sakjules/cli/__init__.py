"""The ``sakthai`` CLI — a thin click frontend over the package layers."""

from __future__ import annotations

import difflib
import importlib
import io
import itertools
import os
import sys
from collections.abc import Iterable, Iterator, MutableMapping, Sequence
from typing import IO, TYPE_CHECKING, Any

import click

if TYPE_CHECKING:
    from click.shell_completion import CompletionItem

# On Windows the default console encoding is often cp1252, which cannot
# represent the box-drawing and check-mark characters used by this CLI.
# Reconfigure stdout/stderr to UTF-8 with replacement so they never raise
# UnicodeEncodeError regardless of the user's terminal code-page setting.
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

from .. import __version__

# Root commands: name -> (module, attribute, short help shown by `--help`).
# A module is imported only when its command is looked up, so `--version` and
# `--help` import none of them. tests/test_cli_lazy_commands.py checks that the
# help here still matches each command's docstring.
_COMMANDS: dict[str, tuple[str, str, str]] = {
    # Memory
    "learn": (".memory", "learn", "Add a fact (or a file of facts) to persistent memory."),
    "recall": (
        ".memory",
        "recall",
        "Recall facts (and observations) matching QUERY, or filter by --tag.",
    ),
    "memory": (".memory", "memory", "Inspect and manage persistent memory."),
    # System & Auth
    "auth": (
        ".auth_cli",
        "auth_cmd",
        "Manage OAuth and CLI logins (Claude, Gemini, Codex, OpenCode, HF, Gateway).",
    ),
    "login": (
        ".auth_cli",
        "login_cmd",
        "Sign in to a model provider with OAuth or CLI credentials.",
    ),
    "logout": (
        ".auth_cli",
        "logout_cmd",
        "Remove saved OAuth credentials for a provider.",
    ),
    "config": (
        ".config_cli",
        "config_cmd",
        "Inspect and edit non-secret Sak configuration (~/.sakthai/config.toml).",
    ),
    "completion": (
        ".completion_cli",
        "completion_cmd",
        "Generate shell completion scripts for bash, zsh, or fish.",
    ),
    "doctor": (".system", "doctor", "Report environment, paths, memory, and credential status."),
    "setup": (".onboard", "setup", "Choose a provider, key and model, check them, and save them."),
    "status": (".system", "status", "A high-level health summary of everything needed to start."),
    "tools": (".system", "tools", "List the built-in agent/MCP tools."),
    "serve": (
        ".serve_cli",
        "serve_cmd",
        "Start SakThai server and daemon entrypoints (web, gateway, telegram, mcp, dashboard).",
    ),
    "web": (".system", "web", "Web server commands."),
    # Agent
    "run": (".agent", "run", "Run TASK through the standalone SakThai agent."),
    "mcp": (".agent", "mcp", "Serve or inspect Model Context Protocol (MCP) integrations."),
    "chat": (
        ".chat",
        "chat",
        "Open an interactive multi-turn chat session with a Sak Family persona.",
    ),
    # Skills, cycle, extensions, sessions, hf, client, team, ...
    "skills": (".skills", "skills", "Discover and inspect SakThai skills."),
    "cycle": (".cycle", "cycle", "Track and advance the 6-stage Dream → Growth cycle."),
    "extensions": (".extensions", "extensions", "Install and manage SakThai extensions from git."),
    "sessions": (".sessions", "sessions", "Manage past agent sessions."),
    "hf": (".hf", "hf_cmd", "Hugging Face Hub operations."),
    "eval": (
        ".eval",
        "eval_cmd",
        "Inspect local model evaluation / MLOps metrics and persona readiness.",
    ),
    "team": (".team", "team_cmd", "Multi-agent team orchestration and declarative pipelines."),
    "client": (
        ".client",
        "client_cmd",
        "ServiceQuoteBot client provisioning, management, and verification.",
    ),
    "platform": (
        ".platform",
        "platform_cmd",
        "Unified AI agent platform, safety guardrails & spec bridge.",
    ),
    "quota": (".quota", "quota_cmd", "Google AI Studio Quota Sentinel & Adaptive Rate Limiter."),
    "lead": (".lead", "lead_cmd", "Manage customer leads, quoting status, and revenue tracking."),
    "repo": (".repo", "repo_cmd", "Discover, inspect, and run repository-wide scripts and tasks."),
    "dashboard": (
        ".dashboard",
        "dashboard_cmd",
        "Manage, test, build, and run the Next.js agent dashboard.",
    ),
    "gateway": (
        ".gateway",
        "gateway_cmd",
        "Manage the OpenAI-compatible and REST API Runtime Gateway.",
    ),
    "telegram": (
        ".telegram",
        "telegram_cmd",
        "Manage Telegram bot gateways, message sending, and VM agents.",
    ),
    "train": (
        ".train",
        "train_cmd",
        "Inspect model training runs, prepare datasets, and launch fine-tuning.",
    ),
    "wiki": (
        ".wiki",
        "wiki_cmd",
        "Manage House of Sak documentation, GitHub Wiki, and LLM Knowledge Base.",
    ),
    "write": (
        ".write",
        "write_cmd",
        "Assist with writing, rewriting, summarizing, and drafting using LaunchDarkly AgentControl.",
    ),
    "ci": (".ci", "ci_cmd", "CI/CD pipeline and GitHub Actions workflow management."),
}


# Deprecated root commands kept callable for backward compatibility but omitted
# from sectioned `--help` output.
_HIDDEN_COMMANDS: frozenset[str] = frozenset({"setup"})

# Logical help sections displayed by `sak --help` (order preserved).
# Every visible command in `_COMMANDS` belongs to one of these sections; any
# dynamically added command not listed here falls back to "Other Commands".
_COMMAND_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Core & Agent", ("run", "chat", "tools", "write", "cycle")),
    ("Auth & Config", ("auth", "login", "logout", "config", "doctor", "status", "completion")),
    ("Memory & Knowledge", ("learn", "recall", "memory", "sessions", "skills", "wiki")),
    ("Services & MCP", ("serve", "mcp", "web", "gateway", "telegram", "dashboard")),
    ("Evaluation & Training", ("eval", "train", "hf", "quota")),
    ("Operations & Platform", ("ci", "team", "platform", "extensions", "repo", "client", "lead")),
)


class _LazyCommands(MutableMapping[str, click.Command]):
    """The root command table. Looking a command up imports its module."""

    def __init__(self, specs: dict[str, tuple[str, str, str]]) -> None:
        self._entries: dict[str, click.Command | tuple[str, str, str]] = dict(specs)

    def __getitem__(self, name: str) -> click.Command:
        entry = self._entries[name]
        if isinstance(entry, click.Command):
            return entry
        module, attr, _help = entry
        command: click.Command = getattr(importlib.import_module(module, __name__), attr)
        return command

    def __setitem__(self, name: str, command: click.Command) -> None:
        self._entries[name] = command

    def __delitem__(self, name: str) -> None:
        del self._entries[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def is_hidden(self, name: str) -> bool:
        """True when NAME is hidden from `--help` without importing its module."""
        entry = self._entries.get(name)
        if isinstance(entry, click.Command):
            return bool(entry.hidden)
        return name in _HIDDEN_COMMANDS

    def short_help(self, name: str, limit: int) -> str:
        """The help ``--help`` shows for NAME, without importing its module."""
        entry = self._entries[name]
        if isinstance(entry, click.Command):
            return entry.get_short_help_str(limit)
        return click.Command(name, help=entry[2]).get_short_help_str(limit)


def _is_interactive() -> bool:
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def cli_prog_name(ctx: click.Context | None = None) -> str:
    """Return the invoked CLI binary name (``sak`` or ``sakthai``)."""
    active = ctx if ctx is not None else click.get_current_context(silent=True)
    prog = active.find_root().info_name if active is not None else None
    return "sakthai" if prog == "sakthai" else "sak"


def _version_callback(ctx: click.Context, param: click.Parameter, value: bool) -> None:
    if not value or ctx.resilient_parsing:
        return
    click.echo(f"{cli_prog_name(ctx)}, version {__version__}")
    ctx.exit()


# Static option names accepted by `sak run`, used to classify option-first
# prompts (e.g. `sak --persona sakjules check ci`) without importing cli/agent.py.
_RUN_OPTIONS: frozenset[str] = frozenset(
    {
        "--model",
        "--max-tokens",
        "--max-iterations",
        "--max-seconds",
        "--provider",
        "-p",
        "-v",
        "--verbose",
        "--no-mcp",
        "--with-skills",
        "--dry-run",
        "--stream",
        "--fast",
        "--stateless",
        "--caveman",
        "--sandbox",
        "--persona",
        "--optimize",
        "--criteria",
        "--json",
        "-q",
        "--quiet",
        "--no-color",
        "--legacy-json",
    }
)


def _implicit_run_disabled() -> bool:
    """True when the caller opted out of implicit fallthrough via SAK_NO_IMPLICIT_RUN."""
    return os.environ.get("SAK_NO_IMPLICIT_RUN", "").strip().lower() in ("1", "true", "yes")


def _has_run_prompt(rest: list[str]) -> bool:
    """True when REST contains a positional prompt (including tokens after ``--``)."""
    for idx, arg in enumerate(rest):
        if arg == "--":
            return idx + 1 < len(rest)
        if not arg.startswith("-"):
            return True
    return False


def _is_option_first_run(args: list[str]) -> bool:
    """True when option-first ARGS look like a `run` invocation rather than a stray flag."""
    head = args[0]
    if head == "--":
        return len(args) > 1
    flag = head.split("=", 1)[0]
    is_known = flag in _RUN_OPTIONS or (head.startswith("-p") and len(head) > 2)
    if not is_known:
        return False
    if _has_run_prompt(args[1:]):
        return True
    from ._stdin import stdin_is_piped

    return stdin_is_piped()


def _reject_mistyped_command(ctx: click.Context, args: list[str], names: Iterable[str]) -> None:
    """Fail when ARGS look like a mistyped command rather than a task for ``run``.

    Falling through to ``run`` costs a model call, so a lone unknown word, or a
    first word that is close to a command name, is a usage error instead.
    """
    word = args[0]
    if word.startswith("-") or any(ch.isspace() for ch in word) or word.endswith("?"):
        return  # options for `run`, a quoted prompt, or an explicit question
    # `sak --json read the docs` arrives as `read --json the docs`.
    rest = [arg for arg in args[1:] if arg not in _OUTPUT_FLAGS]
    lone = not rest or rest[0].startswith("-")
    # Before more words, only a near-miss counts: "read the docs" is a task, not "lead".
    near = difflib.get_close_matches(word, names, n=1, cutoff=0.6 if lone else 0.8)
    if near:
        raise click.NoSuchCommand(word, possibilities=near, ctx=ctx)
    if lone:
        hint = f'No such command {word!r}. To send it as a task: {ctx.command_path} run "{word}"'
        raise click.NoSuchCommand(word, message=hint, ctx=ctx)


def _pre_sep_tokens(args: Sequence[str]) -> list[str]:
    """Return CLI arguments preceding the ``--`` end-of-options separator."""
    tokens: list[str] = []
    for arg in args:
        if arg == "--":
            break
        tokens.append(arg)
    return tokens


_OUTPUT_FLAGS = frozenset({"--json", "-q", "--quiet", "--no-color", "--legacy-json"})


def _takes_value(group: click.Group, option: str) -> bool:
    """True when OPTION of GROUP is followed by a separate value."""
    return any(
        isinstance(param, click.Option) and option in param.opts and not param.is_flag
        for param in group.params
    )


def _move_output_flags(root: click.Group, args: list[str]) -> list[str]:
    """Move output flags typed before a command to just after it.

    ``sak --json cycle status`` and ``sak cycle --json status`` become
    ``sak cycle status --json``. The command still decides whether it accepts
    the flag. ARGS come back unchanged when nothing follows for the flags to join.
    """
    group = root
    kept: list[str] = []
    moved: list[str] = []
    rest = iter(enumerate(args, start=1))
    for index, arg in rest:
        if arg in _OUTPUT_FLAGS:
            moved.append(arg)
            continue
        kept.append(arg)
        if arg == "--":
            break
        if arg.startswith("-"):
            if _takes_value(group, arg):
                kept.extend(value for _, value in itertools.islice(rest, 1))
            continue
        command = group.commands.get(arg)
        if not isinstance(command, click.Group):
            return [*kept, *moved, *args[index:]]
        group = command
    return args


class _Interrupted(click.ClickException):
    """Ctrl-C, end of input at a prompt, or a declined confirmation."""

    exit_code = 130

    def __init__(self) -> None:
        super().__init__("Interrupted")

    def show(self, file: IO[Any] | None = None) -> None:
        click.echo("Aborted!", file=file, err=True)


def _environment_error(exc: Exception) -> click.ClickException | None:
    """Turn a file or database failure into a one-line error; ``None`` for anything else."""
    import sqlite3

    if isinstance(exc, BrokenPipeError) or not isinstance(exc, (OSError, sqlite3.Error)):
        return None
    from ..config import redact_secrets

    what = "Memory database error" if isinstance(exc, sqlite3.Error) else type(exc).__name__
    return click.ClickException(
        f"{what}: {redact_secrets(str(exc))}\n"
        "Run `sak doctor` to check your setup, or set SAK_DEBUG=1 for the traceback."
    )


class SakThaiGroup(click.Group):
    """Smart CLI group for Sak and Sak Family agents.

    Supports running like Claude Code / Gemini CLI / AGY:
    - When invoked without subcommands in an interactive terminal, launches the
      interactive agent chat directly.
    - When invoked with a task prompt or options that do not match a known subcommand,
      automatically dispatches them to `run` (unless `SAK_NO_IMPLICIT_RUN` is set).
      A lone unknown word, lone unknown flag, or near-miss of a command name is a
      usage error with a suggestion instead.
    - Text piped to stdin is added to the task, or is the task when none is typed.
    - `sak --help` or `sak --version` display standard CLI info (with `sakthai` alias).
    - All existing subcommands (`status`, `doctor`, `mcp`, `gateway`, etc.) dispatch normally.
    """

    commands: _LazyCommands

    def main(
        self,
        args: Sequence[str] | None = None,
        prog_name: str | None = None,
        complete_var: str | None = None,
        standalone_mode: bool = True,
        windows_expand_args: bool = True,
        **extra: Any,
    ) -> Any:
        raw_args = sys.argv[1:] if args is None else list(args)
        tokens = _pre_sep_tokens(raw_args)
        if not standalone_mode or "--json" not in tokens:
            return super().main(
                args=args,
                prog_name=prog_name,
                complete_var=complete_var,
                standalone_mode=standalone_mode,
                windows_expand_args=windows_expand_args,
                **extra,
            )

        def _json_out() -> Any:
            from ._output import OutputContext

            return OutputContext(
                json_output=True,
                quiet="-q" in tokens or "--quiet" in tokens,
                no_color="--no-color" in tokens,
                legacy_json="--legacy-json" in tokens,
            )

        try:
            rv = super().main(
                args=args,
                prog_name=prog_name,
                complete_var=complete_var,
                standalone_mode=False,
                windows_expand_args=windows_expand_args,
                **extra,
            )
            sys.exit(rv if isinstance(rv, int) and not isinstance(rv, bool) else 0)
        except _Interrupted as exc:
            _json_out().error(exc.message, code="INTERRUPTED", exc=exc, exit_code=exc.exit_code)
        except click.UsageError as exc:
            from ._output import EXIT_USAGE

            _json_out().error(
                exc.format_message(),
                code="USAGE_ERROR",
                exc=exc,
                exit_code=exc.exit_code or EXIT_USAGE,
            )
        except click.ClickException as exc:
            from ._output import EXIT_ERROR

            _json_out().error(
                exc.format_message(),
                code="CLI_ERROR",
                exc=exc,
                exit_code=exc.exit_code or EXIT_ERROR,
            )
        except BrokenPipeError:
            # The reader (`| head`) is gone, so there is nobody to send an envelope to.
            # Python flushes stdout again on exit; give it something that can be flushed.
            sys.stdout = io.StringIO()
            sys.exit(1)
        except Exception as exc:
            from ._output import EXIT_ERROR

            _json_out().error(
                str(exc),
                code="INTERNAL_ERROR",
                exc=exc,
                exit_code=EXIT_ERROR,
            )

    def invoke(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except (KeyboardInterrupt, EOFError, click.Abort) as exc:
            # Click itself would exit 1, the same as a failure.
            raise _Interrupted from exc
        except Exception as exc:
            error = None if os.environ.get("SAK_DEBUG") == "1" else _environment_error(exc)
            if error is None:
                raise
            raise error from exc

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        if _OUTPUT_FLAGS.intersection(_pre_sep_tokens(args)):
            args = _move_output_flags(self, args)
        has_help = any(a in ("--help", "-h") for a in args)
        has_version = any(a in ("--version", "-V") for a in args)
        if (
            not has_help
            and not has_version
            and not _implicit_run_disabled()
            and args
            and args[0] not in self.commands
        ):
            if args[0].startswith("-"):
                if _is_option_first_run(args):
                    args = ["run", *args]
            else:
                # Completing a line must not fail on a word it does not know.
                if not ctx.resilient_parsing:
                    _reject_mistyped_command(ctx, args, self.commands)
                args = ["run", *args]
        return super().parse_args(ctx, args)

    def shell_complete(self, ctx: click.Context, incomplete: str) -> list[CompletionItem]:
        """Complete command names from the table; click's version imports every module."""
        from click.shell_completion import CompletionItem

        names = [
            CompletionItem(name, help=self.commands.short_help(name, 80))
            for name in self.list_commands(ctx)
            if name.startswith(incomplete) and not self.commands.is_hidden(name)
        ]
        return names + click.Command.shell_complete(self, ctx, incomplete)

    def format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        visible = [name for name in self.list_commands(ctx) if not self.commands.is_hidden(name)]
        if not visible:
            return
        limit = formatter.width - 6 - max(len(name) for name in visible)
        visible_set = set(visible)
        assigned: set[str] = set()
        for title, members in _COMMAND_SECTIONS:
            rows = [
                (name, self.commands.short_help(name, limit))
                for name in members
                if name in visible_set
            ]
            if rows:
                assigned.update(name for name, _ in rows)
                with formatter.section(title):
                    formatter.write_dl(rows)
        leftover = [name for name in visible if name not in assigned]
        if leftover:
            with formatter.section("Other Commands"):
                formatter.write_dl(
                    [(name, self.commands.short_help(name, limit)) for name in leftover]
                )


@click.group(cls=SakThaiGroup, invoke_without_command=True, commands=_LazyCommands(_COMMANDS))
@click.option(
    "--version",
    "-V",
    is_flag=True,
    callback=_version_callback,
    expose_value=False,
    is_eager=True,
    help="Show the version and exit.",
)
@click.pass_context
def main(ctx: click.Context) -> None:
    """Sak (House of Sak) — a personal learning agent and autonomous agent platform with persistent memory."""
    from .. import user_config

    # Keys saved by `sak setup`; anything already exported in the shell wins.
    user_config.load_env_file()
    if ctx.invoked_subcommand == "setup":
        prog = cli_prog_name(ctx)
        click.echo(
            f"Note: `{prog} setup` is deprecated; use `{prog} doctor --fix` instead.",
            err=True,
        )
    elif ctx.invoked_subcommand is None:
        if _is_interactive():
            if not user_config.is_configured():
                click.echo(
                    "Welcome to Sak. First, choose a model provider "
                    f"(change it later with `{cli_prog_name(ctx)} doctor --fix`)."
                )
                ctx.invoke(main.commands["setup"])
            ctx.invoke(main.commands["chat"])
            return
        from ._stdin import read_piped_input

        if not _implicit_run_disabled() and read_piped_input(ctx) is not None:
            ctx.invoke(main.commands["run"])  # picks the same input up from the context
        else:
            click.echo(ctx.get_help())


__all__ = ["cli_prog_name", "main"]
