"""Management forwarding (shared contract §4, W6-C web_auth_v1 §6) against a local fake admin API.

The forwarding route is wired here the way app.py wires it after W6 integration:
``admin.forward(request, path, body, request.state.principal)``; the test app sets the
principal from a test-only header (the real guard sets it from the session).
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from romlogger_web.admin_client import AdminClient
from romlogger_web.auth.principal import WebPrincipal
from romlogger_web.config import Settings

TOKEN = "web_internal_token_" + "y" * 32
KEY = "web_assertion_key_for_tests_" + "k" * 32
SEEN: list = []
OWNER = WebPrincipal(user_id="11111111-2222-4333-8444-555555555555", username="owner1", role="owner",
                     method="local", session_ref="0123456789abcdef")
PRINCIPALS = {"owner": OWNER,
              "owner-oidc": WebPrincipal(OWNER.user_id, "owner1", "owner", "oidc", "0123456789abcdef"),
              "viewer": WebPrincipal("99999999-2222-4333-8444-555555555555", "view1", "viewer", "local",
                                     "fedcba9876543210")}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silence
        pass

    def _reply(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        SEEN.append(("GET", self.path, {k.lower(): v for k, v in self.headers.items()}, b""))
        if self.path == "/healthz":
            return self._reply(200 if self.headers.get("X-RomLogger-Admin-Client") == TOKEN else 401, {})
        if self.path.startswith("/admin/v1/fail"):
            return self._reply(403, {"error": {"code": "forbidden", "message": "x"}})
        self._reply(200, {"ok": True, "path": self.path})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        SEEN.append(("POST", self.path, {k.lower(): v for k, v in self.headers.items()}, self.rfile.read(n)))
        self._reply(200, {"posted": True})


@pytest.fixture(scope="module")
def upstream():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def settings(url, **kw):
    return Settings(database_url=None, admin_api_url=url, admin_internal_token=TOKEN,
                    admin_assertion_key=KEY, **kw)


def forward_app(admin: AdminClient) -> FastAPI:
    app = FastAPI()

    @app.api_route("/api/admin/{path:path}", methods=["GET", "POST", "PUT"])
    async def fwd(path: str, request: Request):
        request.state.principal = PRINCIPALS.get(request.headers.get("x-test-principal", "owner"))
        body = await request.body()
        resp = admin.forward(request, path, body, getattr(request.state, "principal", None))
        resp.headers["Cache-Control"] = "no-store"
        return resp
    return app


@pytest.fixture
def client(upstream):
    SEEN.clear()
    with TestClient(forward_app(AdminClient(settings(upstream))), base_url="http://web.test") as c:
        yield c


def post(c, path, body=b"{}", **h):
    headers = {"Content-Type": "application/json"}
    headers.update(h)
    headers = {k: v for k, v in headers.items() if v is not None}
    return c.post(path, content=body, headers=headers)


def verify(token, method, htu):
    c = jwt.decode(token, KEY, algorithms=["HS256"], audience="romlogger-admin-api", issuer="romlogger-web",
                   options={"require": ["iss", "aud", "sub", "role", "amr", "iat", "exp", "jti", "htm", "htu"]})
    assert c["htm"] == method and c["htu"] == htu
    return c


def test_get_forwarded_with_assertion_and_internal_token_only(client):
    r = client.get("/api/admin/vehicles?limit=5", headers={
        "Cf-Access-Jwt-Assertion": "jwt-value", "Cf-Access-Authenticated-User-Email": "a@example.invalid",
        "Cookie": "CF_Authorization=zzz; __Host-rl_session=s", "X-RomLogger-CSRF": "tok",
        "Authorization": "Bearer x", "X-Forwarded-User": "owner@example.invalid"})
    assert r.status_code == 200 and r.json()["path"] == "/admin/v1/vehicles?limit=5"
    _, _, h, _ = SEEN[-1]
    assert h["x-romlogger-admin-client"] == TOKEN
    c = verify(h["x-romlogger-admin-assertion"], "GET", "/admin/v1/vehicles")
    assert c["sub"] == "web:" + OWNER.user_id and c["role"] == "owner" and c["amr"] == ["pwd"]
    assert c["exp"] - c["iat"] == 60 and abs(c["iat"] - time.time()) < 5 and len(c["jti"]) >= 16
    assert jwt.get_unverified_header(h["x-romlogger-admin-assertion"])["alg"] == "HS256"
    for leaked in ("cf-access-jwt-assertion", "cf-access-authenticated-user-email", "cookie",
                   "x-romlogger-csrf", "authorization", "x-forwarded-user", "x-test-principal"):
        assert leaked not in h, leaked
    assert "owner1" not in json.dumps(c)                       # no username in the assertion
    assert r.headers["cache-control"] == "no-store"


def test_fresh_assertion_per_request_and_oidc_amr(client):
    client.get("/api/admin/vehicles")
    client.get("/api/admin/vehicles", headers={"X-Test-Principal": "owner-oidc"})
    a, b = (verify(x[2]["x-romlogger-admin-assertion"], "GET", "/admin/v1/vehicles") for x in SEEN[-2:])
    assert a["jti"] != b["jti"] and a["amr"] == ["pwd"] and b["amr"] == ["oidc"]


def test_client_supplied_admin_headers_dropped(client):
    r = client.get("/api/admin/vehicles", headers={"X-RomLogger-Admin-Client": "attacker-token",
                                                   "X-RomLogger-Admin-Assertion": "attacker.jwt.value",
                                                   "X-RomLogger-Admin-Role": "owner"})
    assert r.status_code == 200
    _, _, h, _ = SEEN[-1]
    assert h["x-romlogger-admin-client"] == TOKEN
    assert h["x-romlogger-admin-assertion"] != "attacker.jwt.value"
    verify(h["x-romlogger-admin-assertion"], "GET", "/admin/v1/vehicles")
    assert "x-romlogger-admin-role" not in h


def test_other_users_are_forwarded_with_their_own_role(client):
    """The management API decides which vehicles they manage; the role cannot be raised."""
    r = client.get("/api/admin/vehicles", headers={"X-Test-Principal": "viewer", "X-RomLogger-Admin-Role": "owner"})
    assert r.status_code == 200
    c = verify(SEEN[-1][2]["x-romlogger-admin-assertion"], "GET", "/admin/v1/vehicles")
    assert c["role"] == "viewer" and c["sub"] == "web:" + PRINCIPALS["viewer"].user_id


def test_no_principal_refused_without_forwarding(client):
    for r in (client.get("/api/admin/vehicles", headers={"X-Test-Principal": "none"}),
              post(client, "/api/admin/vehicles", **{"X-Test-Principal": "none"})):
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    assert SEEN == []


def test_misconfigured_key_fails_closed(upstream):
    for key in ("", "short", TOKEN):
        admin = AdminClient(Settings(database_url=None, admin_api_url=upstream, admin_internal_token=TOKEN,
                                     admin_assertion_key=key))
        with TestClient(forward_app(admin)) as c:
            assert c.get("/api/admin/vehicles").status_code == 503
    assert not [x for x in SEEN if x[1].startswith("/admin/v1/")]


def test_upstream_error_passed_through(client):
    r = client.get("/api/admin/fail")
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"


def test_post_requires_json_content_type(client):
    assert post(client, "/api/admin/vehicles", **{"Content-Type": "text/plain"}).status_code == 415
    assert post(client, "/api/admin/vehicles", b"x" * (64 * 1024 + 1)).status_code == 413
    assert not [x for x in SEEN if x[0] == "POST"]


def test_post_forwarded_without_csrf_or_origin_headers(client):
    # CSRF is enforced by the auth guard before forward(); the client no longer checks it
    # and never forwards it.
    r = post(client, "/api/admin/vehicles", b'{"display_name":"x"}',
             **{"Origin": "http://web.test", "X-RomLogger-CSRF": "session-token"})
    assert r.status_code == 200 and r.json() == {"posted": True}
    _, path, h, body = SEEN[-1]
    assert body == b'{"display_name":"x"}' and path == "/admin/v1/vehicles"
    verify(h["x-romlogger-admin-assertion"], "POST", "/admin/v1/vehicles")
    assert h["content-type"] == "application/json"
    assert "x-romlogger-csrf" not in h and "origin" not in h


def test_bad_json_and_paths(client):
    assert post(client, "/api/admin/vehicles", b"{bad").status_code == 422
    for p in ("/api/admin/../x", "/api/admin/Vehicles", "/api/admin/a//b", "/api/admin/a_b"):
        assert client.get(p).status_code == 404, p
    assert client.put("/api/admin/vehicles").status_code == 405
    assert not [x for x in SEEN if x[1].startswith("/admin/v1/")]


def test_probe_ok_and_unavailable(upstream):
    assert AdminClient(settings(upstream)).probe() == "ok"
    assert AdminClient(settings("http://127.0.0.1:1")).probe() == "unavailable"
    assert AdminClient(Settings(database_url=None)).probe() == "disabled"
    _, _, h, _ = [x for x in SEEN if x[1] == "/healthz"][-1]
    assert "x-romlogger-admin-assertion" not in h            # liveness carries no user assertion


def test_disabled_and_unreachable():
    with TestClient(forward_app(AdminClient(Settings(database_url=None)))) as c:
        assert c.get("/api/admin/vehicles").status_code == 404
    with TestClient(forward_app(AdminClient(settings("http://127.0.0.1:1")))) as c:
        r = c.get("/api/admin/vehicles")
        assert r.status_code == 503 and r.json()["error"]["code"] == "admin_unavailable"


def test_admin_env_requires_distinct_assertion_key(monkeypatch):
    from romlogger_web.config import _admin_env
    monkeypatch.setenv("WEB_ADMIN_API_URL", "http://admin-api:8090")
    monkeypatch.setenv("WEB_ADMIN_INTERNAL_TOKEN", TOKEN)
    for bad in ("", "short", TOKEN):
        monkeypatch.setenv("WEB_ADMIN_ASSERTION_KEY", bad)
        with pytest.raises(ValueError):
            _admin_env()
    monkeypatch.setenv("WEB_ADMIN_ASSERTION_KEY", KEY)
    assert _admin_env()["admin_assertion_key"] == KEY
    monkeypatch.delenv("WEB_ADMIN_API_URL")
    assert _admin_env() == {}


def test_only_the_definition_upload_may_be_large(client):
    vid = "00000000-0000-4000-8000-000000000001"
    large = json.dumps({"content_base64": "A" * (64 * 1024)}).encode()

    def status(path, body=large):
        return client.post(path, content=body, headers={"Content-Type": "application/json"}).status_code

    assert status(f"/api/admin/vehicles/{vid}/logger-definition") == 200
    assert len(SEEN[-1][3]) == len(large)
    assert status(f"/api/admin/vehicles/{vid}/logger-definition/remove") == 413
    assert status(f"/api/admin/vehicles/{vid}/display-name") == 413
    over = json.dumps({"content_base64": "A" * (12 * 1024 * 1024)}).encode()
    assert status(f"/api/admin/vehicles/{vid}/logger-definition", over) == 413
