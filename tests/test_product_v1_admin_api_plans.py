"""W4-A (#128): measurement plan management API over the canonical measurement rules.

Synthetic PG16 + a synthetic Web assertion key only (W6-C). The mock device speaks the public Agent API v1;
no real vehicle, ECU or Android device is involved.
"""
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from product_v1 import measurement, store
from product_v1.admin_api.app import create_app
from product_v1.admin_api.routers import plans as plans_router
from product_v1.api import app as agent_app
from product_v1.measurement import approval, service
from product_v1.principal import Principal
from admin_api_keys import env_for, headers, install_signer, signed
from test_product_v1_measurement_delivery import make_device

BASE = "/admin/v1"


class FakeAudit:
    def __init__(self):
        self.rows = []

    def record_new(self, principal, action, target_kind, target_id, result):
        self.rows.append((principal.subject, action, target_kind, str(target_id), result))


@pytest.fixture
def env(monkeypatch, tmp_path):
    store.require_schema()
    env_for(monkeypatch)
    audit = FakeAudit()
    monkeypatch.setattr(plans_router, "_audit_mod", audit)
    vehicle = uuid4()
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle, "Synthetic vehicle W4A"))
    with TestClient(agent_app) as agent, TestClient(create_app()) as admin:
        install_signer(admin)
        dev = make_device(agent, vehicle)
        dev.capabilities([("P8", "verified_readable"), ("P13", "verified_readable"),
                          ("P9", "possibly_supported"), ("P10", "unsupported")])
        h = signed()
        yield {"admin": admin, "agent": agent, "vehicle": vehicle, "dev": dev, "h": h,
               "audit": audit, "mp": monkeypatch}


def post(env, path, body, h=None):
    return env["admin"].post(BASE + path, json=body, headers=h or env["h"])


def get(env, path, h=None, **params):
    return env["admin"].get(BASE + path, params=params, headers=h or env["h"])


def new_draft(env, params=(("P8", 2), ("P13", 2)), **kw):
    body = {"vehicle_id": str(env["vehicle"]), "purpose": "synthetic idle check",
            "parameters": [{"parameter_id": p, "rate_hz": r} for p, r in params], **kw}
    r = post(env, "/plans", body)
    assert r.status_code == 201, r.text
    return r.json()


def err(r, status, code):
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code, r.text
    return r.json()["error"]


# ------------------------------------------------------------------ reads

def test_plannable_parameters_show_unverified_and_unsupported(env):
    r = get(env, f"/vehicles/{env['vehicle']}/plannable-parameters")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    by = {p["parameter_id"]: p for p in r.json()["parameters"]}
    assert by["P8"]["verified"] is True and by["P8"]["unit"] == "u"
    assert by["P9"]["verified"] is False and by["P9"]["availability"] == "possibly_supported"
    assert by["P10"]["availability"] == "unsupported" and by["P10"]["verified"] is False
    assert by["gnss.latitude"]["verified"] is False          # defined, never claimed supported
    assert r.json()["limits"]["max_parameters"] == 64
    only = get(env, f"/vehicles/{env['vehicle']}/plannable-parameters", sensor_kind="imu")
    assert {p["sensor_kind"] for p in only.json()["parameters"]} == {"imu"}
    err(get(env, f"/vehicles/{uuid4()}/plannable-parameters"), 404, "not_found")
    err(get(env, "/vehicles/not-a-uuid/plannable-parameters"), 422, "invalid_argument")


def test_draft_list_and_detail_show_hash_and_pending(env):
    d = new_draft(env)
    assert d["state"] == "draft" and d["approval"] == {"required": True, "state": "pending"}
    assert d["audit_recorded"] is True
    listed = get(env, "/plans", vehicle_id=str(env["vehicle"]), state="pending").json()
    item = next(x for x in listed["plans"] if x["plan_revision_id"] == d["plan_revision_id"])
    assert item["state"] == "draft" and item["approval_state"] == "pending"
    assert item["created_by"]["origin"] == "web_admin" and len(item["created_by"]["hint"]) == 12
    assert item["available_actions"] == ["approve", "reject"]
    assert item["vehicle_display_name"] == "Synthetic vehicle W4A"
    det = get(env, f"/plans/{d['plan_revision_id']}").json()
    assert det["confirm_hash"] == d["content_hash"][:12]
    assert det["history"] == [] and det["base"] is None
    assert [p["parameter_id"] for p in det["parameters"]] == ["P8", "P13"]
    assert det["delivery"]["simulated_devices"] == []        # device not flagged yet
    # The principal subject is never shown in full.
    assert "web:" not in str(listed) and "web:" not in str(det)
    assert get(env, "/plans", vehicle_id=str(env["vehicle"]),
               state="approved").json()["plans"] == []
    err(get(env, "/plans", state="bogus"), 422, "invalid_argument")
    err(get(env, "/plans", limit="0"), 422, "invalid_argument")
    err(get(env, "/plans", limit="x"), 422, "invalid_argument")
    err(get(env, "/plans", limit="\u00b2"), 422, "invalid_argument")
    err(get(env, "/plans", limit="9" * 5000), 422, "invalid_argument")
    err(get(env, "/plans", vehicle_id=str(uuid4())), 404, "not_found")
    err(get(env, f"/plans/{uuid4()}"), 404, "not_found")


def test_detail_shows_availability_the_plan_was_validated_against(env):
    d = new_draft(env, params=(("P8", 2), ("P9", 2), ("gnss.speed", 1)))
    expected = {"P8": ("verified_readable", True), "P9": ("possibly_supported", False),
                "gnss.speed": ("defined", False)}

    def shown():
        det = get(env, f"/plans/{d['plan_revision_id']}").json()
        assert det["content_hash"] == d["content_hash"]      # the stored plan is unchanged
        return {p["parameter_id"]: (p["availability"], p["verified"]) for p in det["parameters"]}
    assert shown() == expected
    # A later report changes new plans, not what this one was checked against.
    env["dev"].capabilities([("P8", "unsupported"), ("P9", "verified_readable")])
    assert shown() == expected


def test_invalid_draft_is_stored_with_problems_and_cannot_be_approved(env):
    d = new_draft(env, params=(("P10", None), ("NOPE", None), ("P8", 99)))
    codes = {p["code"] for p in d["validation"]["problems"]}
    assert {"UNSUPPORTED_PARAMETER", "UNKNOWN_PARAMETER", "RATE_TOO_HIGH"} <= codes
    det = get(env, f"/plans/{d['plan_revision_id']}").json()
    assert det["available_actions"] == ["reject"]
    e = err(post(env, f"/plans/{d['plan_revision_id']}/approve",
                 {"confirm_hash": d["content_hash"][:12]}), 409, "conflict")
    assert "failed validation" in e["message"]


def test_draft_input_errors_use_service_rules(env):
    v = str(env["vehicle"])
    err(post(env, "/plans", {"vehicle_id": v, "purpose": "", "parameters": [
        {"parameter_id": "P8"}]}), 422, "invalid_argument")
    err(post(env, "/plans", {"vehicle_id": v, "purpose": "x", "parameters": []}),
        422, "invalid_argument")
    err(post(env, "/plans", {"vehicle_id": v, "purpose": "x", "expires_in_seconds": "3600",
                             "parameters": [{"parameter_id": "P8"}]}), 422, "invalid_argument")
    err(post(env, "/plans", {"vehicle_id": v, "purpose": "x", "state": "approved",
                             "parameters": [{"parameter_id": "P8"}]}), 422, "invalid_argument")
    err(post(env, "/plans", {"vehicle_id": str(uuid4()), "purpose": "x",
                             "parameters": [{"parameter_id": "P8"}]}), 404, "not_found")
    r = env["admin"].post(BASE + "/plans", content="[1,2]", headers={
        **env["h"], "Content-Type": "application/json"})
    err(r, 422, "invalid_argument")
    deep = env["admin"].post(BASE + "/plans", content="[" * 60000, headers={
        **env["h"], "Content-Type": "application/json"})
    err(deep, 422, "invalid_argument")
    big = env["admin"].post(BASE + "/plans", content=b"{" + b" " * 70000 + b"}", headers={
        **env["h"], "Content-Type": "application/json"})
    err(big, 422, "limit_exceeded")
    denied = [r for r in env["audit"].rows if r[1] == "plan.draft" and r[4] != "ok"]
    assert {r[4] for r in denied} == {"denied:invalid_argument", "denied:not_found"}


# ------------------------------------------------------------------ approval

def test_approve_requires_explicit_hash_restatement(env):
    d = new_draft(env)
    path = f"/plans/{d['plan_revision_id']}/approve"
    err(post(env, path, {}), 422, "invalid_argument")                         # missing
    err(post(env, path, {"confirm_hash": d["content_hash"][:11]}), 422, "invalid_argument")
    wrong = ("0" if d["content_hash"][0] != "0" else "1") + d["content_hash"][1:12]
    err(post(env, path, {"confirm_hash": wrong}), 422, "invalid_argument")
    err(post(env, path, {"confirm_hash": d["content_hash"][:12], "accept_unverified": "yes"}),
        422, "invalid_argument")
    err(post(env, path, {"confirm_hash": d["content_hash"][:12], "approval_seconds": 10}),
        422, "invalid_argument")
    r = post(env, path, {"confirm_hash": d["content_hash"][:12].upper(), "reason": " ok "})
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "approved" and r.json()["audit_recorded"] is True
    err(post(env, path, {"confirm_hash": d["content_hash"][:12]}), 409, "conflict")  # duplicate
    det = get(env, f"/plans/{d['plan_revision_id']}").json()
    assert det["state"] == "approved" and det["approval"]["state"] == "approved"
    assert det["history"][0]["decision"] == "approved" and det["history"][0]["reason"] == "ok"
    assert det["history"][0]["decided_by"]["origin"] == "web_admin"
    assert det["available_actions"] == ["issue", "revoke"]
    results = [row[4] for row in env["audit"].rows if row[1] == "plan.approve"]
    assert results == ["denied:invalid_argument"] * 3 + ["ok", "denied:conflict"]
    # Audit never carries the hash or the JWT.
    assert all(d["content_hash"][:12] not in str(row) for row in env["audit"].rows)


def test_unverified_parameters_need_explicit_acceptance(env):
    d = new_draft(env, params=(("P8", 1), ("P9", 1)))
    path = f"/plans/{d['plan_revision_id']}/approve"
    e = err(post(env, path, {"confirm_hash": d["content_hash"][:12]}), 409, "conflict")
    assert e["details"]["unverified_parameter_ids"] == ["P9"]
    r = post(env, path, {"confirm_hash": d["content_hash"][:12], "accept_unverified": True})
    assert r.status_code == 200 and r.json()["accepted_unverified_parameter_ids"] == ["P9"]


def test_mcp_draft_is_reviewed_and_approved_on_web(env):
    mcp = Principal("https://idp.example.invalid|synthetic-planner", frozenset({"planner"}),
                    frozenset({env["vehicle"]}))
    d = measurement.create_plan_draft(mcp, env["vehicle"], "AI proposal",
                                      [{"parameter_id": "P8", "rate_hz": 1}], None, 3600)
    item = next(x for x in get(env, "/plans", state="pending").json()["plans"]
                if x["plan_revision_id"] == d["plan_revision_id"])
    assert item["created_by"]["origin"] == "mcp"
    r = post(env, f"/plans/{d['plan_revision_id']}/approve",
             {"confirm_hash": get(env, f"/plans/{d['plan_revision_id']}").json()["confirm_hash"]})
    assert r.status_code == 200, r.text


def test_reject_and_revoke_follow_state_machine(env):
    d = new_draft(env)
    pid = d["plan_revision_id"]
    r = post(env, f"/plans/{pid}/reject", {"reason": "synthetic no"})
    assert r.status_code == 200 and r.json()["state"] == "rejected"
    err(post(env, f"/plans/{pid}/reject", {}), 409, "conflict")
    err(post(env, f"/plans/{pid}/approve", {"confirm_hash": d["content_hash"][:12]}),
        409, "conflict")
    err(post(env, f"/plans/{pid}/revoke", {}), 409, "conflict")
    assert get(env, f"/plans/{pid}").json()["available_actions"] == []
    err(post(env, f"/plans/{pid}/reject", {"reason": "x" * 501}), 422, "invalid_argument")

    a = new_draft(env)
    post(env, f"/plans/{a['plan_revision_id']}/approve", {"confirm_hash": a["content_hash"][:12]})
    err(post(env, f"/plans/{a['plan_revision_id']}/reject", {}), 409, "conflict")
    r = post(env, f"/plans/{a['plan_revision_id']}/revoke", {"reason": "synthetic stop"})
    assert r.status_code == 200 and r.json()["state"] == "revoked"
    err(post(env, f"/plans/{a['plan_revision_id']}/revoke", {}), 409, "conflict")
    det = get(env, f"/plans/{a['plan_revision_id']}").json()
    assert [h["decision"] for h in det["history"]] == ["approved", "revoked"]
    assert det["state"] == "revoked" and det["available_actions"] == []


def test_edit_creates_new_revision_and_old_one_cannot_be_approved(env):
    d1 = new_draft(env)
    d2 = new_draft(env, params=(("P8", 1),), base_plan_revision_id=d1["plan_revision_id"])
    assert d2["task_id"] == d1["task_id"] and d2["revision_number"] == 2
    assert d2["content_hash"] != d1["content_hash"]
    err(post(env, f"/plans/{d1['plan_revision_id']}/approve",
             {"confirm_hash": d1["content_hash"][:12]}), 409, "conflict")
    # The old hash never approves the new revision.
    err(post(env, f"/plans/{d2['plan_revision_id']}/approve",
             {"confirm_hash": d1["content_hash"][:12]}), 422, "invalid_argument")
    det = get(env, f"/plans/{d2['plan_revision_id']}").json()
    assert det["base"]["plan_revision_id"] == d1["plan_revision_id"]
    assert [p["parameter_id"] for p in det["base"]["parameters"]] == ["P8", "P13"]
    assert [r["revision_number"] for r in det["task_revisions"]] == [1, 2]
    assert get(env, f"/plans/{d1['plan_revision_id']}").json()["state"] == "superseded"


def test_expired_draft_cannot_be_approved_but_can_be_rejected(env):
    d = new_draft(env, expires_in_seconds=60)
    real = service._now
    env["mp"].setattr(service, "_now", lambda: real() + timedelta(seconds=120))
    det = get(env, f"/plans/{d['plan_revision_id']}").json()
    assert det["state"] == "expired" and det["available_actions"] == ["reject"]
    err(post(env, f"/plans/{d['plan_revision_id']}/approve",
             {"confirm_hash": d["content_hash"][:12]}), 409, "conflict")
    assert post(env, f"/plans/{d['plan_revision_id']}/reject", {}).status_code == 200


# ------------------------------------------------------------------ mock delivery E2E

def test_web_approval_to_mock_delivery_ack_and_status(env):
    dev, who = env["dev"], Principal("cli:synthetic", frozenset({"admin"}),
                                     frozenset({env["vehicle"]}))
    d = new_draft(env)
    pid = d["plan_revision_id"]
    post(env, f"/plans/{pid}/approve", {"confirm_hash": d["content_hash"][:12]})
    # Not a simulated client yet: issuing is refused (no queued command for a real device).
    err(post(env, f"/plans/{pid}/issue", {"device_id": dev.device}), 409, "conflict")
    err(post(env, f"/plans/{pid}/issue", {}), 422, "invalid_argument")
    approval.set_device_delivery_mode(who, dev.device, True)        # CLI-only switch
    det = get(env, f"/plans/{pid}").json()
    assert det["delivery"]["simulated_devices"] == [{"device_id": dev.device,
                                                     "plan_delivery_mode": "simulated"}]
    r = post(env, f"/plans/{pid}/issue", {"device_id": dev.device})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    cid = r.json()["command_id"]
    err(post(env, f"/plans/{pid}/issue", {"device_id": dev.device}), 409, "conflict")
    # Delivery flags off (product default): nothing is delivered.
    env["mp"].delenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", raising=False)
    env["mp"].delenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", raising=False)
    assert get(env, f"/plans/{pid}").json()["delivery"]["simulated_delivery_enabled"] is False
    assert dev.reconcile()["status"] == "aligned"
    assert dev.claim()["status"] == "none"
    st = get(env, f"/plans/{pid}").json()["commands"][0]["stages"]
    assert st["delivery"] == "pending" and st["application"] == "not_started"
    # Isolated test only: enable the existing simulated-delivery gates.
    env["mp"].setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
    env["mp"].setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
    lease = dev.claim()["command"]
    assert lease["command_id"] == cid and lease["measurement_plan"]["content_hash"] == d["content_hash"]
    st = get(env, f"/plans/{pid}").json()["commands"][0]["stages"]
    assert st["accepted"] == "approved" and st["delivery"] == "leased"
    assert st["application"] == "not_started"          # leased is not applied
    assert dev.report(cid, "received").status_code == 200
    assert dev.report(cid, "applying").status_code == 200
    st = get(env, f"/plans/{pid}").json()["commands"][0]["stages"]
    assert st["application"] == "applying" and st["quality"]["state"] == "not_applicable"
    prof = dev.apply(lease["measurement_plan"])
    assert dev.report(cid, "applied_unverified", observed_profile_revision_id=prof).status_code == 200
    st = get(env, f"/plans/{pid}").json()["commands"][0]["stages"]
    assert st["application"] == "applied_unverified"
    assert st["quality"]["state"] == "awaiting_observations"
    dev.send(prof, ["P8", "P13"])
    q = get(env, f"/plans/{pid}").json()["commands"][0]["stages"]["quality"]
    assert q["state"] == "observed" and q["synthetic"] is True
    # Revoking after delivery never claims the device did not act.
    r = post(env, f"/plans/{pid}/revoke", {})
    assert r.status_code == 200 and r.json()["cancelled_command_ids"] == []


# ------------------------------------------------------------------ boundary

def test_plan_routes_require_owner_and_json_post(env):
    d = new_draft(env)
    pid = d["plan_revision_id"]
    for h in (headers(None), signed(internal=None), signed(role="viewer")):
        assert get(env, "/plans", h=h).status_code in (401, 403)
        assert post(env, f"/plans/{pid}/approve",
                    {"confirm_hash": d["content_hash"][:12]}, h=h).status_code in (401, 403)
    r = env["admin"].post(BASE + f"/plans/{pid}/approve", headers=env["h"],
                          content=f"confirm_hash={d['content_hash'][:12]}")
    assert r.status_code == 415
    assert env["admin"].get(BASE + f"/plans/{pid}/approve", headers=env["h"]).status_code == 405
    assert get(env, f"/plans/{pid}").json()["state"] == "draft"     # nothing changed
    r = get(env, "/plans")
    assert r.headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in r.headers


def test_audit_failure_is_reported_not_hidden(env):
    class Broken:
        def record_new(self, *a):
            raise RuntimeError("db down")
    env["mp"].setattr(plans_router, "_audit_mod", Broken())
    d = new_draft(env)
    assert d["audit_recorded"] is False
    r = post(env, f"/plans/{d['plan_revision_id']}/approve",
             {"confirm_hash": d["content_hash"][:12]})
    assert r.status_code == 200 and r.json()["audit_recorded"] is False


def test_rejected_attempt_with_malformed_id_is_audited_without_raw_value(env):
    r = post(env, "/plans/bad_id.value/approve", {"confirm_hash": "0" * 12})
    assert r.status_code in (404, 422)
    rows = [row for row in env["audit"].rows if row[1] == "plan.approve"]
    assert rows and rows[-1][3] == "None" and rows[-1][4] != "ok"
    assert all("bad_id" not in str(row) for row in env["audit"].rows)


def test_direct_change_queues_without_approval_and_is_audited(env):
    """M3.1 #154: the Web uses the same direct path as the MCP tool."""
    env["mp"].setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
    env["mp"].setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
    body = {"vehicle_id": str(env["vehicle"]), "purpose": "synthetic direct",
            "parameters": [{"parameter_id": "P8", "rate_hz": 2}]}
    r = post(env, "/plans/apply", body)
    assert r.status_code == 200 and r.json()["reason"] == "no_permitted_device"
    approval.set_device_delivery_mode(
        Principal("cli:t", frozenset({"admin"}), frozenset({env["vehicle"]})), env["dev"].device, True)
    r = post(env, "/plans/apply", {**body, "parameters": [{"parameter_id": "P10"}]})
    assert r.json()["problems"][0]["code"] == "UNSUPPORTED_PARAMETER"
    ok = post(env, "/plans/apply", body).json()
    assert ok["accepted"] and ok["audit_recorded"]
    err(post(env, "/plans/apply", {**body, "x": 1}), 422, "invalid_argument")
    err(post(env, "/plans/apply", {**body, "vehicle_id": str(uuid4())}), 404, "not_found")
    assert [(a, t, res) for _, a, _, t, res in env["audit"].rows] == [
        ("plan.apply", "None", "denied:no_permitted_device"), ("plan.apply", "None", "denied:validation_failed"),
        ("plan.apply", ok["plan_revision_id"], "ok"), ("plan.apply", "None", "denied:not_found")]
    d = get(env, f"/plans/{ok['plan_revision_id']}").json()
    assert d["approval"]["basis"] == "direct_request" and d["outcome"] == "waiting_for_device"
    assert d["history"][0]["decided_by"]["automatic"] is True
    assert "revoke" in d["available_actions"]
