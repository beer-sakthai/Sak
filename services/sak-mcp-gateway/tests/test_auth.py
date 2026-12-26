"""Tests for Microsoft Entra ID JWT authentication in sak_mcp_gateway."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sak_mcp_gateway.auth import AuthenticationError, EntraJWTValidator
from sak_mcp_gateway.config import GatewayConfig


@pytest.fixture
def test_config() -> GatewayConfig:
    return GatewayConfig(
        entra_tenant_id="test-tenant-id",
        entra_audience="api://test-audience",
        entra_required_scope="Sak.Read",
        public_host="test.example.com",
        mock_auth=True,
        runtime_environment="test",
    )


def test_mock_auth_is_rejected_outside_test_or_development() -> None:
    with pytest.raises(ValueError, match="MOCK_AUTH"):
        GatewayConfig(
            entra_tenant_id="test-tenant-id",
            entra_audience="api://test-audience",
            entra_required_scope="Sak.Read",
            public_host="test.example.com",
            mock_auth=True,
        )


@pytest.fixture
def validator(test_config: GatewayConfig) -> EntraJWTValidator:
    return EntraJWTValidator(test_config)


def test_empty_token_raises_error(validator: EntraJWTValidator) -> None:
    with pytest.raises(AuthenticationError, match="token is missing"):
        validator.validate_token("")


def test_malformed_token_raises_error(validator: EntraJWTValidator) -> None:
    with pytest.raises(AuthenticationError, match="Malformed JWT"):
        validator.validate_token("not-a-real-jwt")


def test_valid_token_with_required_scope(validator: EntraJWTValidator) -> None:
    payload = {
        "aud": "api://test-audience",
        "iss": "https://login.microsoftonline.com/test-tenant-id/v2.0",
        "sub": "user-123",
        "scp": "Sak.Read User.Read",
    }
    token = jwt.encode(payload, "mock-test-secret-key-with-at-least-32-bytes!", algorithm="HS256")
    claims = validator.validate_token(token)
    assert claims["sub"] == "user-123"
    assert "Sak.Read" in claims["scp"]


def test_token_with_roles_claim(validator: EntraJWTValidator) -> None:
    payload = {
        "aud": "api://test-audience",
        "roles": ["Sak.Read"],
    }
    token = jwt.encode(payload, "mock-test-secret-key-with-at-least-32-bytes!", algorithm="HS256")
    claims = validator.validate_token(token)
    assert claims["roles"] == ["Sak.Read"]


def test_missing_required_scope_raises_error(validator: EntraJWTValidator) -> None:
    payload = {
        "aud": "api://test-audience",
        "scp": "User.Read Mail.Read",
    }
    token = jwt.encode(payload, "mock-test-secret-key-with-at-least-32-bytes!", algorithm="HS256")
    with pytest.raises(AuthenticationError, match="lacks required scope 'Sak.Read'"):
        validator.validate_token(token)


def _signed_validator(
    monkeypatch: pytest.MonkeyPatch, tenant: str
) -> tuple[EntraJWTValidator, Any]:
    """A production validator whose JWKS lookup returns a locally generated key."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    validator = EntraJWTValidator(
        GatewayConfig(
            entra_tenant_id=tenant,
            entra_audience="api://test-audience",
            entra_required_scope="Sak.Read",
            public_host="test.example.com",
        )
    )
    jwks = SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=key.public_key())
    )
    monkeypatch.setattr(validator, "_jwks_client", jwks)
    return validator, key


def _access_token(key: Any, issuer: str | None) -> str:
    claims = {"aud": "api://test-audience", "scp": "Sak.Read", "exp": int(time.time()) + 60}
    if issuer is not None:
        claims["iss"] = issuer
    return jwt.encode(claims, key, algorithm="RS256")


@pytest.mark.parametrize(
    "issuer",
    ["https://login.microsoftonline.com/tenant-a/v2.0", "https://sts.windows.net/tenant-a/"],
)
def test_token_from_the_configured_tenant_is_accepted(
    monkeypatch: pytest.MonkeyPatch, issuer: str
) -> None:
    validator, key = _signed_validator(monkeypatch, "tenant-a")
    assert validator.validate_token(_access_token(key, issuer))["iss"] == issuer


@pytest.mark.parametrize("issuer", ["https://login.microsoftonline.com/tenant-b/v2.0", None])
def test_token_from_another_tenant_is_refused(
    monkeypatch: pytest.MonkeyPatch, issuer: str | None
) -> None:
    validator, key = _signed_validator(monkeypatch, "tenant-a")
    with pytest.raises(AuthenticationError, match="Invalid JWT"):
        validator.validate_token(_access_token(key, issuer))


@pytest.mark.parametrize("tenant", ["common", "Organizations", "consumers", " "])
def test_multi_tenant_alias_is_refused(monkeypatch: pytest.MonkeyPatch, tenant: str) -> None:
    validator, key = _signed_validator(monkeypatch, tenant)
    token = _access_token(key, f"https://login.microsoftonline.com/{tenant}/v2.0")
    with pytest.raises(AuthenticationError, match="ENTRA_TENANT_ID"):
        validator.validate_token(token)


def test_tenant_id_case_and_spaces_do_not_matter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Entra issues tokens with a lowercase tenant GUID, however the operator typed it."""
    validator, key = _signed_validator(monkeypatch, " TENANT-A ")
    issuer = "https://login.microsoftonline.com/tenant-a/v2.0"
    assert validator.validate_token(_access_token(key, issuer))["iss"] == issuer
    assert "/tenant-a/discovery" in validator._jwks_url


@pytest.mark.parametrize("required_scope", ["", "   ", "\t\n"])
def test_empty_or_whitespace_required_scope_fails_closed(required_scope: str) -> None:
    config = GatewayConfig(
        entra_tenant_id="test-tenant-id",
        entra_audience="api://test-audience",
        entra_required_scope=required_scope,
        public_host="test.example.com",
        mock_auth=True,
        runtime_environment="test",
    )
    validator = EntraJWTValidator(config)
    token = jwt.encode(
        {"aud": "api://test-audience", "scp": "Sak.Read"},
        "mock-test-secret-key-with-at-least-32-bytes!",
        algorithm="HS256",
    )
    with pytest.raises(AuthenticationError, match="ENTRA_REQUIRED_SCOPE"):
        validator.validate_token(token)
