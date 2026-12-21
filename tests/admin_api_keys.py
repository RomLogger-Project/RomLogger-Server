"""Test helper: generated RSA keys + JWKS file + signed Access-style JWTs (synthetic only).

Used by the management API tests (W3/W4) and Lab emulation. Never a bypass: tokens are
really signed and verified against the generated public key.
"""
import json
import time
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

AUD = "test-aud-0123456789abcdef"
ISSUER = "https://example-team.cloudflareaccess.com"
OWNER = "owner@example.invalid"
INTERNAL_TOKEN = "test_internal_token_" + "x" * 32


class Keys:
    def __init__(self, kid: str = "test-kid-1"):
        self.kid = kid
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private.public_key()))
        jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
        self.jwks = {"keys": [jwk]}

    def write_jwks(self, path) -> str:
        path.write_text(json.dumps(self.jwks))
        return str(path)

    def token(self, email: str = OWNER, aud: str = AUD, iss: str = ISSUER, ttl: int = 300,
              sub: str | None = None, alg: str = "RS256", **extra) -> str:
        now = int(time.time())
        claims = {"aud": [aud], "iss": iss, "iat": now, "nbf": now, "exp": now + ttl,
                  "sub": sub or str(uuid.uuid5(uuid.NAMESPACE_URL, email or "none")), "email": email, **extra}
        return jwt.encode(claims, self.private, algorithm=alg, headers={"kid": self.kid})


def env_for(monkeypatch, jwks_path: str) -> None:
    monkeypatch.setenv("ROMLOGGER_ADMIN_API_ENABLED", "true")
    monkeypatch.setenv("ROMLOGGER_ADMIN_ACCESS_AUD", AUD)
    monkeypatch.setenv("ROMLOGGER_ADMIN_ACCESS_ISSUER", ISSUER)
    monkeypatch.setenv("ROMLOGGER_ADMIN_OWNER_EMAILS", OWNER)
    monkeypatch.setenv("ROMLOGGER_ADMIN_INTERNAL_TOKEN", INTERNAL_TOKEN)
    monkeypatch.setenv("ROMLOGGER_ADMIN_ACCESS_JWKS_FILE", jwks_path)
    monkeypatch.delenv("ROMLOGGER_ADMIN_ACCESS_JWKS_URL", raising=False)


def headers(token: str | None, internal: str | None = INTERNAL_TOKEN) -> dict:
    h = {}
    if token is not None:
        h["Cf-Access-Jwt-Assertion"] = token
    if internal is not None:
        h["X-RomLogger-Admin-Client"] = internal
    return h
