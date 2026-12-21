"""Cloudflare Access JWT re-verification with a locally generated key (no network)."""
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from romlogger_web.access import AccessVerifier
from romlogger_web.app import create_app
from romlogger_web.config import Settings

TEAM = "https://example-team.cloudflareaccess.com"
AUD = "test-aud-tag"


class FakeJwks:
    def __init__(self, key):
        self.key = key

    def get_signing_key_from_jwt(self, token):
        class K:
            pass
        k = K()
        k.key = self.key
        return k


def _token(key, **over):
    now = int(time.time())
    claims = {"aud": AUD, "iss": TEAM, "iat": now, "exp": now + 300, "email": "user@example.invalid"}
    claims.update(over)
    return jwt.encode(claims, key, algorithm="RS256")


def test_access_jwt_required_when_enabled():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    v = AccessVerifier(TEAM, AUD, jwk_client=FakeJwks(key.public_key()))
    app = create_app(Settings(database_url=None, access_team_domain=TEAM, access_aud=AUD), verifier=v)
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 403
        assert c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": "garbage"}).status_code == 403
        assert c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": _token(other)}).status_code == 403
        assert c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": _token(key, aud="x")}).status_code == 403
        assert c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": _token(key, exp=int(time.time()) - 600)}).status_code == 403
        r = c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": _token(key)})
        assert r.status_code == 200
