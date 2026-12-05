"""The user's saved choices: ``~/.sakthai/config.toml`` and ``~/.sakthai/.env``.

``sak setup`` writes both. ``config.toml`` holds non-secret defaults
(``[defaults] provider`` / ``model``); ``.env`` holds API keys and endpoint
URLs, owner-only. The root ``sak`` command loads ``.env`` on every run with
``os.environ.setdefault``, so a variable already exported in the shell wins.

Both live under :func:`sakthai.config.sakthai_home`, so ``SAKTHAI_HOME`` moves
them. Stdlib only: this module is imported on every ``sak`` run.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import tomllib
from collections.abc import Mapping
from pathlib import Path

from .config import sakthai_default_model, sakthai_default_provider, sakthai_home

logger = logging.getLogger(__name__)


def config_path() -> Path:
    """Return ``<sakthai home>/config.toml``."""
    return sakthai_home() / "config.toml"


def env_path() -> Path:
    """Return ``<sakthai home>/.env``."""
    return sakthai_home() / ".env"


def _split_env_line(line: str) -> tuple[str, str] | None:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if line.startswith("export "):
        line = line[len("export ") :].lstrip()
    key, sep, value = line.partition("=")
    key = key.strip()
    if not sep or not key:
        return None
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return key, value


def parse_env(text: str) -> dict[str, str]:
    """Parse ``KEY=value`` lines, skipping blanks, comments and malformed lines.

    Accepts an ``export`` prefix and one pair of matching surrounding quotes.
    """
    pairs = (_split_env_line(line) for line in text.splitlines())
    return dict(pair for pair in pairs if pair is not None)


def load_env_file(path: Path | None = None) -> list[str]:
    """Copy unset variables from the ``.env`` file into ``os.environ``.

    Returns the names it set. A missing or unreadable file sets nothing.
    """
    target = path if path is not None else env_path()
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return []
    loaded = []
    for key, value in parse_env(text).items():
        if key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def _write_private(path: Path, text: str) -> None:
    """Atomically replace PATH with TEXT, readable only by the owner."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def update_env_file(values: Mapping[str, str], path: Path | None = None) -> Path:
    """Set VALUES in the ``.env`` file, keeping every other line as it was.

    A key that already has a line is replaced in place; new keys are appended.
    The file is written atomically with mode ``0600``.
    """
    for key, value in values.items():
        if "\n" in value or "\r" in value:
            raise ValueError(f"{key} must be a single line")
    target = path if path is not None else env_path()
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    pending = dict(values)
    out = []
    for line in lines:
        pair = _split_env_line(line)
        if pair is not None and pair[0] in pending:
            out.append(f"{pair[0]}={pending.pop(pair[0])}")
        else:
            out.append(line)
    out.extend(f"{key}={value}" for key, value in pending.items())
    _write_private(target, "\n".join(out) + "\n")
    return target


def read_defaults(path: Path | None = None) -> tuple[str | None, str | None]:
    """Return ``(provider, model)`` from ``config.toml`` ``[defaults]``.

    A missing file, a malformed file or a non-string value counts as unset; a
    malformed file is logged rather than raised so ``run``/``chat`` keep working.
    """
    target = path if path is not None else config_path()
    try:
        data = tomllib.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logger.warning("Ignoring unreadable %s: %s", target, exc)
        return None, None
    defaults = data.get("defaults")
    if not isinstance(defaults, dict):
        return None, None
    provider = defaults.get("provider")
    model = defaults.get("model")
    return (
        provider if isinstance(provider, str) and provider else None,
        model if isinstance(model, str) and model else None,
    )


def write_defaults(provider: str, model: str, path: Path | None = None) -> Path:
    """Write ``[defaults] provider`` and ``model`` to ``config.toml``.

    ``sak setup`` is the only writer, so the whole file is replaced. Values are
    encoded with :func:`json.dumps`, whose output is a valid TOML basic string.
    """
    target = path if path is not None else config_path()
    text = (
        "# Written by `sak setup`. Keys live in .env next to this file.\n"
        "[defaults]\n"
        f"provider = {json.dumps(provider)}\n"
        f"model = {json.dumps(model)}\n"
    )
    _write_private(target, text)
    return target


def default_model_pair() -> tuple[str | None, str | None]:
    """Return the saved ``(provider, model)``: env vars first, then ``config.toml``.

    ``SAKTHAI_PROVIDER`` / ``SAKTHAI_MODEL`` override each half independently.
    """
    file_provider, file_model = read_defaults()
    return (
        sakthai_default_provider() or file_provider,
        sakthai_default_model() or file_model,
    )


def is_configured() -> bool:
    """True once ``sak setup`` has saved a ``config.toml``."""
    return config_path().is_file()
