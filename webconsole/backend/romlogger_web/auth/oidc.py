"""Generic OIDC relying party (contract §5): authorization code + PKCE S256.

* Authlib (``authlib.integrations.httpx_client.OAuth2Client``) builds the authorization
  URL (PKCE S256, state, nonce) and performs the token exchange.
* PyJWT (``PyJWKClient`` + ``jwt.decode``) verifies the ID token: asymmetric
  algorithms only (never ``none``/HS*), ``iss``/``aud``/``exp``/``iat``/``sub``/``nonce``
  required, nonce matched, ``azp`` checked.
* Discovery comes only from the configured issuer
  (``<issuer>/.well-known/openid-configuration``), with TLS verification
  (``WEB_OIDC_CA_FILE`` optional); its ``issuer`` must equal the configured value.
  Plain http is accepted only for a loopback issuer with
  ``WEB_OIDC_ALLOW_INSECURE_LOOPBACK=true`` (isolated tests).

Nothing here logs codes, tokens or claims. Any failure raises :class:`OidcError` and
the caller fails closed (no fallback to local login).
"""
from __future__ import annotations

import hmac
import ssl
import threading
import time
from urllib.parse import urlsplit

import httpx
import jwt
from authlib.common.security import generate_token
from authlib.integrations.httpx_client import OAuth2Client
from jwt import PyJWKClient

from ..config import Settings, is_loopback_host

ASYMMETRIC_ALGS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA")
DISCOVERY_TTL_S = 3600.0
DISCOVERY_FAIL_TTL_S = 15.0         # do not hammer a down IdP from every start request
TIMEOUT_S = 10.0
MAX_DOC = 256 * 1024


class OidcError(Exception):
    """code: 'unavailable' (IdP/config problem before redirect) or 'failed'."""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def new_code_verifier() -> str:
    return generate_token(48)


class OidcClient:
    def __init__(self, s: Settings):
        self.issuer = s.oidc_issuer          # exact (compared with discovery issuer and iss)
        self.client_id = s.oidc_client_id
        self.client_secret = s.oidc_client_secret
        self.redirect_uri = s.oidc_redirect_uri
        self.scopes = s.oidc_scopes
        self.label = s.oidc_label
        self.allow_loopback_http = s.oidc_allow_insecure_loopback
        self.ca_file = s.oidc_ca_file or None
        self._lock = threading.Lock()
        self._discovery: dict | None = None
        self._discovery_at = 0.0
        self._failed_at = -1e9
        self._jwks: dict[str, PyJWKClient] = {}

    # ------------------------------------------------------------- helpers
    def _ssl(self) -> ssl.SSLContext:
        return ssl.create_default_context(cafile=self.ca_file)

    def _check_url(self, url, what: str) -> str:
        if not isinstance(url, str) or not url:
            raise OidcError("unavailable", f"discovery lacks {what}")
        u = urlsplit(url)
        if u.scheme == "https" and u.hostname:
            return url
        if u.scheme == "http" and self.allow_loopback_http and is_loopback_host(u.hostname):
            return url
        raise OidcError("unavailable", f"{what} must use https")

    # ------------------------------------------------------------- discovery
    def discovery(self) -> dict:
        with self._lock:
            if self._discovery and time.monotonic() - self._discovery_at < DISCOVERY_TTL_S:
                return self._discovery
            if time.monotonic() - self._failed_at < DISCOVERY_FAIL_TTL_S:
                raise OidcError("unavailable", "discovery recently failed")
        url = self._check_url(self.issuer.rstrip("/") + "/.well-known/openid-configuration", "issuer")
        try:
            r = httpx.get(url, verify=self._ssl(), timeout=TIMEOUT_S, follow_redirects=False,
                          headers={"Accept": "application/json"})
            if r.status_code != 200 or len(r.content) > MAX_DOC:
                raise OidcError("unavailable", f"discovery HTTP {r.status_code}")
            doc = r.json()
        except OidcError:
            self._failed_at = time.monotonic()
            raise
        except Exception as exc:  # noqa: BLE001 - network/TLS/JSON
            self._failed_at = time.monotonic()
            raise OidcError("unavailable", f"discovery failed: {exc.__class__.__name__}") from None
        if not isinstance(doc, dict) or doc.get("issuer") != self.issuer:
            raise OidcError("unavailable", "discovery issuer does not match WEB_OIDC_ISSUER")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            self._check_url(doc.get(key), key)
        with self._lock:
            self._discovery, self._discovery_at = doc, time.monotonic()
        return doc

    def _algs(self, doc: dict) -> list[str]:
        offered = doc.get("id_token_signing_alg_values_supported") or ["RS256"]
        algs = [a for a in offered if a in ASYMMETRIC_ALGS]
        if not algs:
            raise OidcError("failed", "IdP offers no asymmetric ID token algorithm")
        return algs

    def _client(self) -> OAuth2Client:
        return OAuth2Client(
            client_id=self.client_id, client_secret=self.client_secret or None,
            token_endpoint_auth_method="client_secret_basic" if self.client_secret else "none",
            scope=self.scopes, redirect_uri=self.redirect_uri, code_challenge_method="S256",
            verify=self._ssl(), timeout=TIMEOUT_S, follow_redirects=False)

    # ------------------------------------------------------------- flow
    def authorization_url(self, state: str, nonce: str, code_verifier: str) -> str:
        doc = self.discovery()
        with self._client() as client:
            url, _ = client.create_authorization_url(doc["authorization_endpoint"], state=state,
                                                     code_verifier=code_verifier, nonce=nonce)
        return url

    def exchange(self, code: str, code_verifier: str, nonce: str) -> dict:
        """Token exchange + ID token verification. Returns the verified claims."""
        try:
            doc = self.discovery()
        except OidcError as exc:
            raise OidcError("failed", exc.reason) from None
        try:
            with self._client() as client:
                token = client.fetch_token(doc["token_endpoint"], grant_type="authorization_code",
                                           code=code, code_verifier=code_verifier)
        except Exception as exc:  # noqa: BLE001 - OAuthError, network, TLS
            raise OidcError("failed", f"token exchange failed: {exc.__class__.__name__}") from None
        id_token = token.get("id_token") if isinstance(token, dict) else None
        if not isinstance(id_token, str) or not id_token or len(id_token) > 16384:
            raise OidcError("failed", "token response has no id_token")
        return self.verify_id_token(id_token, nonce, doc)

    def _jwk_client(self, uri: str) -> PyJWKClient:
        with self._lock:
            client = self._jwks.get(uri)
            if client is None:
                client = PyJWKClient(uri, cache_keys=True, lifespan=3600, timeout=TIMEOUT_S,
                                     ssl_context=self._ssl())
                self._jwks[uri] = client
            return client

    def verify_id_token(self, id_token: str, nonce: str, doc: dict | None = None) -> dict:
        doc = doc or self.discovery()
        algs = self._algs(doc)
        try:
            header = jwt.get_unverified_header(id_token)
            if header.get("alg") not in algs:
                raise OidcError("failed", "ID token algorithm not allowed")
            key = self._jwk_client(doc["jwks_uri"]).get_signing_key_from_jwt(id_token)
            claims = jwt.decode(id_token, key, algorithms=algs, audience=self.client_id, issuer=self.issuer,
                                options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
                                leeway=60)
        except OidcError:
            raise
        except Exception as exc:  # noqa: BLE001 - any verification error
            raise OidcError("failed", f"ID token rejected: {exc.__class__.__name__}") from None
        if not isinstance(claims.get("nonce"), str) or not hmac.compare_digest(claims["nonce"], nonce):
            raise OidcError("failed", "nonce mismatch")
        aud = claims["aud"]
        azp = claims.get("azp")
        if isinstance(aud, list) and len(aud) > 1 and azp is None:
            raise OidcError("failed", "azp required with multiple audiences")
        if azp is not None and azp != self.client_id:
            raise OidcError("failed", "azp mismatch")
        sub = claims.get("sub")
        if not isinstance(sub, str) or not 1 <= len(sub) <= 255:
            raise OidcError("failed", "sub invalid")
        return claims
