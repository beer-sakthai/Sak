"""Hypothesis property-based tests for pure security parsers and redaction."""

from __future__ import annotations

import string

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sakthai import config
from sakthai.giturl import validate_git_url
from sakthai.mcp.http import origin_is_allowed

_SETTINGS = settings(max_examples=75, deadline=None)

_WS = st.text(alphabet=" \t\n\r", min_size=0, max_size=4)
_HOST_LABEL = st.text(alphabet=string.ascii_lowercase + string.digits, min_size=2, max_size=12)
_TOKEN_ALNUM = st.text(alphabet=string.ascii_letters + string.digits, min_size=24, max_size=36)


@_SETTINGS
@given(ws=st.text(alphabet=" \t\n\r", min_size=0, max_size=10))
def test_validate_git_url_rejects_empty_or_whitespace(ws: str) -> None:
    with pytest.raises(ValueError, match="non-empty"):
        validate_git_url(ws)


@_SETTINGS
@given(
    lead=_WS,
    tail=_WS,
    flag=st.text(alphabet=string.ascii_letters + string.digits + "-_=/", min_size=0, max_size=30),
)
def test_validate_git_url_rejects_leading_dash_option_smuggling(
    lead: str, tail: str, flag: str
) -> None:
    with pytest.raises(ValueError, match="must not start with '-'"):
        validate_git_url(f"{lead}-{flag}{tail}")


@_SETTINGS
@given(
    lead=_WS,
    first=st.sampled_from(list(string.ascii_letters)),
    helper_rest=st.text(
        alphabet=string.ascii_letters + string.digits + "+.-", min_size=0, max_size=8
    ),
    payload=st.text(
        alphabet=string.ascii_letters + string.digits + " /_-", min_size=1, max_size=24
    ),
)
def test_validate_git_url_rejects_helper_transports(
    lead: str, first: str, helper_rest: str, payload: str
) -> None:
    candidate = f"{lead}{first}{helper_rest}::{payload}"
    with pytest.raises(ValueError, match="remote-helper"):
        validate_git_url(candidate)


@_SETTINGS
@given(
    scheme=st.text(alphabet=string.ascii_letters + string.digits + "+.-", min_size=1, max_size=12)
    .filter(lambda s: s.lower() not in {"http", "https", "ssh", "git", "file"})
    .filter(lambda s: "::" not in s and not s.startswith("-")),
    rest=st.text(alphabet=string.ascii_lowercase + string.digits + "./_-", min_size=1, max_size=30),
)
def test_validate_git_url_rejects_unsupported_schemes(scheme: str, rest: str) -> None:
    with pytest.raises(ValueError, match="unsupported git URL scheme"):
        validate_git_url(f"{scheme}://{rest}")


@_SETTINGS
@given(
    lead=_WS,
    tail=_WS,
    scheme=st.sampled_from(["http", "https", "ssh", "git", "file", "HTTPS"]),
    host=_HOST_LABEL,
    repo=_HOST_LABEL,
)
def test_validate_git_url_accepts_allowed_schemes_and_strips(
    lead: str, tail: str, scheme: str, host: str, repo: str
) -> None:
    raw = f"{lead}{scheme}://{host}.example/{repo}.git{tail}"
    assert validate_git_url(raw) == raw.strip()


@_SETTINGS
@given(
    text=st.text(max_size=120),
    prefix=st.sampled_from(["sk-ant-api03-", "ghp_", "hf_", "rk_live_", "pk_live_", "ck_live_"]),
    body=_TOKEN_ALNUM,
)
def test_redact_secrets_is_idempotent_and_masks_known_prefixes(
    text: str, prefix: str, body: str
) -> None:
    token = f"{prefix}{body}"
    combined = f"{text} {token} {text}"
    redacted = config.redact_secrets(combined)
    assert token not in redacted
    assert "[REDACTED]" in redacted
    assert config.redact_secrets(redacted) == redacted


@_SETTINGS
@given(
    kind=st.sampled_from(["AKIA", "ASIA"]),
    suffix=st.text(alphabet=string.ascii_uppercase + string.digits, min_size=16, max_size=16),
    surround=st.text(alphabet=string.ascii_letters + " ", min_size=0, max_size=20),
)
def test_redact_secrets_masks_aws_access_keys(kind: str, suffix: str, surround: str) -> None:
    token = f"{kind}{suffix}"
    out = config.redact_secrets(f"{surround} {token} {surround}")
    assert token not in out
    assert "[REDACTED]" in out


@_SETTINGS
@given(
    secret=st.text(
        alphabet=string.ascii_letters + string.digits + "!@#$%^&*", min_size=8, max_size=28
    ).filter(lambda s: s not in "[REDACTED]"),
    before=st.text(alphabet=string.ascii_letters + " ", min_size=0, max_size=20),
    after=st.text(alphabet=string.ascii_letters + " ", min_size=0, max_size=20),
)
def test_redact_secrets_masks_registered_runtime_secrets(
    secret: str, before: str, after: str
) -> None:
    saved_extra = set(config._EXTRA_SECRETS)
    saved_dirty = config._secrets_dirty
    try:
        config.register_secret(secret)
        out = config.redact_secrets(f"{before}{secret}{after}")
        assert secret not in out
        assert "[REDACTED]" in out
    finally:
        config._EXTRA_SECRETS.clear()
        config._EXTRA_SECRETS.update(saved_extra)
        config._secrets_dirty = True
        _ = saved_dirty


@_SETTINGS
@given(
    key_type=st.sampled_from(["RSA PRIVATE KEY", "EC PRIVATE KEY", "OPENSSH PRIVATE KEY"]),
    pem_body=st.text(
        alphabet=string.ascii_letters + string.digits + "+/=\n", min_size=16, max_size=80
    ),
)
def test_redact_secrets_masks_pem_private_keys(key_type: str, pem_body: str) -> None:
    pem = f"-----BEGIN {key_type}-----\n{pem_body}\n-----END {key_type}-----"
    out = config.redact_secrets(f"prefix {pem} suffix")
    assert f"BEGIN {key_type}" not in out
    assert "[REDACTED PRIVATE KEY]" in out


@_SETTINGS
@given(
    b2=st.integers(min_value=0, max_value=255),
    b3=st.integers(min_value=0, max_value=255),
    b4=st.integers(min_value=1, max_value=254),
    port=st.integers(min_value=1, max_value=65535),
)
def test_origin_is_allowed_accepts_loopback_ips_and_localhost(
    b2: int, b3: int, b4: int, port: int
) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("SAKTHAI_MCP_HTTP_ORIGIN", raising=False)
        assert origin_is_allowed(f"http://127.{b2}.{b3}.{b4}:{port}") is True
        assert origin_is_allowed(f"http://localhost:{port}") is True
        assert origin_is_allowed(f"https://localhost.localdomain:{port}") is True


@_SETTINGS
@given(
    domain=_HOST_LABEL,
    tld=_HOST_LABEL,
    port=st.integers(min_value=1, max_value=65535),
)
def test_origin_is_allowed_rejects_loopback_lookalikes_and_missing_hosts(
    domain: str, tld: str, port: int
) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("SAKTHAI_MCP_HTTP_ORIGIN", raising=False)
        assert origin_is_allowed(f"https://localhost.{domain}.{tld}:{port}") is False
        assert origin_is_allowed(f"https://127.0.0.1.{domain}.{tld}:{port}") is False
        assert origin_is_allowed(f"http://{domain}localhost.{tld}:{port}") is False
        assert origin_is_allowed("null") is False
        assert origin_is_allowed("opaque") is False
        assert origin_is_allowed("file:///etc/passwd") is False


@_SETTINGS
@given(host=_HOST_LABEL, evil=_HOST_LABEL)
def test_origin_is_allowed_enforces_exact_host_from_allowlist(host: str, evil: str) -> None:
    allowed = f"{host}.internal"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SAKTHAI_MCP_HTTP_ORIGIN", allowed)
        assert origin_is_allowed(f"https://{allowed}:8443") is True
        assert origin_is_allowed(f"https://{evil}.{allowed}") is False
        assert origin_is_allowed(f"https://{allowed}.{evil}") is False


@_SETTINGS
@given(
    ids=st.lists(st.integers(min_value=1, max_value=10**12), min_size=0, max_size=12),
    seps=st.lists(st.sampled_from([",", " ", " , ", "\n", "\t", ",\n  "]), min_size=1, max_size=6),
)
def test_telegram_allowed_user_ids_round_trips_mixed_delimiters(
    ids: list[int], seps: list[str]
) -> None:
    joined = "".join(
        f"{item}{seps[idx % len(seps)]}" if idx < len(ids) - 1 else str(item)
        for idx, item in enumerate(ids)
    )
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TELEGRAM_ALLOWED_USER_IDS", joined)
        assert config.telegram_allowed_user_ids() == ids


@_SETTINGS
@given(
    ids=st.lists(st.integers(min_value=1, max_value=10**9), min_size=1, max_size=6),
    junk=st.lists(
        st.text(alphabet=string.ascii_letters + "@!#$", min_size=1, max_size=8),
        min_size=1,
        max_size=6,
    ),
)
def test_telegram_allowed_user_ids_ignores_non_numeric_tokens(
    ids: list[int], junk: list[str]
) -> None:
    tokens: list[str] = []
    for idx in range(max(len(ids), len(junk))):
        if idx < len(junk):
            tokens.append(junk[idx])
        if idx < len(ids):
            tokens.append(str(ids[idx]))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TELEGRAM_ALLOWED_USER_IDS", ", ".join(tokens))
        assert config.telegram_allowed_user_ids() == ids
