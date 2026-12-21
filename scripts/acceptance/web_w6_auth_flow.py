"""W6 Lab acceptance: Web Console login (local / hybrid / sso_only) against a mock IdP.

Runs inside the web image (``authflow`` service of compose.webconsole.lab.yaml) in the web
container's network namespace: Web at --web-url, mock OpenID Provider at 127.0.0.1:29400,
and the auth volume mounted so the server-side recovery CLI can be exercised.

  --phase main      A1 local lifecycle, A2 abuse cases + internal assertion forgery,
                    B1 hybrid/link/SSO/sso_only/unregistered, B2 owner/CSRF checks,
                    C1 owner management through an SSO session. Ends in sso_only.
  --phase idp-down  (run after the IdP container is stopped) B2 fail closed: SSO start
                    503, local still refused, then CLI ``set-mode local`` recovery.
  --phase persist   (after a web restart) E1: earlier session still valid, CLI backup.

Users (created beforehand by the Lab script with the CLI): LAB_OWNER_USER / LAB_VIEWER_USER
with passwords from the environment. Output is JSON with PASS/FAIL per check; passwords,
cookies, CSRF tokens, codes and assertions are never printed. Synthetic only.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt

RESULTS: list[dict] = []
IDP_SUB_OWNER = "lab-owner-sub"
IDP_SUB_VIEWER = "lab-viewer-sub"
STATE_FILE = "/tmp/w6flow.json"   # tmpfs; only meaningful within one container run


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"check": name, "result": "PASS" if ok else "FAIL", **({"detail": detail} if detail else {})})
    return bool(ok)


def cli(*args: str, password: str | None = None) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "romlogger_web.auth.cli", *args]
    pwfile = None
    if password is not None:
        fd, pwfile = os.open("/tmp/w6pw", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "/tmp/w6pw"
        os.write(fd, password.encode()); os.close(fd)
        cmd += ["--password-file", pwfile]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=os.environ.get("FLOW_APP_DIR", "/app"))
    finally:
        if pwfile:
            os.unlink(pwfile)


class Browser:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.c = httpx.Client(base_url=self.base, follow_redirects=False, timeout=30, trust_env=False)
        self.csrf: str | None = None

    def post(self, path: str, body=None, csrf: str | None = "auto", origin: str | None = "same"):
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        tok = (self.csrf or "1") if csrf == "auto" else csrf
        if tok:
            h["X-RomLogger-CSRF"] = tok
        if origin:
            h["Origin"] = self.base if origin == "same" else origin
        return self.c.post(path, content=json.dumps(body or {}), headers=h)

    def get(self, path: str):
        return self.c.get(path, headers={"Accept": "application/json"})

    def login(self, user: str, pw: str) -> httpx.Response:
        r = self.post("/api/auth/login", {"username": user, "password": pw}, csrf="1")
        if r.status_code == 200:
            self.csrf = r.json()["csrf_token"]
        return r

    def cookie(self) -> str | None:
        for c in self.c.cookies.jar:
            if c.name in ("rl_session", "__Host-rl_session"):
                return c.value
        return None

    def sso(self, sub: str, purpose: str = "login", tamper: dict | None = None) -> httpx.Response:
        csrf = self.csrf if purpose == "link" else "1"
        r = self.post("/api/auth/oidc/start", {"purpose": purpose}, csrf=csrf)
        if r.status_code != 200:
            return r
        url = r.json()["authorization_url"]
        if tamper:
            from urllib.parse import urlencode, urlunsplit
            u = urlsplit(url)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            q.update(tamper)
            url = urlunsplit(u._replace(query=urlencode(q)))
        idp = httpx.post(url, data={"sub": sub}, follow_redirects=False, timeout=15, trust_env=False)
        if idp.status_code != 302:
            return idp
        loc = urlsplit(idp.headers["location"])
        self.last_callback = f"{loc.path}?{loc.query}"
        return self.c.get(self.last_callback)


def err(r: httpx.Response) -> str:
    try:
        return r.json()["error"]["code"]
    except Exception:  # noqa: BLE001
        return ""


def location_error(r: httpx.Response) -> str:
    loc = r.headers.get("location", "")
    return parse_qs(urlsplit(loc).query).get("error", [""])[0] if loc else ""


def assertion(key: str, path: str, method: str = "GET", **over) -> str:
    now = int(time.time())
    claims = {"iss": "romlogger-web", "aud": "romlogger-admin-api", "sub": "web:" + str(uuid.uuid4()),
              "role": "owner", "amr": ["pwd"], "iat": now, "exp": now + 60, "jti": secrets.token_urlsafe(16),
              "htm": method, "htu": path}
    claims.update(over)
    return jwt.encode(claims, key, algorithm="HS256")


# --------------------------------------------------------------------------- phases
def phase_main(a) -> None:
    owner_u, owner_pw = os.environ["LAB_OWNER_USER"], os.environ["LAB_WEB_OWNER_PASSWORD"]
    viewer_u, viewer_pw = os.environ["LAB_VIEWER_USER"], os.environ["LAB_WEB_VIEWER_PASSWORD"]
    W = a.web_url

    # ---- A1: unauthenticated refusal, local lifecycle ---------------------------------
    anon = Browser(W)
    cfg = anon.get("/api/auth/config").json()
    check("A1 config: local mode, no secrets", cfg.get("mode") == "local" and cfg.get("setup_required") is False
          and "issuer" not in json.dumps(cfg) and "client" not in json.dumps(cfg), json.dumps(cfg))
    vehicles_probe = None
    for path in ("/api/status", "/api/vehicles", "/api/admin/me", "/api/auth/settings", "/api/auth/session"):
        r = anon.get(path)
        check(f"A1 unauthenticated {path} -> 401", r.status_code == 401, f"http={r.status_code}")
    check("A1 health is public liveness", anon.get("/api/health").status_code == 200)

    owner = Browser(W)
    owner.c.cookies.set("rl_session", "attacker-chosen-session-id")
    r = owner.login(owner_u, owner_pw)
    check("A1 owner local login", r.status_code == 200 and r.json()["user"]["role"] == "owner", f"http={r.status_code}")
    issued = r.cookies.get("rl_session") or r.cookies.get("__Host-rl_session")
    check("A2 session fixation: login issues a fresh id", issued not in (None, "attacker-chosen-session-id"))
    owner.c.cookies.clear()
    owner.c.cookies.set("rl_session", issued or "")
    fixed = Browser(W)
    fixed.c.cookies.set("rl_session", "attacker-chosen-session-id")
    check("A2 session fixation: the pre-set id is not a session", fixed.get("/api/vehicles").status_code == 401)
    st = owner.get("/api/status")
    check("A1 status as owner: contract ok, auth.mode local", st.status_code == 200 and st.json()["contract"]["ok"]
          and st.json()["auth"]["mode"] == "local", f"http={st.status_code}")
    vs = owner.get("/api/vehicles")
    items = vs.json().get("items", []) if vs.status_code == 200 else []
    check("A1 viewer data readable after login", vs.status_code == 200 and len(items) >= 1, f"http={vs.status_code}")
    if items:
        vid = items[0]["vehicle_id"]
        vehicles_probe = vid
        r = anon.get(f"/api/vehicles/{vid}/export.csv?data=synthetic")
        check("A1 CSV export without session -> 401", r.status_code == 401, f"http={r.status_code}")
        r = owner.get(f"/api/vehicles/{vid}/overview")
        check("A1 vehicle overview with session", r.status_code == 200, f"http={r.status_code}")

    t = Browser(W)
    t.login(owner_u, owner_pw)
    stolen = t.cookie()
    r = t.post("/api/auth/logout")
    check("A1 logout 204", r.status_code == 204, f"http={r.status_code}")
    replay = Browser(W)
    replay.c.cookies.set("rl_session", stolen or "x")
    check("A1 logged-out session id is dead", replay.get("/api/vehicles").status_code == 401)
    tam = Browser(W)
    tam.c.cookies.set("rl_session", (owner.cookie() or "x")[:-2] + "AA")
    check("A2 tampered session cookie -> 401", tam.get("/api/vehicles").status_code == 401)

    # ---- A2: wrong password, lockout, CSRF/Origin, roles --------------------------------
    bad = Browser(W)
    r1 = bad.login(owner_u, "wrong-password-123")
    r2 = bad.login("no-such-user", "wrong-password-123")
    check("A2 wrong password and unknown user give the same 401", r1.status_code == r2.status_code == 401
          and err(r1) == err(r2) == "invalid_credentials" and r1.json() == r2.json())
    lock_u = "lab-lock-" + secrets.token_hex(3)
    lock_pw = secrets.token_urlsafe(18)
    check("A2 CLI add-user (viewer)", cli("add-user", "--username", lock_u, "--role", "viewer",
                                          password=lock_pw).returncode == 0)
    for _ in range(5):
        bad.login(lock_u, "wrong-password-123")
    r = bad.login(lock_u, lock_pw)
    check("A2 lockout after 5 failures (even the right password) -> 429", r.status_code == 429
          and err(r) == "too_many_attempts", f"http={r.status_code}")
    check("A2 CLI unlock", cli("unlock", "--username", lock_u).returncode == 0)
    check("A2 login works after unlock", Browser(W).login(lock_u, lock_pw).status_code == 200)

    r = owner.post("/api/auth/logout", csrf=None)
    check("A2 POST without CSRF header -> 403", r.status_code == 403 and err(r) == "csrf_rejected")
    r = owner.post("/api/auth/logout", csrf="1")
    check("A2 POST with the pre-login value '1' while logged in -> 403", r.status_code == 403)
    r = owner.post("/api/auth/logout", csrf=secrets.token_urlsafe(24))
    check("A2 POST with a wrong CSRF token -> 403", r.status_code == 403)
    r = owner.post("/api/auth/logout", origin="http://evil.invalid")
    check("A2 POST from another Origin -> 403", r.status_code == 403)
    r = owner.post("/api/auth/logout", origin=None)
    check("A2 POST without Origin -> 403", r.status_code == 403)
    r = owner.c.get("/api/auth/logout")
    check("A2 GET does not log out", r.status_code in (404, 405) and owner.get("/api/auth/session").status_code == 200,
          f"http={r.status_code}")

    viewer = Browser(W)
    check("A1 viewer local login", viewer.login(viewer_u, viewer_pw).status_code == 200)
    for path in ("/api/admin/me", "/api/auth/settings"):
        r = viewer.get(path)
        check(f"A2 viewer {path} -> 403", r.status_code == 403, f"http={r.status_code}")
    r = viewer.post("/api/auth/settings/mode", {"mode": "hybrid"})
    check("B2 viewer cannot change the mode -> 403", r.status_code == 403)
    r = viewer.post("/api/admin/vehicles", {"display_name": "x"})
    check("A2 viewer admin POST -> 403", r.status_code == 403)

    # Internal assertion: admin-api reached directly from inside the project network.
    adm = httpx.Client(base_url=a.admin_url, timeout=15, trust_env=False)
    tok, key = os.environ["LAB_INTERNAL_TOKEN"], os.environ["LAB_ASSERTION_KEY"]
    me = "/admin/v1/me"
    cases = [
        ("no internal token, no assertion", {}, 401),
        ("internal token only", {"X-RomLogger-Admin-Client": tok}, 401),
        ("forged assertion (other key)", {"X-RomLogger-Admin-Client": tok,
                                          "X-RomLogger-Admin-Assertion": assertion(secrets.token_urlsafe(40), me)}, 401),
        ("expired assertion", {"X-RomLogger-Admin-Client": tok, "X-RomLogger-Admin-Assertion":
                               assertion(key, me, iat=int(time.time()) - 400, exp=int(time.time()) - 340)}, 401),
        ("assertion for another path", {"X-RomLogger-Admin-Client": tok,
                                        "X-RomLogger-Admin-Assertion": assertion(key, "/admin/v1/vehicles")}, 401),
        ("assertion without internal token", {"X-RomLogger-Admin-Assertion": assertion(key, me)}, 401),
        ("viewer role assertion", {"X-RomLogger-Admin-Client": tok,
                                   "X-RomLogger-Admin-Assertion": assertion(key, me, role="viewer")}, 403),
        ("owner/email headers only", {"X-RomLogger-Admin-Client": tok, "X-RomLogger-Owner": "1",
                                      "Cf-Access-Authenticated-User-Email": "owner@example.invalid"}, 401),
    ]
    for name, headers, want in cases:
        r = adm.get(me, headers=headers)
        check(f"A2 admin-api direct: {name} -> {want}", r.status_code == want, f"http={r.status_code}")
    good = assertion(key, me)
    r1 = adm.get(me, headers={"X-RomLogger-Admin-Client": tok, "X-RomLogger-Admin-Assertion": good})
    r2 = adm.get(me, headers={"X-RomLogger-Admin-Client": tok, "X-RomLogger-Admin-Assertion": good})
    check("A2 admin-api: valid assertion accepted once, replay refused", r1.status_code == 200 and r2.status_code == 401,
          f"http={r1.status_code},{r2.status_code}")
    r = owner.c.get("/api/admin/me", headers={"X-RomLogger-Admin-Assertion": assertion(key, me, role="owner"),
                                              "X-RomLogger-Admin-Client": tok})
    check("A2 client-supplied admin headers are not trusted (viewer stays 403)",
          viewer.c.get("/api/admin/me", headers={"X-RomLogger-Admin-Assertion": good}).status_code == 403
          and r.status_code == 200)

    # Password change revokes the user's other sessions.
    pw_u, pw1, pw2 = "lab-pw-" + secrets.token_hex(3), secrets.token_urlsafe(18), secrets.token_urlsafe(18)
    cli("add-user", "--username", pw_u, "--role", "viewer", password=pw1)
    s1, s2 = Browser(W), Browser(W)
    s1.login(pw_u, pw1); s2.login(pw_u, pw1)
    r = s1.post("/api/auth/password", {"current_password": pw1, "new_password": pw2})
    if r.status_code == 200:
        s1.csrf = r.json()["csrf_token"]
    check("A1 password change", r.status_code == 200, f"http={r.status_code}")
    check("A1 password change: other session revoked, own new session valid",
          s2.get("/api/vehicles").status_code == 401 and s1.get("/api/vehicles").status_code == 200)
    check("A1 old password refused, new accepted", Browser(W).login(pw_u, pw1).status_code == 401
          and Browser(W).login(pw_u, pw2).status_code == 200)

    # ---- B1: hybrid, link, SSO login, unregistered, sso_only ----------------------------
    r = owner.post("/api/auth/settings/mode", {"mode": "sso_only"})
    check("B1 sso_only refused before SSO is verified -> 409", r.status_code == 409 and err(r) == "sso_not_verified",
          f"http={r.status_code} {err(r)}")
    r = owner.post("/api/auth/settings/mode", {"mode": "hybrid"}, csrf=None)
    check("B2 mode change without CSRF -> 403", r.status_code == 403)
    r = owner.post("/api/auth/settings/mode", {"mode": "hybrid"})
    check("B1 owner switches to hybrid", r.status_code == 200 and r.json()["mode"] == "hybrid", f"http={r.status_code}")
    cfg = anon.get("/api/auth/config").json()
    check("B1 hybrid config offers local and SSO", cfg["mode"] == "hybrid" and cfg["local_enabled"]
          and cfg["sso"]["available"], json.dumps(cfg))
    check("B1 hybrid: local login still works", Browser(W).login(viewer_u, viewer_pw).status_code == 200)

    r = Browser(W).sso(IDP_SUB_OWNER)
    check("B1 unregistered SSO identity refused", r.status_code == 302 and location_error(r) == "sso_not_registered",
          f"http={r.status_code} err={location_error(r)}")
    r = owner.sso(IDP_SUB_OWNER, purpose="link")
    check("B1 owner links own SSO identity (explicit, while logged in)",
          r.status_code == 302 and "linked=1" in r.headers.get("location", ""), f"http={r.status_code}")
    sset = owner.get("/api/auth/settings").json()
    check("B1 settings: owner SSO linked and verified, secret not shown",
          sset["me"]["sso_linked"] and sset["me"]["sso_verified"] and sset["oidc"]["client_secret_set"]
          and os.environ.get("WEB_OIDC_CLIENT_SECRET", "§") not in json.dumps(sset))

    sso_owner = Browser(W)
    r = sso_owner.sso(IDP_SUB_OWNER)
    check("B1 SSO login (registered identity)", r.status_code == 302 and r.headers.get("location") == "/",
          f"http={r.status_code} loc={r.headers.get('location')}")
    sess = sso_owner.get("/api/auth/session").json()
    sso_owner.csrf = sess.get("csrf_token")
    check("B1 SSO session: method oidc, role owner (from the linked user, not the IdP)",
          sess.get("method") == "oidc" and sess["user"]["role"] == "owner")
    replay_cb = Browser(W)
    r = replay_cb.c.get(sso_owner.last_callback)
    check("B1 replayed callback refused", r.status_code == 302 and location_error(r) in ("sso_failed", "sso_expired"),
          f"err={location_error(r)}")
    r = Browser(W).sso(IDP_SUB_OWNER, tamper={"state": secrets.token_urlsafe(24)})
    check("B1 tampered state refused", r.status_code == 302 and location_error(r) in ("sso_failed", "sso_expired"),
          f"http={r.status_code} err={location_error(r)}")
    nobind = Browser(W)
    st0 = nobind.post("/api/auth/oidc/start", {"purpose": "login"}, csrf="1")
    nobind.c.cookies.clear()
    idp = httpx.post(st0.json()["authorization_url"], data={"sub": IDP_SUB_OWNER}, follow_redirects=False,
                     timeout=15, trust_env=False)
    loc = urlsplit(idp.headers.get("location", ""))
    r = nobind.c.get(f"{loc.path}?{loc.query}")
    check("B1 callback without the browser-binding cookie refused", r.status_code == 302
          and location_error(r) in ("sso_failed", "sso_expired"), f"err={location_error(r)}")

    # ---- C1: management through an SSO owner session ------------------------------------
    r = sso_owner.get("/api/admin/me")
    check("C1 SSO owner: admin /me", r.status_code == 200, f"http={r.status_code}")
    r = sso_owner.post("/api/admin/vehicles", {"display_name": "W6合成車両 " + uuid.uuid4().hex[:6]})
    check("C1 SSO owner creates a vehicle through admin-api", r.status_code == 201, f"http={r.status_code}")

    # Viewer via SSO (linked by the server CLI = explicit admin approval).
    check("B1 CLI link-oidc for the viewer", cli("link-oidc", "--username", viewer_u,
                                                 "--subject", IDP_SUB_VIEWER).returncode == 0)
    sso_viewer = Browser(W)
    sso_viewer.sso(IDP_SUB_VIEWER)
    s = sso_viewer.get("/api/auth/session")
    check("B1 SSO viewer stays viewer (no promotion)", s.status_code == 200 and s.json()["user"]["role"] == "viewer"
          and sso_viewer.get("/api/admin/me").status_code == 403)

    # sso_only: local refused, existing local sessions revoked, SSO sessions kept.
    local_viewer = Browser(W)
    local_viewer.login(viewer_u, viewer_pw)
    r = sso_owner.post("/api/auth/settings/mode", {"mode": "sso_only"})
    check("B1 owner (SSO session) switches to sso_only", r.status_code == 200 and r.json()["mode"] == "sso_only",
          f"http={r.status_code} {err(r)}")
    cfg = anon.get("/api/auth/config").json()
    check("B1 sso_only config: local disabled", cfg["mode"] == "sso_only" and not cfg["local_enabled"])
    r = Browser(W).login(owner_u, owner_pw)
    check("B1 sso_only: local login refused (403 local_disabled)", r.status_code == 403
          and err(r) == "local_disabled", f"http={r.status_code}")
    check("B1 sso_only: earlier local sessions revoked", local_viewer.get("/api/vehicles").status_code == 401
          and owner.get("/api/vehicles").status_code == 401)
    check("B1 sso_only: SSO session keeps working", sso_owner.get("/api/vehicles").status_code == 200)
    json.dump({"vehicle": vehicles_probe}, open(STATE_FILE, "w"))


def phase_idp_down(a) -> None:
    W = a.web_url
    b = Browser(W)
    r = b.post("/api/auth/oidc/start", {"purpose": "login"}, csrf="1")
    if r.status_code == 200:
        # Discovery is cached by the running app, so start may still succeed; the IdP itself
        # is unreachable, so no session can be obtained.
        try:
            httpx.get(r.json()["authorization_url"], timeout=5, trust_env=False)
            reached = True
        except httpx.HTTPError:
            reached = False
        ok = not reached and b.get("/api/auth/session").status_code == 401
    else:
        ok = r.status_code == 503 and err(r) == "sso_unavailable"
    check("B2 IdP down: SSO cannot log in (503 or unreachable IdP, no session)", ok, f"http={r.status_code}")
    r = Browser(W).login(os.environ["LAB_OWNER_USER"], os.environ["LAB_WEB_OWNER_PASSWORD"])
    check("B2 IdP down: no automatic fallback to local (403)", r.status_code == 403, f"http={r.status_code}")
    p = cli("set-mode", "local")
    check("B1 recovery: server CLI set-mode local", p.returncode == 0, p.stderr[-200:])
    r = Browser(W).login(os.environ["LAB_OWNER_USER"], os.environ["LAB_WEB_OWNER_PASSWORD"])
    check("B1 recovery: local login works again", r.status_code == 200, f"http={r.status_code}")
    cfg = Browser(W).get("/api/auth/config").json()
    check("B1 recovery: mode local, SSO not offered", cfg["mode"] == "local")
    # Keep one local session for the persistence phase (cookie value stays in the tmpfs file
    # of this container only for the next run of the same compose service, so re-login there).


def phase_persist(a) -> None:
    W = a.web_url
    b = Browser(W)
    check("E1 after web restart: owner still logs in (auth store persisted)",
          b.login(os.environ["LAB_OWNER_USER"], os.environ["LAB_WEB_OWNER_PASSWORD"]).status_code == 200)
    s = cli("status")
    check("E1 CLI status (no secrets)", s.returncode == 0 and "argon2" not in s.stdout and "$" not in s.stdout,
          f"rc={s.returncode}")
    p = cli("backup", "--out", "/data/auth-backup.sqlite3")
    check("E1 CLI backup", p.returncode == 0, p.stderr[-200:])
    env = dict(os.environ, WEB_AUTH_DB_PATH="/data/auth-backup.sqlite3")
    q = subprocess.run([sys.executable, "-m", "romlogger_web.auth.cli", "status"], capture_output=True, text=True,
                       timeout=60, cwd=os.environ.get("FLOW_APP_DIR", "/app"), env=env)
    check("E1 backup copy is a usable auth store", q.returncode == 0 and q.stdout.splitlines()[1:4] == s.stdout.splitlines()[1:4],
          f"rc={q.returncode}")
    os.unlink("/data/auth-backup.sqlite3")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--web-url", required=True)
    ap.add_argument("--admin-url", required=True)
    ap.add_argument("--phase", choices=("main", "idp-down", "persist"), default="main")
    a = ap.parse_args(argv)
    try:
        {"main": phase_main, "idp-down": phase_idp_down, "persist": phase_persist}[a.phase](a)
    except Exception as exc:  # noqa: BLE001 - report as a failed check, never a secret
        import traceback
        traceback.print_exc(file=sys.stderr)   # code locations only; values are not printed
        check("flow aborted", False, type(exc).__name__)
    fails = [x for x in RESULTS if x["result"] == "FAIL"]
    print(json.dumps({"phase": a.phase, "passed": len(RESULTS) - len(fails), "failed": len(fails),
                      "checks": RESULTS}, ensure_ascii=False, indent=1))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
