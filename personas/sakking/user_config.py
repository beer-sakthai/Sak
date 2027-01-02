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
import re
import tempfile
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .config import (
    PERSONA_NAMES,
    redact_secrets,
    sakthai_default_model,
    sakthai_default_provider,
    sakthai_home,
)

logger = logging.getLogger(__name__)

VALID_PERSONAS: tuple[str, ...] = PERSONA_NAMES

_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_SECRET_KEY_PARTS = frozenset(
    {
        "apikey",
        "credential",
        "credentials",
        "key",
        "passwd",
        "password",
        "secret",
        "token",
    }
)
_PREFERRED_KEY_ORDER: tuple[str, ...] = ("provider", "model")


def config_path() -> Path:
    """Return ``<sakthai home>/config.toml``."""
    return sakthai_home() / "config.toml"


def env_path() -> Path:
    """Return ``<sakthai home>/.env``."""
    return sakthai_home() / ".env"


def normalize_persona(persona: str) -> str:
    """Normalize and validate a Sak Family persona name."""
    normalized = persona.strip().lower()
    if normalized not in PERSONA_NAMES:
        valid = ", ".join(PERSONA_NAMES)
        raise ValueError(f"Unknown persona {persona!r}; expected one of: {valid}")
    return normalized


def is_secret_key(key: str) -> bool:
    """Return True if KEY looks like a credential or secret name."""
    parts = [part for part in key.strip().lower().replace("-", "_").split("_") if part]
    return any(part in _SECRET_KEY_PARTS for part in parts)


def _resolve_section(section: str) -> str | None:
    """Return ``None`` for ``defaults`` or the normalized persona name for ``persona.<name>``."""
    raw = section.strip()
    if raw == "defaults":
        return None
    if raw.startswith("persona."):
        return normalize_persona(raw[len("persona.") :])
    raise ValueError(f"Invalid config section {section!r}; expected 'defaults' or 'persona.<name>'")


def _validate_key_syntax(key: str) -> str:
    cleaned = key.strip()
    if not _KEY_RE.match(cleaned):
        raise ValueError(
            f"Invalid config key {key!r}; keys must start with a letter and contain only "
            "letters, digits, '_' or '-'"
        )
    return cleaned


def _validate_key(key: str) -> str:
    cleaned = _validate_key_syntax(key)
    if is_secret_key(cleaned):
        raise ValueError(
            f"Refusing to store secret key {cleaned!r} in config.toml; use .env instead"
        )
    return cleaned


def _validate_value(key: str, value: str) -> str:
    if "\n" in value or "\r" in value:
        raise ValueError(f"{key} must be a single line")
    if not value:
        raise ValueError(f"{key} must not be empty; use unset to remove it")
    if redact_secrets(value) != value:
        raise ValueError(
            f"Refusing to store a secret-like value for {key!r} in config.toml; use .env instead"
        )
    return value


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


def _read_raw_toml(path: Path | None = None) -> dict[str, Any]:
    target = path if path is not None else config_path()
    try:
        return tomllib.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        logger.warning("Ignoring unreadable %s: %s", target, exc)
        return {}


def _write_config(
    target: Path, defaults: Mapping[str, str], personas: Mapping[str, Mapping[str, str]]
) -> None:
    """Rewrite TARGET, first moving aside a file whose settings could not be read."""
    try:
        tomllib.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        pass
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        backup = target.with_name(f"{target.name}.invalid")
        number = 1
        while backup.exists():  # keep every earlier copy
            number += 1
            backup = target.with_name(f"{target.name}.invalid-{number}")
        os.replace(target, backup)
        logger.warning("%s was not valid TOML; kept the old file as %s", target, backup.name)
    _write_private(target, _serialize_config(defaults, personas))


def _clean_string_table(table: Any) -> dict[str, str]:
    if not isinstance(table, dict):
        return {}
    cleaned: dict[str, str] = {}
    for key, value in table.items():
        if (
            isinstance(key, str)
            and _KEY_RE.match(key)
            and not is_secret_key(key)
            and isinstance(value, str)
            and value
            and redact_secrets(value) == value
        ):
            cleaned[key] = value
    return cleaned


def _ordered_keys(table: Mapping[str, str]) -> list[str]:
    ordered = [key for key in _PREFERRED_KEY_ORDER if key in table]
    ordered.extend(sorted(key for key in table if key not in _PREFERRED_KEY_ORDER))
    return ordered


def _serialize_config(
    defaults: Mapping[str, str],
    personas: Mapping[str, Mapping[str, str]],
) -> str:
    lines = ["# Written by `sak doctor --fix` / `sak config`. Keys live in .env next to this file."]
    wrote_section = False
    if defaults:
        lines.append("[defaults]")
        for key in _ordered_keys(defaults):
            lines.append(f"{key} = {json.dumps(defaults[key])}")
        wrote_section = True
    for name in sorted(personas):
        entries = personas[name]
        if not entries:
            continue
        if wrote_section:
            lines.append("")
        lines.append(f"[persona.{name}]")
        for key in _ordered_keys(entries):
            lines.append(f"{key} = {json.dumps(entries[key])}")
        wrote_section = True
    return "\n".join(lines) + "\n"


def load_full_config(path: Path | None = None) -> dict[str, Any]:
    """Load non-secret ``[defaults]`` and ``[persona.<name>]`` sections from ``config.toml``."""
    data = _read_raw_toml(path)
    defaults = _clean_string_table(data.get("defaults"))
    personas: dict[str, dict[str, str]] = {}
    raw_personas = data.get("persona")
    if isinstance(raw_personas, dict):
        for raw_name, raw_table in raw_personas.items():
            if isinstance(raw_name, str) and raw_name in PERSONA_NAMES:
                cleaned = _clean_string_table(raw_table)
                if cleaned:
                    personas[raw_name] = cleaned
    return {"defaults": defaults, "persona": personas}


def persona_config(persona: str, path: Path | None = None) -> dict[str, str]:
    """Return the ``[persona.<name>]`` override mapping for PERSONA."""
    name = normalize_persona(persona)
    full = load_full_config(path)
    personas: dict[str, dict[str, str]] = full["persona"]
    return dict(personas.get(name, {}))


def read_defaults(path: Path | None = None) -> tuple[str | None, str | None]:
    """Return ``(provider, model)`` from ``config.toml`` ``[defaults]``.

    A missing file, a malformed file or a non-string value counts as unset; a
    malformed file is logged rather than raised so ``run``/``chat`` keep working.
    """
    data = _read_raw_toml(path)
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

    Preserves any existing ``[persona.<name>]`` overrides and other non-secret
    ``[defaults]`` keys. Values are encoded with :func:`json.dumps`, whose
    output is a valid TOML basic string.
    """
    target = path if path is not None else config_path()
    full = load_full_config(target)
    defaults: dict[str, str] = dict(full["defaults"])
    defaults["provider"] = provider
    defaults["model"] = model
    personas: dict[str, dict[str, str]] = full["persona"]
    _write_config(target, defaults, personas)
    return target


def write_config_value(
    section: str,
    key: str,
    value: str,
    path: Path | None = None,
) -> Path:
    """Write a single non-secret KEY=VALUE to ``[defaults]`` or ``[persona.<name>]``."""
    persona = _resolve_section(section)
    cleaned_key = _validate_key(key)
    cleaned_value = _validate_value(cleaned_key, value)
    target = path if path is not None else config_path()
    full = load_full_config(target)
    defaults: dict[str, str] = dict(full["defaults"])
    personas: dict[str, dict[str, str]] = {
        name: dict(entries) for name, entries in full["persona"].items()
    }
    if persona is None:
        defaults[cleaned_key] = cleaned_value
    else:
        personas.setdefault(persona, {})[cleaned_key] = cleaned_value
    _write_config(target, defaults, personas)
    return target


def unset_config_value(
    section: str,
    key: str,
    path: Path | None = None,
) -> bool:
    """Remove KEY from ``[defaults]`` or ``[persona.<name>]``. Returns True if removed."""
    persona = _resolve_section(section)
    cleaned_key = _validate_key_syntax(key)
    target = path if path is not None else config_path()
    full = load_full_config(target)
    defaults: dict[str, str] = dict(full["defaults"])
    personas: dict[str, dict[str, str]] = {
        name: dict(entries) for name, entries in full["persona"].items()
    }
    if persona is None:
        if cleaned_key not in defaults:
            return False
        del defaults[cleaned_key]
    else:
        table = personas.get(persona)
        if table is None or cleaned_key not in table:
            return False
        del table[cleaned_key]
        if not table:
            del personas[persona]
    _write_config(target, defaults, personas)
    return True


def default_model_pair() -> tuple[str | None, str | None]:
    """Return the saved ``(provider, model)``: env vars first, then ``config.toml``.

    ``SAKTHAI_PROVIDER`` / ``SAKTHAI_MODEL`` override each half independently.
    """
    file_provider, file_model = read_defaults()
    return (
        sakthai_default_provider() or file_provider,
        sakthai_default_model() or file_model,
    )


def effective_model_pair(
    persona: str | None = None,
    path: Path | None = None,
) -> tuple[str | None, str | None]:
    """Return ``(provider, model)`` with precedence: env > persona override > defaults."""
    file_provider, file_model = read_defaults(path)
    persona_provider: str | None = None
    persona_model: str | None = None
    if persona is not None:
        overrides = persona_config(persona, path=path)
        persona_provider = overrides.get("provider")
        persona_model = overrides.get("model")
    return (
        sakthai_default_provider() or persona_provider or file_provider,
        sakthai_default_model() or persona_model or file_model,
    )


def effective_config(
    persona: str | None = None,
    path: Path | None = None,
) -> dict[str, str]:
    """Return the merged non-secret config mapping (defaults < persona < env)."""
    full = load_full_config(path)
    merged: dict[str, str] = dict(full["defaults"])
    if persona is not None:
        name = normalize_persona(persona)
        merged.update(full["persona"].get(name, {}))
    env_provider = sakthai_default_provider()
    env_model = sakthai_default_model()
    if env_provider:
        merged["provider"] = env_provider
    if env_model:
        merged["model"] = env_model
    return merged


def is_configured() -> bool:
    """True once ``sak setup`` has saved a ``config.toml``."""
    return config_path().is_file()
