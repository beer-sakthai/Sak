"""Tests for credential resolution in sakthai.auth.

All tests are hermetic: real environment credentials are cleared and the Claude
and Gemini config directories are redirected to throwaway tmp dirs, so nothing
here reads or depends on the developer's actual credentials.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path

import anthropic
import pytest

from sakthai import auth


@pytest.fixture(autouse=True)
def isolated_creds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Clear real provider env vars and point CLI config dirs at tmp."""
    for var in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "CODEX_API_BASE",
        "CODEX_ACCOUNT_ID",
        "OPENCODE_API_KEY",
        "SAKTHAI_OPENCODE_API_BASE",
        "HF_TOKEN",
        "HF_TOKEN_PATH",
        "SAKTHAI_GATEWAY_URL",
        "SAKTHAI_GATEWAY_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OLLAMA_HOST",
    ):
        monkeypatch.delenv(var, raising=False)

    for subdir, env_var in (
        ("claude", "CLAUDE_CONFIG_DIR"),
        ("gemini", "GEMINI_HOME"),
        ("codex", "CODEX_HOME"),
        ("opencode", "OPENCODE_DATA_DIR"),
        ("hf", "HF_HOME"),
        ("copilot", "COPILOT_CONFIG_DIR"),
    ):
        d = tmp_path / subdir
        d.mkdir()
        monkeypatch.setenv(env_var, str(d))
    yield tmp_path


def _future_ms() -> int:
    return int((time.time() + 3600) * 1000)


def _write_claude_token(token: str = "claude-tok", *, expires_at: int | None = None) -> None:
    creds = Path(auth._claude_dir()) / ".credentials.json"
    payload = {"claudeAiOauth": {"accessToken": token, "expiresAt": expires_at or _future_ms()}}
    creds.write_text(json.dumps(payload), encoding="utf-8")


def _write_gemini_token(token: str = "gemini-tok", *, expiry_date: int | None = None) -> None:
    creds = Path(auth._gemini_dir()) / "oauth_creds.json"
    payload = {"access_token": token, "expiry_date": expiry_date or _future_ms()}
    creds.write_text(json.dumps(payload), encoding="utf-8")


# -- _expired ------------------------------------------------------------


def test_expired_past_timestamp() -> None:
    assert auth._expired(1) is True


def test_expired_future_timestamp() -> None:
    assert auth._expired(_future_ms()) is False


def test_expired_zero_means_never() -> None:
    assert auth._expired(0) is False


@pytest.mark.parametrize("bad", [None, "not-a-number", object()])
def test_expired_non_numeric_is_false(bad: object) -> None:
    assert auth._expired(bad) is False


# -- _read_json ----------------------------------------------------------


def test_read_json_missing_file(tmp_path: Path) -> None:
    assert auth._read_json(tmp_path / "nope.json") is None


def test_read_json_invalid_json(tmp_path: Path) -> None:
    p = tmp_path / "bad.json"
    p.write_text("{not json", encoding="utf-8")
    assert auth._read_json(p) is None


def test_read_json_non_dict(tmp_path: Path) -> None:
    p = tmp_path / "list.json"
    p.write_text("[1, 2, 3]", encoding="utf-8")
    assert auth._read_json(p) is None


def test_read_json_valid_dict(tmp_path: Path) -> None:
    p = tmp_path / "ok.json"
    p.write_text('{"a": 1}', encoding="utf-8")
    assert auth._read_json(p) == {"a": 1}


# -- load_claude_cli_token ----------------------------------------------


def test_claude_token_missing_returns_none() -> None:
    assert auth.load_claude_cli_token() is None


def test_claude_token_valid() -> None:
    _write_claude_token("abc")
    assert auth.load_claude_cli_token() == "abc"


def test_claude_token_expired_returns_none() -> None:
    _write_claude_token("abc", expires_at=1)
    assert auth.load_claude_cli_token() is None


def test_claude_token_without_access_token_returns_none() -> None:
    creds = Path(auth._claude_dir()) / ".credentials.json"
    creds.write_text(json.dumps({"claudeAiOauth": {}}), encoding="utf-8")
    assert auth.load_claude_cli_token() is None


# -- load_gemini_cli_token ----------------------------------------------


def test_gemini_token_missing_returns_none() -> None:
    assert auth.load_gemini_cli_token() is None


def test_gemini_token_valid() -> None:
    _write_gemini_token("xyz")
    assert auth.load_gemini_cli_token() == "xyz"


def test_gemini_token_expired_returns_none() -> None:
    _write_gemini_token("xyz", expiry_date=1)
    assert auth.load_gemini_cli_token() is None


def test_gemini_token_falls_back_to_antigravity_cli() -> None:
    ag_dir = Path(auth._gemini_dir()) / "antigravity-cli"
    ag_dir.mkdir(parents=True, exist_ok=True)
    token_file = ag_dir / "antigravity-oauth-token"
    future_iso = "2099-01-01T00:00:00.000Z"
    payload = {"token": {"access_token": "ag-tok", "expiry": future_iso}}
    token_file.write_text(json.dumps(payload), encoding="utf-8")

    assert auth.load_gemini_cli_token() == "ag-tok"


def test_gemini_token_antigravity_cli_expired_returns_none() -> None:
    ag_dir = Path(auth._gemini_dir()) / "antigravity-cli"
    ag_dir.mkdir(parents=True, exist_ok=True)
    token_file = ag_dir / "antigravity-oauth-token"
    past_iso = "2020-01-01T00:00:00.000Z"
    payload = {"token": {"access_token": "ag-tok", "expiry": past_iso}}
    token_file.write_text(json.dumps(payload), encoding="utf-8")

    assert auth.load_gemini_cli_token() is None


# -- resolve_anthropic_client -------------------------------------------


def test_resolve_prefers_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    client = auth.resolve_anthropic_client()
    assert isinstance(client, anthropic.Anthropic)


def test_resolve_uses_auth_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "bearer-test")
    client = auth.resolve_anthropic_client()
    assert isinstance(client, anthropic.Anthropic)


def test_resolve_falls_back_to_claude_cli() -> None:
    _write_claude_token("cli-tok")
    client = auth.resolve_anthropic_client()
    assert isinstance(client, anthropic.Anthropic)


def test_resolve_raises_when_nothing_available() -> None:
    with pytest.raises(auth.AuthError):
        auth.resolve_anthropic_client()


# -- anthropic_credential_source ----------------------------------------


def test_source_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert auth.anthropic_credential_source() == "api_key"


def test_source_auth_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "bearer-test")
    assert auth.anthropic_credential_source() == "auth_token"


def test_source_claude_cli() -> None:
    _write_claude_token("cli-tok")
    assert auth.anthropic_credential_source() == "claude_cli"


def test_source_none_when_unset() -> None:
    assert auth.anthropic_credential_source() is None


# -- resolve_openai_credentials / openai_credential_source -----------------


def test_resolve_openai_with_api_key_defaults_to_openai_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-test")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    base, key = auth.resolve_openai_credentials()
    assert base == "https://api.openai.com/v1"
    assert key == "sk-openai-test"


def test_resolve_openai_with_ollama_host_builds_v1_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    base, key = auth.resolve_openai_credentials()
    assert base == "http://127.0.0.1:11434/v1"
    assert key == "nokey"


def test_resolve_openai_with_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "http://my-proxy/v1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    base, key = auth.resolve_openai_credentials()
    assert base == "http://my-proxy/v1"
    assert key == "nokey"


def test_resolve_openai_raises_without_any_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    with pytest.raises(auth.AuthError, match="OPENAI_API_KEY"):
        auth.resolve_openai_credentials()


def test_openai_credential_source_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert auth.openai_credential_source() == "openai_api_key"


def test_openai_credential_source_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://proxy/v1")
    assert auth.openai_credential_source() == "openai_api_base"


def test_openai_credential_source_api_base(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_BASE", "http://proxy/v1")
    assert auth.openai_credential_source() == "openai_api_base"


def test_openai_credential_source_ollama_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    assert auth.openai_credential_source() == "ollama_host"


def test_openai_credential_source_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    assert auth.openai_credential_source() is None


# -- resolve_gateway_credentials / gateway_credential_source ---------------


def test_resolve_gateway_with_url_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_GATEWAY_URL", "https://openrouter.ai/api/v1/")
    monkeypatch.setenv("SAKTHAI_GATEWAY_API_KEY", "sk-gw")
    base, key = auth.resolve_gateway_credentials()
    assert base == "https://openrouter.ai/api/v1"  # trailing slash stripped
    assert key == "sk-gw"


def test_resolve_gateway_defaults_key_to_nokey(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_GATEWAY_URL", "http://localhost:4000/v1")
    monkeypatch.delenv("SAKTHAI_GATEWAY_API_KEY", raising=False)
    base, key = auth.resolve_gateway_credentials()
    assert base == "http://localhost:4000/v1"
    assert key == "nokey"


def test_resolve_gateway_raises_without_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_GATEWAY_URL", raising=False)
    with pytest.raises(auth.AuthError, match="SAKTHAI_GATEWAY_URL"):
        auth.resolve_gateway_credentials()


def test_gateway_credential_source_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAKTHAI_GATEWAY_URL", "http://localhost:4000/v1")
    assert auth.gateway_credential_source() == "gateway_url"


def test_gateway_credential_source_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAKTHAI_GATEWAY_URL", raising=False)
    assert auth.gateway_credential_source() is None


# -- resolve_huggingface_credentials / huggingface_credential_source -------


def test_resolve_huggingface_with_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")
    monkeypatch.delenv("SAKTHAI_HF_API_BASE", raising=False)
    base, key = auth.resolve_huggingface_credentials()
    assert base == "https://router.huggingface.co/v1"
    assert key == "hf_test_token"


def test_resolve_huggingface_honours_custom_api_base(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")
    monkeypatch.setenv("SAKTHAI_HF_API_BASE", "https://my-hf-router.example/v1/")
    base, key = auth.resolve_huggingface_credentials()
    assert base == "https://my-hf-router.example/v1"  # trailing slash stripped
    assert key == "hf_test_token"


def test_resolve_huggingface_raises_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HF_TOKEN", raising=False)
    with pytest.raises(auth.AuthError, match="HF_TOKEN"):
        auth.resolve_huggingface_credentials()


def test_huggingface_credential_source_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")
    assert auth.huggingface_credential_source() == "hf_token"


def test_huggingface_credential_source_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HF_TOKEN", raising=False)
    assert auth.huggingface_credential_source() is None


# -- resolve_ollama_credentials ------------------------------------------


def test_resolve_ollama_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    base, key = auth.resolve_ollama_credentials()
    assert base == "http://127.0.0.1:11434/v1"
    assert key == "nokey"


def test_resolve_ollama_uses_custom_host_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_HOST", "http://gpu-box:9999")
    monkeypatch.setenv("OLLAMA_API_KEY", "supplied-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    base, key = auth.resolve_ollama_credentials()
    assert base == "http://gpu-box:9999/v1"
    assert key == "supplied-key"


def test_resolve_ollama_never_leaks_openai_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-secret")
    base, key = auth.resolve_ollama_credentials()
    assert base == "http://127.0.0.1:11434/v1"
    assert key == "nokey"

    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    base2, key2 = auth.resolve_ollama_credentials()
    assert base2 == "http://127.0.0.1:11434/v1"
    assert key2 == "nokey"


# -- resolve_local_credentials -------------------------------------------


def test_resolve_local_raises_without_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_BASE", raising=False)
    with pytest.raises(auth.AuthError, match="OPENAI_BASE_URL"):
        auth.resolve_local_credentials()


def test_resolve_local_returns_openai_creds_with_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:8080/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "local-key")
    base, key = auth.resolve_local_credentials()
    assert base == "http://localhost:8080/v1"
    assert key == "local-key"


# -- Antigravity CLI token (expiry parsing) --------------------------------


def _write_antigravity_token(token: str, *, expiry: object = None) -> None:
    ag_dir = Path(auth._gemini_dir()) / "antigravity-cli"
    ag_dir.mkdir(parents=True, exist_ok=True)
    token_info: dict[str, object] = {"access_token": token}
    if expiry is not None:
        token_info["expiry"] = expiry
    (ag_dir / "antigravity-oauth-token").write_text(
        json.dumps({"token": token_info}), encoding="utf-8"
    )


def test_antigravity_token_with_future_expiry_is_returned() -> None:
    from datetime import UTC, datetime, timedelta

    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    _write_antigravity_token("ag-tok", expiry=future)
    assert auth.load_gemini_cli_token() == "ag-tok"


def test_antigravity_token_with_past_expiry_is_rejected() -> None:
    from datetime import UTC, datetime, timedelta

    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    _write_antigravity_token("ag-tok", expiry=past)
    assert auth.load_gemini_cli_token() is None


def test_antigravity_token_with_unparseable_expiry_is_treated_as_valid() -> None:
    _write_antigravity_token("ag-tok", expiry="not-a-timestamp")
    assert auth.load_gemini_cli_token() == "ag-tok"


def test_antigravity_token_without_expiry_is_treated_as_valid() -> None:
    _write_antigravity_token("ag-tok")
    assert auth.load_gemini_cli_token() == "ag-tok"


def test_antigravity_token_with_naive_past_expiry_is_rejected() -> None:
    # A naive ISO timestamp exercises the astimezone() normalisation branch.
    _write_antigravity_token("ag-tok", expiry="2020-01-01T00:00:00")
    assert auth.load_gemini_cli_token() is None


# -- get_credential_source dispatcher ---------------------------------------


def test_get_credential_source_dispatches_per_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("SAKTHAI_GATEWAY_URL", "http://gw.example/v1")
    monkeypatch.setenv("HF_TOKEN", "hf_test_token")
    assert auth.get_credential_source("anthropic") == "api_key"
    assert auth.get_credential_source("google") == "api_key"
    assert auth.get_credential_source("openai") is not None
    assert auth.get_credential_source("gateway") is not None
    assert auth.get_credential_source("huggingface") == "hf_token"
    assert auth.get_credential_source("unknown-provider") is None


# -- normalize_provider & directory resolvers -------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" CLAUDE ", "anthropic"),
        ("gemini", "google"),
        ("openai-codex", "codex"),
        ("opencode-go", "opencode"),
        ("opencode-zen", "opencode"),
        ("hf", "huggingface"),
        ("openrouter", "gateway"),
        ("github-copilot", "copilot"),
        ("codex", "codex"),
    ],
)
def test_normalize_provider_aliases(raw: str, expected: str) -> None:
    assert auth.normalize_provider(raw) == expected


def test_xdg_and_default_dir_resolvers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENCODE_DATA_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    assert auth._opencode_dir() == tmp_path / "xdg-data" / "opencode"
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert auth._opencode_dir() == Path.home() / ".local" / "share" / "opencode"

    monkeypatch.delenv("COPILOT_CONFIG_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-cfg"))
    assert auth._copilot_dir() == tmp_path / "xdg-cfg" / "github-copilot"
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert auth._copilot_dir() == Path.home() / ".config" / "github-copilot"

    monkeypatch.delenv("CODEX_HOME", raising=False)
    assert auth._codex_dir() == Path.home() / ".codex"
    monkeypatch.delenv("HF_HOME", raising=False)
    assert auth._hf_dir() == Path.home() / ".cache" / "huggingface"


# -- Claude & Gemini OAuth store + env -------------------------------------


def test_claude_oauth_env_and_non_dict_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    creds = Path(auth._claude_dir()) / ".credentials.json"
    creds.write_text(json.dumps({"claudeAiOauth": "bad-shape"}), encoding="utf-8")
    assert auth.load_claude_cli_token() is None

    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "claude-env-oauth")
    assert auth.load_claude_cli_token() == "claude-env-oauth"
    assert auth.anthropic_credential_source() == "claude_cli"


def test_oauth_store_precedence_for_claude_and_gemini() -> None:
    from sakthai.oauth import save_oauth_credential

    save_oauth_credential("claude", "saved-claude-oauth")
    save_oauth_credential("gemini", "saved-gemini-oauth")

    assert auth.load_claude_cli_token() == "saved-claude-oauth"
    assert auth.anthropic_credential_source() == "oauth_store"
    assert auth.load_gemini_cli_token() == "saved-gemini-oauth"
    assert auth.gemini_credential_source() == "gemini_cli"


# -- Codex CLI & account ID ------------------------------------------------


def test_codex_cli_token_formats_and_account_id(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.oauth import remove_oauth_credential, save_oauth_credential

    assert auth.load_codex_cli_token() is None
    assert auth.load_codex_account_id() is None

    auth_file = Path(auth._codex_dir()) / "auth.json"
    auth_file.write_text(
        json.dumps(
            {
                "tokens": {
                    "access_token": "codex-nested-tok",
                    "expires_at": _future_ms(),
                    "account_id": "acct-nested",
                }
            }
        ),
        encoding="utf-8",
    )
    assert auth.load_codex_cli_token() == "codex-nested-tok"
    assert auth.load_codex_account_id() == "acct-nested"

    # Expired nested falls through to OPENAI_API_KEY
    auth_file.write_text(
        json.dumps(
            {
                "OPENAI_API_KEY": "sk-codex-fallback",
                "tokens": {"access_token": "expired", "expires_at": 1},
            }
        ),
        encoding="utf-8",
    )
    assert auth.load_codex_cli_token() == "sk-codex-fallback"

    # Top-level access_token and account_id
    auth_file.write_text(
        json.dumps({"access_token": "top-codex-tok", "account_id": "acct-top"}),
        encoding="utf-8",
    )
    assert auth.load_codex_cli_token() == "top-codex-tok"
    assert auth.load_codex_account_id() == "acct-top"

    # Saved oauth store takes precedence over auth.json
    save_oauth_credential("codex", "saved-codex-oauth", account_id="acct-oauth")
    assert auth.load_codex_cli_token() == "saved-codex-oauth"
    assert auth.load_codex_account_id() == "acct-oauth"

    monkeypatch.setenv("CODEX_ACCOUNT_ID", "acct-env")
    assert auth.load_codex_account_id() == "acct-env"
    remove_oauth_credential("codex")


def test_codex_credentials_and_openai_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.oauth import save_oauth_credential

    with pytest.raises(auth.AuthError, match="No Codex credentials found"):
        auth.resolve_codex_credentials()
    assert auth.codex_credential_source() is None
    assert auth.codex_auth_mode() is None

    auth_file = Path(auth._codex_dir()) / "auth.json"
    auth_file.write_text(json.dumps({"access_token": "codex-tok-123"}), encoding="utf-8")
    assert auth.codex_auth_mode() == "chatgpt_oauth"
    assert auth.codex_credential_source() == "codex_cli"
    # ChatGPT subscription OAuth must NOT be sent to OpenAI Chat Completions or custom hosts
    assert auth.openai_credential_source() is None
    assert auth.resolve_codex_credentials() == (
        "https://chatgpt.com/backend-api/codex",
        "codex-tok-123",
    )

    monkeypatch.setenv("OPENAI_BASE_URL", "http://custom-llm.local/v1")
    assert auth.resolve_openai_credentials() == ("http://custom-llm.local/v1", "nokey")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    assert auth.resolve_openai_credentials() == ("http://127.0.0.1:11434/v1", "nokey")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    monkeypatch.setenv("CODEX_API_BASE", "https://codex.proxy/v1/")
    assert auth.resolve_codex_credentials() == ("https://codex.proxy/v1", "codex-tok-123")

    # API key inside ~/.codex/auth.json acts as api_key mode
    auth_file.write_text(json.dumps({"OPENAI_API_KEY": "sk-from-codex-cfg"}), encoding="utf-8")
    assert auth.codex_auth_mode() == "api_key"
    assert auth.openai_credential_source() == "codex_cli"
    assert auth.resolve_openai_credentials() == (
        "https://api.openai.com/v1",
        "sk-from-codex-cfg",
    )

    auth_file.unlink()
    save_oauth_credential("openai", "saved-openai-oauth", auth_type="token", source="manual_token")
    assert auth.openai_credential_source() == "oauth_store"
    assert auth.resolve_openai_credentials() == (
        "https://api.openai.com/v1",
        "saved-openai-oauth",
    )

    # Custom endpoint still receives nokey even when saved OpenAI token exists
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example/v1")
    assert auth.resolve_openai_credentials() == ("https://proxy.example/v1", "nokey")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-direct")
    assert auth.codex_credential_source() == "openai_api_key"
    assert auth.codex_auth_mode() == "api_key"
    assert auth.resolve_codex_credentials() == ("https://codex.proxy/v1", "sk-openai-direct")


# -- OpenCode CLI ----------------------------------------------------------


def test_opencode_cli_token_and_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.oauth import save_oauth_credential

    assert auth.load_opencode_cli_token() is None
    assert auth.opencode_credential_source() is None
    with pytest.raises(auth.AuthError, match="No OpenCode credentials found"):
        auth.resolve_opencode_credentials()

    auth_file = Path(auth._opencode_dir()) / "auth.json"
    auth_file.write_text(
        json.dumps({"anthropic": {"type": "api", "key": "sk-ant-unrelated"}}),
        encoding="utf-8",
    )
    assert auth.load_opencode_cli_token() is None

    auth_file.write_text(
        json.dumps(
            {
                "expired_p": {"type": "oauth", "access": "old", "expires": 1},
                "opencode": {"type": "oauth", "access": "oc-oauth-tok", "expires": _future_ms()},
                "env_p": {"type": "api", "key": "{env:MY_OC_KEY}"},
                "str_p": "plain-string-tok",
                "bad_p": 123,
            }
        ),
        encoding="utf-8",
    )
    assert auth.load_opencode_cli_token() == "oc-oauth-tok"
    assert auth.load_opencode_cli_token("expired_p") is None
    assert auth.load_opencode_cli_token("bad_p") is None
    assert auth.load_opencode_cli_token("str_p") == "plain-string-tok"
    assert auth.load_opencode_cli_token("env_p") is None
    monkeypatch.setenv("MY_OC_KEY", "resolved-from-env")
    assert auth.load_opencode_cli_token("env_p") == "resolved-from-env"

    assert auth.opencode_credential_source() == "opencode_cli"
    assert auth.resolve_opencode_credentials() == ("https://opencode.ai/zen/go/v1", "oc-oauth-tok")

    save_oauth_credential("opencode", "saved-oc-tok")
    assert auth.load_opencode_cli_token() == "saved-oc-tok"

    monkeypatch.setenv("OPENCODE_API_KEY", "oc-env-key")
    monkeypatch.setenv("SAKTHAI_OPENCODE_API_BASE", "https://opencode.ai/zen/v1/")
    assert auth.opencode_credential_source() == "opencode_api_key"
    assert auth.resolve_opencode_credentials() == ("https://opencode.ai/zen/v1", "oc-env-key")


# -- Hugging Face CLI, Copilot, and OpenRouter OAuth -----------------------


def test_hf_cli_token_and_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.oauth import save_oauth_credential

    assert auth.load_hf_cli_token() is None
    tok_file = Path(auth._hf_dir()) / "token"
    tok_file.write_text("", encoding="utf-8")
    assert auth.load_hf_cli_token() is None

    tok_file.write_text("hf_cli_token_123\n", encoding="utf-8")
    assert auth.load_hf_cli_token() == "hf_cli_token_123"
    assert auth.huggingface_credential_source() == "hf_cli"
    assert auth.resolve_huggingface_credentials() == (
        "https://router.huggingface.co/v1",
        "hf_cli_token_123",
    )

    custom_path = tmp_path / "custom_hf_tok"
    custom_path.write_text("hf_custom_path_tok", encoding="utf-8")
    monkeypatch.setenv("HF_TOKEN_PATH", str(custom_path))
    assert auth.load_hf_cli_token() == "hf_custom_path_tok"

    save_oauth_credential("hf", "hf_saved_oauth")
    assert auth.load_hf_cli_token() == "hf_saved_oauth"


def test_copilot_cli_token_and_openrouter_oauth(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.oauth import save_oauth_credential

    assert auth.load_copilot_cli_token() is None
    assert auth.get_credential_source("copilot") is None

    apps = Path(auth._copilot_dir()) / "apps.json"
    apps.write_text(
        json.dumps({"github.com:Iv1": {"oauth_token": "ghu_apps_tok"}}), encoding="utf-8"
    )
    assert auth.load_copilot_cli_token() == "ghu_apps_tok"
    assert auth.get_credential_source("github-copilot") == "copilot_cli"

    hosts = Path(auth._copilot_dir()) / "hosts.json"
    hosts.write_text(
        json.dumps({"bad": "val", "github.com": {"oauth_token": "ghu_hosts_tok"}}), encoding="utf-8"
    )
    assert auth.load_copilot_cli_token() == "ghu_hosts_tok"

    save_oauth_credential("copilot", "ghu_saved_oauth")
    assert auth.load_copilot_cli_token() == "ghu_saved_oauth"

    save_oauth_credential("openrouter", "sk-or-pkce-key", base_url="https://openrouter.ai/api/v1")
    assert auth.gateway_credential_source() == "openrouter_oauth"
    assert auth.resolve_gateway_credentials() == ("https://openrouter.ai/api/v1", "sk-or-pkce-key")


def test_get_credential_source_new_providers_and_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.oauth import save_oauth_credential

    save_oauth_credential("codex", "codex-tok")
    save_oauth_credential("opencode", "oc-tok")
    assert auth.get_credential_source("openai-codex") == "codex_cli"
    assert auth.get_credential_source("opencode-go") == "opencode_cli"
    assert auth.get_credential_source("ollama") == "ollama_default"
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    assert auth.get_credential_source("ollama") == "ollama_host"


def test_codex_jwt_expiry_url_scoping_gateway_origin_and_opencode_zen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import base64

    from sakthai.oauth import login_provider, save_oauth_credential

    def _make_jwt(payload: dict[str, object]) -> str:
        hdr = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode("ascii")
        body = (
            base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8"))
            .rstrip(b"=")
            .decode("ascii")
        )
        return f"{hdr}.{body}.sig"

    # Codex JWT exp validation: expired rejected, future accepted with expires_at
    expired_jwt = _make_jwt({"exp": 100})
    future_exp = int(time.time()) + 3600
    future_jwt = _make_jwt({"exp": future_exp})

    auth_file = Path(auth._codex_dir()) / "auth.json"
    auth_file.write_text(json.dumps({"tokens": {"access_token": expired_jwt}}), encoding="utf-8")
    assert auth.load_codex_cli_token() is None

    auth_file.write_text(json.dumps({"tokens": {"access_token": future_jwt}}), encoding="utf-8")
    rec = auth._read_codex_cli_file_record()
    assert rec is not None
    assert rec["access_token"] == future_jwt
    assert rec["expires_at"] == future_exp * 1000

    # Codex ChatGPT OAuth ignores generic OPENAI_BASE_URL / OPENAI_API_BASE
    monkeypatch.setenv("OPENAI_BASE_URL", "https://custom-proxy.example/v1")
    assert auth.resolve_codex_credentials() == (
        "https://chatgpt.com/backend-api/codex",
        future_jwt,
    )
    monkeypatch.setenv("CODEX_API_BASE", "https://codex-dedicated.example/v1/")
    assert auth.resolve_codex_credentials() == (
        "https://codex-dedicated.example/v1",
        future_jwt,
    )
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("CODEX_API_BASE", raising=False)

    # OpenRouter saved OAuth reused when SAKTHAI_GATEWAY_URL matches origin, skipped otherwise
    save_oauth_credential("openrouter", "sk-or-saved", base_url="https://openrouter.ai/api/v1")
    monkeypatch.setenv("SAKTHAI_GATEWAY_URL", "https://openrouter.ai/api/v1/")
    assert auth.resolve_gateway_credentials() == ("https://openrouter.ai/api/v1", "sk-or-saved")
    monkeypatch.setenv("SAKTHAI_GATEWAY_URL", "https://other-gateway.local/v1")
    assert auth.resolve_gateway_credentials() == ("https://other-gateway.local/v1", "nokey")
    monkeypatch.delenv("SAKTHAI_GATEWAY_URL", raising=False)

    # OpenCode Zen preserves /zen/v1 base URL; env override still wins
    login_provider("opencode-zen", method="token", token="zen-secret-tok")
    assert auth.resolve_opencode_credentials() == ("https://opencode.ai/zen/v1", "zen-secret-tok")
    monkeypatch.setenv("SAKTHAI_OPENCODE_API_BASE", "https://custom-oc.example/v1")
    assert auth.resolve_opencode_credentials() == ("https://custom-oc.example/v1", "zen-secret-tok")


def test_gateway_saved_token_matches_effective_default_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sakthai.oauth import save_oauth_credential

    for var in ("SAKTHAI_GATEWAY_TOKEN", "SAKTHAI_GATEWAY_BEARER_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    save_oauth_credential("gateway", "or-tok", base_url="https://openrouter.ai/api/v1")

    monkeypatch.setenv("SAKTHAI_GATEWAY_URL", "https://OpenRouter.ai:443/api/v1")
    assert auth.resolve_gateway_credentials()[1] == "or-tok"

    for other in (
        "https://openrouter.ai:8443/api/v1",  # different port
        "http://openrouter.ai/api/v1",  # different scheme
        "https://openrouter.ai:bad/api/v1",  # unparsable port
        "ftp://openrouter.ai/api/v1",  # no default port
    ):
        monkeypatch.setenv("SAKTHAI_GATEWAY_URL", other)
        assert auth.resolve_gateway_credentials()[1] == "nokey", other


def test_opencode_env_key_never_pairs_with_saved_zen_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from sakthai.oauth import save_oauth_credential

    save_oauth_credential("opencode", "zen-key", base_url="https://opencode.ai/zen/v1")
    assert auth.resolve_opencode_credentials() == ("https://opencode.ai/zen/v1", "zen-key")

    monkeypatch.setenv("OPENCODE_API_KEY", "go-env-key")
    assert auth.resolve_opencode_credentials() == ("https://opencode.ai/zen/go/v1", "go-env-key")
