"""S12 #76 #94: display preset delivery (contract docs/interfaces/display_delivery_v1.md).

Synthetic mock device on PostgreSQL 16 only; no vehicle, ECU or phone is involved.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from product_v1 import display, measurement, sensors, store
from product_v1.admin_api.app import create_app
from product_v1.admin_api.routers import plans as plans_router
from product_v1.api import DisplayClaimRequest, DisplayReportRequest
from product_v1.display import presets
from product_v1.measurement.errors import PlanError
from admin_api_keys import env_for, install_signer, signed
from tests.test_product_v1_admin_api_plans import FakeAudit
from tests.test_product_v1_direct_change import ask as measure, deliver, sql
from tests.test_product_v1_measurement_delivery import URL, env, make_device  # noqa: F401

EXAMPLES = Path(__file__).resolve().parents[1] / "docs/interfaces/examples/display_v1"


def example(name):
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


def ask(env, preset_id="engine", who=None, **kw):  # noqa: F811
    if "widgets" in kw:
        preset_id = None
    return display.request_display_change(who or env["who"]("planner"), env["vehicle"],
                                          preset_id, **kw)


def st(env, r=None):  # noqa: F811
    return display.get_display_status(env["who"]("reader"), env["vehicle"],
                                      r and r["display_request_id"])


def outcome(env, r):  # noqa: F811
    q = st(env, r)["request"]
    return q["outcome"], q["reason"]


def claim(dev):
    r = dev.c.post(f"{URL}/display/claim", headers=dev.h, json=dev.body())
    assert r.status_code == 200, r.text
    return r.json()["display"]


def report(dev, offer, state, reason=None, **kw):
    if state == "applied":
        kw = {"displayed_preset_id": offer["preset"]["presetId"],
              "displayed_preset_version": offer["preset"]["version"], **kw}
    body = dev.body(**{"display_request_id": offer["display_request_id"], "report_id": str(uuid4()),
                       "state": state, "reported_at": datetime.now(timezone.utc).isoformat(),
                       **({"result_reason": reason} if reason else {}), **kw})
    return dev.c.post(f"{URL}/display/{offer['display_request_id']}/reports", headers=dev.h, json=body)


def code(resp):
    return resp.status_code, resp.json()["error"]["code"]


def expire(r):
    with store.connect() as db:
        db.execute("ALTER TABLE v1_display_requests DISABLE TRIGGER v1_display_requests_immutable")
        db.execute("""UPDATE v1_display_requests SET issued_at=now()-interval '2 h',
                      expires_at=now()-interval '1 s' WHERE display_request_id=%s""",
                   (r["display_request_id"],))
        db.execute("ALTER TABLE v1_display_requests ENABLE TRIGGER v1_display_requests_immutable")


def measurement_state(env):  # noqa: F811
    v = env["vehicle"]
    return [sql(f"SELECT * FROM {t} WHERE vehicle_id=%s ORDER BY 1", v)
            for t in ("v1_tasks", "v1_command_requests", "v1_profile_revisions", "v1_reconciliations")]


# ------------------------------------------------------------ contract examples

def test_examples_match_the_implementation():
    DisplayClaimRequest.model_validate(example("claim_request"))
    for name in ("report_held", "report_applied", "report_rejected", "report_expired"):
        DisplayReportRequest.model_validate(example(name))
    for name in ("offer_built_in", "offer_custom", "offer_after_measurement"):
        d = example(name)["display"]
        assert d["content_hash"] == store.digest(d["preset"])
    assert example("offer_built_in")["display"]["preset"] == presets.BUILT_IN["engine"]
    for name in ("offer_custom", "offer_after_measurement"):
        p = example(name)["display"]["preset"]
        items = [{k: v for k, v in w.items() if k != "scale"} for w in p["widgets"]]
        built, problems = presets.build_custom(p["name"], items, catalog())
        assert not problems and {**built, "version": p["version"]} == p


def catalog(**extra):
    entries = {pid: {"parameter_id": pid, "name": pid, "unit": spec[0], "sensor_kind": kind,
                     "availability": "defined"}
               for kind in ("gnss", "imu") for pid, spec in sensors.CATALOG[kind].items()}
    return presets.items({**entries, **extra})


def test_offer_has_exactly_the_documented_keys(env):  # noqa: F811
    ask(env)
    offer = claim(env["dev"])
    assert set(offer) == set(example("offer_built_in")["display"])
    assert offer["preset"] == presets.BUILT_IN["engine"]


# ------------------------------------------------------------ validation

@pytest.mark.parametrize("change,problem", [
    ({"style": "WEBVIEW"}, "UNKNOWN_STYLE"), ({"min": 150, "max": 150}, "INVALID_RANGE"),
    ({"min": float("nan"), "max": 1}, "INVALID_RANGE"), ({"max": 1e7}, "INVALID_RANGE"),
    ({"warnLow": 130}, "INVALID_WARNING_LEVEL"), ({"decimals": 5}, "INVALID_DECIMALS"),
    ({"decimals": True}, "INVALID_DECIMALS"), ({"staleAfterMs": 1}, "INVALID_STALE_TIME"),
    ({"unit": "psi"}, "UNIT_MISMATCH"), ({"unit": ["kPa"]}, "UNIT_MISMATCH"),
    ({"label": "https://example.invalid"}, "INVALID_LABEL"), ({"label": "<b>x</b>"}, "INVALID_LABEL"),
    ({"label": "x" * 25}, "INVALID_LABEL"), ({"label": 3}, "INVALID_LABEL"), ({"label": " "}, "INVALID_LABEL"),
    ({"imageUrl": "https://example.invalid"}, "UNKNOWN_FIELD"), ({"scale": 2}, "UNKNOWN_FIELD"),
    ({"parameterId": "ecu.nothing"}, "UNKNOWN_PARAMETER"), ({"parameterId": None}, "INVALID_WIDGET"),
    ({"parameterId": "gnss.altitude"}, "RANGE_REQUIRED"),
    ({"parameterId": "imu.accel_x", "label": "横G"}, "VEHICLE_AXIS_LABEL"),
])
def test_custom_item_is_checked(change, problem):
    built, problems = presets.build_custom("x", [{"parameterId": "ecu.boost", **change}], catalog())
    assert built is None and [p["code"] for p in problems] == [problem]


def test_custom_preset_defaults_units_and_limits():
    p, _ = presets.build_custom("x", [{"parameterId": "ecu.coolant_temp"}, {"parameterId": "gnss.speed"},
                                      {"parameterId": "ecu.boost", "min": 0, "max": 100}], catalog())
    assert [(w["unit"], w.get("scale")) for w in p["widgets"]] == [("°C", None), ("km/h", 3.6), ("kPa", None)]
    assert "warnHigh" not in p["widgets"][2] and p["widgets"][0]["warnHigh"] == 105
    # Another scale needs its own range; the km/h range would be wrong for m/s.
    assert presets.build_custom("x", [{"parameterId": "gnss.speed", "unit": "m/s"}], catalog())[1][0][
        "code"] == "RANGE_REQUIRED"
    w = {"parameterId": "ecu.boost"}
    for widgets, problem in (([], "WIDGET_COUNT"), ([w] * 13, "WIDGET_COUNT"), ("x", "WIDGET_COUNT"),
                             ([w, w], "DUPLICATE_PARAMETER"), ([3], "INVALID_WIDGET")):
        assert presets.build_custom("x", widgets, catalog())[1][0]["code"] == problem
    for name in ("", "x" * 41, "a\nb", 3):
        assert presets.build_custom(name, [w], catalog())[1][0]["code"] == "INVALID_NAME"


def test_vehicle_parameters_can_be_shown_and_unsupported_ones_cannot(env):  # noqa: F811
    env["dev"].capabilities([("P8", "verified_readable"), ("P7", "unsupported")])
    r = ask(env, widgets=[{"parameterId": "P8", "min": 0, "max": 9000}])
    assert r["accepted"] and r["preset"]["widgets"][0]["unit"] == "u"
    r = ask(env, widgets=[{"parameterId": "P7", "min": 0, "max": 1}])
    assert [p["code"] for p in r["problems"]] == ["UNSUPPORTED_PARAMETER"]
    options = display.list_display_options(env["who"]("reader"), env["vehicle"])
    assert {"P8", "ecu.boost", "imu.gyro_z"} <= {i["parameter_id"] for i in options["items"]}
    assert [p["preset_id"] for p in options["presets"]] == ["standard", "engine", "driving", "logger", "monitor"]


def test_monitor_is_delivered_and_an_older_app_may_refuse_it(env):  # noqa: F811
    r = ask(env, "monitor")
    offer = claim(env["dev"])
    assert (offer["source"], offer["preset"]) == ("built_in", presets.BUILT_IN["monitor"])
    assert [w["parameterId"] for w in offer["preset"]["widgets"]] == [
        "ecu.boost", "ecu.afr", "ecu.knock_correction", "ecu.iam", "ecu.ignition_timing", "ecu.intake_air_temp"]
    assert report(env["dev"], offer, "rejected", "display_preset_invalid").status_code == 200
    assert outcome(env, r) == ("rejected", "display_preset_invalid")
    r = ask(env, "monitor")
    assert report(env["dev"], claim(env["dev"]), "applied").status_code == 200
    assert outcome(env, r) == ("applied", None)


# ------------------------------------------------------------ delivery and results

def test_display_alone_reaches_applied_without_touching_measurement(env):  # noqa: F811
    deliver(env, measure(env))
    before = measurement_state(env)
    r = ask(env)
    assert (r["accepted"], r["state"], r["applied"]) == (True, "queued", False)
    assert outcome(env, r) == ("waiting_for_device", None)
    offer = claim(env["dev"])
    assert outcome(env, r) == ("fetched_by_device", None)
    assert claim(env["dev"]) == offer                       # a lost answer is simply fetched again
    assert report(env["dev"], offer, "held", "stop_state_unknown").status_code == 200
    assert outcome(env, r) == ("held", "stop_state_unknown") and claim(env["dev"]) == offer
    assert report(env["dev"], offer, "applied").json() == {"status": "recorded"}
    assert outcome(env, r) == ("applied", None) and claim(env["dev"]) is None
    assert st(env)["last_reported_display"]["preset_id"] == "engine"
    assert measurement_state(env) == before


def test_a_held_display_does_not_block_a_measurement_change(env):  # noqa: F811
    r = ask(env)
    offer = claim(env["dev"])
    report(env["dev"], offer, "held", "vehicle_moving")
    deliver(env, measure(env))                              # the unchanged measurement path
    assert outcome(env, r)[0] == "held" and claim(env["dev"]) == offer


def test_old_client_is_never_given_a_display(env):  # noqa: F811
    ask(env)
    env["dev"].reconcile()
    assert env["dev"].claim() == {"status": "none", "command": None}


def test_report_resend_is_idempotent_and_final_results_stay(env):  # noqa: F811
    r = ask(env)
    dev, offer = env["dev"], claim(env["dev"])
    same = {"report_id": str(uuid4()), "reported_at": "2026-12-22T00:00:00+00:00"}
    assert report(dev, offer, "applied", **same).json() == {"status": "recorded"}
    assert report(dev, offer, "applied", **same).json() == {"status": "already_recorded"}
    assert code(report(dev, offer, "applied", "already_active", **same)) == (409, "REPORT_ID_CONFLICT")
    assert report(dev, offer, "applied").status_code == 200
    for state in ("held", "failed", "expired"):
        assert code(report(dev, offer, state, "x")) == (409, "DISPLAY_STATE_CONFLICT")
    assert outcome(env, r)[0] == "applied"


def test_rejected_display_reports_the_one_still_shown(env):  # noqa: F811
    r = ask(env)
    offer = claim(env["dev"])
    report(env["dev"], offer, "rejected", "display_preset_invalid",
           displayed_preset_id="standard", displayed_preset_version=1)
    assert outcome(env, r) == ("rejected", "display_preset_invalid")
    assert st(env, r)["last_reported_display"]["preset_id"] == "standard"


def test_malformed_reports_are_refused(env):  # noqa: F811
    r = ask(env, widgets=[{"parameterId": "ecu.boost"}])
    dev = env["dev"]
    fake = {"display_request_id": r["display_request_id"], "preset": r["preset"]}
    assert code(report(dev, fake, "applied")) == (404, "DISPLAY_NOT_FOUND")     # never fetched
    offer = claim(dev)
    assert report(dev, offer, "held").status_code == 422                        # reason required
    assert report(dev, offer, "failed", "position 35.0,139.0").status_code == 422
    assert report(dev, offer, "applied", displayed_preset_id=None).status_code == 422
    for wrong in ({"displayed_preset_id": "standard"}, {"displayed_preset_version": 99}):
        assert code(report(dev, offer, "applied", **wrong)) == (422, "DISPLAYED_PRESET_MISMATCH")
    assert outcome(env, r)[0] == "fetched_by_device"


def test_built_in_may_be_shown_in_the_apps_own_version(env):  # noqa: F811
    ask(env)
    assert report(env["dev"], claim(env["dev"]), "applied", displayed_preset_version=2).status_code == 200


def test_expired_request_is_not_offered_and_hold_is_refused(env):  # noqa: F811
    r = ask(env)
    dev, offer = env["dev"], claim(env["dev"])
    expire(r)
    assert outcome(env, r) == ("expired", "expired")
    assert code(report(dev, offer, "held", "vehicle_moving")) == (409, "DISPLAY_NOT_OPEN")
    assert claim(dev) is None
    assert report(dev, offer, "expired", "expired_while_held").status_code == 200
    assert outcome(env, r) == ("expired", "expired_while_held")
    assert ask(env)["state"] == "queued"                    # the next request is free


def test_newer_request_supersedes_and_a_late_result_is_kept(env):  # noqa: F811
    dev = env["dev"]
    old = ask(env)
    offer = claim(dev)
    new = ask(env, "driving")
    assert new["superseded_request_id"] == old["display_request_id"]
    assert outcome(env, old) == ("superseded", "replaced_by_newer_request")
    assert code(report(dev, offer, "held", "vehicle_moving")) == (409, "DISPLAY_NOT_OPEN")
    assert report(dev, offer, "applied").status_code == 200  # it had already switched
    assert outcome(env, old) == ("applied", None)
    assert claim(dev)["display_request_id"] == new["display_request_id"]


def test_retry_and_concurrent_requests_queue_once(env):  # noqa: F811
    with ThreadPoolExecutor(4) as ex:
        got = list(ex.map(lambda _: ask(env, widgets=[{"parameterId": "ecu.boost"}]), range(4)))
    assert len({g["display_request_id"] for g in got}) == 1
    assert sorted(g["state"] for g in got) == ["already_requested"] * 3 + ["queued"]


def test_custom_version_grows_only_with_new_content(env):  # noqa: F811
    boost, iam = [{"parameterId": "ecu.boost"}], [{"parameterId": "ecu.iam"}]
    versions = [ask(env, widgets=w, name=n)["preset"]["version"] for w, n in (
        (boost, "a"), (iam, "a"), (iam, "b"))]
    ask(env)                                                # a built-in in between
    versions.append(ask(env, widgets=iam, name="b")["preset"]["version"])
    versions.append(ask(env, widgets=boost, name="a")["preset"]["version"])
    assert versions == [1, 2, 3, 3, 4]


def test_cancel(env):  # noqa: F811
    r = ask(env)
    offer = claim(env["dev"])
    who, v, rid = env["who"]("planner"), env["vehicle"], r["display_request_id"]
    assert display.cancel_display_request(who, v, rid)["state"] == "cancelled"
    assert claim(env["dev"]) is None and outcome(env, r) == ("cancelled", "cancelled_by_requester")
    with pytest.raises(PlanError) as e:
        display.cancel_display_request(who, v, rid)
    assert e.value.code == "conflict"
    assert code(report(env["dev"], offer, "held", "vehicle_moving")) == (409, "DISPLAY_NOT_OPEN")


# ------------------------------------------------------------ linked to a measurement change

def test_linked_display_waits_for_the_verified_measurement(env):  # noqa: F811
    m = measure(env)
    r = ask(env, after_plan_revision_id=m["plan_revision_id"])
    assert outcome(env, r)[0] == "waiting_for_measurement" and claim(env["dev"]) is None
    deliver(env, m, upto="applied_unverified")
    assert claim(env["dev"]) is None
    env["dev"].report(m["command_id"], "verified",
                      observed_profile_revision_id=env["dev"].profile(["P8", "P13"]))
    offer = claim(env["dev"])
    assert offer["after_plan_revision_id"] == m["plan_revision_id"]
    # Linking to a plan that is already verified works too.
    assert ask(env, "logger", after_plan_revision_id=m["plan_revision_id"])["accepted"]


@pytest.mark.parametrize("states", [["rejected"], ["received", "applying", "failed"]])
def test_failed_measurement_keeps_the_display(env, states):  # noqa: F811
    m = measure(env)
    r = ask(env, after_plan_revision_id=m["plan_revision_id"])
    env["dev"].reconcile()
    env["dev"].claim()
    for s in states:
        assert env["dev"].report(m["command_id"], s).status_code == 200
    assert outcome(env, r) == ("cancelled", "measurement_not_applied")
    assert claim(env["dev"]) is None and outcome(env, r) == ("cancelled", "measurement_not_applied")
    assert ask(env, after_plan_revision_id=m["plan_revision_id"])["reason"] == "linked_plan_not_available"


def test_unknown_measurement_waits_and_replaced_one_closes(env):  # noqa: F811
    m = measure(env)
    r = ask(env, after_plan_revision_id=m["plan_revision_id"])
    deliver(env, m, upto="applying")
    env["dev"].report(m["command_id"], "unknown")
    assert outcome(env, r)[0] == "waiting_for_measurement" and claim(env["dev"]) is None
    env["dev"].report(m["command_id"], "verified",
                      observed_profile_revision_id=env["dev"].profile(["P8", "P13"]))
    report(env["dev"], claim(env["dev"]), "held", "vehicle_moving")
    measure(env, ["P8"])
    assert outcome(env, r) == ("cancelled", "measurement_replaced") and claim(env["dev"]) is None


def test_link_must_be_a_plan_sent_to_this_device(env):  # noqa: F811
    draft = measurement.create_plan_draft(env["who"]("planner"), env["vehicle"], "x",
                                          [{"parameter_id": "P8", "rate_hz": 2}], None, 3600)
    for plan in (str(uuid4()), draft["plan_revision_id"]):
        assert ask(env, after_plan_revision_id=plan)["reason"] == "linked_plan_not_available"


# ------------------------------------------------------------ permission, scope, stop

def test_refusals_change_nothing(env):  # noqa: F811
    r = ask(env)
    mp, dev = env["monkeypatch"], env["dev"]
    assert ask(env, "nothing")["problems"][0]["code"] == "UNKNOWN_PRESET"
    assert ask(env, device_id=str(uuid4()))["reason"] == "device_not_permitted"
    for flag in ("ROMLOGGER_ENABLE_COMMAND_CLAIM", "ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"):
        mp.setenv(flag, "false")
        assert ask(env)["reason"] == "delivery_disabled" and claim(dev) is None
        mp.setenv(flag, "true")
    assert outcome(env, r)[0] == "waiting_for_device"
    offer = claim(dev)
    sql("UPDATE v1_devices SET plan_delivery_mode=NULL WHERE device_id=%s", dev.device)
    assert ask(env)["reason"] == "no_permitted_device" and claim(dev) is None
    assert report(dev, offer, "applied").status_code == 200  # a stop never discards results
    sql("UPDATE v1_devices SET revoked_at=now() WHERE device_id=%s", dev.device)
    assert dev.c.post(f"{URL}/display/claim", headers=dev.h, json=dev.body()).status_code == 401
    assert report(dev, offer, "applied").status_code == 401


def test_pending_stop_blocks_request_and_delivery(env):  # noqa: F811
    m = measure(env)
    deliver(env, m)
    ask(env)
    sql("""INSERT INTO v1_command_requests(command_id,vehicle_id,device_id,task_id,plan_revision_id,
             approval_scope_id,action,expires_at)
           SELECT gen_random_uuid(),vehicle_id,device_id,task_id,plan_revision_id,approval_scope_id,
             'suspend_ai_changes',now()+interval '5 min' FROM v1_command_requests WHERE command_id=%s""",
        m["command_id"])
    assert claim(env["dev"]) is None and ask(env, "driving")["reason"] == "safety_command_pending"


def test_other_devices_and_accounts_are_refused(env):  # noqa: F811
    ask(env)
    dev, offer = env["dev"], claim(env["dev"])
    other = make_device(env["client"], env["vehicle"])
    assert claim(other) is None
    assert code(report(other, offer, "applied")) == (404, "DISPLAY_NOT_FOUND")
    r = dev.c.post(f"{URL}/display/claim", headers=dev.h, json={**dev.body(), "device_id": other.device})
    assert code(r) == (403, "DEVICE_SCOPE")
    for role, vehicle, want in (("reader", env["vehicle"], "forbidden"), ("planner", uuid4(), "not_found")):
        with pytest.raises(PlanError) as e:
            display.request_display_change(env["who"](role), vehicle, "engine")
        assert e.value.code == want
    for kw in ({"preset_id": None}, {"widgets": [], "preset_id": "engine"}, {"preset_id": "engine", "name": "x"},
               {"preset_id": "engine", "expires_in_seconds": 59}, {"preset_id": "engine", "expires_in_seconds": 86401}):
        with pytest.raises(PlanError) as e:
            display.request_display_change(env["who"]("planner"), env["vehicle"], **kw)
        assert e.value.code == "invalid_argument"


def test_several_permitted_devices_must_be_named(env):  # noqa: F811
    other = make_device(env["client"], env["vehicle"])
    sql("UPDATE v1_devices SET plan_delivery_mode='simulated' WHERE device_id=%s", other.device)
    assert ask(env)["reason"] == "device_ambiguous"
    a, b = ask(env, device_id=env["dev"].device), ask(env, "driving", device_id=other.device)
    assert (claim(env["dev"])["display_request_id"], claim(other)["display_request_id"]) == (
        a["display_request_id"], b["display_request_id"])


def test_items_are_checked_against_the_target_device_only(env):  # noqa: F811
    other = make_device(env["client"], env["vehicle"])
    sql("UPDATE v1_devices SET plan_delivery_mode='simulated' WHERE device_id=%s", other.device)
    other.capabilities([("P77", "verified_readable")])      # the newest list of the vehicle
    want = {"P8": env["dev"].device, "P77": other.device}
    for pid, owner in want.items():
        for device in want.values():
            r = ask(env, widgets=[{"parameterId": pid, "min": 0, "max": 1}], device_id=device)
            if device == owner:
                assert r["accepted"], r
            else:
                assert r["problems"] == [{"code": "UNKNOWN_PARAMETER", "parameter_id": pid}]


def test_stored_content_and_reports_are_immutable(env):  # noqa: F811
    r = ask(env)
    report(env["dev"], claim(env["dev"]), "applied")
    for stmt in ("UPDATE v1_display_requests SET expires_at=expires_at+interval '1 h' WHERE display_request_id=%s",
                 "DELETE FROM v1_display_requests WHERE display_request_id=%s",
                 "UPDATE v1_display_reports SET state='failed' WHERE display_request_id=%s"):
        with pytest.raises(psycopg.errors.RestrictViolation):
            sql(stmt, r["display_request_id"])


# ------------------------------------------------------------ management API (Web Console)

def test_admin_api(env):  # noqa: F811
    mp, v = env["monkeypatch"], str(env["vehicle"])
    env_for(mp)
    audit = FakeAudit()
    mp.setattr(plans_router, "_audit_mod", audit)
    with TestClient(create_app()) as admin:
        install_signer(admin)
        h, base = signed(), "/admin/v1/display"
        post = lambda path, body: admin.post(base + path, json=body, headers=h)  # noqa: E731
        get = lambda path, **q: admin.get(base + path, params=q, headers=h)      # noqa: E731
        assert len(get("/options", vehicle_id=v).json()["presets"]) == 5
        bad = post("/requests", {"vehicle_id": v, "widgets": [{"parameterId": "nope"}]})
        assert bad.status_code == 200 and bad.json()["reason"] == "validation_failed"
        r = post("/requests", {"vehicle_id": v, "preset_id": "driving"}).json()
        assert r["accepted"] and r["audit_recorded"]
        rid = r["display_request_id"]
        assert [x["display_request_id"] for x in get("/requests", vehicle_id=v).json()["requests"]] == [rid]
        assert get(f"/requests/{rid}", vehicle_id=v).json()["request"]["can_cancel"] is True
        assert post(f"/requests/{rid}/cancel", {"vehicle_id": v}).json()["state"] == "cancelled"
        assert post(f"/requests/{rid}/cancel", {"vehicle_id": v}).status_code == 409
        assert post("/requests", {"vehicle_id": v, "script": "x"}).status_code == 422
        assert post("/requests", {"vehicle_id": str(uuid4()), "preset_id": "engine"}).status_code == 404
        assert get("/requests", vehicle_id=v, limit="x").status_code == 422
        assert admin.get(base + "/requests", params={"vehicle_id": v}).status_code == 401
    assert [(a[1], a[2], a[4]) for a in audit.rows] == [
        ("display.apply", "display_request", "denied:validation_failed"), ("display.apply", "display_request", "ok"),
        ("display.cancel", "display_request", "ok"), ("display.cancel", "display_request", "denied:conflict"),
        ("display.apply", "display_request", "denied:not_found")]
