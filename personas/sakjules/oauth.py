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
import threading
import time
import urllib.parse
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from . import config, user_config
from .auth import (
    PROVIDER_ALIASES,
    AuthError,
    _claude_dir,
    _codex_dir,
    _expired,
    _gemini_dir,
    _opencode_dir,
    _read_claude_cli_file_token,
    _read_codex_cli_file_token,
    _read_copilot_cli_file_token,
    _read_gemini_cli_file_token,
    _read_hf_cli_file_token,
    _read_json,
    _read_opencode_cli_file_token,
    get_credential_source,
    load_claude_cli_token,
    load_codex_account_id,
    load_codex_cli_token,
    load_copilot_cli_token,
    load_gemini_cli_token,
    load_hf_cli_token,
    load_opencode_cli_token,
    normalize_provider,
)

__all__ = [
    "OAUTH_PROVIDERS",
    "OAuthProviderSpec",
    "PROVIDER_ALIASES",
    "all_provider_auth_statuses",
    "clear_oauth_store",
    "generate_pkce_pair",
    "get_saved_oauth_entry",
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


OAUTH_PROVIDERS: dict[str, OAuthProviderSpec] = {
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
        default_base_url="https://opencode.ai/zen/go/v1",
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
        cli_bin="codex",
        cli_login_cmd=("codex", "login"),
        default_base_url="https://api.openai.com/v1",
        env_hint="OPENAI_API_KEY",
    ),
}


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
    if (exchange_format != "openrouter" and returned_state != state) or (
        returned_state is not None and returned_state != state
    ):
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
        for key in ("opencode", "opencode-go", "opencode-zen", *data.keys()):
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


def _cli_metadata(canonical: str) -> tuple[str | None, int | None, str | None]:
    """Extract optional ``(refresh_token, expires_at_ms, account_id)`` from native CLI files."""
    if canonical == "anthropic":
        data = _read_json(_claude_dir() / ".credentials.json") or {}
        oauth = data.get("claudeAiOauth")
        if isinstance(oauth, dict):
            rt = oauth.get("refreshToken")
            exp = oauth.get("expiresAt")
            return (
                str(rt) if isinstance(rt, str) and rt else None,
                int(exp) if isinstance(exp, (int, float)) and exp > 0 else None,
                None,
            )
    elif canonical == "google":
        data = _read_json(_gemini_dir() / "oauth_creds.json") or {}
        rt = data.get("refresh_token")
        exp = data.get("expiry_date")
        return (
            str(rt) if isinstance(rt, str) and rt else None,
            int(exp) if isinstance(exp, (int, float)) and exp > 0 else None,
            None,
        )
    elif canonical in ("codex", "openai"):
        data = _read_json(_codex_dir() / "auth.json") or {}
        tokens = data.get("tokens")
        src = tokens if isinstance(tokens, dict) else data
        rt = src.get("refresh_token")
        exp = src.get("expires_at") or src.get("expiry_date")
        acct = load_codex_account_id()
        return (
            str(rt) if isinstance(rt, str) and rt else None,
            int(exp) if isinstance(exp, (int, float)) and exp > 0 else None,
            acct,
        )
    elif canonical == "opencode":
        data = _read_json(_opencode_dir() / "auth.json") or {}
        for key in ("opencode", "opencode-go", "opencode-zen", *data.keys()):
            entry = data.get(key)
            if isinstance(entry, dict):
                rt = entry.get("refresh")
                exp = entry.get("expires") or entry.get("expiresAt") or entry.get("expires_at")
                return (
                    str(rt) if isinstance(rt, str) and rt else None,
                    int(exp) if isinstance(exp, (int, float)) and exp > 0 else None,
                    None,
                )
    return None, None, None


def import_cli_credentials(provider: str) -> dict[str, Any] | None:
    """Import an existing external CLI OAuth credential into ``~/.sakthai/oauth.json``."""
    canonical = normalize_provider(provider)
    token: str | None = None
    if canonical == "anthropic":
        token = _read_claude_cli_file_token() or load_claude_cli_token()
    elif canonical == "google":
        token = _read_gemini_cli_file_token() or load_gemini_cli_token()
    elif canonical in ("codex", "openai"):
        token = _read_codex_cli_file_token() or load_codex_cli_token()
    elif canonical == "opencode":
        token = _read_opencode_cli_file_token() or load_opencode_cli_token()
    elif canonical == "huggingface":
        token = _read_hf_cli_file_token() or load_hf_cli_token()
    elif canonical == "copilot":
        token = _read_copilot_cli_file_token() or load_copilot_cli_token()
    elif canonical == "gateway":
        return get_saved_oauth_entry("gateway")

    if not token:
        return None

    refresh_token, expires_at, account_id = _cli_metadata(canonical)
    spec = OAUTH_PROVIDERS.get(canonical)
    save_oauth_credential(
        canonical,
        token,
        refresh_token=refresh_token,
        expires_at=expires_at,
        account_id=account_id,
        base_url=spec.default_base_url if spec else None,
        auth_type="oauth",
        source=f"{canonical}_cli",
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
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Delegate OAuth login to the provider's official CLI and import the credential."""
    canonical = normalize_provider(provider)
    spec = OAUTH_PROVIDERS.get(canonical)
    if spec is None or not spec.cli_login_cmd or not spec.cli_bin:
        raise AuthError(f"Provider {canonical!r} does not have an external CLI login command.")

    exe = _find_cli_executable(spec)
    if not exe:
        raise AuthError(
            f"CLI `{spec.cli_bin}` not found on PATH. Install `{spec.cli_bin}` first or pass `--token`."
        )

    cmd = [exe, *spec.cli_login_cmd[1:]]
    if canonical == "codex" and device_auth:
        cmd.append("--device-auth")

    proc = runner(cmd, check=False)
    rc = getattr(proc, "returncode", 1)
    if rc != 0:
        raise AuthError(f"`{' '.join(cmd)}` failed with exit code {rc}.")

    imported = import_cli_credentials(canonical)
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
    on_info: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Authenticate to ``provider`` using OAuth, CLI delegation, or an explicit token."""
    canonical = normalize_provider(provider)
    spec = OAUTH_PROVIDERS.get(canonical)
    if spec is None:
        supported = ", ".join(sorted(OAUTH_PROVIDERS))
        raise AuthError(f"Unsupported provider {provider!r}. Supported: {supported}.")

    def _info(message: str) -> None:
        if on_info is not None:
            on_info(message)

    if token is not None or method == "token":
        if not token or not token.strip():
            raise AuthError("No token supplied. Pass --token <value>.")
        save_oauth_credential(
            canonical,
            token.strip(),
            base_url=spec.default_base_url,
            auth_type="token",
            source="manual_token",
        )
        saved = get_saved_oauth_entry(canonical)
        if saved is None:  # pragma: no cover — saved unconditionally above
            raise AuthError(f"Failed to save token for {canonical}.")
        _info(f"Saved token for {canonical} to {oauth_store_path()}.")
        return saved

    if method == "import":
        imported = import_cli_credentials(canonical)
        if not imported:
            cli_hint = f"`{' '.join(spec.cli_login_cmd)}`" if spec.cli_login_cmd else spec.label
            raise AuthError(
                f"No existing CLI credentials found for {canonical}. Run {cli_hint} or use `--method cli`."
            )
        _info(f"Imported {canonical} credentials into {oauth_store_path()}.")
        return imported

    if method == "cli":
        return run_cli_oauth_login(canonical, device_auth=device_auth)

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
            base_url=spec.default_base_url,
            auth_type="oauth_pkce",
            source="openrouter_oauth" if canonical == "gateway" else "oauth_pkce",
        )
        saved = get_saved_oauth_entry(canonical)
        if saved is None:  # pragma: no cover — saved unconditionally above
            raise AuthError(f"Failed to store PKCE credential for {canonical}.")
        return saved

    if method == "device":
        if canonical == "codex":
            return run_cli_oauth_login("codex", device_auth=True)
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
                base_url=spec.default_base_url,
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
    imported = import_cli_credentials(canonical)
    if imported:
        _info(f"Imported existing {canonical} CLI credentials into {oauth_store_path()}.")
        return imported

    if _find_cli_executable(spec) is not None and spec.cli_login_cmd is not None:
        _info(f"Launching `{' '.join(spec.cli_login_cmd)}` for {canonical} OAuth...")
        return run_cli_oauth_login(canonical, device_auth=device_auth)

    cli_cmd_hint = f"`{' '.join(spec.cli_login_cmd)}`" if spec.cli_login_cmd else "the provider CLI"
    env_part = f" or set {spec.env_hint}" if spec.env_hint else ""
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
        spec = OAUTH_PROVIDERS.get(name)
        source = get_credential_source(name)
        oauth_entry = get_saved_oauth_entry(name) if name != "ollama" else None
        cli_available = _find_cli_executable(spec) is not None if spec else False
        rows.append(
            {
                "provider": name,
                "label": spec.label if spec else "Ollama (local)",
                "aliases": list(spec.aliases) if spec else [],
                "authenticated": source is not None,
                "source": source,
                "oauth_saved": oauth_entry is not None,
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
