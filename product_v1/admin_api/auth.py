"""Owner authentication for the management API (fail closed).

Every request needs
- ``X-RomLogger-Admin-Client`` equal to ROMLOGGER_ADMIN_INTERNAL_TOKEN (only the Web
  Console's admin client holds it; constant-time compare), and
- a Cloudflare Access JWT in ``Cf-Access-Jwt-Assertion``: RS256 only, signature from the
  configured JWKS, ``aud``/``iss``/``exp`` checked, and the ``email`` claim in
  ROMLOGGER_ADMIN_OWNER_EMAILS.

There is no bypass or fake-auth mode: tests sign real tokens with generated keys and
point ROMLOGGER_ADMIN_ACCESS_JWKS_FILE at the matching public JWKS. Tokens, e-mail
addresses and the internal token are never logged or returned.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import jwt
from fastapi import Request

from .. import store
from ..principal import Principal
from .errors import forbidden, unauthorized

JWT_HEADER = "cf-access-jwt-assertion"
CLIENT_HEADER = "x-romlogger-admin-client"
MIN_INTERNAL_TOKEN = 32
OWNER_ROLES = frozenset({"reader", "planner", "approver", "admin"})


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class AdminSettings:
    enabled: bool
    aud: str
    issuer: str
    owner_emails: frozenset[str]
    internal_token: str
    jwks_url: str | None = None
    jwks_file: str | None = None

    @classmethod
    def from_env(cls) -> "AdminSettings":
        e = os.environ.get
        return cls(
            enabled=e("ROMLOGGER_ADMIN_API_ENABLED", "").lower() == "true",
            aud=e("ROMLOGGER_ADMIN_ACCESS_AUD", ""),
            issuer=e("ROMLOGGER_ADMIN_ACCESS_ISSUER", "").rstrip("/"),
            owner_emails=frozenset(x.strip().lower() for x in e("ROMLOGGER_ADMIN_OWNER_EMAILS", "").split(",")
                                   if x.strip()),
            internal_token=e("ROMLOGGER_ADMIN_INTERNAL_TOKEN", ""),
            jwks_url=e("ROMLOGGER_ADMIN_ACCESS_JWKS_URL") or None,
            jwks_file=e("ROMLOGGER_ADMIN_ACCESS_JWKS_FILE") or None,
        )

    def validate(self) -> None:
        """Refuse to start unless every control is configured."""
        problems = []
        if not self.enabled:
            problems.append("ROMLOGGER_ADMIN_API_ENABLED is not true")
        if not self.aud:
            problems.append("ROMLOGGER_ADMIN_ACCESS_AUD")
        if not self.issuer.startswith("https://"):
            problems.append("ROMLOGGER_ADMIN_ACCESS_ISSUER (https://...)")
        if not self.owner_emails:
            problems.append("ROMLOGGER_ADMIN_OWNER_EMAILS")
        if len(self.internal_token.encode()) < MIN_INTERNAL_TOKEN:
            problems.append(f"ROMLOGGER_ADMIN_INTERNAL_TOKEN (>= {MIN_INTERNAL_TOKEN} bytes)")
        if bool(self.jwks_url) == bool(self.jwks_file):
            problems.append("exactly one of ROMLOGGER_ADMIN_ACCESS_JWKS_URL / _JWKS_FILE")
        if self.jwks_url and not self.jwks_url.startswith("https://"):
            problems.append("ROMLOGGER_ADMIN_ACCESS_JWKS_URL must be https://")
        elif self.jwks_url and urlsplit(self.jwks_url).hostname != urlsplit(self.issuer).hostname:
            # Cloudflare Access serves keys at <issuer>/cdn-cgi/access/certs.
            problems.append("ROMLOGGER_ADMIN_ACCESS_JWKS_URL must be on the issuer's host")
        if problems:
            raise ConfigError("admin API disabled: " + ", ".join(problems))


class Verifier:
    def __init__(self, s: AdminSettings):
        self.s = s
        if s.jwks_file:
            self._set = jwt.PyJWKSet.from_json(Path(s.jwks_file).read_text())
            self._client = None
        else:
            self._set = None
            self._client = jwt.PyJWKClient(s.jwks_url, cache_keys=True, lifespan=3600, timeout=5)

    def _key(self, token: str):
        if self._client is not None:
            return self._client.get_signing_key_from_jwt(token).key
        kid = jwt.get_unverified_header(token).get("kid")
        for k in self._set.keys:
            if k.key_id == kid:
                return k.key
        raise jwt.InvalidTokenError("unknown kid")

    def claims(self, token: str | None) -> dict | None:
        if not token or len(token) > 8192:
            return None
        try:
            return jwt.decode(token, self._key(token), algorithms=["RS256"], audience=self.s.aud,
                              issuer=self.s.issuer, leeway=30,
                              options={"require": ["exp", "iat", "aud", "iss", "sub"]})
        except Exception:  # noqa: BLE001 - any failure is a plain deny
            return None


def subject_hint(subject: str) -> str:
    """Short, non-reversible label for display and audit (never the e-mail)."""
    return hashlib.sha256(subject.encode()).hexdigest()[:12]


def authenticate(request: Request) -> Principal:
    st = request.app.state
    s: AdminSettings = st.admin_settings
    client = request.headers.get(CLIENT_HEADER, "")
    if not hmac.compare_digest(client.encode(), s.internal_token.encode()):
        raise unauthorized()
    claims = st.admin_verifier.claims(request.headers.get(JWT_HEADER))
    if claims is None:
        raise unauthorized()
    email = claims.get("email")
    if not isinstance(email, str) or email.strip().lower() not in s.owner_emails:
        raise forbidden()
    with store.connect() as db:
        vids = frozenset(r["vehicle_id"] for r in db.execute("SELECT vehicle_id FROM v1_vehicles"))
    return Principal(subject="access:" + str(claims["sub"])[:200], roles=OWNER_ROLES, vehicle_ids=vids)


def require_owner(request: Request) -> Principal:
    """FastAPI dependency for every management route."""
    return authenticate(request)


def jwks_json_for_tests(public_jwk: dict) -> str:  # pragma: no cover - helper for tests/Lab
    return json.dumps({"keys": [public_jwk]})
