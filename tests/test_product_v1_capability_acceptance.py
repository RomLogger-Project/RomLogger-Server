"""S11-B: capability snapshot (IF-004) from pairing to an observed change.

Everything a device does goes through the public Agent API v1; no snapshot row is inserted by
the test. Synthetic device on disposable PostgreSQL 16 only; no vehicle, ECU or phone.
"""
import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from product_v1 import enrollment, measurement, read_model, store
from product_v1.api import app
from product_v1.measurement import approval
from product_v1.principal import Principal
from tests.test_product_v1_measurement_delivery import CONTRACT, URL, MockDevice

EXAMPLE = json.loads((Path(__file__).resolve().parents[1] /
                      "docs/interfaces/examples/capability_snapshot_v1.json").read_text(encoding="utf-8"))
UTC = timezone.utc


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv(enrollment.SECRET_ENV, "ci_only_enrollment_secret_" + "x" * 32)
    monkeypatch.setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
    monkeypatch.setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
    store.require_schema()
    enrollment.reset_rate_limit()
    with TestClient(app, base_url="https://testserver") as client:
        yield World(client)
    enrollment.reset_rate_limit()


class World:
    def __init__(self, client):
        self.client, self.vehicle = client, self.new_vehicle()

    def new_vehicle(self):
        vid = uuid4()
        with store.connect() as db:
            db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                       (vid, "Synthetic vehicle S11-B"))
        return vid

    def who(self, *roles, vehicle=None):
        return Principal("test|" + uuid4().hex, frozenset(roles), frozenset({vehicle or self.vehicle}))

    def pair(self, vehicle=None, permit=True):
        """New device through the real pairing exchange; delivery is OFF until the owner permits it."""
        vehicle = vehicle or self.vehicle
        code = enrollment.issue_code(vehicle)["pairing_code"]
        got = self.client.post(f"{URL}/enrollment/exchange", json={"code": code})
        assert got.status_code == 201, got.text
        b = got.json()
        dev = MockDevice(self.client, b["vehicle_id"], b["device_id"], b["device_token"])
        if permit:
            approval.set_device_delivery_mode(self.who("admin", vehicle=vehicle), dev.device, True)
        return dev

    def listed(self):
        r = measurement.list_plannable_parameters(self.who("reader"), self.vehicle, "ecu")
        return r["capability_snapshot_id"], {p["parameter_id"]: p for p in r["parameters"]}

    def ask(self, *pids, **kw):
        return measurement.request_measurement_change(
            self.who("planner"), self.vehicle, "synthetic S11-B",
            [{"parameter_id": p, "rate_hz": None} for p in pids], **kw)


def body(dev, params=None, at=None, **kw):
    b = copy.deepcopy(EXAMPLE)
    b.update(device_id=dev.device, vehicle_id=dev.vehicle,
             observed_at=(at or datetime.now(UTC)).isoformat(), **kw)
    if params is not None:
        b["parameters"] = [{"parameter_id": p, "name": "Synthetic " + p, "unit": "u",
                            "availability": a, "evidence": "synthetic"} for p, a in params]
    return b


def put(dev, b, sid=None):
    sid = sid or str(uuid4())
    return sid, dev.c.put(f"{URL}/capability-snapshots/{sid}", headers=dev.h, json=b)


def register(dev, *args, **kw):
    sid, r = put(dev, body(dev, *args, **kw))
    assert r.status_code == 201, r.text
    return sid


def codes(refusal):
    assert (refusal["accepted"], refusal["reason"]) == (False, "validation_failed"), refusal
    return {p["code"] for p in refusal["problems"]}


def test_published_example_matches_the_openapi_contract():
    schema = {"$ref": "#/components/schemas/CapabilitySnapshotRequest", "components": CONTRACT["components"]}
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(EXAMPLE)


def test_new_device_from_pairing_to_observed_change(world):
    dev = world.pair()
    # Not registered yet: no ECU item is offered or accepted, and the reason is actionable.
    assert world.listed() == (None, {})
    refused = world.ask("P8")
    assert codes(refused) == {"UNKNOWN_PARAMETER"}
    assert any("has not reported" in s for s in refused["suggestions"])

    sid = register(dev)
    got, items = world.listed()
    assert got == sid
    assert {k: (v["unit"], v["availability"], v["verified"]) for k, v in items.items()} == {
        "P8": ("rpm", "verified_readable", True), "P9": ("km/h", "possibly_supported", False),
        "P11": ("C", "defined", False), "P77": ("%", "unsupported", False)}
    assert codes(world.ask("P77")) == {"UNSUPPORTED_PARAMETER"}

    dev.start()                                               # plans wait until ECU values arrive
    r = world.ask("P8", "P9")
    assert r["accepted"] and [w["parameter_id"] for w in r["warnings"]] == ["P9"]
    outcome = lambda: measurement.get_plan_status(  # noqa: E731
        world.who("reader"), world.vehicle, r["plan_revision_id"])["outcome"]
    assert outcome() == "waiting_for_device"
    dev.reconcile()
    plan = dev.claim()["command"]["measurement_plan"]
    assert plan["capability_snapshot_id"] == sid
    assert [(p["parameter_id"], p["unit"]) for p in plan["parameters"]] == [("P8", "rpm"), ("P9", "km/h")]
    prof = dev.apply(plan)
    for state in ("received", "applying"):
        assert dev.report(r["command_id"], state).status_code == 200
    assert dev.report(r["command_id"], "applied_unverified", observed_profile_revision_id=prof).status_code == 200
    assert outcome() == "applied_not_observed"
    dev.send(prof, ["P8", "P9"])
    assert outcome() == "observed_synthetic"
    # Observing an item never edits the snapshot: only a newer snapshot changes its availability.
    assert world.listed()[1]["P9"]["verified"] is False


def test_resend_is_idempotent_and_an_update_needs_a_new_id(world):
    dev = world.pair()
    b = body(dev)
    sid, first = put(dev, b)
    assert (first.status_code, first.json()["status"]) == (201, "registered")
    _, again = put(dev, b, sid)
    assert (again.status_code, again.json()["status"]) == (200, "already_registered")
    changed = copy.deepcopy(b)
    changed["parameters"][1]["availability"] = "verified_readable"
    _, conflict = put(dev, changed, sid)
    assert (conflict.status_code, conflict.json()["error"]["code"]) == (409, "CAPABILITY_SNAPSHOT_CONFLICT")
    assert world.listed()[1]["P9"]["verified"] is False
    changed["observed_at"] = datetime.now(UTC).isoformat()
    new, r = put(dev, changed)
    assert r.status_code == 201
    assert world.listed()[0] == new and world.listed()[1]["P9"]["verified"] is True


def test_new_snapshot_replaces_the_whole_list(world):
    dev = world.pair()
    register(dev, [("P8", "verified_readable"), ("P9", "verified_readable")])
    register(dev, [("P8", "defined")], definition_fingerprint="synthetic-other-definition")
    _, items = world.listed()
    assert set(items) == {"P8"} and items["P8"]["verified"] is False      # e.g. another ECU or definition
    empty = register(dev, [])
    assert world.listed() == (empty, {})


def test_late_older_snapshot_does_not_win(world):
    dev, now = world.pair(), datetime.now(UTC)
    current = register(dev, [("P8", "verified_readable")], now)
    register(dev, [("P9", "verified_readable")], now - timedelta(hours=3))
    assert world.listed()[0] == current
    assert codes(world.ask("P9")) == {"UNKNOWN_PARAMETER"}


def test_a_wrong_device_clock_does_not_freeze_the_list(world):
    dev, now = world.pair(), datetime.now(UTC)
    register(dev, [("P8", "verified_readable")], now + timedelta(days=400))
    fixed = register(dev, [("P9", "verified_readable")], now + timedelta(seconds=1))
    assert world.listed()[0] == fixed


def test_a_change_is_checked_against_the_device_that_will_apply_it(world):
    phone, other = world.pair(), world.pair(permit=False)
    mine = register(phone, [("P8", "verified_readable")])
    register(other, [("E1", "verified_readable")])           # newer, but not the target
    assert world.listed()[0] == mine and set(world.listed()[1]) == {"P8"}
    assert codes(world.ask("E1")) == {"UNKNOWN_PARAMETER"}
    assert world.ask("P8")["accepted"]


def test_before_the_owner_permits_a_device_impossible_items_are_still_explained(world):
    dev = world.pair(permit=False)
    assert world.ask("P8")["reason"] == "no_permitted_device"     # nothing reported either
    register(dev)
    assert codes(world.ask("P77")) == {"UNSUPPORTED_PARAMETER"}
    assert world.ask("P8")["reason"] == "no_permitted_device"


def test_several_permitted_devices_use_their_own_lists(world):
    a, b = world.pair(), world.pair()
    register(a, [("P8", "verified_readable")])
    register(b, [("E1", "verified_readable")])
    assert world.ask("P8")["reason"] == "device_ambiguous"
    assert codes(world.ask("P8", device_id=b.device)) == {"UNKNOWN_PARAMETER"}
    assert world.ask("P8", device_id=a.device)["accepted"]


def test_revoked_device_loses_access_and_its_list(world):
    old = world.pair()
    b = body(old, [("P8", "verified_readable")])
    put(old, b)
    with store.connect() as db:
        db.execute("UPDATE v1_devices SET revoked_at=now() WHERE device_id=%s", (old.device,))
    assert put(old, body(old))[1].status_code == 401
    assert world.listed() == (None, {})
    assert world.ask("P8")["reason"] == "no_permitted_device"
    new = world.pair()                                        # re-paired phone starts from its own list
    assert world.listed() == (None, {})
    sid = register(new, [("P9", "defined")])
    assert world.listed()[0] == sid


def test_other_vehicle_cannot_be_written_or_read(world):
    dev, elsewhere = world.pair(), world.new_vehicle()
    stranger = world.pair(elsewhere)
    for field, value in (("vehicle_id", str(elsewhere)), ("device_id", stranger.device)):
        r = put(dev, {**body(dev), field: value})[1]
        assert (r.status_code, r.json()["error"]["code"]) == (403, "DEVICE_SCOPE")
    b = body(stranger)
    sid, _ = put(stranger, b)
    assert put(dev, body(dev), sid)[1].status_code == 409     # an ID in use elsewhere stays untouched
    assert world.listed() == (None, {})
    with pytest.raises(measurement.PlanError) as e:
        measurement.list_plannable_parameters(world.who("reader"), elsewhere)
    assert e.value.code == "not_found"


@pytest.mark.parametrize("change", [
    {"parameters": None}, {"observed_at": "2026-12-22T00:00:00"},
    {"extra": 1}, {"logger_version": ""}, {"definition_fingerprint": "x" * 257}, {"parameters": "many"},
    {"availability": "readable"}, {"unit": None}, {"unit": "u" * 65}, {"name": ""}, {"evidence": "e" * 513},
])
def test_malformed_snapshots_are_refused_whole(world, change):
    dev = world.pair()
    b = body(dev)
    for k, v in change.items():
        if v == "many":
            b[k] = [{**b["parameters"][0], "parameter_id": f"X{i}"} for i in range(1001)]
        elif k in ("availability", "unit", "name", "evidence"):
            b["parameters"][1][k] = v
        else:
            b[k] = v
    assert put(dev, b)[1].status_code in (400, 422)
    assert world.listed() == (None, {})


def test_unit_that_differs_from_the_snapshot_is_never_reported_as_observed(world):
    dev = world.pair()
    register(dev)
    dev.start()
    r = world.ask("P8")
    dev.reconcile()
    plan = dev.claim()["command"]["measurement_plan"]
    plan["parameters"][0]["unit"] = "1/min"                   # the device registers another unit
    prof = dev.apply(plan)
    for state in ("received", "applying"):
        dev.report(r["command_id"], state)
    assert dev.report(r["command_id"], "applied_unverified", observed_profile_revision_id=prof).status_code == 200
    dev.send(prof, ["P8"])
    s = measurement.get_plan_status(world.who("reader"), world.vehicle, r["plan_revision_id"])
    q = s["commands"][0]["stages"]["quality"]
    assert (s["outcome"], q["state"], q["reason"]) == (
        "applied_not_observed", "unverifiable", "observed_profile_parameter_mismatch")


def test_capacity_is_refused_with_a_usable_rate(world):
    dev = world.pair()
    register(dev, [(f"X{i}", "verified_readable") for i in range(65)])
    ask = lambda n, hz: measurement.request_measurement_change(  # noqa: E731
        world.who("planner"), world.vehicle, "synthetic S11-B",
        [{"parameter_id": f"X{i}", "rate_hz": hz} for i in range(n)])
    assert "KLINE_CAPACITY" in codes(ask(20, 5))
    assert "TOO_MANY_PARAMETERS" in codes(ask(65, 1))
    assert ask(20, 4.4)["accepted"]


def test_largest_realistic_list_fits_one_mcp_answer(world):
    dev = world.pair()
    b = body(dev, [(f"SYNTHETIC_PARAMETER_{i:04}", "possibly_supported") for i in range(1000)])
    for p in b["parameters"]:
        p["name"] = "合成の計測項目名" * 6
    assert put(dev, b)[1].status_code == 201
    r = measurement.list_plannable_parameters(world.who("reader"), world.vehicle)
    assert len(r["parameters"]) > 1000
    assert len(json.dumps(r, ensure_ascii=False).encode()) < 1024 * 1024      # MCP_MAX_RESPONSE_BYTES


def test_reserved_sensor_ids_are_not_ecu_capabilities(world):
    dev = world.pair()
    register(dev, [("P8", "verified_readable"), ("gnss.speed", "verified_readable")])
    r = measurement.list_plannable_parameters(world.who("reader"), world.vehicle)
    gnss = {p["parameter_id"]: p for p in r["parameters"]}["gnss.speed"]
    assert (gnss["sensor_kind"], gnss["verified"]) == ("gnss", False)


def test_list_parameters_shows_the_same_snapshot(world):
    dev, other = world.pair(), world.pair(permit=False)
    dev.profile(["P8"])
    register(dev, [("P8", "verified_readable")])
    register(other, [("P8", "unsupported")])
    r = read_model.list_parameters(world.who("reader"), vehicle_id=world.vehicle)
    assert [p["capability_availability"] for p in r["parameters"]] == ["verified_readable"]
