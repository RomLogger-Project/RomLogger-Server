"""Management API authentication boundary (shared contract §3). Synthetic keys only."""
import pytest
from fastapi.testclient import TestClient

from product_v1.admin_api.app import create_app
from product_v1.admin_api.auth import AdminSettings, ConfigError
from admin_api_keys import ISSUER, OWNER, Keys, env_for, headers

KEYS = Keys()
OTHER = Keys(kid="test-kid-1")   # same kid, different key: signature must fail


@pytest.fixture
def client(monkeypatch, tmp_path):
    env_for(monkeypatch, KEYS.write_jwks(tmp_path / "jwks.json"))
    with TestClient(create_app()) as c:
        yield c


def test_owner_token_accepted(client):
    r = client.get("/admin/v1/me", headers=headers(KEYS.token()))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["roles"] == ["admin", "approver", "planner", "reader"]
    assert OWNER not in r.text and len(body["subject_hint"]) == 12
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("make,status", [
    (lambda: headers(None), 401),                                     # no JWT
    (lambda: headers(KEYS.token(), internal=None), 401),              # no internal token
    (lambda: headers(KEYS.token(), internal="wrong" * 10), 401),
    (lambda: headers(OTHER.token()), 401),                            # bad signature
    (lambda: headers(KEYS.token(aud="other-aud")), 401),
    (lambda: headers(KEYS.token(iss=ISSUER + ".evil")), 401),
    (lambda: headers(KEYS.token(ttl=-120)), 401),                     # expired
    (lambda: headers("not.a.jwt"), 401),
    (lambda: headers(KEYS.token(email="someone@example.invalid")), 403),   # not the owner
    (lambda: headers(KEYS.token(email=None)), 403),
])
def test_rejections(client, make, status):
    r = client.get("/admin/v1/me", headers=make())
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] in ("unauthorized", "forbidden")
    assert "eyJ" not in r.text


def test_hs256_with_public_key_confusion_rejected(client):
    import base64
    import hashlib
    import hmac
    import json
    import time

    def b64(d: bytes) -> str:
        return base64.urlsafe_b64encode(d).rstrip(b"=").decode()
    now = int(time.time())
    head = b64(json.dumps({"alg": "HS256", "kid": KEYS.kid, "typ": "JWT"}).encode())
    body = b64(json.dumps({"sub": "x", "email": OWNER, "aud": "test-aud-0123456789abcdef",
                           "iss": ISSUER, "iat": now, "exp": now + 300}).encode())
    secret = json.dumps(KEYS.jwks["keys"][0]).encode()
    sig = b64(hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest())
    assert client.get("/admin/v1/me", headers=headers(f"{head}.{body}.{sig}")).status_code == 401


def test_mutation_requires_json(client):
    r = client.post("/admin/v1/me", headers=headers(KEYS.token()), content="a=b")
    assert r.status_code == 415


@pytest.mark.parametrize("unset", ["ROMLOGGER_ADMIN_API_ENABLED", "ROMLOGGER_ADMIN_ACCESS_AUD",
                                   "ROMLOGGER_ADMIN_ACCESS_ISSUER", "ROMLOGGER_ADMIN_OWNER_EMAILS",
                                   "ROMLOGGER_ADMIN_INTERNAL_TOKEN", "ROMLOGGER_ADMIN_ACCESS_JWKS_FILE"])
def test_refuses_to_start_without_config(monkeypatch, tmp_path, unset):
    env_for(monkeypatch, KEYS.write_jwks(tmp_path / "jwks.json"))
    monkeypatch.delenv(unset)
    with pytest.raises(ConfigError):
        create_app()


def test_jwks_url_must_be_https(monkeypatch, tmp_path):
    env_for(monkeypatch, KEYS.write_jwks(tmp_path / "jwks.json"))
    monkeypatch.delenv("ROMLOGGER_ADMIN_ACCESS_JWKS_FILE")
    monkeypatch.setenv("ROMLOGGER_ADMIN_ACCESS_JWKS_URL", "http://example.invalid/certs")
    with pytest.raises(ConfigError):
        AdminSettings.from_env().validate()


@pytest.mark.parametrize("url,ok", [
    ("https://example-team.cloudflareaccess.com/cdn-cgi/access/certs", True),
    ("https://attacker.example.invalid/cdn-cgi/access/certs", False),
])
def test_jwks_url_must_be_on_issuer_host(monkeypatch, tmp_path, url, ok):
    env_for(monkeypatch, KEYS.write_jwks(tmp_path / "jwks.json"))
    monkeypatch.delenv("ROMLOGGER_ADMIN_ACCESS_JWKS_FILE")
    monkeypatch.setenv("ROMLOGGER_ADMIN_ACCESS_JWKS_URL", url)
    if ok:
        AdminSettings.from_env().validate()
    else:
        with pytest.raises(ConfigError):
            AdminSettings.from_env().validate()


def test_healthz_requires_internal_token_only(client):
    assert client.get("/healthz", headers=headers(None)).json() == {"status": "ok"}
    assert client.get("/healthz", headers=headers(None, internal=None)).status_code == 401
