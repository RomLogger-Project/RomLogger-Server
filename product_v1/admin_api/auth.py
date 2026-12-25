"""Owner and vehicle manager authentication for the management API (fail closed).

Contract: docs/interfaces/web_auth_v1.md §6 and docs/interfaces/admin_api_v1.md §2.

Every management request needs both

- ``X-RomLogger-Admin-Client`` equal to ROMLOGGER_ADMIN_INTERNAL_TOKEN (only the Web
  Console holds it; constant-time compare), and
- ``X-RomLogger-Admin-Assertion``: a short-lived JWT the Web Console signs for an owner
  principal it has already authenticated (local password or OIDC). HS256 only, key
  ROMLOGGER_ADMIN_WEB_ASSERTION_KEY (>= 32 bytes, different from the internal token).
  Required claims: ``iss="romlogger-web"``, ``aud="romlogger-admin-api"``,
  ``sub="web:<user_id>"``, ``role``, ``amr``, ``iat``, ``exp`` (``exp - iat <= 120``),
  ``jti``, ``htm`` (HTTP method) and ``htu`` (request path, no query) which must match
  the request actually being served. A ``jti`` is accepted once per process within its
  lifetime (replay cache).

``role`` ``owner`` may do everything. ``viewer`` (every other Web user) gets exactly the
vehicles that ``v1_vehicle_access`` says they manage, looked up here on every request; with
none, 403 (docs/interfaces/vehicle_access_v1.md). Routes that are not about one vehicle use
``require_owner``.

Cloudflare Access is no longer part of the admin API: Access may still protect the Web
Console as an outer layer, but its JWT, e-mail or any owner/role header sent to this API
is ignored. There is no bypass or fake-auth mode: tests sign real assertions with a
synthetic key. Assertions, the key and the internal token are never logged or returned.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
from dataclasses import dataclass

import jwt
from fastapi import Request

from .. import store, vehicle_access
from ..principal import Principal
from .errors import forbidden, unauthorized

ASSERTION_HEADER = "x-romlogger-admin-assertion"
CLIENT_HEADER = "x-romlogger-admin-client"
MIN_INTERNAL_TOKEN = 32
MIN_ASSERTION_KEY = 32
ISSUER = "romlogger-web"
AUDIENCE = "romlogger-admin-api"
SUBJECT_PREFIX = "web:"
MAX_LIFETIME_S = 120
LEEWAY_S = 30
MAX_TOKEN_LEN = 4096
REQUIRED_CLAIMS = ("iss", "aud", "sub", "role", "amr", "iat", "exp", "jti", "htm", "htu")
OWNER_ROLES = vehicle_access.ROLE_ALLOWS["manager"]      # on the vehicles in scope


@dataclass(frozen=True)
class AdminPrincipal(Principal):
    owner: bool = False

    @property
    def user_id(self) -> str:
        return self.subject.removeprefix(SUBJECT_PREFIX)


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class AdminSettings:
    enabled: bool
    internal_token: str
    assertion_key: str

    @classmethod
    def from_env(cls) -> "AdminSettings":
        e = os.environ.get
        return cls(
            enabled=e("ROMLOGGER_ADMIN_API_ENABLED", "").lower() == "true",
            internal_token=e("ROMLOGGER_ADMIN_INTERNAL_TOKEN", ""),
            assertion_key=e("ROMLOGGER_ADMIN_WEB_ASSERTION_KEY", ""),
        )

    def validate(self) -> None:
        """Refuse to start unless every control is configured."""
        problems = []
        if not self.enabled:
            problems.append("ROMLOGGER_ADMIN_API_ENABLED is not true")
        if len(self.internal_token.encode()) < MIN_INTERNAL_TOKEN:
            problems.append(f"ROMLOGGER_ADMIN_INTERNAL_TOKEN (>= {MIN_INTERNAL_TOKEN} bytes)")
        if len(self.assertion_key.encode()) < MIN_ASSERTION_KEY:
            problems.append(f"ROMLOGGER_ADMIN_WEB_ASSERTION_KEY (>= {MIN_ASSERTION_KEY} bytes)")
        elif hmac.compare_digest(self.assertion_key.encode(), self.internal_token.encode()):
            problems.append("ROMLOGGER_ADMIN_WEB_ASSERTION_KEY must differ from ROMLOGGER_ADMIN_INTERNAL_TOKEN")
        if problems:
            raise ConfigError("admin API disabled: " + ", ".join(problems))


class ReplayCache:
    """In-memory ``jti`` cache (per process; entries kept until exp + leeway)."""

    def __init__(self, max_entries: int = 100_000):
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()
        self._max = max_entries

    def first_use(self, jti: str, exp: float, now: float) -> bool:
        with self._lock:
            if len(self._seen) >= self._max or len(self._seen) % 256 == 0:
                self._seen = {k: v for k, v in self._seen.items() if v > now}
            if len(self._seen) >= self._max:
                return False                       # fail closed under flood
            if self._seen.get(jti, 0) > now:
                return False
            self._seen[jti] = exp + LEEWAY_S
            return True


class Verifier:
    def __init__(self, s: AdminSettings):
        self._key = s.assertion_key.encode()
        self.replay = ReplayCache()

    def claims(self, token: str | None, method: str, path: str) -> dict | None:
        """Verified claims (role not yet checked) or None. Any failure is a plain deny."""
        if not token or len(token) > MAX_TOKEN_LEN:
            return None
        try:
            if jwt.get_unverified_header(token).get("alg") != "HS256":
                return None
            c = jwt.decode(token, self._key, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER,
                           leeway=LEEWAY_S, options={"require": list(REQUIRED_CLAIMS), "strict_aud": True})
        except Exception:  # noqa: BLE001
            return None
        now = time.time()
        iat, exp = c.get("iat"), c.get("exp")
        sub, jti, amr = c.get("sub"), c.get("jti"), c.get("amr")
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (iat, exp)):
            return None
        if exp - iat > MAX_LIFETIME_S or exp <= iat or iat > now + LEEWAY_S:
            return None
        if not (isinstance(sub, str) and sub.startswith(SUBJECT_PREFIX) and 4 < len(sub) <= 200):
            return None
        if not (isinstance(jti, str) and 8 <= len(jti) <= 128):
            return None
        if not (isinstance(amr, list) and amr and all(isinstance(a, str) and a for a in amr)):
            return None
        if not isinstance(c.get("role"), str):
            return None
        if c.get("htm") != method or c.get("htu") != path:
            return None
        return c

    def consume(self, c: dict) -> bool:
        return self.replay.first_use(c["jti"], float(c["exp"]), time.time())


def subject_hint(subject: str) -> str:
    """Short, non-reversible label for display and audit (never a name or e-mail)."""
    return hashlib.sha256(subject.encode()).hexdigest()[:12]


def authenticate(request: Request) -> AdminPrincipal:
    known = getattr(request.state, "admin_principal", None)
    if known is not None:                          # router and route dependency of one request
        return known
    st = request.app.state
    s: AdminSettings = st.admin_settings
    client = request.headers.get(CLIENT_HEADER, "")
    if not hmac.compare_digest(client.encode(), s.internal_token.encode()):
        raise unauthorized()
    v: Verifier = st.admin_verifier
    claims = v.claims(request.headers.get(ASSERTION_HEADER), request.method, request.url.path)
    if claims is None:
        raise unauthorized()
    if claims["role"] not in ("owner", "viewer"):
        raise forbidden()
    if not v.consume(claims):                      # replayed assertion
        raise unauthorized()
    owner = claims["role"] == "owner"
    with store.connect() as db:
        if owner:
            vids = frozenset(r["vehicle_id"] for r in db.execute(
                "SELECT vehicle_id FROM v1_vehicles WHERE removed_at IS NULL"))
        else:
            vids = vehicle_access.managed_vehicles(db, claims["sub"].removeprefix(SUBJECT_PREFIX))
    if not owner and not vids:
        raise forbidden()
    p = AdminPrincipal(subject=claims["sub"], roles=OWNER_ROLES, vehicle_ids=vids, owner=owner)
    request.state.admin_principal = p
    return p


def require_manager(request: Request) -> AdminPrincipal:
    """FastAPI dependency: an owner, or a manager limited to ``vehicle_ids``."""
    return authenticate(request)


def require_owner(request: Request) -> AdminPrincipal:
    """FastAPI dependency: owners only (server settings, users' AI access)."""
    p = authenticate(request)
    if not p.owner:
        raise forbidden()
    return p
