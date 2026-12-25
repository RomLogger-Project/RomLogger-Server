"""W6-A: local login, sessions, CSRF/Origin, rate limiting, roles (no product DB needed)."""
from __future__ import annotations

import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from authutil import BASE, PRE, add_user, authenticate, login, make_settings
from romlogger_web.app import create_app
from romlogger_web.auth import guard
from romlogger_web.auth.store import AuthStore, AuthStoreError

COOKIE = "__Host-rl_session"


@pytest.fixture
def app():
    return create_app(make_settings(None))


@pytest.fixture
def c(app):
    with TestClient(app, base_url=BASE) as client:
        yield client


def db(app) -> sqlite3.Connection:
    conn = sqlite3.connect(app.state.settings.auth_db_path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def post(c, path, body=None, **headers):
    h = {"Origin": BASE, "Content-Type": "application/json"}
    h.update(headers)
    h = {k: v for k, v in h.items() if v is not None}
    import json
    return c.post(path, content=json.dumps(body or {}), headers=h)


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "00000000-0000-4000-8000-000000000000", path).replace(":path", "")


# --------------------------------------------------------------------------- setup / allowlist
def test_empty_store_requires_setup_and_blocks_data(app, c):
    cfg = c.get("/api/auth/config").json()
    assert cfg == {"mode": "local", "local_enabled": True, "sso": {"available": False, "label": "SSO"},
                   "setup_required": True, "browser_setup": False}
    assert c.get("/api/vehicles").status_code == 401
    assert c.get("/api/health").status_code == 200
    # no setup endpoint, no default credentials
    for name in ("admin", "owner", "root"):
        assert login(c, name, "admin").status_code == 401
    assert post(c, "/api/auth/setup", {}, **{"X-RomLogger-CSRF": "1"}).status_code == 401


def test_every_api_route_requires_session(app, c):
    seen = 0
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/"):
            continue
        for method in sorted(getattr(route, "methods", None) or ()):
            if method == "HEAD" or (method, path) in guard.PUBLIC:
                continue
            url = _concrete(path.replace("{path:path}", "vehicles"))
            if path.endswith("/export.csv"):
                url += "?data=real"
            r = c.request(method, url, headers={"Origin": BASE, "X-RomLogger-CSRF": "1",
                                                "Content-Type": "application/json"}, content=b"{}")
            assert r.status_code == 401, (method, url, r.status_code)
            assert r.json()["error"]["code"] == "unauthenticated"
            seen += 1
    assert seen >= 20
    for p in ("/api/status", "/api/vehicles/00000000-0000-4000-8000-000000000000/export.csv",
              "/api/auth/session", "/api/auth/settings", "/api/admin/vehicles", "/api/nonexistent"):
        assert c.get(p).status_code == 401, p


def test_spa_paths_stay_public(c):
    r = c.get("/login")
    assert r.status_code in (200, 404)        # no static dir in unit tests; never 401
    assert r.status_code != 401


# --------------------------------------------------------------------------- login / logout
def test_login_logout_and_cookie_flags(app, c):
    uid, pw = add_user(app, "Alice", "owner")
    r = login(c, "alice", pw)
    assert r.status_code == 200
    body = r.json()
    assert body["user"] == {"id": uid, "username": "alice", "role": "owner"}
    assert body["method"] == "local" and body["mode"] == "local" and len(body["csrf_token"]) >= 32
    sc = r.headers["set-cookie"]
    assert sc.startswith(COOKIE + "=") and "Secure" in sc and "HttpOnly" in sc
    assert "samesite=lax" in sc.lower() and "Path=/" in sc and "Domain" not in sc
    token = c.cookies.get(COOKIE)
    assert token and token not in r.text
    # only the SHA-256 is stored
    rows = db(app).execute("SELECT id_hash FROM sessions").fetchall()
    assert len(rows) == 1 and rows[0]["id_hash"] != token and len(rows[0]["id_hash"]) == 64
    assert c.get("/api/auth/session").json()["user"]["id"] == uid
    assert c.get("/api/status").status_code == 503             # authenticated; DB not configured
    assert c.get("/api/status").json()["auth"] == {"mode": "local", "insecure_cookie": False}
    # logout needs the session CSRF token
    assert post(c, "/api/auth/logout", **{"X-RomLogger-CSRF": "1"}).status_code == 403
    r = post(c, "/api/auth/logout", **{"X-RomLogger-CSRF": body["csrf_token"]})
    assert r.status_code == 204 and COOKIE in r.headers["set-cookie"]
    assert db(app).execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    c.cookies.set(COOKIE, token)
    assert c.get("/api/auth/session").status_code == 401


def test_uniform_failures_and_no_secret_in_audit(app, c):
    _, pw = add_user(app, "bob", "viewer")
    uid_np = app.state.auth.store.create_user("nopw", "nopw", "viewer", None)
    disabled, dpw = add_user(app, "dis", "viewer")
    db(app).execute("UPDATE users SET disabled = 1 WHERE id = ?", (disabled,))
    for user, p in (("bob", "wrong-password-1"), ("ghost", pw), ("nopw", ""), ("dis", dpw)):
        r = login(c, user, p)
        assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials", user
    assert uid_np
    dump = "\n".join("|".join(str(v) for v in tuple(r)) for r in db(app).execute("SELECT * FROM auth_audit"))
    for secret in ("bob", "ghost", pw, "wrong-password-1", "dis"):
        assert secret not in dump.replace("disabled", "")
    assert "login" in dump and "fail" in dump


def test_session_fixation_and_tampered_cookie(app, c):
    _, pw = add_user(app, "carol", "viewer")
    c.cookies.set(COOKIE, "attacker-chosen-value", domain="testserver.local")
    assert c.get("/api/auth/session").status_code == 401
    r = login(c, "carol", pw)
    assert "attacker-chosen-value" not in r.headers["set-cookie"]
    first = c.cookies.get(COOKIE)
    assert first != "attacker-chosen-value"
    login(c, "carol", pw)
    second = c.cookies.get(COOKIE)
    assert second != first
    # the old session presented at login was dropped
    with TestClient(app, base_url=BASE) as other:
        other.cookies.set(COOKIE, first)
        assert other.get("/api/auth/session").status_code == 401
        other.cookies.set(COOKIE, second[:-2] + ("AA" if second[-2:] != "AA" else "BB"))
        assert other.get("/api/auth/session").status_code == 401
        other.cookies.set("rl_session", second)        # insecure name is ignored in secure mode
        other.cookies.delete(COOKIE)
        assert other.get("/api/auth/session").status_code == 401


def test_idle_and_absolute_expiry(app, c):
    _, pw = add_user(app, "dave", "viewer")
    authenticate(c, "dave", pw)
    conn = db(app)
    conn.execute("UPDATE sessions SET last_seen_at = last_seen_at - 121 * 60")
    assert c.get("/api/auth/session").status_code == 401
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    authenticate(c, "dave", pw)
    conn.execute("UPDATE sessions SET expires_at = created_at - 1")
    assert c.get("/api/vehicles").status_code == 401
    authenticate(c, "dave", pw)
    s = c.get("/api/auth/session").json()
    assert s["expires_at"] > s["idle_expires_at"]


def test_restart_keeps_sessions_and_store(app):
    _, pw = add_user(app, "erin", "owner")
    with TestClient(app, base_url=BASE) as c1:
        authenticate(c1, "erin", pw)
        token = c1.cookies.get(COOKIE)
    app2 = create_app(make_settings(None, auth_db_path=app.state.settings.auth_db_path))
    with TestClient(app2, base_url=BASE) as c2:
        c2.cookies.set(COOKIE, token)
        assert c2.get("/api/auth/session").status_code == 200
        assert c2.get("/api/auth/config").json()["setup_required"] is False


# --------------------------------------------------------------------------- CSRF / Origin
@pytest.mark.parametrize("headers,status,code", [
    ({"Origin": None}, 403, "csrf_rejected"),
    ({"Origin": "https://evil.example"}, 403, "csrf_rejected"),
    ({"Origin": "null"}, 403, "csrf_rejected"),
    ({"X-RomLogger-CSRF": None}, 403, "csrf_rejected"),
    ({"X-RomLogger-CSRF": "2"}, 403, "csrf_rejected"),
    ({"Content-Type": "text/plain"}, 415, "unsupported_media_type"),
    ({"Content-Type": "application/x-www-form-urlencoded"}, 415, "unsupported_media_type"),
])
def test_login_post_checks(app, c, headers, status, code):
    _, pw = add_user(app, "frank", "viewer")
    h = {"X-RomLogger-CSRF": "1", **headers}
    r = post(c, "/api/auth/login", {"username": "frank", "password": pw}, **h)
    assert r.status_code == status and r.json()["error"]["code"] == code
    assert COOKIE not in r.headers.get("set-cookie", "")


def test_session_posts_need_session_csrf_token(app, c):
    _, pw = add_user(app, "gina", "viewer")
    s = authenticate(c, "gina", pw)
    body = {"current_password": pw, "new_password": "another-long-password"}
    for bad in ("1", "", s["csrf_token"] + "x"):
        assert post(c, "/api/auth/password", body, **{"X-RomLogger-CSRF": bad}).status_code == 403
    assert post(c, "/api/auth/password", body, **{"X-RomLogger-CSRF": s["csrf_token"],
                                                  "Origin": "https://evil.example"}).status_code == 403


def test_public_origin_exact_match():
    app = create_app(make_settings(None, public_origin="https://web.example"))
    _, pw = add_user(app, "hank", "viewer")
    with TestClient(app, base_url=BASE) as c:
        assert login(c, "hank", pw).status_code == 403            # Origin == Host is not enough
        r = post(c, "/api/auth/login", {"username": "hank", "password": pw},
                 **{"X-RomLogger-CSRF": "1", "Origin": "https://web.example"})
        assert r.status_code == 200


def test_get_never_changes_state(app, c):
    _, pw = add_user(app, "ivan", "viewer")
    authenticate(c, "ivan", pw)
    assert c.get("/api/auth/logout").status_code == 405
    assert c.get("/api/auth/session").status_code == 200


# --------------------------------------------------------------------------- rate limiting
def test_lockout_per_user_persists_and_unlocks(app, c):
    _, pw = add_user(app, "judy", "viewer")
    for _ in range(5):
        assert login(c, "judy", "bad-password-xx").status_code == 401
    r = login(c, "judy", pw)
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_attempts"
    assert login(c, "JUDY ", pw).status_code == 429                 # normalised username
    # survives restart
    app2 = create_app(make_settings(None, auth_db_path=app.state.settings.auth_db_path))
    with TestClient(app2, base_url=BASE) as c2:
        assert login(c2, "judy", pw).status_code == 429
    # unknown usernames lock too (no existence oracle)
    for _ in range(5):
        login(c, "nobody", "bad-password-xx")
    assert login(c, "nobody", "bad-password-xx").status_code == 429
    # expiry ends the lock
    db(app).execute("UPDATE login_lockouts SET locked_until = 0")
    assert login(c, "judy", pw).status_code == 200


def test_lockout_per_client_shared_address_never_blocks_correct_password(app, c):
    # Without a trusted proxy header every client shares the entrance's address: the client
    # lock must not let one anonymous party lock everybody out (review P1-2).
    _, pw = add_user(app, "kim", "viewer")
    for i in range(30):
        login(c, f"spray{i}", "bad-password-xx")
    r = login(c, "nobody2", "bad-password-xx")
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_attempts"
    assert login(c, "kim", pw).status_code == 200


def test_lockout_per_real_client_behind_trusted_proxy():
    import ipaddress
    s = make_settings(None, trusted_proxies=(ipaddress.ip_network("10.0.0.0/8"),),
                      client_ip_header="x-forwarded-for")
    app = create_app(s)
    _, pw = add_user(app, "kim", "viewer")
    with TestClient(app, base_url=BASE, client=("10.1.2.3", 5000)) as c:
        spray = {"X-Forwarded-For": "198.51.100.7"}
        for i in range(30):
            post(c, "/api/auth/login", {"username": f"spray{i}", "password": "bad-password-xx"},
                 **{"X-RomLogger-CSRF": "1"}, **spray)
        r = post(c, "/api/auth/login", {"username": "kim", "password": pw}, **{"X-RomLogger-CSRF": "1"}, **spray)
        assert r.status_code == 429                        # the spraying client is locked
        r = post(c, "/api/auth/login", {"username": "kim", "password": pw}, **{"X-RomLogger-CSRF": "1"},
                 **{"X-Forwarded-For": "203.0.113.9"})
        assert r.status_code == 200                        # other clients are not
    # the header is ignored from an untrusted peer
    with TestClient(app, base_url=BASE, client=("192.0.2.1", 5000)) as c2:
        r = post(c2, "/api/auth/login", {"username": "kim", "password": pw}, **{"X-RomLogger-CSRF": "1"},
                 **{"X-Forwarded-For": "198.51.100.7"})
        assert r.status_code == 200


def test_root_path_cannot_bypass_guard():
    app = create_app(make_settings(None))
    with TestClient(app, base_url=BASE, root_path="/x") as c:
        for path in ("/x/api/status", "/x/api/vehicles", "/x/api/auth/settings", "/x/api/admin/me"):
            assert c.get(path).status_code == 401, path


def test_auth_post_without_content_length_rejected(c):
    def gen():
        yield b'{"username": "a", '
        yield b'"password": "b"}'
    r = c.post("/api/auth/login", content=gen(), headers={"Origin": BASE, "Content-Type": "application/json",
                                                          "X-RomLogger-CSRF": "1"})
    assert r.status_code == 411


def test_password_hash_parameters_bounded():
    from romlogger_web.auth import passwords
    h = passwords.hash_password("correct-horse-battery")
    assert h.startswith("$argon2id$") and "m=19456,t=2,p=1" in h
    assert passwords.HASH_CONCURRENCY <= 4


def test_sso_only_rejects_local_login(app, c):
    _, pw = add_user(app, "leo", "owner")
    db(app).execute("INSERT INTO settings(key, value) VALUES ('auth_mode', 'sso_only') "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value")
    r = login(c, "leo", pw)
    assert r.status_code == 403 and r.json()["error"]["code"] == "local_disabled"
    assert c.get("/api/auth/config").json()["local_enabled"] is False


# --------------------------------------------------------------------------- password change
def test_password_change_rotates_and_revokes(app):
    _, pw = add_user(app, "mia", "viewer")
    with TestClient(app, base_url=BASE) as a, TestClient(app, base_url=BASE) as b:
        sa = authenticate(a, "mia", pw)
        authenticate(b, "mia", pw)
        old_a = a.cookies.get(COOKIE)
        h = {"X-RomLogger-CSRF": sa["csrf_token"]}
        r = post(a, "/api/auth/password", {"current_password": pw, "new_password": "short"}, **h)
        assert r.status_code == 422 and r.json()["error"]["code"] == "weak_password"
        r = post(a, "/api/auth/password", {"current_password": "wrong-password!", "new_password": "x" * 12}, **h)
        assert r.status_code == 403
        r = post(a, "/api/auth/password", {"current_password": pw, "new_password": "new-password-123"}, **h)
        assert r.status_code == 200 and r.json()["csrf_token"] != sa["csrf_token"]
        assert a.cookies.get(COOKIE) != old_a
        assert a.get("/api/auth/session").status_code == 200
        assert b.get("/api/auth/session").status_code == 401
        assert login(b, "mia", pw).status_code == 401
        assert login(b, "mia", "new-password-123").status_code == 200


# --------------------------------------------------------------------------- roles
def test_viewer_forbidden_on_admin_and_settings(app, c):
    _, pw = add_user(app, "ned", "viewer")
    s = authenticate(c, "ned", pw)
    h = {"X-RomLogger-CSRF": s["csrf_token"]}
    for path in ("/api/admin/vehicles", "/api/auth/settings"):
        r = c.get(path)
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    for path in ("/api/admin/vehicles", "/api/auth/settings/mode", "/api/auth/settings/unlink"):
        assert post(c, path, {"mode": "local"}, **h).status_code == 403


def test_owner_settings_view_has_no_secrets(app, c):
    _, pw = add_user(app, "olga", "owner")
    s = authenticate(c, "olga", pw)
    r = c.get("/api/auth/settings")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "local" and body["oidc"]["configured"] is False
    assert body["users"][0]["username"] == "olga" and body["users"][0]["has_password"] is True
    assert "password_hash" not in r.text and "$argon2" not in r.text
    r = post(c, "/api/auth/settings/mode", {"mode": "hybrid"}, **{"X-RomLogger-CSRF": s["csrf_token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "sso_not_configured"
    r = post(c, "/api/auth/settings/mode", {"mode": "bogus"}, **{"X-RomLogger-CSRF": s["csrf_token"]})
    assert r.status_code == 422


def test_admin_forward_receives_principal(app):
    """The guard passes owner POSTs (session CSRF) to AdminClient.forward with the principal."""
    calls = []

    class FakeAdmin:
        enabled = True

        def probe(self):
            return "ok"

        def forward(self, request, path, body, principal):
            calls.append((request.method, path, body, principal))
            from fastapi.responses import JSONResponse
            return JSONResponse({"ok": True})

    app = create_app(make_settings(None), admin=FakeAdmin())
    _, pw = add_user(app, "pat", "owner")
    with TestClient(app, base_url=BASE) as c:
        s = authenticate(c, "pat", pw)
        assert c.get("/api/admin/vehicles").status_code == 200
        r = post(c, "/api/admin/vehicles", {"display_name": "x"}, **{"X-RomLogger-CSRF": "1"})
        assert r.status_code == 403
        r = post(c, "/api/admin/vehicles", {"display_name": "x"}, **{"X-RomLogger-CSRF": s["csrf_token"]})
        assert r.status_code == 200
    assert [x[0] for x in calls] == ["GET", "POST"]
    p = calls[-1][3]
    assert p.role == "owner" and p.method == "local" and p.username == "pat" and len(p.session_ref) == 16


# --------------------------------------------------------------------------- store
def test_unwritable_store_fails_clearly(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")                      # a file where a directory is needed (works as root too)
    with pytest.raises(AuthStoreError, match="WEB_AUTH_DB_PATH"):
        AuthStore(str(blocker / "auth.sqlite3"))
    with pytest.raises(AuthStoreError, match="WEB_AUTH_DB_PATH"):
        create_app(make_settings(None, auth_db_path=str(blocker / "auth.sqlite3")))


def test_store_is_not_reinitialised(app):
    uid, _ = add_user(app, "quinn", "owner")
    path = app.state.settings.auth_db_path
    create_app(make_settings(None, auth_db_path=path))
    assert AuthStore(path).user_by_id(uid)["username"] == "quinn"
    import os
    import stat
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_insecure_cookie_mode():
    app = create_app(make_settings(None, cookie_secure=False))
    _, pw = add_user(app, "rita", "viewer")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        r = c.post("/api/auth/login", json={"username": "rita", "password": pw},
                   headers={"Origin": "http://127.0.0.1", "X-RomLogger-CSRF": "1"})
        assert r.status_code == 200
        sc = r.headers["set-cookie"]
        assert sc.startswith("rl_session=") and "Secure" not in sc
        assert c.get("/api/status").json()["auth"]["insecure_cookie"] is True


def test_login_body_validation(app, c):
    r = post(c, "/api/auth/login", None, **PRE)
    assert r.status_code == 422
    r = c.post("/api/auth/login", content=b"{bad", headers={**PRE, "Content-Type": "application/json"})
    assert r.status_code == 422
    r = c.post("/api/auth/login", content=b"x" * 20000, headers={**PRE, "Content-Type": "application/json"})
    assert r.status_code == 413
