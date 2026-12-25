"""W6-B: generic OIDC SSO and auth modes against an OSS mock IdP (oidc-provider-mock).

The mock IdP runs on loopback over http, which the app only accepts with
WEB_OIDC_ALLOW_INSECURE_LOOPBACK=true (isolated tests). Its authorize form takes the
subject to log in as (``sub``), so the browser step is a plain form POST.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from authutil import BASE, PRE, add_user, authenticate, login, make_settings, temp_auth_path
from romlogger_web.app import create_app
from romlogger_web.auth import cli
from romlogger_web.auth.oidc import OidcClient, OidcError
from romlogger_web.config import Settings, auth_env

import oidc_provider_mock  # noqa: E402  (requirements-dev.txt; never skipped)

COOKIE = "__Host-rl_session"
CLIENT_ID = "rlweb-test-client"
REDIRECT = BASE + "/api/auth/oidc/callback"


@pytest.fixture(scope="module")
def idp():
    with oidc_provider_mock.run_server_in_thread() as srv:
        yield f"http://localhost:{srv.server_port}"


def oidc_settings(idp, path=None, **kw):
    kw.setdefault("oidc_client_secret", "test-only-client-secret")
    return make_settings(None, auth_db_path=path or temp_auth_path(), oidc_issuer=idp,
                         oidc_client_id=kw.pop("client_id", CLIENT_ID), oidc_redirect_uri=REDIRECT,
                         oidc_allow_insecure_loopback=True, oidc_label="Test IdP", **kw)


def sqlite(app):
    conn = sqlite3.connect(app.state.settings.auth_db_path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def set_mode_db(app, mode):
    sqlite(app).execute("INSERT INTO settings(key, value) VALUES ('auth_mode', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (mode,))


def link(app, username, sub, verified=False):
    uid = app.state.auth.store.user_by_name(username)["id"]
    sqlite(app).execute("INSERT INTO oidc_identities(issuer, subject, user_id, created_at, verified_at) "
                        "VALUES (?, ?, ?, 0, ?)", (app.state.settings.oidc_issuer, sub, uid,
                                                   1.0 if verified else None))
    return uid


def start(c, purpose="login", csrf="1"):
    return c.post("/api/auth/oidc/start", json={"purpose": purpose},
                  headers={"Origin": BASE, "X-RomLogger-CSRF": csrf})


def idp_login(authorization_url, sub, tamper=None) -> str:
    """The user's browser at the IdP: returns the callback path+query to hand back to the app."""
    if tamper:
        u = urlsplit(authorization_url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        q.update(tamper)
        authorization_url = urlunsplit(u._replace(query=urlencode(q)))
    r = httpx.post(authorization_url, data={"sub": sub}, follow_redirects=False, timeout=10)
    assert r.status_code == 302, r.text[:300]
    loc = urlsplit(r.headers["location"])
    assert f"{loc.scheme}://{loc.netloc}{loc.path}" == REDIRECT
    return f"{loc.path}?{loc.query}"


def sso(c, sub, purpose="login", csrf="1"):
    r = start(c, purpose, csrf)
    assert r.status_code == 200, r.text
    cb = idp_login(r.json()["authorization_url"], sub)
    return c.get(cb, follow_redirects=False)


# --------------------------------------------------------------------------- happy paths
@pytest.mark.parametrize("secret", ["test-only-client-secret", ""])
def test_registered_subject_logs_in(idp, secret):
    app = create_app(oidc_settings(idp, oidc_client_secret=secret))
    add_user(app, "owner1", "owner")
    uid = link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        cfg = c.get("/api/auth/config").json()
        assert cfg["sso"] == {"available": True, "label": "Test IdP"} and cfg["local_enabled"]
        r = start(c)
        url = r.json()["authorization_url"]
        q = parse_qs(urlsplit(url).query)
        assert q["code_challenge_method"] == ["S256"] and q["client_id"] == [CLIENT_ID]
        assert q["redirect_uri"] == [REDIRECT] and "nonce" in q and "state" in q and "openid" in q["scope"][0]
        assert "code_verifier" not in url
        bind = r.headers["set-cookie"]
        assert bind.startswith("__Host-rl_oidc=") and "Secure" in bind and "HttpOnly" in bind
        cb = c.get(idp_login(url, "sub-owner-1"), follow_redirects=False)
        assert cb.status_code == 302 and cb.headers["location"] == "/"
        assert COOKIE in c.cookies
        s = c.get("/api/auth/session").json()
        assert s["user"]["id"] == uid and s["method"] == "oidc" and s["mode"] == "hybrid"
    # pending row consumed; identity verified; nothing secret in audit
    conn = sqlite(app)
    assert conn.execute("SELECT COUNT(*) FROM oidc_pending").fetchone()[0] == 0
    assert conn.execute("SELECT verified_at FROM oidc_identities").fetchone()[0] > 1
    audit = json.dumps([tuple(r) for r in conn.execute("SELECT * FROM auth_audit")])
    assert "sub-owner-1" not in audit and "owner1" not in audit


def test_unregistered_subject_rejected(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        r = sso(c, "someone-else@example.invalid")
        assert r.headers["location"] == "/login?error=sso_not_registered"
        assert c.get("/api/auth/session").status_code == 401
        # email-looking subjects never auto-link to a local username
        add_user(app, "someone-else@example.invalid", "viewer")
        r = sso(c, "someone-else@example.invalid")
        assert r.headers["location"] == "/login?error=sso_not_registered"


# --------------------------------------------------------------------------- state / binding / nonce
def test_state_missing_bad_and_replayed(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        assert c.get("/api/auth/oidc/callback?code=x", follow_redirects=False).headers["location"] \
            == "/login?error=sso_failed"
        assert c.get("/api/auth/oidc/callback?code=x&state=forged", follow_redirects=False).headers["location"] \
            == "/login?error=sso_expired"
        cb = idp_login(start(c).json()["authorization_url"], "sub-owner-1")
        binding = c.cookies.get("__Host-rl_oidc")
        assert c.get(cb, follow_redirects=False).headers["location"] == "/"
        c.cookies.set("__Host-rl_oidc", binding, domain="testserver.local")
        assert c.get(cb, follow_redirects=False).headers["location"] == "/login?error=sso_expired"


def test_expired_pending_rejected(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        cb = idp_login(start(c).json()["authorization_url"], "sub-owner-1")
        sqlite(app).execute("UPDATE oidc_pending SET expires_at = 0")
        assert c.get(cb, follow_redirects=False).headers["location"] == "/login?error=sso_expired"


def test_missing_or_foreign_binding_cookie(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as victim, TestClient(app, base_url=BASE) as attacker:
        # attacker starts a flow and feeds the callback URL to a victim browser (login CSRF)
        cb = idp_login(start(attacker).json()["authorization_url"], "sub-owner-1")
        r = victim.get(cb, follow_redirects=False)
        assert r.headers["location"] == "/login?error=sso_failed"
        assert victim.get("/api/auth/session").status_code == 401
        # the state was consumed, so the attacker cannot use it either
        assert attacker.get(cb, follow_redirects=False).headers["location"] == "/login?error=sso_expired"


def test_nonce_mismatch_rejected(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        cb = idp_login(start(c).json()["authorization_url"], "sub-owner-1")
        sqlite(app).execute("UPDATE oidc_pending SET nonce = 'different-nonce'")
        assert c.get(cb, follow_redirects=False).headers["location"] == "/login?error=sso_failed"
        assert c.get("/api/auth/session").status_code == 401


def test_code_for_other_client_rejected(idp):
    """An authorization code issued to another client_id is not redeemable by this app."""
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        cb = idp_login(start(c).json()["authorization_url"], "sub-owner-1", tamper={"client_id": "other-client"})
        assert c.get(cb, follow_redirects=False).headers["location"] == "/login?error=sso_failed"


def test_idp_error_and_pkce_challenge(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        url = start(c).json()["authorization_url"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        r = c.get(f"/api/auth/oidc/callback?error=access_denied&state={state}", follow_redirects=False)
        assert r.headers["location"] == "/login?error=sso_failed"
        # PKCE: the challenge sent is S256 of the stored verifier. (The mock IdP does not
        # enforce PKCE at its token endpoint, so a verifier mismatch cannot be shown here.)
        url = start(c).json()["authorization_url"]
        import base64
        import hashlib
        verifier = sqlite(app).execute("SELECT code_verifier FROM oidc_pending").fetchone()[0]
        assert len(verifier) == 48
        expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        assert parse_qs(urlsplit(url).query)["code_challenge"] == [expect]


# --------------------------------------------------------------------------- ID token checks (unit)
class _Jwks:
    def __init__(self, key):
        self.k = key

    def get_signing_key_from_jwt(self, _token):
        return self.k            # jwt.decode accepts a key object as well as a PyJWK


@pytest.fixture(scope="module")
def keypair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _client(keypair):
    s = Settings(database_url=None, oidc_issuer="https://idp.example", oidc_client_id=CLIENT_ID,
                 oidc_redirect_uri=REDIRECT)
    c = OidcClient(s)
    c._jwk_client = lambda _uri: _Jwks(keypair.public_key())
    return c


DOC = {"issuer": "https://idp.example", "jwks_uri": "https://idp.example/jwks",
       "id_token_signing_alg_values_supported": ["RS256", "HS256", "none"]}


def _tok(keypair, alg="RS256", **over):
    now = int(time.time())
    claims = {"iss": "https://idp.example", "aud": CLIENT_ID, "sub": "s1", "iat": now, "exp": now + 300,
              "nonce": "n1"}
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    if alg == "HS256":
        return jwt.encode(claims, "shared-secret-value-long-enough-32b", algorithm="HS256")
    if alg == "none":
        return jwt.encode(claims, None, algorithm="none")
    return jwt.encode(claims, keypair, algorithm=alg)


def test_id_token_valid(keypair):
    assert _client(keypair).verify_id_token(_tok(keypair), "n1", DOC)["sub"] == "s1"
    assert _client(keypair).verify_id_token(_tok(keypair, aud=[CLIENT_ID, "x"], azp=CLIENT_ID), "n1", DOC)


@pytest.mark.parametrize("over,alg", [
    ({"aud": "other-client"}, "RS256"),
    ({"iss": "https://evil.example"}, "RS256"),
    ({"exp": int(time.time()) - 3600}, "RS256"),
    ({"iat": None}, "RS256"),
    ({"nonce": None}, "RS256"),
    ({"nonce": "other"}, "RS256"),
    ({"sub": None}, "RS256"),
    ({"aud": [CLIENT_ID, "x"]}, "RS256"),               # multiple aud without azp
    ({"azp": "other-client"}, "RS256"),
    ({}, "HS256"),
    ({}, "none"),
])
def test_id_token_rejected(keypair, over, alg):
    with pytest.raises(OidcError):
        _client(keypair).verify_id_token(_tok(keypair, alg=alg, **over), "n1", DOC)


def test_wrong_signing_key_rejected(keypair):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(OidcError):
        _client(keypair).verify_id_token(jwt.encode({"iss": "https://idp.example", "aud": CLIENT_ID,
                                                     "sub": "s", "iat": int(time.time()),
                                                     "exp": int(time.time()) + 60, "nonce": "n1"},
                                                    other, algorithm="RS256"), "n1", DOC)


# --------------------------------------------------------------------------- discovery / fail closed
class _FakeDiscovery(BaseHTTPRequestHandler):
    doc: dict = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        data = json.dumps(self.doc).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_discovery_issuer_mismatch_is_unavailable():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeDiscovery)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    _FakeDiscovery.doc = {"issuer": "https://attacker.example", "authorization_endpoint": base + "/a",
                          "token_endpoint": base + "/t", "jwks_uri": base + "/j"}
    try:
        app = create_app(oidc_settings(base))
        set_mode_db(app, "hybrid")
        with TestClient(app, base_url=BASE) as c:
            r = start(c)
            assert r.status_code == 503 and r.json()["error"]["code"] == "sso_unavailable"
        # matching issuer but non-loopback http endpoints are refused too
        _FakeDiscovery.doc = {"issuer": base, "authorization_endpoint": "http://idp.example/a",
                              "token_endpoint": base + "/t", "jwks_uri": base + "/j"}
        app = create_app(oidc_settings(base))
        set_mode_db(app, "hybrid")
        with TestClient(app, base_url=BASE) as c:
            assert start(c).status_code == 503
    finally:
        srv.shutdown()


def test_idp_down_fails_closed_without_local_fallback():
    app = create_app(oidc_settings("http://127.0.0.1:9"))
    _, pw = add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1", verified=True)
    set_mode_db(app, "sso_only")
    with TestClient(app, base_url=BASE) as c:
        r = start(c)
        assert r.status_code == 503 and r.json()["error"]["code"] == "sso_unavailable"
        r = login(c, "owner1", pw)
        assert r.status_code == 403 and r.json()["error"]["code"] == "local_disabled"
        assert c.get("/api/auth/config").json()["mode"] == "sso_only"


def test_sso_disabled_in_local_mode(idp):
    app = create_app(oidc_settings(idp))
    with TestClient(app, base_url=BASE) as c:
        assert c.get("/api/auth/config").json()["sso"]["available"] is False
        r = start(c)
        assert r.status_code == 403 and r.json()["error"]["code"] == "sso_disabled"


def test_not_configured_is_unavailable():
    app = create_app(make_settings(None))
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        r = start(c)
        assert r.status_code == 503 and r.json()["error"]["code"] == "sso_unavailable"


def test_callback_after_switch_to_local_is_disabled(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        cb = idp_login(start(c).json()["authorization_url"], "sub-owner-1")
        set_mode_db(app, "local")
        assert c.get(cb, follow_redirects=False).headers["location"] == "/login?error=sso_disabled"


# --------------------------------------------------------------------------- modes
def test_hybrid_both_then_sso_only_then_cli_recovery(idp, monkeypatch):
    s = oidc_settings(idp)
    app = create_app(s)
    _, pw = add_user(app, "owner1", "owner")
    with TestClient(app, base_url=BASE) as local, TestClient(app, base_url=BASE) as sso_c:
        sl = authenticate(local, "owner1", pw)
        h = {"X-RomLogger-CSRF": sl["csrf_token"]}
        # link own SSO identity while still in local mode (verifies the IdP setup)
        r = local.post("/api/auth/settings/mode", json={"mode": "sso_only"}, headers=h)
        assert r.status_code == 409 and r.json()["error"]["code"] == "sso_not_verified"
        r = start(local, "link", csrf="1")
        assert r.status_code == 401                         # link needs the session CSRF token
        r = sso(local, "sub-owner-1", purpose="link", csrf=sl["csrf_token"])
        assert r.headers["location"] == "/settings/access?linked=1"
        me = local.get("/api/auth/settings").json()["me"]
        assert me == {"sso_linked": True, "sso_verified": True}
        assert local.get("/api/auth/session").json()["method"] == "local"
        # hybrid: both methods
        r = local.post("/api/auth/settings/mode", json={"mode": "hybrid"}, headers=h)
        assert r.status_code == 200 and r.json()["mode"] == "hybrid"
        assert local.get("/api/auth/session").status_code == 200
        assert sso(sso_c, "sub-owner-1").headers["location"] == "/"
        ss = sso_c.get("/api/auth/session").json()
        assert ss["method"] == "oidc"
        # sso_only (by the SSO session): local sessions die, local login refused
        r = sso_c.post("/api/auth/settings/mode", json={"mode": "sso_only"},
                       headers={"Origin": BASE, "X-RomLogger-CSRF": ss["csrf_token"]})
        assert r.status_code == 200 and r.json()["mode"] == "sso_only"
        assert local.get("/api/auth/session").status_code == 401
        assert local.get("/api/vehicles").status_code == 401
        assert login(local, "owner1", pw).json()["error"]["code"] == "local_disabled"
        assert sso_c.get("/api/auth/session").status_code == 200
        cfg = local.get("/api/auth/config").json()
        assert cfg["local_enabled"] is False and cfg["sso"]["available"] is True
        # server admin recovery via CLI (same env as the app)
        _env(monkeypatch, s)
        assert cli.main(["set-mode", "local"]) == 0
        assert sso_c.get("/api/auth/session").status_code == 401   # oidc sessions revoked
        assert login(local, "owner1", pw).status_code == 200
        r = start(sso_c)
        assert r.status_code == 403 and r.json()["error"]["code"] == "sso_disabled"


def test_local_operator_switching_to_sso_only_loses_own_session(idp):
    app = create_app(oidc_settings(idp))
    _, pw = add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1", verified=True)
    with TestClient(app, base_url=BASE) as c:
        s = authenticate(c, "owner1", pw)
        r = c.post("/api/auth/settings/mode", json={"mode": "sso_only"}, headers={"X-RomLogger-CSRF": s["csrf_token"]})
        assert r.status_code == 200 and COOKIE in r.headers.get("set-cookie", "")
        assert c.get("/api/auth/session").status_code == 401


def test_link_conflicts_and_unlink(idp):
    app = create_app(oidc_settings(idp))
    _, pw_a = add_user(app, "owner1", "owner")
    _, pw_b = add_user(app, "viewer1", "viewer")
    vid = link(app, "viewer1", "sub-viewer")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as a, TestClient(app, base_url=BASE) as v:
        sa = authenticate(a, "owner1", pw_a)
        # an identity already linked to someone else cannot be taken over
        r = sso(a, "sub-viewer", purpose="link", csrf=sa["csrf_token"])
        assert r.headers["location"] == "/login?error=sso_failed"
        assert sso(v, "sub-viewer").headers["location"] == "/"
        assert v.get("/api/auth/session").json()["user"]["role"] == "viewer"   # SSO never promotes
        assert v.get("/api/admin/vehicles").status_code == 403
        r = a.post("/api/auth/settings/unlink", json={"user_id": vid}, headers={"X-RomLogger-CSRF": sa["csrf_token"]})
        assert r.status_code == 200
        assert [u for u in r.json()["users"] if u["id"] == vid][0]["sso_linked"] is False
        assert v.get("/api/auth/session").status_code == 401
        assert sso(v, "sub-viewer").headers["location"] == "/login?error=sso_not_registered"
        r = a.post("/api/auth/settings/unlink", json={"user_id": "nope"}, headers={"X-RomLogger-CSRF": sa["csrf_token"]})
        assert r.status_code == 404


def _assert_relinked(app, old, new_c, local, uid, sub_old, sub_new):
    """After a relink: the old subject's SSO session is dead, the old subject can no longer
    log in, the new subject can, and the local session survives."""
    assert old.get("/api/auth/session").status_code == 401
    assert old.get("/api/vehicles").status_code == 401
    assert sso(old, sub_old).headers["location"] == "/login?error=sso_not_registered"
    assert sso(new_c, sub_new).headers["location"] == "/"
    assert new_c.get("/api/auth/session").json()["user"]["id"] == uid
    assert local.get("/api/auth/session").json()["method"] == "local"
    rows = sqlite(app).execute("SELECT subject FROM oidc_identities WHERE user_id = ?", (uid,)).fetchall()
    assert [r["subject"] for r in rows] == [sub_new]


def test_web_relink_revokes_old_subject_sessions(idp):
    """P1-1 (#142 review): changing the linked subject from the Web ends the old subject's SSO sessions."""
    app = create_app(oidc_settings(idp))
    _, pw = add_user(app, "owner1", "owner")
    uid = link(app, "owner1", "sub-old", verified=True)
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as old, TestClient(app, base_url=BASE) as new_c, \
            TestClient(app, base_url=BASE) as local:
        assert sso(old, "sub-old").headers["location"] == "/"
        assert old.get("/api/auth/session").json()["method"] == "oidc"
        sl = authenticate(local, "owner1", pw)
        r = sso(local, "sub-new", purpose="link", csrf=sl["csrf_token"])
        assert r.headers["location"] == "/settings/access?linked=1"
        _assert_relinked(app, old, new_c, local, uid, "sub-old", "sub-new")
        # re-linking the same subject keeps existing SSO sessions
        r = sso(local, "sub-new", purpose="link", csrf=sl["csrf_token"])
        assert r.headers["location"] == "/settings/access?linked=1"
        assert new_c.get("/api/auth/session").status_code == 200


def test_cli_relink_revokes_old_subject_sessions(idp, monkeypatch, capsys):
    """P1-1 (#142 review): the same for link-oidc from the CLI."""
    s = oidc_settings(idp)
    app = create_app(s)
    _, pw = add_user(app, "owner1", "owner")
    uid = link(app, "owner1", "sub-old", verified=True)
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as old, TestClient(app, base_url=BASE) as new_c, \
            TestClient(app, base_url=BASE) as local:
        assert sso(old, "sub-old").headers["location"] == "/"
        authenticate(local, "owner1", pw)
        _env(monkeypatch, s)
        assert cli.main(["link-oidc", "--username", "owner1", "--subject", "sub-new"]) == 0
        assert "1 SSO session(s) of the user revoked" in capsys.readouterr().out
        _assert_relinked(app, old, new_c, local, uid, "sub-old", "sub-new")


def test_login_callback_racing_relink_gets_no_session(idp):
    """P1-1 (#142 review): a callback for the old subject that completes at the IdP before a
    relink but reaches the app after it must not create a session. The narrower window (relink
    committing between identity lookup and session creation) is closed structurally: the lookup
    now runs inside the same BEGIN IMMEDIATE transaction that creates the session."""
    app = create_app(oidc_settings(idp))
    _, pw = add_user(app, "owner1", "owner")
    uid = link(app, "owner1", "sub-old", verified=True)
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as old, TestClient(app, base_url=BASE) as local:
        cb = idp_login(start(old).json()["authorization_url"], "sub-old")   # IdP done, callback pending
        sl = authenticate(local, "owner1", pw)
        assert sso(local, "sub-new", purpose="link", csrf=sl["csrf_token"]).headers["location"] \
            == "/settings/access?linked=1"
        r = old.get(cb, follow_redirects=False)
        assert r.headers["location"] == "/login?error=sso_not_registered"
        assert old.get("/api/auth/session").status_code == 401
        n = sqlite(app).execute("SELECT COUNT(*) FROM sessions WHERE user_id = ? AND method = 'oidc'",
                                (uid,)).fetchone()[0]
        assert n == 0


def test_unlink_last_sso_owner_in_sso_only_refused(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    uid = link(app, "owner1", "sub-owner-1", verified=True)
    set_mode_db(app, "sso_only")
    with TestClient(app, base_url=BASE) as c:
        s = sso(c, "sub-owner-1")
        assert s.headers["location"] == "/"
        csrf = c.get("/api/auth/session").json()["csrf_token"]
        r = c.post("/api/auth/settings/unlink", json={"user_id": uid}, headers={"Origin": BASE, "X-RomLogger-CSRF": csrf})
        assert r.status_code == 409 and r.json()["error"]["code"] == "would_lock_out"


def test_oidc_client_change_revokes_oidc_sessions(idp):
    path = temp_auth_path()
    app = create_app(oidc_settings(idp, path=path))
    _, pw = add_user(app, "owner1", "owner")
    link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c, TestClient(app, base_url=BASE) as lc:
        assert sso(c, "sub-owner-1").headers["location"] == "/"
        authenticate(lc, "owner1", pw)
        token, ltoken = c.cookies.get(COOKIE), lc.cookies.get(COOKIE)
    create_app(oidc_settings(idp, path=path))                     # same config: kept
    app3 = create_app(oidc_settings(idp, path=path, client_id="another-client"))
    with TestClient(app3, base_url=BASE) as c3:
        c3.cookies.set(COOKIE, token)
        assert c3.get("/api/auth/session").status_code == 401
        c3.cookies.set(COOKIE, ltoken)
        assert c3.get("/api/auth/session").status_code == 200


def test_disabled_user_cannot_sso(idp):
    app = create_app(oidc_settings(idp))
    add_user(app, "owner1", "owner")
    uid = link(app, "owner1", "sub-owner-1")
    set_mode_db(app, "hybrid")
    sqlite(app).execute("UPDATE users SET disabled = 1 WHERE id = ?", (uid,))
    with TestClient(app, base_url=BASE) as c:
        assert sso(c, "sub-owner-1").headers["location"] == "/login?error=sso_failed"


def test_settings_show_oidc_without_secret(idp):
    app = create_app(oidc_settings(idp))
    _, pw = add_user(app, "owner1", "owner")
    with TestClient(app, base_url=BASE) as c:
        authenticate(c, "owner1", pw)
        r = c.get("/api/auth/settings")
        o = r.json()["oidc"]
        assert o == {"configured": True, "issuer": idp, "client_id": CLIENT_ID, "redirect_uri": REDIRECT,
                     "scopes": ["openid", "profile"], "client_secret_set": True, "label": "Test IdP",
                     "locked": True}
        assert "test-only-client-secret" not in r.text
        assert "test-only-client-secret" not in c.get("/api/auth/config").text


# --------------------------------------------------------------------------- env validation
def _env(monkeypatch, s: Settings):
    for k, v in {"WEB_AUTH_DB_PATH": s.auth_db_path, "WEB_OIDC_ISSUER": s.oidc_issuer,
                 "WEB_OIDC_CLIENT_ID": s.oidc_client_id, "WEB_OIDC_REDIRECT_URI": s.oidc_redirect_uri,
                 "WEB_OIDC_CLIENT_SECRET": s.oidc_client_secret,
                 "WEB_OIDC_ALLOW_INSECURE_LOOPBACK": "true" if s.oidc_allow_insecure_loopback else "false"}.items():
        monkeypatch.setenv(k, v)


@pytest.mark.parametrize("env,ok", [
    ({}, True),
    ({"WEB_OIDC_ISSUER": "https://idp.example", "WEB_OIDC_CLIENT_ID": "c",
      "WEB_OIDC_REDIRECT_URI": "https://web.example/api/auth/oidc/callback"}, True),
    ({"WEB_OIDC_ISSUER": "https://idp.example"}, False),                                   # partial
    ({"WEB_OIDC_ISSUER": "http://idp.example", "WEB_OIDC_CLIENT_ID": "c",
      "WEB_OIDC_REDIRECT_URI": "https://web.example/api/auth/oidc/callback"}, False),      # http issuer
    ({"WEB_OIDC_ISSUER": "http://idp.example", "WEB_OIDC_CLIENT_ID": "c", "WEB_OIDC_ALLOW_INSECURE_LOOPBACK": "true",
      "WEB_OIDC_REDIRECT_URI": "https://web.example/api/auth/oidc/callback"}, False),      # not loopback
    ({"WEB_OIDC_ISSUER": "http://127.0.0.1:5000", "WEB_OIDC_CLIENT_ID": "c", "WEB_OIDC_ALLOW_INSECURE_LOOPBACK": "true",
      "WEB_OIDC_REDIRECT_URI": "https://web.example/api/auth/oidc/callback"}, True),
    ({"WEB_OIDC_ISSUER": "https://idp.example", "WEB_OIDC_CLIENT_ID": "c",
      "WEB_OIDC_REDIRECT_URI": "https://web.example/elsewhere"}, False),                   # wrong path
    ({"WEB_OIDC_ISSUER": "https://idp.example", "WEB_OIDC_CLIENT_ID": "c",
      "WEB_OIDC_REDIRECT_URI": "https://web.example/api/auth/oidc/callback", "WEB_OIDC_SCOPES": "profile"}, False),
    ({"WEB_OIDC_CLIENT_SECRET": "a", "WEB_OIDC_CLIENT_SECRET_FILE": "/x"}, False),
])
def test_oidc_env_validation(monkeypatch, env, ok):
    for k in list(__import__("os").environ):
        if k.startswith("WEB_OIDC_"):
            monkeypatch.delenv(k)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    if ok:
        auth_env()
    else:
        with pytest.raises(ValueError):
            auth_env()


def test_secret_file(monkeypatch, tmp_path):
    f = tmp_path / "secret"
    f.write_text("from-file-secret\n")
    monkeypatch.setenv("WEB_OIDC_CLIENT_SECRET_FILE", str(f))
    monkeypatch.setenv("WEB_OIDC_ISSUER", "https://idp.example")
    monkeypatch.setenv("WEB_OIDC_CLIENT_ID", "c")
    monkeypatch.setenv("WEB_OIDC_REDIRECT_URI", "https://web.example/api/auth/oidc/callback")
    monkeypatch.delenv("WEB_OIDC_CLIENT_SECRET", raising=False)
    assert auth_env()["oidc_client_secret"] == "from-file-secret"


def test_pre_login_body_checks(idp):
    app = create_app(oidc_settings(idp))
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        r = c.post("/api/auth/oidc/start", json={"purpose": "other"}, headers=PRE)
        assert r.status_code == 422
        r = c.post("/api/auth/oidc/start", json={"purpose": "login"}, headers={"Origin": "https://evil.example",
                                                                               "X-RomLogger-CSRF": "1"})
        assert r.status_code == 403
        r = c.post("/api/auth/oidc/start", json={"purpose": "link"}, headers=PRE)
        assert r.status_code == 401


def test_oidc_start_is_throttled(idp):
    # Unauthenticated start floods must not evict real pending logins (review P2-3).
    app = create_app(oidc_settings(idp))
    set_mode_db(app, "hybrid")
    with TestClient(app, base_url=BASE) as c:
        codes = [start(c).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_issuer_kept_exact():
    from romlogger_web.config import Settings
    from romlogger_web.auth.oidc import OidcClient
    s = Settings(database_url=None, oidc_issuer="https://idp.example.invalid/", oidc_client_id="c",
                 oidc_redirect_uri="https://web.example.invalid/api/auth/oidc/callback")
    assert OidcClient(s).issuer == "https://idp.example.invalid/"
