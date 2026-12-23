"""#71 S3-C measurement plan service and explicit approval (synthetic PG16 only)."""
import hashlib
from datetime import datetime, timezone
from uuid import UUID, uuid4

import psycopg
import pytest

from product_v1 import measurement, store
from product_v1.measurement import approval, cli
from product_v1.measurement.errors import PlanError
from product_v1.measurement.fixtures import MockPlanService, SYNTHETIC_VEHICLE_ID
from product_v1.principal import Principal


def caps(vehicle, device, params, observed="2026-12-20T00:00:00+00:00"):
    snap = uuid4()
    with store.connect() as db:
        db.execute("""INSERT INTO v1_capability_snapshots(snapshot_id,device_id,vehicle_id,
            logger_version,definition_fingerprint,observed_at,content_hash,payload)
            VALUES (%s,%s,%s,'synthetic','synthetic-def',%s,repeat('e',64),'{}')""",
                   (snap, device, vehicle, observed))
        for pid, avail in params:
            db.execute("""INSERT INTO v1_capability_parameters
                (snapshot_id,parameter_id,name,unit,availability)
                VALUES (%s,%s,%s,'u',%s)""", (snap, pid, "Synthetic " + pid, avail))
    return snap


@pytest.fixture
def veh():
    store.require_schema()
    vehicle, device = uuid4(), uuid4()
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle, "Synthetic vehicle S3C"))
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device, vehicle, hashlib.sha256(uuid4().bytes).hexdigest()))
    caps(vehicle, device, [("P8", "verified_readable"), ("P9", "possibly_supported"),
                           ("P10", "unsupported")]
         + [(f"E{i}", "verified_readable") for i in range(65)])
    who = lambda *roles: Principal("test|" + uuid4().hex, frozenset(roles),
                                   frozenset({vehicle}))
    return {"vehicle": vehicle, "device": device, "who": who}


def draft(veh, params=None, **kw):
    kw.setdefault("expires_in_seconds", 3600)
    return measurement.create_plan_draft(
        veh["who"]("planner"), veh["vehicle"], kw.pop("purpose", "synthetic idle check"),
        params or [{"parameter_id": "P8", "rate_hz": 5}], **kw)


def approve(veh, plan, **kw):
    return approval.approve_plan(veh["who"]("approver"), plan["plan_revision_id"],
                                 plan["content_hash"][:12], **kw)


def code(fn, *a, **kw):
    with pytest.raises(PlanError) as e:
        fn(*a, **kw)
    return e.value.code


def test_plannable_parameters_mark_unverified_and_scope(veh):
    r = measurement.list_plannable_parameters(veh["who"]("reader"), veh["vehicle"])
    by = {p["parameter_id"]: p for p in r["parameters"]}
    assert by["P8"]["verified"] is True and by["P8"]["sensor_kind"] == "ecu"
    assert by["P9"]["verified"] is False and by["P9"]["availability"] == "possibly_supported"
    assert by["P10"]["availability"] == "unsupported"
    assert by["gnss.latitude"]["verified"] is False and by["gnss.latitude"]["unit"] == "deg"
    assert r["limits"]["max_parameters"] == 64 and r["capability_snapshot_id"]
    only = measurement.list_plannable_parameters(veh["who"]("reader"), veh["vehicle"], "imu")
    assert {p["sensor_kind"] for p in only["parameters"]} == {"imu"}
    other = Principal("x", frozenset({"reader"}), frozenset({uuid4()}))
    assert code(measurement.list_plannable_parameters, other, veh["vehicle"]) == "not_found"
    # Unknown vehicle and foreign vehicle are indistinguishable.
    ghost = uuid4()
    assert code(measurement.list_plannable_parameters,
                Principal("x", frozenset({"reader"}), frozenset({ghost})), ghost) == "not_found"
    assert code(measurement.list_plannable_parameters,
                Principal("x", frozenset(), frozenset({veh["vehicle"]})),
                veh["vehicle"]) == "forbidden"
    assert code(measurement.list_plannable_parameters, veh["who"]("reader"), veh["vehicle"],
                "radar") == "invalid_argument"


def test_draft_is_immutable_pending_and_never_approved(veh):
    d = draft(veh)
    assert d["state"] == "draft" and d["approval"] == {"required": True, "state": "pending"}
    assert d["validation"]["ok"] is True and d["revision_number"] == 1
    st = measurement.get_plan_status(veh["who"]("reader"), veh["vehicle"], d["plan_revision_id"])
    assert st["state"] == "draft" and st["approval"]["state"] == "pending"
    assert st["commands"] == [] and st["parameters"][0]["unit"] == "u"
    with store.connect() as db:
        assert db.execute("SELECT state FROM v1_tasks WHERE task_id=%s",
                          (d["task_id"],)).fetchone()["state"] == "draft"
        assert db.execute("SELECT count(*) n FROM v1_approval_scopes WHERE task_id=%s",
                          (d["task_id"],)).fetchone()["n"] == 0
    for sql in ("UPDATE v1_plan_revisions SET plan_payload='{}' WHERE plan_revision_id=%s",
                "DELETE FROM v1_plan_revisions WHERE plan_revision_id=%s",
                "UPDATE v1_measurement_plans SET purpose='x' WHERE plan_revision_id=%s"):
        with pytest.raises(psycopg.Error), store.connect() as db:
            db.execute(sql, (d["plan_revision_id"],))
    # reader cannot draft; planner without vehicle cannot draft
    assert code(measurement.create_plan_draft, veh["who"]("reader"), veh["vehicle"], "x",
                [{"parameter_id": "P8", "rate_hz": None}], None, 3600) == "forbidden"


def test_draft_validation_unknown_unsupported_oversized_and_rate(veh):
    d = draft(veh, [{"parameter_id": "NOPE", "rate_hz": None},
                    {"parameter_id": "P10", "rate_hz": None},
                    {"parameter_id": "P8", "rate_hz": 99},
                    {"parameter_id": "P9", "rate_hz": 1}])
    codes = {(p["code"], p.get("parameter_id")) for p in d["validation"]["problems"]}
    assert ("UNKNOWN_PARAMETER", "NOPE") in codes
    assert ("UNSUPPORTED_PARAMETER", "P10") in codes
    assert ("RATE_TOO_HIGH", "P8") in codes
    assert ("UNVERIFIED_CAPABILITY", "P9") in codes
    assert d["validation"]["ok"] is False
    assert code(approve, veh, d) == "conflict"
    big = draft(veh, [{"parameter_id": f"E{i}", "rate_hz": None} for i in range(65)])
    assert any(p["code"] == "TOO_MANY_PARAMETERS" for p in big["validation"]["problems"])
    assert not big["validation"]["ok"]
    hard = [{"parameter_id": f"X{i}", "rate_hz": None} for i in range(201)]
    assert code(draft, veh, hard) == "limit_exceeded"
    assert code(draft, veh, [{"parameter_id": "P8", "rate_hz": -1}]) == "invalid_argument"
    assert code(draft, veh, [{"parameter_id": "P8"}, {"parameter_id": "P8"}]) == "invalid_argument"
    assert code(draft, veh, [{"parameter_id": "P8", "cmd": "x"}]) == "invalid_argument"
    assert code(draft, veh, expires_in_seconds=10) == "invalid_argument"
    assert code(draft, veh, purpose="x" * 501) == "invalid_argument"
    assert code(draft, veh, purpose="   ") == "invalid_argument"


def test_explicit_approval_requires_hash_and_role(veh):
    d = draft(veh)
    pid = d["plan_revision_id"]
    assert code(approval.approve_plan, veh["who"]("planner"), pid, d["content_hash"]) == "forbidden"
    assert code(approval.approve_plan, veh["who"]("reader", "planner"), pid,
                d["content_hash"]) == "forbidden"
    assert code(approval.approve_plan, veh["who"]("approver"), pid, "") == "invalid_argument"
    assert code(approval.approve_plan, veh["who"]("approver"), pid,
                d["content_hash"][:6]) == "invalid_argument"
    assert code(approval.approve_plan, veh["who"]("approver"), pid, "f" * 12
                if not d["content_hash"].startswith("f" * 12) else "0" * 12) == "invalid_argument"
    foreign = Principal("x", frozenset({"approver"}), frozenset({uuid4()}))
    assert code(approval.approve_plan, foreign, pid, d["content_hash"]) == "not_found"
    a = approve(veh, d)
    assert a["state"] == "approved" and a["approval_scope_id"]
    st = measurement.get_plan_status(veh["who"]("reader"), veh["vehicle"], pid)
    assert st["state"] == "approved" and st["approval"]["state"] == "approved"
    assert st["approval"]["approval_scope_id"] == a["approval_scope_id"]
    assert code(approve, veh, d) == "conflict"          # no double approval
    assert code(approval.reject_plan, veh["who"]("approver"), pid) == "conflict"


def test_mcp_boundary_does_not_export_manual_approval():
    assert set(measurement.__all__) == {"PlanError", "LIMITS", "list_plannable_parameters",
                                        "create_plan_draft", "get_plan_status",
                                        "request_measurement_change"}   # M3.1 direct change
    for name in ("approve_plan", "issue_apply_command", "revoke_approval", "reject_plan"):
        assert not hasattr(measurement, name)


def test_unverified_needs_explicit_acceptance_and_revalidation(veh):
    d = draft(veh, [{"parameter_id": "P9", "rate_hz": None}])
    assert d["validation"]["ok"] is True
    assert code(approve, veh, d) == "conflict"
    # Capability later reported unsupported -> approval re-validates and refuses.
    caps(veh["vehicle"], veh["device"], [("P9", "unsupported")],
         observed="2026-12-21T00:00:00+00:00")
    with pytest.raises(PlanError) as e:
        approve(veh, d, accept_unverified=True)
    assert e.value.code == "conflict" and e.value.details["problems"]
    caps(veh["vehicle"], veh["device"], [("P9", "possibly_supported")],
         observed="2026-12-22T00:00:00+00:00")
    a = approve(veh, d, accept_unverified=True)
    assert a["accepted_unverified_parameter_ids"] == ["P9"]


def test_expired_rejected_and_superseded_drafts_cannot_be_approved(veh):
    d = draft(veh, expires_in_seconds=60)
    with store.connect() as db:   # simulate time passing without mutating the plan
        db.execute("ALTER TABLE v1_measurement_plans DISABLE TRIGGER v1_measurement_plans_immutable")
        db.execute("UPDATE v1_measurement_plans SET created_at=now()-interval '2 hours',"
                   "draft_expires_at=now()-interval '1 hour' WHERE plan_revision_id=%s",
                   (d["plan_revision_id"],))
        db.execute("ALTER TABLE v1_measurement_plans ENABLE TRIGGER v1_measurement_plans_immutable")
    assert measurement.get_plan_status(veh["who"]("reader"), veh["vehicle"],
                                       d["plan_revision_id"])["state"] == "expired"
    assert code(approve, veh, d) == "conflict"
    r = draft(veh)
    assert approval.reject_plan(veh["who"]("approver"), r["plan_revision_id"],
                                "synthetic reason")["state"] == "rejected"
    assert code(approve, veh, r) == "conflict"
    v1 = draft(veh)
    v2 = draft(veh, [{"parameter_id": "E1", "rate_hz": None}],
               base_plan_revision_id=v1["plan_revision_id"])
    assert v2["task_id"] == v1["task_id"] and v2["revision_number"] == 2
    assert measurement.get_plan_status(veh["who"]("reader"), veh["vehicle"],
                                       v1["plan_revision_id"])["state"] == "superseded"
    assert code(approve, veh, v1) == "conflict"
    assert approve(veh, v2)["state"] == "approved"
    # base from another vehicle / unknown is not disclosed
    assert code(draft, veh, base_plan_revision_id=str(uuid4())) == "not_found"


def test_new_approval_supersedes_old_but_unapproved_draft_does_not(veh):
    old = draft(veh)
    approve(veh, old)
    # A new DRAFT (e.g. from MCP) leaves the active plan untouched.
    new = draft(veh, [{"parameter_id": "E2", "rate_hz": None}],
                base_plan_revision_id=old["plan_revision_id"])
    assert new["task_id"] != old["task_id"]
    r = veh["who"]("reader")
    assert measurement.get_plan_status(r, veh["vehicle"], old["plan_revision_id"])["state"] == "approved"
    a = approve(veh, new)
    assert a["previous_plan_revision_id"] == old["plan_revision_id"]
    assert measurement.get_plan_status(r, veh["vehicle"], old["plan_revision_id"])["state"] == "superseded"
    assert measurement.get_plan_status(r, veh["vehicle"], new["plan_revision_id"])["state"] == "approved"


def test_issue_requires_approval_device_scope_and_single_open_command(veh):
    d = draft(veh)
    who = veh["who"]("approver")
    assert code(approval.issue_apply_command, who, d["plan_revision_id"], veh["device"]) == "conflict"
    approve(veh, d)
    assert code(approval.issue_apply_command, who, d["plan_revision_id"], uuid4()) == "not_found"
    # Not a simulated client -> refused at issue time (not only at claim).
    assert code(approval.issue_apply_command, who, d["plan_revision_id"], veh["device"]) == "conflict"
    approval.set_device_delivery_mode(veh["who"]("admin"), veh["device"], True)
    # Non-approver gets forbidden for an unknown plan too (no existence oracle).
    assert code(approval.approve_plan, veh["who"]("planner"), uuid4(), "0" * 12) == "forbidden"
    assert code(approval.issue_apply_command, veh["who"]("planner"), d["plan_revision_id"],
                veh["device"]) == "forbidden"
    c = approval.issue_apply_command(who, d["plan_revision_id"], veh["device"])
    assert c["status"] == "queued"
    assert code(approval.issue_apply_command, who, d["plan_revision_id"], veh["device"]) == "conflict"
    rv = approval.revoke_approval(who, d["plan_revision_id"], "synthetic")
    assert rv["cancelled_command_ids"] == [c["command_id"]]
    st = measurement.get_plan_status(veh["who"]("reader"), veh["vehicle"], d["plan_revision_id"])
    assert st["state"] == "revoked" and st["commands"][0]["status"] == "cancelled"


def test_cli_end_to_end_and_errors(veh, capsys):
    v = str(veh["vehicle"])
    assert cli.main(["--operator", "synthetic-op", "draft", "--vehicle-id", v,
                     "--purpose", "cli synthetic", "--param", "P8:2", "--param", "E3"]) == 0
    import json
    out = json.loads(capsys.readouterr().out)
    pid = out["plan_revision_id"]
    assert cli.main(["--operator", "synthetic-op", "show", "--plan-revision-id", pid]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["state"] == "draft" and len(shown["confirm_hash"]) == 12
    assert cli.main(["--operator", "synthetic-op", "approve", "--plan-revision-id", pid,
                     "--confirm-hash", "000000000000"]) == 2
    assert "invalid_argument" in capsys.readouterr().err
    assert cli.main(["--operator", "synthetic-op", "approve", "--plan-revision-id", pid,
                     "--confirm-hash", shown["confirm_hash"]]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "approved"
    with store.connect() as db:
        row = db.execute("""SELECT decided_by FROM v1_plan_decisions
            WHERE plan_revision_id=%s""", (pid,)).fetchone()
    assert row["decided_by"] == "cli:synthetic-op"
    assert cli.main(["--operator", "synthetic-op", "simulated-device", "--device-id",
                     str(veh["device"]), "--on"]) == 0


def test_mock_plan_service_matches_contract_keys(veh):
    mock = MockPlanService()
    p = Principal("mock", frozenset({"planner"}), frozenset({SYNTHETIC_VEHICLE_ID}))
    real = draft(veh)
    fake = mock.create_plan_draft(p, SYNTHETIC_VEHICLE_ID, "synthetic",
                                  [{"parameter_id": "P8", "rate_hz": None}], None, 3600)
    assert set(fake) == set(real)
    rl = measurement.list_plannable_parameters(veh["who"]("reader"), veh["vehicle"])
    ml = mock.list_plannable_parameters(p, SYNTHETIC_VEHICLE_ID)
    assert set(ml) == set(rl) and set(ml["parameters"][0]) == set(rl["parameters"][0])
    st = mock.get_plan_status(p, SYNTHETIC_VEHICLE_ID, fake["plan_revision_id"])
    contract = {"plan_revision_id", "task_id", "state", "approval", "commands"}
    real_st = measurement.get_plan_status(veh["who"]("reader"), veh["vehicle"],
                                          real["plan_revision_id"])
    assert contract <= set(st) and contract <= set(real_st)
    assert code(mock.get_plan_status, p, SYNTHETIC_VEHICLE_ID, uuid4()) == "not_found"
    assert code(mock.create_plan_draft, Principal("m", frozenset({"reader"}),
                frozenset({SYNTHETIC_VEHICLE_ID})), SYNTHETIC_VEHICLE_ID, "x",
                [{"parameter_id": "P8"}], None, 60) == "forbidden"
