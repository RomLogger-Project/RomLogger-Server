"""S13-F: result reporting and recovery of a failed remote measurement change.

Synthetic mock device on PostgreSQL 16 only; no vehicle, ECU or phone is involved. The
expected answers are the ones listed in docs/interfaces/measurement_plan_recovery_v1.md.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from product_v1.measurement import approval
from product_v1.measurement.errors import PlanError
from tests.test_product_v1_direct_change import ask, sql, st
from tests.test_product_v1_measurement_delivery import env, make_device  # noqa: F401

URL = "/api/agent/v1"


def now():
    return datetime.now(timezone.utc)


def row(r):
    return sql("SELECT * FROM v1_command_requests WHERE command_id=%s", r["command_id"])[0]


def reports(r):
    return [x["state"] for x in sql("SELECT state FROM v1_command_reports WHERE command_id=%s "
                                    "ORDER BY received_at", r["command_id"])]


def leased(env, *args, **kw):  # noqa: F811
    r = ask(env, *args, **kw)
    env["dev"].reconcile()
    lease = env["dev"].claim()["command"]
    assert lease["command_id"] == r["command_id"]
    return r, lease


def body(dev, r, state, at=None, **kw):
    """One journaled report: a retry sends exactly this again."""
    return dev.body(command_id=r["command_id"], report_id=str(uuid4()), state=state,
                    reported_at=(at or now()).isoformat(), **kw)


def post(dev, b):
    return dev.c.post(f"{URL}/commands/{b['command_id']}/report", headers=dev.h, json=b)


def ok(dev, *bodies):
    for b in bodies:
        res = post(dev, b)
        assert (res.status_code, res.json().get("status")) == (200, "recorded"), res.text


def refused(res, status=409, code="COMMAND_STATE_CONFLICT"):
    assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text


def lapse(r):
    sql("UPDATE v1_command_requests SET lease_until=now()-interval '1 second' WHERE command_id=%s",
        r["command_id"])


def age(r, minutes):
    """Move the whole command into the past, as after a long time without a connection."""
    sql("""UPDATE v1_command_requests SET issued_at=issued_at-make_interval(mins=>%s),
           expires_at=expires_at-make_interval(mins=>%s), lease_until=lease_until-make_interval(mins=>%s)
           WHERE command_id=%s""", minutes, minutes, minutes, r["command_id"])
    sql("""UPDATE v1_approval_scopes SET starts_at=starts_at-make_interval(mins=>%s),
           expires_at=expires_at-make_interval(mins=>%s) WHERE approval_scope_id=%s""",
        minutes, minutes, row(r)["approval_scope_id"])


def next_change_is_delivered(env, params=("P8",)):  # noqa: F811
    r, lease = leased(env, params)
    assert r["state"] == "queued"
    return r, lease


# ---------------------------------------------------------------- lost responses

def test_lost_claim_response_can_be_settled_when_the_device_only_reconciles(env):  # noqa: F811
    """The Android client claims only after an `aligned` reconcile, and an open lease makes the
    answer `action_required`. The lapsed lease must therefore become unknown on reconcile, or
    nobody - not even the operator - could ever settle it."""
    dev = env["dev"]
    r, _ = leased(env)
    assert dev.reconcile()["status"] == "action_required"
    assert row(r)["status"] == "leased"                          # still valid: not touched
    lapse(r)
    answer = dev.reconcile()
    assert (answer["status"], answer["reason"]) == (
        "action_required", "execution_not_confirmed_no_automatic_replay")
    assert (row(r)["status"], st(env, r)["outcome"]) == ("unknown", "unknown")
    assert ask(env, ["P8"])["reason"] == "device_state_unresolved"
    assert dev.claim()["status"] == "none"                       # never delivered again
    approval.resolve_unknown_command(env["who"]("approver"), r["command_id"], "cancelled",
                                     "device shows the earlier items", True)
    assert dev.reconcile()["status"] == "aligned"
    next_change_is_delivered(env)


def test_reconcile_lapses_only_the_leases_of_its_own_device(env):  # noqa: F811
    r, _ = leased(env)
    lapse(r)
    other = make_device(env["client"], env["vehicle"])
    other.reconcile()
    assert row(r)["status"] == "leased"


def test_result_after_a_reconcile_lapsed_the_lease_is_still_accepted(env):  # noqa: F811
    dev = env["dev"]
    r, lease = leased(env)
    lapse(r)
    dev.reconcile()
    prof = dev.apply(lease["measurement_plan"])
    ok(dev, body(dev, r, "received"), body(dev, r, "applying"),
       body(dev, r, "applied_unverified", observed_profile_revision_id=prof))
    assert st(env, r)["outcome"] == "applied_not_observed"


def test_receipt_accepted_but_answer_lost_then_not_applied(env):  # noqa: F811
    dev = env["dev"]
    r, _ = leased(env)
    receipt, result = body(dev, r, "received"), body(dev, r, "rejected",
                                                     result_reason="receipt_not_confirmed")
    ok(dev, receipt)
    assert post(dev, receipt).json()["status"] == "already_recorded"
    ok(dev, result)
    s = st(env, r)
    assert (s["outcome"], s["commands"][0]["result_reason"]) == ("rejected", "receipt_not_confirmed")
    next_change_is_delivered(env)


def test_refused_receipt_then_not_applied(env):  # noqa: F811
    dev = env["dev"]
    r, _ = leased(env)
    approval.revoke_approval(env["who"]("approver"), r["plan_revision_id"])
    receipt = body(dev, r, "received")
    refused(post(dev, receipt))
    refused(post(dev, receipt))                                  # same answer to the retry
    assert reports(r) == []
    ok(dev, body(dev, r, "rejected", result_reason="receipt_refused_by_server"))
    assert st(env, r)["outcome"] == "rejected"
    next_change_is_delivered(env)


# ---------------------------------------------------------------- failure and restoring

@pytest.mark.parametrize("reached", ["applying", "applied_unverified"])
def test_failed_change_with_restored_settings_is_a_failure(env, reached):  # noqa: F811
    dev = env["dev"]
    r, lease = leased(env)
    ok(dev, body(dev, r, "received"), body(dev, r, "applying"))
    if reached == "applied_unverified":
        prof = dev.apply(lease["measurement_plan"])
        ok(dev, body(dev, r, reached, observed_profile_revision_id=prof))
        dev.send(prof, ["P8", "P13"])
        assert st(env, r)["outcome"] == "observed_synthetic"     # for a moment, truthfully
    restored = dev.profile(["P9"])
    reason = "verification_failed:ecu_no_response;previous_restored"
    failure = body(dev, r, "failed", result_reason=reason,
                   observed_profile_revision_id=restored)
    ok(dev, failure)
    dev.send(restored, ["P9"])
    assert post(dev, failure).json()["status"] == "already_recorded"
    s = st(env, r)
    c = s["commands"][0]
    assert (s["outcome"], c["result_reason"]) == ("failed", reason)
    assert c["stages"]["application"] == "failed"
    assert c["stages"]["quality"] == {"state": "not_applicable"}
    # A failure is final: a later success claim does not turn it around.
    refused(post(dev, body(dev, r, "verified", observed_profile_revision_id=restored)))
    # The same items can be asked for again; it is a new command, not a replay.
    again, _ = next_change_is_delivered(env, ("P8", "P13"))
    assert again["command_id"] != r["command_id"]


def test_after_applying_only_failed_or_unknown_ends_the_change(env):  # noqa: F811
    dev = env["dev"]
    r, _ = leased(env)
    ok(dev, body(dev, r, "received"), body(dev, r, "applying"))
    for state in ("rejected", "expired", "cancelled"):
        refused(post(dev, body(dev, r, state)))
    ok(dev, body(dev, r, "unknown", result_reason="interrupted_by_restart_from_applying"),
       body(dev, r, "failed", result_reason="checked_after_restart;previous_restored"))
    assert st(env, r)["outcome"] == "failed"


def test_report_waits_for_the_profile_registration(env):  # noqa: F811
    dev = env["dev"]
    r, lease = leased(env)
    ok(dev, body(dev, r, "received"), body(dev, r, "applying"))
    prof = str(uuid4())
    applied = body(dev, r, "applied_unverified", observed_profile_revision_id=prof)
    refused(post(dev, applied), 422, "UNKNOWN_PROFILE_REVISION")
    assert row(r)["status"] == "applying"                        # nothing was recorded
    items = [{k: p[k] for k in ("parameter_id", "name", "unit")}
             for p in lease["measurement_plan"]["parameters"]]
    assert dev.c.put(f"{URL}/profile-revisions/{prof}", headers=dev.h, json=dev.body(
        profile_revision_id=prof, logger_definition_fingerprint="synthetic-def",
        parameters=items)).status_code == 201
    ok(dev, applied)                                             # the identical report
    assert st(env, r)["outcome"] == "applied_not_observed"


# ---------------------------------------------------------------- long time offline

def offline_run(env, r, lease):  # noqa: F811
    """Everything the device journaled 18 minutes ago, not sent yet."""
    dev, t = env["dev"], now() - timedelta(minutes=18)
    prof = dev.apply(lease["measurement_plan"])
    kw = {"observed_profile_revision_id": prof}
    return prof, t, [body(dev, r, "received", t), body(dev, r, "applying", t),
                     body(dev, r, "applied_unverified", t + timedelta(seconds=1), **kw),
                     body(dev, r, "verified", t + timedelta(seconds=5), **kw)]


@pytest.mark.parametrize("records_first", [True, False])
def test_result_and_records_arriving_after_the_expiry(env, records_first):  # noqa: F811
    """The order in which records and reports arrive must not decide whether they count."""
    dev = env["dev"]
    r, lease = leased(env)
    age(r, 20)
    assert row(r)["expires_at"] < now()
    prof, t, journal = offline_run(env, r, lease)
    if records_first:
        dev.send(prof, ["P8", "P13"], captured_at=t + timedelta(minutes=2))
        ok(dev, *journal)
    else:
        ok(dev, *journal)
        assert st(env, r)["outcome"] == "applied_not_observed"
        dev.send(prof, ["P8", "P13"], captured_at=t + timedelta(minutes=2))
    s = st(env, r)
    assert (s["state"], s["outcome"]) == ("expired", "observed_synthetic")
    assert [post(dev, b).json()["status"] for b in journal] == ["already_recorded"] * 4
    assert len(reports(r)) == 4
    dev.reconcile(last_command_id=r["command_id"])
    next_change_is_delivered(env)


def test_records_from_before_the_change_never_count(env):  # noqa: F811
    dev = env["dev"]
    prof = dev.profile(["P8", "P13"])
    # The device clock ran 10 minutes ahead, so this looks newer than the change.
    dev.send(prof, ["P8", "P13"], captured_at=now() + timedelta(minutes=10))
    r, _ = leased(env)
    dev.send(prof, ["P8", "P13"], captured_at=now() - timedelta(seconds=5))
    dev.send(prof, ["P8"])                                       # captured before `applied`
    ok(dev, body(dev, r, "received"), body(dev, r, "applying"),
       body(dev, r, "applied_unverified", observed_profile_revision_id=prof))
    s = st(env, r)
    assert s["outcome"] == "applied_not_observed"
    assert s["commands"][0]["stages"]["quality"]["missing_parameter_ids"] == ["P8", "P13"]
    dev.send(prof, ["P8"])
    assert st(env, r)["outcome"] == "applied_not_observed"       # not every item yet


def test_expired_before_applying_is_reported_as_expired(env):  # noqa: F811
    dev = env["dev"]
    r, _ = leased(env)
    age(r, 20)
    dev.reconcile()
    assert ask(env)["reason"] == "device_state_unresolved"
    ok(dev, body(dev, r, "received"), body(dev, r, "expired", result_reason="expired_before_apply"))
    assert st(env, r)["outcome"] == "expired"
    next_change_is_delivered(env)


# ---------------------------------------------------------------- stopping and scope

def _plan_revoked(env, r):  # noqa: F811
    approval.revoke_approval(env["who"]("approver"), r["plan_revision_id"])


def _permission_off(env, r):  # noqa: F811
    approval.set_device_delivery_mode(env["who"]("admin"), env["dev"].device, False)


def _claim_off(env, r):  # noqa: F811
    env["monkeypatch"].setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "false")


def _delivery_off(env, r):  # noqa: F811
    env["monkeypatch"].setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "false")


@pytest.mark.parametrize("stop", [_plan_revoked, _permission_off, _claim_off, _delivery_off])
def test_past_results_are_accepted_after_new_changes_were_stopped(env, stop):  # noqa: F811
    dev = env["dev"]
    r, lease = leased(env)
    ok(dev, body(dev, r, "received"))
    stop(env, r)
    prof = dev.apply(lease["measurement_plan"])
    kw = {"observed_profile_revision_id": prof}
    ok(dev, body(dev, r, "applying"), body(dev, r, "applied_unverified", **kw),
       body(dev, r, "verified", **kw))
    assert st(env, r)["outcome"] == "applied_not_observed"
    dev.reconcile(last_command_id=r["command_id"])
    assert dev.claim()["status"] == "none"


def test_reporting_does_not_get_around_authentication_or_scope(env):  # noqa: F811
    dev = env["dev"]
    r, _ = leased(env)
    ok(dev, body(dev, r, "received"))
    failure = body(dev, r, "failed", result_reason="synthetic")
    # The same vehicle after pairing again: a new device, which does not own the old command.
    other = make_device(env["client"], env["vehicle"])
    refused(post(other, {**failure, "device_id": other.device}), 404, "COMMAND_NOT_FOUND")
    refused(post(other, failure), 403, "DEVICE_SCOPE")
    refused(post(dev, {**failure, "vehicle_id": str(uuid4())}), 403, "DEVICE_SCOPE")
    sql("UPDATE v1_devices SET revoked_at=now() WHERE device_id=%s", dev.device)
    refused(post(dev, failure), 401, "UNAUTHORIZED")
    assert (row(r)["status"], reports(r)) == ("received", ["received"])
    # The revoked device's open command does not hold back the newly paired one.
    # It sends its own capabilities first, as after any registration (S11).
    other.capabilities([("P8", "verified_readable"), ("P13", "verified_readable")])
    approval.set_device_delivery_mode(env["who"]("admin"), other.device, True)
    assert ask(env)["device_id"] == other.device


# ---------------------------------------------------------------- after a manual resolution

@pytest.mark.parametrize("resolved", ["failed", "cancelled"])
def test_late_results_after_a_manual_resolution_change_nothing(env, resolved):  # noqa: F811
    dev = env["dev"]
    r, lease = leased(env)
    lapse(r)
    dev.reconcile()
    approval.resolve_unknown_command(env["who"]("approver"), r["command_id"], resolved,
                                     "checked on the device", True)
    new, _ = next_change_is_delivered(env)                       # the next change is running
    prof = dev.apply(lease["measurement_plan"])
    kw = {"observed_profile_revision_id": prof}
    late = [body(dev, r, "received"), body(dev, r, "applying"),
            body(dev, r, "applied_unverified", **kw), body(dev, r, "verified", **kw),
            body(dev, r, "unknown")]
    for b in late + late:                                        # retries get the same answer
        refused(post(dev, b))
    dev.send(prof, ["P8", "P13"])
    s = st(env, r)
    c = s["commands"][0]
    assert (s["outcome"], c["resolution"]["resolved_status"]) == (resolved, resolved)
    assert c["stages"]["quality"] == {"state": "not_applicable"} and reports(r) == []
    with pytest.raises(PlanError) as e:
        approval.resolve_unknown_command(env["who"]("approver"), r["command_id"], "failed", "again", True)
    assert e.value.code == "conflict"
    # The next change is untouched and finishes on its own.
    assert row(new)["status"] == "leased"
    ok(dev, body(dev, new, "received"), body(dev, new, "applying"),
       body(dev, new, "failed", result_reason="synthetic"))
    assert (st(env, new)["outcome"], st(env, r)["outcome"]) == ("failed", resolved)


# ---------------------------------------------------------------- applied, never confirmed

def test_missing_confirmation_holds_the_next_change_until_it_arrives(env):  # noqa: F811
    dev = env["dev"]
    r, lease = leased(env)
    kw = {"observed_profile_revision_id": dev.apply(lease["measurement_plan"])}
    ok(dev, body(dev, r, "received"), body(dev, r, "applying"), body(dev, r, "applied_unverified", **kw))
    waiting = ask(env, ["P8"])
    assert waiting["state"] == "queued"                          # accepted, but held back
    dev.reconcile()
    assert dev.claim()["status"] == "none" and st(env, waiting)["outcome"] == "waiting_for_device"
    ok(dev, body(dev, r, "verified", **kw))
    assert dev.claim()["command"]["command_id"] == waiting["command_id"]


def test_missing_confirmation_after_the_expiry_is_named_and_can_be_resolved(env):  # noqa: F811
    dev = env["dev"]
    r, lease = leased(env)
    kw = {"observed_profile_revision_id": dev.apply(lease["measurement_plan"])}
    ok(dev, body(dev, r, "received"), body(dev, r, "applying"), body(dev, r, "applied_unverified", **kw))
    age(r, 20)
    no = ask(env, ["P8"])
    assert (no["reason"], no["command_id"]) == ("device_state_unresolved", r["command_id"])
    approval.resolve_unknown_command(env["who"]("approver"), r["command_id"], "failed", "checked", True)
    next_change_is_delivered(env)
