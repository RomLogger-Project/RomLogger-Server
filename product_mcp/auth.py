"""OAuth for the product MCP: FastMCP OAuth proxy in front of a single upstream IdP.

* ``entra``: ``AzureProvider`` (single tenant, ``api://<client_id>`` scopes).
  Entra lacks S256 metadata / DCR / CIMD that ChatGPT requires; the proxy
  supplies them while Entra only sees one statically registered client
  (S3-A report, docs/research/2026-12-19_mcp_auth_spike.md).
* ``local``: the Web Console of the same installation (its accounts, and its SSO when set
  up there). It issues opaque tokens (romlogger_web/auth/ai_login.py) that are checked with
  it on every request, so disabling an account ends its AI connections at once.
* ``oidc``: ``OIDCProxy`` against any standards OIDC provider; used with an
  OSS mock IdP in tests. Upstream ``id_token`` is verified via the provider's
  JWKS (signature, issuer, audience=client_id, expiry).

The MCP client only ever receives tokens signed by this service (audience =
this MCP resource). Upstream tokens are kept encrypted in the persistent
store and are never passed through. Client registrations, refresh tokens and
upstream tokens survive restarts as long as ``MCP_STORAGE_DIR``,
``MCP_STORAGE_ENCRYPTION_KEY`` and ``MCP_JWT_SIGNING_KEY`` are unchanged.
"""
from __future__ import annotations

from pathlib import Path

from key_value.aio.stores.filetree import FileTreeStore
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

from .config import SCOPE_PLAN, SCOPE_READ, Settings
from .log_redaction import install as install_log_redaction

STORAGE_SALT = "romlogger-product-mcp-store-v1"
WEB_CLIENT_ID = "romlogger-mcp"      # same constant in romlogger_web/auth/ai_login.py


def build_storage(settings: Settings):
    directory = Path(settings.storage_dir)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return FernetEncryptionWrapper(
        FileTreeStore(data_directory=directory),
        source_material=settings.storage_encryption_key,
        salt=STORAGE_SALT,
    )


def _oidc_proxy_class():
    from fastmcp.server.auth.oidc_proxy import OIDCProxy

    class OpenIdProxy(OIDCProxy):
        """OIDCProxy that always asks the upstream for ``openid``.

        MCP clients (ChatGPT) request only the resource scopes they discovered;
        without ``openid`` a standards IdP returns no ``id_token`` and the
        id_token verification below would fail closed for every user.
        """

        def _build_upstream_authorize_url(self, txn_id, transaction):
            scopes = list(transaction.get("scopes") or self.required_scopes or [])
            if "openid" not in scopes:
                scopes = ["openid", *scopes]
            return super()._build_upstream_authorize_url(txn_id, {**transaction, "scopes": scopes})

        def _prepare_scopes_for_upstream_refresh(self, scopes):
            scopes = list(super()._prepare_scopes_for_upstream_refresh(scopes))
            return scopes if "openid" in scopes else ["openid", *scopes]

    return OpenIdProxy


def build_auth(settings: Settings, *, http_client=None):
    install_log_redaction()   # #112: no OAuth state / transaction ids in the proxy's logs
    storage = build_storage(settings)
    common = dict(
        base_url=settings.base_url,
        allowed_client_redirect_uris=list(settings.allowed_redirects),
        client_storage=storage,
        jwt_signing_key=settings.jwt_signing_key,
        require_authorization_consent=True,
        fastmcp_access_token_expiry_seconds=settings.access_token_ttl,
        # /register is unauthenticated: registrations that never obtain tokens expire instead of
        # accumulating in the persistent store forever (each token exchange/refresh renews them).
        client_registration_ttl_seconds=settings.client_registration_ttl,
        # CIMD (URL client ids fetched by the server) is off unless a real client needs it.
        enable_cimd=settings.enable_cimd,
    )
    up = settings.upstream
    if settings.provider == "entra":
        from fastmcp.server.auth.providers.azure import AzureProvider

        from .redirect_policy import strict_redirects

        auth = strict_redirects(AzureProvider)(
            client_id=up["client_id"], client_secret=up["client_secret"], tenant_id=up["tenant_id"],
            identifier_uri=up["identifier_uri"], required_scopes=[SCOPE_READ],
            **common,
        )
        # Advertise the optional per-tool scope too (AzureProvider has no valid_scopes argument);
        # it is prefixed with api://<client_id>/ on the way to Entra like the required one.
        auth.update_default_scopes([SCOPE_READ, SCOPE_PLAN])
    elif settings.provider == "local":
        from fastmcp.server.auth.oauth_proxy import OAuthProxy
        from fastmcp.server.auth.providers.introspection import IntrospectionTokenVerifier

        from .redirect_policy import strict_redirects

        auth = strict_redirects(OAuthProxy)(
            upstream_authorization_endpoint=settings.base_url + "/oauth/authorize",
            upstream_token_endpoint=up["web_url"] + "/oauth/token",
            upstream_client_id=WEB_CLIENT_ID, upstream_client_secret=up["client_secret"],
            token_verifier=IntrospectionTokenVerifier(
                introspection_url=up["web_url"] + "/oauth/introspect",
                client_id=WEB_CLIENT_ID, client_secret=up["client_secret"],
                required_scopes=[SCOPE_READ]),
            valid_scopes=[SCOPE_READ, SCOPE_PLAN], forward_resource=False,
            **common,
        )
    else:
        from .redirect_policy import strict_redirects

        auth = strict_redirects(_oidc_proxy_class())(
            config_url=up["config_url"], client_id=up["client_id"], client_secret=up["client_secret"],
            verify_id_token=True, required_scopes=[SCOPE_READ], valid_scopes=[SCOPE_READ, SCOPE_PLAN],
            **common,
        )
    return auth
