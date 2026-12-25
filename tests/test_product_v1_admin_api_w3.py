"""W3 (#129) management API: vehicles, devices, pairing codes, audit (PG16, synthetic only).

Contract: docs/interfaces/admin_api_v1.md. Runs against DATABASE_URL (owner role, same as
the other tests/test_product_v1*.py); the restricted romlogger_admin role is exercised in
tests/acceptance/test_acceptance_w3_admin_role.py. Web assertions are really signed with a
synthetic key (tests/admin_api_keys.py, W6-C); there is no bypass.
"""
from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from admin_api_keys import OWNER_SUB, Keys, env_for, headers, install_signer, signed
from product_mcp.authz import PgGrantStore
from product_v1 import ai_access, enrollment, store
from product_v1.admin_api.app import create_app
from product_v1.api import app as agent_app

KEYS = Keys()
SECRET = "ci_only_enrollment_secret_" + "y" * 32
EXCHANGE = "/api/agent/v1/enrollment/exchange"


@pytest.fixture
def admin(monkeypatch, tmp_path):
    env_for(monkeypatch)
    monkeypatch.setenv(enrollment.SECRET_ENV, SECRET)
    for name in ("ROMLOGGER_ENROLLMENT_ALLOW_HTTP", "ROMLOGGER_TRUSTED_PROXIES",
                 "ROMLOGGER_ENROLLMENT_SOURCE_LIMIT", "ROMLOGGER_ENROLLMENT_GLOBAL_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    store.require_schema()
    enrollment.reset_rate_limit()
    with TestClient(create_app()) as c:
        yield install_signer(c)
    enrollment.reset_rate_limit()


@pytest.fixture
def agent():
    with TestClient(agent_app, base_url="https://testserver") as c:
        yield c



def h(**kw):
    return signed(**kw)


def post(client, path, body, **kw):
    return client.post(path, json=body, headers=h(**kw))


def new_vehicle(admin, name="合成テスト車両") -> dict:
    r = post(admin, "/admin/v1/vehicles", {"display_name": name})
    assert r.status_code == 201, r.text
    return r.json()


def audit_rows(target: str) -> list[dict]:
    with store.connect() as db:
        return db.execute("SELECT * FROM v1_admin_audit WHERE target_id=%s ORDER BY at, audit_id",
                          (target,)).fetchall()


def bearer(token):
    return {"Authorization": "Bearer " + token}


# ---------------------------------------------------------------- vehicles

def test_vehicle_create_list_get_rename(admin):
    v = new_vehicle(admin, "  合成テスト車両A  ")
    UUID(v["vehicle_id"])                       # server-generated id
    assert v["display_name"] == "合成テスト車両A"
    assert v["devices"] == {"active": 0, "revoked": 0}
    assert v["last_received_at"] is None and v["pending_code"] is None

    listed = admin.get("/admin/v1/vehicles", headers=h())
    assert listed.status_code == 200 and listed.headers["cache-control"] == "no-store"
    assert v["vehicle_id"] in [x["vehicle_id"] for x in listed.json()["vehicles"]]
    assert admin.get(f"/admin/v1/vehicles/{v['vehicle_id']}", headers=h()).json() == v

    r = post(admin, f"/admin/v1/vehicles/{v['vehicle_id']}/display-name", {"display_name": "改名後"})
    assert r.status_code == 200 and r.json()["display_name"] == "改名後"
    assert r.json()["created_at"] == v["created_at"]
    assert [a["action"] for a in audit_rows(v["vehicle_id"])] == ["vehicle.create", "vehicle.rename"]


@pytest.mark.parametrize("body", [
    {"display_name": ""}, {"display_name": "   "}, {"display_name": "x" * 81},
    {"display_name": "bad\nname"}, {"display_name": "zero\u200bwidth"}, {"display_name": 5},
    {"display_name": "ok", "vehicle_id": str(uuid4())},          # client cannot choose the id
    {},
])
def test_vehicle_input_is_validated_without_echo(admin, body):
    r = post(admin, "/admin/v1/vehicles", body)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "invalid_request"
    for value in body.values():
        if isinstance(value, str) and value.strip():
            assert value not in r.text


def test_unknown_vehicle_is_404(admin):
    vid = uuid4()
    assert admin.get(f"/admin/v1/vehicles/{vid}", headers=h()).status_code == 404
    r = post(admin, f"/admin/v1/vehicles/{vid}/display-name", {"display_name": "x"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert audit_rows(str(vid))[-1]["result"] == "denied:not_found"
    assert admin.get(f"/admin/v1/devices?vehicle_id={vid}", headers=h()).status_code == 404
    assert admin.get("/admin/v1/vehicles/not-a-uuid", headers=h()).status_code == 422


def pair(admin, agent, vid) -> dict:
    code = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid}).json()["pairing_code"]
    r = agent.post(EXCHANGE, json={"code": code})
    assert r.status_code == 201, r.text
    return r.json()


def test_vehicle_remove_hides_it_and_restore_brings_it_back(admin, agent):
    vid, other = new_vehicle(admin, "外す車両")["vehicle_id"], new_vehicle(admin)["vehicle_id"]
    token = pair(admin, agent, vid)["device_token"]
    kept = pair(admin, agent, other)["device_token"]
    code = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid}).json()["pairing_code"]
    subject = f"romlogger|{uuid4()}"
    ai_access.set_access("test", subject, ["reader"], [vid, other])
    recent = "/api/agent/v1/telemetry/recent"
    grants = PgGrantStore(os.environ["DATABASE_URL"])

    def listed(path="/admin/v1/vehicles"):
        return [v["vehicle_id"] for v in admin.get(path, headers=h()).json()["vehicles"]]

    path = f"/admin/v1/vehicles/{vid}"
    assert post(admin, path + "/remove", {"confirm_vehicle_id": other}).status_code == 409
    assert post(admin, path + "/restore", {}).status_code == 404            # not removed
    assert vid in listed() and agent.get(recent, headers=bearer(token)).status_code == 200

    r = post(admin, path + "/remove", {"confirm_vehicle_id": vid})
    assert r.status_code == 200, r.text
    assert (r.json()["revoked_devices"], r.json()["revoked_codes"]) == (1, 1)
    assert vid not in listed() and vid in listed("/admin/v1/vehicles/removed")
    assert other in listed() and other not in listed("/admin/v1/vehicles/removed")
    assert admin.get(path, headers=h()).status_code == 404
    assert post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid}).status_code == 404
    assert post(admin, path + "/remove", {"confirm_vehicle_id": vid}).status_code == 404
    assert agent.get(recent, headers=bearer(token)).status_code == 401
    assert agent.get(recent, headers=bearer(kept)).status_code == 200
    assert agent.post(EXCHANGE, json={"code": code}).status_code == 400
    with pytest.raises(enrollment.AdminError):
        enrollment.issue_code(UUID(vid))
    assert grants.lookup(subject)[1] == {UUID(other)}                       # hidden from MCP
    ai_access.set_access("test", subject, ["reader"], [other])              # saved while hidden

    r = post(admin, path + "/restore", {})
    assert r.status_code == 200 and r.json()["devices"] == {"active": 0, "revoked": 1}
    assert vid in listed() and vid not in listed("/admin/v1/vehicles/removed")
    assert grants.lookup(subject)[1] == {UUID(vid), UUID(other)}
    assert agent.get(recent, headers=bearer(token)).status_code == 401      # pair again
    assert agent.get(recent, headers=bearer(pair(admin, agent, vid)["device_token"])).status_code == 200
    assert [a["action"] + ":" + a["result"] for a in audit_rows(vid) if "remove" in a["action"]
            or "restore" in a["action"]] == [
        "vehicle.remove:denied:conflict", "vehicle.restore:denied:not_found", "vehicle.remove:ok",
        "vehicle.remove:denied:not_found", "vehicle.restore:ok"]


# ---------------------------------------------------------------- pairing → device → revoke

def test_pairing_exchange_ingest_revoke_end_to_end(admin, agent):
    v = new_vehicle(admin)
    vid = v["vehicle_id"]
    r = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid, "ttl_seconds": 120})
    assert r.status_code == 201, r.text
    issued = r.json()
    code = issued["pairing_code"]
    assert len(code) == 8 and issued["pairing_code_display"] == f"{code[:4]}-{code[4:]}"
    assert r.headers["cache-control"] == "no-store"

    # The code is never shown again: vehicle, code status, audit.
    vehicle = admin.get(f"/admin/v1/vehicles/{vid}", headers=h()).json()
    assert vehicle["pending_code"]["enrollment_id"] == issued["enrollment_id"]
    status = admin.get(f"/admin/v1/vehicles/{vid}/enrollment-codes", headers=h())
    assert status.json()["codes"][0]["state"] == "pending"
    assert code not in status.text and code not in str(vehicle)

    # Existing anonymous exchange (device_enrollment_v1) creates the device.
    ex = agent.post(EXCHANGE, json={"code": code})
    assert ex.status_code == 201, ex.text
    device_id, token = ex.json()["device_id"], ex.json()["device_token"]
    assert agent.post(EXCHANGE, json={"code": code}).status_code == 400   # single use

    # Existing ingest with the new token → ACK and DB row.
    profile_id, run_id = str(uuid4()), str(uuid4())
    profile = {"protocol_version": 1, "device_id": device_id, "vehicle_id": vid,
               "profile_revision_id": profile_id,
               "logger_definition_fingerprint": "ci-synthetic-definition-v1",
               "parameters": [{"parameter_id": "P8", "name": "Engine Speed", "unit": "rpm"}]}
    assert agent.put("/api/agent/v1/profile-revisions/" + profile_id, json=profile,
                     headers=bearer(token)).status_code == 201
    batch = {"protocol_version": 1, "batch_id": str(uuid4()), "device_id": device_id,
             "vehicle_id": vid, "run_id": run_id,
             "records": [{"kind": "observation", "record_id": str(uuid4()),
                          "segment_id": str(uuid4()), "sequence": 0,
                          "captured_at": "2026-12-21T00:00:00Z", "source_kind": "synthetic",
                          "profile_revision_id": profile_id,
                          "values": [{"parameter_id": "P8", "value": 800.0}]}]}
    ack = agent.post("/api/agent/v1/telemetry/batches", json=batch, headers=bearer(token))
    assert ack.status_code == 200 and ack.json()["status"] == "committed", ack.text

    vehicle = admin.get(f"/admin/v1/vehicles/{vid}", headers=h()).json()
    assert vehicle["devices"] == {"active": 1, "revoked": 0}
    assert vehicle["last_received_at"] is not None and vehicle["pending_code"] is None
    devices = admin.get(f"/admin/v1/devices?vehicle_id={vid}", headers=h())
    [dev] = devices.json()["devices"]
    assert dev["device_id"] == device_id and dev["state"] == "active"
    assert dev["last_run_at"] is not None and dev["plan_delivery"] == "disabled"
    assert dev["vehicle_display_name"] == "合成テスト車両"
    assert token not in devices.text and "token" not in devices.text
    codes = admin.get(f"/admin/v1/vehicles/{vid}/enrollment-codes", headers=h()).json()["codes"]
    assert codes[0]["state"] == "consumed" and codes[0]["device_state"] == "active"

    # Revoke needs the restated id; then the token is refused by the existing API.
    wrong = post(admin, f"/admin/v1/devices/{device_id}/revoke", {"confirm_device_id": str(uuid4())})
    assert wrong.status_code == 409
    assert agent.get("/api/agent/v1/telemetry/recent", headers=bearer(token)).status_code == 200
    r = post(admin, f"/admin/v1/devices/{device_id}/revoke", {"confirm_device_id": device_id})
    assert r.status_code == 200 and r.json()["newly_revoked"] is True and r.json()["state"] == "revoked"
    assert agent.get("/api/agent/v1/telemetry/recent", headers=bearer(token)).status_code == 401
    assert agent.post("/api/agent/v1/telemetry/batches", json=dict(batch, batch_id=str(uuid4())),
                      headers=bearer(token)).status_code == 401
    again = post(admin, f"/admin/v1/devices/{device_id}/revoke", {"confirm_device_id": device_id})
    assert again.status_code == 200 and again.json()["newly_revoked"] is False
    revoked = admin.get(f"/admin/v1/devices?vehicle_id={vid}&state=revoked", headers=h()).json()
    assert [d["device_id"] for d in revoked["devices"]] == [device_id]
    assert admin.get(f"/admin/v1/devices?vehicle_id={vid}&state=active",
                     headers=h()).json()["devices"] == []
    with store.connect() as db:   # no hard delete
        assert db.execute("SELECT count(*) AS n FROM v1_records WHERE device_id=%s",
                          (device_id,)).fetchone()["n"] == 1

    # Audit: actions and results only, never the code or token.
    rows = audit_rows(vid) + audit_rows(device_id)
    assert [(a["action"], a["result"]) for a in rows] == [
        ("vehicle.create", "ok"), ("enrollment_code.issue", "ok"),
        ("device.revoke", "denied:conflict"), ("device.revoke", "ok"), ("device.revoke", "ok")]
    with store.connect() as db:
        dump = str(db.execute("SELECT * FROM v1_admin_audit").fetchall())
    assert code not in dump and token not in dump and "example.invalid" not in dump


def test_reissue_supersedes_and_revoke_pending(admin, agent):
    vid = new_vehicle(admin)["vehicle_id"]
    first = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid}).json()
    second = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid}).json()
    assert agent.post(EXCHANGE, json={"code": first["pairing_code"]}).status_code == 400
    states = [c["state"] for c in admin.get(f"/admin/v1/vehicles/{vid}/enrollment-codes",
                                            headers=h()).json()["codes"]]
    assert states == ["pending", "revoked"]
    r = post(admin, f"/admin/v1/vehicles/{vid}/enrollment-codes/revoke", {})
    assert r.status_code == 200 and r.json()["revoked_codes"] == 1
    assert agent.post(EXCHANGE, json={"code": second["pairing_code"]}).status_code == 400
    assert post(admin, f"/admin/v1/vehicles/{vid}/enrollment-codes/revoke",
                {}).json()["revoked_codes"] == 0


def test_expired_code_is_shown_expired_and_rejected(admin, agent):
    vid = new_vehicle(admin)["vehicle_id"]
    issued = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid, "ttl_seconds": 60}).json()
    with store.connect() as db:
        db.execute("""UPDATE v1_enrollment_codes SET created_at=now()-interval '2 hours',
                      expires_at=now()-interval '1 hour' WHERE enrollment_id=%s""",
                   (issued["enrollment_id"],))
    codes = admin.get(f"/admin/v1/vehicles/{vid}/enrollment-codes", headers=h()).json()["codes"]
    assert codes[0]["state"] == "expired"
    assert admin.get(f"/admin/v1/vehicles/{vid}", headers=h()).json()["pending_code"] is None
    assert agent.post(EXCHANGE, json={"code": issued["pairing_code"]}).status_code == 400


@pytest.mark.parametrize("body", [
    {"ttl_seconds": 59}, {"ttl_seconds": 901}, {"ttl_seconds": "300"}, {"extra": 1},
])
def test_issue_validation(admin, body):
    vid = new_vehicle(admin)["vehicle_id"]
    r = post(admin, "/admin/v1/enrollment-codes", dict({"vehicle_id": vid}, **body))
    assert r.status_code == 422, r.text


def test_issue_for_unknown_vehicle_and_disabled_enrollment(admin, monkeypatch):
    r = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": str(uuid4())})
    assert r.status_code == 404
    vid = new_vehicle(admin)["vehicle_id"]
    monkeypatch.delenv(enrollment.SECRET_ENV)
    assert admin.get("/admin/v1/me", headers=h()).json()["features"] == {"enrollment": False}
    r = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid})
    assert r.status_code == 503 and r.json()["error"]["code"] == "enrollment_unavailable"
    assert audit_rows(vid)[-1]["result"] == "denied:enrollment_unavailable"


def test_device_name_is_set_changed_and_cleared(admin, agent):
    vid = new_vehicle(admin, "名前の車両")["vehicle_id"]
    did = pair(admin, agent, vid)["device_id"]
    path = f"/admin/v1/devices/{did}/display-name"

    def shown():
        d, = admin.get(f"/admin/v1/devices?vehicle_id={vid}", headers=h()).json()["devices"]
        assert d["vehicle_display_name"] == "名前の車両"
        return d["display_name"]

    assert shown() is None
    r = post(admin, path, {"display_name": "  合成スマホ  "})
    assert r.status_code == 200 and r.json() == {"device_id": did, "display_name": "合成スマホ"}
    assert shown() == "合成スマホ"
    for bad in ({"display_name": " "}, {"display_name": "x" * 81}, {"display_name": "a\nb"}, {}):
        assert post(admin, path, bad).status_code == 422, bad
    assert shown() == "合成スマホ"
    assert post(admin, f"/admin/v1/devices/{did}/revoke", {"confirm_device_id": did}).status_code == 200
    assert post(admin, path, {"display_name": "旧スマホ"}).status_code == 200    # old recordings keep a name
    assert shown() == "旧スマホ"
    assert post(admin, path, {"display_name": None}).status_code == 200 and shown() is None
    assert post(admin, f"/admin/v1/devices/{uuid4()}/display-name",
                {"display_name": "x"}).status_code == 404


def test_unknown_device_revoke(admin):
    did = str(uuid4())
    r = post(admin, f"/admin/v1/devices/{did}/revoke", {"confirm_device_id": did})
    assert r.status_code == 404


# ---------------------------------------------------------------- boundary

ROUTES = [
    ("GET", "/admin/v1/vehicles", None),
    ("GET", f"/admin/v1/vehicles/{uuid4()}", None),
    ("POST", "/admin/v1/vehicles", {"display_name": "x"}),
    ("POST", f"/admin/v1/vehicles/{uuid4()}/display-name", {"display_name": "x"}),
    ("GET", "/admin/v1/devices", None),
    ("POST", f"/admin/v1/devices/{uuid4()}/revoke", {"confirm_device_id": str(uuid4())}),
    ("POST", f"/admin/v1/devices/{uuid4()}/display-name", {"display_name": "x"}),
    ("GET", "/admin/v1/vehicles/removed", None),
    ("POST", f"/admin/v1/vehicles/{uuid4()}/remove", {"confirm_vehicle_id": str(uuid4())}),
    ("POST", f"/admin/v1/vehicles/{uuid4()}/restore", {}),
    ("POST", "/admin/v1/enrollment-codes", {"vehicle_id": str(uuid4())}),
    ("GET", f"/admin/v1/vehicles/{uuid4()}/enrollment-codes", None),
    ("POST", f"/admin/v1/vehicles/{uuid4()}/enrollment-codes/revoke", {}),
]


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_every_route_requires_owner(admin, method, path, body):
    for hdrs, status in ((headers(None), 401), (signed(internal=None), 401),
                         (signed(key="another_web_assertion_key_" + "z" * 32), 401),
                         (headers(KEYS.token("GET", "/admin/v1/me")), 401),     # htm/htu bound
                         (signed(role="viewer"), 403)):
        r = admin.request(method, path, json=body, headers=hdrs)
        assert r.status_code == status, (method, path, r.text)
        assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("method,path,body", [r for r in ROUTES if r[0] == "POST"])
def test_mutations_need_json_and_post(admin, method, path, body):
    r = admin.post(path, content="display_name=x",
                   headers=dict(h(), **{"Content-Type": "application/x-www-form-urlencoded"}))
    assert r.status_code == 415
    if path != "/admin/v1/vehicles":                                 # GET list is read-only
        assert admin.get(path, headers=h()).status_code in (404, 405)  # no state change via GET


def test_no_cors_and_no_docs(admin):
    r = admin.options("/admin/v1/vehicles", headers={"Origin": "https://evil.example",
                                                     "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers
    for path in ("/docs", "/openapi.json", "/redoc"):
        assert admin.get(path).status_code == 404


def test_refused_changes_are_audited_but_auth_failures_are_not(admin):
    with store.connect() as db:
        before = db.execute("SELECT count(*) AS n FROM v1_admin_audit").fetchone()["n"]
    admin.post("/admin/v1/vehicles", json={"display_name": "x"}, headers=headers(None))
    with store.connect() as db:
        assert db.execute("SELECT count(*) AS n FROM v1_admin_audit").fetchone()["n"] == before


def test_audit_rows_are_immutable_and_shape_checked(admin):
    vid = new_vehicle(admin)["vehicle_id"]
    import psycopg
    with pytest.raises(psycopg.Error):
        with store.connect() as db:
            db.execute("UPDATE v1_admin_audit SET result='ok' WHERE target_id=%s", (vid,))
    with pytest.raises(psycopg.Error):
        with store.connect() as db:
            db.execute("DELETE FROM v1_admin_audit WHERE target_id=%s", (vid,))
    with pytest.raises(psycopg.Error):
        with store.connect() as db:
            db.execute("""INSERT INTO v1_admin_audit(subject_sha256,action,target_kind,target_id,result)
                          VALUES (%s,'vehicle.create','vehicle','x','ok code=01234567')""", ("0" * 64,))
    from product_v1.admin_api import audit
    assert audit_rows(vid)[0]["subject_sha256"] == audit.subject_sha256(OWNER_SUB)


def test_audit_module_rejects_unsafe_values():
    from product_v1.admin_api import audit
    from product_v1.principal import Principal
    p = Principal(subject="web:x", roles=frozenset({"admin"}), vehicle_ids=frozenset())
    for args in (("Vehicle.create", "vehicle", None, "ok"), ("vehicle.create", "vehicle", "a b", "ok"),
                 ("vehicle.create", "vehicle", None, "ok:extra"), ("vehicle", "vehicle", None, "ok")):
        with pytest.raises(audit.AuditError):
            audit.record_new(p, *args)
    assert audit.result_for("ENROLLMENT_UNAVAILABLE") == "denied:enrollment_unavailable"
    assert audit.result_for("x", denied=False) == "error:x"


def test_db_unavailable_is_503_without_details(admin, monkeypatch):
    with monkeypatch.context() as m:
        m.setenv("DATABASE_URL", "postgresql://nobody:secretpw@127.0.0.1:1/none")
        r = admin.get("/admin/v1/vehicles", headers=h())
    assert r.status_code == 503 and r.json()["error"]["code"] == "db_unavailable"
    assert "secretpw" not in r.text and "127.0.0.1" not in r.text


def test_refuses_to_start_on_unknown_schema(monkeypatch, tmp_path):
    env_for(monkeypatch)
    monkeypatch.setattr(store, "SCHEMA_VERSION", "9999_future")
    with pytest.raises(RuntimeError):
        with TestClient(create_app()):
            pass
