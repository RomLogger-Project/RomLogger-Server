"""Drive checks (drive_checks.py): rules on made-up drives, and the same answer from PostgreSQL and the mock."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from product_v1 import read_model as rm, store
from product_v1.principal import Principal
from product_v1.read_model import MockReadModel, drive_checks as dc, fixtures as f, pg
from product_v1.read_model.analysis import floor_bucket
from test_product_v1_read_model import client, code, make_device, obs, post, reader, register  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
T0 = datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
NAMES = {"iam": ("IAM", "multiplier"), "knock": ("Knock Correction", "deg"),
         "flkc": ("Fine Learning Knock Correction (4-byte)*", "degrees"), "afc": ("A/F Correction #1", "%"),
         "afl": ("A/F Learning #1", "%"), "ect": ("Coolant Temperature", "C"), "be": ("Boost Error*", "kPa"),
         "thr": ("Throttle Opening Angle", "%"), "rpm": ("Engine Speed", "rpm"),
         "boost": ("Manifold Relative Pressure", "kPa"), "stored": ("A/F Learning #1 B (Stored)*", "%"),
         "advance": ("Knock Correction Advance", "degrees"),
         "iat": ("Intake Air Temperature", "C"), "speed": ("Vehicle Speed", "km/h")}
NORMAL = {"iam": 1.0, "knock": 0.0, "flkc": 0.0, "afc": 1.0, "afl": 2.0, "ect": 88.0, "be": 40.0, "thr": 20.0,
          "rpm": 2000.0, "boost": -30.0}


def drive(seconds=120, change=None, drop=(), hz=4, extra=None):
    """[(time, values)], one record every 1/hz s. change(t, values) edits the normal values."""
    out = []
    for i in range(seconds * hz):
        values = {k: v for k, v in {**NORMAL, **(extra or {})}.items() if k not in drop}
        if change:
            change(i / hz, values)
        out.append((T0 + timedelta(seconds=i / hz), values))
    return out


def check(rows, names=NAMES, changes=()):
    """changes: seconds at which the measured items were changed (a new segment each time)."""
    segs, prid = [uuid4() for _ in range(len(changes) + 1)], uuid4()

    def seg_of(at):
        return segs[sum(at >= T0 + timedelta(seconds=c) for c in changes)]
    profiles = {prid: {"sensor_kind": "ecu", "params": names}}
    known, cells, reads = dc.resolve(profiles), {}, []
    for at, values in rows:
        for p, x in values.items():
            if p in known:
                k = cells.setdefault((floor_bucket(at), str(seg_of(at)), p), {
                    "segment_id": seg_of(at), "profile_revision_id": prid, "parameter_id": p,
                    "bucket_start": floor_bucket(at), "n": 0, "lo": x, "hi": x, "first_at": at})
                k.update(n=k["n"] + 1, lo=min(k["lo"], x), hi=max(k["hi"], x), last_at=at)

    def read(steps):
        reads.append(len(steps))
        return [(at, seg_of(at), values) for at, values in rows if (seg_of(at), floor_bucket(at)) in steps]
    out = dc.evaluate(profiles, [cells[k] for k in sorted(cells)], read)
    json.dumps(out)
    out["reads"] = sum(reads)
    return out


def of(out, key):
    return next(x for x in out["checks"] if x["check"] == key)


def reason(out, key):
    return next(x["reason"] for x in out["not_judged"] if x["check"] == key)


def at(t):
    return dc._iso(T0 + timedelta(seconds=t))


def test_the_two_copies_are_the_same_file():
    a, b = ROOT / "product_v1/read_model/drive_checks.py", ROOT / "webconsole/backend/romlogger_web/drive_checks.py"
    assert a.read_bytes() == b.read_bytes()


def test_a_normal_drive_has_no_findings_and_reads_no_records():
    out = check(drive())
    assert out["findings"] == [] and out["reads"] == 0 and not out["truncated"] and not out["wrong_readings"]
    assert {x["check"]: x["level"] for x in out["checks"]} == dict.fromkeys(
        ("iam", "knock", "fine_knock", "af_correction", "af_learning", "coolant"), "ok")
    assert reason(out, "boost_error") == "no_full_throttle"
    assert of(out, "coolant")["limit"] == {"min": None, "max": 102} and of(out, "knock")["readings"] == 480


def test_learned_timing_falls_after_knock():
    """The shape of a real drive: 0.8125, two strong corrections, then 0.25 and partly back."""
    def change(t, v):
        v["iam"] = .8125 if t < 60 else .25 if t < 82 else .3125
        v["knock"] = -8.0 if 44 <= t < 47 or 62 <= t < 63 else -6.0 if 58 <= t < 59 else 0.0
    out = check(drive(change=change))
    finding, = out["findings"]
    assert finding["kind"] == "fell" and finding["fall"] == {"at": at(60), "before": .8125, "after": .25}
    assert (finding["last"], finding["worst"], finding["recovered"]) == (.3125, .25, False)
    related, = finding["related"]
    assert (related["check"], related["from"], related["count"], related["worst"]) == ("knock", at(44), 2, -8)
    assert finding["evidence"] == {"from": at(39), "to": at(90), "parameter_ids": ["iam", "knock", "boost", "rpm"]}


def test_knock_long_after_the_fall_is_reported_on_its_own():
    def change(t, v):
        v["iam"] = 1.0 if t < 20 else .5
        v["knock"] = -7.0 if 100 <= t < 102 else 0.0
    assert [x["check"] for x in check(drive(change=change))["findings"]] == ["iam", "knock"]


def test_low_all_the_time_is_a_finding_without_a_fall():
    out = check(drive(extra={"iam": .3125}))
    finding, = out["findings"]
    assert finding["kind"] == "low" and "fall" not in finding and out["reads"] == 0
    assert finding["evidence"]["from"] == at(0) and of(out, "iam")["longest_seconds"] == 119.8


def many_items(pause=0):
    """200 s with few items at 20 Hz, then 90 s with 32 items at 1.5 Hz, where the IAM is in every fourth record."""
    rows = [(T0 + timedelta(seconds=i / 20), {**NORMAL, "iam": .5625}) for i in range(4000)]
    for i in range(135):
        values = {**NORMAL, "iam": .5625}
        if i % 4:
            del values["iam"]
        rows.append((T0 + timedelta(seconds=200 + i / 1.5 + (pause if i >= 60 else 0)), values))
    return rows


def test_a_slowly_read_item_is_one_episode():
    """Owner's car, 2026-12-26: IAM 0.5625 all the time was counted as 9 episodes."""
    x = of(check(many_items(), changes=(200,)), "iam")
    assert (x["episode_count"], x["longest_seconds"], x["level"]) == (1, 288.0, "attention")


def test_a_real_pause_of_a_slowly_read_item_still_separates():
    x = of(check(many_items(pause=17), changes=(200,)), "iam")
    assert x["episode_count"] == 2


@pytest.mark.parametrize("times, value, level", [
    ((30,), -4.0, "note"), ((30,), -5.6, "attention"), ((30, 50, 70), -3.0, "attention"), ((30,), -2.8, "ok")])
def test_knock_level(times, value, level):
    out = check(drive(change=lambda t, v: v.update(knock=value if t in times else 0.0)))
    assert of(out, "knock")["level"] == level and bool(out["findings"]) == (level == "attention")


@pytest.mark.parametrize("length, level", [(2.5, "note"), (8, "attention"), (45, "attention")])
def test_short_excess_of_the_mixture_correction_is_only_a_note(length, level):
    out = check(drive(change=lambda t, v: v.update(afc=25.0 if 33 <= t < 33 + length else 1.0)))
    x = of(out, "af_correction")
    assert (x["level"], x["episode_count"], x["max"], x["longest_seconds"]) == (level, 1, 25, round(length - .25, 1))
    assert x["episodes"] == [{"from": at(33), "to": at(33 + length - .25), "worst": 25}]


def test_wrong_readings_are_shown_apart_and_not_judged():
    """0xFF in every byte: 215 C, 16383 rpm. The rest of that record is not used either."""
    def change(t, v):
        if t in (40, 41.25):
            v.update(ect=215.0, rpm=16383.75, afc=99.2, afl=99.2, knock=-9.0)
    out = check(drive(change=change))
    assert out["findings"] == [] and of(out, "coolant")["max"] == 88 and of(out, "knock")["min"] == 0
    assert {(w["parameter_id"], w["readings"], w["example"]) for w in out["wrong_readings"]} == {
        ("ect", 2, 215), ("rpm", 2, 16384), ("afc", 2, 99.2), ("afl", 2, 99.2)}
    out = check(drive(extra={"ect": 215.0}))
    assert reason(out, "coolant") == "unusable_readings" and out["wrong_readings"][0]["readings"] == 480


@pytest.mark.parametrize("item, unit, normal, misread", [
    ("iat", "C", 25.0, 215.0), ("iat", "C", 25.0, -40.0), ("iat", "F", 77.0, 419.0),
    ("speed", "km/h", 60.0, 255.0), ("speed", "mph", 37.0, 158.4)])
def test_a_misread_record_is_noticed_from_an_item_that_has_no_check(item, unit, normal, misread):
    """Seen in a real drive: 0xFF replies where only intake temperature and speed were impossible.
    Their throttle of 100 % must not count as full throttle, nor their knock as knock."""
    def change(t, v):
        if 40 <= t < 44:
            v.update({item: misread, "thr": 100.0, "knock": -9.0, "be": 90.0})
    out = check(drive(change=change, extra={item: normal}), {**NAMES, item: (NAMES[item][0], unit)})
    assert out["findings"] == [] and of(out, "knock")["min"] == 0
    assert reason(out, "boost_error") == "no_full_throttle"
    wrong, = out["wrong_readings"]
    assert (wrong["parameter_id"], wrong["readings"], wrong["from"], wrong["to"]) == (item, 16, at(40), at(43.75))


@pytest.mark.parametrize("extra", [{"iat": 95.0}, {"iat": -30.0}, {"speed": 0.0}, {"speed": 240.0}])
def test_hot_cold_and_fast_are_not_misread(extra):
    out = check(drive(extra=extra))
    assert out["wrong_readings"] == [] and out["findings"] == []


def test_boost_error_counts_only_at_settled_full_throttle():
    def change(t, v):
        if 30 <= t < 34:
            v.update(thr=100.0, be=60.0 if t < 31 else 4.0)
    out = check(drive(change=change))
    x = of(out, "boost_error")
    assert (x["level"], x["readings"], x["max"]) == ("ok", 12, 4)      # +40 at part throttle is normal
    out = check(drive(change=lambda t, v: v.update(thr=95.0, be=-20.0) if 30 <= t < 34 else None))
    assert of(out, "boost_error")["level"] == "attention" and out["findings"][0]["worst"] == -20


def test_what_cannot_be_judged_says_why():
    out = check(drive(drop=("iam", "thr")))
    assert (reason(out, "iam"), reason(out, "boost_error")) == ("not_measured", "no_throttle")
    out = check(drive(change=lambda t, v: t < 1 or v.pop("ect")))
    assert reason(out, "coolant") == "too_short"
    assert reason(check(drive(), {**NAMES, "ect": ("Coolant Temperature", "K")}), "coolant") == "unknown_unit"
    assert of(check(drive(extra={"ect": 190.0}), {**NAMES, "ect": ("Coolant Temperature", "F")}), "coolant")["level"] == "ok"
    assert check([]) | {"reads": 0} == {"findings": [], "checks": [], "wrong_readings": [], "parameters": {}, "truncated": False, "reads": 0,
                                       "not_judged": [{"check": x.key, "reason": "not_measured"} for x in dc.CHECKS]}


def test_similar_names_are_other_items():
    out = check(drive(extra={"stored": 50.0, "advance": -20.0}))
    assert out["findings"] == [] and of(out, "af_learning")["parameter_ids"] == ["afl"]


def test_reading_is_bounded():
    out = check(drive(seconds=2400, hz=1, change=lambda t, v: v.update(afc=30.0 if t % 10 == 5 else 0.0)))
    assert out["truncated"] and out["reads"] == dc.MAX_STEPS_READ
    x = of(out, "af_correction")
    assert x["episode_count"] == 240 and len(x["episodes"]) == dc.MAX_EPISODES


# ---- PostgreSQL ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def stored(client):  # noqa: F811
    def change(t, v):
        v["iam"] = 1.0 if t < 60 else .5
        v["knock"] = -6.0 if 50 <= t < 52 else 0.0
        if t == 90:
            v["ect"] = 215.0
    rows = drive(change=change)
    dev, run, seg = make_device(client), uuid4(), uuid4()
    prof = register(dev, [(k, u) for k, (_, u) in NAMES.items()], names={k: n for k, (n, _) in NAMES.items()})
    records = [obs(prof, i, seg, t, v) for i, (t, v) in enumerate(rows)]
    for i in range(0, len(records), 100):
        post(dev, run, records[i:i + 100])
    return dev, run, rows


def test_postgres_gives_the_same_result_as_the_rules_alone(stored):
    dev, run, rows = stored
    for extra in ({}, {"run_id": str(run)}):
        out = rm.check_drive(reader(dev), vehicle_id=dev["vehicle"], **extra)
        assert out["run"] == {"run_id": str(run), "from": at(0), "to": at(119.75), "synthetic": False}
        expected = check(rows)
        for key in ("findings", "checks", "not_judged", "wrong_readings", "truncated"):
            assert out[key] == expected[key], key
    assert out["findings"][0]["kind"] == "fell" and out["wrong_readings"]


def test_the_scattered_value_table_is_not_read(stored):
    """v1_values is locked here, so a query that touches it runs into the time limit."""
    dev, run, _ = stored
    expected = rm.check_drive(reader(dev), vehicle_id=dev["vehicle"], run_id=str(run))
    with store.connect() as db:
        db.execute("LOCK TABLE v1_values IN ACCESS EXCLUSIVE MODE")
        assert rm.check_drive(reader(dev), vehicle_id=dev["vehicle"], run_id=str(run)) == expected


def test_a_record_is_one_row(stored, monkeypatch):
    """One row per value made a long drive slow: 30,000 records were 350,000 rows."""
    dev, run, rows = stored
    fetched, evaluate = [], dc.evaluate

    def spy(profiles, cells, read):
        return evaluate(profiles, cells, lambda steps: fetched.extend(read(steps)) or fetched)
    monkeypatch.setattr(dc, "evaluate", spy)
    rm.check_drive(reader(dev), vehicle_id=dev["vehicle"], run_id=str(run))
    times = [at for at, _, _ in fetched]
    assert times == sorted(set(times)) and set(times) <= {t for t, _ in rows}
    at0, _, values = fetched[0]
    assert values and values.items() <= dict(rows)[at0].items()


def test_no_time_is_spent_on_compiling_the_query(stored):
    """JIT took 0.4 s of the 1.4 s the query needed on the production server."""
    dev, run, _ = stored
    show = "SELECT current_setting('jit') AS jit"
    with pg._read() as db:
        dc.check_run(db, dev["vehicle"], run, pg._profiles(db, dev["vehicle"]))
        assert db.execute(show).fetchone()["jit"] == "off"
        db.execute("COMMIT")
        assert db.execute(show).fetchone()["jit"] == "on"      # only for this transaction


def test_scope(stored, client):  # noqa: F811
    dev, run, _ = stored
    other = make_device(client)
    assert code(rm.check_drive, reader(dev), vehicle_id=other["vehicle"]).code == "not_found"
    for args in ({}, {"run_id": str(run)}):               # another vehicle's run is not there
        assert rm.check_drive(reader(other), vehicle_id=other["vehicle"], **args)["run"] is None
    planner = Principal("ci|p", frozenset({"planner"}), frozenset({dev["vid"]}))
    assert code(rm.check_drive, planner, vehicle_id=dev["vehicle"]).code == "forbidden"
    assert code(rm.check_drive, reader(dev), vehicle_id=dev["vehicle"], run_id="x").code == "invalid_argument"
    assert code(rm.check_drive, reader(dev), vehicle_id=dev["vehicle"], nope=1).code == "invalid_argument"


def test_mock():
    mock, who = MockReadModel(), Principal("m", frozenset({"reader"}), frozenset({f.VEHICLE_1, f.VEHICLE_2}))
    out = mock.check_drive(who, vehicle_id=str(f.VEHICLE_1))
    assert out["run"]["run_id"] == str(f.RUN_1) and [x["check"] for x in out["checks"]] == ["coolant"]
    out = mock.check_drive(who, vehicle_id=str(f.VEHICLE_1), run_id=str(f.RUN_2), include_synthetic=True)
    assert out["run"]["synthetic"] is True
    assert mock.check_drive(who, vehicle_id=str(f.VEHICLE_1), run_id=str(f.RUN_2))["run"] is None
