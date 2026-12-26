"""OAuth credential storage, PKCE/device flows, and multi-CLI login orchestration.

Keeps interactive browser/device flows and subprocess CLI delegation separate
from :mod:`sakthai.auth` (which handles non-interactive credential resolution).
Saved OAuth credentials live in ``~/.sakthai/oauth.json`` (mode ``0600``).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import http.server
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from . import config, user_config
from .auth import (
    _OPENCODE_DEFAULT_KEYS,
    CODEX_CHATGPT_API_BASE,
    OPENCODE_GO_API_BASE,
    OPENCODE_ZEN_API_BASE,
    PROVIDER_ALIASES,
    AuthError,
    _claude_dir,
    _codex_dir,
    _expired,
    _extract_opencode_entry_token,
    _gemini_dir,
    _opencode_dir,
    _read_codex_cli_file_record,
    _read_copilot_cli_file_token,
    _read_hf_cli_file_token,
    _read_json,
    get_credential_source,
    normalize_provider,
)

__all__ = [
    "OAUTH_PROVIDERS",
    "OAuthProviderSpec",
    "PROVIDER_ALIASES",
    "all_provider_auth_statuses",
    "clear_oauth_store",
    "describe_saved_login",
    "generate_pkce_pair",
    "get_saved_oauth_entry",
    "has_saved_login",
    "import_cli_credentials",
    "load_oauth_store",
    "load_saved_oauth_token",
    "login_provider",
    "normalize_provider",
    "oauth_store_path",
    "refresh_oauth_token",
    "remove_oauth_credential",
    "run_cli_oauth_login",
    "run_device_code_oauth_flow",
    "run_pkce_oauth_flow",
    "save_oauth_credential",
]

_KNOWN_LOGIN_SOURCES: dict[str, str] = {
    "oauth": "oauth",
    "oauth_pkce": "oauth_pkce",
    "oauth_device": "oauth_device",
    "oauth_refresh": "oauth_refresh",
    "manual_token": "manual_token",  # nosec B105 — metadata label
    "openrouter_oauth": "openrouter_oauth",
    "anthropic_cli": "anthropic_cli",
    "google_cli": "google_cli",
    "codex_cli": "codex_cli",
    "openai_cli": "openai_cli",
    "opencode_cli": "opencode_cli",
    "huggingface_cli": "huggingface_cli",
    "copilot_cli": "copilot_cli",
    "gh_cli": "gh_cli",
    "oauth_store": "oauth_store",
}

_KNOWN_LOGIN_MODES: dict[str, str] = {
    "oauth": "oauth",
    "oauth_pkce": "oauth_pkce",
    "oauth_device": "oauth_device",
    "token": "token",  # nosec B105 — metadata label
    "api_key": "api_key",
    "chatgpt_oauth": "chatgpt_oauth",
}

_KNOWN_BASE_URLS: dict[str, str] = {
    CODEX_CHATGPT_API_BASE: CODEX_CHATGPT_API_BASE,
    "https://api.openai.com/v1": "https://api.openai.com/v1",
    OPENCODE_GO_API_BASE: OPENCODE_GO_API_BASE,
    OPENCODE_ZEN_API_BASE: OPENCODE_ZEN_API_BASE,
    "https://router.huggingface.co/v1": "https://router.huggingface.co/v1",
    "https://openrouter.ai/api/v1": "https://openrouter.ai/api/v1",
}


@dataclass(frozen=True)
class OAuthProviderSpec:
    """Metadata describing how Sak authenticates against one provider."""

    name: str
    label: str
    aliases: tuple[str, ...]
    cli_bin: str | None
    cli_login_cmd: tuple[str, ...] | None
    cli_alt_bins: tuple[str, ...] = ()
    default_base_url: str | None = None
    supports_pkce: bool = False
    supports_device: bool = False
    authorize_url: str | None = None
    token_url: str | None = None
    device_url: str | None = None
    client_id: str | None = None
    scopes: str | None = None
    env_hint: str = ""


_PROVIDER_CATALOG: dict[str, OAuthProviderSpec] = {
    "anthropic": OAuthProviderSpec(
        name="anthropic",
        label="Claude (Anthropic)",
        aliases=("claude",),
        cli_bin="claude",
        cli_login_cmd=("claude", "login"),
        env_hint="ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / CLAUDE_CODE_OAUTH_TOKEN",
    ),
    "google": OAuthProviderSpec(
        name="google",
        label="Gemini (Google / Antigravity)",
        aliases=("gemini",),
        cli_bin="gemini",
        cli_login_cmd=("gemini", "auth", "login"),
        env_hint="GEMINI_API_KEY / GOOGLE_API_KEY",
    ),
    "codex": OAuthProviderSpec(
        name="codex",
        label="OpenAI Codex (ChatGPT OAuth)",
        aliases=("openai-codex",),
        cli_bin="codex",
        cli_login_cmd=("codex", "login"),
        default_base_url="https://api.openai.com/v1",
        supports_device=True,
        env_hint="OPENAI_API_KEY",
    ),
    "opencode": OAuthProviderSpec(
        name="opencode",
        label="OpenCode (Zen / Go)",
        aliases=("opencode-go", "opencode-zen"),
        cli_bin="opencode",
        cli_login_cmd=("opencode", "auth", "login"),
        default_base_url=OPENCODE_GO_API_BASE,
        env_hint="OPENCODE_API_KEY",
    ),
    "huggingface": OAuthProviderSpec(
        name="huggingface",
        label="Hugging Face",
        aliases=("hf",),
        cli_bin="hf",
        cli_alt_bins=("huggingface-cli",),
        cli_login_cmd=("hf", "auth", "login"),
        default_base_url="https://router.huggingface.co/v1",
        env_hint="HF_TOKEN",
    ),
    "gateway": OAuthProviderSpec(
        name="gateway",
        label="OpenRouter / AI Gateway",
        aliases=("openrouter",),
        cli_bin=None,
        cli_login_cmd=None,
        default_base_url="https://openrouter.ai/api/v1",
        supports_pkce=True,
        authorize_url="https://openrouter.ai/auth",
        token_url="https://openrouter.ai/api/v1/auth/keys",  # nosec B106 — public OAuth endpoint URL
        env_hint="SAKTHAI_GATEWAY_URL / SAKTHAI_GATEWAY_API_KEY",
    ),
    "copilot": OAuthProviderSpec(
        name="copilot",
        label="GitHub Copilot",
        aliases=("github-copilot",),
        cli_bin="gh",
        cli_login_cmd=("gh", "auth", "login"),
        env_hint="GITHUB_TOKEN",
    ),
    "openai": OAuthProviderSpec(
        name="openai",
        label="OpenAI API",
        aliases=(),
        cli_bin=None,
        cli_login_cmd=None,
        default_base_url="https://api.openai.com/v1",
        env_hint="OPENAI_API_KEY",
    ),
}

OAUTH_PROVIDERS = _PROVIDER_CATALOG


def oauth_store_path() -> Path:
    """Return the path to Sak's private OAuth credential store (``~/.sakthai/oauth.json``)."""
    return config.sakthai_home() / "oauth.json"


def load_oauth_store() -> dict[str, dict[str, Any]]:
    """Read the OAuth credential store, returning ``{}`` when absent or unreadable."""
    data = _read_json(oauth_store_path())
    if not data:
        return {}
    return {str(k): dict(v) for k, v in data.items() if isinstance(k, str) and isinstance(v, dict)}


def save_oauth_credential(
    provider: str,
    token: str,
    *,
    refresh_token: str | None = None,
    expires_at: int | None = None,
    account_id: str | None = None,
    base_url: str | None = None,
    auth_type: str = "oauth",
    source: str = "oauth",
) -> Path:
    """Atomically store an OAuth credential in ``~/.sakthai/oauth.json`` with mode ``0600``."""
    clean_token = token.strip()
    if not clean_token:
        raise AuthError("Cannot save an empty OAuth token.")

    canonical = normalize_provider(provider)
    store = load_oauth_store()
    entry: dict[str, Any] = {
        "access_token": clean_token,
        "auth_type": auth_type,
        "source": source,
        "updated_at": int(time.time()),
    }
    if refresh_token and refresh_token.strip():
        clean_refresh = refresh_token.strip()
        entry["refresh_token"] = clean_refresh
        config.register_secret(clean_refresh)
    if expires_at is not None:
        entry["expires_at"] = int(expires_at)
    if account_id and account_id.strip():
        entry["account_id"] = account_id.strip()
    if base_url and base_url.strip():
        entry["base_url"] = base_url.strip().rstrip("/")

    store[canonical] = entry
    config.register_secret(clean_token)
    path = oauth_store_path()
    user_config._write_private(path, json.dumps(store, indent=2, sort_keys=True) + "\n")
    return path


def remove_oauth_credential(provider: str) -> bool:
    """Remove ``provider`` from ``~/.sakthai/oauth.json``. Returns True if removed."""
    canonical = normalize_provider(provider)
    store = load_oauth_store()
    if canonical not in store:
        return False
    store.pop(canonical)
    path = oauth_store_path()
    if store:
        user_config._write_private(path, json.dumps(store, indent=2, sort_keys=True) + "\n")
    else:
        path.unlink(missing_ok=True)
    return True


def clear_oauth_store() -> int:
    """Remove all saved OAuth credentials and return the number cleared."""
    store = load_oauth_store()
    count = len(store)
    oauth_store_path().unlink(missing_ok=True)
    return count


def get_saved_oauth_entry(provider: str) -> dict[str, Any] | None:
    """Return the non-expired saved OAuth entry for ``provider``, or ``None``."""
    canonical = normalize_provider(provider)
    entry = load_oauth_store().get(canonical)
    if not entry:
        return None
    token = entry.get("access_token")
    if not isinstance(token, str) or not token.strip():
        return None
    if _expired(entry.get("expires_at", 0)):
        return None
    config.register_secret(token)
    refresh = entry.get("refresh_token")
    if isinstance(refresh, str) and refresh.strip():
        config.register_secret(refresh)
    return entry


def load_saved_oauth_token(provider: str) -> str | None:
    """Return the saved OAuth access token for ``provider``, or ``None``."""
    entry = get_saved_oauth_entry(provider)
    if not entry:
        return None
    token = entry.get("access_token")
    return str(token) if isinstance(token, str) and token else None


def generate_pkce_pair() -> tuple[str, str]:
    """Return ``(code_verifier, code_challenge)`` using RFC 7636 S256."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _expiry_ms_from_payload(payload: dict[str, Any]) -> int | None:
    expires_in = payload.get("expires_in")
    if expires_in is None:
        return None
    try:
        secs = float(expires_in)
    except (TypeError, ValueError):
        return None
    if secs <= 0:
        return None
    return int((time.time() + secs) * 1000)


def run_pkce_oauth_flow(
    *,
    authorize_url: str,
    token_url: str,
    client_id: str | None = None,
    scopes: str | None = None,
    port: int = 0,
    timeout: float = 120.0,
    open_browser: bool = True,
    exchange_format: str = "oauth",
    on_url: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run an OAuth 2.0 PKCE browser authorization flow via a localhost callback server."""
    verifier, challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(24)
    done = threading.Event()
    callback_data: dict[str, str | None] = {}

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path not in ("/callback", "/auth/callback", "/"):
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            if "error" in qs:
                callback_data["error"] = qs["error"][0]
                callback_data["error_description"] = qs.get("error_description", [""])[0]
                body = b"<html><body><h2>Authorization failed</h2><p>You may close this window.</p></body></html>"
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                done.set()
                return
            if "code" in qs:
                callback_data["code"] = qs["code"][0]
                callback_data["state"] = qs["state"][0] if "state" in qs else None
                body = (
                    b"<html><body><h2>Sak authentication complete</h2>"
                    b"<p>You can close this window and return to your terminal.</p></body></html>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                done.set()
                return
            self.send_response(400)
            self.end_headers()

    server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
    actual_port = server.server_address[1]
    callback_path = "/auth/callback" if port == 1455 else "/callback"
    redirect_uri = f"http://127.0.0.1:{actual_port}{callback_path}"

    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        if exchange_format == "openrouter":
            params: dict[str, str] = {
                "callback_url": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
            }
        else:
            params = {
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
            }
            if client_id:
                params["client_id"] = client_id
            if scopes:
                params["scope"] = scopes

        sep = "&" if "?" in authorize_url else "?"
        full_url = f"{authorize_url}{sep}{urllib.parse.urlencode(params)}"
        if on_url is not None:
            on_url(full_url)
        if open_browser:
            with contextlib.suppress(Exception):
                webbrowser.open(full_url)

        if not done.wait(timeout=timeout):
            raise AuthError(f"OAuth browser login timed out after {timeout:.0f}s.")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    if callback_data.get("error"):
        desc = callback_data.get("error_description") or callback_data["error"]
        raise AuthError(f"OAuth authorization error: {desc}")

    returned_state = callback_data.get("state")
    if returned_state is None:
        state_ok = exchange_format == "openrouter"
    else:
        state_ok = secrets.compare_digest(returned_state.encode("utf-8"), state.encode("utf-8"))
    if not state_ok:
        raise AuthError("OAuth state mismatch; authorization aborted.")

    code = callback_data.get("code")
    if not code:
        raise AuthError("OAuth callback did not return an authorization code.")

    try:
        if exchange_format == "openrouter":
            resp = httpx.post(
                token_url,
                json={
                    "code": code,
                    "code_verifier": verifier,
                    "code_challenge_method": "S256",
                },
                headers={"Accept": "application/json"},
                timeout=30.0,
            )
        else:
            form: dict[str, str] = {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            }
            if client_id:
                form["client_id"] = client_id
            resp = httpx.post(
                token_url,
                data=form,
                headers={"Accept": "application/json"},
                timeout=30.0,
            )
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AuthError(f"OAuth token exchange failed: {exc}") from exc

    if not isinstance(payload, dict):
        raise AuthError("OAuth token endpoint returned an invalid JSON payload.")

    access_token = (
        payload.get("key") if exchange_format == "openrouter" else payload.get("access_token")
    )
    if not access_token:
        access_token = payload.get("access_token") or payload.get("key")
    if not isinstance(access_token, str) or not access_token.strip():
        raise AuthError("OAuth token response did not include an access token.")

    config.register_secret(access_token)
    result: dict[str, Any] = {"access_token": access_token.strip()}
    if isinstance(payload.get("refresh_token"), str) and payload["refresh_token"].strip():
        result["refresh_token"] = payload["refresh_token"].strip()
        config.register_secret(result["refresh_token"])
    expires_at = _expiry_ms_from_payload(payload)
    if expires_at is not None:
        result["expires_at"] = expires_at
    return result


def run_device_code_oauth_flow(
    *,
    device_url: str,
    token_url: str,
    client_id: str,
    scopes: str = "openid profile",
    timeout: float = 300.0,
    poll_interval: float | None = None,
    open_browser: bool = True,
    on_user_code: Callable[[str, str], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run an RFC 8628 OAuth 2.0 Device Authorization Grant flow."""
    try:
        device_resp = httpx.post(
            device_url,
            data={"client_id": client_id, "scope": scopes},
            headers={"Accept": "application/json"},
            timeout=30.0,
        )
        device_resp.raise_for_status()
        device_payload = device_resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AuthError(f"Device OAuth initiation failed: {exc}") from exc

    if not isinstance(device_payload, dict) or not device_payload.get("device_code"):
        raise AuthError("Device authorization response did not include a device_code.")

    device_code = str(device_payload["device_code"])
    user_code = str(device_payload.get("user_code") or "")
    verification_uri = str(
        device_payload.get("verification_uri_complete")
        or device_payload.get("verification_uri")
        or device_payload.get("verification_url")
        or ""
    )
    interval = float(
        poll_interval if poll_interval is not None else device_payload.get("interval", 5)
    )
    if interval <= 0:
        interval = 5.0
    try:
        expires_in = float(device_payload.get("expires_in", timeout))
    except (TypeError, ValueError):
        expires_in = timeout
    deadline = time.monotonic() + min(timeout, expires_in)

    if on_user_code is not None:
        on_user_code(verification_uri, user_code)
    if open_browser and verification_uri:
        parsed_uri = urllib.parse.urlparse(verification_uri)
        if parsed_uri.scheme in ("https", "http"):
            with contextlib.suppress(Exception):
                webbrowser.open(verification_uri)

    while time.monotonic() < deadline:
        sleep_fn(interval)
        try:
            token_resp = httpx.post(
                token_url,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "device_code": device_code,
                    "client_id": client_id,
                },
                headers={"Accept": "application/json"},
                timeout=30.0,
            )
            payload = token_resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AuthError(f"Device OAuth polling failed: {exc}") from exc

        if not isinstance(payload, dict):
            raise AuthError("Device OAuth token endpoint returned invalid JSON.")

        access_token = payload.get("access_token")
        if token_resp.status_code == 200 and isinstance(access_token, str) and access_token.strip():
            config.register_secret(access_token)
            result: dict[str, Any] = {"access_token": access_token.strip()}
            if isinstance(payload.get("refresh_token"), str) and payload["refresh_token"].strip():
                result["refresh_token"] = payload["refresh_token"].strip()
                config.register_secret(result["refresh_token"])
            expires_at = _expiry_ms_from_payload(payload)
            if expires_at is not None:
                result["expires_at"] = expires_at
            return result

        err = str(payload.get("error") or "")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5.0
            continue
        if err == "expired_token":
            raise AuthError("Device authorization code expired.")
        if err == "access_denied":
            raise AuthError("Device authorization was denied by user.")
        desc = payload.get("error_description") or err or f"HTTP {token_resp.status_code}"
        raise AuthError(f"Device OAuth failed: {desc}")

    raise AuthError("Device OAuth login timed out waiting for user authorization.")


def _find_cli_refresh_token(canonical: str) -> str | None:
    if canonical == "anthropic":
        data = _read_json(_claude_dir() / ".credentials.json") or {}
        oauth = data.get("claudeAiOauth") or {}
        rt = oauth.get("refreshToken") if isinstance(oauth, dict) else None
        return str(rt) if isinstance(rt, str) and rt.strip() else None
    if canonical == "google":
        data = _read_json(_gemini_dir() / "oauth_creds.json") or {}
        rt = data.get("refresh_token")
        return str(rt) if isinstance(rt, str) and rt.strip() else None
    if canonical in ("codex", "openai"):
        data = _read_json(_codex_dir() / "auth.json") or {}
        tokens = data.get("tokens")
        rt = tokens.get("refresh_token") if isinstance(tokens, dict) else data.get("refresh_token")
        return str(rt) if isinstance(rt, str) and rt.strip() else None
    if canonical == "opencode":
        data = _read_json(_opencode_dir() / "auth.json") or {}
        for key in _OPENCODE_DEFAULT_KEYS:
            entry = data.get(key)
            if (
                isinstance(entry, dict)
                and isinstance(entry.get("refresh"), str)
                and entry["refresh"]
            ):
                return str(entry["refresh"])
    return None


def refresh_oauth_token(
    provider: str,
    *,
    token_url: str,
    client_id: str | None = None,
) -> dict[str, Any]:
    """Refresh an OAuth access token using the saved ``refresh_token`` for ``provider``."""
    canonical = normalize_provider(provider)
    stored = load_oauth_store().get(canonical) or {}
    refresh_token = stored.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token.strip():
        refresh_token = _find_cli_refresh_token(canonical)
    if not refresh_token:
        raise AuthError(f"No refresh_token found for provider {canonical!r}.")

    form: dict[str, str] = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token.strip(),
    }
    if client_id:
        form["client_id"] = client_id

    try:
        resp = httpx.post(
            token_url,
            data=form,
            headers={"Accept": "application/json"},
            timeout=30.0,
        )
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AuthError(f"OAuth token refresh failed for {canonical}: {exc}") from exc

    if not isinstance(payload, dict):
        raise AuthError(f"OAuth refresh endpoint returned invalid JSON for {canonical}.")
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise AuthError(f"OAuth refresh response for {canonical} omitted access_token.")

    new_refresh = payload.get("refresh_token")
    effective_refresh = (
        str(new_refresh).strip()
        if isinstance(new_refresh, str) and new_refresh.strip()
        else refresh_token.strip()
    )
    expires_at = _expiry_ms_from_payload(payload)
    save_oauth_credential(
        canonical,
        access_token.strip(),
        refresh_token=effective_refresh,
        expires_at=expires_at,
        account_id=stored.get("account_id") if isinstance(stored.get("account_id"), str) else None,
        base_url=stored.get("base_url") if isinstance(stored.get("base_url"), str) else None,
        auth_type="oauth",
        source="oauth_refresh",
    )
    entry = get_saved_oauth_entry(canonical)
    if entry is None:  # pragma: no cover — saved unconditionally above
        raise AuthError(f"Refreshed token for {canonical} could not be reloaded.")
    return entry


def has_saved_login(provider: str) -> bool:
    """Return True when ``provider`` has a non-expired entry in ``~/.sakthai/oauth.json``."""
    canonical = normalize_provider(provider)
    data = _read_json(config.sakthai_home() / "oauth.json")
    if not data:
        return False
    entry = data.get(canonical)
    if not isinstance(entry, dict):
        return False
    raw = entry.get("access_token")
    if not isinstance(raw, str) or not raw.strip():
        return False
    return not _expired(entry.get("expires_at", 0))


def describe_saved_login(provider: str) -> dict[str, Any]:
    """Return non-secret metadata for a saved login without touching token values."""
    canonical = normalize_provider(provider)
    data = _read_json(config.sakthai_home() / "oauth.json")
    entry = data.get(canonical) if isinstance(data, dict) else None
    if not isinstance(entry, dict):
        return {
            "provider": canonical,
            "authenticated": False,
            "source": None,
            "auth_type": None,
            "base_url": None,
            "has_account_id": False,
            "updated_at": None,
        }
    raw_source = str(entry.get("source") or "oauth")
    raw_mode = str(entry.get("auth_type") or "oauth")
    raw_url = entry.get("base_url")
    safe_url = _KNOWN_BASE_URLS.get(raw_url.strip()) if isinstance(raw_url, str) else None
    raw_acct = entry.get("account_id")
    has_account_id = isinstance(raw_acct, str) and bool(raw_acct.strip())
    raw_updated = entry.get("updated_at")
    updated_at = int(raw_updated) if isinstance(raw_updated, (int, float)) else None
    return {
        "provider": canonical,
        "authenticated": True,
        "source": _KNOWN_LOGIN_SOURCES.get(raw_source, "oauth"),
        "auth_type": _KNOWN_LOGIN_MODES.get(raw_mode, "oauth"),
        "base_url": safe_url,
        "has_account_id": has_account_id,
        "updated_at": updated_at,
    }


def _read_native_cli_record(
    canonical: str,
    *,
    preferred_alias: str | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any] | None:
    """Parse one atomic, non-expired credential record from external CLI storage."""
    if canonical == "anthropic":
        data = _read_json(_claude_dir() / ".credentials.json")
        if data:
            oauth = data.get("claudeAiOauth")
            if isinstance(oauth, dict):
                tok = oauth.get("accessToken")
                exp = oauth.get("expiresAt", 0)
                if isinstance(tok, str) and tok.strip() and not _expired(exp):
                    clean_tok = tok.strip()
                    config.register_secret(clean_tok)
                    rt = oauth.get("refreshToken")
                    clean_rt = rt.strip() if isinstance(rt, str) and rt.strip() else None
                    if clean_rt:
                        config.register_secret(clean_rt)
                    return {
                        "access_token": clean_tok,
                        "refresh_token": clean_rt,
                        "expires_at": int(exp)
                        if isinstance(exp, (int, float)) and exp > 0
                        else None,
                        "auth_type": "oauth",
                        "source": "anthropic_cli",
                    }
        env_tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip()
        if env_tok:
            config.register_secret(env_tok)
            return {
                "access_token": env_tok,
                "auth_type": "oauth",
                "source": "anthropic_cli",
            }
        return None

    if canonical == "google":
        data = _read_json(_gemini_dir() / "oauth_creds.json")
        if data:
            tok = data.get("access_token")
            exp = data.get("expiry_date", 0)
            if isinstance(tok, str) and tok.strip() and not _expired(exp):
                clean_tok = tok.strip()
                config.register_secret(clean_tok)
                rt = data.get("refresh_token")
                clean_rt = rt.strip() if isinstance(rt, str) and rt.strip() else None
                if clean_rt:
                    config.register_secret(clean_rt)
                return {
                    "access_token": clean_tok,
                    "refresh_token": clean_rt,
                    "expires_at": int(exp) if isinstance(exp, (int, float)) and exp > 0 else None,
                    "auth_type": "oauth",
                    "source": "google_cli",
                }
        ag_data = _read_json(_gemini_dir() / "antigravity-cli" / "antigravity-oauth-token")
        if ag_data:
            token_info = ag_data.get("token")
            if isinstance(token_info, dict):
                tok = token_info.get("access_token")
                if isinstance(tok, str) and tok.strip():
                    expiry = token_info.get("expiry")
                    exp_ms: int | None = None
                    expired = False
                    if isinstance(expiry, str) and expiry.strip():
                        try:
                            dt = datetime.fromisoformat(expiry.strip())
                            expired = datetime.now(UTC) >= dt.astimezone(UTC)
                            exp_ms = int(dt.timestamp() * 1000)
                        except ValueError:
                            expired = False
                    if not expired:
                        clean_tok = tok.strip()
                        config.register_secret(clean_tok)
                        rt = token_info.get("refresh_token")
                        clean_rt = rt.strip() if isinstance(rt, str) and rt.strip() else None
                        if clean_rt:
                            config.register_secret(clean_rt)
                        return {
                            "access_token": clean_tok,
                            "refresh_token": clean_rt,
                            "expires_at": exp_ms,
                            "auth_type": "oauth",
                            "source": "google_cli",
                        }
        return None

    if canonical == "codex":
        rec = _read_codex_cli_file_record()
        if rec is None:
            return None
        rec["source"] = "codex_cli"
        rec["base_url"] = (
            CODEX_CHATGPT_API_BASE
            if rec.get("auth_type") == "chatgpt_oauth"
            else "https://api.openai.com/v1"
        )
        return rec

    if canonical == "openai":
        rec = _read_codex_cli_file_record()
        if rec is None or rec.get("auth_type") != "api_key":
            return None
        rec["source"] = "codex_cli"
        rec["base_url"] = "https://api.openai.com/v1"
        return rec

    if canonical == "opencode":
        data = _read_json(_opencode_dir() / "auth.json")
        if not data:
            return None
        # An explicit plan alias never falls back to the other plan's record.
        ordered_keys = {
            "opencode-zen": ("opencode-zen", "opencode"),
            "opencode-go": ("opencode-go", "opencode"),
        }.get(preferred_alias or "", _OPENCODE_DEFAULT_KEYS)
        for key in ordered_keys:
            entry = data.get(key)
            tok = _extract_opencode_entry_token(entry)
            if not tok:
                continue
            rt = entry.get("refresh") if isinstance(entry, dict) else None
            exp = (
                entry.get("expires") or entry.get("expiresAt") or entry.get("expires_at")
                if isinstance(entry, dict)
                else None
            )
            clean_rt = rt.strip() if isinstance(rt, str) and rt.strip() else None
            if clean_rt:
                config.register_secret(clean_rt)
            base_url = (
                OPENCODE_ZEN_API_BASE
                if key == "opencode-zen" or preferred_alias == "opencode-zen"
                else OPENCODE_GO_API_BASE
            )
            return {
                "access_token": tok,
                "refresh_token": clean_rt,
                "expires_at": int(exp) if isinstance(exp, (int, float)) and exp > 0 else None,
                "base_url": base_url,
                "auth_type": "oauth",
                "source": "opencode_cli",
            }
        return None

    if canonical == "huggingface":
        tok = _read_hf_cli_file_token()
        if not tok:
            return None
        return {
            "access_token": tok,
            "auth_type": "token",
            "source": "huggingface_cli",
        }

    if canonical == "copilot":
        tok = _read_copilot_cli_file_token()
        if tok:
            return {
                "access_token": tok,
                "auth_type": "oauth",
                "source": "copilot_cli",
            }
        gh_exe = shutil.which("gh")
        if gh_exe:
            try:
                proc = runner(
                    [gh_exe, "auth", "token"],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
            except TypeError:
                proc = runner(
                    [gh_exe, "auth", "token"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                proc = None
            if proc is not None and getattr(proc, "returncode", 1) == 0:
                gh_tok = str(getattr(proc, "stdout", "") or "").strip()
                if gh_tok:
                    config.register_secret(gh_tok)
                    return {
                        "access_token": gh_tok,
                        "auth_type": "oauth",
                        "source": "gh_cli",
                    }
        return None

    return None


def import_cli_credentials(
    provider: str,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any] | None:
    """Import an existing external CLI OAuth credential into ``~/.sakthai/oauth.json``."""
    raw_alias = provider.strip().lower()
    canonical = normalize_provider(provider)
    if canonical == "gateway":
        return get_saved_oauth_entry("gateway")

    record = _read_native_cli_record(canonical, preferred_alias=raw_alias, runner=runner)
    if not record:
        return None

    spec = _PROVIDER_CATALOG.get(canonical)
    base_url = record.get("base_url") or (spec.default_base_url if spec else None)
    save_oauth_credential(
        canonical,
        str(record["access_token"]),
        refresh_token=record.get("refresh_token"),
        expires_at=record.get("expires_at"),
        account_id=record.get("account_id"),
        base_url=base_url,
        auth_type=str(record.get("auth_type") or "oauth"),
        source=str(record.get("source") or f"{canonical}_cli"),
    )
    return get_saved_oauth_entry(canonical)


def _find_cli_executable(spec: OAuthProviderSpec) -> str | None:
    if not spec.cli_bin:
        return None
    for candidate in (spec.cli_bin, *spec.cli_alt_bins):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def run_cli_oauth_login(
    provider: str,
    *,
    device_auth: bool = False,
    stdout_to_stderr: bool = False,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Delegate OAuth login to the provider's official CLI and import the credential."""
    canonical = normalize_provider(provider)
    spec = _PROVIDER_CATALOG.get(canonical)
    if spec is None or not spec.cli_login_cmd or not spec.cli_bin:
        raise AuthError(f"Provider {canonical!r} does not have an external CLI login command.")

    exe = _find_cli_executable(spec)
    if not exe:
        raise AuthError(
            f"CLI `{spec.cli_bin}` not found on PATH. Install `{spec.cli_bin}` first or pass `--token`."
        )

    if canonical == "huggingface" and Path(exe).name.lower().startswith("huggingface-cli"):
        cmd = [exe, "login"]
    else:
        cmd = [exe, *spec.cli_login_cmd[1:]]
    if canonical == "codex" and device_auth:
        cmd.append("--device-auth")

    if stdout_to_stderr:
        proc = runner(cmd, check=False, stdout=sys.stderr)
    else:
        proc = runner(cmd, check=False)
    rc = getattr(proc, "returncode", 1)
    if rc != 0:
        raise AuthError(f"`{' '.join(cmd)}` failed with exit code {rc}.")

    imported = import_cli_credentials(provider, runner=runner)
    if not imported:
        raise AuthError(
            f"`{spec.cli_bin}` login completed, but no credentials were found for {canonical}."
        )
    return imported


def login_provider(
    provider: str,
    *,
    method: str = "auto",
    token: str | None = None,
    open_browser: bool = True,
    device_auth: bool = False,
    stdout_to_stderr: bool = False,
    on_info: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Authenticate to ``provider`` using OAuth, CLI delegation, or an explicit token."""
    raw_alias = provider.strip().lower()
    canonical = normalize_provider(provider)
    spec = _PROVIDER_CATALOG.get(canonical)
    if spec is None:
        supported = ", ".join(sorted(_PROVIDER_CATALOG))
        raise AuthError(f"Unsupported provider {provider!r}. Supported: {supported}.")

    resolved_base_url = (
        OPENCODE_ZEN_API_BASE if raw_alias == "opencode-zen" else spec.default_base_url
    )

    def _info(message: str) -> None:
        if on_info is not None:
            on_info(message)

    def _run_cli(prov: str, *, dev_flag: bool) -> dict[str, Any]:
        if stdout_to_stderr:
            return run_cli_oauth_login(prov, device_auth=dev_flag, stdout_to_stderr=True)
        return run_cli_oauth_login(prov, device_auth=dev_flag)

    if token is not None or method == "token":
        if not token or not token.strip():
            raise AuthError("No token supplied. Pass --token <value>.")
        save_oauth_credential(
            canonical,
            token.strip(),
            base_url=resolved_base_url,
            auth_type="token",
            source="manual_token",
        )
        saved = get_saved_oauth_entry(canonical)
        if saved is None:  # pragma: no cover — saved unconditionally above
            raise AuthError(f"Failed to save token for {canonical}.")
        _info(f"Saved token for {canonical} to {oauth_store_path()}.")
        return saved

    if method == "import":
        imported = import_cli_credentials(provider)
        if not imported:
            cli_hint = f"`{' '.join(spec.cli_login_cmd)}`" if spec.cli_login_cmd else spec.label
            raise AuthError(
                f"No existing CLI credentials found for {canonical}. Run {cli_hint} or use `--method cli`."
            )
        _info(f"Imported {canonical} credentials into {oauth_store_path()}.")
        return imported

    if method == "cli":
        return _run_cli(provider, dev_flag=device_auth)

    if method == "pkce" or (method == "auto" and canonical == "gateway"):
        if not spec.supports_pkce or not spec.authorize_url or not spec.token_url:
            raise AuthError(
                f"PKCE browser OAuth is not directly supported for {canonical}; use `--method cli` or `--token`."
            )
        exchange_format = "openrouter" if canonical == "gateway" else "oauth"
        res = run_pkce_oauth_flow(
            authorize_url=spec.authorize_url,
            token_url=spec.token_url,
            client_id=spec.client_id,
            scopes=spec.scopes,
            open_browser=open_browser,
            exchange_format=exchange_format,
            on_url=lambda url: _info(f"Open this URL in your browser to sign in: {url}"),
        )
        save_oauth_credential(
            canonical,
            res["access_token"],
            refresh_token=res.get("refresh_token"),
            expires_at=res.get("expires_at"),
            base_url=resolved_base_url,
            auth_type="oauth_pkce",
            source="openrouter_oauth" if canonical == "gateway" else "oauth_pkce",
        )
        saved = get_saved_oauth_entry(canonical)
        if saved is None:  # pragma: no cover — saved unconditionally above
            raise AuthError(f"Failed to store PKCE credential for {canonical}.")
        return saved

    if method == "device":
        if canonical == "codex":
            return _run_cli("codex", dev_flag=True)
        if spec.supports_device and spec.device_url and spec.token_url and spec.client_id:
            res = run_device_code_oauth_flow(
                device_url=spec.device_url,
                token_url=spec.token_url,
                client_id=spec.client_id,
                scopes=spec.scopes or "openid profile",
                open_browser=open_browser,
                on_user_code=lambda uri, code: _info(f"Visit {uri} and enter code: {code}"),
            )
            save_oauth_credential(
                canonical,
                res["access_token"],
                refresh_token=res.get("refresh_token"),
                expires_at=res.get("expires_at"),
                base_url=resolved_base_url,
                auth_type="oauth_device",
                source="oauth_device",
            )
            saved = get_saved_oauth_entry(canonical)
            if saved is None:  # pragma: no cover — saved unconditionally above
                raise AuthError(f"Failed to store device credential for {canonical}.")
            return saved
        raise AuthError(
            f"Device-code OAuth is not configured for {canonical}; use `--method cli` or `--token`."
        )

    # method == "auto"
    imported = import_cli_credentials(provider)
    if imported:
        _info(f"Imported existing {canonical} CLI credentials into {oauth_store_path()}.")
        return imported

    existing_saved = get_saved_oauth_entry(canonical)
    if existing_saved is not None:
        _info(f"Using existing saved {canonical} credentials in {oauth_store_path()}.")
        return existing_saved

    if _find_cli_executable(spec) is not None and spec.cli_login_cmd is not None:
        _info(f"Launching `{' '.join(spec.cli_login_cmd)}` for {canonical} OAuth...")
        return _run_cli(provider, dev_flag=device_auth)

    cli_cmd_hint = f"`{' '.join(spec.cli_login_cmd)}`" if spec.cli_login_cmd else "the provider CLI"
    env_part = f" or set {spec.env_hint}" if spec.env_hint else ""
    if spec.cli_bin is None:
        chatgpt_hint = (
            " For a ChatGPT subscription, use `sak login codex`." if canonical == "openai" else ""
        )
        raise AuthError(
            f"Cannot auto-login to {canonical}: no saved credentials found. "
            f"Pass `--token <value>`{env_part}.{chatgpt_hint}"
        )
    raise AuthError(
        f"Cannot auto-login to {canonical}: no saved credentials found and `{spec.cli_bin or canonical}` "
        f"is not on PATH. Install and run {cli_cmd_hint}, pass `--token <value>`{env_part}."
    )


def all_provider_auth_statuses() -> list[dict[str, Any]]:
    """Return structured authentication status entries for all supported providers."""
    ordered = (
        "anthropic",
        "google",
        "codex",
        "openai",
        "opencode",
        "huggingface",
        "gateway",
        "copilot",
        "ollama",
    )
    rows: list[dict[str, Any]] = []
    for name in ordered:
        spec = _PROVIDER_CATALOG.get(name)
        source = get_credential_source(name)
        cli_available = _find_cli_executable(spec) is not None if spec else False
        rows.append(
            {
                "provider": name,
                "label": spec.label if spec else "Ollama (local)",
                "aliases": list(spec.aliases) if spec else [],
                "authenticated": source is not None,
                "source": source,
                "oauth_saved": has_saved_login(name) if name != "ollama" else False,
                "cli_available": cli_available,
                "cli_command": " ".join(spec.cli_login_cmd)
                if spec and spec.cli_login_cmd
                else None,
                "env_hint": spec.env_hint
                if spec
                else os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
            }
        )
    return rows
