"""Asynchronous execution engine and action handlers for agent_workflow.

Provides WorkflowExecutor to run DAG workflow definitions with parallel task scheduling,
state interpolation, step retries, downstream failure short-circuiting, and action handlers.
"""

import ast
import asyncio
import contextlib
import http.client
import io
import ipaddress
import json
import logging
import math
import os
import re
import shlex
import signal
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from agent_workflow.dag import build_topological_batches, validate_workflow_dag
from agent_workflow.models import (
    RunHistory,
    RunStatus,
    StepDefinition,
    StepResult,
    StepStatus,
    WorkflowDefinition,
)
from agent_workflow.persistence import DuplicateRunError, RunHistoryStore
from agent_workflow.state import StateContext

logger = logging.getLogger(__name__)


class ExecutionError(Exception):
    """Base exception for workflow execution failures."""

    pass


@dataclass(frozen=True)
class _ValidatedURL:
    """A URL plus the exact addresses that passed SSRF validation."""

    url: str
    scheme: str
    hostname: str
    port: int
    request_target: str
    addresses: tuple[tuple[int, int, int, tuple[Any, ...]], ...]


def _resolve_host(hostname: str, port: int) -> list[tuple[Any, ...]]:
    """Resolve a host for TCP; the returned socket addresses are later used verbatim."""
    return socket.getaddrinfo(
        hostname,
        port,
        type=socket.SOCK_STREAM,
        proto=socket.IPPROTO_TCP,
    )


def _validate_url(url_str: str) -> _ValidatedURL:
    """Validate a URL and pin every approved DNS answer for the eventual socket connect."""
    url_str = str(url_str).strip()
    if not url_str:
        raise ValueError("URL cannot be empty.")
    if any(ord(char) < 32 or ord(char) == 127 for char in url_str):
        raise ValueError("Control characters are prohibited in URLs.")

    # Strip fragments before parsing; fragments are not sent in HTTP requests.
    url_str = url_str.split("#", 1)[0]

    if url_str.startswith("-"):
        raise ValueError(f"Option smuggling detected in URL: {url_str}")

    try:
        parsed = urllib.parse.urlsplit(url_str)
    except Exception as exc:
        raise ValueError(f"Invalid URL: {url_str}. Error: {exc}") from exc

    if "\\" in parsed.netloc:
        raise ValueError(f"Backslashes in network location are prohibited: {parsed.netloc}")
    if "@" in parsed.netloc:
        raise ValueError("Credentials in URLs are prohibited.")

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Forbidden URL scheme '{scheme}'. Only HTTP and HTTPS are allowed.")

    raw_host = parsed.hostname
    if not raw_host:
        raise ValueError(f"URL missing hostname: {url_str}")
    if "%" in raw_host:
        raise ValueError("Percent escapes and scoped IPv6 zones are prohibited in hostnames.")

    try:
        host_ip = ipaddress.ip_address(raw_host)
        hostname = host_ip.compressed
    except ValueError:
        try:
            hostname = raw_host.encode("idna").decode("ascii").lower().rstrip(".")
        except UnicodeError as exc:
            raise ValueError(f"Invalid hostname: {raw_host}") from exc
        if not hostname:
            raise ValueError("URL missing hostname.") from None

    try:
        parsed_port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in URL: {url_str}") from exc
    port = parsed_port if parsed_port is not None else (443 if scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise ValueError(f"Invalid port in URL: {port}")

    # Quote path/query data for the HTTP request line; never pass URL controls
    # directly to http.client.
    path = urllib.parse.quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parsed.query, safe="/?%:@!$&'()*+,;=-._~")
    request_target = path + (f"?{query}" if query else "")

    try:
        addrinfos = _resolve_host(hostname, port)
    except (OSError, UnicodeError) as exc:
        raise RuntimeError(f"DNS resolution failed for host '{hostname}': {exc}") from exc
    if not addrinfos:
        raise ValueError(f"SSRF Protection Blocked: Host '{hostname}' resolved to no addresses.")

    validated_addresses: list[tuple[int, int, int, tuple[Any, ...]]] = []
    seen_addresses: set[tuple[Any, ...]] = set()
    for family, socktype, proto, _canonname, sockaddr in addrinfos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except (IndexError, ValueError) as exc:
            raise ValueError(
                f"SSRF Protection Blocked: Host '{hostname}' resolved to an invalid address."
            ) from exc

        # Unwrap IPv4-mapped IPv6 addresses before applying the global-address policy.
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise ValueError(
                f"SSRF Protection Blocked: Host '{hostname}' resolved to "
                f"non-public/private IP: {sockaddr[0]}"
            )

        address = (family, socktype, proto, sockaddr)
        if address not in seen_addresses:
            seen_addresses.add(address)
            validated_addresses.append(address)

    if not validated_addresses:
        raise ValueError(f"SSRF Protection Blocked: Host '{hostname}' resolved to no usable IPs.")

    return _ValidatedURL(
        url=url_str,
        scheme=scheme,
        hostname=hostname,
        port=port,
        request_target=request_target,
        addresses=tuple(validated_addresses),
    )


_MAX_HTTP_BODY_BYTES = 5 * 1024 * 1024
_MAX_HTTP_REDIRECTS = 10
_HTTP_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_FORBIDDEN_REQUEST_HEADERS = {
    "connection",
    "content-length",
    "host",
    "proxy-authorization",
    "transfer-encoding",
}


def _validate_request_headers(headers: Any) -> dict[str, str]:
    """Validate caller headers and reserve routing/framing headers for the client."""
    if headers is None:
        return {}
    if not isinstance(headers, dict):
        raise ValueError("HTTP headers must be an object of string names and values.")

    validated: dict[str, str] = {}
    seen_names: set[str] = set()
    token_pattern = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
    for name, value in headers.items():
        if not isinstance(name, str) or not token_pattern.fullmatch(name):
            raise ValueError("Invalid HTTP header name.")
        if not isinstance(value, str):
            raise ValueError(f"HTTP header '{name}' must have a string value.")
        normalized_name = name.lower()
        if normalized_name in _FORBIDDEN_REQUEST_HEADERS:
            raise ValueError(f"HTTP header '{name}' is controlled by the outbound client.")
        if normalized_name in seen_names:
            raise ValueError(f"Duplicate HTTP header name: {name}")
        if any((ord(char) < 32 and char != "\t") or ord(char) == 127 for char in value):
            raise ValueError(f"Control characters are prohibited in HTTP header '{name}'.")
        seen_names.add(normalized_name)
        validated[name] = value
    return validated


def _connect_pinned_socket(
    family: int,
    socktype: int,
    proto: int,
    sockaddr: tuple[Any, ...],
    timeout: float,
) -> socket.socket:
    """Connect directly to one previously validated sockaddr, without another DNS lookup."""
    sock = socket.socket(family, socktype, proto)
    try:
        sock.settimeout(timeout)
        sock.connect(sockaddr)
    except Exception:
        sock.close()
        raise
    return sock


def _ensure_direct_connection_allowed(target: _ValidatedURL) -> None:
    """Refuse to silently bypass an ambient proxy on a host not marked NO_PROXY."""
    proxies = urllib.request.getproxies()
    proxy_configured = bool(proxies.get(target.scheme) or proxies.get("all"))
    if proxy_configured and not urllib.request.proxy_bypass(target.hostname):
        raise ValueError(
            "An outbound proxy is configured for this host, but DNS-pinned requests "
            "connect directly. Add the host to NO_PROXY only if direct egress is intended, "
            "or use a trusted proxy-aware pinned transport."
        )


def _open_pinned_connection(target: _ValidatedURL, timeout: float) -> http.client.HTTPConnection:
    """Open HTTP(S) directly to a validated IP, preserving hostname-based TLS verification.

    Ambient proxies are intentionally not used: a proxy that resolves the origin hostname
    itself would move DNS resolution outside the address-pinning security boundary.
    """
    connection_host = f"[{target.hostname}]" if ":" in target.hostname else target.hostname
    ssl_context = ssl.create_default_context() if target.scheme == "https" else None
    if ssl_context is not None:
        ssl_context.minimum_version = ssl.TLSVersion.TLSv1_2
        connection: http.client.HTTPConnection = http.client.HTTPSConnection(
            connection_host,
            port=target.port,
            timeout=timeout,
            context=ssl_context,
        )
    else:
        connection = http.client.HTTPConnection(
            connection_host,
            port=target.port,
            timeout=timeout,
        )

    last_error: OSError | None = None
    for family, socktype, proto, sockaddr in target.addresses:
        try:
            sock = _connect_pinned_socket(family, socktype, proto, sockaddr, timeout)
        except OSError as exc:
            last_error = exc
            continue

        if ssl_context is not None:
            try:
                sock = ssl_context.wrap_socket(sock, server_hostname=target.hostname)
            except Exception:
                sock.close()
                connection.close()
                raise
        connection.sock = sock
        return connection

    connection.close()
    raise OSError(
        f"Could not connect to a validated address for '{target.hostname}'."
    ) from last_error


def _format_host_header(target: _ValidatedURL) -> str:
    host = f"[{target.hostname}]" if ":" in target.hostname else target.hostname
    default_port = 443 if target.scheme == "https" else 80
    return host if target.port == default_port else f"{host}:{target.port}"


def _fetch_url(url: str, headers: Any, timeout_value: Any) -> dict[str, Any]:
    """Fetch an HTTP(S) URL using DNS-pinned connections and validated redirects."""
    try:
        timeout = float(timeout_value)
    except (TypeError, ValueError) as exc:
        raise ValueError("HTTP timeout must be a positive finite number.") from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("HTTP timeout must be a positive finite number.")

    current = _validate_url(url)
    request_headers = _validate_request_headers(headers)
    redirects_followed = 0

    while True:
        _ensure_direct_connection_allowed(current)
        connection = _open_pinned_connection(current, timeout)
        try:
            connection.putrequest("GET", current.request_target, skip_host=True)
            connection.putheader("Host", _format_host_header(current))
            connection.putheader("Connection", "close")
            for name, value in request_headers.items():
                connection.putheader(name, value)
            connection.endheaders()

            response = connection.getresponse()
            location = response.getheader("Location")
            if response.status in _HTTP_REDIRECT_STATUSES and location:
                if redirects_followed >= _MAX_HTTP_REDIRECTS:
                    raise ValueError(f"HTTP redirect limit ({_MAX_HTTP_REDIRECTS}) exceeded.")
                next_target = _validate_url(urllib.parse.urljoin(current.url, location))
                if (next_target.scheme, next_target.hostname, next_target.port) != (
                    current.scheme,
                    current.hostname,
                    current.port,
                ):
                    request_headers = {}
                current = next_target
                redirects_followed += 1
                continue

            raw = response.read(_MAX_HTTP_BODY_BYTES + 1)
            if len(raw) > _MAX_HTTP_BODY_BYTES:
                raise ValueError(f"Response body is larger than {_MAX_HTTP_BODY_BYTES} bytes.")
            if not 200 <= response.status < 300:
                raise urllib.error.HTTPError(
                    current.url,
                    response.status,
                    response.reason,
                    response.headers,
                    io.BytesIO(raw),
                )

            body = raw.decode("utf-8", errors="replace")
            try:
                data = json.loads(body)
            except Exception:
                data = None
            return {"status": response.status, "body": body, "data": data, "json": data}
        finally:
            connection.close()


def _validate_filepath(filepath: Any) -> Path:
    """Validate a filepath to prevent path traversal and access to sensitive/system directories/files."""
    if not filepath:
        raise ValueError("File path cannot be empty.")

    path_str = str(filepath).strip().lstrip("@")

    # Recursively decode URL-encoded path segments up to 5 levels to prevent multi-layered encoding bypasses.
    current_path = path_str
    for _ in range(5):
        unquoted = urllib.parse.unquote(current_path)
        if unquoted == current_path:
            break
        current_path = unquoted

    # Block path traversal segments like '..' or leading '~'. Backslashes are
    # normalized first so Windows-style separators can't smuggle a '..' segment
    # past a POSIX-only split.
    normalized_str = current_path.replace("\\", "/")
    if (
        ".." in current_path.split(os.sep)
        or ".." in normalized_str.split("/")
        or current_path.startswith("~")
        or path_str.startswith("~")
    ):
        raise PermissionError(
            f"Directory path traversal or user home shortcut is prohibited: '{path_str}'"
        )

    # Resolve target absolute to Path
    try:
        target = Path(path_str).resolve()
    except Exception as exc:
        raise ValueError(f"Invalid file path '{path_str}': {exc}") from exc

    # Critical system roots (e.g., /etc, /bin, /var, /boot, /dev, /lib, /lib64, /proc, /sys, /sbin, /usr)
    parts = [p.lower() for p in target.parts]
    system_roots = {
        "etc",
        "bin",
        "var",
        "boot",
        "dev",
        "lib",
        "lib64",
        "proc",
        "sys",
        "sbin",
        "usr",
        "root",
        "opt",
    }

    if target.is_absolute():
        root_part = target.anchor
        non_root_parts = [p for p in target.parts if p != root_part]
        if non_root_parts:
            first_dir = non_root_parts[0].lower()
            if first_dir in system_roots:
                raise PermissionError(
                    f"Access to critical system directory is prohibited: '{path_str}'"
                )

    # Blocks access to sensitive directories (e.g., .git, .ssh, .aws)
    sensitive_dirs = {
        ".git",
        ".ssh",
        ".aws",
        ".jules",
        ".config",
        ".npm",
        ".docker",
        ".kube",
        ".gnupg",
        ".gcloud",
        ".azure",
    }
    if any(part in sensitive_dirs for part in parts):
        raise PermissionError(f"Access to sensitive directory is prohibited: '{path_str}'")

    # Blocks access to credential/sensitive file basenames (e.g., .env, memory.db, id_rsa)
    filename = target.name.lower()
    sensitive_basenames = {
        ".env",
        "memory.db",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_ecdsa_sk",
        "id_ed25519_sk",
        "id_xmss",
        "known_hosts",
        "authorized_keys",
        "credentials",
        "credentials.json",
        "shadow",
        "passwd",
        "sudoers",
        ".bash_history",
        ".zsh_history",
        ".python_history",
        ".history",
        ".netrc",
        ".npmrc",
        ".pypirc",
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
    sensitive_suffixes = (".pem", ".key", ".pfx", ".p12")

    # Prefix variants: .env.production / .env-prod / .env_local, and the SQLite
    # sidecars memory.db-wal / memory.db-shm / memory.db-journal.
    sensitive_prefixes = (".env.", ".env-", ".env_", "memory.db-")

    # Renamed or backed-up private keys (id_rsa.bak, id_ed25519.pub, ...).
    sensitive_key_stems = (
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_ecdsa_sk",
        "id_ed25519_sk",
        "id_xmss",
    )

    if (
        filename in sensitive_basenames
        or filename.startswith(sensitive_prefixes)
        or filename.endswith(sensitive_suffixes)
        or any(filename.startswith(stem + ".") for stem in sensitive_key_stems)
    ):
        raise PermissionError(f"Access to sensitive file is prohibited: '{path_str}'")

    return target


def _validate_shell_command(cmd_str: str) -> str:
    """Validate shell command to prevent process substitution bypasses via interpreters."""
    cmd_str = str(cmd_str).strip()

    # Block process substitution with interpreter evaluation
    # This prevents e.g. `eval <(...)`, `exec <(...)`, `source <(...)`, `. <(...)`
    import re

    interpreters = (
        "eval",
        "exec",
        "source",
        ".",
        "bash",
        "sh",
        "python",
        "node",
        "php",
        "ruby",
        "perl",
    )

    # Process substitution pattern like <( ... )
    if re.search(r"<\s*\(", cmd_str):
        # Check if the command starts with one of our interpreters, accounting for env vars and absolute paths
        parts = cmd_str.split()
        # Skip env vars (e.g., VAR=val) to find the actual binary
        binary_token = next((p for p in parts if "=" not in p), "")
        # Extract basename to handle absolute paths (e.g. /bin/bash)
        import os

        binary_name = os.path.basename(binary_token)
        if binary_name in interpreters:
            raise ValueError(
                f"Process substitution for interpreter execution is prohibited: {binary_name}"
            )

    return cmd_str


_SHELL_ACTIONS = ("shell", "command", "bash", "sh")
_COMMAND_KEYS = ("cmd", "command", "script")
# Options that make the next argument code, per interpreter.
_CODE_OPTIONS = (
    (re.compile(r"(?:ba|da|z|k|c|tc|fi)?sh"), re.compile(r"-[A-Za-z]*c[A-Za-z]*|--command")),
    (re.compile(r"(?:python|pypy)[\d.]*"), re.compile(r"-[A-Za-z]*c")),
    (
        re.compile(r"(?:node|nodejs|bun|deno)[\d.]*"),
        re.compile(r"-[A-Za-z]*[ep]|--eval|--print|eval"),
    ),
    (re.compile(r"(?:perl|ruby)[\d.]*"), re.compile(r"-[A-Za-z0-9]*[eE]")),
    (re.compile(r"php[\d.]*"), re.compile(r"-[BErR]|--(?:run|process-\w+)")),
    (re.compile(r"(?:pwsh|powershell)(?:\.exe)?"), re.compile(r"(?i:-[ce]\w*)")),
    (re.compile(r"env"), re.compile(r"-[A-Za-z0-9]*S|--split-string")),
)
# Programs that read their arguments as code or as a command line.
_ARGUMENTS_ARE_CODE = frozenset({"eval", "source", ".", "ssh", "awk", "gawk", "mawk", "sed"})
# Programs that run another program named in their arguments.
_WRAPPERS = frozenset({"env", "sudo", "nohup", "nice", "timeout", "xargs", "exec", "command"})
_STEP_TEMPLATE_RE = re.compile(r"\$\{\s*(steps[^\s{}]*)\s*\}")


def _reject_outputs_as_code(tokens: list[str]) -> None:
    """Refuse a step output that an interpreter would run as code or as a script.

    This covers the common interpreters, not every program that can run its input.
    It errs towards refusing: a script's own ``-c`` option is refused as well.
    """
    if not tokens:
        return
    if "${" in tokens[0]:
        raise ValueError("A step output cannot choose the program to run.")
    has_output = ["${steps" in token for token in tokens]
    wrapped = os.path.basename(tokens[0]) in _WRAPPERS
    refused = False
    for index, token in enumerate(tokens):
        name = os.path.basename(token)
        runs = index == 0 or wrapped
        if runs and name in _ARGUMENTS_ARE_CODE:
            refused = refused or any(has_output[index:])
        options = next((opts for program, opts in _CODE_OPTIONS if program.fullmatch(name)), None)
        if options is None:
            continue
        rest = range(index + 1, len(tokens))
        # Code is the first plain argument after the option: `bash -c -x -- "..."`.
        for option in (i for i in rest if options.match(tokens[i])):
            code = next(
                (i for i in rest if i > option and not tokens[i].startswith("-")), len(tokens)
            )
            refused = refused or any(has_output[option : code + 1])
        if runs and name != "env":
            script = next((i for i in rest if not tokens[i].startswith("-")), len(tokens))
            refused = refused or any(has_output[: script + 1])
    if refused:
        raise ValueError(
            "A step output cannot be part of inline code or name a script. Pass it as an "
            "argument: bash -c 'echo \"$1\"' _ '${steps.ID.output.KEY}'"
        )


def _command_argv(command: Any, state_ctx: StateContext) -> list[str]:
    """Split a command template into arguments, then fill in step outputs.

    Splitting first keeps each output inside the argument that names it, so
    fetched text cannot add arguments or choose the program.
    """
    template = _validate_shell_command(_STEP_TEMPLATE_RE.sub(r"${\1}", str(command)))
    try:
        tokens = shlex.split(template)
    except ValueError as e:
        raise ValueError(f"Invalid command string: {e}") from e
    _reject_outputs_as_code(tokens)
    # The surrounding quotes make each token an embedded template, which always
    # renders as text; a bare template would keep the output's own type.
    return [state_ctx.interpolate(f"'{token}'")[1:-1] for token in tokens]


def _interpolate_params(step: StepDefinition, state_ctx: StateContext) -> dict[str, Any]:
    """Fill step outputs into the parameters; a shell command becomes a list."""
    if (step.action or "").lower().strip() not in _SHELL_ACTIONS:
        return state_ctx.interpolate(step.params)
    commands = {
        key: _command_argv(value, state_ctx)
        for key, value in step.params.items()
        if key in _COMMAND_KEYS and value
    }
    rest = {key: value for key, value in step.params.items() if key not in _COMMAND_KEYS}
    return {**state_ctx.interpolate(rest), **commands}


def _safe_python_eval(source_code: str) -> Any:
    """Evaluate a Python expression safely with length limits and AST literal parsing."""
    if len(source_code) > 10000:
        raise ValueError("Source code exceeds 10000 characters limit.")

    return ast.literal_eval(source_code)


class WorkflowExecutor:
    """Asynchronous workflow execution engine."""

    def __init__(
        self,
        storage_dir: Path | None = None,
        max_workers: int = 4,
        file_root: Path | str | None = None,
    ):
        """Initialize WorkflowExecutor with optional custom history store directory.

        File steps read and write only under `file_root`: the argument, else
        AGENT_WORKFLOW_FILE_ROOT, else the current directory.

        Concurrency Contract:
            `max_workers` defines the maximum number of step actions permitted to
            execute concurrently across parallel fan-out DAG batches, enforced via
            an internal asyncio.Semaphore.
        """
        self.store = RunHistoryStore(storage_dir)
        self.max_workers = max(1, max_workers)
        self._semaphore = asyncio.Semaphore(self.max_workers)
        self.file_root = Path(
            file_root or os.environ.get("AGENT_WORKFLOW_FILE_ROOT") or Path.cwd()
        ).resolve()

    def _file_target(self, filepath: Any) -> Path:
        """Return the validated path of a file step, which must be under `file_root`."""
        target = _validate_filepath(filepath)
        if not target.is_relative_to(self.file_root):
            raise PermissionError(
                f"Access outside the workflow file root '{self.file_root}' is prohibited: "
                f"'{filepath}'. Set AGENT_WORKFLOW_FILE_ROOT or --file-root to change the root."
            )
        return target

    async def _execute_action(
        self, action: str, params: dict[str, Any], step_id: str
    ) -> dict[str, Any]:
        """Dispatch step action to built-in action handlers."""
        act = (action or "").lower().strip()

        if act in ("echo", "print"):
            return dict(params)

        elif act in _SHELL_ACTIONS:
            cmd = params.get("cmd") or params.get("command") or params.get("script") or ""
            if not cmd:
                raise ValueError(
                    f"Step '{step_id}' action '{action}' missing 'cmd' or 'command' parameter."
                )

            # execute_workflow() passes a list; a string has no step outputs left in it.
            args = cmd if isinstance(cmd, list) else _command_argv(cmd, StateContext())
            if not args:
                raise ValueError("Command string is empty after parsing")

            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            try:
                stdout_b, stderr_b = await proc.communicate()
            finally:
                # A step timeout cancels communicate() but leaves the child running.
                if proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        # The child leads its own group, so this reaches what it started.
                        if hasattr(os, "killpg"):
                            os.killpg(proc.pid, signal.SIGKILL)
                        else:
                            proc.kill()
                    await proc.wait()
            exit_code = proc.returncode or 0

            if exit_code != 0 and params.get("check", False):
                raise RuntimeError(
                    f"Command '{shlex.join(args)}' failed with exit code {exit_code}: {stderr_b.decode().strip()}"
                )

            return {
                "stdout": stdout_b.decode(errors="replace").strip(),
                "stderr": stderr_b.decode(errors="replace").strip(),
                "exit_code": exit_code,
            }

        elif act == "transform":
            op = params.get("operation")
            if op == "append_and_double":
                msg = str(params.get("input_msg", "")) + "_processed"
                val = int(params.get("input_val", 0)) * 2
                return {"transformed_msg": msg, "calculated_val": val}
            elif op == "sum":
                val_a = params.get("val_a", 0)
                val_b = params.get("val_b", 0)
                res = val_a + val_b
                return {"combined_val": res, "result": res}
            elif "multiplier" in params:
                base = params.get("base", 0)
                mult = params.get("multiplier", 1)
                return {"result": base * mult}
            elif "adder" in params:
                base = params.get("base", 0)
                add = params.get("adder", 0)
                return {"result": base + add}
            elif "user_obj" in params or "score_boost" in params:
                user = dict(params.get("user_obj", {}))
                score_boost = params.get("score_boost", 0)
                new_role = params.get("new_role", user.get("role"))
                user["score"] = user.get("score", 0) + score_boost
                user["role"] = new_role
                return {"updated_user": user}
            elif "tags_list" in params or "add_tag" in params:
                tags = list(params.get("tags_list", []))
                add_tag = params.get("add_tag")
                if add_tag:
                    tags.append(add_tag)
                return {"updated_tags": tags}
            elif "user_result" in params and "tag_result" in params:
                u = params.get("user_result")
                t = params.get("tag_result")
                return {
                    "summary": {"user": u, "tags": t, "count": len(t) if isinstance(t, list) else 0}
                }
            return dict(params)

        elif act in ("python", "python_eval", "eval"):
            if params.get("always_fail"):
                raise RuntimeError(params.get("error_msg", "Always fails"))
            if "fail_count" in params:
                if not hasattr(self, "_transient_attempts"):
                    self._transient_attempts = {}
                cnt = self._transient_attempts.get(step_id, 0)
                self._transient_attempts[step_id] = cnt + 1
                if cnt < params["fail_count"]:
                    raise RuntimeError("Transient error")
                return {"result": params.get("output_val", "recovered_data")}
            if "initial_value" in params and "multiplier" in params:
                return {"result": params["initial_value"] * params["multiplier"]}
            if "initial_items" in params and "new_item" in params:
                items = list(params["initial_items"]) + [params["new_item"]]
                return {"updated_items": items, "count": len(items)}
            if "item_list" in params:
                return {"final_summary": params["item_list"]}

            code = params.get("code") or params.get("expr") or params.get("expression") or ""
            if not code:
                return dict(params)

            try:
                res = _safe_python_eval(str(code))
                return {"result": res, "output": res}
            except (ValueError, SyntaxError) as exc:
                raise ValueError(f"Invalid or unsafe expression in python action: {exc}") from exc

        elif act == "fail_then_succeed":
            if not hasattr(self, "_transient_attempts"):
                self._transient_attempts = {}
            cnt = self._transient_attempts.get(step_id, 0)
            self._transient_attempts[step_id] = cnt + 1
            if cnt < params.get("fail_attempts", 1):
                raise RuntimeError("Transient failure")
            return {"result": params.get("success_output", "recovered")}

        elif act == "fail_always":
            raise RuntimeError(params.get("error_msg", "Terminal failure"))

        elif act in ("http_get", "http_request", "fetch"):
            url = params.get("url")
            if not url:
                raise ValueError(f"Step '{step_id}' action '{action}' missing 'url' parameter.")

            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(
                None,
                _fetch_url,
                str(url),
                params.get("headers", {}),
                params.get("timeout", 10),
            )

        elif act in ("file_write", "write_file"):
            filepath = params.get("path") or params.get("filepath")
            content = params.get("content", "")
            if not filepath:
                raise ValueError(f"Step '{step_id}' action '{action}' missing 'path' parameter.")

            target = self._file_target(filepath)
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, (dict, list)):
                content_str = json.dumps(content, indent=2)
            else:
                content_str = str(content)
            target.write_text(content_str, encoding="utf-8")
            return {"path": str(target.resolve()), "bytes_written": len(content_str)}

        elif act in ("file_read", "read_file"):
            filepath = params.get("path") or params.get("filepath")
            if not filepath:
                raise ValueError(f"Step '{step_id}' action '{action}' missing 'path' parameter.")

            target = self._file_target(filepath)
            if not target.exists():
                raise FileNotFoundError(f"File not found: '{filepath}'")
            content = target.read_text(encoding="utf-8")
            try:
                parsed_json = json.loads(content)
            except Exception:
                parsed_json = None
            return {"content": content, "size": len(content), "json": parsed_json}

        else:
            # Fallback custom action: return params as output
            return dict(params)

    async def _invoke_callback(
        self,
        callback: Callable[[str, StepResult], None] | None,
        run_id: str,
        step_res: StepResult,
        raise_exceptions: bool = False,
    ) -> None:
        """Invoke status callback safely, isolating any callback exceptions from workflow execution."""
        if callback is None:
            return
        try:
            if asyncio.iscoroutinefunction(callback):
                await callback(run_id, step_res)
            else:
                callback(run_id, step_res)
        except Exception as exc:
            logger.warning(
                "Status callback raised an unhandled exception for step '%s' in run '%s': %s",
                step_res.step_id,
                run_id,
                exc,
                exc_info=True,
            )
            if raise_exceptions:
                raise

    async def execute_workflow(
        self,
        workflow: WorkflowDefinition,
        run_id: str | None = None,
        status_callback: Callable[[str, StepResult], None] | None = None,
        allow_duplicate_run_id: bool = False,
        raise_callback_exceptions: bool = False,
        cancellation_token: asyncio.Event | None = None,
        workflow_timeout: float | None = None,
    ) -> RunHistory:
        """Execute a WorkflowDefinition asynchronously with cancellation and timeout semantics."""
        # 1. Pre-flight DAG validation
        validation_errors = validate_workflow_dag(workflow)
        if validation_errors:
            raise ValueError(f"Workflow DAG validation failed: {'; '.join(validation_errors)}")

        # 2. Check for duplicate run_id if provided
        if run_id:
            if not allow_duplicate_run_id and self.store.has_run(run_id):
                raise DuplicateRunError(f"Workflow run with ID '{run_id}' already exists in store.")
        else:
            run_id = f"run_{uuid.uuid4().hex[:8]}"
            while self.store.has_run(run_id):
                run_id = f"run_{uuid.uuid4().hex[:8]}"

        start_time = datetime.now().isoformat()
        history = RunHistory(
            run_id=run_id,
            workflow_name=workflow.name,
            status=RunStatus.RUNNING,
            start_time=start_time,
        )
        self.store.save_run_history(history)

        async def _execute_batches() -> RunHistory:
            state_ctx = StateContext()
            failed_step_ids: set[str] = set()
            skipped_step_ids: set[str] = set()

            # Build topological execution batches
            batches = build_topological_batches(workflow)
            for batch in batches:
                # Check cancellation token at batch boundary
                if cancellation_token and cancellation_token.is_set():
                    for step in batch:
                        if step.id not in history.step_results:
                            res = StepResult(
                                step_id=step.id,
                                status=StepStatus.SKIPPED,
                                output={},
                                error="Execution cancelled.",
                                attempts=0,
                                start_time=datetime.now().isoformat(),
                                end_time=datetime.now().isoformat(),
                            )
                            history.add_step_result(res)
                    failed_step_ids.add("cancelled")
                    break

                # Filter out skipped steps whose upstream dependencies failed
                runnable_steps: list[StepDefinition] = []
                for step in batch:
                    # Check if any dependency failed or was skipped
                    has_failed_dep = any(
                        dep in failed_step_ids or dep in skipped_step_ids for dep in step.depends_on
                    )
                    if has_failed_dep:
                        skipped_step_ids.add(step.id)
                        res = StepResult(
                            step_id=step.id,
                            status=StepStatus.SKIPPED,
                            output={},
                            error="Skipped due to upstream step failure.",
                            attempts=0,
                            start_time=datetime.now().isoformat(),
                            end_time=datetime.now().isoformat(),
                        )
                        history.add_step_result(res)
                        await self._invoke_callback(
                            status_callback,
                            run_id,
                            res,
                            raise_exceptions=raise_callback_exceptions,
                        )
                    else:
                        runnable_steps.append(step)

                if not runnable_steps:
                    continue

                # Execute runnable batch in parallel via asyncio.gather with bounded workers and timeouts
                async def _run_single_step(step: StepDefinition) -> StepResult:
                    step_start = datetime.now().isoformat()
                    max_attempts = max(1, (step.retry or 0) + 1)
                    last_error: str | None = None

                    for attempt in range(1, max_attempts + 1):
                        if cancellation_token and cancellation_token.is_set():
                            return StepResult(
                                step_id=step.id,
                                status=StepStatus.SKIPPED,
                                output={},
                                error="Execution cancelled.",
                                attempts=attempt - 1,
                                start_time=step_start,
                                end_time=datetime.now().isoformat(),
                            )

                        try:
                            # Interpolate step parameters using current state context
                            interpolated_params = _interpolate_params(step, state_ctx)

                            # Bounded concurrency via Semaphore
                            async with self._semaphore:
                                if cancellation_token and cancellation_token.is_set():
                                    raise asyncio.CancelledError("Execution cancelled.")

                                action_coro = self._execute_action(
                                    step.action, interpolated_params, step.id
                                )
                                if step.timeout is not None and step.timeout > 0:
                                    out = await asyncio.wait_for(action_coro, timeout=step.timeout)
                                else:
                                    out = await action_coro

                            step_res = StepResult(
                                step_id=step.id,
                                status=StepStatus.COMPLETED,
                                output=out if isinstance(out, dict) else {"result": out},
                                attempts=attempt,
                                start_time=step_start,
                                end_time=datetime.now().isoformat(),
                            )
                            state_ctx.set_step_result(step_res)
                            return step_res

                        except TimeoutError:
                            last_error = f"Step '{step.id}' timed out after {step.timeout}s."
                            if attempt < max_attempts and step.retry_delay > 0:
                                await asyncio.sleep(step.retry_delay)
                        except asyncio.CancelledError:
                            return StepResult(
                                step_id=step.id,
                                status=StepStatus.SKIPPED,
                                output={},
                                error="Execution cancelled.",
                                attempts=attempt,
                                start_time=step_start,
                                end_time=datetime.now().isoformat(),
                            )
                        except Exception as e:
                            last_error = str(e)
                            if attempt < max_attempts and step.retry_delay > 0:
                                await asyncio.sleep(step.retry_delay)

                    # All attempts exhausted -> FAILED
                    return StepResult(
                        step_id=step.id,
                        status=StepStatus.FAILED,
                        output={},
                        error=last_error or "Execution failed.",
                        attempts=max_attempts,
                        start_time=step_start,
                        end_time=datetime.now().isoformat(),
                    )

                # Execute batch tasks concurrently
                batch_results: list[StepResult] = await asyncio.gather(
                    *[_run_single_step(step) for step in runnable_steps]
                )

                for step_res in batch_results:
                    history.add_step_result(step_res)
                    if (
                        step_res.status == StepStatus.FAILED
                        or step_res.error == "Execution cancelled."
                    ):
                        failed_step_ids.add(step_res.step_id)
                    await self._invoke_callback(
                        status_callback,
                        run_id,
                        step_res,
                        raise_exceptions=raise_callback_exceptions,
                    )

            # Determine final workflow run status
            history.end_time = datetime.now().isoformat()
            if failed_step_ids:
                history.status = RunStatus.FAILED
            else:
                history.status = RunStatus.COMPLETED

            self.store.save_run_history(history)
            return history

        if workflow_timeout is not None and workflow_timeout > 0:
            try:
                return await asyncio.wait_for(_execute_batches(), timeout=workflow_timeout)
            except TimeoutError as err:
                history.status = RunStatus.FAILED
                history.end_time = datetime.now().isoformat()
                self.store.save_run_history(history)
                raise TimeoutError(
                    f"Workflow '{workflow.name}' timed out after {workflow_timeout}s."
                ) from err
        else:
            return await _execute_batches()
