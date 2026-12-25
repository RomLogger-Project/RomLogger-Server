#!/usr/bin/env python3
"""End-to-end check of compose.yaml the way a new user meets it: no .env, one port.

    docker compose -p rl-standalone-test up -d --build
    python scripts/acceptance/standalone_e2e.py --project rl-standalone-test

Uses an EMPTY installation: it creates the first owner. Never point it at a real one; the
project name must end with "-test". Needs only the Python standard library. The AI application
is emulated (registration, PKCE, consent, token); this is not a real ChatGPT or Claude.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import http.cookiejar
import json
import re
import secrets
import subprocess
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlencode, urlsplit

PASSWORD = "e2e-" + secrets.token_urlsafe(12)
APP_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
passed = 0


def ok(condition, what: str, detail="") -> None:
    global passed
    if not condition:
        raise SystemExit(f"FAIL {what} {detail}")
    passed += 1
    print("PASS", what)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Browser:
    def __init__(self, base: str):
        self.base, self.csrf = base, "1"
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect, urllib.request.HTTPCookieProcessor(self.jar))

    def send(self, method: str, url: str, data: bytes | None = None, headers=None):
        """(status, headers, body text)"""
        req = urllib.request.Request(url if "://" in url else self.base + url, data=data, method=method,
                                     headers=headers or {})
        try:
            r = self.opener.open(req, timeout=20)
        except urllib.error.HTTPError as e:
            r = e
        except OSError as e:                     # refused or reset while containers restart
            return 0, {}, str(e)
        with r:
            return r.status, r.headers, r.read().decode()

    def api(self, path: str, body=None):
        if body is None:
            status, _, text = self.send("GET", "/api/" + path)
        else:
            status, _, text = self.send("POST", "/api/" + path, json.dumps(body).encode(),
                                        {"Content-Type": "application/json", "Origin": self.base,
                                         "X-RomLogger-CSRF": self.csrf})
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, text

    def form(self, url: str, data: dict):
        return self.send("POST", url, urlencode(data).encode(),
                         {"Content-Type": "application/x-www-form-urlencoded", "Origin": self.base})


def wait(what: str, check, seconds: int = 90):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(1)
    raise SystemExit(f"FAIL timeout: {what}")


def connect_ai(user: Browser) -> tuple[dict, dict]:
    """Register an application and log in with the Web session. Returns (tokens, client)."""
    base = user.base
    status, h, _ = user.send("POST", "/mcp", b"{}", {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    ok(status == 401 and "resource_metadata" in h.get("www-authenticate", ""), "AI: login is required")
    prm = json.loads(user.send("GET", re.search(r'resource_metadata="([^"]+)"', h["www-authenticate"]).group(1))[2])
    ok(prm["resource"] == base + "/mcp", "AI: resource is on the one public URL", prm)
    meta = json.loads(user.send("GET", "/.well-known/oauth-authorization-server")[2])
    ok(all(meta[k].startswith(base) for k in ("authorization_endpoint", "token_endpoint", "registration_endpoint")),
       "AI: OAuth endpoints are on the one public URL")
    status, _, text = user.send("POST", meta["registration_endpoint"], json.dumps({
        "redirect_uris": [APP_CALLBACK], "client_name": "e2e", "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none"}).encode(), {"Content-Type": "application/json"})
    ok(status == 201, "AI: application registers itself", text[:200])
    client = json.loads(text)
    verifier = secrets.token_urlsafe(48)
    q = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": APP_CALLBACK, "state": "xyz",
         "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
         "code_challenge_method": "S256", "resource": prm["resource"], "scope": " ".join(prm["scopes_supported"])}
    url, seen = meta["authorization_endpoint"] + "?" + urlencode(q), []
    for _ in range(12):
        status, h, text = user.send("GET", url)
        if status == 200 and "txn_id" in text:
            fields = {k: html.unescape(v) for k, v in re.findall(r'name="(txn_id|csrf_token)"\s+value="([^"]+)"', text)}
            status, h, text = user.form(url, {**fields, "action": "approve"})
            seen.append("consent")
        ok(status in (302, 303, 307), "AI: login step", f"{status} {urlsplit(url).path} {text[:200]}")
        url = h["location"]
        if url.startswith("/"):
            url = base + url
        seen.append(urlsplit(url).path)
        if url.startswith(APP_CALLBACK):
            break
    ok("consent" in seen and "/oauth/authorize" in seen and url.startswith(APP_CALLBACK), "AI: consent and login with the Web account", seen)
    got = parse_qs(urlsplit(url).query)
    status, _, text = user.form(meta["token_endpoint"], {
        "grant_type": "authorization_code", "code": got["code"][0], "redirect_uri": APP_CALLBACK,
        "code_verifier": verifier, "client_id": client["client_id"], "resource": prm["resource"]})
    ok(status == 200, "AI: token issued", text[:200])
    return json.loads(text), client


def tool(b: Browser, token: str, name: str):
    status, _, text = b.send("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": name, "arguments": {}}}).encode(),
                             {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                              "Authorization": "Bearer " + token})
    if status != 200:
        return status, None
    if text.startswith("event:") or "\ndata:" in text:
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
    return status, json.loads(text)["result"]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--project", required=True)
    p.add_argument("--base", default="http://localhost:8080")
    a = p.parse_args()
    if not a.project.endswith("-test"):
        raise SystemExit("the project name must end with -test")
    compose = ["docker", "compose", "-p", a.project]
    anon, owner = Browser(a.base), Browser(a.base)

    # first start
    cfg = wait("web answers", lambda: (lambda r: r[1] if r[0] == 200 else None)(anon.api("auth/config")))
    ok(cfg["setup_required"] and cfg["browser_setup"], "first start asks for the setup in the browser")
    logs = subprocess.run([*compose, "logs", "--no-log-prefix", "web"], capture_output=True, text=True, check=True).stdout
    code = re.search(r"^\s+([A-Z0-9]{5}-[A-Z0-9]{5})\s*$", logs, re.M).group(1)
    ok(owner.api("auth/setup", {"code": "AAAAA-AAAAA", "username": "owner", "password": PASSWORD})[0] == 403, "wrong setup code is refused")
    status, sess = owner.api("auth/setup", {"code": code, "username": "owner", "password": PASSWORD})
    ok(status == 200 and sess["user"]["role"] == "owner", "first owner created with the code from the log", sess)
    owner.csrf, uid = sess["csrf_token"], sess["user"]["id"]
    ok(anon.api("auth/setup", {"code": code, "username": "second", "password": PASSWORD})[0] == 401, "setup is closed afterwards")
    status, st = owner.api("status")
    ok(status == 200 and st["contract"]["ok"] and st["admin"] == "ok", "database and management are ready", st)

    # routing on one port
    for path, want in (("/health", 200), ("/healthz", 200), ("/oauth/token", 404), ("/oauth/introspect", 404),
                       ("/.well-known/openid-configuration", 404), ("/api/agent/v1/none", 404), ("/settings/access", 200)):
        ok(anon.send("GET", path)[0] == want, f"route {path} -> {want}")
    ok(anon.api("vehicles")[0] == 401, "data needs a login")
    ok(anon.send("POST", "/mcp", b"{}", {"Content-Type": "application/json"})[0] == 503, "AI access is off until the public URL is set")

    # settings
    status, r = owner.api("admin/settings", {"public_url": a.base, "plan_delivery": True})
    ok(status == 200 and r["values"]["public_url"] == a.base and r["locked"] == [], "public URL and delivery saved in the browser", r)
    ok(owner.api("admin/settings", {"public_url": "http://example.com"})[0] == 422, "a public URL without https is refused")
    status, r = owner.api("auth/settings/display-tz", {"display_tz": "Europe/London"})
    ok(status == 200 and owner.api("status")[1]["display_tz"] == "Europe/London", "display time zone saved")

    # vehicle and device
    status, vehicle = owner.api("admin/vehicles", {"display_name": "E2E"})
    ok(status == 201, "vehicle created", vehicle)
    vid = vehicle["vehicle_id"]
    status, issued = owner.api("admin/enrollment-codes", {"vehicle_id": vid})
    ok(status == 201, "pairing code issued", issued)
    body = json.dumps({"code": issued["pairing_code"]}).encode()
    js = {"Content-Type": "application/json"}
    ok(anon.send("POST", "/api/agent/v1/enrollment/exchange", body, js)[0] == 403, "pairing over plain http is refused")
    status, _, text = anon.send("POST", "/api/agent/v1/enrollment/exchange", body, {**js, "X-Forwarded-Proto": "https"})
    ok(status in (200, 201), "device pairs through an https entrance", text)

    # AI
    wait("MCP restarts with the new settings", lambda: anon.send("POST", "/mcp", b"{}", js)[0] == 401, 30)
    tokens, client = connect_ai(owner)
    status, r = tool(owner, tokens["access_token"], "list_vehicles")
    ok(status == 200 and "E2E" not in json.dumps(r), "AI: no vehicle is visible without permission", r)
    status, r = owner.api("admin/ai-access", {"subject": "romlogger|" + uid, "label": "owner", "roles": ["reader"], "vehicle_ids": [vid]})
    ok(status == 200, "AI access granted in the browser", r)
    status, r = tool(owner, tokens["access_token"], "list_vehicles")
    ok(status == 200 and not r.get("isError") and "E2E" in json.dumps(r), "AI: the permitted vehicle is visible", r)

    # restart keeps everything
    subprocess.run([*compose, "up", "-d", "--no-build", "--force-recreate"], check=True, capture_output=True)
    wait("web answers again", lambda: anon.api("auth/config")[0] == 200)
    ok(owner.api("auth/session")[0] == 200, "recreated containers keep the login")
    wait("MCP answers again", lambda: anon.send("POST", "/mcp", b"{}", js)[0] == 401, 60)
    status, _, text = owner.form("/token", {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                            "client_id": client["client_id"], "resource": a.base + "/mcp"})
    ok(status == 200, "AI: connection survives the restart", text[:200])
    tokens = json.loads(text)
    ok("E2E" in json.dumps(tool(owner, tokens["access_token"], "list_vehicles")[1]), "AI: works after the restart")

    # turning it off
    ok(owner.api("admin/settings", {"ai_enabled": False})[0] == 200, "AI access turned off")
    wait("MCP stops", lambda: tool(owner, tokens["access_token"], "list_vehicles")[0] == 503, 30)
    ok(True, "AI: refused while turned off")

    logs = subprocess.run([*compose, "logs", "--no-log-prefix"], capture_output=True, text=True, check=True).stdout
    leaked = [s for s in (PASSWORD, tokens["access_token"], tokens["refresh_token"], "code_challenge=", "code=") if s in logs]
    ok(not leaked, "logs contain no password, token or OAuth query", [x[:16] for x in leaked])
    print(f"{passed} checks PASS")


if __name__ == "__main__":
    main()
