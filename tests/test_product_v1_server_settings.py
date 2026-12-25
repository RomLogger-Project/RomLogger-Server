"""Settings and AI access edited in the Web Console, through the management API (PG16)."""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from admin_api_keys import OWNER_SUB, env_for, install_signer, signed
from product_v1 import ai_access, server_settings, store
from product_v1.admin_api import audit
from product_v1.admin_api.app import create_app

FLAGS = (server_settings.CLAIM_ENV, server_settings.PLAN_ENV, server_settings.GZIP_ENV,
         server_settings.PUBLIC_URL_ENV)


@pytest.fixture
def admin(monkeypatch):
    env_for(monkeypatch)
    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)
    server_settings._gzip = None
    clear()
    with TestClient(create_app()) as c:
        yield install_signer(c)
    clear()
    server_settings._gzip = None


def clear():
    with store.connect() as db:
        db.execute("DELETE FROM v1_server_settings")


def save(admin, **body):
    return admin.post("/admin/v1/settings", json=body, headers=signed())


def test_defaults_then_change(admin):
    r = admin.get("/admin/v1/settings", headers=signed())
    assert r.status_code == 200 and r.json() == {"values": server_settings.DEFAULTS, "locked": []}
    assert server_settings.delivery_enabled() is False and server_settings.announce_gzip() is True

    r = save(admin, public_url=" https://Car.Example.com/ ", plan_delivery=True, announce_gzip=False,
             ai_clients=["claude"])
    assert r.status_code == 200, r.text
    assert r.json()["values"] == {"public_url": "https://car.example.com", "plan_delivery": True,
                                  "announce_gzip": False, "ai_enabled": True, "ai_clients": ["claude"]}
    assert server_settings.delivery_enabled() is True
    server_settings._gzip = None
    assert server_settings.announce_gzip() is False
    assert save(admin, plan_delivery=False).status_code == 200
    assert server_settings.delivery_enabled() is False


@pytest.mark.parametrize("url, code", [
    ("http://car.example.com", "public_url_needs_https"), ("https://car.example.com/path", "invalid_public_url"),
    ("https://user:pw@car.example.com", "invalid_public_url"), ("car.example.com", "invalid_public_url"),
    ("https://car.example.com:port", "invalid_public_url"), ("https://a b", "invalid_public_url"),
    ("javascript:alert(1)", "invalid_public_url")])
def test_public_url_is_checked(admin, url, code):
    r = save(admin, public_url=url)
    assert r.status_code == 422 and r.json()["error"]["code"] == code
    assert save(admin).json()["values"]["public_url"] == ""


def test_public_url_of_this_computer_and_cleared(admin):
    assert save(admin, public_url="http://localhost:8080").json()["values"]["public_url"] == "http://localhost:8080"
    assert save(admin, public_url="").json()["values"]["public_url"] == ""


def test_other_values_are_checked(admin):
    assert save(admin, ai_clients=["unknown"]).status_code == 422
    assert save(admin, unknown=True).status_code == 422
    assert admin.post("/admin/v1/settings", json={"plan_delivery": True},
                      headers=signed(role="viewer")).status_code == 403


def test_environment_wins_and_cannot_be_changed(admin, monkeypatch):
    assert save(admin, plan_delivery=True).status_code == 200
    monkeypatch.setenv(server_settings.CLAIM_ENV, "false")
    monkeypatch.setenv(server_settings.PLAN_ENV, "false")
    assert server_settings.delivery_enabled() is False
    view = admin.get("/admin/v1/settings", headers=signed()).json()
    assert view["locked"] == ["plan_delivery"] and view["values"]["plan_delivery"] is False
    r = save(admin, plan_delivery=True, announce_gzip=False)
    assert r.status_code == 409 and r.json()["error"]["code"] == "setting_locked"
    assert save(admin).json()["values"]["announce_gzip"] is True      # nothing of the request was saved


def rows(subject):
    return next((a for a in ai_access.list_access() if a["subject"] == subject), None)


def test_ai_access_is_set_exactly_and_audited(admin):
    vehicles = [admin.post("/admin/v1/vehicles", json={"display_name": n}, headers=signed()).json()["vehicle_id"]
                for n in ("AI A", "AI B")]
    subject = f"{ai_access.LOCAL_ISSUER}|{uuid4()}"

    def put(roles, vids, **kw):
        return admin.post("/admin/v1/ai-access", headers=signed(),
                          json={"subject": subject, "roles": roles, "vehicle_ids": vids, **kw})

    r = put(["reader", "planner"], vehicles, label="alice")
    assert r.status_code == 200, r.text
    assert rows(subject) == {"subject": subject, "label": "alice", "disabled": False,
                             "roles": ["planner", "reader"], "vehicle_ids": sorted(vehicles)}
    assert put(["reader"], vehicles[:1]).status_code == 200
    assert rows(subject)["roles"] == ["reader"] and rows(subject)["vehicle_ids"] == vehicles[:1]
    assert put([], []).status_code == 200
    assert rows(subject)["roles"] == [] and rows(subject)["vehicle_ids"] == []
    with store.connect() as db:
        log = db.execute("SELECT actor, action FROM v1_mcp_grant_audit WHERE subject=%s ORDER BY audit_id",
                         (subject,)).fetchall()
    assert [r["action"] for r in log] == ["add_subject", "grant_role", "grant_role", "grant_vehicle", "grant_vehicle",
                                          "revoke_role", "revoke_vehicle", "revoke_role", "revoke_vehicle"]
    assert {r["actor"] for r in log} == {"web:" + audit.subject_sha256(OWNER_SUB)[:16]}


def test_ai_access_refusals_change_nothing(admin):
    subject = f"https://idp.example/x|{uuid4()}"
    for body in ({"roles": ["admin"]}, {"roles": ["planner"]}, {"roles": ["reader"], "vehicle_ids": [str(uuid4())]},
                 {"roles": ["reader"], "subject": "no-separator"}):
        r = admin.post("/admin/v1/ai-access", headers=signed(), json={"subject": subject, "vehicle_ids": [], **body})
        assert r.status_code == 422, body
    assert rows(subject) is None


def test_roles_given_on_the_server_are_kept(admin):
    subject = f"https://idp.example/x|{uuid4()}"
    with store.connect() as db:
        db.execute("INSERT INTO v1_mcp_subjects(subject, disabled_at) VALUES (%s, now())", (subject,))
        db.execute("INSERT INTO v1_mcp_role_grants(subject, role) VALUES (%s,'approver')", (subject,))
    r = admin.post("/admin/v1/ai-access", headers=signed(),
                   json={"subject": subject, "roles": ["reader"], "vehicle_ids": []})
    assert r.status_code == 200
    assert rows(subject)["roles"] == ["approver", "reader"] and rows(subject)["disabled"] is False


def test_owner_permits_a_device_for_remote_changes(admin, monkeypatch):
    with store.connect() as db:
        vid, did = uuid4(), uuid4()
        db.execute("INSERT INTO v1_vehicles(vehicle_id, display_name) VALUES (%s,'x')", (vid,))
        db.execute("INSERT INTO v1_devices(device_id, vehicle_id, token_sha256) VALUES (%s,%s,%s)",
                   (did, vid, uuid4().hex * 2))

    def put(device, allowed):
        return admin.post(f"/admin/v1/devices/{device}/remote-changes", headers=signed(), json={"allowed": allowed})

    def mode():
        with store.connect() as db:
            return db.execute("SELECT plan_delivery_mode FROM v1_devices WHERE device_id=%s", (did,)).fetchone()

    assert put(did, True).status_code == 200 and mode()["plan_delivery_mode"] == "simulated"
    assert put(did, False).status_code == 200 and mode()["plan_delivery_mode"] is None
    assert put(uuid4(), True).status_code == 404
    assert put(did, "yes").status_code == 422


def test_ai_settings_are_fixed_when_mcp_is_configured_by_environment(admin, monkeypatch):
    monkeypatch.setenv("MCP_BASE_URL", "https://mcp.example.test")
    r = admin.get("/admin/v1/settings", headers=signed())
    assert {"ai_enabled", "ai_clients"} <= set(r.json()["locked"])
    r = admin.post("/admin/v1/settings", headers=signed(), json={"ai_enabled": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "setting_locked"
