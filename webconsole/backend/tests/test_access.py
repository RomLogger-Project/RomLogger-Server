"""Cloudflare Access JWT re-verification with a locally generated key (no network)."""
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from romlogger_web.access import AccessVerifier
from romlogger_web.app import create_app
from authutil import make_settings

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
    app = create_app(make_settings(None, access_team_domain=TEAM, access_aud=AUD), verifier=v)
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 403
        assert c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": "garbage"}).status_code == 403
        assert c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": _token(other)}).status_code == 403
        assert c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": _token(key, aud="x")}).status_code == 403
        assert c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": _token(key, exp=int(time.time()) - 600)}).status_code == 403
        r = c.get("/api/health", headers={"Cf-Access-Jwt-Assertion": _token(key)})
        assert r.status_code == 200


def test_access_jwt_still_runs_before_app_login():
    """With Access enabled, a valid app session alone is not enough (Access check runs first)."""
    from authutil import BASE, add_user, authenticate
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    v = AccessVerifier(TEAM, AUD, jwk_client=FakeJwks(key.public_key()))
    app = create_app(make_settings(None, access_team_domain=TEAM, access_aud=AUD), verifier=v)
    with TestClient(app, base_url=BASE) as c:
        c.headers["Cf-Access-Jwt-Assertion"] = _token(key)
        _, pw = add_user(app, "acc-owner", "owner")
        authenticate(c, "acc-owner", pw)
        assert c.get("/api/auth/session").status_code == 200
        del c.headers["Cf-Access-Jwt-Assertion"]
        assert c.get("/api/auth/session").status_code == 403
