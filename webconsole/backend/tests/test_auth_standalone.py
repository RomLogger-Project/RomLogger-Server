"""Settings in the browser: first owner, users, SSO provider, time zone, http/https cookies,
and the login for AI applications (docs/interfaces/web_auth_v1.md §4.5, §5.1, §7)."""
from __future__ import annotations

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import oidc_provider_mock
import pytest
from fastapi.testclient import TestClient

from authutil import BASE, PRE, add_user, authenticate, login, make_settings, temp_auth_path
from romlogger_web.app import create_app
from romlogger_web.auth.service import AuthService
from test_auth_oidc import idp_login, link

PW = "correct horse battery"
SECRET = "test-only-shared-client-secret-0123456789"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
CALLBACK = BASE + "/auth/callback"


@pytest.fixture(scope="module")
def idp():
    with oidc_provider_mock.run_server_in_thread() as srv:
        yield f"http://localhost:{srv.server_port}"


def client(app, base=BASE):
    return TestClient(app, base_url=base)


@pytest.fixture
def owner():
    app = create_app(make_settings(None, mcp_client_secret=SECRET, oidc_allow_insecure_loopback=True))
    _, pw = add_user(app, "boss")
    with client(app) as c:
        authenticate(c, "boss", pw)
        yield app, c


def act(c, path, **body):
    return c.post("/api/auth/settings/" + path, json=body)


def code_of(r):
    return r.json()["error"]["code"]


# ---------------------------------------------------------------- first owner
def test_first_owner_in_the_browser(capsys):
    app = create_app(make_settings(None, browser_setup=True))
    code = app.state.auth.accounts.code
    assert code in capsys.readouterr().out
    with client(app) as c:
        assert c.get("/api/auth/config").json()["browser_setup"]

        def setup(code, username="Boss", password=PW, headers=PRE):
            return c.post("/api/auth/setup", json={"code": code, "username": username, "password": password},
                          headers=headers)

        assert code_of(setup("AAAAA-AAAAA")) == "invalid_setup_code"
        assert code_of(setup(code, password="short")) == "weak_password"
        assert code_of(setup(code, username="a b")) == "invalid_username"
        assert setup(code, headers={**PRE, "Origin": "https://evil.example"}).status_code == 403
        r = setup(code.lower().replace("-", " "))
        assert r.status_code == 200 and r.json()["user"]["role"] == "owner"
        assert c.get("/api/auth/settings").status_code == 200
        assert not c.get("/api/auth/config").json()["browser_setup"]
        c.cookies.clear()
        assert setup(code).status_code == 401              # closed for good
    assert create_app(make_settings(None, browser_setup=True, auth_db_path=app.state.settings.auth_db_path)
                      ).state.auth.accounts.code is None


# ---------------------------------------------------------------- users
def test_owner_manages_users(owner):
    app, c = owner
    r = act(c, "user-create", username="Friend", role="viewer", password=PW)
    assert r.status_code == 200
    friend = next(u for u in r.json()["users"] if u["username"] == "friend")
    me = next(u for u in r.json()["users"] if u["username"] == "boss")
    assert code_of(act(c, "user-create", username="friend", role="viewer", password=PW)) == "username_taken"
    assert act(c, "user-create", username="x", role="admin", password=PW).status_code == 422
    with client(app) as f:
        assert login(f, "friend", PW).status_code == 200
        assert f.get("/api/auth/settings").status_code == 403
        assert act(c, "user-password", user_id=friend["id"], password="another long one").status_code == 200
        assert f.get("/api/auth/session").status_code == 401
        assert login(f, "friend", PW).status_code == 401
        assert login(f, "friend", "another long one").status_code == 200
        assert act(c, "user-update", user_id=friend["id"], disabled=True).status_code == 200
        assert f.get("/api/auth/session").status_code == 401
        assert login(f, "friend", "another long one").status_code == 401
    r = act(c, "user-update", user_id=friend["id"], disabled=False, role="owner")
    assert next(u for u in r.json()["users"] if u["id"] == friend["id"])["role"] == "owner"
    for path, body in (("user-update", {"role": "viewer"}), ("user-update", {"disabled": True}),
                       ("user-password", {"password": PW})):
        assert code_of(act(c, path, user_id=me["id"], **body)) == "own_account"
    assert act(c, "user-update", user_id="nope", disabled=True).status_code == 404


# ---------------------------------------------------------------- SSO and time zone
def test_sso_provider_saved_in_the_browser(owner, idp):
    app, c = owner
    good = {"issuer": idp, "client_id": "web", "client_secret": "s3cret-value", "label": "My IdP"}
    assert code_of(act(c, "oidc", **{**good, "issuer": "http://idp.example"})) == "invalid_issuer"
    assert code_of(act(c, "oidc", **{**good, "issuer": idp + "/"})) == "oidc_issuer_mismatch"
    assert code_of(act(c, "oidc", **{**good, "issuer": "http://localhost:9"})) == "oidc_unreachable"
    assert not c.get("/api/auth/settings").json()["oidc"]["configured"]
    r = act(c, "oidc", **good)
    assert r.status_code == 200, r.text
    o = r.json()["oidc"]
    assert o["redirect_uri"] == BASE + "/api/auth/oidc/callback" and o["client_secret_set"] and not o["locked"]
    assert "s3cret-value" not in r.text
    path = app.state.auth.store.path
    assert b"s3cret-value" not in b"".join(p.read_bytes() for p in path.parent.glob("auth.sqlite3*"))
    assert path.with_name("settings.key").stat().st_mode & 0o077 == 0
    # label change keeps the secret; another provider does not receive it
    act(c, "oidc", **{**good, "client_secret": None, "label": "Renamed"})
    assert app.state.auth.s.oidc_client_secret == "s3cret-value"
    act(c, "oidc", **{**good, "client_secret": None, "client_id": "other"})
    assert app.state.auth.s.oidc_client_secret == ""
    act(c, "oidc", **good)
    # usable after a restart, without any environment variable
    again = AuthService(app.state.auth.base)
    assert again.s.oidc_client_secret == "s3cret-value" and again.oidc is not None
    # login through it, returning to the page that asked
    assert act(c, "mode", mode="hybrid").status_code == 200
    link_id(app, idp)
    with client(app) as b:
        for target, want in (("/oauth/authorize?a=1", "/oauth/authorize?a=1"), ("//evil.example", "/"),
                             ("/\\evil", "/"), ("https://evil.example", "/")):
            r = b.post("/api/auth/oidc/start", json={"purpose": "login", "return_to": target}, headers=PRE)
            cb = b.get(idp_login(r.json()["authorization_url"], "sub-1"), follow_redirects=False)
            assert cb.headers["location"] == want
        act(c, "mode", mode="local")
        act(c, "mode", mode="hybrid")
    assert code_of(act(c, "oidc", **{**good, "label": "x" * 41})) == "invalid_request"
    r = act(c, "oidc-remove")
    assert not r.json()["oidc"]["configured"] and r.json()["mode"] == "local"


def link_id(app, issuer):
    app.state.settings = app.state.auth.s
    return link(app, "boss", "sub-1", verified=True)


def test_sso_only_keeps_its_provider(owner, idp):
    app, c = owner
    good = {"issuer": idp, "client_id": "web", "client_secret": "s", "label": ""}
    act(c, "oidc", **good)
    link_id(app, idp)
    act(c, "mode", mode="hybrid")
    r = c.post("/api/auth/oidc/start", json={"purpose": "login"})
    c.get(idp_login(r.json()["authorization_url"], "sub-1"), follow_redirects=False)
    c.headers["X-RomLogger-CSRF"] = c.get("/api/auth/session").json()["csrf_token"]
    assert act(c, "mode", mode="sso_only").status_code == 200
    assert code_of(act(c, "oidc-remove")) == "would_lock_out"
    assert code_of(act(c, "oidc", **{**good, "client_id": "other"})) == "would_lock_out"
    assert act(c, "oidc", **{**good, "client_secret": "rotated"}).status_code == 200


def test_environment_wins_and_timezone(owner, idp):
    app, c = owner
    assert code_of(act(c, "display-tz", display_tz="Mars/Base")) == "invalid_timezone"
    assert code_of(act(c, "display-tz", display_tz="../etc/passwd")) == "invalid_timezone"
    assert act(c, "display-tz", display_tz="Europe/Berlin").json()["display_tz"] == {
        "value": "Europe/Berlin", "locked": False}
    assert c.get("/api/status").json()["display_tz"] == "Europe/Berlin"
    fixed = create_app(make_settings(None, display_tz_fixed=True, oidc_issuer=idp, oidc_client_id="env",
                                     oidc_redirect_uri=BASE + "/api/auth/oidc/callback",
                                     oidc_allow_insecure_loopback=True))
    _, pw = add_user(fixed, "boss")
    with client(fixed) as f:
        authenticate(f, "boss", pw)
        assert code_of(act(f, "display-tz", display_tz="Europe/Berlin")) == "setting_locked"
        assert code_of(act(f, "oidc", issuer=idp, client_id="x", label="")) == "setting_locked"
        assert code_of(act(f, "oidc-remove")) == "setting_locked"


def test_sso_needs_https_address():
    app = create_app(make_settings(None, cookie_auto=True))
    _, pw = add_user(app, "boss")
    with client(app, "http://192.0.2.5:8080") as c:
        r = c.post("/api/auth/login", json={"username": "boss", "password": pw},
                   headers={"Origin": "http://192.0.2.5:8080", "X-RomLogger-CSRF": "1"})
        c.headers.update({"Origin": "http://192.0.2.5:8080", "X-RomLogger-CSRF": r.json()["csrf_token"]})
        assert code_of(act(c, "oidc", issuer="https://idp.example", client_id="x", label="")) == "https_required"


# ---------------------------------------------------------------- cookies
def test_auto_cookie_follows_the_scheme():
    app = create_app(make_settings(None, cookie_auto=True))
    _, pw = add_user(app, "boss")
    creds = {"username": "boss", "password": pw}
    with client(app, "http://car.lan:8080") as c:
        r = c.post("/api/auth/login", json=creds, headers={"Origin": "http://car.lan:8080", "X-RomLogger-CSRF": "1"})
        assert r.headers["set-cookie"].startswith("rl_session=") and "Secure" not in r.headers["set-cookie"]
        assert c.get("/api/auth/session").status_code == 200
        plain = c.cookies["rl_session"]
        # the same plain cookie is worthless on https
        r = c.get("/api/auth/session", headers={"X-Forwarded-Proto": "https", "Cookie": f"rl_session={plain}"})
        assert r.status_code == 401
    # TLS ends at the entrance: the app itself sees http
    with client(app, "http://car.example") as c:
        r = c.post("/api/auth/login", json=creds, headers={"Origin": "https://car.example", "X-RomLogger-CSRF": "1"})
        assert r.headers["set-cookie"].startswith("__Host-rl_session=") and "Secure" in r.headers["set-cookie"]


# ---------------------------------------------------------------- AI login
def authorize(c, **kw):
    q = {"response_type": "code", "client_id": "romlogger-mcp", "redirect_uri": CALLBACK, "state": "st",
         "code_challenge": CHALLENGE, "code_challenge_method": "S256", "scope": "telemetry.read plan.draft evil", **kw}
    return c.get("/oauth/authorize", params=q, follow_redirects=False)


def token(c, auth=("romlogger-mcp", SECRET), **form):
    return c.post("/oauth/token", data=form, auth=auth)


def code_from(r):
    return parse_qs(urlsplit(r.headers["location"]).query)["code"][0]


def exchange(c, code, **kw):
    return token(c, **{"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
                       "code_verifier": VERIFIER, **kw})


def introspect(c, tok, auth=("romlogger-mcp", SECRET)):
    return c.post("/oauth/introspect", data={"token": tok}, auth=auth)


def test_ai_login_full_flow(owner):
    app, c = owner
    with client(app) as anon:
        r = authorize(anon)
        loc = r.headers["location"]
        assert loc.startswith("/login?redirect=%2Foauth%2Fauthorize%3F") and "code=" not in loc.replace("code%5F", "")
    r = authorize(c)
    assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?") and "state=st" in r.headers["location"]
    code = code_from(r)
    t = exchange(c, code).json()
    assert t["scope"] == "telemetry.read plan.draft"
    info = introspect(c, t["access_token"]).json()
    uid = app.state.auth.store.user_by_name("boss")["id"]
    assert info["active"] and info["iss"] == "romlogger" and info["sub"] == uid and info["web_role"] == "owner"
    assert exchange(c, code).json()["error"] == "invalid_grant"          # single use
    assert introspect(c, t["refresh_token"]).json() == {"active": False}
    r = token(c, grant_type="refresh_token", refresh_token=t["refresh_token"]).json()
    assert introspect(c, r["access_token"]).json()["active"] and r["refresh_token"] == t["refresh_token"]
    raw = b"".join(p.read_bytes() for p in app.state.auth.store.path.parent.glob("auth.sqlite3*"))
    assert t["access_token"].encode() not in raw and t["refresh_token"].encode() not in raw


def test_ai_login_rejects(owner):
    app, c = owner
    for kw in ({"client_id": "x"}, {"redirect_uri": "https://evil.example/auth/callback"},
               {"redirect_uri": BASE + "/other"}, {"redirect_uri": CALLBACK + "?x=1"}):
        assert authorize(c, **kw).status_code == 400
    assert "error=invalid_request" in authorize(c, code_challenge_method="plain").headers["location"]
    code = code_from(authorize(c))
    assert exchange(c, code, code_verifier="w" * 50).json()["error"] == "invalid_grant"
    assert exchange(c, code).json()["error"] == "invalid_grant"          # burnt by the wrong attempt
    assert exchange(c, code_from(authorize(c)), redirect_uri=BASE + "/x").status_code == 400
    assert token(c, auth=("romlogger-mcp", "wrong"), grant_type="refresh_token").status_code == 401
    assert introspect(c, "x", auth=("romlogger-mcp", "")).status_code == 401
    assert token(c, grant_type="password").json()["error"] == "unsupported_grant_type"
    assert c.post("/oauth/token", content=b"a" * 20000, auth=("romlogger-mcp", SECRET)).status_code == 413


@pytest.mark.parametrize("change", ["user-update", "user-password"])
def test_ai_login_ends_with_the_account(owner, change):
    app, c = owner
    act(c, "user-create", username="friend", role="viewer", password=PW)
    uid = app.state.auth.store.user_by_name("friend")["id"]
    with client(app) as f:
        authenticate(f, "friend", PW)
        t = exchange(f, code_from(authorize(f))).json()
        f.post("/api/auth/logout", json={})
        info = introspect(c, t["access_token"]).json()
        assert info["active"] and info["web_role"] == "viewer"          # logging out keeps the AI connection
        assert act(c, change, user_id=uid, **({"disabled": True} if change == "user-update"
                                             else {"password": PW + "2"})).status_code == 200
        assert not introspect(c, t["access_token"]).json()["active"]
        assert token(f, grant_type="refresh_token", refresh_token=t["refresh_token"]).status_code == 400


def test_ai_login_off_without_secret():
    app = create_app(make_settings(None))
    with client(app) as c:
        assert authorize(c).status_code == 404 and token(c).status_code in (404, 405)


def test_old_auth_store_gets_the_new_column():
    import sqlite3
    path = temp_auth_path()
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE oidc_pending (state_hash TEXT PRIMARY KEY, nonce TEXT NOT NULL, code_verifier TEXT NOT NULL,"
               " purpose TEXT NOT NULL, user_id TEXT, binding_hash TEXT NOT NULL, created_at REAL NOT NULL,"
               " expires_at REAL NOT NULL)")
    db.commit()
    AuthService(make_settings(None, auth_db_path=path))
    assert "return_to" in {r[1] for r in db.execute("PRAGMA table_info(oidc_pending)")}
