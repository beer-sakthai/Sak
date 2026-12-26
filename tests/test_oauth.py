"""Unit tests for sakthai.oauth — storage, PKCE, device flow, refresh, CLI import/login."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from sakthai import auth, oauth
from sakthai.config import redact_secrets


@pytest.fixture(autouse=True)
def _clean_oauth_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "OPENCODE_API_KEY",
        "HF_TOKEN",
        "SAKTHAI_GATEWAY_URL",
        "SAKTHAI_GATEWAY_API_KEY",
        "OLLAMA_HOST",
    ):
        monkeypatch.delenv(var, raising=False)
    for sub, env_var in (
        ("claude", "CLAUDE_CONFIG_DIR"),
        ("gemini", "GEMINI_HOME"),
        ("codex", "CODEX_HOME"),
        ("opencode", "OPENCODE_DATA_DIR"),
        ("hf", "HF_HOME"),
        ("copilot", "COPILOT_CONFIG_DIR"),
    ):
        p = tmp_path / sub
        p.mkdir()
        monkeypatch.setenv(env_var, str(p))


def test_oauth_store_crud_and_permissions() -> None:
    assert oauth.load_oauth_store() == {}
    assert oauth.remove_oauth_credential("codex") is False
    assert oauth.clear_oauth_store() == 0

    with pytest.raises(auth.AuthError, match="empty"):
        oauth.save_oauth_credential("codex", "   ")

    path = oauth.save_oauth_credential(
        "openai-codex",
        "tok-secret-123456",
        refresh_token="ref-secret-123456",
        expires_at=int((time.time() + 3600) * 1000),
        account_id="acct-1",
        base_url="https://api.openai.com/v1/",
    )
    assert path == oauth.oauth_store_path()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert (
        redact_secrets("leaked tok-secret-123456 and ref-secret-123456")
        == "leaked [REDACTED] and [REDACTED]"
    )

    entry = oauth.get_saved_oauth_entry("codex")
    assert entry is not None
    assert entry["access_token"] == "tok-secret-123456"
    assert entry["base_url"] == "https://api.openai.com/v1"
    assert oauth.load_saved_oauth_token("codex") == "tok-secret-123456"

    # Second provider persists independently
    oauth.save_oauth_credential("hf", "hf-secret-123456")
    assert oauth.remove_oauth_credential("codex") is True
    assert oauth.get_saved_oauth_entry("codex") is None
    assert oauth.load_saved_oauth_token("huggingface") == "hf-secret-123456"
    assert oauth.remove_oauth_credential("huggingface") is True
    assert not path.exists()

    oauth.save_oauth_credential("claude", "claude-secret-123")
    assert oauth.clear_oauth_store() == 1
    assert oauth.load_oauth_store() == {}


def test_oauth_store_rejects_expired_and_malformed(tmp_path: Path) -> None:
    path = oauth.oauth_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not-json", encoding="utf-8")
    assert oauth.load_oauth_store() == {}

    oauth.save_oauth_credential("codex", "expired-tok", expires_at=1)
    assert oauth.get_saved_oauth_entry("codex") is None
    assert oauth.load_saved_oauth_token("codex") is None


def test_generate_pkce_pair_s256() -> None:
    verifier, challenge = oauth.generate_pkce_pair()
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    assert challenge == expected
    assert len(verifier) >= 43


def _spawn_callback_request(
    url_holder: list[str], *, override_state: str | None = None, error: str | None = None
) -> None:
    parsed = urllib.parse.urlparse(url_holder[0])
    qs = urllib.parse.parse_qs(parsed.query)
    cb_url = qs.get("redirect_uri", qs.get("callback_url", [""]))[0]
    state = override_state if override_state is not None else qs["state"][0]
    if error:
        target = f"{cb_url}?error={error}&error_description=denied"
    else:
        target = f"{cb_url}?code=auth-code-99&state={state}"
    httpx.get(target, timeout=5.0)


def test_run_pkce_oauth_flow_openrouter_and_standard(monkeypatch: pytest.MonkeyPatch) -> None:
    posted: list[dict[str, Any]] = []

    def _fake_post(url: str, **kwargs: Any) -> Any:
        posted.append({"url": url, **kwargs})
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        if "openrouter" in url:
            resp.json.return_value = {"key": "sk-or-pkce-abc"}
        else:
            resp.json.return_value = {
                "access_token": "std-access-tok",
                "refresh_token": "std-refresh-tok",
                "expires_in": 3600,
            }
        return resp

    monkeypatch.setattr(httpx, "post", _fake_post)

    urls: list[str] = []

    def _on_url(u: str) -> None:
        urls.append(u)
        threading.Thread(target=_spawn_callback_request, args=(urls,), daemon=True).start()

    res_or = oauth.run_pkce_oauth_flow(
        authorize_url="https://openrouter.ai/auth",
        token_url="https://openrouter.ai/api/v1/auth/keys",
        open_browser=False,
        exchange_format="openrouter",
        on_url=_on_url,
    )
    assert res_or["access_token"] == "sk-or-pkce-abc"
    assert posted[0]["json"]["code"] == "auth-code-99"

    urls.clear()
    res_std = oauth.run_pkce_oauth_flow(
        authorize_url="https://auth.example/authorize",
        token_url="https://auth.example/token",
        client_id="cid-1",
        scopes="openid profile",
        open_browser=False,
        exchange_format="oauth",
        on_url=_on_url,
    )
    assert res_std["access_token"] == "std-access-tok"
    assert res_std["refresh_token"] == "std-refresh-tok"
    assert "expires_at" in res_std
    assert posted[1]["data"]["grant_type"] == "authorization_code"
    assert posted[1]["data"]["client_id"] == "cid-1"


def test_run_pkce_oauth_flow_error_and_state_mismatch_and_timeout() -> None:
    urls: list[str] = []

    def _on_bad_state(u: str) -> None:
        urls.append(u)
        threading.Thread(
            target=_spawn_callback_request,
            args=(urls,),
            kwargs={"override_state": "wrong-state"},
            daemon=True,
        ).start()

    with pytest.raises(auth.AuthError, match="state mismatch"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://auth.example/authorize",
            token_url="https://auth.example/token",
            open_browser=False,
            on_url=_on_bad_state,
        )

    urls.clear()

    def _on_err(u: str) -> None:
        urls.append(u)
        threading.Thread(
            target=_spawn_callback_request,
            args=(urls,),
            kwargs={"error": "access_denied"},
            daemon=True,
        ).start()

    with pytest.raises(auth.AuthError, match="denied"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://auth.example/authorize",
            token_url="https://auth.example/token",
            open_browser=False,
            on_url=_on_err,
        )

    with pytest.raises(auth.AuthError, match="timed out"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://auth.example/authorize",
            token_url="https://auth.example/token",
            open_browser=False,
            timeout=0.05,
        )


def test_run_pkce_oauth_flow_state_non_ascii_and_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _send_callback(auth_url: str, query: str) -> None:
        parsed = urllib.parse.urlparse(auth_url)
        qs = urllib.parse.parse_qs(parsed.query)
        cb_url = qs.get("redirect_uri", qs.get("callback_url", [""]))[0]
        httpx.get(f"{cb_url}?{query}", timeout=5.0)

    def _on_non_ascii_state(u: str) -> None:
        encoded = urllib.parse.urlencode({"code": "c1", "state": "état-invalide"})
        threading.Thread(target=_send_callback, args=(u, encoded), daemon=True).start()

    with pytest.raises(auth.AuthError, match="state mismatch"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://auth.example/authorize",
            token_url="https://auth.example/token",
            open_browser=False,
            on_url=_on_non_ascii_state,
        )

    def _on_missing_state(u: str) -> None:
        threading.Thread(target=_send_callback, args=(u, "code=c1"), daemon=True).start()

    with pytest.raises(auth.AuthError, match="state mismatch"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://auth.example/authorize",
            token_url="https://auth.example/token",
            open_browser=False,
            on_url=_on_missing_state,
        )

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"key": "sk-or-nostate"}

    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: _FakeResp())
    res = oauth.run_pkce_oauth_flow(
        authorize_url="https://openrouter.ai/auth",
        token_url="https://openrouter.ai/api/v1/auth/keys",
        exchange_format="openrouter",
        open_browser=False,
        on_url=_on_missing_state,
    )
    assert res["access_token"] == "sk-or-nostate"


def test_run_device_code_oauth_flow_pending_slow_down_and_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = [
        (
            200,
            {
                "device_code": "dev-123",
                "user_code": "ABCD-1234",
                "verification_uri": "https://auth.example/device",
                "interval": 1,
                "expires_in": 60,
            },
        ),
        (400, {"error": "authorization_pending"}),
        (400, {"error": "slow_down"}),
        (
            200,
            {"access_token": "dev-access-tok", "refresh_token": "dev-ref-tok", "expires_in": 1800},
        ),
    ]

    def _fake_post(url: str, **kwargs: Any) -> Any:
        status, body = responses.pop(0)
        resp = MagicMock()
        resp.status_code = status
        resp.raise_for_status.return_value = None
        resp.json.return_value = body
        return resp

    monkeypatch.setattr(httpx, "post", _fake_post)
    slept: list[float] = []
    prompted: list[tuple[str, str]] = []

    res = oauth.run_device_code_oauth_flow(
        device_url="https://auth.example/device",
        token_url="https://auth.example/token",
        client_id="cid-dev",
        open_browser=False,
        on_user_code=lambda uri, code: prompted.append((uri, code)),
        sleep_fn=lambda s: slept.append(s),
    )
    assert res["access_token"] == "dev-access-tok"
    assert res["refresh_token"] == "dev-ref-tok"
    assert prompted == [("https://auth.example/device", "ABCD-1234")]
    assert slept == [1.0, 1.0, 6.0]


@pytest.mark.parametrize(
    ("error_code", "expected_msg"),
    [
        ("expired_token", "expired"),
        ("access_denied", "denied"),
        ("invalid_client", "invalid_client"),
    ],
)
def test_run_device_code_oauth_flow_errors(
    monkeypatch: pytest.MonkeyPatch, error_code: str, expected_msg: str
) -> None:
    queue = [
        (
            200,
            {
                "device_code": "d1",
                "user_code": "U1",
                "verification_uri": "https://e",
                "interval": 1,
            },
        ),
        (400, {"error": error_code}),
    ]

    def _fake_post(url: str, **kwargs: Any) -> Any:
        status, body = queue.pop(0)
        resp = MagicMock()
        resp.status_code = status
        resp.raise_for_status.return_value = None
        resp.json.return_value = body
        return resp

    monkeypatch.setattr(httpx, "post", _fake_post)
    with pytest.raises(auth.AuthError, match=expected_msg):
        oauth.run_device_code_oauth_flow(
            device_url="https://e/dev",
            token_url="https://e/tok",
            client_id="cid",
            open_browser=False,
            sleep_fn=lambda _s: None,
        )


def test_refresh_oauth_token(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(auth.AuthError, match="No refresh_token"):
        oauth.refresh_oauth_token("codex", token_url="https://auth.example/token")

    oauth.save_oauth_credential(
        "codex",
        "old-tok",
        refresh_token="old-ref",
        expires_at=1,
        account_id="acct-1",
    )

    def _fake_post(url: str, **kwargs: Any) -> Any:
        assert kwargs["data"]["refresh_token"] == "old-ref"
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {
            "access_token": "new-access-tok",
            "refresh_token": "new-ref-tok",
            "expires_in": 3600,
        }
        return resp

    monkeypatch.setattr(httpx, "post", _fake_post)
    updated = oauth.refresh_oauth_token(
        "codex", token_url="https://auth.example/token", client_id="cid"
    )
    assert updated["access_token"] == "new-access-tok"
    assert updated["refresh_token"] == "new-ref-tok"
    assert updated["source"] == "oauth_refresh"
    assert updated["account_id"] == "acct-1"


def test_import_cli_credentials_across_providers() -> None:
    future = int((time.time() + 3600) * 1000)
    (Path(auth._claude_dir()) / ".credentials.json").write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": "c-tok",
                    "refreshToken": "c-ref",
                    "expiresAt": future,
                }
            }
        ),
        encoding="utf-8",
    )
    (Path(auth._gemini_dir()) / "oauth_creds.json").write_text(
        json.dumps({"access_token": "g-tok", "refresh_token": "g-ref", "expiry_date": future}),
        encoding="utf-8",
    )
    (Path(auth._codex_dir()) / "auth.json").write_text(
        json.dumps(
            {"tokens": {"access_token": "x-tok", "refresh_token": "x-ref", "account_id": "acct-x"}}
        ),
        encoding="utf-8",
    )
    (Path(auth._opencode_dir()) / "auth.json").write_text(
        json.dumps({"opencode": {"type": "oauth", "access": "oc-tok", "refresh": "oc-ref"}}),
        encoding="utf-8",
    )
    (Path(auth._hf_dir()) / "token").write_text("hf-tok", encoding="utf-8")
    (Path(auth._copilot_dir()) / "hosts.json").write_text(
        json.dumps({"github.com": {"oauth_token": "ghu-tok"}}),
        encoding="utf-8",
    )

    assert oauth.import_cli_credentials("claude")["access_token"] == "c-tok"
    assert oauth.import_cli_credentials("gemini")["access_token"] == "g-tok"
    codex_entry = oauth.import_cli_credentials("codex")
    assert codex_entry["access_token"] == "x-tok"
    assert codex_entry["account_id"] == "acct-x"
    assert oauth.import_cli_credentials("opencode")["access_token"] == "oc-tok"
    assert oauth.import_cli_credentials("hf")["access_token"] == "hf-tok"
    assert oauth.import_cli_credentials("copilot")["access_token"] == "ghu-tok"


def test_run_cli_oauth_login_and_login_provider_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "shutil.which", lambda name: f"/usr/bin/{name}" if name == "codex" else None
    )

    def _fake_run(cmd: list[str], check: bool = False) -> Any:
        assert "--device-auth" in cmd
        (Path(auth._codex_dir()) / "auth.json").write_text(
            json.dumps({"tokens": {"access_token": "cli-codex-tok"}}),
            encoding="utf-8",
        )
        m = MagicMock()
        m.returncode = 0
        return m

    entry = oauth.run_cli_oauth_login("codex", device_auth=True, runner=_fake_run)
    assert entry["access_token"] == "cli-codex-tok"

    # Token login
    tok_entry = oauth.login_provider("opencode", method="token", token="manual-oc-tok")
    assert tok_entry["access_token"] == "manual-oc-tok"
    assert tok_entry["source"] == "manual_token"

    # Import login
    imp_entry = oauth.login_provider("codex", method="import")
    assert imp_entry["access_token"] == "cli-codex-tok"

    # Auto login uses CLI import if present
    auto_entry = oauth.login_provider("codex", method="auto")
    assert auto_entry["access_token"] == "cli-codex-tok"

    # Unsupported provider raises AuthError
    with pytest.raises(auth.AuthError, match="Unsupported provider"):
        oauth.login_provider("nope-provider")

    # Missing CLI fails cleanly
    with pytest.raises(auth.AuthError, match="not found on PATH"):
        oauth.login_provider("claude", method="cli")

    # PKCE for gateway delegates to run_pkce_oauth_flow
    monkeypatch.setattr(
        oauth,
        "run_pkce_oauth_flow",
        lambda **_kw: {"access_token": "or-pkce-tok"},
    )
    gw_entry = oauth.login_provider("openrouter", method="auto", open_browser=False)
    assert gw_entry["access_token"] == "or-pkce-tok"
    assert gw_entry["base_url"] == "https://openrouter.ai/api/v1"


def test_all_provider_auth_statuses() -> None:
    oauth.save_oauth_credential("codex", "codex-tok")
    rows = oauth.all_provider_auth_statuses()
    by_name = {r["provider"]: r for r in rows}
    assert {
        "anthropic",
        "google",
        "codex",
        "openai",
        "opencode",
        "huggingface",
        "gateway",
        "copilot",
        "ollama",
    } <= set(by_name)
    assert by_name["codex"]["authenticated"] is True
    assert by_name["codex"]["oauth_saved"] is True
    assert by_name["ollama"]["authenticated"] is True


def test_pkce_and_device_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    # _expiry_ms_from_payload invalid inputs
    assert oauth._expiry_ms_from_payload({"expires_in": "bad"}) is None
    assert oauth._expiry_ms_from_payload({"expires_in": -5}) is None

    # PKCE 404 + missing code paths + token exchange error
    def _bad_exchange(url: str, **kwargs: Any) -> Any:
        m = MagicMock()
        m.raise_for_status.return_value = None
        m.json.return_value = {"unexpected": True}
        return m

    monkeypatch.setattr(httpx, "post", _bad_exchange)
    urls: list[str] = []

    def _hit_extra_paths(u: str) -> None:
        urls.append(u)

        def _req() -> None:
            parsed = urllib.parse.urlparse(u)
            qs = urllib.parse.parse_qs(parsed.query)
            cb = qs["redirect_uri"][0]
            base = cb.rsplit("/", 1)[0]
            assert httpx.get(f"{base}/favicon.ico", timeout=5.0).status_code == 404
            assert httpx.get(cb, timeout=5.0).status_code == 400
            httpx.get(f"{cb}?code=c1&state={qs['state'][0]}", timeout=5.0)

        threading.Thread(target=_req, daemon=True).start()

    with pytest.raises(auth.AuthError, match="did not include an access token"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://auth.example/authorize",
            token_url="https://auth.example/token",
            open_browser=False,
            on_url=_hit_extra_paths,
        )

    # Device initiation HTTP error
    monkeypatch.setattr(httpx, "post", MagicMock(side_effect=httpx.ConnectError("offline")))
    with pytest.raises(auth.AuthError, match="initiation failed"):
        oauth.run_device_code_oauth_flow(
            device_url="https://e/dev",
            token_url="https://e/tok",
            client_id="cid",
            open_browser=False,
        )

    # Device missing device_code
    no_dev = MagicMock()
    no_dev.raise_for_status.return_value = None
    no_dev.json.return_value = {}
    monkeypatch.setattr(httpx, "post", lambda *_a, **_kw: no_dev)
    with pytest.raises(auth.AuthError, match="device_code"):
        oauth.run_device_code_oauth_flow(
            device_url="https://e/dev",
            token_url="https://e/tok",
            client_id="cid",
            open_browser=False,
        )

    # Device timeout
    ticks = iter([0.0, 0.0, 999.0])
    monkeypatch.setattr(oauth.time, "monotonic", lambda: next(ticks, 999.0))
    dev_init = MagicMock()
    dev_init.raise_for_status.return_value = None
    dev_init.json.return_value = {"device_code": "dc", "user_code": "UC", "interval": 0}
    dev_pending = MagicMock()
    dev_pending.status_code = 400
    dev_pending.json.return_value = {"error": "authorization_pending"}
    poll_queue = [dev_init, dev_pending]
    monkeypatch.setattr(httpx, "post", lambda *_a, **_kw: poll_queue.pop(0))
    with pytest.raises(auth.AuthError, match="timed out"):
        oauth.run_device_code_oauth_flow(
            device_url="https://e/dev",
            token_url="https://e/tok",
            client_id="cid",
            open_browser=False,
            sleep_fn=lambda _s: None,
        )


def test_refresh_cli_fallback_and_login_provider_error_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # _find_cli_refresh_token across providers
    (Path(auth._claude_dir()) / ".credentials.json").write_text(
        json.dumps({"claudeAiOauth": {"refreshToken": "rt-claude"}}), encoding="utf-8"
    )
    (Path(auth._gemini_dir()) / "oauth_creds.json").write_text(
        json.dumps({"refresh_token": "rt-gemini"}), encoding="utf-8"
    )
    (Path(auth._codex_dir()) / "auth.json").write_text(
        json.dumps({"tokens": {"refresh_token": "rt-codex"}}), encoding="utf-8"
    )
    (Path(auth._opencode_dir()) / "auth.json").write_text(
        json.dumps({"opencode": {"refresh": "rt-opencode"}}), encoding="utf-8"
    )
    assert oauth._find_cli_refresh_token("anthropic") == "rt-claude"
    assert oauth._find_cli_refresh_token("google") == "rt-gemini"
    assert oauth._find_cli_refresh_token("codex") == "rt-codex"
    assert oauth._find_cli_refresh_token("opencode") == "rt-opencode"
    assert oauth._find_cli_refresh_token("ollama") is None

    # refresh_oauth_token error paths (HTTP error, non-dict, missing token)
    monkeypatch.setattr(httpx, "post", MagicMock(side_effect=httpx.ConnectError("down")))
    with pytest.raises(auth.AuthError, match="refresh failed"):
        oauth.refresh_oauth_token("codex", token_url="https://auth.example/tok")

    bad_json = MagicMock()
    bad_json.raise_for_status.return_value = None
    bad_json.json.return_value = ["not-a-dict"]
    monkeypatch.setattr(httpx, "post", lambda *_a, **_kw: bad_json)
    with pytest.raises(auth.AuthError, match="invalid JSON"):
        oauth.refresh_oauth_token("codex", token_url="https://auth.example/tok")

    no_tok = MagicMock()
    no_tok.raise_for_status.return_value = None
    no_tok.json.return_value = {}
    monkeypatch.setattr(httpx, "post", lambda *_a, **_kw: no_tok)
    with pytest.raises(auth.AuthError, match="omitted access_token"):
        oauth.refresh_oauth_token("codex", token_url="https://auth.example/tok")

    # Gateway import when saved vs missing
    assert oauth.import_cli_credentials("gateway") is None
    oauth.save_oauth_credential("gateway", "gw-tok")
    assert oauth.import_cli_credentials("gateway")["access_token"] == "gw-tok"

    # CLI login errors: non-CLI provider, non-zero exit code, missing creds post-login
    with pytest.raises(auth.AuthError, match="external CLI login"):
        oauth.run_cli_oauth_login("gateway")

    monkeypatch.setattr(
        "shutil.which", lambda name: f"/usr/bin/{name}" if name == "codex" else None
    )
    fail_proc = MagicMock()
    fail_proc.returncode = 1
    with pytest.raises(auth.AuthError, match="failed with exit code 1"):
        oauth.run_cli_oauth_login("codex", runner=lambda *_a, **_kw: fail_proc)

    # Clear codex auth file so post-login import finds nothing
    (Path(auth._codex_dir()) / "auth.json").unlink()
    ok_empty = MagicMock()
    ok_empty.returncode = 0
    with pytest.raises(auth.AuthError, match="no credentials were found"):
        oauth.run_cli_oauth_login("codex", runner=lambda *_a, **_kw: ok_empty)

    # login_provider error branches
    with pytest.raises(auth.AuthError, match="No token supplied"):
        oauth.login_provider("codex", method="token", token="")
    with pytest.raises(auth.AuthError, match="No existing CLI credentials"):
        oauth.login_provider("codex", method="import")
    with pytest.raises(auth.AuthError, match="PKCE browser OAuth"):
        oauth.login_provider("codex", method="pkce")
    with pytest.raises(auth.AuthError, match="Device-code OAuth"):
        oauth.login_provider("opencode", method="device")
    with pytest.raises(auth.AuthError, match="Cannot auto-login"):
        oauth.login_provider("claude", method="auto")

    # method="device" for codex + custom device spec + auto CLI launch
    monkeypatch.setattr(
        oauth,
        "run_cli_oauth_login",
        lambda p, device_auth=False: {"access_token": f"{p}-{device_auth}"},
    )
    assert oauth.login_provider("codex", method="device")["access_token"] == "codex-True"
    assert oauth.login_provider("codex", method="auto")["access_token"] == "codex-False"

    custom_spec = oauth.OAuthProviderSpec(
        name="opencode",
        label="Custom",
        aliases=(),
        cli_bin=None,
        cli_login_cmd=None,
        supports_device=True,
        device_url="https://auth.example/dev",
        token_url="https://auth.example/tok",
        client_id="cid",
    )
    monkeypatch.setitem(oauth.OAUTH_PROVIDERS, "opencode", custom_spec)
    monkeypatch.setattr(
        oauth,
        "run_device_code_oauth_flow",
        lambda **_kw: {"access_token": "dev-custom-tok"},
    )
    res_dev = oauth.login_provider("opencode", method="device", open_browser=False)
    assert res_dev["access_token"] == "dev-custom-tok"


def test_atomic_cli_import_and_auto_preserves_saved_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    from sakthai import config
    from sakthai.agent import guardrails, tools

    # SEC_0001: sensitive file guards block oauth.json and native OAuth credential stores
    oauth_path = oauth.oauth_store_path()
    assert tools._is_sensitive_read_target(oauth_path) is True
    assert tools._is_sensitive_read_target(Path(".credentials.json")) is True
    assert tools._is_sensitive_read_target(Path("oauth_creds.json")) is True
    assert guardrails._is_sensitive_path(str(oauth_path)) is True

    # config.redact_secrets picks up persisted tokens from oauth.json even before load_saved_oauth_token
    oauth.save_oauth_credential(
        "anthropic",
        "saved-fresh-claude-secret",
        refresh_token="saved-fresh-refresh-99",
        expires_at=int((time.time() + 7200) * 1000),
    )
    assert "saved-fresh-claude-secret" not in config.redact_secrets(
        "leaked saved-fresh-claude-secret"
    )
    assert "saved-fresh-refresh-99" not in config.redact_secrets("ref=saved-fresh-refresh-99")

    # BUG_0005: expired native file + unrelated metadata never overwrites fresh Sak record
    (Path(auth._claude_dir()) / ".credentials.json").write_text(
        json.dumps(
            {
                "claudeAiOauth": {
                    "accessToken": "expired-claude",
                    "refreshToken": "stale-ref",
                    "expiresAt": 1,
                }
            }
        ),
        encoding="utf-8",
    )
    assert oauth.import_cli_credentials("anthropic") is None
    auto_res = oauth.login_provider("anthropic", method="auto")
    assert auto_res["access_token"] == "saved-fresh-claude-secret"
    assert auto_res["refresh_token"] == "saved-fresh-refresh-99"

    # Codex account switching: saved old account_id does NOT leak onto new native file token
    oauth.save_oauth_credential("codex", "old-codex-tok", account_id="old-acct")
    (Path(auth._codex_dir()) / "auth.json").write_text(
        json.dumps(
            {
                "tokens": {
                    "access_token": "new-codex-tok",
                    "refresh_token": "new-codex-rt",
                    "account_id": "new-acct",
                }
            }
        ),
        encoding="utf-8",
    )
    imported_codex = oauth.import_cli_credentials("codex")
    assert imported_codex is not None
    assert imported_codex["account_id"] == "new-acct"
    assert imported_codex["base_url"] == "https://chatgpt.com/backend-api/codex"

    # OpenCode import ignores unrelated providers when no opencode key exists (SEC_0003)
    (Path(auth._opencode_dir()) / "auth.json").write_text(
        json.dumps({"anthropic": {"type": "api", "key": "sk-ant-unrelated"}}),
        encoding="utf-8",
    )
    assert oauth.import_cli_credentials("opencode") is None

    # Gemini Antigravity OAuth file import
    ag_dir = Path(auth._gemini_dir()) / "antigravity-cli"
    ag_dir.mkdir(parents=True)
    exp_iso = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    (ag_dir / "antigravity-oauth-token").write_text(
        json.dumps(
            {"token": {"access_token": "ag-tok", "refresh_token": "ag-rt", "expiry": exp_iso}}
        ),
        encoding="utf-8",
    )
    ag_entry = oauth.import_cli_credentials("gemini")
    assert ag_entry is not None
    assert ag_entry["access_token"] == "ag-tok"
    assert ag_entry["refresh_token"] == "ag-rt"

    # OpenAI import ignores ChatGPT OAuth codex file, accepts API key file
    assert oauth.import_cli_credentials("openai") is None
    (Path(auth._codex_dir()) / "auth.json").write_text(
        json.dumps({"OPENAI_API_KEY": "sk-codex-api-key"}),
        encoding="utf-8",
    )
    oa_imp = oauth.import_cli_credentials("openai")
    assert oa_imp is not None
    assert oa_imp["access_token"] == "sk-codex-api-key"
    assert oa_imp["auth_type"] == "api_key"


def test_copilot_gh_auth_token_import_stdout_redirect_and_describe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    # Missing describe_saved_login / has_saved_login
    assert oauth.has_saved_login("copilot") is False
    empty_meta = oauth.describe_saved_login("copilot")
    assert empty_meta["authenticated"] is False

    # BUG_0006: gh auth token fallback imports Copilot credential when hosts.json/apps.json absent
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/gh" if name == "gh" else None)

    def _gh_ok(cmd: list[str], **kwargs: Any) -> Any:
        assert cmd == ["/usr/bin/gh", "auth", "token"]
        assert kwargs.get("capture_output") is True
        m = MagicMock()
        m.returncode = 0
        m.stdout = "gho-from-gh-cli-123\n"
        return m

    imp = oauth.import_cli_credentials("copilot", runner=_gh_ok)
    assert imp is not None
    assert imp["access_token"] == "gho-from-gh-cli-123"
    assert imp["source"] == "gh_cli"
    assert oauth.has_saved_login("copilot") is True

    meta = oauth.describe_saved_login("copilot")
    assert meta["authenticated"] is True
    assert meta["source"] == "gh_cli"
    assert "access_token" not in meta

    # BUG_0008: stdout_to_stderr redirects CLI stdout to sys.stderr
    def _gh_login(cmd: list[str], **kwargs: Any) -> Any:
        if cmd[1:] == ["auth", "login"]:
            assert kwargs.get("stdout") is sys.stderr
            m = MagicMock()
            m.returncode = 0
            return m
        return _gh_ok(cmd, **kwargs)

    monkeypatch.setattr(oauth, "run_cli_oauth_login", oauth.run_cli_oauth_login)
    logged = (
        oauth.login_provider("copilot", method="cli", stdout_to_stderr=False) if False else None
    )
    assert logged is None
    res_cli = oauth.run_cli_oauth_login("copilot", stdout_to_stderr=True, runner=_gh_login)
    assert res_cli["access_token"] == "gho-from-gh-cli-123"


def test_oauth_and_config_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai import config

    # config._oauth_store_secrets & has_saved_login malformed JSON / non-dict shapes
    store_path = oauth.oauth_store_path()
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.write_text("{bad-json", encoding="utf-8")
    assert config._oauth_store_secrets() == set()
    assert oauth.has_saved_login("anthropic") is False

    store_path.write_text('["not-a-dict"]', encoding="utf-8")
    assert config._oauth_store_secrets() == set()

    store_path.write_text(
        json.dumps({"anthropic": "bad-entry", "google": {"access_token": "   "}}),
        encoding="utf-8",
    )
    assert config._oauth_store_secrets() == set()
    assert oauth.has_saved_login("anthropic") is False
    assert oauth.has_saved_login("google") is False
    store_path.unlink()

    # CLAUDE_CODE_OAUTH_TOKEN fallback import
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "env-claude-oauth-99")
    rec_cl = oauth._read_native_cli_record("anthropic")
    assert rec_cl is not None
    assert rec_cl["access_token"] == "env-claude-oauth-99"
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)

    # Antigravity non-ISO expiry still imports token cleanly
    ag_dir = Path(auth._gemini_dir()) / "antigravity-cli"
    ag_dir.mkdir(parents=True)
    (ag_dir / "antigravity-oauth-token").write_text(
        json.dumps({"token": {"access_token": "ag-no-iso", "expiry": "not-an-iso-date"}}),
        encoding="utf-8",
    )
    rec_gem = oauth._read_native_cli_record("google")
    assert rec_gem is not None
    assert rec_gem["access_token"] == "ag-no-iso"
    assert rec_gem["expires_at"] is None

    # Empty/missing native files across remaining providers
    assert oauth._read_native_cli_record("codex") is None
    assert oauth._read_native_cli_record("opencode") is None
    assert oauth._read_native_cli_record("huggingface") is None
    assert oauth._read_native_cli_record("unknown_prov") is None

    # gh auth token fallbacks: TypeError without timeout, OSError, non-zero exit
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/gh" if name == "gh" else None)

    def _no_timeout_runner(
        cmd: list[str], capture_output: bool = False, text: bool = False, check: bool = False
    ) -> Any:
        assert cmd == ["/usr/bin/gh", "auth", "token"]
        m = MagicMock()
        m.returncode = 0
        m.stdout = "gho-no-timeout-tok"
        return m

    rec_cop = oauth._read_native_cli_record("copilot", runner=_no_timeout_runner)
    assert rec_cop is not None
    assert rec_cop["access_token"] == "gho-no-timeout-tok"

    def _oserr_runner(*_a: Any, **_kw: Any) -> Any:
        raise OSError("gh missing")

    assert oauth._read_native_cli_record("copilot", runner=_oserr_runner) is None

    fail_gh = MagicMock()
    fail_gh.returncode = 1
    assert oauth._read_native_cli_record("copilot", runner=lambda *_a, **_kw: fail_gh) is None

    # login_provider(..., method="cli", stdout_to_stderr=True) forwards stdout_to_stderr=True
    seen_kw: dict[str, Any] = {}

    def _spy_cli(prov: str, **kw: Any) -> dict[str, Any]:
        seen_kw["prov"] = prov
        seen_kw.update(kw)
        return {"access_token": "ok"}

    monkeypatch.setattr(oauth, "run_cli_oauth_login", _spy_cli)
    oauth.login_provider("codex", method="cli", stdout_to_stderr=True)
    assert seen_kw == {"prov": "codex", "device_auth": False, "stdout_to_stderr": True}


def test_legacy_huggingface_cli_openai_non_cli_and_opencode_zen_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # OpenAI has no CLI login command (prevents launching codex login then rejecting ChatGPT OAuth)
    with pytest.raises(auth.AuthError, match="external CLI login"):
        oauth.run_cli_oauth_login("openai")

    # Legacy huggingface-cli fallback invokes `huggingface-cli login` (not `auth login`)
    monkeypatch.setattr(
        "shutil.which",
        lambda name: "/usr/bin/huggingface-cli" if name == "huggingface-cli" else None,
    )
    seen_cmd: list[str] = []

    def _hf_legacy_runner(cmd: list[str], **_kw: Any) -> Any:
        seen_cmd.extend(cmd)
        (Path(auth._hf_dir()) / "token").write_text("hf-legacy-tok", encoding="utf-8")
        m = MagicMock()
        m.returncode = 0
        return m

    hf_entry = oauth.run_cli_oauth_login("hf", runner=_hf_legacy_runner)
    assert seen_cmd == ["/usr/bin/huggingface-cli", "login"]
    assert hf_entry["access_token"] == "hf-legacy-tok"

    # OpenCode Zen import preserves https://opencode.ai/zen/v1
    (Path(auth._opencode_dir()) / "auth.json").write_text(
        json.dumps(
            {
                "opencode-go": {"type": "oauth", "access": "go-tok"},
                "opencode-zen": {"type": "oauth", "access": "zen-tok"},
            }
        ),
        encoding="utf-8",
    )
    zen_entry = oauth.import_cli_credentials("opencode-zen")
    assert zen_entry is not None
    assert zen_entry["access_token"] == "zen-tok"
    assert zen_entry["base_url"] == "https://opencode.ai/zen/v1"


def test_auto_login_without_cli_points_to_token_and_codex(monkeypatch: pytest.MonkeyPatch) -> None:
    """OpenAI has no delegated login, so the error must not blame a missing binary."""
    monkeypatch.setattr(
        "shutil.which", lambda name: f"/usr/bin/{name}" if name == "codex" else None
    )
    with pytest.raises(auth.AuthError) as exc_info:
        oauth.login_provider("openai", method="auto")
    message = str(exc_info.value)
    assert "not on PATH" not in message
    assert "--token <value>" in message
    assert "OPENAI_API_KEY" in message
    assert "sak login codex" in message

    no_cli_spec = oauth.OAuthProviderSpec(
        name="copilot", label="No-CLI", aliases=(), cli_bin=None, cli_login_cmd=None
    )
    monkeypatch.setitem(oauth.OAUTH_PROVIDERS, "copilot", no_cli_spec)
    with pytest.raises(auth.AuthError) as no_cli_exc:
        oauth.login_provider("copilot", method="auto")
    assert "sak login codex" not in str(no_cli_exc.value)
    assert "not on PATH" not in str(no_cli_exc.value)


def test_opencode_plan_import_never_crosses_plans() -> None:
    """An explicit Zen or Go import must not save the other plan's key under its URL."""
    store = Path(auth._opencode_dir()) / "auth.json"
    store.write_text(
        json.dumps({"opencode-go": {"type": "oauth", "access": "go-only"}}), encoding="utf-8"
    )
    assert oauth.import_cli_credentials("opencode-zen") is None
    go_entry = oauth.import_cli_credentials("opencode-go")
    assert go_entry is not None
    assert (go_entry["access_token"], go_entry["base_url"]) == (
        "go-only",
        auth.OPENCODE_GO_API_BASE,
    )

    store.write_text(
        json.dumps({"opencode-zen": {"type": "oauth", "access": "zen-only"}}), encoding="utf-8"
    )
    assert oauth.import_cli_credentials("opencode-go") is None
    generic = oauth.import_cli_credentials("opencode")
    assert generic is not None
    assert (generic["access_token"], generic["base_url"]) == (
        "zen-only",
        auth.OPENCODE_ZEN_API_BASE,
    )
