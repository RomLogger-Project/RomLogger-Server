"""W3/W4 (#129/#128): the optional ``romlogger_admin`` role on a disposable PG16 DB.

The management API runs as the restricted admin role (vehicles, pairing codes, device
revocation, audit, and the measurement-plan approval path W4-A builds on), api-v1 as the
app role exchanges the code and ingests. Every forbidden statement for the admin role
must fail with InsufficientPrivilege. Role names are unique per test and dropped
afterwards. Synthetic values only.
"""
from __future__ import annotations

import os
import subprocess
import sys
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import errors, sql

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))  # admin_api_keys

from acc_helpers import provision  # noqa: E402
from synthetic_client import SyntheticAgent, run_scenario  # noqa: E402
from test_acceptance_s5_db_roles import REPO, roles_cmd, with_user  # noqa: E402

ENROLL_SECRET = "acceptance-only-enrollment-secret-0123456789"


@pytest.fixture
def roles3(head_db):
    tag = uuid4().hex[:8]
    names = {"app": f"rl_acc_app_{tag}", "mcp": f"rl_acc_mcp_{tag}", "admin": f"rl_acc_adm_{tag}"}
    pw = {"ROMLOGGER_APP_DB_PASSWORD": "acc_app_" + uuid4().hex,
          "ROMLOGGER_MCP_DB_PASSWORD": "acc_mcp_" + uuid4().hex,
          "ROMLOGGER_ADMIN_DB_PASSWORD": "acc_adm_" + uuid4().hex}
    with psycopg.connect(head_db) as db:
        db.execute("CREATE TABLE samples (id int PRIMARY KEY, secret text)")
    r = run(head_db, "apply", names, **pw)
    assert r.returncode == 0, r.stderr
    assert all(v not in r.stdout + r.stderr for v in pw.values())
    state = {"owner": head_db, "names": names, "pw": pw,
             "app_url": with_user(head_db, names["app"], pw["ROMLOGGER_APP_DB_PASSWORD"]),
             "admin_url": with_user(head_db, names["admin"], pw["ROMLOGGER_ADMIN_DB_PASSWORD"])}
    yield state
    with psycopg.connect(head_db, autocommit=True) as db:
        for role in names.values():
            db.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            db.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


def run(url, action, names, admin=True, **env):
    e = dict(os.environ, DATABASE_URL=url, **env)
    e["PYTHONPATH"] = str(REPO) + os.pathsep + e.get("PYTHONPATH", "")
    if not env.get("ROMLOGGER_ADMIN_DB_PASSWORD"):
        e.pop("ROMLOGGER_ADMIN_DB_PASSWORD", None)
    cmd = [sys.executable, "-m", "product_v1.db_roles", action,
           "--app-role", names["app"], "--mcp-role", names["mcp"]]
    if admin:
        cmd += ["--admin-role", names["admin"]]
    return subprocess.run(cmd, cwd=REPO, env=e, capture_output=True, text=True, timeout=60)


def denied(url, statement, params=()):
    with psycopg.connect(url) as db:
        with pytest.raises(errors.InsufficientPrivilege):
            db.execute(statement, params)


def test_admin_role_policy_lifecycle(roles3):
    owner, names, pw = roles3["owner"], roles3["names"], roles3["pw"]
    ok = run(owner, "check", names)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert '"admin_role": "checked"' in ok.stdout
    # Re-apply without the admin password keeps the role and its password working.
    app_mcp = {k: v for k, v in pw.items() if k != "ROMLOGGER_ADMIN_DB_PASSWORD"}
    again = run(owner, "apply", names, **app_mcp)
    assert again.returncode == 0, again.stderr
    with psycopg.connect(roles3["admin_url"]) as db:
        db.execute("SELECT 1 FROM v1_vehicles LIMIT 1")
    # Drift on the admin role (a token hash column) is caught and repaired.
    with psycopg.connect(owner) as db:
        db.execute(sql.SQL("GRANT SELECT (token_sha256) ON v1_devices TO {}").format(
            sql.Identifier(names["admin"])))
    drift = run(owner, "check", names)
    assert drift.returncode == 1 and "admin: extra column privilege SELECT(token_sha256)" in drift.stdout
    assert run(owner, "apply", names, **pw).returncode == 0
    assert run(owner, "check", names).returncode == 0
    # Deployments without the admin role: absent role is not a problem.
    other = dict(names, admin="rl_acc_adm_absent_" + uuid4().hex[:6])
    absent = run(owner, "check", other)
    assert absent.returncode == 0 and '"admin_role": "absent"' in absent.stdout
    # The existing two-role CLI (production Compose) is unchanged.
    assert roles_cmd(owner, "check", names["app"], names["mcp"]).returncode == 0


def test_admin_api_as_admin_role_pairing_ingest_revoke(roles3, monkeypatch, tmp_path):
    from admin_api_keys import env_for, install_signer, signed
    from product_v1 import enrollment
    from product_v1.admin_api.app import create_app
    from product_v1.api import app as agent_app

    env_for(monkeypatch)
    monkeypatch.setenv(enrollment.SECRET_ENV, ENROLL_SECRET)
    monkeypatch.delenv("ROMLOGGER_ENROLLMENT_ALLOW_HTTP", raising=False)
    h = signed  # per-request Web assertion (W6-C)

    monkeypatch.setenv("DATABASE_URL", roles3["admin_url"])
    with install_signer(TestClient(create_app())) as admin:
        v = admin.post("/admin/v1/vehicles", json={"display_name": "W3 受入 合成車両"}, headers=h())
        assert v.status_code == 201, v.text
        vid = v.json()["vehicle_id"]
        r = admin.post(f"/admin/v1/vehicles/{vid}/display-name",
                       json={"display_name": "W3 受入 改名"}, headers=h())
        assert r.status_code == 200, r.text
        issued = admin.post("/admin/v1/enrollment-codes", json={"vehicle_id": vid}, headers=h())
        assert issued.status_code == 201, issued.text
        code = issued.json()["pairing_code"]

    monkeypatch.setenv("DATABASE_URL", roles3["app_url"])
    with TestClient(agent_app, base_url="https://testserver") as client:
        ex = client.post("/api/agent/v1/enrollment/exchange", json={"code": code})
        assert ex.status_code == 201, ex.text
        body = ex.json()
        agent = SyntheticAgent(client, body["device_id"], body["vehicle_id"], body["device_token"])
        assert run_scenario(agent, batches=1, per_batch=2)["ok"]

    monkeypatch.setenv("DATABASE_URL", roles3["admin_url"])
    with install_signer(TestClient(create_app())) as admin:
        listed = admin.get(f"/admin/v1/devices?vehicle_id={vid}", headers=h())
        assert listed.status_code == 200, listed.text
        assert [d["device_id"] for d in listed.json()["devices"]] == [body["device_id"]]
        assert admin.get(f"/admin/v1/vehicles/{vid}", headers=h()).json()["last_received_at"]
        codes = admin.get(f"/admin/v1/vehicles/{vid}/enrollment-codes", headers=h()).json()
        assert codes["codes"][0]["state"] == "consumed"
        did = body["device_id"]
        r = admin.post(f"/admin/v1/devices/{did}/display-name", json={"display_name": "合成端末"},
                       headers=h())
        assert r.status_code == 200, r.text
        r = admin.post(f"/admin/v1/devices/{did}/revoke", json={"confirm_device_id": did}, headers=h())
        assert r.status_code == 200, r.text
        second = admin.post("/admin/v1/enrollment-codes", json={"vehicle_id": vid}, headers=h())
        assert second.status_code == 201
        assert admin.post(f"/admin/v1/vehicles/{vid}/enrollment-codes/revoke", json={},
                          headers=h()).json()["revoked_codes"] == 1
        r = admin.post(f"/admin/v1/vehicles/{vid}/remove", json={"confirm_vehicle_id": vid}, headers=h())
        assert r.status_code == 200, r.text
        removed = admin.get("/admin/v1/vehicles/removed", headers=h()).json()["vehicles"]
        assert [v["vehicle_id"] for v in removed] == [vid]
        r = admin.post(f"/admin/v1/vehicles/{vid}/restore", json={}, headers=h())
        assert r.status_code == 200, r.text

    monkeypatch.setenv("DATABASE_URL", roles3["app_url"])
    with TestClient(agent_app, base_url="https://testserver") as client:
        assert client.get("/api/agent/v1/telemetry/recent",
                          headers={"Authorization": "Bearer " + body["device_token"]}).status_code == 401
        assert client.post("/api/agent/v1/enrollment/exchange",
                           json={"code": second.json()["pairing_code"]}).status_code == 400

    with psycopg.connect(roles3["owner"]) as db:
        actions = [r[0] for r in db.execute(
            "SELECT action FROM v1_admin_audit ORDER BY at, audit_id").fetchall()]
    assert actions == ["vehicle.create", "vehicle.rename", "enrollment_code.issue",
                       "device.rename", "device.revoke",
                       "enrollment_code.issue", "enrollment_code.revoke_pending",
                       "vehicle.remove", "vehicle.restore"]
    assert run(roles3["owner"], "check", roles3["names"]).returncode == 0


def test_admin_role_runs_plan_approval_path(roles3, monkeypatch):
    """The grants W4-A needs: draft → approve → simulated issue → revoke, and reject."""
    from product_v1 import measurement as ms
    from product_v1.measurement import approval
    from product_v1.principal import Principal

    a = provision(roles3["owner"], "A")
    monkeypatch.setenv("DATABASE_URL", roles3["app_url"])
    from product_v1.api import app as agent_app
    with TestClient(agent_app) as client:
        agent = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"])
        assert run_scenario(agent, batches=1, per_batch=2)["ok"]
    owner = Principal(subject="web:acceptance", roles=frozenset({"reader", "planner", "approver", "admin"}),
                      vehicle_ids=frozenset({UUID(a["vehicle_id"])}))
    monkeypatch.setenv("DATABASE_URL", roles3["admin_url"])  # the owner permits a device in the Web Console
    approval.set_device_delivery_mode(owner, a["device_id"], True)
    # S12 #94: request, supersede, list and cancel a display as the admin role.
    from product_v1 import display
    with monkeypatch.context() as mp:
        mp.setenv("DATABASE_URL", roles3["admin_url"])
        for flag in ("ROMLOGGER_ENABLE_COMMAND_CLAIM", "ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"):
            mp.setenv(flag, "true")
        assert display.request_display_change(owner, a["vehicle_id"], "engine")["accepted"]
        r = display.request_display_change(owner, a["vehicle_id"], widgets=[{"parameterId": "ecu.boost"}])
        display.cancel_display_request(owner, a["vehicle_id"], r["display_request_id"])
        assert [x["outcome"] for x in display.list_display_requests(owner, a["vehicle_id"])["requests"]] == [
            "cancelled", "superseded"]

    monkeypatch.setenv("DATABASE_URL", roles3["admin_url"])
    params = [{"parameter_id": "P8", "rate_hz": None}]
    draft = ms.create_plan_draft(owner, vehicle_id=a["vehicle_id"], purpose="w3 admin role",
                                 parameters=params, base_plan_revision_id=None,
                                 expires_in_seconds=3600)
    pid = draft["plan_revision_id"]
    shown = approval.show_plan(owner, pid)
    assert approval.approve_plan(owner, pid, shown["confirm_hash"])["state"] == "approved"
    cmd = approval.issue_apply_command(owner, pid, a["device_id"])
    assert cmd["status"] == "queued"
    assert approval.revoke_approval(owner, pid)["cancelled_command_ids"] == [cmd["command_id"]]
    other = ms.create_plan_draft(owner, vehicle_id=a["vehicle_id"], purpose="w3 reject",
                                 parameters=params, base_plan_revision_id=None,
                                 expires_in_seconds=3600)
    assert approval.reject_plan(owner, other["plan_revision_id"])["state"] == "rejected"
    assert ms.get_plan_status(owner, a["vehicle_id"], pid)["state"] == "revoked"
    approval.set_device_delivery_mode(owner, a["device_id"], False)
    monkeypatch.setenv("DATABASE_URL", roles3["app_url"])  # the public API can never permit a device
    with pytest.raises(errors.InsufficientPrivilege):
        approval.set_device_delivery_mode(owner, a["device_id"], True)


def test_logger_definition_with_restricted_roles(roles3, monkeypatch):
    """0012: the admin role registers/replaces/removes, the app role only delivers."""
    from product_v1 import logger_definition as definitions
    from product_v1.api import app as agent_app

    a = provision(roles3["owner"], "XML")
    vid, first, second = UUID(a["vehicle_id"]), b"<logger version='1'/>", b"<logger version='2'/>"
    monkeypatch.setenv("DATABASE_URL", roles3["admin_url"])
    old = definitions.register(vid, "a.xml", first)
    new = definitions.register(vid, "b.xml", second)
    assert definitions.register(vid, "b.xml", second)["status"] == "already_registered"
    assert definitions.overview(vid)["devices"][0]["state"] == "unknown"

    root, h = "/api/agent/v1/logger-definition", {"Authorization": "Bearer " + a["token"]}
    body = {"protocol_version": 1, "device_id": a["device_id"], "vehicle_id": a["vehicle_id"]}
    monkeypatch.setenv("DATABASE_URL", roles3["app_url"])
    with TestClient(agent_app) as client:
        shown = client.post(f"{root}/check", headers=h, json=body).json()
        assert shown["definition"]["sha256"] == new["sha256"]
        assert client.get(f"{root}/{new['sha256']}/content", headers=h).content == second
        assert client.get(f"{root}/{old['sha256']}/content", headers=h).status_code == 404

    monkeypatch.setenv("DATABASE_URL", roles3["admin_url"])
    assert definitions.remove(vid, new["sha256"])["status"] == "removed"


def test_admin_role_forbidden_operations(roles3):
    url = roles3["admin_url"]
    for stmt in ("SELECT token_sha256 FROM v1_devices",
                 "SELECT * FROM v1_devices",
                 "SELECT code_hmac FROM v1_enrollment_codes",
                 "SELECT * FROM v1_enrollment_codes",
                 "SELECT * FROM v1_admin_audit",
                 "UPDATE v1_admin_audit SET result='ok'",
                 "DELETE FROM v1_admin_audit",
                 "TRUNCATE v1_admin_audit",
                 "SELECT * FROM samples",
                 "SELECT * FROM v1_mcp_grant_audit",
                 "DELETE FROM v1_mcp_grant_audit",
                 "DELETE FROM v1_mcp_subjects",
                 "UPDATE v1_mcp_subjects SET subject=subject",
                 "UPDATE v1_mcp_role_grants SET role=role",
                 "DELETE FROM v1_server_settings",
                 "SELECT * FROM v1_reconciliations",
                 "SELECT * FROM v1_ingest_clock",
                 "CREATE TABLE v1_evil (id int)",
                 "ALTER TABLE v1_vehicles ADD COLUMN x int",
                 "DELETE FROM v1_vehicles",
                 "DELETE FROM v1_devices",
                 "DELETE FROM v1_records",
                 "INSERT INTO v1_records SELECT * FROM v1_records LIMIT 0",
                 "INSERT INTO v1_values SELECT * FROM v1_values LIMIT 0",
                 "UPDATE v1_vehicles SET vehicle_id=vehicle_id",
                 "UPDATE v1_devices SET token_sha256=token_sha256",
                 "UPDATE v1_devices SET vehicle_id=vehicle_id",
                 "INSERT INTO v1_devices SELECT * FROM v1_devices LIMIT 0",
                 "UPDATE v1_enrollment_codes SET consumed_at=now()",
                 "UPDATE v1_enrollment_codes SET vehicle_id=vehicle_id",
                 "UPDATE v1_enrollment_codes SET expires_at=now()",
                 "DELETE FROM v1_enrollment_codes",
                 "INSERT INTO v1_enrollment_attempts(bucket,slot,attempts) VALUES ('x',now(),1)",
                 "UPDATE v1_enrollment_attempts SET attempts=0",
                 "UPDATE v1_command_requests SET device_id=device_id",
                 "UPDATE v1_plan_revisions SET plan_payload=plan_payload",
                 "SELECT content FROM v1_logger_definitions",
                 "UPDATE v1_logger_definitions SET file_label=file_label",
                 "DELETE FROM v1_logger_definitions",
                 "DELETE FROM v1_plan_decisions"):
        denied(url, stmt)
