"""W2-A analysis endpoints on the synthetic scenario (tools/synthdb.py).

Scenario facts used here (see synthdb.scenario):
- gap run: 30 min real, ECU 4 Hz (7200), P58 omitted every 10th record (720),
  GNSS 1 Hz offset +0.37 s with a 60 s receiver gap, IMU 5 Hz, upload 0.3-1.5 s.
- midnight run: 40 min real, ECU 2 Hz (4800); the second half uploaded 2 h late.
- overlap_real run reports P25 in psi; every other run in kPa.
"""
import pytest


@pytest.fixture(scope="module")
def runs(client, va):
    items = client.get(f"/api/vehicles/{va}/runs", params={"data": "all"}).json()["items"]
    by = {}
    for x in items:
        if x["gap_records"] and x["data_class"] == "real_only" and not x["spans_midnight"]:
            by["gap"] = x["run_id"]
        if x["spans_midnight"]:
            by["midnight"] = x["run_id"]
        if x["data_class"] == "real_only" and x["overlaps_with"]:
            by["overlap_real"] = x["run_id"]
        if x["data_class"] == "synthetic_only" and x["gnss_observations"]:
            by["synthetic"] = x["run_id"]
        if x["data_class"] == "mixed":
            by["mixed"] = x["run_id"]
    assert set(by) == {"gap", "midnight", "overlap_real", "synthetic", "mixed"}
    return by


def get(client, va, path, **params):
    r = client.get(f"/api/vehicles/{va}/analysis/{path}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ checks

def test_checks_find_the_fall_after_knock(client, va, runs):
    out = get(client, va, "checks", run_id=runs["overlap_real"])
    finding, = out["findings"]
    assert (finding["check"], finding["kind"], finding["fall"]["before"], finding["fall"]["after"]) == ("iam", "fell", 1, 0.5)
    assert finding["related"][0]["check"] == "knock" and finding["related"][0]["worst"] == -8
    assert {c["check"]: c["level"] for c in out["checks"]} == {
        "iam": "attention", "knock": "attention", "fine_knock": "ok", "af_correction": "ok", "af_learning": "ok", "coolant": "ok"}
    assert out["not_judged"] == [{"check": "boost_error", "reason": "not_measured"}]
    assert out["window"]["from"] < finding["evidence"]["from"] < finding["evidence"]["to"] < out["window"]["to"]


def test_checks_are_quiet_for_a_normal_drive(client, va, runs):
    assert get(client, va, "checks", run_id=runs["gap"])["findings"] == []


def test_checks_never_mix_classes_or_vehicles(client, va, vb, runs):
    out = get(client, va, "checks", run_id=runs["synthetic"])
    assert out["checks"] == [] and {n["reason"] for n in out["not_judged"]} == {"not_measured"}
    r = client.get(f"/api/vehicles/{vb}/analysis/checks", params={"run_id": runs["overlap_real"]})
    assert r.status_code == 404


# ------------------------------------------------------------------ compare

def test_compare_two_runs(client, va, runs):
    r = get(client, va, "compare", targets=f"run:{runs['gap']},run:{runs['midnight']}", parameter_ids="P8,P58")
    assert [t["kind"] for t in r["targets"]] == ["run", "run"]
    rows = {x["parameter_id"]: x for x in r["rows"]}
    assert [c["stats"]["count"] for c in rows["P8"]["by_target"]] == [7200, 4800]
    p58 = [c["stats"] for c in rows["P58"]["by_target"]]
    assert [s["count"] for s in p58] == [6480, 4320]
    assert [s["missing_count"] for s in p58] == [720, 480]
    assert p58[0]["missing_ratio"] == pytest.approx(0.1)
    s = rows["P8"]["by_target"][0]["stats"]
    assert s["min"] <= s["p05"] <= s["median"] <= s["p95"] <= s["max"] and s["stddev"] > 0


def test_compare_unit_conflict_is_split_not_converted(client, va, runs):
    r = get(client, va, "compare", targets=f"run:{runs['gap']},run:{runs['overlap_real']}", parameter_ids="P25")
    assert r["notes"] == ["unit_conflict:P25"]
    units = {x["unit"]: [c["missing_reason"] for c in x["by_target"]] for x in r["rows"]}
    assert units == {"kPa": [None, "not_defined"], "psi": ["not_defined", None]}


def test_compare_never_mixes_classes(client, va, runs):
    t = f"run:{runs['synthetic']}"
    real = get(client, va, "compare", targets=t, parameter_ids="P8", data="real")["rows"][0]["by_target"][0]
    syn = get(client, va, "compare", targets=t, parameter_ids="P8", data="synthetic")["rows"][0]["by_target"][0]
    assert real["missing_reason"] == "no_values_in_range" and real["stats"]["count"] == 0
    assert syn["stats"]["count"] == 3600


def test_compare_day_target_uses_display_tz(client, va):
    # 2026-12-10 JST: whole morning run (7200) + 20 min of the midnight run at 2 Hz (2400)
    r = get(client, va, "compare", targets="day:2026-12-10", parameter_ids="P8")
    assert r["rows"][0]["by_target"][0]["stats"]["count"] == 9600
    assert r["targets"][0]["window"] == {"from": "2026-12-09T15:00:00Z", "to": "2026-12-10T15:00:00Z"}
    utc = get(client, va, "compare", targets="day:2026-12-10", parameter_ids="P8", tz="UTC")
    assert utc["rows"][0]["by_target"][0]["stats"]["count"] != 9600


def test_compare_range_target_and_undefined(client, va):
    r = get(client, va, "compare", targets="range:2026-12-10T00:00:00Z/2026-12-10T00:10:00Z",
            parameter_ids="P8,NOPE")
    rows = {x["parameter_id"]: x for x in r["rows"]}
    assert rows["P8"]["by_target"][0]["stats"]["count"] == 2400
    assert rows["NOPE"]["missing_reason"] == "not_defined"


@pytest.mark.parametrize("params,code", [
    ({"targets": "", "parameter_ids": "P8"}, 422),
    ({"targets": "run:not-a-uuid", "parameter_ids": "P8"}, 422),
    ({"targets": "week:2026-12-10", "parameter_ids": "P8"}, 422),
    ({"targets": "day:2026-12-10,day:2026-12-10", "parameter_ids": "P8"}, 422),
    ({"targets": ",".join(f"day:2026-12-1{i}" for i in range(5)), "parameter_ids": "P8"}, 422),
    ({"targets": "range:2026-12-10T00:00:00Z/2026-12-12T00:00:00Z", "parameter_ids": "P8"}, 422),
    ({"targets": "range:2026-12-10T00:00:00/2026-12-10T01:00:00", "parameter_ids": "P8"}, 422),
    ({"targets": "day:2026-12-10", "parameter_ids": "gnss.latitude"}, 422),
    ({"targets": "run:00000000-0000-0000-0000-000000000000", "parameter_ids": "P8"}, 404),
])
def test_compare_validation(client, va, params, code):
    assert client.get(f"/api/vehicles/{va}/analysis/compare", params=params).status_code == code


def test_run_of_other_vehicle_is_404(client, vb, runs):
    r = client.get(f"/api/vehicles/{vb}/analysis/quality", params={"targets": f"run:{runs['gap']}"})
    assert r.status_code == 404


# ------------------------------------------------------------------ histogram

def test_histogram_shared_edges(client, va, runs):
    r = get(client, va, "histogram", targets=f"run:{runs['gap']},run:{runs['midnight']}", parameter_id="P8", bins=20)
    g = r["groups"][0]
    assert len(g["edges"]) == 21 and g["unit"] == "rpm"
    assert [sum(c["counts"]) for c in g["by_target"]] == [7200, 4800]
    lo = min(c["stats"]["min"] for c in g["by_target"])
    hi = max(c["stats"]["max"] for c in g["by_target"])
    assert g["edges"][0] == pytest.approx(lo) and g["edges"][-1] == pytest.approx(hi)


def test_histogram_constant_value_one_bin(client, va, runs):
    g = get(client, va, "histogram", targets=f"run:{runs['gap']}", parameter_id="P4")["groups"][0]
    assert len(g["edges"]) == 2 and g["by_target"][0]["counts"] == [7200]


def test_histogram_missing_values_not_counted(client, va, runs):
    g = get(client, va, "histogram", targets=f"run:{runs['gap']}", parameter_id="P58")["groups"][0]
    assert sum(g["by_target"][0]["counts"]) == 6480


# ------------------------------------------------------------------ pairs

def test_pairs_same_record_exact(client, va, runs):
    b = get(client, va, "pairs", targets=f"run:{runs['gap']}", x="P8", y="P25", tolerance_ms=0)["by_target"][0]
    assert b["paired"] == 7200 and b["unpaired_x"] == 0 and b["dt_abs_ms"] == {"median": 0.0, "max": 0.0}
    assert b["sampled"] and len(b["points"]) <= 5000


def test_pairs_async_streams_tolerance(client, va, runs):
    # ECU every 0.25 s, GNSS at +0.37 s: only the ECU samples 120/130 ms away pair at 250 ms.
    r = get(client, va, "pairs", targets=f"run:{runs['gap']}", x="P8", y="gnss.speed", tolerance_ms=250)
    b = r["by_target"][0]
    assert r["pairing"] == "nearest_within_tolerance_same_run" and r["tolerance_ms"] == 250
    assert b["x_count"] == 7200 and b["y_count"] == 1740
    assert b["paired"] == 3480 and b["unpaired_x"] == 3720 and b["y_reused"] == 1740
    assert b["dt_abs_ms"]["max"] <= 250
    assert all(abs(p[2]) <= 250 for p in b["points"])
    none = get(client, va, "pairs", targets=f"run:{runs['gap']}", x="P8", y="gnss.speed",
               tolerance_ms=50)["by_target"][0]
    assert none["paired"] == 0 and none["missing_reason"] == "no_pairs_within_tolerance"


def test_pairs_unit_conflict_between_targets(client, va, runs):
    r = get(client, va, "pairs", targets=f"run:{runs['gap']},run:{runs['overlap_real']}", x="P25", y="P8")
    assert r["x"]["unit"] == "kPa"
    assert [b["missing_reason"] for b in r["by_target"]] == [None, "unit_conflict"]


def test_pairs_validation(client, va, runs):
    base = f"/api/vehicles/{va}/analysis/pairs"
    t = f"run:{runs['gap']}"
    assert client.get(base, params={"targets": t, "x": "P8", "y": "P8"}).status_code == 422
    assert client.get(base, params={"targets": t, "x": "P8", "y": "gnss.longitude"}).status_code == 422
    assert client.get(base, params={"targets": t, "x": "P8", "y": "P9", "tolerance_ms": 99999}).status_code == 422


# ------------------------------------------------------------------ quality

def test_quality_streams(client, va, runs):
    r = get(client, va, "quality", targets=f"run:{runs['gap']}")
    assert r["rules"]["gap_factor"] == 3.0
    t = r["by_target"][0]
    st = {s["sensor_kind"]: s for s in t["streams"]}
    assert set(st) == {"ecu", "gnss", "imu"}
    assert st["ecu"]["period_s"]["median"] == pytest.approx(0.25) and st["ecu"]["gap_intervals"] == 0
    assert st["ecu"]["rate_hz"] == pytest.approx(4.0)
    assert st["gnss"]["gap_intervals"] == 1 and st["gnss"]["gap_seconds"] == pytest.approx(61.0)
    assert st["gnss"]["continuity"] < 1.0 and st["ecu"]["continuity"] == pytest.approx(1.0)
    assert 0.3 <= st["ecu"]["delay_s"]["min"] and st["ecu"]["delay_s"]["max"] <= 1.5
    p58 = next(p for p in t["parameters"] if p["parameter_id"] == "P58")
    assert (p58["declared"], p58["present"], p58["missing"]) == (7200, 6480, 720)
    assert t["parameters"][0]["parameter_id"] == "P58"     # worst first
    kinds = {(m["kind"], m["event_type"]): m["count"] for m in t["markers"]}
    assert kinds[("gap", "gnss_unavailable")] == 1


def test_quality_late_upload_visible(client, va, runs):
    t = get(client, va, "quality", targets=f"run:{runs['midnight']}")["by_target"][0]
    ecu = next(s for s in t["streams"] if s["sensor_kind"] == "ecu")
    assert ecu["delay_s"]["max"] == pytest.approx(7200.0, abs=2)


def test_quality_unknown_class_markers_counted(client, va, runs):
    t = get(client, va, "quality", targets=f"run:{runs['mixed']}")["by_target"][0]
    gap = next(m for m in t["markers"] if m["kind"] == "gap")
    assert gap["unknown_class"] == gap["count"] == 1


def test_quality_empty_class(client, va, runs):
    t = get(client, va, "quality", targets=f"run:{runs['synthetic']}", data="real")["by_target"][0]
    assert t["streams"] == [] and t["missing_reason"] == "no_observations"


# ------------------------------------------------------------------ limits (review fixes)

def test_run_target_longer_than_span_limit_is_rejected(pg, va, runs):
    import uuid
    import psycopg
    from psycopg.rows import dict_row
    from romlogger_web.config import Settings
    from romlogger_web.db import DataError
    from romlogger_web.http import Ctx
    from romlogger_web.routes.analysis import parse_targets
    c = Ctx(Settings(database_url=None, series_max_span_hours=0), None, None, lambda: "Asia/Tokyo")
    with psycopg.connect(pg["web_url"], row_factory=dict_row) as conn:
        with pytest.raises(DataError) as e:
            parse_targets(conn, c, uuid.UUID(va), f"run:{runs['gap']}", "Asia/Tokyo")
    assert e.value.code == "range_too_large"


def test_pairs_fail_instead_of_truncating(client, va, runs, monkeypatch):
    from romlogger_web.queries import pairing
    monkeypatch.setattr(pairing, "MAX_RAW_PER_PARAM", 1000)
    r = client.get(f"/api/vehicles/{va}/analysis/pairs",
                   params={"targets": f"run:{runs['gap']}", "x": "P8", "y": "P25"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "range_too_large"


def test_series_of_a_run_reads_only_that_run(owner, pg, va, runs):
    """A graph must not depend on how much history there is: reads that are not in memory take
    seconds. Counting uses the index alone; values come from the records of the run, never
    from v1_values, whose rows are spread over the whole table."""
    import importlib

    from psycopg.rows import dict_row

    from authutil import make_settings

    series = importlib.import_module("romlogger_web.queries.series")   # the package exports a function of that name
    owner.row_factory = dict_row
    seen = []

    class Recorder:
        def execute(self, sql, params=None, **kw):
            if "FROM v1_records r" in sql and "r.profile_revision_id AS prid" in sql:
                seen.append((sql, params))
            return owner.execute(sql, params, **kw)

    lo, hi = owner.execute("SELECT min(first_at) AS lo, max(last_at) + interval '1 second' AS hi "
                           "FROM v1_segment_summary WHERE run_id=%s", (runs["gap"],)).fetchone().values()
    s = make_settings(pg["web_url"])
    for basis in ("captured", "received"):
        for points in (200, 20000):                      # downsampled, every sample
            r = series.series(Recorder(), s, va, ["P8", "P58"], lo, hi, "real", runs["gap"], basis, points)
            assert [x["raw_count"] for x in r["series"]] == [7200, 6480]
    assert len(seen) == 2 * (2 + 3)

    owner.execute("VACUUM v1_records")
    owner.execute("SET enable_seqscan=off")              # the test table is small enough to be read whole
    for sql, params in seen:
        counting = "jsonb_to_recordset" not in sql
        owner.execute(f"SET enable_bitmapscan={'off' if counting else 'on'}")
        plan = "\n".join(x["QUERY PLAN"] for x in owner.execute("EXPLAIN " + sql, params, prepare=False))
        assert "Index Cond: ((run_id = " in plan or "Index Cond: (run_id = " in plan, plan
        assert "v1_values" not in plan, plan
        assert not counting or "Index Only Scan using v1_records_run_time" in plan, plan


def test_series_equals_the_stored_values(client, owner, va, runs):
    """The graph reads the received records; the other screens read v1_values. Same numbers."""
    want = {r[0]: r[1:] for r in owner.execute(
        """SELECT v.parameter_id, count(*), min(v.value), max(v.value)
           FROM v1_records r JOIN v1_values v USING (record_id) WHERE r.run_id=%s GROUP BY 1""", (runs["gap"],))}
    ids = sorted(want)[:4]
    r = client.get(f"/api/vehicles/{va}/series", params={"run_id": runs["gap"], "parameter_ids": ",".join(ids)}).json()
    got = {x["parameter_id"]: (x["stats"]["count"], x["stats"]["min"], x["stats"]["max"]) for x in r["series"]}
    assert got == {p: want[p] for p in ids}


def test_screens_do_not_join_the_values_table():
    """See RECORD_VALUES: a join to v1_values makes the first view of a drive time out."""
    import pathlib

    from romlogger_web import queries
    for name in ("analysis", "pairing", "quality", "series", "trips"):
        assert "JOIN v1_values" not in (pathlib.Path(queries.__file__).parent / f"{name}.py").read_text("utf-8"), name
