"""W5 integration flow: browser -> Web Console -> admin API -> api-v1 (synthetic only).

Plays the owner's browser (through the Web Console's /api and /api/admin proxy, with a
Cloudflare-Access-style JWT signed by a TEST key) and a synthetic Android agent (the
product agent API). Nothing here talks to a real vehicle, device, Cloudflare or IdP.

Checks (each printed as PASS/FAIL; the exit code is non-zero on any FAIL):
  W3  vehicle create -> pairing code -> agent exchange -> ingest -> visible in the viewer,
      code reuse rejected, revoked code rejected, device revoke -> agent 401,
      no JWT 401, other user 403, CSRF (no Origin / no header) 403
  W4  plan draft -> wrong hash rejected -> explicit approve -> issue to a simulated
      device (flag set with --set-simulated-cmd, an owner CLI) -> claim -> reports ->
      stages visible; reject/duplicate paths
  RO  viewer shows synthetic data only as synthetic; status reports admin=ok

The output never contains the JWT, pairing code, device token or coordinates.

Usage (Lab / local processes):
  python scripts/acceptance/web_w5_flow.py --web-url http://127.0.0.1:28191 \
      --agent-url http://127.0.0.1:28183 --jwt-key /tmp/lab/jwt.pem --kid lab-kid \
      --aud lab-aud --issuer https://lab-team.cloudflareaccess.invalid \
      --owner-email owner@example.invalid \
      --set-simulated-cmd "docker compose ... run --rm ops python -m product_v1.measurement.cli --operator lab simulated-device --device-id {device_id} --on"
"""
from __future__ import annotations

import argparse
import json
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
    def __init__(self, base: str, key_pem: bytes, kid: str, aud: str, iss: str):
        self.base, self.key, self.kid, self.aud, self.iss = base.rstrip("/"), key_pem, kid, aud, iss
        self.origin = self.base

    def jwt(self, email: str, ttl: int = 300) -> str:
        import jwt  # PyJWT (server requirements)
        now = int(time.time())
        return jwt.encode({"aud": [self.aud], "iss": self.iss, "iat": now, "nbf": now, "exp": now + ttl,
                           "sub": str(uuid.uuid5(uuid.NAMESPACE_URL, email)), "email": email},
                          self.key, algorithm="RS256", headers={"kid": self.kid})

    def req(self, method: str, path: str, body=None, jwt: str | None = None, origin: str | None = "same",
            csrf: bool = True):
        headers = {"Accept": "application/json"}
        if jwt:
            headers["Cf-Access-Jwt-Assertion"] = jwt
        data = None
        if method == "POST":
            data = json.dumps(body or {}).encode()
            headers["Content-Type"] = "application/json"
            if csrf:
                headers["X-RomLogger-CSRF"] = "1"
            if origin == "same":
                headers["Origin"] = self.origin
            elif origin:
                headers["Origin"] = origin
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(r, timeout=30) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        try:
            return status, json.loads(raw or b"null")
        except ValueError:
            return status, None


def run(a) -> int:
    web = Web(a.web_url, Path(a.jwt_key).read_bytes(), a.kid, a.aud, a.issuer)
    owner = web.jwt(a.owner_email)
    agent_http = UrlTransport(a.agent_url)

    # ---- status / auth boundary ------------------------------------------------
    st, body = web.req("GET", "/api/status")
    check("status: contract ok and admin ok", st == 200 and body["contract"]["ok"] and body.get("admin") == "ok",
          f"http={st} admin={body.get('admin') if body else None}")
    st, _ = web.req("GET", "/api/admin/me")
    check("admin without JWT -> 401", st == 401, f"http={st}")
    st, _ = web.req("GET", "/api/admin/me", jwt=web.jwt("someone-else@example.invalid"))
    check("admin with another user's JWT -> 403", st == 403, f"http={st}")
    st, me = web.req("GET", "/api/admin/me", jwt=owner)
    check("admin /me as owner", st == 200 and "email" not in json.dumps(me), f"http={st}")

    # ---- W3: vehicle, pairing, ingest, revoke ------------------------------------
    name = "W5合成車両 " + uuid.uuid4().hex[:6]
    st, _ = web.req("POST", "/api/admin/vehicles", {"display_name": name}, jwt=owner, origin=None)
    check("POST without Origin -> 403 (CSRF)", st == 403, f"http={st}")
    st, _ = web.req("POST", "/api/admin/vehicles", {"display_name": name}, jwt=owner, csrf=False)
    check("POST without CSRF header -> 403", st == 403, f"http={st}")
    st, _ = web.req("POST", "/api/admin/vehicles", {"display_name": name}, jwt=owner, origin="http://evil.invalid")
    check("POST from another origin -> 403", st == 403, f"http={st}")
    st, veh = web.req("POST", "/api/admin/vehicles", {"display_name": name}, jwt=owner)
    if not check("vehicle create", st == 201, f"http={st}"):
        return finish()
    vid = veh["vehicle_id"]

    st, code1 = web.req("POST", "/api/admin/enrollment-codes", {"vehicle_id": vid, "ttl_seconds": 300}, jwt=owner)
    check("pairing code issue", st == 201 and len(code1.get("pairing_code", "")) == 8, f"http={st}")
    st, code2 = web.req("POST", "/api/admin/enrollment-codes", {"vehicle_id": vid}, jwt=owner)
    r = agent_http.request("POST", "/api/agent/v1/enrollment/exchange", json={"code": code1["pairing_code"]})
    check("superseded (re-issued) code rejected", r.status_code in (400, 401, 403, 404, 410, 422), f"http={r.status_code}")
    r = agent_http.request("POST", "/api/agent/v1/enrollment/exchange", json={"code": code2["pairing_code"]})
    if not check("agent exchange -> 201", r.status_code == 201, f"http={r.status_code}"):
        return finish()
    dev = r.json()
    r2 = agent_http.request("POST", "/api/agent/v1/enrollment/exchange", json={"code": code2["pairing_code"]})
    check("code reuse rejected", r2.status_code != 201, f"http={r2.status_code}")
    st, hist = web.req("GET", f"/api/admin/vehicles/{vid}/enrollment-codes", jwt=owner)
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
    st, devs = web.req("GET", f"/api/admin/devices?vehicle_id={vid}", jwt=owner)
    check("device list has no token", st == 200 and dev["device_token"] not in json.dumps(devs)
          and "token" not in json.dumps(devs), f"http={st}")

    # ---- W4: plan approval and simulated delivery --------------------------------
    st, draft = web.req("POST", "/api/admin/plans", {"vehicle_id": vid, "purpose": "W5 synthetic idle check",
                                                     "parameters": [{"parameter_id": "P8", "rate_hz": 5}]}, jwt=owner)
    if check("plan draft via Web", st == 201 and draft.get("state") == "draft", f"http={st}"):
        pid = draft["plan_revision_id"]
        st, detail = web.req("GET", f"/api/admin/plans/{pid}", jwt=owner)
        check("plan detail shows confirm hash and approve action", st == 200 and len(detail["confirm_hash"]) == 12
              and "approve" in detail["available_actions"], f"http={st}")
        wrong = ("0" * 12) if detail["confirm_hash"] != "0" * 12 else "1" * 12
        st, _ = web.req("POST", f"/api/admin/plans/{pid}/approve", {"confirm_hash": wrong}, jwt=owner)
        check("approve with wrong hash rejected", st in (409, 422), f"http={st}")
        st, ap = web.req("POST", f"/api/admin/plans/{pid}/approve", {"confirm_hash": detail["confirm_hash"]},
                         jwt=owner)
        check("explicit approve with restated hash", st == 200 and ap.get("state") == "approved", f"http={st}")
        st, _ = web.req("POST", f"/api/admin/plans/{pid}/approve", {"confirm_hash": detail["confirm_hash"]},
                        jwt=owner)
        check("duplicate approve rejected", st == 409, f"http={st}")
        st, _ = web.req("POST", f"/api/admin/plans/{pid}/issue", {"device_id": dev["device_id"]}, jwt=owner)
        check("issue to a non-simulated device rejected", st in (409, 422), f"http={st}")
        if a.set_simulated_cmd:
            cmd = a.set_simulated_cmd.format(device_id=dev["device_id"])
            p = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=180)
            check("owner CLI marks the device simulated", p.returncode == 0, f"rc={p.returncode}")
            st, iss = web.req("POST", f"/api/admin/plans/{pid}/issue", {"device_id": dev["device_id"]}, jwt=owner)
            check("issue to simulated device -> queued (not delivered)", st in (200, 201)
                  and iss.get("status") == "queued", f"http={st}")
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
                st, d2 = web.req("GET", f"/api/admin/plans/{pid}", jwt=owner)
                stages = (d2.get("commands") or [{}])[0].get("stages", {}) if st == 200 else {}
                check("plan detail separates delivery and application stages",
                      stages.get("delivery", {}).get("state") == "delivered"
                      if isinstance(stages.get("delivery"), dict) else stages.get("delivery") == "delivered",
                      f"stages={json.dumps(stages, ensure_ascii=False)[:300]}")
        st, d3 = web.req("POST", "/api/admin/plans", {"vehicle_id": vid, "purpose": "W5 reject path",
                                                      "parameters": [{"parameter_id": "P13", "rate_hz": None}]},
                         jwt=owner)
        if st == 201:
            st, rj = web.req("POST", f"/api/admin/plans/{d3['plan_revision_id']}/reject", {"reason": "W5"}, jwt=owner)
            check("reject a draft", st == 200 and rj.get("state") == "rejected", f"http={st}")
            st, _ = web.req("POST", f"/api/admin/plans/{d3['plan_revision_id']}/approve",
                            {"confirm_hash": d3["content_hash"][:12]}, jwt=owner)
            check("approve after reject rejected", st == 409, f"http={st}")

    # ---- W3: revoke ---------------------------------------------------------------
    st, _ = web.req("POST", f"/api/admin/devices/{dev['device_id']}/revoke",
                    {"confirm_device_id": str(uuid.uuid4())}, jwt=owner)
    check("revoke with mismatched confirmation -> 409", st == 409, f"http={st}")
    st, rv = web.req("POST", f"/api/admin/devices/{dev['device_id']}/revoke",
                     {"confirm_device_id": dev["device_id"]}, jwt=owner)
    check("device revoke", st == 200 and rv.get("state") == "revoked", f"http={st}")
    r = agent.send(agent.ecu_records(3))
    check("revoked device batch -> 401", r.status_code == 401, f"http={r.status_code}")
    st, runs2 = web.req("GET", f"/api/vehicles/{vid}/runs?data=synthetic")
    check("data kept after revoke (no deletion)", st == 200 and len(runs2["items"]) == 1, f"http={st}")
    st, code3 = web.req("POST", "/api/admin/enrollment-codes", {"vehicle_id": vid}, jwt=owner)
    web.req("POST", f"/api/admin/vehicles/{vid}/enrollment-codes/revoke", {}, jwt=owner)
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
    ap.add_argument("--jwt-key", required=True, help="PEM private key of the TEST signing key")
    ap.add_argument("--kid", required=True)
    ap.add_argument("--aud", required=True)
    ap.add_argument("--issuer", required=True)
    ap.add_argument("--owner-email", required=True)
    ap.add_argument("--set-simulated-cmd", default="", help="owner CLI command; {device_id} is substituted")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
