"""M3.1 #154: direct measurement change (validate -> queue in one request).

Synthetic mock device on PostgreSQL 16 only; no vehicle, ECU or phone is involved.
"""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from product_v1 import measurement, store
from product_v1.measurement import approval, capacity, review
from product_v1.measurement.errors import PlanError
from product_v1.read_model._common import MAX_PARAMETER_IDS
from tests.test_product_v1_measurement_delivery import approved_plan, env, make_device  # noqa: F401


def sql(text, *args):
    with store.connect() as db:
        cur = db.execute(text, args)
        return cur.fetchall() if cur.description else None


def ask(env, params=("P8", "P13"), hz=2, **kw):  # noqa: F811
    who = kw.pop("who", None) or env["who"]("planner")
    items = [p if isinstance(p, dict) else {"parameter_id": p, "rate_hz": hz} for p in params]
    return measurement.request_measurement_change(who, env["vehicle"], "boost and IAM", items, **kw)


def st(env, r):  # noqa: F811
    return measurement.get_plan_status(env["who"]("reader"), env["vehicle"], r["plan_revision_id"])


def snapshot(env):  # noqa: F811
    """Everything a refused request must leave untouched."""
    v = env["vehicle"]
    return (sql("SELECT task_id,state FROM v1_tasks WHERE vehicle_id=%s ORDER BY 1", v),
            sql("SELECT command_id,status FROM v1_command_requests WHERE vehicle_id=%s ORDER BY 1", v),
            sql("SELECT count(*) AS n FROM v1_measurement_plans WHERE vehicle_id=%s", v))


def deliver(env, r, upto="verified"):  # noqa: F811
    dev, cid = env["dev"], r["command_id"]
    dev.reconcile()
    lease = dev.claim()["command"]
    assert lease["command_id"] == cid
    prof = None
    for state in ("received", "applying", "applied_unverified", "verified"):
        kw = {}
        if state.startswith(("applied", "verified")):
            prof = prof or dev.apply(lease["measurement_plan"])
            kw = {"observed_profile_revision_id": prof}
        assert dev.report(cid, state, **kw).status_code == 200
        if state == upto:
            break
    return prof


def test_one_request_reaches_the_device_and_the_observed_result(env):  # noqa: F811
    who = env["who"]("planner")
    r = ask(env, who=who)
    assert (r["accepted"], r["state"], r["applied"]) == (True, "queued", False)
    s = st(env, r)
    assert (s["outcome"], s["approval"]["basis"]) == ("waiting_for_device", "direct_request")
    prof = deliver(env, r)
    assert st(env, r)["outcome"] == "applied_not_observed"      # a device claim is not a measurement
    env["dev"].send(prof, ["P8", "P13"])
    assert st(env, r)["outcome"] == "observed_synthetic"
    # The record names the requester and says that nobody reviewed the plan.
    (d,) = sql("SELECT decided_by,reason FROM v1_plan_decisions WHERE plan_revision_id=%s", r["plan_revision_id"])
    assert d["decided_by"] == "direct:" + who.subject and "no human approval" in d["reason"]
    assert review.actor(d["decided_by"]) == {**review.actor(who.subject), "automatic": True}


def test_consecutive_changes_need_nothing_in_between(env):  # noqa: F811
    first = ask(env)
    deliver(env, first)
    second = ask(env, ["P8"])
    assert second["replaced_plan_revision_id"] == first["plan_revision_id"]
    deliver(env, second)
    assert st(env, first)["outcome"] == "applied_not_observed"


def test_a_newer_request_replaces_one_still_waiting(env):  # noqa: F811
    old, new = ask(env), ask(env, ["P8"])
    assert (st(env, old)["outcome"], st(env, new)["outcome"]) == ("cancelled", "waiting_for_device")
    deliver(env, new)


def test_retry_and_concurrent_requests_queue_once(env):  # noqa: F811
    with ThreadPoolExecutor(4) as ex:
        got = list(ex.map(lambda _: ask(env), range(4)))
    assert len({r["command_id"] for r in got}) == 1
    assert sorted(r["state"] for r in got) == ["already_requested"] * 3 + ["queued"]
    before = got[0]["expires_at"]
    assert ask(env)["expires_at"] == before                      # never extended


@pytest.mark.parametrize("params,hz,code", [
    (["P404"], 2, "UNKNOWN_PARAMETER"), (["P77"], 2, "UNSUPPORTED_PARAMETER"),
    (["P8"], 21, "RATE_TOO_HIGH"), (["P8"], 0.05, "RATE_TOO_LOW"), (["gnss.speed"], 0.1, "RATE_TOO_LOW"),
    ([f"X{i}" for i in range(8)], 9, "KLINE_CAPACITY"),
    ([f"X{i}" for i in range(65)], 1, "TOO_MANY_PARAMETERS"),
    ([{"parameter_id": "P8", "rate_hz": 2}, {"parameter_id": "P13", "rate_hz": 3}], None, "MIXED_RATES"),
])
def test_impossible_requests_are_explained_and_change_nothing(env, params, hz, code):  # noqa: F811
    env["dev"].capabilities([(f"X{i}", "verified_readable") for i in range(65)]
                            + [("P8", "verified_readable"), ("P13", "verified_readable"), ("P77", "unsupported")])
    current = ask(env, ["P8"])
    before = snapshot(env)
    r = ask(env, params, hz)
    assert (r["accepted"], r["reason"]) == (False, "validation_failed")
    assert code in {p["code"] for p in r["problems"]} and r["suggestions"]
    assert snapshot(env) == before
    assert st(env, current)["outcome"] == "waiting_for_device"


def test_unverified_items_are_accepted_with_a_warning(env):  # noqa: F811
    r = ask(env, ["P8", "P9"])
    assert r["accepted"] and [w["parameter_id"] for w in r["warnings"]] == ["P9"]


@pytest.mark.parametrize("count", [2, 64])
def test_omitted_ecu_rate_reaches_the_device_as_null(env, count):  # noqa: F811
    """No rate = the device reads as fast as it can. 64 items: no asked rate, so nothing to refuse."""
    ids = [f"X{i}" for i in range(count)]
    env["dev"].capabilities([(i, "verified_readable") for i in ids])
    r = ask(env, ids, None)
    assert r["accepted"] and [p["rate_hz"] for p in r["parameters"]] == [None] * count
    assert ask(env, ids, None)["state"] == "already_requested"
    env["dev"].reconcile()
    sent = env["dev"].claim()["command"]["measurement_plan"]["parameters"]
    assert [p["rate_hz"] for p in sent] == [None] * count


def test_naming_a_rate_after_an_omitted_one_is_a_new_change(env):  # noqa: F811
    free, named = ask(env, hz=None), ask(env, hz=5)
    assert named["state"] == "queued" and named["replaced_plan_revision_id"] == free["plan_revision_id"]


def test_omitted_ecu_rate_follows_a_named_one(env):  # noqa: F811
    """One polling cycle has one rate, and a rate that somebody asked for must be kept."""
    env["dev"].capabilities([(f"X{i}", "verified_readable") for i in range(20)])
    mixed = lambda hz: [{"parameter_id": "X0", "rate_hz": hz}] + [  # noqa: E731
        {"parameter_id": f"X{i}", "rate_hz": None} for i in range(1, 20)]
    r = ask(env, mixed(3) + [{"parameter_id": "gnss.speed", "rate_hz": None}])
    assert {p["rate_hz"] for p in r["parameters"] if p["sensor_kind"] == "ecu"} == {3.0}
    assert {p["rate_hz"] for p in r["parameters"] if p["sensor_kind"] == "gnss"} == {None}
    refused = ask(env, mixed(10))
    assert [p["code"] for p in refused["problems"]] == ["KLINE_CAPACITY"]
    assert "omit rate_hz" in refused["suggestions"][0]


def test_capacity_matches_the_android_estimate():
    # KLineCapacity.kt (rc.4): (13+4n bytes) * 10 bits / 4800 bps + 8 ms, 90 % of the maximum rate
    assert [capacity.recommended_max_hz(n) for n in (1, 5, 8, 10, 20, 40, 41, 64)] == [20.7, 11.7, 8.8, 7.6, 4.4, 2.4, 2.1, 1.4]


def test_every_kind_at_its_limit_fits_one_plan_and_one_status_answer(env):  # noqa: F811
    env["dev"].capabilities([(f"X{i}", "verified_readable") for i in range(64)])
    listed = measurement.list_plannable_parameters(env["who"]("reader"), env["vehicle"])
    ids = [p["parameter_id"] for p in listed["parameters"]]
    assert ask(env, ids, None)["accepted"] and len(ids) == listed["limits"]["max_total_parameters"]
    assert len(ids) <= MAX_PARAMETER_IDS


def _revoke_device(env):  # noqa: F811
    sql("UPDATE v1_devices SET revoked_at=now() WHERE device_id=%s", env["dev"].device)


def _permission_off(env):  # noqa: F811
    approval.set_device_delivery_mode(env["who"]("admin"), env["dev"].device, False)


def _switch_off(env):  # noqa: F811
    env["monkeypatch"].setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "false")


@pytest.mark.parametrize("change,reason", [(_revoke_device, "no_permitted_device"),
                                           (_permission_off, "no_permitted_device"),
                                           (_switch_off, "delivery_disabled")])
def test_no_delivery_without_permission(env, change, reason):  # noqa: F811
    change(env)
    before = snapshot(env)
    assert ask(env)["reason"] == reason
    assert snapshot(env) == before


def test_never_guesses_between_devices(env):  # noqa: F811
    other = make_device(env["client"], env["vehicle"])
    assert ask(env, device_id=other.device)["reason"] == "device_not_permitted"
    approval.set_device_delivery_mode(env["who"]("admin"), other.device, True)
    r = ask(env)
    assert r["reason"] == "device_ambiguous" and set(r["device_ids"]) == {other.device, env["dev"].device}
    other.capabilities([("P8", "verified_readable"), ("P13", "verified_readable")])
    assert ask(env, device_id=other.device)["device_id"] == other.device


def test_identity_role_and_vehicle_scope(env):  # noqa: F811
    for who, code in ((env["who"]("reader"), "forbidden"), (env["who"]("approver"), "forbidden")):
        with pytest.raises(PlanError) as e:
            ask(env, who=who)
        assert e.value.code == code
    foreign = {**env, "vehicle": uuid4()}
    with pytest.raises(PlanError) as e:
        ask(foreign, who=env["who"]("planner"))
    assert e.value.code == "not_found"


@pytest.mark.parametrize("state", ["leased", "received", "applying"])
def test_a_change_in_progress_is_not_disturbed(env, state):  # noqa: F811
    r = ask(env)
    if state == "leased":
        env["dev"].reconcile()
        env["dev"].claim()
    else:
        deliver(env, r, upto=state)
    before = snapshot(env)
    busy = ask(env, ["P8"])
    assert (busy["reason"], busy["command_id"]) == ("change_in_progress", r["command_id"])
    assert ask(env)["state"] == "already_requested"
    assert snapshot(env) == before


def test_unknown_result_blocks_until_settled(env):  # noqa: F811
    r = ask(env)
    env["dev"].reconcile()
    env["dev"].claim()
    sql("UPDATE v1_command_requests SET status='unknown' WHERE command_id=%s", r["command_id"])
    assert ask(env, ["P8"])["reason"] == ask(env)["reason"] == "device_state_unresolved"
    assert env["dev"].report(r["command_id"], "failed", result_reason="synthetic refusal").status_code == 200
    s = st(env, r)
    assert (s["outcome"], s["commands"][0]["result_reason"]) == ("failed", "synthetic refusal")
    assert ask(env)["state"] == "queued"


def test_lost_claim_response_is_reported_as_unresolved_not_as_waiting(env):  # noqa: F811
    """The device never saw the lease, so it cannot settle it; nothing is replayed or hidden."""
    r = ask(env)
    env["dev"].reconcile()
    env["dev"].claim()
    sql("UPDATE v1_command_requests SET lease_until=now()-interval '1 second' WHERE command_id=%s", r["command_id"])
    assert env["dev"].claim()["status"] == "none" and st(env, r)["outcome"] == "unknown"
    assert ask(env)["reason"] == "device_state_unresolved"
    approval.resolve_unknown_command(env["who"]("approver"), r["command_id"], "cancelled", "checked", True)
    assert ask(env)["state"] == "queued"


def test_manual_approval_also_closes_a_waiting_change(env):  # noqa: F811
    r = ask(env)
    approved_plan(env)
    assert st(env, r)["outcome"] == "cancelled"


def test_expired_request_is_not_delivered_and_can_be_repeated(env):  # noqa: F811
    r = ask(env, expires_in_seconds=60)
    sql("""UPDATE v1_command_requests SET issued_at=now()-interval '2 minutes',
           expires_at=now()-interval '1 second' WHERE command_id=%s""", r["command_id"])
    env["dev"].reconcile()
    assert env["dev"].claim()["status"] == "none" and st(env, r)["outcome"] == "expired"
    deliver(env, ask(env))


def test_owner_can_still_stop_a_direct_change(env):  # noqa: F811
    r = ask(env)
    env["dev"].reconcile()
    env["dev"].claim()
    approval.revoke_approval(env["who"]("approver"), r["plan_revision_id"])
    assert env["dev"].report(r["command_id"], "received").status_code == 409


def test_replaces_a_manually_approved_plan_and_respects_a_pending_stop(env):  # noqa: F811
    d, cmd = approved_plan(env, issue_to=env["dev"])
    (c,) = sql("SELECT * FROM v1_command_requests WHERE command_id=%s", cmd["command_id"])
    stop = uuid4()
    sql("""INSERT INTO v1_command_requests(command_id,vehicle_id,device_id,task_id,plan_revision_id,
             approval_scope_id,action,expires_at)
           VALUES (%s,%s,%s,%s,%s,%s,'suspend_ai_changes',now()+interval '5 minutes')""",
        stop, c["vehicle_id"], c["device_id"], c["task_id"], c["plan_revision_id"], c["approval_scope_id"])
    before = snapshot(env)
    assert ask(env, ["P8"])["reason"] == "safety_command_pending" and snapshot(env) == before
    sql("UPDATE v1_command_requests SET status='verified' WHERE command_id=%s", stop)
    assert ask(env, ["P8"])["replaced_plan_revision_id"] == d["plan_revision_id"]


@pytest.mark.parametrize("bad", [{"expires_in_seconds": 59}, {"expires_in_seconds": 86401},
                                 {"device_id": "x"}, {"params": []}])
def test_malformed_input(env, bad):  # noqa: F811
    with pytest.raises(PlanError) as e:
        ask(env, **bad)
    assert e.value.code == "invalid_argument"
