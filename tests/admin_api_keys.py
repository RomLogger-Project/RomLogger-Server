"""Test helper: synthetic Web assertion key + really signed HS256 admin assertions.

Used by the management API tests (W3/W4/W6-C) and Lab emulation. Never a bypass: the
admin API verifies every assertion against the configured key exactly as in production
(docs/interfaces/web_auth_v1.md §6).

Assertions are bound to the HTTP method and path (``htm``/``htu``) and are single-use
(``jti``), so tests that issue many requests use ``signed()``: it returns a marker
header that the request hook installed by ``install_signer(client)`` replaces with a
fresh assertion signed for that exact request.
"""
import json
import time
import uuid

import jwt

INTERNAL_TOKEN = "test_internal_token_" + "x" * 32
ASSERTION_KEY = "test_web_assertion_key_" + "k" * 32          # synthetic, >= 32 bytes
OWNER_USER_ID = "00000000-0000-4000-8000-00000000c0de"
OWNER_SUB = "web:" + OWNER_USER_ID
ISSUER = "romlogger-web"
AUDIENCE = "romlogger-admin-api"
_MARKER = "x-test-sign-assertion"


class Keys:
    def __init__(self, key: str = ASSERTION_KEY):
        self.key = key

    def token(self, method: str = "GET", path: str = "/admin/v1/me", *, role: str = "owner",
              sub: str = OWNER_SUB, iss: str = ISSUER, aud: str = AUDIENCE, ttl: int = 60,
              iat_offset: int = 0, alg: str = "HS256", amr=("pwd",), drop: tuple = (),
              **extra) -> str:
        now = int(time.time()) + iat_offset
        claims = {"iss": iss, "aud": aud, "sub": sub, "role": role, "amr": list(amr) if amr is not None else None,
                  "iat": now, "exp": now + ttl, "jti": uuid.uuid4().hex, "htm": method, "htu": path, **extra}
        for k in drop:
            claims.pop(k, None)
        return jwt.encode(claims, self.key, algorithm=alg)


def env_for(monkeypatch, _unused=None) -> None:
    monkeypatch.setenv("ROMLOGGER_ADMIN_API_ENABLED", "true")
    monkeypatch.setenv("ROMLOGGER_ADMIN_INTERNAL_TOKEN", INTERNAL_TOKEN)
    monkeypatch.setenv("ROMLOGGER_ADMIN_WEB_ASSERTION_KEY", ASSERTION_KEY)
    for gone in ("ROMLOGGER_ADMIN_ACCESS_AUD", "ROMLOGGER_ADMIN_ACCESS_ISSUER", "ROMLOGGER_ADMIN_OWNER_EMAILS",
                 "ROMLOGGER_ADMIN_ACCESS_JWKS_FILE", "ROMLOGGER_ADMIN_ACCESS_JWKS_URL"):
        monkeypatch.delenv(gone, raising=False)


def headers(token: str | None, internal: str | None = INTERNAL_TOKEN) -> dict:
    h = {}
    if token is not None:
        h["X-RomLogger-Admin-Assertion"] = token
    if internal is not None:
        h["X-RomLogger-Admin-Client"] = internal
    return h


def signed(key: str = ASSERTION_KEY, internal: str | None = INTERNAL_TOKEN, **claims) -> dict:
    """Headers whose assertion is signed per request by the hook (see install_signer)."""
    h = {_MARKER: json.dumps({"key": key, "claims": claims})}
    if internal is not None:
        h["X-RomLogger-Admin-Client"] = internal
    return h


def install_signer(client):
    def sign(request):
        spec = request.headers.pop(_MARKER, None)
        if spec is not None:
            d = json.loads(spec)
            request.headers["X-RomLogger-Admin-Assertion"] = Keys(d["key"]).token(
                request.method, request.url.path, **d["claims"])
    client.event_hooks = {"request": [sign], "response": list(client.event_hooks.get("response", []))}
    return client
