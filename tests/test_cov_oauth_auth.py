"""Coverage-gap tests for ``sakthai.auth`` and ``sakthai.oauth``."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from sakthai import auth


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "sakhome"
    home.mkdir()
    monkeypatch.setenv("SAKTHAI_HOME", str(home))
    monkeypatch.setenv("HOME", str(tmp_path))
    for var in (
        "GEMINI_HOME",
        "CODEX_HOME",
        "OPENCODE_DATA_DIR",
        "HF_HOME",
        "HF_TOKEN_PATH",
        "COPILOT_CONFIG_DIR",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GEMINI_HOME", str(tmp_path / "gemini"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("OPENCODE_DATA_DIR", str(tmp_path / "opencode"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("COPILOT_CONFIG_DIR", str(tmp_path / "copilot"))
    return home


def _write(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _b64(obj: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


# ---------------------------------------------------------------- auth.py


def test_jwt_expiry_invalid_payload_returns_none() -> None:
    assert auth._jwt_expiry_ms("a.@@@@.b") is None


def test_jwt_expiry_non_dict_payload_returns_none() -> None:
    assert auth._jwt_expiry_ms(f"a.{_b64([1, 2])}.b") is None


def test_jwt_expiry_valid_payload_returns_ms() -> None:
    assert auth._jwt_expiry_ms(f"a.{_b64({'exp': 10})}.b") == 10000


def test_gemini_antigravity_token_without_access_token_is_none(tmp_path: Path) -> None:
    _write(
        tmp_path / "gemini" / "antigravity-cli" / "antigravity-oauth-token",
        {"token": {"expiry": "2999-01-01T00:00:00+00:00"}},
    )
    assert auth._read_gemini_cli_file_token() is None


def test_codex_tokens_without_access_token_fall_back_to_top_level(tmp_path: Path) -> None:
    _write(
        tmp_path / "codex" / "auth.json",
        {
            "tokens": {"access_token": "  "},
            "access_token": "top-tok",
            "refresh_token": "top-refresh",
            "account_id": "acct-1",
        },
    )
    record = auth._read_codex_cli_file_record()
    assert record is not None
    assert record["access_token"] == "top-tok"
    assert record["refresh_token"] == "top-refresh"
    assert record["account_id"] == "acct-1"


def test_codex_expired_top_level_token_is_ignored(tmp_path: Path) -> None:
    _write(tmp_path / "codex" / "auth.json", {"access_token": "old", "expires_at": 1})
    assert auth._read_codex_cli_file_record() is None


def test_opencode_entry_with_non_string_candidate_is_none() -> None:
    assert auth._extract_opencode_entry_token({"access_token": 123}) is None


def test_hf_token_read_oserror_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = tmp_path / "hf" / "token"
    token.parent.mkdir()
    token.write_text("x", encoding="utf-8")

    def boom(self: Path, *args: object, **kwargs: object) -> str:
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_text", boom)
    assert auth._read_hf_cli_file_token() is None


def test_copilot_skips_non_dict_and_tokenless_entries(tmp_path: Path) -> None:
    base = tmp_path / "copilot"
    _write(base / "hosts.json", {"a": "str", "b": {"oauth_token": ""}})
    _write(base / "apps.json", {"c": {"oauth_token": " gho_abc "}})
    assert auth._read_copilot_cli_file_token() == "gho_abc"


def test_local_credential_source_is_none() -> None:
    assert auth.local_credential_source() is None


# --------------------------------------------------------------- oauth.py

import threading  # noqa: E402
import urllib.parse  # noqa: E402
import urllib.request  # noqa: E402
from collections.abc import Callable  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from typing import Any  # noqa: E402

import httpx  # noqa: E402

from sakthai import oauth  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)


class _Resp:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self._payload


def _browser_callback(query_fn: Callable[[str], str]) -> Callable[[str], None]:
    """Return an ``on_url`` hook that hits the local redirect with ``query_fn(state)``."""

    def hook(url: str) -> None:
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        redirect = params.get("redirect_uri") or params["callback_url"]
        target = f"{redirect}?{query_fn(params['state'])}"

        def hit() -> None:
            try:
                urllib.request.urlopen(target, timeout=5).read()  # noqa: S310
            except Exception:  # error status codes are expected for some callbacks
                return

        threading.Thread(target=hit, daemon=True).start()

    return hook


def test_get_saved_oauth_entry_blank_token_is_none() -> None:
    oauth.oauth_store_path().write_text(
        json.dumps({"google": {"access_token": "  "}}), encoding="utf-8"
    )
    assert oauth.get_saved_oauth_entry("google") is None


def test_pkce_flow_opens_browser_and_suppresses_browser_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    def fake_open(url: str) -> bool:
        opened.append(url)
        raise RuntimeError("no browser")

    monkeypatch.setattr(oauth.webbrowser, "open", fake_open)
    monkeypatch.setattr(
        oauth.httpx, "post", lambda *a, **k: _Resp({"access_token": " tok ", "expires_in": 60})
    )
    result = oauth.run_pkce_oauth_flow(
        authorize_url="https://idp.example/auth",
        token_url="https://idp.example/token",
        client_id="cid",
        timeout=10,
        on_url=_browser_callback(lambda s: f"code=abc&state={s}"),
    )
    assert opened and opened[0].startswith("https://idp.example/auth?")
    assert result["access_token"] == "tok"
    assert "expires_at" in result


def test_pkce_flow_missing_code_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oauth.urllib.parse, "parse_qs", lambda *_a, **_k: {"code": [""]})
    with pytest.raises(oauth.AuthError, match="did not return an authorization code"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://idp.example/auth",
            token_url="https://idp.example/token",
            exchange_format="openrouter",
            open_browser=False,
            timeout=10,
            on_url=_browser_callback(lambda s: "code=x"),
        )


def test_pkce_flow_exchange_http_error_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> _Resp:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(oauth.httpx, "post", boom)
    with pytest.raises(oauth.AuthError, match="token exchange failed"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://idp.example/auth",
            token_url="https://idp.example/token",
            open_browser=False,
            timeout=10,
            on_url=_browser_callback(lambda s: f"code=abc&state={s}"),
        )


def test_pkce_flow_non_dict_payload_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oauth.httpx, "post", lambda *a, **k: _Resp(["nope"]))
    with pytest.raises(oauth.AuthError, match="invalid JSON payload"):
        oauth.run_pkce_oauth_flow(
            authorize_url="https://idp.example/auth",
            token_url="https://idp.example/token",
            open_browser=False,
            timeout=10,
            on_url=_browser_callback(lambda s: f"code=abc&state={s}"),
        )


def _device_init(**extra: Any) -> _Resp:
    return _Resp({"device_code": "dc", "user_code": "UC", "verification_uri": "https://v", **extra})


def test_device_flow_invalid_expires_in_and_browser_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = iter([_device_init(expires_in="soon"), _Resp({"access_token": "tok"})])
    monkeypatch.setattr(oauth.httpx, "post", lambda *a, **k: next(responses))

    def fake_open(url: str) -> bool:
        raise RuntimeError("no browser")

    monkeypatch.setattr(oauth.webbrowser, "open", fake_open)
    result = oauth.run_device_code_oauth_flow(
        device_url="https://d",
        token_url="https://t",
        client_id="cid",
        open_browser=True,
        sleep_fn=lambda _s: None,
    )
    assert result == {"access_token": "tok"}


@pytest.mark.parametrize(
    "bad_uri", ["file:///etc/passwd", "javascript:alert(1)", "ftp://example.com"]
)
def test_device_flow_refuses_non_http_browser_uri(
    monkeypatch: pytest.MonkeyPatch, bad_uri: str
) -> None:
    responses = iter([_device_init(verification_uri=bad_uri), _Resp({"access_token": "tok"})])
    monkeypatch.setattr(oauth.httpx, "post", lambda *a, **k: next(responses))
    opened: list[str] = []
    monkeypatch.setattr(oauth.webbrowser, "open", lambda url: opened.append(url) or True)

    result = oauth.run_device_code_oauth_flow(
        device_url="https://d",
        token_url="https://t",
        client_id="cid",
        open_browser=True,
        sleep_fn=lambda _s: None,
    )
    assert result == {"access_token": "tok"}
    assert opened == []


def test_device_flow_with_refresh_and_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter(
        [
            _device_init(),
            _Resp({"access_token": "tok", "refresh_token": " rt ", "expires_in": 30}),
        ]
    )
    monkeypatch.setattr(oauth.httpx, "post", lambda *a, **k: next(responses))
    result = oauth.run_device_code_oauth_flow(
        device_url="https://d",
        token_url="https://t",
        client_id="cid",
        open_browser=False,
        sleep_fn=lambda _s: None,
    )
    assert result["refresh_token"] == "rt"
    assert isinstance(result["expires_at"], int)


def test_device_flow_poll_http_error_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def post(*_a: object, **_k: object) -> _Resp:
        calls["n"] += 1
        if calls["n"] == 1:
            return _device_init()
        raise httpx.ConnectError("down")

    monkeypatch.setattr(oauth.httpx, "post", post)
    with pytest.raises(oauth.AuthError, match="polling failed"):
        oauth.run_device_code_oauth_flow(
            device_url="https://d",
            token_url="https://t",
            client_id="cid",
            open_browser=False,
            sleep_fn=lambda _s: None,
        )


def test_device_flow_poll_non_dict_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter([_device_init(), _Resp([1])])
    monkeypatch.setattr(oauth.httpx, "post", lambda *a, **k: next(responses))
    with pytest.raises(oauth.AuthError, match="invalid JSON"):
        oauth.run_device_code_oauth_flow(
            device_url="https://d",
            token_url="https://t",
            client_id="cid",
            open_browser=False,
            sleep_fn=lambda _s: None,
        )


def test_cli_refresh_token_opencode_no_valid_entry(tmp_path: Path) -> None:
    _write(
        tmp_path / "opencode" / "auth.json",
        {"opencode": {"refresh": ""}, "opencode-go": "plain"},
    )
    assert oauth._find_cli_refresh_token("opencode") is None


def test_cli_refresh_token_opencode_empty_store() -> None:
    assert oauth._find_cli_refresh_token("opencode") is None


def test_cli_refresh_token_opencode_valid_entry(tmp_path: Path) -> None:
    _write(tmp_path / "opencode" / "auth.json", {"opencode-zen": {"refresh": "rt-z"}})
    assert oauth._find_cli_refresh_token("opencode") == "rt-z"


def test_native_anthropic_non_dict_oauth_falls_back_to_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "claude" / ".credentials.json", {"claudeAiOauth": "bad"})
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "env-tok")
    rec = oauth._read_native_cli_record("anthropic")
    assert rec is not None
    assert rec["access_token"] == "env-tok"


def test_native_anthropic_without_refresh_token(tmp_path: Path) -> None:
    _write(tmp_path / "claude" / ".credentials.json", {"claudeAiOauth": {"accessToken": "at"}})
    rec = oauth._read_native_cli_record("anthropic")
    assert rec is not None
    assert rec["refresh_token"] is None
    assert rec["expires_at"] is None


def test_native_google_expired_creds_and_no_antigravity_token_is_none(tmp_path: Path) -> None:
    _write(tmp_path / "gemini" / "oauth_creds.json", {"access_token": "a", "expiry_date": 1})
    assert oauth._read_native_cli_record("google") is None


def test_native_google_creds_without_refresh_token(tmp_path: Path) -> None:
    _write(tmp_path / "gemini" / "oauth_creds.json", {"access_token": "a"})
    rec = oauth._read_native_cli_record("google")
    assert rec is not None
    assert rec["refresh_token"] is None


def test_native_google_antigravity_token_without_expiry(tmp_path: Path) -> None:
    _write(
        tmp_path / "gemini" / "antigravity-cli" / "antigravity-oauth-token",
        {"token": {"access_token": "ag-tok", "refresh_token": "ag-rt"}},
    )
    rec = oauth._read_native_cli_record("google")
    assert rec is not None
    assert rec["access_token"] == "ag-tok"
    assert rec["expires_at"] is None
    assert rec["refresh_token"] == "ag-rt"


def test_native_copilot_gh_cli_blank_token_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(oauth.shutil, "which", lambda _name: "/usr/bin/gh")
    runner = lambda *a, **k: SimpleNamespace(returncode=0, stdout="  \n")  # noqa: E731
    assert oauth._read_native_cli_record("copilot", runner=runner) is None


def test_native_google_antigravity_token_invalid_and_expired_cases(tmp_path: Path) -> None:
    token_path = tmp_path / "gemini" / "antigravity-cli" / "antigravity-oauth-token"

    # Non-dict "token" field
    _write(token_path, {"token": "not-a-dict"})
    assert oauth._read_native_cli_record("google") is None

    # Dict "token" with blank access_token
    _write(token_path, {"token": {"access_token": "   "}})
    assert oauth._read_native_cli_record("google") is None

    # Expired token
    _write(
        token_path,
        {"token": {"access_token": "ag-tok", "expiry": "2020-01-01T00:00:00+00:00"}},
    )
    assert oauth._read_native_cli_record("google") is None
