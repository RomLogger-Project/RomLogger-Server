"""Candidate A: official MCP Python SDK (mcp 1.x) as an OAuth *resource server only*.

- The SDK serves RFC 9728 protected resource metadata and returns 401/403 with
  WWW-Authenticate. Token issuance is left to an external IdP (Entra ID etc.).
- JWTVerifier validates signature (JWKS), iss, aud, exp/nbf and scopes.
- One tool returning a fixed synthetic payload. No product DB, no real data.
"""
from __future__ import annotations

import hmac
import time
from typing import Any

import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP

SYNTHETIC = {
    "source_kind": "synthetic",
    "vehicle_id": "00000000-0000-4000-8000-000000000001",
    "captured_at": "2026-01-01T00:00:00Z",
    "values": {"engine_speed": {"value": 3200.0, "unit": "rpm"}},
    "note": "fixed synthetic sample for S3-A auth spike",
}


class JWTVerifier(TokenVerifier):
    """Validate an RS256 JWT access token against a JWKS (Entra ID compatible shape)."""

    def __init__(self, *, jwks_url: str, issuer: str, audience: str, scope_claims=("scp", "scope")):
        self._jwks = jwt.PyJWKClient(jwks_url, cache_keys=True)
        self._issuer = issuer
        self._audience = audience
        self._scope_claims = scope_claims

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            key = self._jwks.get_signing_key_from_jwt(token).key
            claims: dict[str, Any] = jwt.decode(
                token, key, algorithms=["RS256"], audience=self._audience, issuer=self._issuer,
                options={"require": ["exp", "iss", "aud"]}, leeway=0,
            )
        except Exception:  # any failure -> unauthenticated (401), never details to client
            return None
        scopes: list[str] = []
        for c in self._scope_claims:
            if isinstance(claims.get(c), str):
                scopes += claims[c].split()
        return AccessToken(
            token=token,
            client_id=str(claims.get("azp") or claims.get("appid") or claims.get("client_id") or ""),
            scopes=scopes,
            expires_at=int(claims["exp"]),
            resource=self._audience,  # audience already enforced by jwt.decode
            subject=claims.get("sub"),
            claims={"iss": claims["iss"]},
        )


class StaticBearerVerifier(TokenVerifier):
    """Fixed bearer token for clients that can send custom headers (NOT ChatGPT)."""

    def __init__(self, secret: str, scopes: list[str]):
        if len(secret) < 32:
            raise ValueError("static token too short")
        self._secret = secret
        self._scopes = scopes

    async def verify_token(self, token: str) -> AccessToken | None:
        if hmac.compare_digest(token.encode(), self._secret.encode()):
            return AccessToken(token="static", client_id="static-bearer", scopes=self._scopes,
                               expires_at=int(time.time()) + 3600)
        return None


def build(*, resource_url: str, issuer: str, verifier: TokenVerifier,
          required_scopes: list[str]) -> FastMCP:
    mcp = FastMCP(
        "s3a-spike",
        stateless_http=True,
        json_response=True,
        token_verifier=verifier,
        auth=AuthSettings(
            issuer_url=issuer,
            resource_server_url=resource_url,
            required_scopes=required_scopes,
            validate_token_resource=False,  # audience is checked by the verifier itself
        ),
    )

    @mcp.tool()
    def get_synthetic_status() -> dict:
        """Return one fixed synthetic telemetry sample (no DB, no real data)."""
        return SYNTHETIC

    return mcp
