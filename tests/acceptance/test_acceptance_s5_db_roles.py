"""S5-B: least-privilege runtime roles (product_v1.db_roles) on a disposable PG16 DB.

The owner (the acceptance admin role) migrates and administers; ``api-v1`` runs the
full synthetic device flow and ``product-mcp`` the read model, grant lookup and plan
draft with their own restricted login roles. Every forbidden operation is checked to
fail with ``InsufficientPrivilege``. Role names are unique per test and dropped
afterwards (roles are cluster-wide). Synthetic data only.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import errors, sql

from acc_helpers import provision
from synthetic_client import SyntheticAgent, run_scenario
from test_acceptance_s4_final import cli

REPO = Path(__file__).resolve().parents[2]
CURSOR_SECRET = "acceptance-only-read-cursor-secret-0123456789abcdef"


def with_user(url: str, user: str, password: str) -> str:
    parts = urlsplit(url)
    host = parts.hostname + (f":{parts.port}" if parts.port else "")
    return urlunsplit(parts._replace(netloc=f"{user}:{password}@{host}"))


def roles_cmd(url: str, action: str, app: str, mcp: str, **env_extra) -> subprocess.CompletedProcess:
    env = dict(os.environ, DATABASE_URL=url, **env_extra)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-m", "product_v1.db_roles", action,
                           "--app-role", app, "--mcp-role", mcp],
                          cwd=REPO, env=env, capture_output=True, text=True, timeout=60)


@pytest.fixture
def roles(head_db):
    tag = uuid4().hex[:8]
    app, mcp = f"rl_acc_app_{tag}", f"rl_acc_mcp_{tag}"
    pw = {"ROMLOGGER_APP_DB_PASSWORD": "acc_app_" + uuid4().hex,
          "ROMLOGGER_MCP_DB_PASSWORD": "acc_mcp_" + uuid4().hex}
    # A PoC-style table in the same DB: neither runtime role may touch it.
    with psycopg.connect(head_db) as db:
        db.execute("CREATE TABLE samples (id int PRIMARY KEY, secret text)")
        db.execute("INSERT INTO samples VALUES (1, 'poc')")
    result = roles_cmd(head_db, "apply", app, mcp, **pw)
    assert result.returncode == 0, result.stderr
    assert pw["ROMLOGGER_APP_DB_PASSWORD"] not in result.stdout + result.stderr
    assert pw["ROMLOGGER_MCP_DB_PASSWORD"] not in result.stdout + result.stderr
    state = {"owner": head_db, "app": app, "mcp": mcp, "pw": pw, "dbs": [head_db],
             "app_url": with_user(head_db, app, pw["ROMLOGGER_APP_DB_PASSWORD"]),
             "mcp_url": with_user(head_db, mcp, pw["ROMLOGGER_MCP_DB_PASSWORD"])}
    yield state
    for url in reversed(state["dbs"]):  # every DB holding grants, then the roles
        with psycopg.connect(url, autocommit=True) as db:
            for role in (app, mcp):
                db.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                if url == head_db:
                    db.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def denied(url: str, statement: str, params=()) -> None:
    with psycopg.connect(url) as db:
        with pytest.raises(errors.InsufficientPrivilege):
            db.execute(statement, params)


def test_apply_is_idempotent_and_check_passes(roles):
    again = roles_cmd(roles["owner"], "apply", roles["app"], roles["mcp"], **roles["pw"])
    assert again.returncode == 0, again.stderr
    ok = roles_cmd(roles["owner"], "check", roles["app"], roles["mcp"])
    assert ok.returncode == 0, ok.stdout + ok.stderr
    # Weak/missing passwords are refused before anything changes.
    weak = roles_cmd(roles["owner"], "apply", roles["app"], roles["mcp"],
                     ROMLOGGER_APP_DB_PASSWORD="short", ROMLOGGER_MCP_DB_PASSWORD="short")
    assert weak.returncode != 0 and "short" not in weak.stdout + weak.stderr
    # A runtime role cannot (re)apply the policy.
    self_apply = roles_cmd(roles["app_url"], "apply", roles["app"], roles["mcp"], **roles["pw"])
    assert self_apply.returncode != 0


def test_unclassified_table_fails_closed(roles):
    with psycopg.connect(roles["owner"]) as db:
        db.execute("CREATE TABLE v1_future_table (id int)")
    bad = roles_cmd(roles["owner"], "check", roles["app"], roles["mcp"])
    assert bad.returncode == 1 and "v1_future_table" in bad.stdout
    blocked = roles_cmd(roles["owner"], "apply", roles["app"], roles["mcp"], **roles["pw"])
    assert blocked.returncode == 1 and "v1_future_table" in blocked.stderr
    # Drift (an extra grant) is detected by check.
    with psycopg.connect(roles["owner"]) as db:
        db.execute("DROP TABLE v1_future_table")
        db.execute(sql.SQL("GRANT DELETE ON v1_records TO {}").format(sql.Identifier(roles["app"])))
    drift = roles_cmd(roles["owner"], "check", roles["app"], roles["mcp"])
    assert drift.returncode == 1 and "v1_records" in drift.stdout



@pytest.mark.parametrize("grant, who, needle", [
    ("GRANT SELECT (token_sha256) ON v1_devices TO {mcp}", "mcp", "SELECT(token_sha256) on v1_devices"),
    ("GRANT UPDATE (state) ON v1_tasks TO {app}", "app", "UPDATE(state) on v1_tasks"),
    ("GRANT INSERT (subject) ON v1_mcp_subjects TO {mcp}", "mcp", "INSERT(subject) on v1_mcp_subjects"),
    ("GRANT UPDATE (action) ON v1_command_requests TO {app}", "app", "UPDATE(action) on v1_command_requests"),
    ("GRANT SELECT (secret) ON samples TO {app}", "app", "SELECT(secret) on samples"),
    ("GRANT USAGE ON SEQUENCE v1_mcp_grant_audit_audit_id_seq TO {mcp}", "mcp", "v1_mcp_grant_audit_audit_id_seq"),
])
def test_check_catches_stray_column_and_sequence_grants(roles, grant, who, needle):
    """A per-column (or sequence) grant on a table the policy gives nothing for must not
    pass check; apply removes it again."""
    stmt = grant.format(app=sql.Identifier(roles["app"]).as_string(None),
                        mcp=sql.Identifier(roles["mcp"]).as_string(None))
    with psycopg.connect(roles["owner"]) as db:
        db.execute(stmt)
    drift = roles_cmd(roles["owner"], "check", roles["app"], roles["mcp"])
    assert drift.returncode == 1, drift.stdout
    assert needle in drift.stdout and f"{who}:" in drift.stdout, drift.stdout
    fixed = roles_cmd(roles["owner"], "apply", roles["app"], roles["mcp"], **roles["pw"])
    assert fixed.returncode == 0, fixed.stderr
    assert roles_cmd(roles["owner"], "check", roles["app"], roles["mcp"]).returncode == 0


def test_app_role_runs_device_flow_and_delivery(roles, api, monkeypatch):
    """Ingest, capabilities, reconcile/claim/report through api-v1 as the app role; the
    management CLI (approve/issue) runs as the owner."""
    a = provision(roles["owner"], "A")
    with api(roles["app_url"]) as client:
        agent = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"])
        assert run_scenario(agent, batches=2, per_batch=3)["ok"]

    from product_v1 import measurement as ms
    from product_v1.principal import Principal
    planner = Principal(subject="acceptance|s5", roles=frozenset({"reader", "planner"}),
                        vehicle_ids=frozenset({UUID(a["vehicle_id"])}))
    monkeypatch.setenv("DATABASE_URL", roles["mcp_url"])  # the draft is created by the MCP role
    draft = ms.create_plan_draft(planner, vehicle_id=a["vehicle_id"], purpose="s5 roles",
                                 parameters=[{"parameter_id": "P8", "rate_hz": None}],
                                 base_plan_revision_id=None, expires_in_seconds=3600)
    plan = draft["plan_revision_id"]
    monkeypatch.setenv("DATABASE_URL", roles["owner"])  # operator CLI
    rc, shown = cli("show", "--plan-revision-id", plan)
    assert rc == 0, shown
    assert cli("approve", "--plan-revision-id", plan, "--confirm-hash", shown["confirm_hash"])[0] == 0
    assert cli("simulated-device", "--device-id", a["device_id"], "--on")[0] == 0
    rc, issued = cli("issue", "--plan-revision-id", plan, "--device-id", a["device_id"])
    assert rc == 0, issued

    monkeypatch.setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
    monkeypatch.setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
    with api(roles["app_url"]) as client:
        dev = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"], seed=agent.seed)
        dev.profiles, dev._seq = dict(agent.profiles), agent._seq
        assert dev.send(dev.ecu_records(1)).status_code == 200     # a plan waits for ECU values
        assert dev.reconcile().status_code == 200
        lease = dev.claim().json()
        assert lease["status"] == "leased", lease
        command = issued["command_id"]
        assert dev.report(command, "received").status_code == 200
        assert dev.report(command, "applying").status_code == 200
        assert dev.report(command, "applied_unverified",
                          observed_profile_revision_id=dev.profiles["ecu"]).status_code == 200

    monkeypatch.setenv("DATABASE_URL", roles["mcp_url"])
    stages = ms.get_plan_status(planner, vehicle_id=a["vehicle_id"],
                                plan_revision_id=plan)["commands"][0]["stages"]
    assert stages["application"] == "applied_unverified"


def test_app_role_runs_enrollment_exchange(roles, monkeypatch):
    """#101: the owner CLI issues a pairing code; api-v1 as the app role exchanges it
    (device INSERT + code consume + attempt counting) and the new token ingests."""
    from fastapi.testclient import TestClient
    from product_v1 import enrollment
    from product_v1.api import app

    monkeypatch.setenv(enrollment.SECRET_ENV, "acceptance-only-enrollment-secret-0123456789")
    monkeypatch.delenv("ROMLOGGER_ENROLLMENT_ALLOW_HTTP", raising=False)
    vehicle = uuid4()
    with psycopg.connect(roles["owner"]) as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle, "s5 enrollment synthetic"))
    monkeypatch.setenv("DATABASE_URL", roles["owner"])  # operator CLI
    code = enrollment.issue_code(vehicle)["pairing_code"]

    monkeypatch.setenv("DATABASE_URL", roles["app_url"])  # api-v1 runtime role
    with TestClient(app, base_url="https://testserver") as client:
        assert client.post("/api/agent/v1/enrollment/exchange",
                           json={"code": "00000000" if code != "00000000" else "00000001"}
                           ).status_code == 400
        resp = client.post("/api/agent/v1/enrollment/exchange", json={"code": code})
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["vehicle_id"] == str(vehicle)
        agent = SyntheticAgent(client, body["device_id"], body["vehicle_id"], body["device_token"])
        assert run_scenario(agent, batches=1, per_batch=2)["ok"]
        assert client.post("/api/agent/v1/enrollment/exchange",
                           json={"code": code}).status_code == 400

    monkeypatch.setenv("DATABASE_URL", roles["owner"])
    assert enrollment.vehicle_status(vehicle)["codes"][0]["device_id"] == body["device_id"]
    assert enrollment.reset_rate_limit()["deleted_attempt_rows"] >= 1
    assert roles_cmd(roles["owner"], "check", roles["app"], roles["mcp"]).returncode == 0


def test_app_role_forbidden_operations(roles):
    url, vid = roles["app_url"], str(uuid4())
    for stmt in ("CREATE TABLE v1_evil (id int)",
                 "CREATE TABLE public.evil (id int)",
                 "SELECT * FROM samples",
                 "UPDATE v1_alembic_version SET version_num='x'",
                 "DELETE FROM v1_records",
                 "TRUNCATE v1_values",
                 "ALTER TABLE v1_records ADD COLUMN x int",
                 "SELECT * FROM v1_mcp_subjects",
                 "INSERT INTO v1_mcp_subjects(subject,label) VALUES ('x|y','x')",
                 "UPDATE v1_vehicles SET display_name='x'",
                 "UPDATE v1_devices SET revoked_at=now()",
                 "UPDATE v1_tasks SET state='approved'",
                 "INSERT INTO v1_plan_decisions SELECT * FROM v1_plan_decisions LIMIT 0",
                 "INSERT INTO v1_command_requests SELECT * FROM v1_command_requests LIMIT 0",
                 # UPDATE is column-scoped: only status/lease_until/updated_at etc.
                 "UPDATE v1_command_requests SET device_id=device_id",
                 "UPDATE v1_command_requests SET expires_at=now()",
                 "UPDATE v1_device_status SET vehicle_id=vehicle_id",
                 "UPDATE v1_segments SET run_id=run_id",
                 "UPDATE v1_ingest_clock SET vehicle_id=vehicle_id",
                 # #101: only consume a code / count attempts; never re-bind or prune.
                 "UPDATE v1_enrollment_codes SET vehicle_id=vehicle_id",
                 "UPDATE v1_enrollment_codes SET code_hmac=code_hmac",
                 "UPDATE v1_enrollment_codes SET expires_at=now()",
                 "UPDATE v1_enrollment_codes SET revoked_at=NULL",
                 "INSERT INTO v1_enrollment_codes SELECT * FROM v1_enrollment_codes LIMIT 0",
                 "DELETE FROM v1_enrollment_codes",
                 "DELETE FROM v1_enrollment_attempts",
                 "UPDATE v1_enrollment_attempts SET bucket=bucket",
                 "INSERT INTO v1_logger_definitions SELECT * FROM v1_logger_definitions LIMIT 0",
                 "UPDATE v1_logger_definitions SET ended_at=now()",
                 "DELETE FROM v1_devices"):
        denied(url, stmt)
    denied(url, "INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,'x')", (vid,))


def test_mcp_role_reads_and_cannot_escalate(roles, monkeypatch, api):
    owner, url = roles["owner"], roles["mcp_url"]
    a = provision(owner, "A")
    from product_mcp import admin as admin_mod
    from product_mcp.authz import PgGrantStore, principal_for
    subject = "https://issuer.acceptance.invalid|s5-user"
    for cmd, extra in (("add-subject", {}), ("grant-role", {"role": "reader"}),
                       ("grant-vehicle", {"vehicle": a["vehicle_id"]})):
        args = type("A", (), {"subject": subject, "role": None, "vehicle": None, "label": None,
                              "actor": "acceptance", "cmd": cmd, **extra})
        admin_mod.run(args, owner)  # grants are an owner-side CLI operation

    store = PgGrantStore(url)
    store.ping()
    who = principal_for(store, subject)
    assert who.roles == frozenset({"reader"}) and who.vehicle_ids == {UUID(a["vehicle_id"])}

    from product_v1 import read_model as rm
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("READ_CURSOR_SECRET", CURSOR_SECRET)
    assert [v["vehicle_id"] for v in rm.list_vehicles(who)["vehicles"]] == [a["vehicle_id"]]
    rm.get_vehicle_status(who, vehicle_id=a["vehicle_id"], parameter_ids=["P8"])
    rm.get_drive_report(who, vehicle_id=a["vehicle_id"], include_synthetic=True)
    rm.find_moments(who, vehicle_id=a["vehicle_id"], conditions=[
        {"parameter_id": "P8", "op": ">", "value": 0}], include_synthetic=True)

    # M3.1 #154: the runtime role really can run the direct change.
    from product_v1 import measurement
    from product_v1.measurement import PlanError, approval
    from product_v1.principal import Principal
    ask = lambda w, hz: measurement.request_measurement_change(  # noqa: E731
        w, a["vehicle_id"], "synthetic", [{"parameter_id": "gnss.speed", "rate_hz": hz}])
    with pytest.raises(PlanError) as e:
        ask(who, 1)                                  # reader only
    assert e.value.code == "forbidden"
    planner = Principal(subject, frozenset({"planner"}), who.vehicle_ids)
    monkeypatch.setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
    monkeypatch.setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
    assert ask(planner, 1)["reason"] == "no_permitted_device"
    monkeypatch.setenv("DATABASE_URL", roles["owner"])
    approval.set_device_delivery_mode(
        Principal("cli:t", frozenset({"admin"}), who.vehicle_ids), a["device_id"], True)
    monkeypatch.setenv("DATABASE_URL", url)
    first, second = ask(planner, 1), ask(planner, 2)
    assert first["state"] == second["state"] == "queued"
    assert ask(planner, 2)["state"] == "already_requested"
    st = lambda r: measurement.get_plan_status(planner, a["vehicle_id"], r["plan_revision_id"])  # noqa: E731
    assert (st(first)["outcome"], st(second)["outcome"]) == ("cancelled", "waiting_for_recording")

    # S12 #94: request (mcp role) -> claim/report (app role) -> result (mcp role).
    from product_v1 import display
    show = lambda **kw: display.request_display_change(planner, a["vehicle_id"], **kw)  # noqa: E731
    old, new = show(preset_id="engine"), show(widgets=[{"parameterId": "ecu.boost"}])
    assert new["superseded_request_id"] == old["display_request_id"]
    with api(roles["app_url"]) as client:
        base = {"protocol_version": 1, "device_id": a["device_id"], "vehicle_id": a["vehicle_id"]}
        h = {"Authorization": "Bearer " + a["token"]}
        d = client.post("/api/agent/v1/display/claim", headers=h, json=base).json()["display"]
        assert client.post(f"/api/agent/v1/display/{d['display_request_id']}/reports", headers=h, json={
            **base, "display_request_id": d["display_request_id"], "report_id": str(uuid4()), "state": "failed",
            "result_reason": "display_save_failed", "reported_at": "2026-12-22T00:00:00Z"}).status_code == 200
    monkeypatch.setenv("DATABASE_URL", url)
    assert display.get_display_status(planner, a["vehicle_id"])["request"]["outcome"] == "failed"

    # Recording start: the same split of roles; the mcp role also closes an expired request.
    from product_v1 import recording
    start = lambda: recording.request_recording_start(planner, a["vehicle_id"])  # noqa: E731
    old = start()
    with psycopg.connect(roles["owner"], autocommit=True) as db:
        db.execute("SET session_replication_role=replica")
        db.execute("UPDATE v1_recording_requests SET issued_at=now()-interval '5 min', "
                   "expires_at=now()-interval '1 min'")
    r = start()
    assert r["recording_request_id"] != old["recording_request_id"]
    with api(roles["app_url"]) as client:
        assert client.post("/api/agent/v1/recording/claim", headers=h, json=base).json()["status"] == "offered"
        assert client.post(f"/api/agent/v1/recording/{r['recording_request_id']}/reports", headers=h, json={
            **base, "recording_request_id": r["recording_request_id"], "report_id": str(uuid4()),
            "state": "started", "run_id": str(uuid4()), "reported_at": "2026-12-22T00:00:00Z"}).status_code == 200
    monkeypatch.setenv("DATABASE_URL", url)
    assert recording.get_recording_status(planner, a["vehicle_id"])["request"]["outcome"] == "started"

    for stmt in ("SELECT token_sha256 FROM v1_devices",
                 "SELECT * FROM samples",
                 "SELECT * FROM v1_mcp_grant_audit",
                 "SELECT * FROM v1_reconciliations",
                 "CREATE TABLE v1_evil (id int)",
                 "INSERT INTO v1_mcp_role_grants SELECT * FROM v1_mcp_role_grants LIMIT 0",
                 "UPDATE v1_mcp_subjects SET disabled_at=NULL",
                 "DELETE FROM v1_mcp_vehicle_grants",
                 # M3.1: may record and queue a direct change, but not touch these:
                 "UPDATE v1_devices SET plan_delivery_mode='simulated'",
                 "UPDATE v1_approval_scopes SET revoked_at=NULL",
                 "UPDATE v1_approval_scopes SET expires_at=now()",
                 "UPDATE v1_command_requests SET device_id=device_id",
                 "UPDATE v1_command_requests SET expires_at=now()",
                 "UPDATE v1_plan_decisions SET reason='x'",
                 "DELETE FROM v1_command_requests",
                 "INSERT INTO v1_command_reports SELECT * FROM v1_command_reports LIMIT 0",
                 "INSERT INTO v1_command_resolutions SELECT * FROM v1_command_resolutions LIMIT 0",
                 "INSERT INTO v1_records SELECT * FROM v1_records LIMIT 0",
                 "INSERT INTO v1_latest_values SELECT * FROM v1_latest_values LIMIT 0",
                 "INSERT INTO v1_value_buckets SELECT * FROM v1_value_buckets LIMIT 0",
                 "INSERT INTO v1_segment_summary SELECT * FROM v1_segment_summary LIMIT 0",
                 "UPDATE v1_vehicles SET display_name='x'",
                 "UPDATE v1_display_requests SET preset='{}'",
                 "DELETE FROM v1_display_requests",
                 "INSERT INTO v1_display_reports SELECT * FROM v1_display_reports LIMIT 0",
                 "UPDATE v1_recording_requests SET expires_at=now()",
                 "DELETE FROM v1_recording_requests",
                 "INSERT INTO v1_recording_reports SELECT * FROM v1_recording_reports LIMIT 0",
                 "SELECT sha256 FROM v1_logger_definitions",
                 "DELETE FROM v1_measurement_plans",
                 "SELECT * FROM v1_enrollment_codes",
                 "SELECT * FROM v1_enrollment_attempts"):
        denied(url, stmt)


def test_restore_then_reapply_roles(roles, disposable, api, tmp_path):
    """Backup without owner/privileges → restore into an empty DB → db_roles apply → the
    app role serves the restored data (the runbook's recovery path; roles are cluster-wide
    and are recreated by apply, not by the dump)."""
    import disposable_pg as dpg

    a = provision(roles["owner"], "R")
    with api(roles["app_url"]) as client:
        agent = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"])
        assert run_scenario(agent, batches=1, per_batch=3)["ok"]
    dump = tmp_path / "roles.dump"
    assert dpg.backup(roles["owner"], dump).returncode == 0
    restored = disposable("roles_restore")
    roles["dbs"].append(restored)
    result = dpg.restore(restored, dump)
    assert result.returncode == 0, result.stderr
    assert dpg.data_digest(restored) == dpg.data_digest(roles["owner"])
    applied = roles_cmd(restored, "apply", roles["app"], roles["mcp"], **roles["pw"])
    assert applied.returncode == 0, applied.stderr
    assert roles_cmd(restored, "check", roles["app"], roles["mcp"]).returncode == 0
    restored_app = with_user(restored, roles["app"], roles["pw"]["ROMLOGGER_APP_DB_PASSWORD"])
    with api(restored_app) as client:
        again = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"], seed=agent.seed)
        again.profiles = dict(agent.profiles)
        replay = again.send(again.ecu_records(3, rpm0=800.0))
        assert replay.status_code == 200 and replay.json()["duplicate_count"] == 3, replay.text


def test_passwords_never_reach_the_server_as_plaintext(roles):
    """apply sends SCRAM verifiers only; nothing a statement log could record contains
    the plaintext, and the stored secret is a SCRAM-SHA-256 verifier."""
    from product_v1 import db_roles

    seen: list[str] = []

    class Recorder:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, query, params=None):
            text = query.as_string(self.conn) if hasattr(query, "as_string") else str(query)
            seen.append(text + " " + repr(params))
            return self.conn.execute(query, params)

    env = roles["pw"]
    with psycopg.connect(roles["owner"]) as conn:
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            db_roles.apply(Recorder(conn), roles["app"], roles["mcp"])
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    blob = "\n".join(seen)
    assert "PASSWORD 'SCRAM-SHA-256$4096:" in blob
    for pw in env.values():
        assert pw not in blob
    with psycopg.connect(roles["owner"]) as db:
        stored = db.execute("SELECT rolpassword FROM pg_authid WHERE rolname=%s",
                            (roles["app"],)).fetchone()[0]
    assert stored.startswith("SCRAM-SHA-256$4096:")
    with psycopg.connect(roles["app_url"]) as db:  # the verifier accepts the real password
        assert db.execute("SELECT current_user").fetchone()[0] == roles["app"]
