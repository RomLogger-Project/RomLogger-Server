"""Management API authentication boundary: Web-signed internal assertion (W6-C, #140).

Contract: docs/interfaces/web_auth_v1.md §6. Synthetic keys only; every assertion is
really signed and verified (no bypass).
"""
import base64
import hashlib
import hmac
import json
import time

import jwt
import pytest
from fastapi.testclient import TestClient

from admin_api_keys import ASSERTION_KEY, INTERNAL_TOKEN, OWNER_SUB, Keys, env_for, headers, install_signer, signed
from product_v1.admin_api.app import create_app
from product_v1.admin_api.auth import ConfigError

KEYS = Keys()
OTHER = Keys("another_web_assertion_key_" + "z" * 32)
ME = "/admin/v1/me"


@pytest.fixture
def client(monkeypatch):
    env_for(monkeypatch)
    with TestClient(create_app()) as c:
        yield install_signer(c)


def test_owner_assertion_accepted(client):
    r = client.get(ME, headers=headers(KEYS.token("GET", ME)))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["roles"] == ["admin", "approver", "planner", "reader"]
    assert body["subject_hint"] == hashlib.sha256(OWNER_SUB.encode()).hexdigest()[:12]
    assert OWNER_SUB not in r.text
    assert r.headers["cache-control"] == "no-store"


def test_oidc_amr_accepted(client):
    assert client.get(ME, headers=headers(KEYS.token("GET", ME, amr=["oidc"]))).status_code == 200


def _raw(header: dict, claims: dict, key: bytes = ASSERTION_KEY.encode(), digest=hashlib.sha256) -> str:
    def b64(d: bytes) -> str:
        return base64.urlsafe_b64encode(d).rstrip(b"=").decode()
    h = b64(json.dumps(header).encode())
    b = b64(json.dumps(claims).encode())
    sig = b64(hmac.new(key, f"{h}.{b}".encode(), digest).digest()) if digest else ""
    return f"{h}.{b}.{sig}"


def _claims(**over):
    now = int(time.time())
    c = {"iss": "romlogger-web", "aud": "romlogger-admin-api", "sub": OWNER_SUB, "role": "owner",
         "amr": ["pwd"], "iat": now, "exp": now + 60, "jti": "j" * 16, "htm": "GET", "htu": ME}
    c.update(over)
    return c


@pytest.mark.parametrize("make,status", [
    (lambda: headers(None), 401),                                           # no assertion
    (lambda: headers(KEYS.token("GET", ME), internal=None), 401),          # no internal token
    (lambda: headers(KEYS.token("GET", ME), internal="wrong" * 10), 401),
    (lambda: headers(KEYS.token("GET", ME), internal=ASSERTION_KEY), 401),  # key is not the token
    (lambda: headers(OTHER.token("GET", ME)), 401),                         # wrong key
    (lambda: headers(_raw({"alg": "none", "typ": "JWT"}, _claims(), digest=None)), 401),
    (lambda: headers(_raw({"alg": "HS512", "typ": "JWT"}, _claims(), digest=hashlib.sha512)), 401),
    (lambda: headers(_raw({"alg": "HS384", "typ": "JWT"}, _claims(), digest=hashlib.sha384)), 401),
    (lambda: headers(KEYS.token("GET", ME, iss="romlogger-evil")), 401),
    (lambda: headers(KEYS.token("GET", ME, aud="romlogger-mcp")), 401),
    (lambda: headers(KEYS.token("GET", ME, aud=["romlogger-admin-api", "x"])), 401),
    (lambda: headers(KEYS.token("GET", ME, iat_offset=-200, ttl=60)), 401),  # expired (beyond leeway)
    (lambda: headers(KEYS.token("GET", ME, iat_offset=120, ttl=60)), 401),   # iat in the future
    (lambda: headers(KEYS.token("GET", ME, ttl=121)), 401),                  # lifetime > 120 s
    (lambda: headers(KEYS.token("GET", ME, ttl=0)), 401),
    (lambda: headers(KEYS.token("GET", ME, sub="access:abc")), 401),
    (lambda: headers(KEYS.token("GET", ME, sub="owner@example.invalid")), 401),
    (lambda: headers(KEYS.token("POST", ME)), 401),                          # htm mismatch
    (lambda: headers(KEYS.token("GET", "/admin/v1/vehicles")), 401),        # htu mismatch
    (lambda: headers(KEYS.token("GET", ME + "?x=1")), 401),
    (lambda: headers(KEYS.token("GET", ME, drop=("jti",))), 401),
    (lambda: headers(KEYS.token("GET", ME, drop=("amr",))), 401),
    (lambda: headers(KEYS.token("GET", ME, amr=[])), 401),
    (lambda: headers(KEYS.token("GET", ME, drop=("role",))), 401),
    (lambda: headers(KEYS.token("GET", ME, drop=("htm",))), 401),
    (lambda: headers(KEYS.token("GET", ME, drop=("htu",))), 401),
    (lambda: headers(KEYS.token("GET", ME, drop=("iat",))), 401),
    (lambda: headers(KEYS.token("GET", ME, drop=("exp",))), 401),
    (lambda: headers("not.a.jwt"), 401),
    (lambda: headers(KEYS.token("GET", ME, role="viewer")), 403),            # authenticated, not owner
    (lambda: headers(KEYS.token("GET", ME, role="admin")), 403),
])
def test_rejections(client, make, status):
    r = client.get(ME, headers=make())
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == ("unauthorized" if status == 401 else "forbidden")
    assert "eyJ" not in r.text


def test_access_jwt_and_owner_headers_are_ignored(client):
    r = client.get(ME, headers={"X-RomLogger-Admin-Client": INTERNAL_TOKEN,
                                "Cf-Access-Jwt-Assertion": KEYS.token("GET", ME),
                                "Cf-Access-Authenticated-User-Email": "owner@example.invalid",
                                "X-RomLogger-Role": "owner", "X-RomLogger-Owner": "1"})
    assert r.status_code == 401


def test_replay_rejected(client):
    tok = KEYS.token("GET", ME)
    assert client.get(ME, headers=headers(tok)).status_code == 200
    assert client.get(ME, headers=headers(tok)).status_code == 401


def test_assertion_for_one_route_cannot_be_used_on_another(client):
    tok = KEYS.token("GET", ME)
    assert client.get("/admin/v1/vehicles", headers=headers(tok)).status_code == 401
    tok = KEYS.token("GET", "/admin/v1/vehicles")
    assert client.post("/admin/v1/vehicles", headers=headers(tok), json={"display_name": "x"}).status_code == 401


def test_signer_hook_produces_valid_per_request_assertions(client):
    for _ in range(3):                          # fresh jti each time
        assert client.get(ME, headers=signed()).status_code == 200
    assert client.get(ME, headers=signed(role="viewer")).status_code == 403
    assert client.get(ME, headers=signed(key=OTHER.key)).status_code == 401


def test_mutation_requires_json(client):
    r = client.post(ME, headers=signed(), content="a=b")
    assert r.status_code == 415


@pytest.mark.parametrize("name,value", [
    ("ROMLOGGER_ADMIN_API_ENABLED", None), ("ROMLOGGER_ADMIN_INTERNAL_TOKEN", None),
    ("ROMLOGGER_ADMIN_WEB_ASSERTION_KEY", None), ("ROMLOGGER_ADMIN_WEB_ASSERTION_KEY", "short_key"),
    ("ROMLOGGER_ADMIN_WEB_ASSERTION_KEY", "k" * 31), ("ROMLOGGER_ADMIN_WEB_ASSERTION_KEY", INTERNAL_TOKEN),
    ("ROMLOGGER_ADMIN_API_ENABLED", "false"),
])
def test_refuses_to_start_without_config(monkeypatch, name, value):
    env_for(monkeypatch)
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError):
        create_app()


def test_old_access_settings_do_not_enable_anything(monkeypatch):
    env_for(monkeypatch)
    monkeypatch.delenv("ROMLOGGER_ADMIN_WEB_ASSERTION_KEY")
    monkeypatch.setenv("ROMLOGGER_ADMIN_ACCESS_AUD", "aud")
    monkeypatch.setenv("ROMLOGGER_ADMIN_ACCESS_ISSUER", "https://team.cloudflareaccess.com")
    monkeypatch.setenv("ROMLOGGER_ADMIN_OWNER_EMAILS", "owner@example.invalid")
    with pytest.raises(ConfigError):
        create_app()


def test_assertion_signed_with_internal_token_rejected(client):
    # Defence in depth: a token signed with the internal token as HMAC key is rejected.
    tok = jwt.encode(_claims(jti="x" * 16), INTERNAL_TOKEN, algorithm="HS256")
    assert client.get(ME, headers=headers(tok)).status_code == 401


def test_healthz_requires_internal_token_only(client):
    assert client.get("/healthz", headers=headers(None)).json() == {"status": "ok"}
    assert client.get("/healthz", headers=headers(None, internal=None)).status_code == 401
