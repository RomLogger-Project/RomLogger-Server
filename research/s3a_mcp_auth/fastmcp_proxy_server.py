"""Candidate B: standalone FastMCP OAuthProxy in front of an upstream IdP without DCR/CIMD.

The proxy presents an MCP-compliant authorization server to the client (DCR + CIMD, PKCE S256,
consent screen), keeps the single statically registered upstream client (Entra ID in
production, a dummy OIDC mock in tests) and issues its own short-lived JWT bound to the MCP
resource. Upstream tokens never reach the client (no token passthrough).
"""
from __future__ import annotations

from fastmcp import FastMCP
from fastmcp.server.auth.oauth_proxy import OAuthProxy

SYNTHETIC = {
    "source_kind": "synthetic",
    "vehicle_id": "00000000-0000-4000-8000-000000000001",
    "captured_at": "2026-01-01T00:00:00Z",
    "values": {"engine_speed": {"value": 3200.0, "unit": "rpm"}},
    "note": "fixed synthetic sample for S3-A auth spike",
}

CHATGPT_REDIRECTS = [
    # Documented ChatGPT redirect URIs (developers.openai.com/plugins/build/auth)
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://chatgpt.com/connector/oauth/*",
]


def build(*, base_url: str, upstream: dict, token_verifier, storage, jwt_signing_key: str,
          access_ttl: int | None = None) -> FastMCP:
    auth = OAuthProxy(
        upstream_authorization_endpoint=upstream["authorization_endpoint"],
        upstream_token_endpoint=upstream["token_endpoint"],
        upstream_client_id=upstream["client_id"],
        upstream_client_secret=upstream["client_secret"],
        token_verifier=token_verifier,
        base_url=base_url,
        allowed_client_redirect_uris=CHATGPT_REDIRECTS,
        client_storage=storage,
        jwt_signing_key=jwt_signing_key,
        require_authorization_consent=True,
        fastmcp_access_token_expiry_seconds=access_ttl,
    )
    mcp = FastMCP("s3a-spike-proxy", auth=auth)

    @mcp.tool()
    def get_synthetic_status() -> dict:
        """Return one fixed synthetic telemetry sample (no DB, no real data)."""
        return SYNTHETIC

    return mcp


def build_azure(*, base_url: str, tenant_id: str, client_id: str, client_secret: str,
                identifier_uri: str, storage, jwt_signing_key: str) -> FastMCP:
    """Production-shaped Entra ID configuration (only exercised offline in tests)."""
    from fastmcp.server.auth.providers.azure import AzureProvider

    auth = AzureProvider(
        client_id=client_id, client_secret=client_secret, tenant_id=tenant_id,
        base_url=base_url, identifier_uri=identifier_uri, required_scopes=["telemetry.read"],
        allowed_client_redirect_uris=CHATGPT_REDIRECTS, client_storage=storage,
        jwt_signing_key=jwt_signing_key, require_authorization_consent=True,
    )
    mcp = FastMCP("s3a-spike-azure", auth=auth)

    @mcp.tool()
    def get_synthetic_status() -> dict:
        """Return one fixed synthetic telemetry sample."""
        return SYNTHETIC

    return mcp
