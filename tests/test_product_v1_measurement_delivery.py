"""#71 S3-C: mock-client delivery of an approved measurement plan (synthetic PG16 only).

capability -> draft -> explicit approval -> issue -> claim -> apply (mock) ->
observations -> report -> status. Plus negative paths: unapproved, expired,
other device, revoked, superseded, re-delivery, restart, failure.
No real vehicle, ECU or Android device is involved.
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from product_v1 import commands, measurement, store
from product_v1.api import app
from product_v1.measurement import approval
from product_v1.principal import Principal

URL = "/api/agent/v1"
UTC = timezone.utc
CONTRACT = json.loads((Path(__file__).resolve().parents[1] /
                       "docs/interfaces/agent_api_v1.openapi.json").read_text(encoding="utf-8"))


def assert_lease_schema(command):
    schema = {"$ref": "#/components/schemas/CommandLease", "components": CONTRACT["components"]}
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(command)


class MockDevice:
    """Synthetic client speaking only the public Agent API v1."""

    def __init__(self, client, vehicle, device, token):
        self.c, self.vehicle, self.device = client, str(vehicle), str(device)
        self.h = {"Authorization": "Bearer " + token}
        self.rev = 0
        self.current_plan = None
        self.run = None

    def body(self, **kw):
        return {"protocol_version": 1, "device_id": self.device, "vehicle_id": self.vehicle, **kw}

    def capabilities(self, params):
        sid = str(uuid4())
        r = self.c.put(f"{URL}/capability-snapshots/{sid}", headers=self.h, json=self.body(
            logger_version="synthetic-logger", definition_fingerprint="synthetic-def",
            observed_at=datetime.now(UTC).isoformat(),
            parameters=[{"parameter_id": p, "name": "Synthetic " + p, "unit": "u",
                         "availability": a} for p, a in params]))
        assert r.status_code == 201, r.text
        return sid

    def start(self):
        """Record ECU values: a plan is only handed out while they arrive."""
        self.run = str(uuid4())
        self.send(self.profile(["P8"]), ["P8"], run=self.run)

    def reconcile(self, **kw):
        self.rev += 1
        kw = {"current_run_id": self.run, **kw} if self.run else kw
        r = self.c.post(f"{URL}/reconcile", headers=self.h, json=self.body(
            reported_at=datetime.now(UTC).isoformat(),
            client_state_revision=f"mock-{self.rev}", **kw))
        assert r.status_code == 200, r.text
        return r.json()

    def claim(self):
        r = self.c.post(f"{URL}/commands/claim", headers=self.h, json=self.body(
            current_plan_revision_id=self.current_plan,
            client_state_revision=f"mock-{self.rev}"))
        assert r.status_code == 200, r.text
        return r.json()

    def report(self, command_id, state, **kw):
        return self.c.post(f"{URL}/commands/{command_id}/report", headers=self.h,
                           json=self.body(command_id=command_id, report_id=str(uuid4()),
                                          state=state, reported_at=datetime.now(UTC).isoformat(),
                                          **kw))

    def apply(self, plan):
        """Mock application: register a profile exactly matching the plan's ECU items."""
        pid = str(uuid4())
        ecu = [p for p in plan["parameters"] if p["sensor_kind"] == "ecu"]
        r = self.c.put(f"{URL}/profile-revisions/{pid}", headers=self.h, json=self.body(
            profile_revision_id=pid, logger_definition_fingerprint="synthetic-def",
            parameters=[{"parameter_id": p["parameter_id"], "name": p["name"],
                         "unit": p["unit"]} for p in ecu]))
        assert r.status_code == 201, r.text
        return pid

    def profile(self, param_ids):
        """Register a plain profile (e.g. the configuration in use before a plan)."""
        pid = str(uuid4())
        r = self.c.put(f"{URL}/profile-revisions/{pid}", headers=self.h, json=self.body(
            profile_revision_id=pid, logger_definition_fingerprint="synthetic-def",
            parameters=[{"parameter_id": p, "name": "Synthetic " + p, "unit": "u"}
                        for p in param_ids]))
        assert r.status_code == 201, r.text
        return pid

    def send(self, profile_id, param_ids, captured_at=None, run=None):
        rec = {"kind": "observation", "record_id": str(uuid4()), "segment_id": str(uuid4()),
               "sequence": 0, "captured_at": (captured_at or datetime.now(UTC)).isoformat(),
               "source_kind": "synthetic", "profile_revision_id": profile_id,
               "values": [{"parameter_id": p, "value": 1.0} for p in param_ids]}
        r = self.c.post(f"{URL}/telemetry/batches", headers=self.h, json=self.body(
            batch_id=str(uuid4()), run_id=run or str(uuid4()), records=[rec]))
        assert r.status_code == 200, r.text


def make_device(client, vehicle):
    device, token = uuid4(), "synthetic_s3c_" + uuid4().hex
    with store.connect() as db:
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device, vehicle, hashlib.sha256(token.encode()).hexdigest()))
    dev = MockDevice(client, vehicle, device, token)
    dev.start()
    return dev


@pytest.fixture
def env(monkeypatch):
    store.require_schema()
    vehicle = uuid4()
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle, "Synthetic vehicle S3C delivery"))
    with TestClient(app) as client:
        dev = make_device(client, vehicle)
        dev.capabilities([("P8", "verified_readable"), ("P13", "verified_readable"),
                          ("P9", "possibly_supported")])
        who = lambda *r: Principal("test|" + uuid4().hex, frozenset(r), frozenset({vehicle}))
        approval.set_device_delivery_mode(who("admin"), dev.device, True)
        monkeypatch.setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
        monkeypatch.setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
        yield {"client": client, "vehicle": vehicle, "dev": dev, "who": who,
               "monkeypatch": monkeypatch}


def approved_plan(env, params=("P8", "P13"), issue_to=None, **kw):
    d = measurement.create_plan_draft(env["who"]("planner"), env["vehicle"], "synthetic run",
                                      [{"parameter_id": p, "rate_hz": 2} for p in params],
                                      kw.pop("base", None), 3600)
    approval.approve_plan(env["who"]("approver"), d["plan_revision_id"], d["content_hash"][:12],
                          **kw)
    cmd = None
    if issue_to is not None:
        cmd = approval.issue_apply_command(env["who"]("approver"), d["plan_revision_id"],
                                           issue_to.device)
    return d, cmd


def status(env, d):
    return measurement.get_plan_status(env["who"]("reader"), env["vehicle"],
                                       d["plan_revision_id"])


def test_full_cycle_capability_to_verified_and_observed(env):
    dev = env["dev"]
    listed = measurement.list_plannable_parameters(env["who"]("reader"), env["vehicle"])
    assert {"P8", "P13"} <= {p["parameter_id"] for p in listed["parameters"] if p["verified"]}
    d, cmd = approved_plan(env, issue_to=dev)
    assert dev.reconcile()["status"] == "aligned"
    got = dev.claim()
    assert got["status"] == "leased"
    lease = got["command"]
    assert_lease_schema(lease)
    assert lease["command_id"] == cmd["command_id"] and lease["action"] == "apply_measurement_plan"
    assert lease["plan_revision_id"] == d["plan_revision_id"]
    plan = lease["measurement_plan"]
    assert plan["content_hash"] == d["content_hash"]
    assert [p["parameter_id"] for p in plan["parameters"]] == ["P8", "P13"]
    assert dev.claim()["command"]["command_id"] == cmd["command_id"]  # same op on re-claim
    st = status(env, d)["commands"][0]
    assert st["stages"]["delivery"] == "leased" and st["stages"]["application"] == "not_started"
    cid = cmd["command_id"]
    assert dev.report(cid, "received").status_code == 200
    assert dev.report(cid, "applying").status_code == 200
    # Applied report must name a registered profile of THIS device.
    r = dev.report(cid, "applied_unverified")
    assert r.status_code == 422 and r.json()["error"]["code"] == "OBSERVED_PROFILE_REQUIRED"
    r = dev.report(cid, "applied_unverified", observed_profile_revision_id=str(uuid4()))
    assert r.status_code == 422 and r.json()["error"]["code"] == "UNKNOWN_PROFILE_REVISION"
    prof = dev.apply(plan)
    assert dev.report(cid, "applied_unverified",
                      observed_profile_revision_id=prof).status_code == 200
    q = status(env, d)["commands"][0]["stages"]["quality"]
    assert q["state"] == "awaiting_observations" and q["missing_parameter_ids"] == ["P8", "P13"]
    dev.send(prof, ["P8", "P13"])
    q = status(env, d)["commands"][0]["stages"]["quality"]
    assert q["state"] == "observed" and q["missing_parameter_ids"] == []
    assert dev.report(cid, "verified", observed_profile_revision_id=prof).status_code == 200
    dev.current_plan = d["plan_revision_id"]
    s = status(env, d)
    assert s["state"] == "approved"
    stages = s["commands"][0]["stages"]
    assert stages == {"accepted": "approved", "delivery": "delivered",
                      "application": "verified", "quality": stages["quality"]}
    assert dev.reconcile(last_command_id=cid)["status"] == "aligned"
    assert dev.claim()["status"] == "none"


def test_gates_flags_simulated_device_and_unapproved(env):
    dev = env["dev"]
    d = measurement.create_plan_draft(env["who"]("planner"), env["vehicle"], "unapproved",
                                      [{"parameter_id": "P8", "rate_hz": None}], None, 3600)
    dev.reconcile()
    assert dev.claim()["status"] == "none"  # draft only: nothing to deliver
    _, cmd = approved_plan(env, issue_to=dev)
    env["monkeypatch"].delenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY")
    assert dev.claim()["status"] == "none"
    env["monkeypatch"].setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
    approval.set_device_delivery_mode(env["who"]("admin"), dev.device, False)
    assert dev.claim()["status"] == "none"   # real (non-simulated) device: never
    env["monkeypatch"].delenv("ROMLOGGER_ENABLE_COMMAND_CLAIM")
    approval.set_device_delivery_mode(env["who"]("admin"), dev.device, True)
    assert dev.claim()["status"] == "none"
    env["monkeypatch"].setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
    assert dev.claim()["command"]["command_id"] == cmd["command_id"]
    assert commands.DELIVERABLE_ACTIONS == ("suspend_ai_changes",)
    # DB rejects any delivery mode other than simulated.
    with pytest.raises(Exception), store.connect() as db:
        db.execute("UPDATE v1_devices SET plan_delivery_mode='production' WHERE device_id=%s",
                   (dev.device,))
    assert d["approval"]["state"] == "pending"


def test_command_without_plan_approval_is_never_delivered(env):
    """A raw apply row (no human decision) cannot be delivered even when gated on."""
    dev = env["dev"]
    d = measurement.create_plan_draft(env["who"]("planner"), env["vehicle"], "forged",
                                      [{"parameter_id": "P8", "rate_hz": None}], None, 3600)
    now = datetime.now(UTC)
    with store.connect() as db:
        db.execute("UPDATE v1_tasks SET state='active' WHERE task_id=%s", (d["task_id"],))
        scope = uuid4()
        db.execute("""INSERT INTO v1_approval_scopes(approval_scope_id,task_id,vehicle_id,
            approved_by,allowed_actions,starts_at,expires_at) VALUES (%s,%s,%s,'forged',%s,%s,%s)""",
                   (scope, d["task_id"], env["vehicle"], ["apply_measurement_plan"],
                    now - timedelta(minutes=1), now + timedelta(minutes=10)))
        db.execute("""INSERT INTO v1_command_requests(command_id,vehicle_id,device_id,task_id,
            plan_revision_id,approval_scope_id,action,issued_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,'apply_measurement_plan',%s,%s)""",
                   (uuid4(), env["vehicle"], dev.device, d["task_id"], d["plan_revision_id"],
                    scope, now - timedelta(seconds=5), now + timedelta(minutes=5)))
    dev.reconcile()
    assert dev.claim()["status"] == "none"


def test_other_device_expired_and_revoked(env):
    dev = env["dev"]
    other = make_device(env["client"], env["vehicle"])
    approval.set_device_delivery_mode(env["who"]("admin"), other.device, True)
    d, cmd = approved_plan(env, issue_to=dev)
    other.reconcile()
    assert other.claim()["status"] == "none"       # issued to dev only
    dev.reconcile()
    assert dev.claim()["status"] == "leased"
    approval.revoke_approval(env["who"]("approver"), d["plan_revision_id"], "synthetic")
    assert dev.claim()["status"] == "none"
    with store.connect() as db:
        assert db.execute("SELECT status FROM v1_command_requests WHERE command_id=%s",
                          (cmd["command_id"],)).fetchone()["status"] == "unknown"
    # No automatic replay; reconcile asks for adjudication.
    assert dev.reconcile()["status"] == "action_required"
    # Late authoritative report may still resolve it.
    assert dev.report(cmd["command_id"], "failed", result_reason="synthetic").status_code == 200
    d2, cmd2 = approved_plan(env, issue_to=dev)
    with store.connect() as db:
        db.execute("""UPDATE v1_command_requests SET issued_at=now()-interval '2 minutes',
            expires_at=now()-interval '1 second' WHERE command_id=%s""", (cmd2["command_id"],))
    dev.reconcile()
    assert dev.claim()["status"] == "none"         # expired command never delivered


def test_superseded_plan_lease_becomes_unknown_and_new_plan_delivers(env):
    dev = env["dev"]
    old, cmd_old = approved_plan(env, issue_to=dev)
    dev.reconcile()
    assert dev.claim()["command"]["command_id"] == cmd_old["command_id"]
    new, _ = approved_plan(env, params=("P8",), base=old["plan_revision_id"])
    assert status(env, old)["state"] == "superseded"
    assert dev.claim()["status"] == "none"
    with store.connect() as db:
        assert db.execute("SELECT status FROM v1_command_requests WHERE command_id=%s",
                          (cmd_old["command_id"],)).fetchone()["status"] == "unknown"
    # The outstanding unknown blocks new delivery until resolved (no double execution).
    cmd_new = approval.issue_apply_command(env["who"]("approver"), new["plan_revision_id"],
                                           dev.device)
    assert dev.claim()["status"] == "none"
    assert dev.report(cmd_old["command_id"], "rejected",
                      result_reason="superseded before start").status_code == 200
    dev.reconcile()
    got = dev.claim()
    assert got["command"]["command_id"] == cmd_new["command_id"]
    assert got["command"]["measurement_plan"]["plan_revision_id"] == new["plan_revision_id"]


def test_restart_redelivery_and_failure_keep_old_settings(env):
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    dev.reconcile()
    cid = dev.claim()["command"]["command_id"]
    assert dev.report(cid, "received").status_code == 200
    # Mock device restarts: reconcile with its journal; no new delivery, no replay.
    assert dev.reconcile(last_command_id=cid)["status"] == "action_required"
    assert dev.claim()["status"] == "none"
    # Failure: device keeps the previous configuration (Agent rule); Server records it.
    assert dev.report(cid, "failed", result_reason="synthetic apply failure").status_code == 200
    s = status(env, d)
    assert s["commands"][0]["stages"]["application"] == "failed"
    assert s["commands"][0]["stages"]["quality"] == {"state": "not_applicable"}
    assert dev.report(cid, "verified").status_code == 409   # terminal never regresses
    # Re-issuing for the same plan/device after a terminal failure is an explicit act.
    again = approval.issue_apply_command(env["who"]("approver"), d["plan_revision_id"],
                                         dev.device)
    dev.reconcile(last_command_id=cid)
    assert dev.claim()["command"]["command_id"] == again["command_id"] != cid


def test_status_scope_and_unknown_ids(env):
    d, _ = approved_plan(env)
    foreign = Principal("x", frozenset({"reader"}), frozenset({uuid4()}))
    with pytest.raises(measurement.PlanError) as e:
        measurement.get_plan_status(foreign, env["vehicle"], d["plan_revision_id"])
    assert e.value.code == "not_found"
    with pytest.raises(measurement.PlanError) as e:
        measurement.get_plan_status(env["who"]("reader"), env["vehicle"], uuid4())
    assert e.value.code == "not_found"
    with pytest.raises(measurement.PlanError) as e:
        measurement.get_plan_status(env["who"]("reader"), env["vehicle"], "not-a-uuid")
    assert e.value.code == "invalid_argument"


def test_queued_suspend_on_active_task_blocks_approval_and_stays_deliverable(env):
    """Coordinator P1: approval must never silently strand a safety command."""
    dev = env["dev"]
    task, plan, scope, suspend = uuid4(), uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    with store.connect() as db:   # pre-existing (non-measurement) active task
        db.execute("INSERT INTO v1_tasks(task_id,vehicle_id,state) VALUES (%s,%s,'active')",
                   (task, env["vehicle"]))
        db.execute("""INSERT INTO v1_plan_revisions(plan_revision_id,task_id,revision_number)
            VALUES (%s,%s,1)""", (plan, task))
        db.execute("""INSERT INTO v1_approval_scopes(approval_scope_id,task_id,vehicle_id,
            approved_by,allowed_actions,starts_at,expires_at) VALUES (%s,%s,%s,'synthetic',%s,%s,%s)""",
                   (scope, task, env["vehicle"], ["suspend_ai_changes"],
                    now - timedelta(minutes=1), now + timedelta(minutes=30)))
        db.execute("""INSERT INTO v1_command_requests(command_id,vehicle_id,device_id,task_id,
            plan_revision_id,approval_scope_id,action,issued_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,'suspend_ai_changes',%s,%s)""",
                   (suspend, env["vehicle"], dev.device, task, plan, scope,
                    now - timedelta(seconds=5), now + timedelta(minutes=20)))
    d = measurement.create_plan_draft(env["who"]("planner"), env["vehicle"], "synthetic",
                                      [{"parameter_id": "P8", "rate_hz": None}], None, 3600)
    with pytest.raises(measurement.PlanError) as e:
        approval.approve_plan(env["who"]("approver"), d["plan_revision_id"],
                              d["content_hash"][:12])
    assert e.value.code == "conflict"
    assert e.value.details["commands"][0]["command_id"] == str(suspend)
    with store.connect() as db:   # nothing changed: old task still active
        assert db.execute("SELECT state FROM v1_tasks WHERE task_id=%s",
                          (task,)).fetchone()["state"] == "active"
    assert status(env, d)["state"] == "draft"
    # The suspend command is still delivered and can be completed.
    dev.current_plan = str(plan)
    dev.reconcile()
    got = dev.claim()
    assert got["command"]["command_id"] == str(suspend)
    for s in ("received", "applying", "applied_unverified", "verified"):
        assert dev.report(str(suspend), s).status_code == 200
    a = approval.approve_plan(env["who"]("approver"), d["plan_revision_id"],
                              d["content_hash"][:12])
    assert a["previous_plan_revision_id"] == str(plan)
    # The new measurement scope keeps the suspend control available.
    with store.connect() as db:
        allowed = db.execute("SELECT allowed_actions FROM v1_approval_scopes "
                             "WHERE approval_scope_id=%s", (a["approval_scope_id"],)
                             ).fetchone()["allowed_actions"]
        assert "suspend_ai_changes" in allowed
        cmd = uuid4()
        db.execute("""INSERT INTO v1_command_requests(command_id,vehicle_id,device_id,task_id,
            plan_revision_id,approval_scope_id,action,issued_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,'suspend_ai_changes',now()-interval '1 second',
                    now()+interval '10 minutes')""",
                   (cmd, env["vehicle"], dev.device, d["task_id"], d["plan_revision_id"],
                    a["approval_scope_id"]))
    dev.current_plan = d["plan_revision_id"]
    dev.reconcile(last_command_id=str(suspend))
    assert dev.claim()["command"]["command_id"] == str(cmd)


def _applied(env, params=("P8", "P13"), observed=None):
    """Plan delivered to the mock device and reported applied. Returns (draft, cid, profile)."""
    dev = env["dev"]
    d, cmd = approved_plan(env, params=params, issue_to=dev)
    dev.reconcile()
    lease = dev.claim()["command"]
    cid = cmd["command_id"]
    prof = observed or dev.apply(lease["measurement_plan"])
    for state in ("received", "applying"):
        assert dev.report(cid, state).status_code == 200
    assert dev.report(cid, "applied_unverified", observed_profile_revision_id=prof).status_code == 200
    return d, cid, prof


def quality(env, d):
    return status(env, d)["commands"][0]["stages"]["quality"]


def test_quality_ignores_late_pre_apply_data_and_counts_only_post_apply_plan_profile(env):
    """PR #88 review P1: late resends of pre-apply data must not make a plan 'observed'."""
    dev = env["dev"]
    old = dev.profile(["P8", "P13"])            # configuration in use before the plan
    before = datetime.now(UTC) - timedelta(minutes=5)
    d, cid, prof = _applied(env)
    # (1) unACKed log of the OLD profile resent after the applied report
    dev.send(old, ["P8", "P13"], captured_at=before)
    dev.send(old, ["P8", "P13"])                # even with a recent device timestamp
    assert quality(env, d)["state"] == "awaiting_observations"
    # (2) data of the plan's profile captured BEFORE the applied report, arriving late
    dev.send(prof, ["P8", "P13"], captured_at=before)
    q = quality(env, d)
    assert q["state"] == "awaiting_observations" and q["missing_parameter_ids"] == ["P8", "P13"]
    # (3) genuine post-apply observation of the plan's profile
    dev.send(prof, ["P8", "P13"], captured_at=datetime.now(UTC) + timedelta(seconds=1))
    q = quality(env, d)
    assert q["state"] == "observed" and q["missing_parameter_ids"] == []
    assert q["observed_profile_revision_id"] == prof
    # Synthetic delivery test data is reported as synthetic, never as measured data.
    assert q["synthetic"] is True and q["source_kinds"] == ["synthetic"]


def test_quality_with_reused_profile_needs_capture_after_report(env):
    dev = env["dev"]
    old = dev.profile(["P8", "P13"])
    before = datetime.now(UTC) - timedelta(minutes=5)
    d, cid, _ = _applied(env, observed=old)     # device reports it kept an existing profile
    dev.send(old, ["P8", "P13"], captured_at=before)
    assert quality(env, d)["state"] == "awaiting_observations"
    dev.send(old, ["P8", "P13"], captured_at=datetime.now(UTC) + timedelta(seconds=1))
    assert quality(env, d)["state"] == "observed"


def test_quality_unverifiable_when_profile_lacks_planned_items_or_other_vehicle(env):
    dev = env["dev"]
    partial = dev.profile(["P8"])               # P13 not in the reported profile
    d, cid, _ = _applied(env, observed=partial)
    dev.send(partial, ["P8"], captured_at=datetime.now(UTC) + timedelta(seconds=1))
    q = quality(env, d)
    assert {k: q[k] for k in ("state", "reason", "missing_parameter_ids")} == {
        "state": "unverifiable", "reason": "observed_profile_lacks_planned_parameters",
        "missing_parameter_ids": ["P13"]}
    assert q["observed_profile_revision_ids"] == [partial]    # M3 #145 additive key
    # Observations of the same parameters from another vehicle never count.
    other_vehicle = uuid4()
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (other_vehicle, "Synthetic vehicle S3C other"))
    other = make_device(env["client"], other_vehicle)
    op = other.profile(["P8", "P13"])
    other.send(op, ["P8", "P13"], captured_at=datetime.now(UTC) + timedelta(seconds=1))
    assert quality(env, d)["state"] == "unverifiable"


def test_cancelled_before_lease_is_not_delivered(env):
    """PR #88 review P2: queued -> cancelled without a lease or report is not 'delivered'."""
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    approval.revoke_approval(env["who"]("approver"), d["plan_revision_id"])
    c = status(env, d)["commands"][0]
    assert c["status"] == "cancelled" and c["stages"]["delivery"] == "not_delivered"
