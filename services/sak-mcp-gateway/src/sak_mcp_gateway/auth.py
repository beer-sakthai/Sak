"""Microsoft Entra ID (Azure AD) JWT token authentication and scope verification."""

from __future__ import annotations

import jwt
from jwt import PyJWKClient

from sak_mcp_gateway.config import GatewayConfig

#: Aliases that match any tenant, so no single issuer can be checked for them.
MULTI_TENANT_ALIASES = {"common", "organizations", "consumers"}


class AuthenticationError(Exception):
    """Raised when JWT verification fails."""


class EntraJWTValidator:
    """Validates Entra ID OAuth 2.0 access tokens."""

    def __init__(self, config: GatewayConfig) -> None:
        self.config = config
        # Entra writes the tenant GUID in lowercase in every issuer.
        self._tenant = config.entra_tenant_id.strip().lower()
        self._jwks_url = f"https://login.microsoftonline.com/{self._tenant}/discovery/v2.0/keys"
        self._jwks_client: PyJWKClient | None = None

    @property
    def jwks_client(self) -> PyJWKClient:
        if self._jwks_client is None:
            # The timeouts matter: this client performs a network fetch, and the
            # gateway calls it from a worker thread. A short timeout keeps a
            # hung identity provider from occupying a request slot for the
            # PyJWT default of 30 seconds, and `cooldown_duration` (PyJWT
            # >= 2.10) stops an unknown-`kid` token from forcing a refresh on
            # every single request.
            self._jwks_client = PyJWKClient(
                self._jwks_url,
                timeout=self.config.jwks_timeout,
                lifespan=self.config.jwks_lifespan,
                cooldown_duration=30,
            )
        return self._jwks_client

    def validate_token(self, token: str) -> dict:
        """Validate bearer token and verify required delegated scopes."""
        if not token:
            raise AuthenticationError("Authorization token is missing")

        if self.config.mock_auth:
            try:
                claims = jwt.decode(token, options={"verify_signature": False})
            except Exception as err:
                raise AuthenticationError(f"Malformed JWT token: {err}") from err
            self._verify_scopes(claims)
            return claims

        tenant = self._tenant
        if not tenant or tenant in MULTI_TENANT_ALIASES:
            raise AuthenticationError("ENTRA_TENANT_ID must be a single tenant ID")

        try:
            signing_key = self.jwks_client.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self.config.entra_audience,
                # v2.0 and v1.0 access tokens name the same tenant differently.
                issuer=[
                    f"https://login.microsoftonline.com/{tenant}/v2.0",
                    f"https://sts.windows.net/{tenant}/",
                ],
                options={
                    "verify_exp": True,
                    "verify_aud": True,
                },
            )
        except jwt.PyJWTError as err:
            raise AuthenticationError(f"Invalid JWT: {err}") from err

        self._verify_scopes(claims)
        return claims

    def _verify_scopes(self, claims: dict) -> None:
        required_scope = (self.config.entra_required_scope or "").strip()
        if not required_scope:
            raise AuthenticationError("ENTRA_REQUIRED_SCOPE must be configured")

        # Scopes can appear as space-delimited string in 'scp' or list in 'roles'
        raw_scp = claims.get("scp", "")
        scopes = set(raw_scp.split()) if isinstance(raw_scp, str) else set()
        roles = set(claims.get("roles", []))

        all_permissions = scopes | roles
        if required_scope not in all_permissions:
            raise AuthenticationError(
                f"Token lacks required scope '{required_scope}'. Present permissions: {sorted(all_permissions)}"
            )
