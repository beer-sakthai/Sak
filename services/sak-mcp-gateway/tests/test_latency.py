"""Latency guards for the gateway's request path.

The Entra JWKS fetch used to run on the event loop, so one slow identity
provider stalled every other request. These tests pin the fix: token
validation must happen off the loop, and the JWKS client must carry the
configured timeout instead of the PyJWT default of 30 seconds.
"""

from __future__ import annotations

import threading
import time

import jwt
import pytest
from fastapi.testclient import TestClient
from sak_mcp_gateway.auth import EntraJWTValidator
from sak_mcp_gateway.config import GatewayConfig
from sak_mcp_gateway.gateway import create_app


def _cfg(**overrides: object) -> GatewayConfig:
    base = {
        "entra_tenant_id": "test-tenant",
        "entra_audience": "api://test-audience",
        "entra_required_scope": "Sak.Read",
        "public_host": "mcp.example.com",
        "mock_auth": True,
        "runtime_environment": "test",
    }
    base.update(overrides)
    return GatewayConfig(**base)  # type: ignore[arg-type]


def _token() -> str:
    payload = {"aud": "api://test-audience", "sub": "user-456", "scp": "Sak.Read"}
    return jwt.encode(payload, "mock-test-secret-key-with-at-least-32-bytes!", algorithm="HS256")


def test_jwks_client_uses_configured_timeout() -> None:
    validator = EntraJWTValidator(_cfg(jwks_timeout=1.5, jwks_lifespan=120))
    client = validator.jwks_client
    # Not the PyJWT default of 30 s: a hung IdP must not hold a request slot.
    assert client.timeout == 1.5
    assert client.jwk_set_cache.lifespan == 120
    # Unknown-`kid` tokens must not force a JWKS refresh on every request.
    assert client.cooldown_duration == 30
    # The same client instance is reused, so the cache survives across requests.
    assert validator.jwks_client is client


def test_health_reports_placeholder_config_as_unauthenticated() -> None:
    app = create_app(
        _cfg(
            entra_audience="api://YOUR_DOMAIN.example",
            public_host="YOUR_DOMAIN.example",
        )
    )
    with TestClient(app) as client:
        data = client.get("/health").json()
    assert data["auth_configured"] is False


def test_health_reports_real_config_as_authenticated() -> None:
    app = create_app(_cfg())
    with TestClient(app) as client:
        data = client.get("/health").json()
    assert data["auth_configured"] is True


def test_health_ignores_public_host_and_lowercase_placeholder_audience() -> None:
    app = create_app(
        _cfg(
            entra_audience="api://your-domain.example",
            public_host="mcp.your-domain.example",
        )
    )
    with TestClient(app) as client:
        data = client.get("/health").json()
    assert data["auth_configured"] is False


def test_health_reports_real_auth_with_placeholder_public_host() -> None:
    app = create_app(_cfg(public_host="YOUR_DOMAIN.example"))
    with TestClient(app) as client:
        data = client.get("/health").json()
    assert data["auth_configured"] is True


@pytest.mark.parametrize(
    "tenant", ["your-entra-tenant-id-or-common", "your-entra-tenant-id", "common", "Organizations"]
)
def test_health_reports_unusable_tenant_as_unauthenticated(tenant: str) -> None:
    app = create_app(_cfg(entra_tenant_id=tenant))
    with TestClient(app) as client:
        data = client.get("/health").json()
    assert data["auth_configured"] is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"entra_audience": ""},
        {"entra_audience": "   "},
        {"entra_tenant_id": ""},
        {"entra_tenant_id": "\t"},
        # A blank scope makes _verify_scopes() return early, i.e. no permission
        # check at all, so it must not look like a configured deployment.
        {"entra_required_scope": ""},
        {"entra_required_scope": "   "},
    ],
)
def test_health_reports_blank_entra_inputs_as_unauthenticated(
    overrides: dict[str, object],
) -> None:
    """A blank Entra value is not a configured one, even though it is not a placeholder."""
    app = create_app(_cfg(**overrides))
    with TestClient(app) as client:
        data = client.get("/health").json()
    assert data["auth_configured"] is False


def test_health_reports_configured_entra_inputs_as_authenticated() -> None:
    app = create_app(_cfg(entra_audience=" api://prod-audience "))
    with TestClient(app) as client:
        data = client.get("/health").json()
    assert data["auth_configured"] is True


def test_slow_token_validation_does_not_block_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow validator must not stall unrelated requests on the same app.

    Both requests go through one client, so they share one event loop — that
    is what makes this a regression guard: with the validator called inline,
    the blocking fetch stalls the loop and /health waits behind it.
    """
    app = create_app(_cfg())
    slow_started = threading.Event()
    release = threading.Event()

    def slow_validate(self: EntraJWTValidator, token: str) -> dict:
        slow_started.set()
        release.wait(timeout=10)
        return {"scp": "Sak.Read"}

    monkeypatch.setattr(EntraJWTValidator, "validate_token", slow_validate)

    headers = {"Authorization": f"Bearer {_token()}"}

    with TestClient(app) as client:

        def slow_request() -> None:
            client.post(
                "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            )

        worker = threading.Thread(target=slow_request, daemon=True)
        worker.start()
        assert slow_started.wait(timeout=5), "slow validator never started"

        # While the slow validation is in flight, /health must still answer fast.
        start = time.perf_counter()
        resp = client.get("/health")
        elapsed_ms = (time.perf_counter() - start) * 1000
        release.set()
        worker.join(timeout=10)

    assert resp.status_code == 200
    assert elapsed_ms < 500, f"/health blocked for {elapsed_ms:.0f} ms"


def test_mock_auth_path_still_validates_scopes() -> None:
    validator = EntraJWTValidator(_cfg())
    claims = validator.validate_token(_token())
    assert claims["scp"] == "Sak.Read"


def test_missing_scope_is_rejected() -> None:
    validator = EntraJWTValidator(_cfg())
    payload = {"aud": "api://test-audience", "sub": "user-456", "scp": "Other.Scope"}
    token = jwt.encode(payload, "mock-test-secret-key-with-at-least-32-bytes!", algorithm="HS256")
    from sak_mcp_gateway.auth import AuthenticationError

    with pytest.raises(AuthenticationError):
        validator.validate_token(token)
