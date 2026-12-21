"""M3 (#146 / #145 / #144): remote measurement plan contract completion.

Synthetic PG16 + mock device only (no vehicle, ECU or Android device).
- #146: claim ``applied_plan_revision_id`` separates "plan actually applied"
  (apply duplicate check) from ``current_plan_revision_id`` (approved scope).
- #145: apply report ``observed_profile_revision_ids`` ties an ECU+GNSS/IMU plan
  to one profile revision per sensor kind, observed within ONE run.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from product_v1 import measurement, store
from product_v1.measurement import approval

from test_product_v1_measurement_delivery import (  # noqa: F401  (fixture re-export)
    URL, env, approved_plan, make_device, status)

UTC = timezone.utc
SOON = lambda: datetime.now(UTC) + timedelta(seconds=1)  # noqa: E731


def claim(dev, **kw):
    """Claim with explicit keys. Pass applied=... to send applied_plan_revision_id."""
    body = dev.body(current_plan_revision_id=kw.pop("current", dev.current_plan),
                    client_state_revision=f"mock-{dev.rev}")
    if "applied" in kw:
        body["applied_plan_revision_id"] = kw.pop("applied")
    r = dev.c.post(f"{URL}/commands/claim", headers=dev.h, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def finish_apply(dev, cid, profile):
    for s in ("received", "applying"):
        assert dev.report(cid, s).status_code == 200
    assert dev.report(cid, "applied_unverified",
                      observed_profile_revision_id=profile).status_code == 200
    assert dev.report(cid, "verified", observed_profile_revision_id=profile).status_code == 200


def queue_suspend(env, d, scope_id):
    cmd = uuid4()
    with store.connect() as db:
        db.execute("""INSERT INTO v1_command_requests(command_id,vehicle_id,device_id,task_id,
            plan_revision_id,approval_scope_id,action,issued_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,'suspend_ai_changes',now()-interval '1 second',
                    now()+interval '10 minutes')""",
                   (cmd, env["vehicle"], env["dev"].device, d["task_id"], d["plan_revision_id"],
                    scope_id))
    return str(cmd)


def scope_of(env, d):
    return measurement.get_plan_status(env["who"]("reader"), env["vehicle"],
                                       d["plan_revision_id"])["approval"]["approval_scope_id"]


# ------------------------------------------------------------------ #146

def test_applied_key_absent_keeps_legacy_duplicate_check(env):
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    dev.reconcile()
    # Legacy client that names the plan as current: treated as applied (unchanged).
    assert claim(dev, current=d["plan_revision_id"])["status"] == "none"
    assert claim(dev, current=None)["command"]["command_id"] == cmd["command_id"]


def test_applied_null_delivers_apply_even_when_current_names_the_plan(env):
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    dev.reconcile()
    got = claim(dev, current=d["plan_revision_id"], applied=None)
    assert got["status"] == "leased" and got["command"]["command_id"] == cmd["command_id"]


def test_applied_plan_suppresses_redelivery_regardless_of_current(env):
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    dev.reconcile()
    assert claim(dev, current=None, applied=d["plan_revision_id"])["status"] == "none"
    # Unknown/foreign applied value is just "different": the approved apply is delivered.
    got = claim(dev, current=None, applied=str(uuid4()))
    assert got["command"]["command_id"] == cmd["command_id"]


def test_suspend_for_new_plan_is_delivered_before_device_applies_it(env):
    """BLOCKED-2: device still runs plan A; plan B approved; suspend on B must reach it."""
    dev = env["dev"]
    a, cmd_a = approved_plan(env, issue_to=dev)
    dev.reconcile()
    lease = claim(dev, current=None, applied=None)["command"]
    finish_apply(dev, cmd_a["command_id"], dev.apply(lease["measurement_plan"]))
    b, _ = approved_plan(env, params=("P8",))          # approved, apply NOT issued yet
    suspend = queue_suspend(env, b, scope_of(env, b))
    dev.reconcile(last_command_id=cmd_a["command_id"])
    # Old client semantics (current = applied A): suspend on B stays undelivered.
    assert claim(dev, current=a["plan_revision_id"])["status"] == "none"
    # New semantics: current = approved B (from reconcile), applied = A.
    rec = dev.reconcile(last_command_id=cmd_a["command_id"])
    assert rec["server_expected_plan_revision_id"] == b["plan_revision_id"]
    got = claim(dev, current=b["plan_revision_id"], applied=a["plan_revision_id"])
    assert got["command"]["command_id"] == suspend
    assert got["command"]["action"] == "suspend_ai_changes"


def test_applied_key_does_not_bypass_revoke_expiry_or_device_gates(env):
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    approval.revoke_approval(env["who"]("approver"), d["plan_revision_id"], "synthetic")
    dev.reconcile()
    assert claim(dev, current=None, applied=None)["status"] == "none"
    # Non-simulated device: never offered, whatever it claims to have applied.
    d2, cmd2 = approved_plan(env, issue_to=dev)
    approval.set_device_delivery_mode(env["who"]("admin"), dev.device, False)
    assert claim(dev, current=None, applied=None)["status"] == "none"
    approval.set_device_delivery_mode(env["who"]("admin"), dev.device, True)
    with store.connect() as db:   # command expiry
        db.execute("UPDATE v1_command_requests SET expires_at=issued_at+interval '1 millisecond'"
                   " WHERE command_id=%s", (cmd2["command_id"],))
    assert claim(dev, current=None, applied=None)["status"] == "none"


def test_outstanding_lease_reclaimed_with_applied_key_and_unknown_blocks(env):
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    dev.reconcile()
    first = claim(dev, current=None, applied=None)["command"]
    again = claim(dev, current=None, applied=None)["command"]
    assert first["command_id"] == again["command_id"] == cmd["command_id"]
    with store.connect() as db:   # lease lapses: execution unknown, never re-delivered
        db.execute("UPDATE v1_command_requests SET lease_until=now()-interval '1 second'"
                   " WHERE command_id=%s", (cmd["command_id"],))
    assert claim(dev, current=None, applied=None)["status"] == "none"
    assert status(env, d)["commands"][0]["status"] == "unknown"
    assert claim(dev, current=None, applied=d["plan_revision_id"])["status"] == "none"


# ------------------------------------------------------------------ #145

GNSS = ("gnss.altitude", "gnss.speed")
IMU = ("imu.accel_x",)
UNITS = {"gnss.altitude": "m", "gnss.speed": "m/s", "imu.accel_x": "m/s^2"}


def sensor_profile(dev, kind, params, unit=None):
    pid = str(uuid4())
    r = dev.c.put(f"{URL}/profile-revisions/{pid}", headers=dev.h, json=dev.body(
        profile_revision_id=pid, logger_definition_fingerprint="synthetic-def", sensor_kind=kind,
        parameters=[{"parameter_id": p, "name": p, "unit": unit or UNITS[p]} for p in params]))
    assert r.status_code == 201, r.text
    return pid


def send(dev, run, profile, params, captured_at=None, source="synthetic"):
    rec = {"kind": "observation", "record_id": str(uuid4()), "segment_id": str(uuid4()),
           "sequence": send.seq, "captured_at": (captured_at or SOON()).isoformat(),
           "source_kind": source, "profile_revision_id": profile,
           "values": [{"parameter_id": p, "value": 1.0} for p in params]}
    send.seq += 1
    r = dev.c.post(f"{URL}/telemetry/batches", headers=dev.h, json=dev.body(
        batch_id=str(uuid4()), run_id=run, records=[rec]))
    assert r.status_code == 200, r.text


send.seq = 0


def mixed_applied(env, report_kw):
    """ECU+GNSS+IMU plan delivered; device registers 3 revisions and reports applied."""
    dev = env["dev"]
    d, cmd = approved_plan(env, params=("P8", "P13") + GNSS + IMU, issue_to=dev,
                           accept_unverified=True)
    dev.reconcile()
    lease = claim(dev, current=None, applied=None)["command"]
    ecu = dev.apply(lease["measurement_plan"])
    gnss, imu = sensor_profile(dev, "gnss", GNSS), sensor_profile(dev, "imu", IMU)
    cid = cmd["command_id"]
    for s in ("received", "applying"):
        assert dev.report(cid, s).status_code == 200
    profiles = {"ecu": ecu, "gnss": gnss, "imu": imu}
    r = dev.report(cid, "applied_unverified", **report_kw(profiles))
    return d, cid, profiles, r


def quality(env, d):
    return status(env, d)["commands"][0]["stages"]["quality"]


def test_mixed_plan_observed_only_when_one_run_has_every_sensor(env):
    dev = env["dev"]
    d, cid, p, r = mixed_applied(env, lambda p: {
        "observed_profile_revision_id": p["ecu"],
        "observed_profile_revision_ids": [p["ecu"], p["gnss"], p["imu"]]})
    assert r.status_code == 200, r.text
    q = quality(env, d)
    assert q["state"] == "awaiting_observations"
    assert q["observed_profile_revision_ids"] == sorted(p.values())
    run1, run2 = str(uuid4()), str(uuid4())
    before = datetime.now(UTC) - timedelta(minutes=5)
    send(dev, run1, p["gnss"], GNSS, captured_at=before)     # pre-apply late resend
    send(dev, run1, p["ecu"], ["P8", "P13"])
    send(dev, run2, p["gnss"], GNSS, source="device_sensor")  # other run: not combined
    send(dev, run2, p["imu"], IMU, source="device_sensor")
    q = quality(env, d)
    assert q["state"] == "awaiting_observations"
    send(dev, run1, p["imu"], IMU)
    q = quality(env, d)   # both runs hold 3 of 5 items: never combined into "observed"
    assert q["state"] == "awaiting_observations"
    assert set(q["missing_parameter_ids"]) in ({"gnss.altitude", "gnss.speed"}, {"P8", "P13"})
    send(dev, run1, p["gnss"], GNSS)
    q = quality(env, d)
    assert q["state"] == "observed" and q["missing_parameter_ids"] == []
    assert q["run_id"] == run1 and q["synthetic"] is True and q["source_kinds"] == ["synthetic"]
    assert [s["sensor_kind"] for s in q["per_sensor"]] == ["ecu", "gnss", "imu"]
    assert q["per_sensor"][1] == {"sensor_kind": "gnss", "profile_revision_id": p["gnss"],
                                  "parameter_ids": list(GNSS),
                                  "observed_parameter_ids": list(GNSS),
                                  "source_kinds": ["synthetic"]}
    assert dev.report(cid, "verified",
                      observed_profile_revision_ids=[p["ecu"], p["gnss"], p["imu"]]
                      ).status_code == 200


def test_mixed_plan_with_legacy_single_revision_stays_unverifiable(env):
    d, cid, p, r = mixed_applied(env, lambda p: {"observed_profile_revision_id": p["ecu"]})
    assert r.status_code == 200
    q = quality(env, d)
    assert q["state"] == "unverifiable"
    assert q["reason"] == "observed_profile_lacks_planned_parameters"
    assert q["missing_parameter_ids"] == list(GNSS + IMU)


def test_ids_only_without_single_key_is_accepted(env):
    d, cid, p, r = mixed_applied(env, lambda p: {
        "observed_profile_revision_ids": [p["gnss"], p["ecu"], p["imu"]]})
    assert r.status_code == 200, r.text
    assert quality(env, d)["state"] == "awaiting_observations"


@pytest.mark.parametrize("bad,code", [
    (lambda p, o: {"observed_profile_revision_id": p["gnss"],
                   "observed_profile_revision_ids": [p["ecu"], p["imu"]]},
     "OBSERVED_PROFILE_MISMATCH"),
    (lambda p, o: {"observed_profile_revision_ids": [p["ecu"], p["ecu"]]},
     "OBSERVED_PROFILE_SENSOR_DUPLICATE"),
    (lambda p, o: {"observed_profile_revision_ids": [p["ecu"], o["ecu2"]]},
     "OBSERVED_PROFILE_SENSOR_DUPLICATE"),
    (lambda p, o: {"observed_profile_revision_ids": [p["ecu"], o["foreign"]]},
     "UNKNOWN_PROFILE_REVISION"),
    (lambda p, o: {"observed_profile_revision_ids": [p["ecu"], str(uuid4())]},
     "UNKNOWN_PROFILE_REVISION"),
    (lambda p, o: {}, "OBSERVED_PROFILE_REQUIRED"),
])
def test_invalid_observed_profile_sets_are_rejected(env, bad, code):
    other = make_device(env["client"], env["vehicle"])   # same vehicle, other device
    extra = {"ecu2": env["dev"].profile(["P8"]), "foreign": other.profile(["P8"])}
    d, cid, p, r = mixed_applied(env, lambda p: bad(p, extra))
    assert r.status_code == 422 and r.json()["error"]["code"] == code, r.text
    assert status(env, d)["commands"][0]["status"] == "applying"   # nothing recorded


def test_too_many_ids_rejected_by_schema(env):
    d, cid, p, r = mixed_applied(env, lambda p: {
        "observed_profile_revision_ids": [p["ecu"], p["gnss"], p["imu"], str(uuid4())]})
    assert r.status_code == 422


def test_unit_mismatch_in_reported_profile_is_unverifiable(env):
    dev = env["dev"]
    d, cmd = approved_plan(env, params=("P8",), issue_to=dev)
    dev.reconcile()
    claim(dev, current=None, applied=None)
    wrong = str(uuid4())   # same parameter, different unit than the approved plan
    r = dev.c.put(f"{URL}/profile-revisions/{wrong}", headers=dev.h, json=dev.body(
        profile_revision_id=wrong, logger_definition_fingerprint="synthetic-def",
        parameters=[{"parameter_id": "P8", "name": "P8", "unit": "psi"}]))
    assert r.status_code == 201
    cid = cmd["command_id"]
    for s in ("received", "applying"):
        assert dev.report(cid, s).status_code == 200
    assert dev.report(cid, "applied_unverified",
                      observed_profile_revision_ids=[wrong]).status_code == 200
    send(dev, str(uuid4()), wrong, ["P8"])
    q = quality(env, d)
    assert q["state"] == "unverifiable" and q["reason"] == "observed_profile_parameter_mismatch"
    assert q["mismatched_parameter_ids"] == ["P8"]
