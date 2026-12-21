"""Optional Cloudflare Access JWT verification (defence in depth).

Optional extra outer layer (W6): the app always requires its own login
(romlogger_web.auth); Cloudflare Access in front is not an authentication method of
the app. When
WEB_ACCESS_TEAM_DOMAIN and WEB_ACCESS_AUD are set, every request must also carry
a valid ``Cf-Access-Jwt-Assertion`` (RS256, audience = AUD tag, issuer = team
domain), checked against the team's public keys. Failures return 403 without
details. The token and the identity are never logged.
"""
from __future__ import annotations

import jwt
from jwt import PyJWKClient

HEADER = "cf-access-jwt-assertion"


class AccessVerifier:
    def __init__(self, team_domain: str, aud: str, jwk_client: PyJWKClient | None = None):
        self.issuer = team_domain
        self.aud = aud
        self._jwks = jwk_client or PyJWKClient(f"{team_domain}/cdn-cgi/access/certs",
                                               cache_keys=True, lifespan=3600, timeout=5)

    def verify(self, token: str | None) -> bool:
        if not token or len(token) > 8192:
            return False
        try:
            key = self._jwks.get_signing_key_from_jwt(token).key
            jwt.decode(token, key, algorithms=["RS256"], audience=self.aud, issuer=self.issuer,
                       options={"require": ["exp", "iat", "aud", "iss"]}, leeway=30)
            return True
        except Exception:  # noqa: BLE001 - any failure is a plain deny
            return False
