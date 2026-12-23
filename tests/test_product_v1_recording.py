"""Recording start, plans that wait for a recording, stop reason (contract recording_start_v1.md).

Synthetic mock device on PostgreSQL 16 only; no vehicle, ECU or phone is involved.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

import psycopg
import pytest

from product_v1 import display, recording, store
from product_v1.api import RecordingReportRequest
from product_v1.measurement import approval
from product_v1.measurement.errors import PlanError
from product_v1.recording.service import recording_state
from tests.test_product_v1_direct_change import ask as measure, deliver, sql, st as plan_status
from tests.test_product_v1_measurement_delivery import URL, env, make_device  # noqa: F401

DOC = Path(__file__).resolve().parents[1] / "docs/interfaces/recording_start_v1.md"


def ask(env, who=None, **kw):  # noqa: F811
    return recording.request_recording_start(who or env["who"]("planner"), env["vehicle"], **kw)


def st(env, r=None):  # noqa: F811
    return recording.get_recording_status(env["who"]("reader"), env["vehicle"],
                                          r and r["recording_request_id"])


def outcome(env, r):  # noqa: F811
    q = st(env, r)["request"]
    return q["outcome"], q["reason"]


def claim(dev):
    r = dev.c.post(f"{URL}/recording/claim", headers=dev.h, json=dev.body())
    assert r.status_code == 200, r.text
    return r.json()["recording"]


def report(dev, rid, state, reason=None, **kw):
    kw.setdefault("report_id", str(uuid4()))
    kw.setdefault("reported_at", datetime.now(timezone.utc).isoformat())
    if state == "started":
        kw.setdefault("run_id", str(uuid4()))
    if reason:
        kw["result_reason"] = reason
    return dev.c.post(f"{URL}/recording/{rid}/reports", headers=dev.h,
                      json=dev.body(recording_request_id=rid, state=state, **kw))


def code(resp):
    return resp.status_code, resp.json()["error"]["code"]


def expire(r):
    with store.connect() as db:
        db.execute("ALTER TABLE v1_recording_requests DISABLE TRIGGER v1_recording_requests_immutable")
        db.execute("""UPDATE v1_recording_requests SET issued_at=now()-interval '5 min',
                      expires_at=now()-interval '1 s' WHERE recording_request_id=%s""",
                   (r["recording_request_id"],))
        db.execute("ALTER TABLE v1_recording_requests ENABLE TRIGGER v1_recording_requests_immutable")


def status(dev, state, reason=None):
    body = dev.body(reported_at=datetime.now(timezone.utc).isoformat(), logger_state=state,
                    ecu_state="unknown", agent_version="synthetic", acquisition={"last_observed_at": None, "recent_hz": None, "drop_count": 0},
                    spool={"unacked_records": 0, "pending_bytes": 0})
    if reason is not None:
        body["logger_state_reason"] = reason
    return dev.c.post(f"{URL}/status", headers=dev.h, json=body)


def age_records(env, seconds):  # noqa: F811
    """Pretend that everything received so far arrived ``seconds`` ago."""
    with store.connect() as db:
        db.execute("SET LOCAL session_replication_role=replica")
        db.execute("UPDATE v1_records SET received_at=now()-make_interval(secs=>%s) WHERE vehicle_id=%s",
                   (seconds, env["vehicle"]))


# ------------------------------------------------------------ recording start

def test_request_is_fetched_waits_for_the_ecu_and_starts(env):  # noqa: F811
    dev = env["dev"]
    r = ask(env)
    assert (r["accepted"], r["state"], r["started"]) == (True, "queued", False)
    assert outcome(env, r) == ("waiting_for_device", None)
    d = claim(dev)
    assert set(d) == {"recording_request_id", "device_id", "vehicle_id", "action", "issued_at",
                      "expires_at", "age_seconds", "valid_for_seconds"}
    assert (d["recording_request_id"], d["action"]) == (r["recording_request_id"], "start")
    assert 0 <= d["age_seconds"] < 30 and abs(d["age_seconds"] + d["valid_for_seconds"] - 120) < 0.01
    assert outcome(env, r) == ("fetched_by_device", None)
    assert claim(dev)["recording_request_id"] == r["recording_request_id"]      # an offer, not a lease
    assert report(dev, r["recording_request_id"], "waiting_ecu").json() == {"status": "recorded"}
    assert outcome(env, r) == ("waiting_for_ecu", None) and claim(dev)
    dev.run = str(uuid4())
    assert report(dev, r["recording_request_id"], "started", run_id=dev.run).status_code == 200
    q = st(env, r)["request"]
    assert (q["outcome"], q["run_id"], q["data_received"]) == ("started", dev.run, False)
    assert claim(dev) is None
    dev.send(dev.profile(["P8"]), ["P8"], run=dev.run)
    assert st(env)["request"]["data_received"] is True


def test_retries_keep_one_request_and_its_expiry(env):  # noqa: F811
    with ThreadPoolExecutor(4) as ex:
        got = list(ex.map(lambda _: ask(env), range(4)))
    assert sorted(r["state"] for r in got) == ["already_requested"] * 3 + ["queued"]
    assert len({(r["recording_request_id"], r["expires_at"]) for r in got}) == 1


def test_an_expired_request_is_never_offered_and_a_new_one_can_follow(env):  # noqa: F811
    dev = env["dev"]
    r = ask(env)
    expire(r)
    assert outcome(env, r) == ("expired", "expired") and st(env, r)["request"]["fetched_at"] is None
    assert claim(dev) is None
    assert ask(env)["recording_request_id"] != r["recording_request_id"]
    assert code(report(dev, r["recording_request_id"], "started")) == (404, "RECORDING_NOT_FOUND")


def test_reports_crossing_the_expiry(env):  # noqa: F811
    dev, r = env["dev"], ask(env)
    claim(dev)
    expire(r)
    rid = r["recording_request_id"]
    assert code(report(dev, rid, "waiting_ecu")) == (409, "RECORDING_NOT_OPEN")
    assert claim(dev) is None and outcome(env, r)[0] == "expired"
    assert report(dev, rid, "started").status_code == 200          # it did start: the truth wins
    assert outcome(env, r) == ("started", None)
    assert code(report(dev, rid, "failed", "storage_error")) == (409, "RECORDING_STATE_CONFLICT")
    assert outcome(env, r) == ("started", None)


def test_report_retries_and_validation(env):  # noqa: F811
    dev, r = env["dev"], ask(env)
    claim(dev)
    rid = r["recording_request_id"]
    same = {"report_id": str(uuid4()), "reported_at": "2026-12-23T18:00:00+09:00"}
    reason = "stopped_by_user_after_request"
    assert report(dev, rid, "rejected", reason, **same).json() == {"status": "recorded"}
    assert report(dev, rid, "rejected", reason, **same).json() == {"status": "already_recorded"}
    assert code(report(dev, rid, "rejected", "wrong_target", **same)) == (409, "REPORT_ID_CONFLICT")
    assert outcome(env, r) == ("rejected", reason)
    for state, why, kw in (("started", None, {"run_id": None}), ("expired", None, {}),
                           ("failed", "Not allowed", {}), ("stopped", None, {}),
                           ("waiting_ecu", None, {"extra": 1})):
        assert report(dev, rid, state, why, **kw).status_code == 422
    other = make_device(env["client"], env["vehicle"])
    assert code(report(other, rid, "started")) == (404, "RECORDING_NOT_FOUND")
    assert claim(other) is None


def test_refusals_and_switches(env):  # noqa: F811
    dev, mp = env["dev"], env["monkeypatch"]
    r = ask(env)
    claim(dev)
    approval.set_device_delivery_mode(env["who"]("admin"), dev.device, False)
    assert ask(env)["reason"] == "no_permitted_device" and claim(dev) is None
    assert report(dev, r["recording_request_id"], "waiting_ecu").status_code == 200   # results still count
    approval.set_device_delivery_mode(env["who"]("admin"), dev.device, True)
    assert ask(env, device_id=str(uuid4()))["reason"] == "device_not_permitted"
    second = make_device(env["client"], env["vehicle"])
    approval.set_device_delivery_mode(env["who"]("admin"), second.device, True)
    assert ask(env)["reason"] == "device_ambiguous"
    assert ask(env, device_id=second.device)["accepted"]
    mp.setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "false")
    assert ask(env, device_id=dev.device)["reason"] == "delivery_disabled" and claim(dev) is None
    for bad in (29, 601, True, "120"):
        with pytest.raises(PlanError):
            ask(env, expires_in_seconds=bad)
    with pytest.raises(PlanError) as e:
        ask(env, who=env["who"]("reader"))
    assert e.value.code == "forbidden"
    with pytest.raises(PlanError):
        recording.get_recording_status(env["who"]("reader"), uuid4())


def test_a_pending_stop_holds_the_start(env):  # noqa: F811
    dev, change = env["dev"], measure(env)
    ask(env)
    sql("UPDATE v1_approval_scopes SET allowed_actions=array_append(allowed_actions,'suspend_ai_changes') "
        "WHERE vehicle_id=%s", env["vehicle"])
    sql("""INSERT INTO v1_command_requests(command_id,vehicle_id,device_id,task_id,plan_revision_id,
             approval_scope_id,action,issued_at,expires_at,status)
           SELECT gen_random_uuid(),vehicle_id,device_id,task_id,plan_revision_id,approval_scope_id,
             'suspend_ai_changes',issued_at,expires_at,'queued'
           FROM v1_command_requests WHERE command_id=%s""", change["command_id"])
    assert claim(dev) is None
    assert ask(env)["reason"] == "safety_command_pending"


def test_an_unknown_measurement_change_does_not_hold_the_start(env):  # noqa: F811
    change = measure(env)
    sql("UPDATE v1_command_requests SET status='unknown' WHERE command_id=%s", change["command_id"])
    assert ask(env)["accepted"] and claim(env["dev"])


def test_history_is_immutable(env):  # noqa: F811
    r = ask(env)
    claim(env["dev"])
    report(env["dev"], r["recording_request_id"], "waiting_ecu")
    for stmt in ("UPDATE v1_recording_requests SET expires_at=now()+interval '1 day'",
                 "DELETE FROM v1_recording_requests", "UPDATE v1_recording_reports SET state='started'",
                 "DELETE FROM v1_recording_reports"):
        with pytest.raises(psycopg.Error):
            sql(stmt + " WHERE recording_request_id=%s", r["recording_request_id"])


# ------------------------------------------------------------ plans wait for a recording

def test_a_plan_asked_while_stopped_is_applied_in_the_next_recording(env):  # noqa: F811
    dev = env["dev"]
    assert status(dev, "stopped", "stopped_by_user").status_code == 200
    r = measure(env)
    assert r["waiting_for_recording"] is True and "next recording" in r["message"]
    assert sql("SELECT extract(epoch FROM expires_at-issued_at)::int AS s FROM v1_command_requests "
               "WHERE command_id=%s", r["command_id"])[0]["s"] == 86400
    assert plan_status(env, r)["outcome"] == "waiting_for_recording"
    dev.run = None
    dev.reconcile()
    assert dev.claim()["command"] is None                       # Windows W1 pulls while stopped
    dev.run = str(uuid4())
    dev.reconcile()
    assert dev.claim()["command"] is None                       # recording, the ECU is silent
    assert plan_status(env, r)["outcome"] == "waiting_for_recording"
    status(dev, "logging")
    dev.start()
    assert plan_status(env, r)["outcome"] == "waiting_for_device"
    deliver(env, r)


def test_gnss_only_recording_does_not_release_an_ecu_plan(env):  # noqa: F811
    dev, r = env["dev"], measure(env)
    dev.run = str(uuid4())
    dev.send(dev.profile(["P8"]), ["P8"], run=dev.run)
    with store.connect() as db:
        db.execute("SET LOCAL session_replication_role=replica")
        db.execute("UPDATE v1_records SET sensor_kind='gnss' WHERE run_id=%s", (dev.run,))
    dev.reconcile()
    assert dev.claim()["command"] is None
    only_gnss = measure(env, ["gnss.speed"], 1)
    dev.reconcile()
    assert dev.claim()["command"]["command_id"] == only_gnss["command_id"] != r["command_id"]


def test_old_values_do_not_release_a_plan_but_a_lease_is_repeated(env):  # noqa: F811
    dev, r = env["dev"], measure(env)
    age_records(env, 31)
    dev.reconcile()
    assert dev.claim()["command"] is None
    dev.start()
    dev.reconcile()
    assert dev.claim()["command"]["command_id"] == r["command_id"]
    age_records(env, 600)
    assert dev.claim()["command"]["command_id"] == r["command_id"]


def test_expiry_follows_the_ecu_and_a_short_wait_is_replaced(env):  # noqa: F811
    short = measure(env)
    assert short["waiting_for_recording"] is False
    age_records(env, 121)
    long = measure(env)
    assert long["state"] == "queued" and long["replaced_plan_revision_id"] == short["plan_revision_id"]
    assert plan_status(env, short)["outcome"] == "cancelled"
    assert measure(env)["command_id"] == long["command_id"]
    env["dev"].start()
    assert measure(env)["command_id"] == long["command_id"]     # still fits: nothing to replace
    assert measure(env, ["P8"], expires_in_seconds=86400)["accepted"]
    with pytest.raises(PlanError):
        measure(env, expires_in_seconds=86401)


def test_a_linked_display_waits_as_long_as_its_plan(env):  # noqa: F811
    show = lambda **kw: display.request_display_change(  # noqa: E731
        env["who"]("planner"), env["vehicle"], "engine", **kw)
    seconds = lambda r: sql("SELECT extract(epoch FROM expires_at-issued_at)::int AS s "  # noqa: E731
                            "FROM v1_display_requests WHERE display_request_id=%s",
                            r["display_request_id"])[0]["s"]
    assert seconds(show(after_plan_revision_id=measure(env)["plan_revision_id"])) == 3600
    age_records(env, 121)
    assert seconds(show(after_plan_revision_id=measure(env)["plan_revision_id"])) > 86000
    assert seconds(show()) == 3600


# ------------------------------------------------------------ why it is not recording

@pytest.mark.parametrize("logger,reason,want", [
    ("stopped", "stopped_by_user", "stopped_by_user"), ("not_started", "waiting_for_ecu", "waiting_for_ecu"),
    ("logging", "waiting_for_ecu", "waiting_for_ecu"), ("logging", None, "recording"),
    ("stopped", None, "stopped"), ("error", None, "error")])
def test_recording_state(env, logger, reason, want):  # noqa: F811
    assert status(env["dev"], logger, reason).status_code == 200
    d = st(env)["device"]
    assert (d["recording_state"], d["logger_state"], d["logger_state_reason"]) == (want, logger, reason)
    sql("UPDATE v1_device_status SET received_at=now()-interval '121 s' WHERE device_id=%s", env["dev"].device)
    d = st(env)["device"]
    assert (d["recording_state"], d["logger_state"]) == ("unknown", logger) and d["received_at"]


def test_status_reason_format_and_missing_status(env):  # noqa: F811
    assert st(env) == {"request": None, "device": {
        "device_id": env["dev"].device, "recording_state": "unknown", "logger_state": None,
        "logger_state_reason": None, "reported_at": None, "received_at": None}}
    assert status(env["dev"], "stopped", "Bad reason").status_code == 422
    assert recording_state("unknown", None, True) == "unknown"


def test_contract_example_matches_the_answer(env):  # noqa: F811
    example = json.loads(re.search(r"```json\n(.*?)```", DOC.read_text(encoding="utf-8"), re.S)[1])
    ask(env)
    assert set(example["recording"]) == set(claim(env["dev"]))
    assert set(RecordingReportRequest.model_fields) == {
        "protocol_version", "device_id", "vehicle_id", "recording_request_id", "report_id", "state",
        "result_reason", "run_id", "reported_at"}
