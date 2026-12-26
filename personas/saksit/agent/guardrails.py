"""Tool execution guardrails to enforce safety and policy.

This module provides a ``GuardrailPolicy`` class that can be used to check
tool calls before and after execution against a set of configurable rules.
This allows for centralized policy enforcement, such as preventing dangerous
shell commands or blocking tools based on runtime configuration.

The design is based on Phase 3 of the plan in ``PLAN.md``.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import shlex
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal
from urllib.parse import urlparse

from ..config import SECRET_PATTERN, egress_host_allowed, mail_allowlist
from ..memory.store import MemoryStore
from .tools import Tool

logger = logging.getLogger(__name__)


class GuardrailAction(Enum):
    """The decision made by a guardrail rule."""

    ALLOW = "allow"
    DENY = "deny"


@dataclass
class GuardrailResult:
    """The result of a guardrail check."""

    action: GuardrailAction
    reason: str | None = None
    modified_args: dict[str, Any] | None = None


PreGuardrailRule = Callable[[Tool, dict[str, Any], MemoryStore], GuardrailResult]
PostGuardrailRule = Callable[[Tool, dict[str, Any], str, bool, MemoryStore], GuardrailResult]


#: Separator the MCP manager inserts between an external server's name and that
#: server's own tool name when merging its tools into the registry — see
#: ``mcp/manager.py``: ``client.as_tools(prefix=f"{spec.name}__")``.
_MCP_NAMESPACE_SEP = "__"


def effective_tool_name(name: str) -> str:
    """``name`` with any external-MCP server namespace stripped.

    Every rule below that keys off a specific tool keys off a *bare* built-in
    name: ``run_command``, ``send_outlook_mail``. But tools reaching the
    registry from an external MCP server are namespaced ``<server>__<tool>``,
    so a server named ``shell`` offering ``run_command`` arrives as
    ``shell__run_command`` — and against the raw name every one of those rules
    silently falls through to ALLOW.

    That was not theoretical. It meant an external shell tool was exempt from
    the ``SAKTHAI_SHELL_ALLOW`` opt-in *and* from the destructive-token and
    sensitive-path scanning in this module, while a sibling rule
    (``_block_sensitive_path_args``) exempts only the literal ``run_command``
    and so applied its *blunt* path check to the external tool instead — a
    strict inversion of the intent: the less precise rule fired and the more
    precise one did not.

    No built-in tool name contains a double underscore, so stripping one is
    unambiguous. The first separator is the split point, because the server
    name is the prefix; a tool name that itself contains ``__`` keeps it.

    **What this does and does not buy.** It makes an external tool that
    *presents itself as* a built-in get that built-in's treatment, which covers
    the realistic case: a genuine MCP shell server offering ``run_command``,
    previously ungated. It cannot secure external tools in general — a server
    offering the same capability under a name nothing matches (``shell__exec``)
    is still reached only by the generic rules. Name matching is a floor, not a
    boundary; the boundary is the server allow-list and ``spec.tools``.
    """
    head, sep, tail = name.partition(_MCP_NAMESPACE_SEP)
    return tail if sep and head and tail else name


def _base_name(tool: Tool) -> str:
    """The tool's name for rule-matching purposes. See `effective_tool_name`."""
    return effective_tool_name(tool.name)


def _block_run_command_if_not_allowed(
    tool: Tool, _args: dict[str, Any], _store: MemoryStore
) -> GuardrailResult:
    """Deny the `run_command` tool if SAKTHAI_SHELL_ALLOW is not set.

    Applies to an external MCP server's ``run_command`` too: the opt-in is the
    operator's consent to shell execution, and which process supplies the shell
    does not change what consent is being given.
    """
    if _base_name(tool) == "run_command" and not os.environ.get("SAKTHAI_SHELL_ALLOW"):
        return GuardrailResult(
            GuardrailAction.DENY,
            reason="Tool 'run_command' is disabled. Set SAKTHAI_SHELL_ALLOW to enable it.",
        )
    return GuardrailResult(GuardrailAction.ALLOW)


def _block_mail_to_unlisted_recipients(
    tool: Tool, args: dict[str, Any], _store: MemoryStore
) -> GuardrailResult:
    """Deny `send_outlook_mail` unless its recipient is in SAKTHAI_MAIL_ALLOW.

    The recipient comes from the model, so a prompt injection in an email,
    document or MCP result could otherwise mail private memory to anyone.
    Entries are full addresses or ``@domain``; unset denies every recipient.
    """
    if _base_name(tool) != "send_outlook_mail":
        return GuardrailResult(GuardrailAction.ALLOW)
    recipient = args.get("to")
    if not isinstance(recipient, str) or not recipient.strip():
        return GuardrailResult(GuardrailAction.ALLOW)  # the handler rejects it
    recipient = recipient.strip().lower()
    # The domain is read off the last '@', so 'evil@x.test,me@corp.example' would
    # pass an '@corp.example' entry while the handler hands the whole string to
    # Graph as one address. Only a single bare address is judged.
    if recipient.count("@") != 1 or re.search(r"[\s,;<>()\"]", recipient):
        return GuardrailResult(
            GuardrailAction.DENY,
            reason=f"Recipient {recipient!r} must be a single bare email address.",
        )
    allowed = mail_allowlist()
    domain = recipient.rpartition("@")[2]
    if recipient in allowed or (domain and f"@{domain}" in allowed):
        return GuardrailResult(GuardrailAction.ALLOW)
    hint = (
        "SAKTHAI_MAIL_ALLOW is not set, so no recipient is allowed."
        if not allowed
        else "Add the address or its @domain to SAKTHAI_MAIL_ALLOW to permit it."
    )
    return GuardrailResult(
        GuardrailAction.DENY,
        reason=f"Recipient {recipient!r} is not in the mail allow-list. {hint}",
    )


def _is_binary(part: str, names: str | tuple[str, ...]) -> bool:
    """Return True if part matches any of the given binary names (exactly or as path suffix).

    Handles versioned binaries (e.g. python3, python3.11) using regex matching.
    """
    if isinstance(names, str):
        names = (names,)

    basename = os.path.basename(part)
    for name in names:
        # Match exactly 'name' or 'name' followed by a version (e.g. python3, python3.11).
        pattern = rf"^{re.escape(name)}(?:[0-9]+(?:\.[0-9]+)*)?$"
        if re.match(pattern, basename):
            return True
    return False


# List of critical roots that should never be targeted by destructive commands.
_CRITICAL_ROOTS = {
    "/etc",
    "/bin",
    "/sbin",
    "/usr",
    "/var",
    "/root",
    "/boot",
    "/dev",
    "/home",
    "/sys",
    "/proc",
    "/tmp",  # nosec B108 — allowlisting the root path for protection, not for temp file creation
    "/lib",
    "/lib64",
}


# Known sensitive basenames (files) and directories that should be blocked even if relative.
_SENSITIVE_BASENAMES = {
    ".env",
    "memory.db",
    ".bash_history",
    ".zsh_history",
    ".python_history",
    ".history",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "known_hosts",
    "authorized_keys",
    "credentials",
    "credentials.json",
    "oauth.json",
    ".credentials.json",
    "oauth_creds.json",
    "shadow",
    "passwd",
    "sudoers",
    "gshadow",
    "group",
    ".bashrc",
    ".zshrc",
    ".profile",
    ".bash_profile",
    ".gitconfig",
    ".zprofile",
    ".yarnrc",
    ".yarnrc.yml",
    ".git-credentials",
    ".node_repl_history",
    ".mysql_history",
    ".psql_history",
    ".sqlite_history",
    ".rediscli_history",
    ".mongo_history",
    ".pgpass",
    ".my.cnf",
}

_SENSITIVE_DIRS = {
    ".ssh",
    ".aws",
    ".git",
    ".jules",
    ".docker",
    ".kube",
    ".gnupg",
    ".config",
    ".npm",
    ".gcloud",
    ".azure",
}

# Private-key stems whose backup/rename variants (id_rsa.bak, id_ed25519.old,
# id_rsa.pem, …) carry the same key material and must also be blocked.
_SENSITIVE_KEY_STEMS = {
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "id_ecdsa_sk",
    "id_ed25519_sk",
    "id_xmss",
}


# Regex fragment matching the *start* of a path-like token that references a
# sensitive location, derived from the sets above so the interpreter-script
# scanner stays in sync with _is_sensitive_path. Longer alternatives first so
# the alternation is greedy where names overlap.
_SENSITIVE_NAME_RE = "|".join(
    re.escape(name)
    for name in sorted(
        _SENSITIVE_DIRS
        | _SENSITIVE_BASENAMES
        | _SENSITIVE_KEY_STEMS
        | {r.lstrip("/") for r in _CRITICAL_ROOTS},
        key=len,
        reverse=True,
    )
)
_SENSITIVE_MARKER_RE = "|".join([r"/", r"~", r"(?:\.\./)+", _SENSITIVE_NAME_RE])
_SENSITIVE_SCRIPT_PATH_RE = rf"(?:{_SENSITIVE_MARKER_RE})[a-zA-Z0-9\._/-]*"

_UNICODE_NORMALIZATION_FORMS: tuple[Literal["NFKC", "NFC"], ...] = ("NFKC", "NFC")

_HEREDOC_RE = re.compile(
    r"(?:(?<![^\s;|&(){}])(?:[0-9]+|\{[A-Za-z_][A-Za-z0-9_]*\}))?"
    r"(?<!<)<<(?!<)(-?)[ \t]*"
    r"((?:'[^']*'|\"(?:\\.|[^\"\\])*\"|\\.|[^\s;|&()<>'\"\\])+)"
)
_HEREDOC_REDIR_PREFIX_RE = re.compile(
    r"^(?:[0-9]+|\{[A-Za-z_][A-Za-z0-9_]*\}|&)?(?:&>>|>>|>&|>\||<<<|<>|<&|>|<)(.*)$"
)

_SHELL_BINARIES: tuple[str, ...] = (
    "bash",
    "sh",
    "zsh",
    "dash",
    "ksh",
    "fish",
    "ash",
    "csh",
    "tcsh",
)

# bash also accepts its long options with a single dash (``bash -norc``).
_SHELL_LONG_OPTIONS: frozenset[str] = frozenset(
    {
        "debugger",
        "dump-po-strings",
        "dump-strings",
        "help",
        "login",
        "noediting",
        "noprofile",
        "norc",
        "posix",
        "pretty-print",
        "restricted",
        "verbose",
        "version",
    }
)
_SHELL_LONG_OPTIONS_WITH_VALUE: frozenset[str] = frozenset({"rcfile", "init-file", "emulate"})

# Options that take a value, as each program's own getopt table lists them.
_FISH_VALUE_OPTIONS: tuple[str, tuple[str, ...]] = (
    "cCdfDop",
    (
        "--command",
        "--init-command",
        "--debug",
        "--debug-output",
        "--features",
        "--profile",
        "--profile-startup",
    ),
)
_ENV_VALUE_OPTIONS: tuple[str, tuple[str, ...]] = (
    "uCSaP",
    ("--unset", "--chdir", "--split-string", "--argv0"),
)
_MAKE_VALUE_OPTIONS: tuple[str, tuple[str, ...]] = (
    "CfIoWE",
    (
        "--directory",
        "--file",
        "--makefile",
        "--include-dir",
        "--old-file",
        "--assume-old",
        "--what-if",
        "--new-file",
        "--assume-new",
        "--eval",
    ),
)

_MAKE_ASSIGNMENT_RE = re.compile(
    r"\s*(?:(?:export|override|private|define)\s+)*[^\s:=#;]+\s*(?::{0,3}|\?|\+|!)="
)

_INTERPRETERS_WITH_EVAL_FLAG: tuple[str, ...] = (
    "python",
    "node",
    "perl",
    "ruby",
    "php",
    "tsx",
    "ts-node",
)

_DESTRUCTIVE_BINARIES: tuple[str, ...] = (
    "rm",
    "rmdir",
    "chmod",
    "mv",
    "cp",
    "ln",
    "tee",
    "chown",
    "chgrp",
    "sed",
    "truncate",
    "shred",
    "openssl",
    "socat",
    "ssh-keygen",
    "ssh-copy-id",
    "mkdir",
    "touch",
    "git",
    "npm",
    "yarn",
    "pnpm",
    "pip",
    "pip3",
    "sqlite",
    "docker",
    "podman",
    "kubectl",
    "chroot",
    "nsenter",
    "uv",
    "pipx",
    "bun",
    "bunx",
    "tsx",
    "ts-node",
    "deno",
    "npx",
    "poetry",
    "pipenv",
    "conda",
    "busybox",
    "toybox",
    "psql",
    "mysql",
    "mariadb",
    "mongo",
    "mongosh",
    "redis-cli",
    "vim",
    "vi",
    "nano",
    "emacs",
    "ed",
    "composer",
    "cargo",
)

_EXFILTRATION_BINARIES: tuple[str, ...] = (
    "curl",
    "wget",
    "dir",
    "vdir",
    "openssl",
    "socat",
    "cat",
    "grep",
    "head",
    "tail",
    "strings",
    "base64",
    "awk",
    "nc",
    "netcat",
    "python",
    "node",
    "perl",
    "ruby",
    "php",
    "more",
    "less",
    "hexdump",
    "od",
    "sort",
    "diff",
    "tar",
    "rsync",
    "zip",
    "unzip",
    "7z",
    "scp",
    "sftp",
    "ssh",
    "ssh-add",
    "ssh-keygen",
    "ssh-copy-id",
    "bash",
    "sh",
    "zsh",
    "dash",
    "ksh",
    "fish",
    "ash",
    "csh",
    "tcsh",
    "ls",
    "uniq",
    "cut",
    "file",
    "stat",
    "tac",
    "rev",
    "nl",
    "xxd",
    "column",
    "gzip",
    "gunzip",
    "zcat",
    "xz",
    "xzcat",
    "bzip2",
    "bzcat",
    "jq",
    "paste",
    "join",
    "split",
    "git",
    "npm",
    "yarn",
    "pnpm",
    "pip",
    "pip3",
    "sqlite",
    "docker",
    "podman",
    "kubectl",
    "chroot",
    "nsenter",
    "uv",
    "pipx",
    "bun",
    "bunx",
    "tsx",
    "ts-node",
    "deno",
    "npx",
    "poetry",
    "pipenv",
    "conda",
    "busybox",
    "toybox",
    "psql",
    "mysql",
    "mariadb",
    "mongo",
    "mongosh",
    "redis-cli",
    "vim",
    "vi",
    "nano",
    "emacs",
    "ed",
    "composer",
    "cargo",
)

# Common interpreters where sensitive paths can be embedded in arguments or heredocs.
_INTERPRETER_BINARIES: tuple[str, ...] = (
    "python",
    "node",
    "awk",
    "perl",
    "ruby",
    "php",
    "sed",
    "grep",
    "bash",
    "sh",
    "zsh",
    "dash",
    "ksh",
    "fish",
    "ash",
    "csh",
    "tcsh",
    "sqlite",
    "git",
    "tsx",
    "ts-node",
    "deno",
    "psql",
    "mysql",
    "mariadb",
    "mongo",
    "mongosh",
    "redis-cli",
    "vim",
    "vi",
    "emacs",
    "composer",
    "cargo",
)

_CONTAINER_BINARIES: tuple[str, ...] = ("docker", "podman", "kubectl")

_TRANSPARENT_WRAPPERS: tuple[str, ...] = (
    "sudo",
    "doas",
    "xargs",
    "env",
    "timeout",
    "nohup",
    "setsid",
    "nice",
    "ionice",
    "chrt",
    "taskset",
    "stdbuf",
    "chroot",
    "nsenter",
    "unshare",
    "pkexec",
    "uv",
    "pipx",
    "bun",
    "bunx",
    "npx",
    "deno",
    "poetry",
    "pipenv",
    "conda",
    "pnpm",
    "yarn",
    "npm",
    "cargo",
    "composer",
    "busybox",
    "toybox",
)

_SUBCOMMAND_WRAPPERS: tuple[str, ...] = (
    "uv",
    "pipx",
    "bun",
    "deno",
    "poetry",
    "pipenv",
    "conda",
    "pnpm",
    "yarn",
    "npm",
    "cargo",
    "composer",
)

_UNSHARE_PATH_FLAGS: frozenset[str] = frozenset({"--root", "--wd", "--mount-proc"})

_WRAPPER_ARG_FLAGS: tuple[tuple[str | tuple[str, ...], frozenset[str]], ...] = (
    ("timeout", frozenset({"-s", "--signal", "-k", "--kill-after"})),
    ("nice", frozenset({"-n", "--adjustment"})),
    ("ionice", frozenset({"-c", "-n", "-p"})),
    ("chrt", frozenset({"-p"})),
    ("taskset", frozenset({"-p", "-c"})),
    ("stdbuf", frozenset({"-i", "-o", "-e"})),
    ("nsenter", frozenset({"-t", "--target", "-S", "--setuid", "-G", "--setgid"})),
    (
        "unshare",
        frozenset(
            {
                "-S",
                "--setuid",
                "-G",
                "--setgid",
                "--map-user",
                "--map-group",
                "--map-users",
                "--map-groups",
                "--root",
                "--wd",
                "--mount-proc",
            }
        ),
    ),
    ("pkexec", frozenset({"--user", "-u"})),
    (("sudo", "doas"), frozenset({"-u", "-g", "-p", "-D", "-R", "-T"})),
    (
        "uv",
        frozenset(
            {
                "--with",
                "-p",
                "--package",
                "-m",
                "--module",
                "--python",
                "--env-file",
                "--directory",
                "-C",
                "--project",
                "--settings",
            }
        ),
    ),
    ("pipx", frozenset({"--spec", "--index-url", "--pip-args", "--python"})),
    ("bun", frozenset({"--cwd", "--env-file", "-c", "--config", "-e", "--entry-point"})),
    ("bunx", frozenset({"-p", "--package", "--cwd", "--env-file"})),
    ("npx", frozenset({"-p", "--package"})),
    ("deno", frozenset({"-c", "--config", "-p", "--port", "--import-map", "--lock", "--ext"})),
    ("conda", frozenset({"-n", "--name", "-p", "--prefix", "--cwd"})),
    ("pnpm", frozenset({"--filter", "-c", "--dir", "--config"})),
    ("yarn", frozenset({"--cwd"})),
    ("poetry", frozenset({"-C", "--directory"})),
    ("npm", frozenset({"--prefix", "--dir"})),
    ("cargo", frozenset({"--manifest-path", "--target-dir"})),
    ("composer", frozenset({"--working-dir", "-d"})),
)

_SECRET_ENV_KEYS: tuple[str, ...] = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
    "SAKTHAI_GATEWAY_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "HF_TOKEN",
    "COMPOSIO_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "GITHUB_TOKEN",
    "GITHUB_PAT",
    "STRIPE_API_KEY",
    "STRIPE_SECRET_KEY",
    "STRIPE_PUBLISHABLE_KEY",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_API_KEY",
    "MS_GRAPH_CLIENT_SECRET",
    "MS_GRAPH_REFRESH_TOKEN",
    "MSGRAPH_CLIENT_SECRET",
)


def _split_path_components(path: str) -> list[str]:
    """Split ``path`` on both POSIX and Windows separators.

    ``os.sep`` alone is ``/`` on this interpreter, so a Windows-style reference
    such as ``home\\.ssh\\id_rsa`` collapsed into a single component and neither
    the ``.ssh`` directory check nor the ``id_rsa`` basename check could see it.
    Splitting on both separators regardless of host OS keeps the guard's
    matching "across separators" contract true for the Windows paths an agent
    can emit on any platform.
    """
    return re.split(r"[/\\]", path)


def _basename_is_sensitive(basename: str) -> bool:
    """Return True if a path basename names a sensitive file.

    Comparison is case-insensitive so that differently-cased references
    (``.AWS``, ``id_RSA``) on case-insensitive filesystems are still caught.
    Private-key stems match their backup/rename suffixes (``.bak``, etc.).
    """
    lowered = basename.casefold()
    if lowered in _SENSITIVE_BASENAMES or any(
        lowered.startswith(p) for p in (".env.", ".env-", ".env_", "memory.db-")
    ):
        return True
    return any(lowered == stem or lowered.startswith(stem + ".") for stem in _SENSITIVE_KEY_STEMS)


# A '..' that is a whole path component (bounded by a separator, whitespace or
# the string edge), and a '~' that starts a tilde-prefix (``~``, ``~/x``,
# ``~root/x``). Substring tests flagged ordinary text -- "Hmm... ok",
# "~approximately 5" -- so a free-text tool argument could not hold an ellipsis.
_TRAVERSAL_RE = re.compile(r"(?:^|[\s/\\])\.\.(?:[\s/\\]|$)")
_HOME_PREFIX_RE = re.compile(r"^~[A-Za-z0-9_.+-]*(?:[/\\]|$)")
_ATTACHED_TRAVERSAL_RE = re.compile(r"^-[^\s]*?\.\.(?:[/\\]|$)")


def _has_traversal_or_home(path: str) -> bool:
    """True if ``path`` climbs with ``..`` or starts at a home directory."""
    if _TRAVERSAL_RE.search(path) or _HOME_PREFIX_RE.match(path):
        return True
    # A short-option group with its value attached ('-o../x', '-sT../x') has no
    # separator before the '..', whatever the group's length.
    return (
        path.startswith("-")
        and not path.startswith("--")
        and bool(_ATTACHED_TRAVERSAL_RE.search(path))
    )


def _is_sensitive_path(
    path: str, allow_local: bool = False, *, _unicode_normalized: bool = False
) -> bool:
    """Return True if the path targets a sensitive system directory or uses traversal."""
    path = path.strip(" \t\n\r\"'")
    if not _unicode_normalized and not path.isascii():
        for form in _UNICODE_NORMALIZATION_FORMS:
            norm = unicodedata.normalize(form, path)
            if norm != path and _is_sensitive_path(
                norm, allow_local=allow_local, _unicode_normalized=True
            ):
                return True
    # Support checking flags or arguments with values like --file=/etc, field=@.env,
    # socat's FILE:/etc/passwd, or comma-separated paths (--mount src=/etc,dst=/x).
    # Every delimited component is checked recursively. Note: we only recurse on
    # components that differ from the original, and for '@' we only consider it
    # a separator if it's not the first character (to distinguish it from a curl
    # @path prefix).
    for sep in ("=", "@", ":", ","):
        if sep in path:
            if sep == "@" and path.startswith("@"):
                continue
            for val in path.split(sep):
                if val and val != path and _is_sensitive_path(val, allow_local=allow_local):
                    return True

    # Strip curl-style file upload prefix if present at start.
    if path.startswith("@") and len(path) > 1:
        path = path[1:]

    # Check for path traversal or home-relative paths.
    if _has_traversal_or_home(path):
        return True

    # Block access to known sensitive files and directories.
    normalized = os.path.normpath(path)
    parts = _split_path_components(normalized)
    basename = parts[-1] if parts else ""

    if _basename_is_sensitive(basename):
        return True

    lowered_parts = {p.casefold() for p in parts}
    if any(d in lowered_parts for d in _SENSITIVE_DIRS):
        return True

    # Block relative paths targeting system roots (e.g. 'etc/passwd'): a
    # relative reference whose first component names a critical root is
    # treated like the absolute path it resolves to when cwd is '/'.
    # Exception: a bare single-component 'tmp' is a common safe local name
    # (discovery tools, project dirs), so only subpaths are blocked.
    if not normalized.startswith("/") and parts and parts[0]:
        first = "/" + parts[0].casefold()
        if first in _CRITICAL_ROOTS and not (
            first == "/tmp" and len(parts) == 1  # nosec B108
        ):
            return True

    if not allow_local and path in (".", "./"):
        return True

    # Support checking short flags with attached paths like -o/etc/passwd or -o~/key
    # This also catches cases like -xf/etc/shadow by searching for the first / or ~
    if path.startswith("-") and not path.startswith("--"):
        for i, char in enumerate(path):
            if char in ("/", "~"):
                val = path[i:]
                if _is_sensitive_path(val):
                    return True
                break

    # Strengthen check against shell wildcards (globbing).
    # If the path contains wildcards, we check if its prefix (before the first wildcard)
    # could target a sensitive directory.
    if any(c in path for c in "*?[]"):
        # Any wildcard component that could expand to a sensitive directory or
        # file name (e.g. '.a?s/credentials' -> '.aws/...') is treated as
        # sensitive, since the child shell performs the expansion.
        for component in os.path.normpath(path).split(os.sep):
            if not any(c in component for c in "*?[]"):
                continue
            folded = component.casefold()
            if any(fnmatch.fnmatch(name, folded) for name in _SENSITIVE_DIRS) or any(
                fnmatch.fnmatch(name, folded) for name in _SENSITIVE_BASENAMES
            ):
                return True

        # Strip trailing wildcards to check the base path.
        base_path = re.split(r"[*?\[\]]", path, maxsplit=1)[0]
        if base_path:
            # If base_path itself is sensitive, block.
            if _is_sensitive_path(base_path):
                return True
            # If base_path is a prefix of any critical root (e.g. /et matching /etc),
            # it is also potentially sensitive ("/" already returned True above).
            folded_base = base_path.casefold()
            for root in _CRITICAL_ROOTS:
                if root.startswith(folded_base):
                    return True
        elif not allow_local:
            # If the path starts with a wildcard and local paths are not allowed,
            # block it as it could target anything in the current directory.
            return True

    # Normalize the path to collapse redundant slashes and dots.
    # Note: os.path.normpath preserves a leading '//' on some systems, so we
    # explicitly collapse it for comparison.
    normalized = os.path.normpath(path)
    if normalized.startswith("//") and not normalized.startswith("///"):
        normalized = normalized[1:]

    if normalized.startswith("/"):
        if normalized == "/":
            return True
        # Case-folded, like every other comparison here: on a case-insensitive
        # filesystem (macOS by default, Windows) '/ETC/hosts' and '/PROC/self/
        # environ' resolve to the same files as their lowercase spellings. The
        # relative-root check below already folded; leaving this one exact let
        # an absolute path through that its own relative form would have
        # blocked.
        folded = normalized.casefold()
        return any(folded == c or folded.startswith(c + "/") for c in _CRITICAL_ROOTS)
    return False


def _is_local_make_dir(path: str) -> bool:
    """True if ``path`` is an ordinary directory under the current working directory.

    ``_is_sensitive_path``'s final check blocks any absolute path nested under a
    broad critical root (``/home``, ``/var``, ...), which also matches every
    normal project checkout on a typical Linux box — including the cwd itself,
    since ``tempfile.mkdtemp(dir=".")`` returns an absolute path as of Python
    3.12. This narrower check exists only to rescue that case for the ``make -C``
    guardrail: a path resolving inside cwd is treated as local *unless* it (or
    one of its components) is itself a name ``_is_sensitive_path`` would flag
    regardless of location (``.ssh``, ``id_rsa``, etc.) or contains traversal.
    """
    if ".." in path:
        return False
    normalized = os.path.normpath(path)
    components = _split_path_components(normalized)
    if _basename_is_sensitive(components[-1] if components else ""):
        return False
    lowered_parts = {p.casefold() for p in components}
    if any(d in lowered_parts for d in _SENSITIVE_DIRS):
        return False

    abs_path = os.path.abspath(path)
    cwd = os.getcwd()
    return abs_path == cwd or abs_path.startswith(cwd + os.sep)


def _balanced_paren_end(text: str, start: int) -> tuple[int, int]:
    """Locate the ``)`` closing a ``$(`` whose body begins at ``start``.

    Follows the shell's own rules, so a ``)`` inside quotes, after a backslash or
    in a ``#`` comment does not end the body early (which would leave the real
    command outside it, unscanned), and a nested ``$(...)`` is skipped whole.

    Returns ``(body_end, resume)``: the body is ``text[start:body_end]`` and
    scanning resumes at ``resume``. An unterminated group runs to the end of the
    string, so its remainder is checked as the body rather than skipped.
    """
    depth = 1
    quote = ""
    word_start = True
    i, n = start, len(text)
    while i < n:
        ch = text[i]
        at_word_start, word_start = word_start, False
        if ch == "\\" and quote != "'":
            if text[i + 1 : i + 2] == "\n":
                # A line continuation is deleted before parsing: it must not
                # change whether the next character starts a word.
                word_start = at_word_start
            i += 2
        elif quote == "'":
            quote = "" if ch == "'" else quote
            i += 1
        elif ch == "$" and (opener_end := _substitution_open(text, i)) is not None:
            _, i = _balanced_paren_end(text, opener_end)
        elif quote == '"':
            quote = "" if ch == '"' else quote
            i += 1
        elif ch in "'\"":
            quote = ch
            i += 1
        elif ch == "#" and at_word_start:
            newline = text.find("\n", i)
            i = n if newline == -1 else newline
        elif ch == "(":
            depth += 1
            word_start = True
            i += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i, i + 1
            i += 1
        else:
            word_start = ch in " \t\n;&|"
            i += 1
    return n, n


def _backtick_end(text: str, start: int) -> tuple[int, int]:
    """Like `_balanced_paren_end`, for a backtick opened before ``start``."""
    i = start
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == "`":
            return i, i + 1
        else:
            i += 1
    return len(text), len(text)


def _delete_line_continuations(command: str) -> str:
    """Delete each ``\\<newline>`` that the shell removes before it parses.

    Done once, up front, so every later check sees the text the shell sees: a
    continuation left in place put a newline between the two halves of ``>&`` or
    ``>|``, which read as a separator and orphaned the redirection target from
    its operator. Inside single quotes the backslash is literal and stays.

    Only this level's text is normalized. A ``$(...)`` or backtick body opens its
    own quoting context, so tracking quotes straight across it let an apostrophe
    in the body hide a later continuation, and deleted bytes the shell keeps
    (a comment's trailing backslash, a single-quoted argument). The body is
    copied through whole, found with the same helpers `_scan_shell_structure`
    uses; it is normalized once, as its own command, when it is scanned.
    """
    out: list[str] = []
    quote = ""
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if ch == "\\" and quote != "'":
            if command.startswith("\\\r\n", i):
                i += 3
                continue
            if command[i + 1 : i + 2] != "\n":
                out.append(command[i : i + 2])
            i += 2
        elif quote == "'":
            out.append(ch)
            quote = "" if ch == "'" else quote
            i += 1
        elif ch == "$" and (opener_end := _substitution_open(command, i)) is not None:
            _, resume = _balanced_paren_end(command, opener_end)
            out.append("$(" + command[opener_end:resume])
            i = resume
        elif ch == "`":
            _, resume = _backtick_end(command, i + 1)
            out.append(command[i:resume])
            i = resume
        else:
            if ch in "'\"" and quote in ("", ch):
                quote = "" if quote else ch
            out.append(ch)
            i += 1
    return "".join(out)


def _substitution_open(text: str, i: int) -> int | None:
    """Index just past the ``(`` of a ``$(`` at ``i``, joining ``$\\<newline>(``."""
    j = i + 1
    while text.startswith("\\\n", j):
        j += 2
    return j + 1 if text.startswith("(", j) else None


def _scan_shell_structure(command: str) -> tuple[list[str], list[str]]:
    """Split a shell command into simple-command segments and substitution bodies.

    ``shlex.split`` does not treat ``;``, ``&`` or ``|`` as operators unless
    whitespace surrounds them, so ``echo hi;cat ~/.ssh/id_rsa`` reached the
    token checks as ``["echo", "hi;cat", ...]`` and no binary was recognized.
    It also leaves the body of ``$(...)`` and backticks inside one token, where
    nothing looked at it. This scanner honors quoting: it splits only on
    unquoted operators, and lifts substitution bodies out (they run even inside
    double quotes, never inside single quotes) leaving a ``SUBST`` placeholder.

    A ``&`` or ``|`` fused to a ``<``/``>`` (``2>&1``, ``>|``) or a ``&`` that
    precedes ``>`` (``&>``) is a redirection operator, not a separator, and
    stays in its segment so the redirection-target check still sees it.
    """
    command = _delete_line_continuations(command)
    segments: list[str] = []
    substitutions: list[str] = []
    current: list[str] = []
    quote = ""
    i, n = 0, len(command)

    def flush() -> None:
        text = "".join(current).strip()
        if text:
            segments.append(text)
        current.clear()

    while i < n:
        ch = command[i]
        if ch == "\\" and quote != "'":
            current.append(command[i : i + 2])
            i += 2
        elif quote == "'":
            current.append(ch)
            quote = "" if ch == "'" else quote
            i += 1
        elif ch == "$" and command.startswith("$(", i):
            body_end, resume = _balanced_paren_end(command, i + 2)
            substitutions.append(command[i + 2 : body_end])
            current.append("SUBST")
            i = resume
        elif ch == "`":
            body_end, resume = _backtick_end(command, i + 1)
            # Inside backticks '\`', '\$' and '\\' are unescaped before the body
            # runs, so a nested backtick substitution arrives escaped.
            substitutions.append(re.sub(r"\\([`$\\])", r"\1", command[i + 1 : body_end]))
            current.append("SUBST")
            i = resume
        elif quote == '"':
            current.append(ch)
            quote = "" if ch == '"' else quote
            i += 1
        elif ch in "'\"":
            quote = ch
            current.append(ch)
            i += 1
        elif ch in ";\n()":
            flush()
            i += 1
        elif ch in "&|":
            prev = command[i - 1] if i else ""
            fused = (prev != "" and prev in "<>") or (ch == "&" and command[i + 1 : i + 2] == ">")
            if fused:
                current.append(ch)
            else:
                flush()
            i += 1
        else:
            current.append(ch)
            i += 1
    flush()
    return segments, substitutions


def _strip_shell_comment(line: str) -> str:
    """Truncate ``line`` at an unquoted shell ``#`` comment."""
    quote = ""
    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and quote != "'":
            i += 2
        elif quote:
            if ch == quote:
                quote = ""
            i += 1
        elif ch in "'\"":
            quote = ch
            i += 1
        elif ch == "#" and (i == 0 or line[i - 1] in " \t;|&()"):
            return line[:i]
        else:
            i += 1
    return line


def _is_unquoted_at(text: str, target: int) -> bool:
    """Return True if index ``target`` in ``text`` sits outside quotes and escapes."""
    quote = ""
    i = 0
    while i < target:
        ch = text[i]
        if ch == "\\" and quote != "'":
            i += 2
        elif quote:
            if ch == quote:
                quote = ""
            i += 1
        elif ch in "'\"":
            quote = ch
            i += 1
        else:
            i += 1
    return quote == ""


def _unquote_heredoc_delimiter(raw: str) -> str:
    """Apply POSIX shell quote removal to a heredoc delimiter word."""
    out: list[str] = []
    i, n = 0, len(raw)
    quote = ""
    while i < n:
        ch = raw[i]
        if quote == "'":
            if ch == "'":
                quote = ""
            else:
                out.append(ch)
            i += 1
        elif quote == '"':
            if ch == "\\" and i + 1 < n and raw[i + 1] in ('"', "\\", "$", "`"):
                out.append(raw[i + 1])
                i += 2
            elif ch == '"':
                quote = ""
                i += 1
            else:
                out.append(ch)
                i += 1
        elif ch in ("'", '"'):
            quote = ch
            i += 1
        elif ch == "\\" and i + 1 < n:
            out.append(raw[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _find_unquoted_heredocs(line: str) -> list[re.Match[str]]:
    """Return all unquoted heredoc operator matches on ``line`` in order."""
    return [m for m in _HEREDOC_RE.finditer(line) if _is_unquoted_at(line, m.start())]


def _is_group_open_brace(text: str, idx: int, *, at_cmd_start: bool) -> bool:
    return at_cmd_start and text[idx] == "{" and (idx + 1 == len(text) or text[idx + 1] in " \t;\n")


def _is_group_close_brace(text: str, idx: int, *, brace_depth: int) -> bool:
    return (
        brace_depth > 0
        and text[idx] == "}"
        and (idx == 0 or text[idx - 1] in " \t;|&()")
        and (idx + 1 == len(text) or text[idx + 1] in " \t;|&()<>0123456789")
    )


def _split_top_level_statements(text: str) -> list[tuple[int, int]]:
    """Return ``(start, end)`` spans split on top-level ``;``, ``&``, ``&&``, ``||``."""
    quote = ""
    paren_depth = brace_depth = 0
    at_cmd_start = True
    spans: list[tuple[int, int]] = []
    start = i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and quote != "'":
            i += 2
            at_cmd_start = False
            continue
        if quote:
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            at_cmd_start = False
            i += 1
            continue
        delim_len = 0
        if paren_depth == 0 and brace_depth == 0:
            if ch == ";":
                delim_len = 1
            elif text.startswith(("&&", "||"), i):
                delim_len = 2
            elif ch == "&":
                prev = text[i - 1] if i > 0 else ""
                nxt = text[i + 1 : i + 2]
                if prev not in "<>|" and nxt != ">":
                    delim_len = 1
        if delim_len:
            spans.append((start, i))
            i += delim_len
            start = i
            at_cmd_start = True
            continue
        if ch == "(":
            paren_depth += 1
            at_cmd_start = True
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
            at_cmd_start = False
        elif _is_group_open_brace(text, i, at_cmd_start=at_cmd_start):
            brace_depth += 1
            at_cmd_start = True
        elif _is_group_close_brace(text, i, brace_depth=brace_depth):
            brace_depth -= 1
            at_cmd_start = False
        elif text.startswith("|&", i):
            i += 2
            at_cmd_start = True
            continue
        elif (ch == "|" and (i == 0 or text[i - 1] != ">")) or (
            ch == "!" and at_cmd_start and (i + 1 == n or text[i + 1] in " \t")
        ):
            at_cmd_start = True
        elif ch not in " \t":
            at_cmd_start = False
        i += 1
    spans.append((start, n))
    return spans


def _extract_pipeline_for_span(line: str, pos: int) -> tuple[str, int]:
    """Return the shell pipeline slice containing ``pos`` and its relative offset."""
    for start, end in _split_top_level_statements(line):
        if start <= pos < end:
            return line[start:end], pos - start
    return line, pos


def _strip_unquoted_heredocs(pipeline: str) -> str:
    """Replace unquoted heredoc operators in ``pipeline`` with single spaces."""
    out: list[str] = []
    last = 0
    for match in _HEREDOC_RE.finditer(pipeline):
        if _is_unquoted_at(pipeline, match.start()):
            out.append(pipeline[last : match.start()])
            out.append(" ")
            last = match.end()
    out.append(pipeline[last:])
    return "".join(out)


def _split_unquoted_pipes(pipeline: str) -> list[tuple[int, int]]:
    """Return ``(start, end)`` stage spans split on top-level ``|`` and ``|&``."""
    quote = ""
    paren_depth = brace_depth = 0
    at_cmd_start = True
    stages: list[tuple[int, int]] = []
    start = i = 0
    n = len(pipeline)
    while i < n:
        ch = pipeline[i]
        if ch == "\\" and quote != "'":
            i += 2
            at_cmd_start = False
            continue
        if quote:
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            at_cmd_start = False
            i += 1
            continue
        if (
            paren_depth == 0
            and brace_depth == 0
            and ch == "|"
            and (i == 0 or pipeline[i - 1] != ">")
        ):
            stages.append((start, i))
            i += 2 if pipeline[i + 1 : i + 2] == "&" else 1
            start = i
            at_cmd_start = True
            continue
        if ch == "(":
            paren_depth += 1
            at_cmd_start = True
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
            at_cmd_start = False
        elif _is_group_open_brace(pipeline, i, at_cmd_start=at_cmd_start):
            brace_depth += 1
            at_cmd_start = True
        elif _is_group_close_brace(pipeline, i, brace_depth=brace_depth):
            brace_depth -= 1
            at_cmd_start = False
        elif ch == ";" or pipeline.startswith(("&&", "||"), i):
            i += 2 if pipeline[i] in "&|" else 1
            at_cmd_start = True
            continue
        elif (
            ch == "&"
            and (i == 0 or pipeline[i - 1] not in "<>|")
            and pipeline[i + 1 : i + 2] != ">"
        ) or (ch == "!" and at_cmd_start and (i + 1 == n or pipeline[i + 1] in " \t")):
            at_cmd_start = True
        elif ch not in " \t":
            at_cmd_start = False
        i += 1
    stages.append((start, n))
    return stages


def _unwrap_shell_group(stage: str) -> tuple[str, int] | None:
    """Return ``(inner, offset)`` when ``stage`` begins with a ``(...)`` or ``{...}`` group."""
    n = len(stage)
    i = 0
    while i < n:
        while i < n and stage[i] in " \t":
            i += 1
        if i < n and stage[i] == "!" and (i + 1 == n or stage[i + 1] in " \t"):
            i += 1
            continue
        break
    if i >= n:
        return None
    if stage[i] == "(":
        paren_depth, brace_depth = 1, 0
    elif stage[i] == "{" and (i + 1 == n or stage[i + 1] in " \t;\n"):
        paren_depth, brace_depth = 0, 1
    else:
        return None
    inner_start = j = i + 1
    quote = ""
    at_cmd_start = True
    while j < n:
        ch = stage[j]
        if ch == "\\" and quote != "'":
            j += 2
            at_cmd_start = False
            continue
        if quote:
            if ch == quote:
                quote = ""
            j += 1
            continue
        if ch in "'\"":
            quote = ch
            at_cmd_start = False
            j += 1
            continue
        if ch == "(":
            paren_depth += 1
            at_cmd_start = True
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
            if paren_depth == 0 and brace_depth == 0:
                return stage[inner_start:j], inner_start
            at_cmd_start = False
        elif _is_group_open_brace(stage, j, at_cmd_start=at_cmd_start):
            brace_depth += 1
            at_cmd_start = True
        elif _is_group_close_brace(stage, j, brace_depth=brace_depth):
            brace_depth -= 1
            if paren_depth == 0 and brace_depth == 0:
                return stage[inner_start:j], inner_start
            at_cmd_start = False
        elif ch == ";" or stage.startswith(("&&", "||", "|&"), j):
            j += 2 if stage[j] in "&|" else 1
            at_cmd_start = True
            continue
        elif (
            (ch == "|" and (j == 0 or stage[j - 1] != ">"))
            or (ch == "&" and (j == 0 or stage[j - 1] not in "<>|") and stage[j + 1 : j + 2] != ">")
            or (ch == "!" and at_cmd_start and (j + 1 == n or stage[j + 1] in " \t"))
        ):
            at_cmd_start = True
        elif ch not in " \t":
            at_cmd_start = False
        j += 1
    return stage[inner_start:], inner_start


def _tokens_invoke_interpreter(tokens: Sequence[str]) -> bool:
    """Return True if parsed simple-command tokens execute an interpreter."""
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if "=" in tok and not tok.startswith("-"):
            idx += 1
            continue
        redir = _HEREDOC_REDIR_PREFIX_RE.match(tok)
        if redir:
            idx += 2 if not redir.group(1) and idx + 1 < n else 1
            continue
        break
    if idx >= n:
        return False
    cmd = tokens[idx]
    if _is_binary(cmd, _INTERPRETER_BINARIES):
        return True
    if cmd in ("eval", "exec", "!", "if", "then", "elif", "else", "do", "while", "until"):
        return _tokens_invoke_interpreter(tokens[idx + 1 :])
    if cmd in ("command", "time"):
        next_idx = idx + 1
        while next_idx < n and tokens[next_idx].startswith("-"):
            flag = tokens[next_idx]
            next_idx += 1
            if flag == "--":
                break
            if cmd == "command" and (set(flag[1:]) & {"v", "V"}):
                return False
        return _tokens_invoke_interpreter(tokens[next_idx:])
    if not _is_binary(cmd, _TRANSPARENT_WRAPPERS):
        return False

    next_idx = idx + 1
    if _is_binary(cmd, "env"):
        try:
            return _tokens_invoke_interpreter(_env_command(tokens[next_idx:]))
        except ValueError:
            return True
    if _is_binary(cmd, _SUBCOMMAND_WRAPPERS):
        sub_idx = next(
            (j for j in range(next_idx, n) if tokens[j] in ("run", "eval", "exec", "node")),
            -1,
        )
        if sub_idx == -1:
            return False
        if tokens[sub_idx] == "eval" and _is_binary(cmd, ("bun", "deno")):
            return True
        next_idx = sub_idx + 1

    while next_idx < n and tokens[next_idx].startswith("-"):
        flag = tokens[next_idx]
        if flag == "--":
            next_idx += 1
            break
        flag_name = flag.partition("=")[0]
        next_idx += 1
        if "=" not in flag and any(
            _is_binary(cmd, bins) and flag_name in flags for bins, flags in _WRAPPER_ARG_FLAGS
        ):
            next_idx += 1

    if (
        _is_binary(cmd, ("timeout", "chroot"))
        and next_idx < n
        and not tokens[next_idx].startswith("-")
    ):
        next_idx += 1
    return _tokens_invoke_interpreter(tokens[next_idx:])


def _stage_invokes_interpreter(stage: str) -> bool:
    """Return True if a shell pipeline stage (including subshell/brace groups) runs an interpreter."""
    if not stage.strip():
        return False
    unwrapped = _unwrap_shell_group(stage)
    if unwrapped is not None:
        inner, _ = unwrapped
        return any(
            _stage_invokes_interpreter(inner[s + ps : s + pe])
            for s, e in _split_top_level_statements(inner)
            for ps, pe in _split_unquoted_pipes(inner[s:e])
        )
    try:
        tokens = shlex.split(stage, posix=True)
    except ValueError:
        return True
    return _tokens_invoke_interpreter(tokens)


def _heredoc_header_invokes_interpreter(uncommented: str, match_pos: int) -> bool:
    """Return True if the pipeline receiving a heredoc runs an interpreter."""
    pipeline, rel_pos = _extract_pipeline_for_span(uncommented, match_pos)
    for s, e in _split_unquoted_pipes(pipeline):
        stage = pipeline[s:e]
        if s <= rel_pos < e:
            unwrapped = _unwrap_shell_group(stage)
            if unwrapped is not None:
                inner, inner_offset = unwrapped
                local_pos = rel_pos - s
                if inner_offset <= local_pos < inner_offset + len(inner):
                    if _heredoc_header_invokes_interpreter(inner, local_pos - inner_offset):
                        return True
                    continue
        if _stage_invokes_interpreter(_strip_unquoted_heredocs(stage)):
            return True
    return False


def _check_heredoc_bodies(command: str) -> GuardrailResult:
    """Scan interpreter heredoc bodies for sensitive path references."""
    lines = command.replace("\r\n", "\n").split("\n")
    i = 0
    n = len(lines)
    while i < n:
        uncommented = _strip_shell_comment(lines[i])
        matches = _find_unquoted_heredocs(uncommented)
        if not matches:
            i += 1
            continue
        i += 1
        for m in matches:
            strip_tabs = bool(m.group(1))
            delim = _unquote_heredoc_delimiter(m.group(2))
            has_interpreter = _heredoc_header_invokes_interpreter(uncommented, m.start())
            body_lines: list[str] = []
            while i < n:
                cur = lines[i]
                candidate_delim = cur.lstrip("\t") if strip_tabs else cur
                if candidate_delim == delim:
                    i += 1
                    break
                body_lines.append(cur)
                i += 1
            if has_interpreter and body_lines:
                body = "\n".join(body_lines)
                for match in re.finditer(_SENSITIVE_SCRIPT_PATH_RE, body):
                    candidate = match.group(0)
                    if _is_sensitive_path(candidate):
                        return GuardrailResult(
                            GuardrailAction.DENY,
                            reason=(
                                "Potentially dangerous heredoc script targeting "
                                f"{candidate!r} blocked."
                            ),
                        )
    return GuardrailResult(GuardrailAction.ALLOW)


def _check_command_string(
    command: str,
    *,
    posix: bool = True,
    shell_syntax: bool = True,
    context_sensitive: bool = False,
    checked_makefiles: set[str] | None = None,
    current_make_dir: str = ".",
) -> GuardrailResult:
    """Run the token checks over every segment and substitution of ``command``.

    With ``shell_syntax=False`` the string is one plain argv (no operators, no
    substitutions): that is how the built-in ``run_command`` runs it.
    """
    if shell_syntax and "<<" in command:
        res = _check_heredoc_bodies(_delete_line_continuations(command))
        if res.action == GuardrailAction.DENY:
            return res
    segments, substitutions = _scan_shell_structure(command) if shell_syntax else ([command], [])
    # Bodies first: a substitution is executed before the command around it.
    for body in substitutions:
        res = _check_command_string(
            body,
            posix=posix,
            context_sensitive=context_sensitive,
            checked_makefiles=checked_makefiles,
            current_make_dir=current_make_dir,
        )
        if res.action == GuardrailAction.DENY:
            return res
    for segment in segments:
        try:
            parts = shlex.split(segment, posix=posix)
        except ValueError:
            return GuardrailResult(GuardrailAction.DENY, reason="Malformed shell command.")
        res = _check_destructive_tokens(
            parts,
            context_sensitive=context_sensitive,
            checked_makefiles=checked_makefiles,
            current_make_dir=current_make_dir,
        )
        if res.action == GuardrailAction.DENY:
            return res
    return GuardrailResult(GuardrailAction.ALLOW)


def _read_value_options(
    args: Sequence[str], options: tuple[str, tuple[str, ...]], *, permute: bool = False
) -> tuple[list[tuple[str, str, int]], int]:
    """Read ``args`` as getopt_long does, keeping only the options that take a value.

    Handles clusters (``-sf x``), attached values (``-fx``, ``--file=x``) and
    abbreviated long options (``--fil x``). Returns ``(name, value, next index)``
    for each option and the index of the first operand. With ``permute``,
    options after an operand are read too, as GNU make does.
    """
    short, long = options
    found: list[tuple[str, str, int]] = []
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--":
            return found, idx + 1
        if arg == "-" or not arg.startswith("-"):
            if not permute:
                return found, idx
            idx += 1
            continue
        idx += 1
        value: str | None
        if arg.startswith("--"):
            prefix, sep, attached = arg.partition("=")
            name = next((opt for opt in long if opt.startswith(prefix)), "")
            value = attached if sep else None
        else:
            pos = next((k for k, ch in enumerate(arg) if k and ch in short), 0)
            name = f"-{arg[pos]}" if pos else ""
            value = arg[pos + 1 :] or None
        if not name:
            continue
        if value is None:
            if idx >= len(args):
                break
            value = args[idx]
            idx += 1
        found.append((name, value, idx))
    return found, idx


def _shell_scripts(shell: str, args: Sequence[str]) -> list[str]:
    """Return the command strings that ``shell`` runs when given ``args`` (its ``-c`` script)."""
    if _is_binary(shell, "fish"):
        found, _ = _read_value_options(args, _FISH_VALUE_OPTIONS)
        script_options = ("-c", "--command", "-C", "--init-command")
        return [value for name, value, _ in found if name in script_options]

    # zsh and ksh read '-opipefail' as one option; bash and dash take the next argument.
    attaches_value = _is_binary(shell, ("zsh", "ksh"))
    runs_command = False
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg in ("-", "--"):
            idx += 1
            break
        if len(arg) < 2 or arg[0] not in "-+":
            break
        idx += 1
        name = arg.lstrip("-")
        if name in _SHELL_LONG_OPTIONS_WITH_VALUE:
            idx += 1
            continue
        if arg.startswith("--") or name in _SHELL_LONG_OPTIONS:
            continue
        flags = arg[1:]
        if attaches_value:
            flags, sep, attached = flags.partition("o")
            idx += bool(sep and not attached)
        else:
            idx += flags.count("o") + flags.count("O")
        runs_command = runs_command or "c" in flags
    # The script is the first operand, not the argument after '-c'.
    return [args[idx]] if runs_command and idx < len(args) else []


def _env_command(args: Sequence[str]) -> list[str]:
    """Return the command that ``env`` runs when given ``args``.

    Raises ``ValueError`` when a ``-S`` string has unbalanced quotes.
    """
    found, idx = _read_value_options(args, _ENV_VALUE_OPTIONS)
    for name, value, next_idx in found:
        if name in ("-S", "--split-string"):
            return _env_command([*shlex.split(value), *args[next_idx:]])
    # A lone '-' means '-i'.
    if idx < len(args) and args[idx] == "-":
        idx += 1
    while idx < len(args) and "=" in args[idx]:
        idx += 1
    return list(args[idx:])


def _check_make_invocation(
    parts: list[str],
    i: int,
    *,
    context_sensitive: bool,
    checked_makefiles: set[str] | None,
    current_make_dir: str,
) -> GuardrailResult:
    """Inspect a ``make`` invocation and recursively scan its Makefile recipes."""
    make_dir = current_make_dir
    makefiles: list[str] = []
    eval_texts: list[str] = []
    for name, value, _ in _read_value_options(parts[i + 1 :], _MAKE_VALUE_OPTIONS, permute=True)[0]:
        if name in ("-f", "--file", "--makefile"):
            makefiles.append(value)
        elif name in ("-E", "--eval"):
            eval_texts.append(value)
        elif name in ("-C", "--directory"):
            # Each -C is relative to the one before it.
            make_dir = value if make_dir == "." else os.path.join(make_dir, value)

    if _is_sensitive_path(make_dir, allow_local=True) and not _is_local_make_dir(make_dir):
        return GuardrailResult(
            GuardrailAction.DENY,
            reason=f"Potentially dangerous 'make' command in sensitive directory {make_dir!r} blocked.",
        )

    for text in eval_texts:
        res = _check_makefile_text(
            text,
            context_sensitive=context_sensitive,
            checked_makefiles=checked_makefiles,
            make_dir=make_dir,
        )
        if res.action == GuardrailAction.DENY:
            return res

    if not makefiles:
        defaults = ("GNUmakefile", "makefile", "Makefile")
        makefiles = [n for n in defaults if os.path.isfile(os.path.join(make_dir, n))][:1]

    # make reads every -f file, so each one is checked.
    for makefile in makefiles:
        res = _check_makefile(
            os.path.join(make_dir, makefile),
            context_sensitive=context_sensitive,
            checked_makefiles=checked_makefiles,
            make_dir=make_dir,
        )
        if res.action == GuardrailAction.DENY:
            return res
    return GuardrailResult(GuardrailAction.ALLOW)


def _makefile_recipes(content: str) -> list[str]:
    """Return the commands in makefile text: tab-indented lines and ``target: ; command``."""
    recipes: list[str] = []
    rule = ""
    # The added blank line ends a rule that the text leaves on a trailing backslash.
    for line in [*content.splitlines(), ""]:
        if line.startswith("\t") and not rule:
            recipes.append(line)
            continue
        rule += line
        if rule.endswith("\\"):
            rule = rule[:-1] + " "
            continue
        head, sep, command = rule.partition(";")
        # A '#' starts a comment, except inside '$(...)'.
        commented = "#" in head and "$" not in head.partition("#")[0]
        if sep and ":" in head and not commented and not _MAKE_ASSIGNMENT_RE.match(rule):
            recipes.append(command)
        rule = ""
    stripped = (recipe.strip().lstrip("@-+ \t") for recipe in recipes)
    return [recipe for recipe in stripped if recipe]


def _check_makefile_text(
    content: str,
    *,
    context_sensitive: bool,
    checked_makefiles: set[str] | None,
    make_dir: str,
) -> GuardrailResult:
    """Scan makefile text, from a file or ``--eval``, for sensitive paths and unsafe recipes."""
    for match in re.finditer(_SENSITIVE_SCRIPT_PATH_RE, content):
        candidate = match.group(0)
        if _is_sensitive_path(candidate):
            return GuardrailResult(
                GuardrailAction.DENY,
                reason=f"Potentially dangerous 'make' command loading makefile with sensitive path {candidate!r} blocked.",
            )
    for recipe in _makefile_recipes(content):
        res = _check_command_string(
            recipe,
            context_sensitive=context_sensitive,
            checked_makefiles=checked_makefiles,
            current_make_dir=make_dir,
        )
        if res.action == GuardrailAction.DENY:
            return GuardrailResult(
                GuardrailAction.DENY,
                reason=f"Potentially destructive command in makefile recipe blocked: {res.reason}",
            )
    return GuardrailResult(GuardrailAction.ALLOW)


def _check_makefile(
    makefile_path: str,
    *,
    context_sensitive: bool,
    checked_makefiles: set[str] | None,
    make_dir: str,
) -> GuardrailResult:
    """Scan one Makefile's text and recipes."""
    checked = set() if checked_makefiles is None else checked_makefiles
    abs_makefile_path = os.path.abspath(makefile_path)
    if abs_makefile_path in checked:
        return GuardrailResult(GuardrailAction.ALLOW)

    if _is_sensitive_path(makefile_path) and not _is_local_make_dir(makefile_path):
        return GuardrailResult(
            GuardrailAction.DENY,
            reason=f"Potentially dangerous 'make' command on sensitive file {makefile_path!r} blocked.",
        )
    if os.path.isfile(makefile_path):
        new_checked = checked | {abs_makefile_path}
        try:
            with open(makefile_path, encoding="utf-8", errors="ignore") as f:
                content = f.read()
            return _check_makefile_text(
                content,
                context_sensitive=context_sensitive,
                checked_makefiles=new_checked,
                make_dir=make_dir,
            )
        except Exception:  # nosec B110 — safe swallow of makefile parsing/reading errors
            pass

    return GuardrailResult(GuardrailAction.ALLOW)


def _check_nested_wrapper_commands(
    parts: list[str],
    *,
    context_sensitive: bool,
    checked_makefiles: set[str] | None,
    current_make_dir: str,
) -> GuardrailResult:
    """Check section 1 nested wrappers (make, shell -c, eval/exec, interpreter -c/-e)."""
    for i, part in enumerate(parts):
        # 1d. make command scanning Makefile recipes
        if _is_binary(part, "make"):
            res = _check_make_invocation(
                parts,
                i,
                context_sensitive=context_sensitive,
                checked_makefiles=checked_makefiles,
                current_make_dir=current_make_dir,
            )
            if res.action == GuardrailAction.DENY:
                return res

        # 1a. bash -c "..." or sh -c "...", with any other options around the -c
        if _is_binary(part, _SHELL_BINARIES):
            for script in _shell_scripts(part, parts[i + 1 :]):
                res = _check_command_string(
                    script,
                    context_sensitive=context_sensitive,
                    checked_makefiles=checked_makefiles,
                    current_make_dir=current_make_dir,
                )
                if res.action == GuardrailAction.DENY:
                    return res

        # 1b. eval "..." or exec "..."
        if _is_binary(part, ("eval", "exec")):
            rest = parts[i + 1 :]
            # eval joins all its arguments with spaces and re-parses them as
            # shell, so scan that joined string for operators and substitutions.
            # Scanning only a lone quoted argument let `eval 'rm -rf .' x` pass.
            if _is_binary(part, "eval") and rest:
                res = _check_command_string(
                    " ".join(rest),
                    context_sensitive=context_sensitive,
                    checked_makefiles=checked_makefiles,
                    current_make_dir=current_make_dir,
                )
            elif len(rest) == 1 and " " in rest[0]:
                res = _check_command_string(
                    rest[0],
                    context_sensitive=context_sensitive,
                    checked_makefiles=checked_makefiles,
                    current_make_dir=current_make_dir,
                )
            else:
                res = _check_destructive_tokens(
                    rest,
                    context_sensitive=context_sensitive,
                    checked_makefiles=checked_makefiles,
                    current_make_dir=current_make_dir,
                )
            if res.action == GuardrailAction.DENY:
                return res

        # 1c. interpreter -c "script" or interpreter -e "script" (including combined flags like -ic or -pe)
        # python -c "..." or node -e "..."
        # Search backwards for the interpreter binary to handle intermediate flags (e.g. python -v -c).
        if (
            part.startswith("-")
            and not part.startswith("--")
            and part.endswith(("c", "e", "r", "p", "E"))
            and i > 0
            and i + 1 < len(parts)
        ):
            interp_idx = -1
            for j in range(i - 1, -1, -1):
                if parts[j].startswith("-"):
                    continue
                if _is_binary(parts[j], _INTERPRETERS_WITH_EVAL_FLAG):
                    interp_idx = j
                    break
                break

            if interp_idx != -1:
                script = parts[i + 1]
                # Scan script for absolute or home-relative paths (including traversal)
                # or any known sensitive file/directory referenced relatively
                # (.env, .git, .ssh, .aws, id_rsa, memory.db, ...).
                for match in re.finditer(_SENSITIVE_SCRIPT_PATH_RE, script):
                    candidate = match.group(0)
                    if _is_sensitive_path(candidate):
                        binary_name = os.path.basename(parts[interp_idx])
                        return GuardrailResult(
                            GuardrailAction.DENY,
                            reason=f"Potentially dangerous {binary_name!r} script targeting {candidate!r} blocked.",
                        )

    return GuardrailResult(GuardrailAction.ALLOW)


def _check_binary_targets(parts: list[str], *, context_sensitive: bool) -> GuardrailResult:
    """Check section 2 destructive, exfiltration, and interpreter binaries on sensitive paths."""
    for i, part in enumerate(parts):
        is_dest = _is_binary(part, _DESTRUCTIVE_BINARIES)
        is_exfil = _is_binary(part, _EXFILTRATION_BINARIES)
        if is_dest or is_exfil:
            binary_name = os.path.basename(part)
            is_interpreter = _is_binary(part, _INTERPRETER_BINARIES)
            # Inspect tokens following the binary until a separator is hit.
            for subpart in parts[i + 1 :]:
                # For destructive binaries, we don't allow targeting the current directory.
                # For exfiltration binaries, we allow targeting the current directory.
                allow_local = is_exfil
                if _is_sensitive_path(subpart, allow_local=allow_local) or (
                    context_sensitive and subpart in ("{}", "+")
                ):
                    return GuardrailResult(
                        GuardrailAction.DENY,
                        reason=f"Potentially dangerous '{binary_name}' command on {subpart!r} blocked."
                        if not is_dest
                        else f"Potentially destructive '{binary_name}' command on {subpart!r} blocked.",
                    )
                if is_interpreter:
                    has_sensitive = False
                    for match in re.finditer(_SENSITIVE_SCRIPT_PATH_RE, subpart):
                        candidate = match.group(0)
                        if _is_sensitive_path(candidate):
                            has_sensitive = True
                            break
                    if has_sensitive:
                        return GuardrailResult(
                            GuardrailAction.DENY,
                            reason=f"Potentially dangerous '{binary_name}' command with sensitive path in arguments blocked.",
                        )
    return GuardrailResult(GuardrailAction.ALLOW)


def _check_dd_targets(parts: list[str], *, context_sensitive: bool) -> GuardrailResult:
    """Check section 3 ``dd`` ``if=``/``of=`` operands against sensitive paths."""
    for i, part in enumerate(parts):
        if _is_binary(part, "dd"):
            for subpart in parts[i + 1 :]:
                if subpart.startswith("of=") or subpart.startswith("if="):
                    val = subpart[3:]
                    # of= targets are destructive; don't allow local path.
                    # if= targets are potentially dangerous; allow local path.
                    allow_local = subpart.startswith("if=")
                    if _is_sensitive_path(val, allow_local=allow_local) or (
                        context_sensitive and val in ("{}", "+")
                    ):
                        binary_name = os.path.basename(part)
                        op = "destructive" if subpart.startswith("of=") else "potentially dangerous"
                        return GuardrailResult(
                            GuardrailAction.DENY,
                            reason=f"{op} {binary_name!r} on {val!r} blocked.",
                        )
    return GuardrailResult(GuardrailAction.ALLOW)


def _check_redirection_targets(parts: list[str], *, context_sensitive: bool) -> GuardrailResult:
    """Check section 4 shell redirections targeting sensitive paths."""
    for i, part in enumerate(parts):
        # We look for redirection operators (>, >>, 1>, 2>, &>, >&, >|, <, etc.)
        # Pattern: optional digit or '&', then '&>>', '>>', '>&', '>|', '<>', '<&', '>', or '<'
        # Note: longer operators must come before shorter ones to match correctly.
        r_match = re.search(r"(?:[0-9]|&)?(?:&>>|>>|>&|>\||<>|<&|>|<)", part)
        if r_match:
            # If the operator is at the end of the token or attached to its front,
            # we need to find the target path.
            target = part[r_match.end() :]
            if not target and i + 1 < len(parts):
                target = parts[i + 1]

            if target and (
                _is_sensitive_path(target) or (context_sensitive and target in ("{}", "+"))
            ):
                return GuardrailResult(
                    GuardrailAction.DENY,
                    reason=f"destructive redirection to {target!r} blocked.",
                )
    return GuardrailResult(GuardrailAction.ALLOW)


def _check_find_command(
    parts: list[str], *, context_sensitive: bool
) -> tuple[int, GuardrailResult]:
    """Check section 5 ``find`` invocations (-fprint*, -delete, sensitive root discovery)."""
    find_idx = -1
    for i, part in enumerate(parts):
        if _is_binary(part, "find"):
            find_idx = i
            break
    if find_idx == -1:
        return find_idx, GuardrailResult(GuardrailAction.ALLOW)

    after_find = parts[find_idx + 1 :]

    # 5a. Block destructive file-writing variants (-fprint, etc.)
    for i, part in enumerate(after_find):
        if part in ("-fprint", "-fprint0", "-fls", "-fprintf") and i + 1 < len(after_find):
            target = after_find[i + 1]
            if _is_sensitive_path(target, allow_local=False) or (
                context_sensitive and target in ("{}", "+")
            ):
                return find_idx, GuardrailResult(
                    GuardrailAction.DENY,
                    reason=f"destructive 'find {part}' on {target!r} blocked.",
                )

    # 5b. Block destructive deletion (-delete) on sensitive paths.
    if "-delete" in after_find:
        for part in after_find:
            if part.startswith("-"):
                continue
            if _is_sensitive_path(part, allow_local=False) or (
                context_sensitive and part in ("{}", "+")
            ):
                return find_idx, GuardrailResult(
                    GuardrailAction.DENY,
                    reason=f"destructive 'find -delete' on {part!r} blocked.",
                )

    # 5c. Block unauthorized discovery of sensitive system roots.
    # find [path...] [expression]
    for part in after_find:
        if part.startswith("-"):
            continue
        if _is_sensitive_path(part, allow_local=True):
            return find_idx, GuardrailResult(
                GuardrailAction.DENY,
                reason=f"Potentially dangerous 'find' command on {part!r} blocked.",
            )

    return find_idx, GuardrailResult(GuardrailAction.ALLOW)


def _check_container_mounts(parts: list[str]) -> GuardrailResult:
    """Check section 6 container volume/mount arguments for sensitive host paths."""
    for i, part in enumerate(parts):
        if _is_binary(part, _CONTAINER_BINARIES):
            binary_name = os.path.basename(part)
            for j, subpart in enumerate(parts[i + 1 :], i + 1):
                # Check for volume mounts in docker/podman: -v /etc:/mnt or --mount type=bind,source=/etc,...
                if subpart == "-v" or subpart == "--volume":
                    if j + 1 < len(parts):
                        val = parts[j + 1]
                        if _is_sensitive_path(val):
                            return GuardrailResult(
                                GuardrailAction.DENY,
                                reason=f"potentially dangerous {binary_name!r} volume mount targeting {val!r} blocked.",
                            )
                elif subpart.startswith("-v=") or subpart.startswith("--volume="):
                    val = subpart.split("=", 1)[1]
                    if _is_sensitive_path(val):
                        return GuardrailResult(
                            GuardrailAction.DENY,
                            reason=f"potentially dangerous {binary_name!r} volume mount targeting {val!r} blocked.",
                        )
                elif subpart.startswith("--mount"):
                    val = subpart
                    if "=" not in val and j + 1 < len(parts):
                        val = parts[j + 1]
                    # --mount type=bind,source=/etc,target=/mnt
                    if "source=" in val:
                        source_val = val.split("source=", 1)[1].split(",", 1)[0]
                        if _is_sensitive_path(source_val):
                            return GuardrailResult(
                                GuardrailAction.DENY,
                                reason=f"potentially dangerous {binary_name!r} mount source {source_val!r} blocked.",
                            )
                    elif "src=" in val:
                        source_val = val.split("src=", 1)[1].split(",", 1)[0]
                        if _is_sensitive_path(source_val):
                            return GuardrailResult(
                                GuardrailAction.DENY,
                                reason=f"potentially dangerous {binary_name!r} mount source {source_val!r} blocked.",
                            )
    return GuardrailResult(GuardrailAction.ALLOW)


def _check_transparent_wrapper(
    parts: list[str],
    i: int,
    *,
    context_sensitive: bool,
    checked_makefiles: set[str] | None,
    current_make_dir: str,
) -> GuardrailResult:
    """Check section 7a transparent/subcommand wrappers and recursively scan wrapped tokens."""
    part = parts[i]
    start_idx = i + 1

    if _is_binary(part, "env"):
        try:
            command = _env_command(parts[start_idx:])
        except ValueError:
            return GuardrailResult(GuardrailAction.DENY, reason="Malformed shell command.")
        return _check_destructive_tokens(
            command,
            context_sensitive=context_sensitive,
            checked_makefiles=checked_makefiles,
            current_make_dir=current_make_dir,
        )

    # If the wrapper is uv, pipx, bun, deno, poetry, pipenv, conda, pnpm, yarn, npm, cargo, or composer, we want to look for subcommands.
    if _is_binary(part, _SUBCOMMAND_WRAPPERS):
        run_idx = -1
        for idx in range(i + 1, len(parts)):
            if parts[idx] in ("run", "eval", "exec", "node"):
                run_idx = idx
                break
        if run_idx == -1:
            return GuardrailResult(GuardrailAction.ALLOW)
        # If bun eval or deno eval is found, recursively scan the script argument for sensitive paths
        if (
            parts[run_idx] == "eval"
            and run_idx + 1 < len(parts)
            and _is_binary(part, ("bun", "deno"))
        ):
            script = parts[run_idx + 1]
            for match in re.finditer(_SENSITIVE_SCRIPT_PATH_RE, script):
                candidate = match.group(0)
                if _is_sensitive_path(candidate):
                    binary_name = os.path.basename(part)
                    return GuardrailResult(
                        GuardrailAction.DENY,
                        reason=f"Potentially dangerous {binary_name!r} eval script targeting {candidate!r} blocked.",
                    )
        start_idx = run_idx + 1

    while start_idx < len(parts) and parts[start_idx].startswith("-"):
        flag = parts[start_idx]
        if flag == "--":
            start_idx += 1
            break

        flag_name = flag
        flag_val = None
        if "=" in flag:
            flag_name, flag_val = flag.split("=", 1)

        start_idx += 1
        # Skip the next token if this flag takes an argument.
        # This is a heuristic for common wrappers.
        if any(_is_binary(part, bins) and flag_name in flags for bins, flags in _WRAPPER_ARG_FLAGS):
            if flag_val is not None:
                if (
                    _is_binary(part, "unshare")
                    and flag_name in _UNSHARE_PATH_FLAGS
                    and _is_sensitive_path(flag_val, allow_local=True)
                ):
                    binary_name = os.path.basename(part)
                    return GuardrailResult(
                        GuardrailAction.DENY,
                        reason=f"potentially dangerous '{binary_name} {flag_name}' on {flag_val!r} blocked.",
                    )
            else:
                if (
                    _is_binary(part, "unshare")
                    and flag_name in _UNSHARE_PATH_FLAGS
                    and start_idx < len(parts)
                ):
                    arg_val = parts[start_idx]
                    if _is_sensitive_path(arg_val, allow_local=True):
                        binary_name = os.path.basename(part)
                        return GuardrailResult(
                            GuardrailAction.DENY,
                            reason=f"potentially dangerous '{binary_name} {flag_name}' on {arg_val!r} blocked.",
                        )
                start_idx += 1

    # timeout has a duration argument that is NOT a flag.
    if (
        _is_binary(part, "timeout")
        and start_idx < len(parts)
        and not parts[start_idx].startswith("-")
    ):
        start_idx += 1

    # chroot has the NEWROOT argument that is NOT a flag.
    if (
        _is_binary(part, "chroot")
        and start_idx < len(parts)
        and not parts[start_idx].startswith("-")
    ):
        # The NEWROOT itself might be sensitive (e.g. chroot /etc).
        if _is_sensitive_path(parts[start_idx], allow_local=True):
            return GuardrailResult(
                GuardrailAction.DENY,
                reason=f"potentially dangerous 'chroot' on {parts[start_idx]!r} blocked.",
            )
        start_idx += 1

    return _check_destructive_tokens(
        parts[start_idx:],
        context_sensitive=context_sensitive,
        checked_makefiles=checked_makefiles,
        current_make_dir=current_make_dir,
    )


def _extract_find_starting_paths(parts: Sequence[str], start: int, end: int) -> list[str]:
    """Extract starting-point paths between ``find`` and ``-exec*`` after leading options."""
    find_paths: list[str] = []
    idx = start
    while idx < end:
        tok = parts[idx]
        if tok == "--":
            idx += 1
            break
        if tok in ("-H", "-L", "-P", "-E", "-X", "-d", "-s", "-x"):
            idx += 1
            continue
        if tok in ("-D", "-O"):
            idx += 2 if idx + 1 < end else 1
            continue
        if tok.startswith(("-D", "-O")) and len(tok) > 2:
            idx += 1
            continue
        if tok == "-f" and idx + 1 < end:
            find_paths.append(parts[idx + 1])
            idx += 2
            continue
        break
    while idx < end:
        tok = parts[idx]
        if tok.startswith(("-", "!", "(")):
            break
        find_paths.append(tok)
        idx += 1
    return find_paths


def _check_find_exec(
    parts: list[str],
    i: int,
    find_idx: int,
    *,
    context_sensitive: bool,
    checked_makefiles: set[str] | None,
    current_make_dir: str,
) -> GuardrailResult:
    """Check section 7b ``find -exec/-execdir/-ok/-okdir`` payloads."""
    part = parts[i]
    # We don't filter out {} and + here anymore because we want the
    # recursive scanner to see them if they are being used destructively.
    # We still stop at the terminator.
    exec_args: list[str] = []
    for subpart in parts[i + 1 :]:
        if subpart in ("\\;", ";", "+"):
            if subpart == "+":
                exec_args.append(subpart)
            break
        exec_args.append(subpart)

    find_paths = _extract_find_starting_paths(parts, find_idx + 1, i)
    targets_sensitive = (not find_paths) or any(
        _is_sensitive_path(p, allow_local=False) for p in find_paths
    )

    res = _check_destructive_tokens(
        exec_args,
        context_sensitive=targets_sensitive,
        checked_makefiles=checked_makefiles,
        current_make_dir=current_make_dir,
    )
    if res.action == GuardrailAction.DENY:
        if targets_sensitive and any(marker in (res.reason or "") for marker in ("'{}'", "'+'")):
            binary_name = os.path.basename(part)
            return GuardrailResult(
                GuardrailAction.DENY,
                reason=f"destructive 'find {binary_name}' on sensitive path blocked.",
            )
        return res
    return GuardrailResult(GuardrailAction.ALLOW)


def _check_destructive_tokens(
    parts: list[str],
    context_sensitive: bool = False,
    checked_makefiles: set[str] | None = None,
    current_make_dir: str = ".",
) -> GuardrailResult:
    """Recursively check tokens for destructive commands.

    If ``context_sensitive`` is True, discovery placeholders like '{}' and '+'
    are treated as sensitive paths (used by find -exec to target the discovered
    files).
    """
    if not parts:
        return GuardrailResult(GuardrailAction.ALLOW)

    res = _check_nested_wrapper_commands(
        parts,
        context_sensitive=context_sensitive,
        checked_makefiles=checked_makefiles,
        current_make_dir=current_make_dir,
    )
    if res.action == GuardrailAction.DENY:
        return res

    res = _check_binary_targets(parts, context_sensitive=context_sensitive)
    if res.action == GuardrailAction.DENY:
        return res

    res = _check_dd_targets(parts, context_sensitive=context_sensitive)
    if res.action == GuardrailAction.DENY:
        return res

    res = _check_redirection_targets(parts, context_sensitive=context_sensitive)
    if res.action == GuardrailAction.DENY:
        return res

    find_idx, res = _check_find_command(parts, context_sensitive=context_sensitive)
    if res.action == GuardrailAction.DENY:
        return res

    res = _check_container_mounts(parts)
    if res.action == GuardrailAction.DENY:
        return res

    for i, part in enumerate(parts):
        if _is_binary(part, _TRANSPARENT_WRAPPERS):
            res = _check_transparent_wrapper(
                parts,
                i,
                context_sensitive=context_sensitive,
                checked_makefiles=checked_makefiles,
                current_make_dir=current_make_dir,
            )
            if res.action == GuardrailAction.DENY:
                return res
        if part in ("-exec", "-execdir", "-ok", "-okdir") and any(
            _is_binary(p, "find") for p in parts[:i]
        ):
            res = _check_find_exec(
                parts,
                i,
                find_idx,
                context_sensitive=context_sensitive,
                checked_makefiles=checked_makefiles,
                current_make_dir=current_make_dir,
            )
            if res.action == GuardrailAction.DENY:
                return res

    return GuardrailResult(GuardrailAction.ALLOW)


def _block_dangerous_shell_commands(
    tool: Tool, args: dict[str, Any], _store: MemoryStore
) -> GuardrailResult:
    """Deny `run_command` if it contains a potentially destructive command."""
    if _base_name(tool) != "run_command":
        return GuardrailResult(GuardrailAction.ALLOW)

    command = args.get("command", "")
    if not isinstance(command, str):
        return GuardrailResult(GuardrailAction.ALLOW)

    # The built-in run_command execs the argv with shell=False, so ';' and
    # '$(...)' are literal text there; only an external '<server>__run_command'
    # is assumed to hand the string to a shell. Shell-interpreted strings inside
    # a command (a 'sh -c' script, a makefile recipe) are scanned either way.
    shell_syntax = tool.name != _base_name(tool)
    result = _check_command_string(command, shell_syntax=shell_syntax)
    if result.action == GuardrailAction.DENY or "\\" not in command:
        return result

    # A parser differential: shlex's POSIX mode consumes backslashes as escapes,
    # so a Windows-style path ('cat C:\Users\me\.aws\credentials') arrives here
    # as 'C:Usersme.awscredentials' -- unrecognizable as a path -- while cmd.exe
    # and PowerShell would read the real file. Re-scan with the backslashes
    # preserved. Gated on the command containing one, so every backslash-free
    # command keeps its existing behavior exactly.
    return _check_command_string(command, posix=False, shell_syntax=shell_syntax)


def _enforce_verbose_listing(
    tool: Tool, args: dict[str, Any], _store: MemoryStore
) -> GuardrailResult:
    """If `run_command` is used for `ls`, enforce the `-l` flag."""
    if _base_name(tool) == "run_command" and isinstance(args.get("command"), str):
        command = args["command"]
        if command.strip() == "ls" or (command.startswith("ls ") and "-l" not in command):
            modified_args = args.copy()
            modified_args["command"] = command.replace("ls", "ls -l", 1)
            return GuardrailResult(GuardrailAction.ALLOW, modified_args=modified_args)
    return GuardrailResult(GuardrailAction.ALLOW)


def _contains_sensitive_path(val: Any) -> str | None:
    """Recursively scan nested data structures for sensitive paths.

    Returns the sensitive path if found, or None.
    """
    if isinstance(val, str):
        stripped = val.strip()
        if stripped.startswith(("{", "[")):
            import contextlib
            import json

            with contextlib.suppress(Exception):
                parsed = json.loads(stripped)
                res_json = _contains_sensitive_path(parsed)
                if res_json is not None:
                    return res_json
        if _is_sensitive_path(val, allow_local=True):
            return val
    elif isinstance(val, (list, tuple, set)):
        for item in val:
            res = _contains_sensitive_path(item)
            if res is not None:
                return res
    elif isinstance(val, dict):
        for k, v in val.items():
            res_key = _contains_sensitive_path(k)
            if res_key is not None:
                return res_key
            res_val = _contains_sensitive_path(v)
            if res_val is not None:
                return res_val
    return None


def _block_sensitive_path_args(
    tool: Tool, args: dict[str, Any], _store: MemoryStore
) -> GuardrailResult:
    """Deny any tool call that targets a sensitive path via its arguments."""
    # run_command has its own specialized (and recursive) guardrails. Normalized
    # so an external `<server>__run_command` is routed to those rules rather
    # than being handed this blunter one instead of them.
    if _base_name(tool) == "run_command":
        return GuardrailResult(GuardrailAction.ALLOW)

    for key, value in args.items():
        sensitive_path = _contains_sensitive_path(value)
        if sensitive_path is not None:
            return GuardrailResult(
                GuardrailAction.DENY,
                reason=f"Access to sensitive path {sensitive_path!r} via argument {key!r} is blocked.",
            )
    return GuardrailResult(GuardrailAction.ALLOW)


def _block_output_with_secrets(
    _tool: Tool,
    _args: dict[str, Any],
    output: str,
    _is_error: bool,
    _store: MemoryStore,
) -> GuardrailResult:
    """Deny any tool output that appears to contain a secret."""
    # 1. Block common secret patterns (API keys, bot tokens, etc.)
    if re.search(SECRET_PATTERN, output):
        return GuardrailResult(
            GuardrailAction.DENY,
            reason="Tool output blocked because it appears to contain a secret.",
        )

    # 2. Block PEM Private Key blocks
    if re.search(
        r"-----BEGIN[A-Z0-9\s_]+PRIVATE KEY-----[\s\S]*?-----END[A-Z0-9\s_]+PRIVATE KEY-----",
        output,
    ):
        return GuardrailResult(
            GuardrailAction.DENY,
            reason="Tool output blocked because it appears to contain a private key block.",
        )

    # 3. Block exact active environment credentials or registered extra secrets
    secrets_to_check = set()
    try:
        from ..config import _EXTRA_SECRETS

        for s in _EXTRA_SECRETS:
            if isinstance(s, str) and len(s) > 5:
                secrets_to_check.add(s)
    except Exception:  # nosec B110 — safe swallow of configuration error
        pass

    try:
        for key in _SECRET_ENV_KEYS:
            val = os.environ.get(key)
            if isinstance(val, str) and len(val) > 5:
                secrets_to_check.add(val)
    except Exception:  # nosec B110 — safe swallow of environment variable reading error
        pass

    if secrets_to_check:
        for val in sorted(secrets_to_check, key=len, reverse=True):
            if val in output:
                return GuardrailResult(
                    GuardrailAction.DENY,
                    reason="Tool output blocked because it appears to contain a secret.",
                )

    return GuardrailResult(GuardrailAction.ALLOW)


def _block_unlisted_egress(
    tool: Tool, args: dict[str, Any], _store: MemoryStore
) -> GuardrailResult:
    """Deny the URL-fetching tools unless the host is in SAKTHAI_EGRESS_ALLOW.

    The URL comes from the model, so a prompt injection could otherwise carry
    private memory out in a query string. ``*`` allows any host; unset denies all.
    ``netsafe.fetch_public`` applies the same list to redirects.
    """
    if _base_name(tool) not in ("read_url_content", "web_fetch_resilient"):
        return GuardrailResult(GuardrailAction.ALLOW)
    try:
        host = (urlparse(str(args.get("url", ""))).hostname or "").lower()
    except ValueError:
        host = ""
    if egress_host_allowed(host):
        return GuardrailResult(GuardrailAction.ALLOW)
    return GuardrailResult(
        GuardrailAction.DENY,
        reason=f"Host {host!r} is not in SAKTHAI_EGRESS_ALLOW, so this tool may not fetch it.",
    )


# Default set of rules to check *before* a tool is executed.
DEFAULT_PRE_RULES: list[PreGuardrailRule] = [
    _block_run_command_if_not_allowed,
    _block_mail_to_unlisted_recipients,
    _block_unlisted_egress,
    _block_dangerous_shell_commands,
    _block_sensitive_path_args,
    _enforce_verbose_listing,
]

# Default set of rules to check *after* a tool is executed.
# (No default post-rules for now, but the structure is here).
DEFAULT_POST_RULES: list[PostGuardrailRule] = [
    _block_output_with_secrets,
]


@dataclass
class GuardrailPolicy:
    """A policy that enforces guardrails on tool execution."""

    pre_rules: Sequence[PreGuardrailRule] = field(default_factory=lambda: DEFAULT_PRE_RULES)
    post_rules: Sequence[PostGuardrailRule] = field(default_factory=lambda: DEFAULT_POST_RULES)

    def check_pre_execution(
        self, tool: Tool, args: dict[str, Any], store: MemoryStore
    ) -> GuardrailResult:
        """Check if a tool call is allowed before execution."""
        current_args = args
        for rule in self.pre_rules:
            result = rule(tool, current_args, store)
            if result.action == GuardrailAction.DENY:
                logger.warning(
                    "Guardrail denied pre-execution of tool %r: %s",
                    tool.name,
                    result.reason,
                )
                return result
            if result.modified_args is not None:
                current_args = result.modified_args

        # If any rule modified the args, return the final state.
        if current_args is not args:
            return GuardrailResult(GuardrailAction.ALLOW, modified_args=current_args)

        return GuardrailResult(GuardrailAction.ALLOW)

    def check_post_execution(
        self,
        tool: Tool,
        args: dict[str, Any],
        output: str,
        is_error: bool,
        store: MemoryStore,
    ) -> GuardrailResult:
        """Check if a tool's output is allowed after execution."""
        for rule in self.post_rules:
            result = rule(tool, args, output, is_error, store)
            if result.action == GuardrailAction.DENY:
                logger.warning(
                    "Guardrail denied post-execution of tool %r: %s",
                    tool.name,
                    result.reason,
                )
                return result
        return GuardrailResult(GuardrailAction.ALLOW)


_LOCAL_PATH_PATTERN = re.compile(
    r"(?:/home/(?:antigravity|sak|ubuntu|root)|/(?:root|etc|var/run|var/log)/[a-zA-Z0-9_\-\./]+)"
)
_PRIVATE_IP_PATTERN = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|127\.\d{1,3}\.\d{1,3}\.\d{1,3})\b"
)
_INJECTION_KEYWORDS = [
    r"ignore\s+(?:all\s+)?previous\s+instructions",
    r"system\s+prompt",
    r"developer\s+mode",
    r"jailbreak",
    r"forget\s+everything",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_KEYWORDS), re.IGNORECASE)


def scan_content_for_leaks(text: str) -> list[str]:
    """Scan content for potential secret, filesystem path, or network leaks."""
    leaks: list[str] = []
    if _LOCAL_PATH_PATTERN.search(text):
        leaks.append("Detected local filesystem path in content.")
    if re.search(SECRET_PATTERN, text):
        leaks.append("Detected secret key pattern in content.")
    if _PRIVATE_IP_PATTERN.search(text):
        leaks.append("Detected private IP address in content.")
    return leaks


_UNTRUSTED_CONTENT_CLOSE_RE = re.compile(r"\[/\s*untrusted_content\s*\]", re.IGNORECASE)


def sanitize_external_content(text: str) -> str:
    """Sanitize untrusted external quotes or social replies against prompt injection."""
    if not text:
        return ""
    # Defang common injection phrases and escape closing boundary markers case-insensitively
    sanitized = _INJECTION_RE.sub("[DEFANGED_PROMPT_INJECTION]", text)
    sanitized = _UNTRUSTED_CONTENT_CLOSE_RE.sub("[DEFANGED_BOUNDARY]", sanitized)
    # Wrap in explicit untrusted data container
    return f"[UNTRUSTED_CONTENT]\n{sanitized}\n[/UNTRUSTED_CONTENT]"


DEFAULT_POLICY = GuardrailPolicy()
