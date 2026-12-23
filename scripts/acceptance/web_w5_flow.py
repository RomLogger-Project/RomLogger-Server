"""W5 integration flow: browser -> Web Console -> admin API -> api-v1 (synthetic only).

Plays the owner's browser (logged in to the Web Console with a local account, W6 session
cookie + CSRF token, through /api and the /api/admin proxy) and a synthetic Android agent
(the product agent API). Nothing here talks to a real vehicle, device, Cloudflare or IdP.

Checks (each printed as PASS/FAIL; the exit code is non-zero on any FAIL):
  W3  vehicle create -> pairing code -> agent exchange -> ingest -> visible in the viewer,
      code reuse rejected, revoked code rejected, device revoke -> agent 401,
      no session 401, viewer 403, CSRF (no Origin / no or wrong token / other origin) 403
  W4  plan draft -> wrong hash rejected -> explicit approve -> issue to a simulated
      device (flag set with --set-simulated-cmd, an owner CLI) -> claim -> reports ->
      stages visible; reject/duplicate paths
  RO  viewer shows synthetic data only as synthetic; status reports admin=ok

The output never contains passwords, cookies, CSRF tokens, pairing codes, device tokens or
coordinates. Passwords come from the environment (LAB_WEB_OWNER_PASSWORD / _VIEWER_).

Usage (Lab / local processes):
  python scripts/acceptance/web_w5_flow.py --web-url http://127.0.0.1:28191 \
      --agent-url http://127.0.0.1:28183 \
      --set-simulated-cmd "docker compose ... run --rm ops python -m product_v1.measurement.cli --operator lab simulated-device --device-id {device_id} --on"
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from synthetic_client import SyntheticAgent, UrlTransport  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"check": name, "result": "PASS" if ok else "FAIL", **({"detail": detail} if detail else {})})
    return ok


class Web:
    """One browser session (cookie jar + CSRF token held in memory)."""

    def __init__(self, base: str):
        import http.cookiejar
        self.base = base.rstrip("/")
        self.origin = self.base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf: str | None = None

    def login(self, username: str, password: str) -> int:
        st, body = self.req("POST", "/api/auth/login", {"username": username, "password": password})
        if st == 200:
            self.csrf = body["csrf_token"]
        return st

    def req(self, method: str, path: str, body=None, origin: str | None = "same", csrf: str | None = "auto"):
        headers = {"Accept": "application/json"}
        data = None
        if method == "POST":
            data = json.dumps(body or {}).encode()
            headers["Content-Type"] = "application/json"
            token = (self.csrf or "1") if csrf == "auto" else csrf
            if token:
                headers["X-RomLogger-CSRF"] = token
            if origin == "same":
                headers["Origin"] = self.origin
            elif origin:
                headers["Origin"] = origin
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(r, timeout=30) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        try:
            return status, json.loads(raw or b"null")
        except ValueError:
            return status, None


def run(a) -> int:
    anon = Web(a.web_url)
    web = Web(a.web_url)
    viewer = Web(a.web_url)
    agent_http = UrlTransport(a.agent_url)

    # ---- auth boundary (W6 session login) ------------------------------------------
    st, _ = anon.req("GET", "/api/admin/me")
    check("admin without session -> 401", st == 401, f"http={st}")
    st, _ = anon.req("GET", "/api/status")
    check("status without session -> 401", st == 401, f"http={st}")
    check("owner local login", web.login(os.environ["LAB_OWNER_USER"], os.environ["LAB_WEB_OWNER_PASSWORD"]) == 200)
    check("viewer local login", viewer.login(os.environ["LAB_VIEWER_USER"], os.environ["LAB_WEB_VIEWER_PASSWORD"]) == 200)
    st, body = web.req("GET", "/api/status")
    check("status: contract ok and admin ok", st == 200 and body["contract"]["ok"] and body.get("admin") == "ok",
          f"http={st} admin={body.get('admin') if body else None}")
    st, _ = viewer.req("GET", "/api/admin/me")
    check("admin as viewer -> 403", st == 403, f"http={st}")
    st, me = web.req("GET", "/api/admin/me")
    check("admin /me as owner (anonymous subject hint only)", st == 200 and len(me.get("subject_hint", "")) == 12
          and os.environ["LAB_OWNER_USER"] not in json.dumps(me), f"http={st}")

    # ---- W3: vehicle, pairing, ingest, revoke ------------------------------------
    name = "W5合成車両 " + uuid.uuid4().hex[:6]
    st, _ = web.req("POST", "/api/admin/vehicles", {"display_name": name}, origin=None)
    check("POST without Origin -> 403 (CSRF)", st == 403, f"http={st}")
    st, _ = web.req("POST", "/api/admin/vehicles", {"display_name": name}, csrf=None)
    check("POST without CSRF header -> 403", st == 403, f"http={st}")
    st, _ = web.req("POST", "/api/admin/vehicles", {"display_name": name}, csrf="1")
    check("POST with the pre-login CSRF value '1' -> 403", st == 403, f"http={st}")
    st, _ = web.req("POST", "/api/admin/vehicles", {"display_name": name}, origin="http://evil.invalid")
    check("POST from another origin -> 403", st == 403, f"http={st}")
    st, _ = viewer.req("POST", "/api/admin/vehicles", {"display_name": name})
    check("viewer POST to admin -> 403", st == 403, f"http={st}")
    st, veh = web.req("POST", "/api/admin/vehicles", {"display_name": name})
    if not check("vehicle create", st == 201, f"http={st}"):
        return finish()
    vid = veh["vehicle_id"]

    st, code1 = web.req("POST", "/api/admin/enrollment-codes", {"vehicle_id": vid, "ttl_seconds": 300})
    check("pairing code issue", st == 201 and len(code1.get("pairing_code", "")) == 8, f"http={st}")
    st, code2 = web.req("POST", "/api/admin/enrollment-codes", {"vehicle_id": vid})
    r = agent_http.request("POST", "/api/agent/v1/enrollment/exchange", json={"code": code1["pairing_code"]})
    check("superseded (re-issued) code rejected", r.status_code in (400, 401, 403, 404, 410, 422), f"http={r.status_code}")
    r = agent_http.request("POST", "/api/agent/v1/enrollment/exchange", json={"code": code2["pairing_code"]})
    if not check("agent exchange -> 201", r.status_code == 201, f"http={r.status_code}"):
        return finish()
    dev = r.json()
    r2 = agent_http.request("POST", "/api/agent/v1/enrollment/exchange", json={"code": code2["pairing_code"]})
    check("code reuse rejected", r2.status_code != 201, f"http={r2.status_code}")
    st, hist = web.req("GET", f"/api/admin/vehicles/{vid}/enrollment-codes")
    states = sorted(c["state"] for c in (hist or {}).get("codes", []))
    check("code history: consumed + revoked, no code values", st == 200 and states == ["consumed", "revoked"]
          and code2["pairing_code"] not in json.dumps(hist), f"states={states}")

    agent = SyntheticAgent(agent_http, dev["device_id"], dev["vehicle_id"], dev["device_token"])
    ok = all(v in (200, 201) for v in agent.register_profiles().values())
    ok &= agent.register_capabilities().status_code in (200, 201)
    sr = agent.send(agent.ecu_records(20))
    check("agent profiles/capabilities/batch ACK", ok and sr.status_code == 200, f"batch_http={sr.status_code}")

    st, runs = web.req("GET", f"/api/vehicles/{vid}/runs?data=synthetic")
    items = (runs or {}).get("items", [])
    check("viewer shows the run as synthetic (read-only role)", st == 200 and len(items) == 1
          and items[0]["data_class"] == "synthetic_only", f"http={st} runs={len(items)}")
    st, runs_real = web.req("GET", f"/api/vehicles/{vid}/runs?data=real")
    check("synthetic run not shown as real", st == 200 and runs_real["items"] == [], f"http={st}")
    st, devs = web.req("GET", f"/api/admin/devices?vehicle_id={vid}")
    check("device list has no token", st == 200 and dev["device_token"] not in json.dumps(devs)
          and "token" not in json.dumps(devs), f"http={st}")

    # ---- W4: plan approval and simulated delivery --------------------------------
    st, draft = web.req("POST", "/api/admin/plans", {"vehicle_id": vid, "purpose": "W5 synthetic idle check",
                                                     "parameters": [{"parameter_id": "P8", "rate_hz": 5}]})
    if check("plan draft via Web", st == 201 and draft.get("state") == "draft", f"http={st}"):
        pid = draft["plan_revision_id"]
        st, detail = web.req("GET", f"/api/admin/plans/{pid}")
        check("plan detail shows confirm hash and approve action", st == 200 and len(detail["confirm_hash"]) == 12
              and "approve" in detail["available_actions"], f"http={st}")
        wrong = ("0" * 12) if detail["confirm_hash"] != "0" * 12 else "1" * 12
        st, _ = web.req("POST", f"/api/admin/plans/{pid}/approve", {"confirm_hash": wrong})
        check("approve with wrong hash rejected", st in (409, 422), f"http={st}")
        st, ap = web.req("POST", f"/api/admin/plans/{pid}/approve", {"confirm_hash": detail["confirm_hash"]})
        check("explicit approve with restated hash", st == 200 and ap.get("state") == "approved", f"http={st}")
        st, _ = web.req("POST", f"/api/admin/plans/{pid}/approve", {"confirm_hash": detail["confirm_hash"]})
        check("duplicate approve rejected", st == 409, f"http={st}")
        st, _ = web.req("POST", f"/api/admin/plans/{pid}/issue", {"device_id": dev["device_id"]})
        check("issue to a non-simulated device rejected", st in (409, 422), f"http={st}")
        if a.set_simulated_cmd:
            cmd = a.set_simulated_cmd.format(device_id=dev["device_id"])
            p = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=180)
            check("owner CLI marks the device simulated", p.returncode == 0, f"rc={p.returncode}")
            st, iss = web.req("POST", f"/api/admin/plans/{pid}/issue", {"device_id": dev["device_id"]})
            check("issue to simulated device -> queued (not delivered)", st in (200, 201)
                  and iss.get("status") == "queued", f"http={st}")
            check("agent records ECU values before the claim",
                  agent.send(agent.ecu_records(1)).status_code == 200)
            rec = agent.reconcile()
            check("agent reconcile before claim", rec.status_code == 200, f"http={rec.status_code}")
            got = agent.claim().json() or {}
            cmdobj = got.get("command") or {}
            check("agent claims the plan command", cmdobj.get("action") == "apply_measurement_plan",
                  f"claim_status={got.get('status')}")
            if cmdobj:
                cid = cmdobj["command_id"]
                rs = [agent.report(cid, s).status_code for s in ("received", "applying")]
                rs.append(agent.report(cid, "applied_unverified",
                                       observed_profile_revision_id=agent.profiles["ecu"]).status_code)
                check("agent reports received/applying/applied_unverified", rs == [200, 200, 200], f"http={rs}")
                st, d2 = web.req("GET", f"/api/admin/plans/{pid}")
                stages = (d2.get("commands") or [{}])[0].get("stages", {}) if st == 200 else {}
                check("plan detail separates delivery and application stages",
                      stages.get("delivery", {}).get("state") == "delivered"
                      if isinstance(stages.get("delivery"), dict) else stages.get("delivery") == "delivered",
                      f"stages={json.dumps(stages, ensure_ascii=False)[:300]}")
        st, d3 = web.req("POST", "/api/admin/plans", {"vehicle_id": vid, "purpose": "W5 reject path",
                                                      "parameters": [{"parameter_id": "P13", "rate_hz": None}]})
        if st == 201:
            st, rj = web.req("POST", f"/api/admin/plans/{d3['plan_revision_id']}/reject", {"reason": "W5"})
            check("reject a draft", st == 200 and rj.get("state") == "rejected", f"http={st}")
            st, _ = web.req("POST", f"/api/admin/plans/{d3['plan_revision_id']}/approve",
                            {"confirm_hash": d3["content_hash"][:12]})
            check("approve after reject rejected", st == 409, f"http={st}")

    # ---- W3: revoke ---------------------------------------------------------------
    st, _ = web.req("POST", f"/api/admin/devices/{dev['device_id']}/revoke",
                    {"confirm_device_id": str(uuid.uuid4())})
    check("revoke with mismatched confirmation -> 409", st == 409, f"http={st}")
    st, rv = web.req("POST", f"/api/admin/devices/{dev['device_id']}/revoke",
                     {"confirm_device_id": dev["device_id"]})
    check("device revoke", st == 200 and rv.get("state") == "revoked", f"http={st}")
    r = agent.send(agent.ecu_records(3))
    check("revoked device batch -> 401", r.status_code == 401, f"http={r.status_code}")
    st, runs2 = web.req("GET", f"/api/vehicles/{vid}/runs?data=synthetic")
    check("data kept after revoke (no deletion)", st == 200 and len(runs2["items"]) == 1, f"http={st}")
    st, code3 = web.req("POST", "/api/admin/enrollment-codes", {"vehicle_id": vid})
    web.req("POST", f"/api/admin/vehicles/{vid}/enrollment-codes/revoke", {})
    r = agent_http.request("POST", "/api/agent/v1/enrollment/exchange", json={"code": code3["pairing_code"]})
    check("revoked pending code rejected", r.status_code != 201, f"http={r.status_code}")
    return finish()


def finish() -> int:
    fails = [x for x in RESULTS if x["result"] == "FAIL"]
    print(json.dumps({"passed": len(RESULTS) - len(fails), "failed": len(fails), "checks": RESULTS},
                     ensure_ascii=False, indent=1))
    return 1 if fails else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--web-url", required=True)
    ap.add_argument("--agent-url", required=True)
    ap.add_argument("--set-simulated-cmd", default="", help="owner CLI command; {device_id} is substituted")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
