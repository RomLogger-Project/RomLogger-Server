"""Management forwarding (shared contract §4) against a local fake admin API."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from romlogger_web.app import create_app
from romlogger_web.config import Settings

TOKEN = "web_internal_token_" + "y" * 32
SEEN: list = []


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


@pytest.fixture
def client(upstream):
    SEEN.clear()
    s = Settings(database_url=None, admin_api_url=upstream, admin_internal_token=TOKEN)
    with TestClient(create_app(s), base_url="http://web.test") as c:
        yield c


def post(c, path, body=b"{}", **h):
    headers = {"Origin": "http://web.test", "Content-Type": "application/json", "X-RomLogger-CSRF": "1"}
    headers.update(h)
    headers = {k: v for k, v in headers.items() if v is not None}
    return c.post(path, content=body, headers=headers)


def test_get_forwarded_with_jwt_and_internal_token_only(client):
    r = client.get("/api/admin/vehicles?limit=5", headers={
        "Cf-Access-Jwt-Assertion": "jwt-value", "Cf-Access-Authenticated-User-Email": "a@example.invalid",
        "Cookie": "CF_Authorization=zzz"})
    assert r.status_code == 200 and r.json()["path"] == "/admin/v1/vehicles?limit=5"
    _, _, h, _ = SEEN[-1]
    assert h["x-romlogger-admin-client"] == TOKEN and h["cf-access-jwt-assertion"] == "jwt-value"
    assert "cf-access-authenticated-user-email" not in h and "cookie" not in h
    assert r.headers["cache-control"] == "no-store"


def test_upstream_error_passed_through(client):
    r = client.get("/api/admin/fail")
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"


@pytest.mark.parametrize("h,status", [
    ({"Origin": None}, 403), ({"Origin": "http://evil.test"}, 403), ({"X-RomLogger-CSRF": None}, 403),
    ({"Content-Type": "text/plain"}, 415),
])
def test_post_csrf_checks(client, h, status):
    assert post(client, "/api/admin/vehicles", **h).status_code == status
    assert not [x for x in SEEN if x[0] == "POST"]


def test_post_forwarded(client):
    r = post(client, "/api/admin/vehicles", b'{"display_name":"x"}')
    assert r.status_code == 200 and r.json() == {"posted": True}
    assert SEEN[-1][3] == b'{"display_name":"x"}'


def test_bad_json_and_paths(client):
    assert post(client, "/api/admin/vehicles", b"{bad").status_code == 422
    for p in ("/api/admin/../x", "/api/admin/Vehicles", "/api/admin/a//b", "/api/admin/a_b"):
        assert client.get(p).status_code == 404, p
    assert client.put("/api/admin/vehicles").status_code == 405


def test_probe_ok_and_unavailable(upstream):
    from romlogger_web.admin_client import AdminClient
    assert AdminClient(Settings(database_url=None, admin_api_url=upstream, admin_internal_token=TOKEN)).probe() == "ok"
    assert AdminClient(Settings(database_url=None, admin_api_url="http://127.0.0.1:1",
                                admin_internal_token=TOKEN)).probe() == "unavailable"
    assert AdminClient(Settings(database_url=None)).probe() == "disabled"


def test_disabled_and_unreachable():
    with TestClient(create_app(Settings(database_url=None))) as c:
        assert c.get("/api/admin/vehicles").status_code == 404
    s = Settings(database_url=None, admin_api_url="http://127.0.0.1:1", admin_internal_token=TOKEN)
    with TestClient(create_app(s)) as c:
        r = c.get("/api/admin/vehicles")
        assert r.status_code == 503 and r.json()["error"]["code"] == "admin_unavailable"
