"""Credential resolution for Anthropic, Google, OpenAI/Codex, OpenCode, HF, Copilot, and Gateways.

Anthropic (:func:`resolve_anthropic_client`) tries, in order:

1. ``ANTHROPIC_API_KEY``   — classic API key (X-Api-Key header)
2. ``ANTHROPIC_AUTH_TOKEN`` — Bearer token
3. saved Sak OAuth token in ``~/.sakthai/oauth.json`` or ``CLAUDE_CODE_OAUTH_TOKEN``
4. the Claude CLI OAuth token in ``~/.claude/.credentials.json``

Google (:func:`load_gemini_cli_token`) reads saved Sak OAuth credentials or the
Gemini/Antigravity CLI OAuth token from ``~/.gemini/oauth_creds.json``.

Codex (:func:`resolve_codex_credentials`), OpenCode (:func:`resolve_opencode_credentials`),
Hugging Face (:func:`resolve_huggingface_credentials`), and Gateway
(:func:`resolve_gateway_credentials`) similarly combine env vars, ``~/.sakthai/oauth.json``,
and native CLI credential stores (``~/.codex/auth.json``, ``~/.local/share/opencode/auth.json``,
``~/.cache/huggingface/token``, ``~/.config/github-copilot/hosts.json``).
"""

from __future__ import annotations

import base64
import json
import os
import time
from datetime import UTC
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from .config import register_secret

if TYPE_CHECKING:
    import anthropic

PROVIDER_ALIASES: dict[str, str] = {
    "claude": "anthropic",
    "gemini": "google",
    "openai-codex": "codex",
    "opencode-go": "opencode",
    "opencode-zen": "opencode",
    "hf": "huggingface",
    "openrouter": "gateway",
    "github-copilot": "copilot",
}

_OPENCODE_DEFAULT_KEYS: tuple[str, ...] = ("opencode", "opencode-go", "opencode-zen")
CODEX_CHATGPT_API_BASE = "https://chatgpt.com/backend-api/codex"
OPENCODE_GO_API_BASE = "https://opencode.ai/zen/go/v1"
OPENCODE_ZEN_API_BASE = "https://opencode.ai/zen/v1"


def _jwt_expiry_ms(token: str) -> int | None:
    """Extract the ``exp`` claim (as epoch milliseconds) from an unverified JWT, if present."""
    parts = token.split(".")
    if len(parts) != 3 or not parts[1]:
        return None
    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    exp = data.get("exp")
    if isinstance(exp, (int, float)) and not isinstance(exp, bool) and exp > 0:
        return int(exp * 1000)
    return None


def normalize_provider(provider: str) -> str:
    """Normalize a provider or alias name to its canonical identifier."""
    key = provider.strip().lower()
    return PROVIDER_ALIASES.get(key, key)


class AuthError(RuntimeError):
    """Raised when no usable credential can be found."""


def _claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))


def _gemini_dir() -> Path:
    return Path(os.environ.get("GEMINI_HOME", Path.home() / ".gemini"))


def _codex_dir() -> Path:
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))


def _opencode_dir() -> Path:
    override = os.environ.get("OPENCODE_DATA_DIR")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "opencode"


def _hf_dir() -> Path:
    return Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))


def _copilot_dir() -> Path:
    override = os.environ.get("COPILOT_CONFIG_DIR")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "github-copilot"


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _expired(expiry_ms: Any) -> bool:
    """True when an epoch-milliseconds expiry has already passed."""
    try:
        ms = int(expiry_ms)
    except (TypeError, ValueError):
        return False
    return ms > 0 and time.time() * 1000 >= ms


def _saved_oauth_entry(provider: str) -> dict[str, Any] | None:
    from .oauth import get_saved_oauth_entry

    return get_saved_oauth_entry(provider)


def _saved_oauth_token(provider: str) -> str | None:
    from .oauth import load_saved_oauth_token

    return load_saved_oauth_token(provider)


def _read_claude_cli_file_token() -> str | None:
    env_tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip()
    if env_tok:
        register_secret(env_tok)
        return env_tok
    data = _read_json(_claude_dir() / ".credentials.json")
    if not data:
        return None
    oauth = data.get("claudeAiOauth") or {}
    if not isinstance(oauth, dict):
        return None
    token = oauth.get("accessToken")
    if not token or _expired(oauth.get("expiresAt", 0)):
        return None
    res = str(token)
    register_secret(res)
    return res


def load_claude_cli_token() -> str | None:
    """Return the Claude OAuth access token (saved OAuth store, env, or CLI file)."""
    saved = _saved_oauth_token("anthropic")
    if saved:
        return saved
    return _read_claude_cli_file_token()


def _read_gemini_cli_file_token() -> str | None:
    data = _read_json(_gemini_dir() / "oauth_creds.json")
    if data:
        token = data.get("access_token")
        if token and not _expired(data.get("expiry_date", 0)):
            res = str(token)
            register_secret(res)
            return res

    ag_data = _read_json(_gemini_dir() / "antigravity-cli" / "antigravity-oauth-token")
    if ag_data:
        token_info = ag_data.get("token") or {}
        token = token_info.get("access_token")
        if token:
            expiry = token_info.get("expiry")
            if expiry and isinstance(expiry, str):
                from datetime import datetime

                try:
                    dt = datetime.fromisoformat(expiry)
                    expired = datetime.now(UTC) >= dt.astimezone(UTC)
                except Exception:
                    expired = False
            else:
                expired = False

            if not expired:
                res = str(token)
                register_secret(res)
                return res

    return None


def load_gemini_cli_token() -> str | None:
    """Return the Gemini/Antigravity OAuth access token, or None if missing/expired."""
    saved = _saved_oauth_token("google")
    if saved:
        return saved
    return _read_gemini_cli_file_token()


def _read_codex_cli_file_record() -> dict[str, Any] | None:
    """Return an atomic credential record parsed from ``~/.codex/auth.json``."""
    data = _read_json(_codex_dir() / "auth.json")
    if not data:
        return None
    tokens = data.get("tokens")
    if isinstance(tokens, dict):
        token = tokens.get("access_token")
        if isinstance(token, str) and token.strip():
            res = token.strip()
            expiry = (
                tokens.get("expires_at") or tokens.get("expiry_date") or _jwt_expiry_ms(res) or 0
            )
            if not _expired(expiry):
                register_secret(res)
                rt = tokens.get("refresh_token")
                clean_rt = rt.strip() if isinstance(rt, str) and rt.strip() else None
                if clean_rt:
                    register_secret(clean_rt)
                exp = int(expiry) if isinstance(expiry, (int, float)) and expiry > 0 else None
                acct_raw = tokens.get("account_id") or data.get("account_id")
                acct = acct_raw.strip() if isinstance(acct_raw, str) and acct_raw.strip() else None
                return {
                    "access_token": res,
                    "refresh_token": clean_rt,
                    "expires_at": exp,
                    "account_id": acct,
                    "auth_type": "chatgpt_oauth",
                }
    top_token = data.get("access_token")
    if isinstance(top_token, str) and top_token.strip():
        res = top_token.strip()
        top_expiry = data.get("expires_at") or data.get("expiry_date") or _jwt_expiry_ms(res) or 0
        if not _expired(top_expiry):
            register_secret(res)
            rt = data.get("refresh_token")
            clean_rt = rt.strip() if isinstance(rt, str) and rt.strip() else None
            if clean_rt:
                register_secret(clean_rt)
            exp = (
                int(top_expiry) if isinstance(top_expiry, (int, float)) and top_expiry > 0 else None
            )
            acct_raw = data.get("account_id")
            acct = acct_raw.strip() if isinstance(acct_raw, str) and acct_raw.strip() else None
            return {
                "access_token": res,
                "refresh_token": clean_rt,
                "expires_at": exp,
                "account_id": acct,
                "auth_type": "chatgpt_oauth",
            }
    api_key = data.get("OPENAI_API_KEY")
    if isinstance(api_key, str) and api_key.strip():
        res = api_key.strip()
        register_secret(res)
        return {
            "access_token": res,
            "auth_type": "api_key",
        }
    return None


def _read_codex_cli_file_token() -> str | None:
    record = _read_codex_cli_file_record()
    return str(record["access_token"]) if record else None


def load_codex_cli_token() -> str | None:
    """Return the Codex OAuth access token (saved OAuth store or ``~/.codex/auth.json``)."""
    saved = _saved_oauth_token("codex")
    if saved:
        return saved
    return _read_codex_cli_file_token()


def load_codex_account_id() -> str | None:
    """Return the ChatGPT account ID associated with a Codex OAuth login, if any."""
    env_id = os.environ.get("CODEX_ACCOUNT_ID", "").strip()
    if env_id:
        return env_id
    if _saved_oauth_token("codex") is not None:
        entry = _saved_oauth_entry("codex")
        acct_saved = entry.get("account_id") if entry else None
        return acct_saved.strip() if isinstance(acct_saved, str) and acct_saved.strip() else None
    record = _read_codex_cli_file_record()
    acct = record.get("account_id") if record else None
    return acct if isinstance(acct, str) and acct else None


def _extract_opencode_entry_token(entry: Any) -> str | None:
    raw: str | None = None
    if isinstance(entry, str):
        raw = entry.strip()
    elif isinstance(entry, dict):
        expiry = entry.get("expires") or entry.get("expiresAt") or entry.get("expires_at") or 0
        if _expired(expiry):
            return None
        candidate = (
            entry.get("access_token")
            or entry.get("access")
            or entry.get("key")
            or entry.get("token")
        )
        if isinstance(candidate, str):
            raw = candidate.strip()
    if not raw:
        return None
    if raw.startswith("{env:") and raw.endswith("}"):
        var_name = raw[5:-1].strip()
        raw = os.environ.get(var_name, "").strip()
        if not raw:
            return None
    register_secret(raw)
    return raw


def _read_opencode_cli_file_token(sub_provider: str | None = None) -> str | None:
    data = _read_json(_opencode_dir() / "auth.json")
    if not data:
        return None
    if sub_provider is not None:
        return _extract_opencode_entry_token(data.get(sub_provider))
    for key in _OPENCODE_DEFAULT_KEYS:
        tok = _extract_opencode_entry_token(data.get(key))
        if tok:
            return tok
    return None


def load_opencode_cli_token(sub_provider: str | None = None) -> str | None:
    """Return an OpenCode token from ``~/.sakthai/oauth.json`` or ``~/.local/share/opencode/auth.json``."""
    if sub_provider is None or normalize_provider(sub_provider) == "opencode":
        saved = _saved_oauth_token("opencode")
        if saved:
            return saved
    return _read_opencode_cli_file_token(sub_provider)


def _read_hf_cli_file_token() -> str | None:
    override = os.environ.get("HF_TOKEN_PATH")
    path = Path(override) if override else _hf_dir() / "token"
    if not path.is_file():
        return None
    try:
        tok = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not tok:
        return None
    register_secret(tok)
    return tok


def load_hf_cli_token() -> str | None:
    """Return the Hugging Face token from saved OAuth or ``~/.cache/huggingface/token``."""
    saved = _saved_oauth_token("huggingface")
    if saved:
        return saved
    return _read_hf_cli_file_token()


def _read_copilot_cli_file_token() -> str | None:
    base = _copilot_dir()
    for fname in ("hosts.json", "apps.json"):
        data = _read_json(base / fname)
        if not data:
            continue
        for val in data.values():
            if isinstance(val, dict):
                tok = val.get("oauth_token")
                if isinstance(tok, str) and tok.strip():
                    res = tok.strip()
                    register_secret(res)
                    return res
    return None


def load_copilot_cli_token() -> str | None:
    """Return the GitHub Copilot OAuth token from saved OAuth or ``hosts.json``/``apps.json``."""
    saved = _saved_oauth_token("copilot")
    if saved:
        return saved
    return _read_copilot_cli_file_token()


def gemini_credential_source() -> str | None:
    """Return a short label for the active Gemini credential, or None."""
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "api_key"
    if load_gemini_cli_token() is not None:
        return "gemini_cli"
    return None


def resolve_anthropic_client(**kwargs: Any) -> anthropic.Anthropic:
    """Build an Anthropic client from the best available credential.

    Raises :class:`AuthError` when nothing usable is found.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        token = os.environ.get("ANTHROPIC_AUTH_TOKEN") or load_claude_cli_token()
        if not token:
            raise AuthError(
                "No Anthropic credentials found. Set ANTHROPIC_API_KEY, sign in with "
                "Claude Code (`claude login`), or set ANTHROPIC_AUTH_TOKEN."
            )
        kwargs["auth_token"] = token

    # Imported here because the SDK takes over half a second to load, and most
    # commands import this module without calling a model.
    import anthropic

    return anthropic.Anthropic(**kwargs)


def anthropic_credential_source() -> str | None:
    """Return a short label for the active Anthropic credential, or None."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "api_key"
    if os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return "auth_token"
    if _saved_oauth_token("anthropic") is not None:
        return "oauth_store"
    if load_claude_cli_token() is not None:
        return "claude_cli"
    return None


def resolve_openai_credentials() -> tuple[str, str]:
    """Resolve the base URL and API key for OpenAI / Ollama compatible calls.

    Raises :class:`AuthError` when no usable credential is found.

    Returns:
        (base_url, api_key)

    Resolves base_url to:
    1. OPENAI_BASE_URL or OPENAI_API_BASE if set (with OPENAI_API_KEY or ``"nokey"``;
       never sends Codex or OpenAI OAuth tokens to arbitrary custom servers).
    2. OLLAMA_HOST + ``"/v1"`` if OLLAMA_HOST is set (with OPENAI_API_KEY or ``"nokey"``).
    3. Otherwise ``"https://api.openai.com/v1"`` using OPENAI_API_KEY, a saved
       ``openai`` credential in ``~/.sakthai/oauth.json``, or a Codex API key.
    """
    from .config import ollama_host, openai_api_base

    if not openai_credential_source():
        raise AuthError(
            "No OpenAI credentials found. Please set OPENAI_API_KEY, "
            "OPENAI_BASE_URL, or OLLAMA_HOST, or run `sak login openai --token <key>`."
        )

    api_base = openai_api_base()
    if api_base:
        return api_base, os.environ.get("OPENAI_API_KEY") or "nokey"

    if os.environ.get("OLLAMA_HOST"):
        return f"{ollama_host()}/v1", os.environ.get("OPENAI_API_KEY") or "nokey"

    codex_api_key = load_codex_cli_token() if codex_auth_mode() == "api_key" else None
    api_key = (
        os.environ.get("OPENAI_API_KEY") or _saved_oauth_token("openai") or codex_api_key or "nokey"
    )
    return "https://api.openai.com/v1", api_key


def openai_credential_source() -> str | None:
    """Return a short label for the active OpenAI/Ollama credential, or None."""
    if os.environ.get("OPENAI_API_KEY"):
        return "openai_api_key"
    if _saved_oauth_token("openai") is not None:
        return "oauth_store"
    if os.environ.get("OPENAI_BASE_URL") or os.environ.get("OPENAI_API_BASE"):
        return "openai_api_base"
    if os.environ.get("OLLAMA_HOST"):
        return "ollama_host"
    if codex_auth_mode() == "api_key" and load_codex_cli_token() is not None:
        return "codex_cli"
    return None


def codex_auth_mode() -> str | None:
    """Return ``"chatgpt_oauth"`` or ``"api_key"`` for active Codex credentials, or None."""
    if _saved_oauth_token("codex") is not None:
        entry = _saved_oauth_entry("codex") or {}
        if entry.get("auth_type") in ("api_key", "token") and not entry.get("account_id"):
            return "api_key"
        return "chatgpt_oauth"
    record = _read_codex_cli_file_record()
    if record is not None:
        return str(record["auth_type"])
    if os.environ.get("OPENAI_API_KEY"):
        return "api_key"
    return None


def codex_credential_source() -> str | None:
    """Return a short label for the active Codex credential, or None."""
    if load_codex_cli_token() is not None:
        return "codex_cli"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai_api_key"
    return None


def resolve_codex_credentials() -> tuple[str, str]:
    """Resolve the base URL and token for OpenAI Codex calls."""
    from .config import openai_api_base

    token = load_codex_cli_token() or os.environ.get("OPENAI_API_KEY")
    if not token:
        raise AuthError(
            "No Codex credentials found. Run `sak login codex` (or `codex login`), "
            "or set OPENAI_API_KEY."
        )
    mode = codex_auth_mode()
    if mode == "chatgpt_oauth":
        api_base = os.environ.get("CODEX_API_BASE") or CODEX_CHATGPT_API_BASE
    else:
        api_base = (
            os.environ.get("CODEX_API_BASE") or openai_api_base() or "https://api.openai.com/v1"
        )
    return api_base.rstrip("/"), token


def opencode_credential_source() -> str | None:
    """Return a short label for the active OpenCode credential, or None."""
    if os.environ.get("OPENCODE_API_KEY"):
        return "opencode_api_key"
    if load_opencode_cli_token() is not None:
        return "opencode_cli"
    return None


def resolve_opencode_credentials() -> tuple[str, str]:
    """Resolve the base URL and token for OpenCode Zen/Go calls."""
    from .config import opencode_api_base

    token = os.environ.get("OPENCODE_API_KEY") or load_opencode_cli_token()
    if not token:
        raise AuthError(
            "No OpenCode credentials found. Run `sak login opencode` (or `opencode auth login`), "
            "or set OPENCODE_API_KEY."
        )
    register_secret(token)
    # A saved login's URL belongs to the saved token, never to an OPENCODE_API_KEY.
    if os.environ.get("SAKTHAI_OPENCODE_API_BASE") or os.environ.get("OPENCODE_API_KEY"):
        api_base = opencode_api_base()
    else:
        entry = _saved_oauth_entry("opencode")
        saved_base = entry.get("base_url") if entry else None
        if isinstance(saved_base, str) and saved_base.strip().startswith(("http://", "https://")):
            api_base = saved_base.strip().rstrip("/")
        else:
            api_base = opencode_api_base()
    return api_base, token


def resolve_ollama_credentials() -> tuple[str, str]:
    """Resolve the base URL and API key for a local Ollama instance.

    Returns ``(base_url, api_key)`` where ``base_url`` is ``ollama_host()`` with a
    ``/v1`` suffix (default ``http://127.0.0.1:11434/v1``) and ``api_key`` is
    ``OLLAMA_API_KEY`` or ``"nokey"`` — local Ollama ignores the key and we never
    forward ``OPENAI_API_KEY`` to an Ollama endpoint.
    """
    from .config import ollama_host

    api_key = os.environ.get("OLLAMA_API_KEY") or "nokey"
    return f"{ollama_host()}/v1", api_key


def resolve_local_credentials() -> tuple[str, str]:
    """Resolve the base URL and API key for a custom local OpenAI-compatible model.

    A "local" endpoint is any self-hosted OpenAI-compatible server addressed via
    ``OPENAI_BASE_URL`` / ``OPENAI_API_BASE``. This reuses the OpenAI resolver but
    requires an explicit base URL, so it never silently targets the public OpenAI
    API. Raises :class:`AuthError` when no base URL is configured.
    """
    from .config import openai_api_base

    if not openai_api_base():
        raise AuthError(
            "No local model endpoint configured. Set OPENAI_BASE_URL "
            "(or OPENAI_API_BASE) to your local OpenAI-compatible server."
        )
    return resolve_openai_credentials()


def _origin(url: str) -> tuple[str, str, int] | None:
    """Return ``(scheme, host, effective port)`` for an http(s) URL, or None."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    default_port = {"https": 443, "http": 80}.get(scheme)
    try:
        port = parts.port
    except ValueError:
        return None
    if default_port is None or not parts.hostname:
        return None
    return scheme, parts.hostname, port or default_port


def _same_origin(url_a: str, url_b: str) -> bool:
    origin_a = _origin(url_a)
    return origin_a is not None and origin_a == _origin(url_b)


def resolve_gateway_credentials() -> tuple[str, str]:
    """Resolve the base URL and API key for an OpenAI-compatible AI gateway.

    Returns:
        (base_url, api_key)

    A "gateway" is any OpenAI-compatible HTTP endpoint that fronts one or more
    upstream models — OpenRouter, LiteLLM, the Vercel AI Gateway, Cloudflare AI
    Gateway, and so on. It is configured independently of the ``OPENAI_*`` and
    ``OLLAMA_*`` variables so a gateway and a direct OpenAI key can coexist
    without one shadowing the other.

    Resolves base_url from ``SAKTHAI_GATEWAY_URL`` (or saved OpenRouter OAuth) and
    api_key from ``SAKTHAI_GATEWAY_API_KEY`` (or saved OpenRouter OAuth when the
    configured URL shares its origin), falling back to ``"nokey"`` for keyless
    gateways. Raises :class:`AuthError` when no gateway URL is configured.
    """
    from .config import gateway_base_url

    base_url = gateway_base_url()
    if not base_url:
        entry = _saved_oauth_entry("gateway")
        if entry is not None:
            saved_url = str(entry.get("base_url") or "https://openrouter.ai/api/v1")
            return saved_url.rstrip("/"), str(entry["access_token"])
        raise AuthError(
            "No AI gateway configured. Set SAKTHAI_GATEWAY_URL to an "
            "OpenAI-compatible gateway endpoint (e.g. https://openrouter.ai/api/v1) "
            "or run `sak login openrouter`."
        )
    env_key = (
        os.environ.get("SAKTHAI_GATEWAY_API_KEY")
        or os.environ.get("SAKTHAI_GATEWAY_TOKEN")
        or os.environ.get("SAKTHAI_GATEWAY_BEARER_TOKEN")
    )
    if env_key:
        return base_url.rstrip("/"), env_key
    entry = _saved_oauth_entry("gateway")
    if entry is not None:
        saved_url = str(entry.get("base_url") or "https://openrouter.ai/api/v1")
        if _same_origin(base_url, saved_url):
            return base_url.rstrip("/"), str(entry["access_token"])
    return base_url.rstrip("/"), "nokey"


def resolve_huggingface_credentials() -> tuple[str, str]:
    """Resolve the base URL and API key for the Hugging Face Inference Providers router.

    Returns:
        (base_url, api_key)

    The router (https://router.huggingface.co/v1, overridable via
    ``SAKTHAI_HF_API_BASE``) is OpenAI-compatible, so it reuses the same
    ``call_openai_compat`` request path as the ``openai``/``ollama``/``gateway``
    providers. Unlike Ollama, the router requires authentication, so this raises
    :class:`AuthError` when neither ``HF_TOKEN`` nor a CLI login is found.
    """
    from .config import huggingface_api_base

    token = os.environ.get("HF_TOKEN") or load_hf_cli_token()
    if not token:
        raise AuthError(
            "No Hugging Face credentials found. Set HF_TOKEN to a Hugging Face "
            "access token (https://huggingface.co/settings/tokens) or run `sak login huggingface`."
        )
    return huggingface_api_base(), token


def huggingface_credential_source() -> str | None:
    """Return a short label for the active Hugging Face credential, or None."""
    if os.environ.get("HF_TOKEN"):
        return "hf_token"
    if load_hf_cli_token() is not None:
        return "hf_cli"
    return None


def local_credential_source() -> str | None:
    """Return a label for a distinct local-model credential, or None.

    Reserved for a future dedicated local-model config surface. It returns None
    today so the ``local`` provider is reachable only when selected explicitly
    (``provider="local"`` or a ``local/…`` model name) and never shadows the
    ``openai`` credential auto-detection.
    """
    return None


def gateway_credential_source() -> str | None:
    """Return a short label for the active AI gateway config, or None."""
    if os.environ.get("SAKTHAI_GATEWAY_URL"):
        return "gateway_url"
    if _saved_oauth_entry("gateway") is not None:
        return "openrouter_oauth"
    return None


def get_credential_source(provider: str) -> str | None:
    """Return a short label for the active credential for the given provider."""
    canonical = normalize_provider(provider)
    if canonical == "google":
        return gemini_credential_source()
    if canonical == "openai":
        return openai_credential_source()
    if canonical == "codex":
        return codex_credential_source()
    if canonical == "opencode":
        return opencode_credential_source()
    if canonical == "ollama":
        # Ollama takes no key, and resolve_ollama_credentials() falls back to the
        # default local host, so there is always something to connect to.
        return "ollama_host" if os.environ.get("OLLAMA_HOST") else "ollama_default"
    if canonical == "gateway":
        return gateway_credential_source()
    if canonical == "huggingface":
        return huggingface_credential_source()
    if canonical == "anthropic":
        return anthropic_credential_source()
    if canonical == "copilot":
        return "copilot_cli" if load_copilot_cli_token() is not None else None
    return None
