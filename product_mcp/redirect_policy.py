"""Bind /authorize redirect_uri to the client's own registration (#116, RFC 9700 §2.1).

FastMCP's OAuth proxy validates a DCR client's redirect_uri only against the global
allowlist (MCP_ALLOWED_REDIRECTS) once that allowlist is set, so a client could use a
callback another client registered. Here the allowlist keeps restricting what may be
registered, and a stored DCR client must additionally present one of its own registered
URIs (FastMCP's exact-match helper; only loopback ports may vary). CIMD clients and the
upstream-client-id shortcut are left to FastMCP. No FastMCP code is modified.
"""
from __future__ import annotations

from fastmcp.server.auth.oauth_proxy.models import (InvalidRedirectUriError, ProxyDCRClient,
                                                    _matches_registered_redirect_uri)


class RegisteredRedirectDCRClient(ProxyDCRClient):
    """ProxyDCRClient that also requires the redirect_uri to be one the client registered."""

    def validate_redirect_uri(self, redirect_uri):
        resolved = super().validate_redirect_uri(redirect_uri)   # allowlist, scheme, app type
        if not _matches_registered_redirect_uri(resolved, self.redirect_uris):
            raise InvalidRedirectUriError(f"Redirect URI '{resolved}' not registered for client")
        return resolved


def strict_redirects(provider_cls):
    """Subclass an OAuthProxy provider so stored DCR clients use RegisteredRedirectDCRClient."""

    class StrictRedirectProvider(provider_cls):
        async def get_client(self, client_id):
            client = await super().get_client(client_id)
            if (type(client) is ProxyDCRClient and client.cimd_document is None
                    and not client.allow_unregistered_redirect_uris):
                client.__class__ = RegisteredRedirectDCRClient
            return client

    StrictRedirectProvider.__name__ = f"Strict{provider_cls.__name__}"
    return StrictRedirectProvider
