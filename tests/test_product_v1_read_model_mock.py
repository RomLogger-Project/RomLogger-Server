"""S2 (#69) MockReadModel and contract-shape checks (no database needed).

The fixture data is fabricated (see product_v1/read_model/fixtures.py).
Result key sets here are the shared contract §3 (v0.2); the PostgreSQL tests
reuse ``assert_shape`` so the mock and the real implementation cannot drift.
"""
import json
import subprocess
import sys
from uuid import uuid4

import pytest

from product_v1.principal import Principal
from product_v1.read_model import MockReadModel, ReadError
from product_v1.read_model import fixtures as f

CELL = {"value", "unit", "missing_reason"}
PROV = {"source_kind", "sensor_kind", "synthetic"}
FRESH = {"captured_at", "received_at", "age_seconds", "stale", "stale_after_seconds",
         "future_timestamp"}
LATEST = CELL | PROV | FRESH | {"record_id", "run_id", "segment_id", "profile_revision_id", "sequence"}
WSTAT = {"count", "min", "max", "mean", "unit", "first_captured_at", "last_captured_at"}
STATUS = {"vehicle_id", "server_time", "device", "latest", "window_stats", "notes"}
PARAM = {"parameter_id", "name", "unit", "sensor_kind", "profile_revision_ids", "units_seen",
         "last_captured_at", "capability_availability"}
RUN = {"run_id", "device_id", "first_captured_at", "last_captured_at", "observation_count", "segments"}
QUERY = {"columns", "rows", "returned", "limit", "next_cursor", "truncated", "snapshot_reference",
         "quality"}
ROW = {"record_id", "captured_at", "received_at", "run_id", "segment_id", "profile_revision_id",
       "sequence", "values"} | PROV
STAT = {"unit", "profile_revision_ids", "count", "min", "max", "mean", "first_captured_at",
        "last_captured_at"}


def assert_shape(name: str, result: dict) -> None:
    json.dumps(result, allow_nan=False)            # JSON-serializable, no NaN
    if name == "list_vehicles":
        assert set(result) == {"vehicles"}
        for v in result["vehicles"]:
            assert set(v) == {"vehicle_id", "display_name", "last_received_at"}
    elif name == "get_vehicle_status":
        assert set(result) == STATUS
        assert all(set(x) == LATEST for x in result["latest"].values())
        assert all(set(x) == WSTAT for x in result["window_stats"].values())
    elif name == "list_parameters":
        assert set(result) == {"parameters"} and all(set(x) == PARAM for x in result["parameters"])
    elif name == "list_measurement_runs":
        assert set(result) == {"runs", "next_cursor"}
        for r in result["runs"]:
            assert set(r) == RUN
            assert all(set(s) == {"segment_id", "profile_revision_id", "sensor_kind"}
                       for s in r["segments"])
    elif name == "query_telemetry":
        assert set(result) == QUERY
        assert {"contains_synthetic", "unit_conflicts"} <= set(result["quality"])
        for row in result["rows"]:
            assert set(row) == ROW and all(set(v) == CELL for v in row["values"].values())
    elif name == "get_telemetry_stats":
        assert set(result) == {"stats", "quality"}
        assert all(set(g) == STAT for groups in result["stats"].values() for g in groups)
    else:
        raise AssertionError(name)


@pytest.fixture
def m():
    return MockReadModel()


@pytest.fixture
def p():
    return Principal("mock|reader", frozenset({"reader"}), frozenset({f.VEHICLE_1}))


V1 = str(f.VEHICLE_1)


def call_all(m, p):
    return {
        "list_vehicles": m.list_vehicles(p),
        "get_vehicle_status": m.get_vehicle_status(p, vehicle_id=V1),
        "list_parameters": m.list_parameters(p, vehicle_id=V1),
        "list_measurement_runs": m.list_measurement_runs(p, vehicle_id=V1, include_synthetic=True),
        "query_telemetry": m.query_telemetry(p, vehicle_id=V1, scope={"run_ids": [str(f.RUN_1)]},
                                             select={"parameter_ids": ["P8", "P13", "gnss.latitude"]}),
        "get_telemetry_stats": m.get_telemetry_stats(p, vehicle_id=V1,
                                                     scope={"run_ids": [str(f.RUN_1)]},
                                                     select={"parameter_ids": ["P8"]}),
    }


def test_mock_shapes(m, p):
    for name, result in call_all(m, p).items():
        assert_shape(name, result)


def test_mock_scope_and_role(m, p):
    for raw in (str(f.VEHICLE_2), str(uuid4())):
        with pytest.raises(ReadError) as exc:
            m.get_vehicle_status(p, vehicle_id=raw)
        assert exc.value.code == "not_found"
    with pytest.raises(ReadError) as exc:
        m.list_vehicles(Principal("mock|p", frozenset({"planner"}), frozenset({f.VEHICLE_1})))
    assert exc.value.code == "forbidden"
    assert [v["vehicle_id"] for v in m.list_vehicles(p)["vehicles"]] == [V1]


def test_mock_semantics(m, p):
    s = m.get_vehicle_status(p, vehicle_id=V1, parameter_ids=["P8", "P2", "nope"], window_seconds=3600)
    # The late-arriving old capture (value 1.0) never wins.
    assert s["latest"]["P8"]["value"] != 1.0 and s["latest"]["P2"]["value"] != 1.0
    assert s["latest"]["nope"]["missing_reason"] == "no_data"
    assert s["window_stats"]["P8"]["mean"] is None          # rpm + rev/s: withheld
    q = m.query_telemetry(p, vehicle_id=V1, scope={"segment_ids": [str(f.SEG_ECU)]},
                          select={"parameter_ids": ["P13"]}, limit=5000)
    assert q["returned"] == 60
    assert sum(r["values"]["P13"]["missing_reason"] == "not_measured" for r in q["rows"]) == 5
    st = m.get_telemetry_stats(p, vehicle_id=V1, scope={"run_ids": [str(f.RUN_1)]},
                               select={"parameter_ids": ["P8"]})
    assert {g["unit"] for g in st["stats"]["P8"]} == {"rpm", "rev/s"}
    assert m.list_measurement_runs(p, vehicle_id=V1)["runs"][0]["run_id"] == str(f.RUN_1)
    assert len(m.list_measurement_runs(p, vehicle_id=V1, include_synthetic=True)["runs"]) == 2


def test_mock_cursor_paging(m, p):
    args = {"vehicle_id": V1, "scope": {"run_ids": [str(f.RUN_1)]},
            "select": {"parameter_ids": ["P8"]}, "limit": 7}
    full = m.query_telemetry(p, **{**args, "limit": 5000})["rows"]
    got, cur = [], None
    while True:
        page = m.query_telemetry(p, **args, **({"cursor": cur} if cur else {}))
        got += page["rows"]
        cur = page["next_cursor"]
        if not cur:
            break
    assert [r["record_id"] for r in got] == [r["record_id"] for r in full]
    with pytest.raises(ReadError) as exc:
        m.query_telemetry(p, **{**args, "limit": 8}, cursor=m.query_telemetry(p, **args)["next_cursor"])
    assert exc.value.code == "invalid_cursor"


def test_mock_has_only_synthetic_placeholders():
    d = f.build_dataset()
    assert all(name.startswith("Synthetic vehicle") for name in d["vehicles"].values())
    for r in d["records"]:
        for k, v in r["values"].items():
            if k in ("gnss.latitude", "gnss.longitude"):
                assert abs(v) < 0.1                       # open ocean near 0°N 0°E


def test_read_model_does_not_import_mcp_or_web_frameworks():
    code = ("import sys, product_v1.read_model as m; "
            "bad=[x for x in ('mcp','fastmcp','fastapi','starlette') if x in sys.modules]; "
            "print(','.join(bad))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ""


def test_mock_review_fixes(m, p):
    planner = Principal("mock|p", frozenset({"planner"}), frozenset({f.VEHICLE_1}))
    with pytest.raises(ReadError) as exc:
        m.get_vehicle_status(planner, vehicle_id=V1, bogus=1)
    assert exc.value.code == "forbidden"
    with pytest.raises(ReadError) as exc:
        m.query_telemetry(p, vehicle_id=str(f.VEHICLE_2), where={}, select={"parameter_ids": ["P8"]})
    assert exc.value.code == "not_found"
    runs = m.list_measurement_runs(p, vehicle_id=V1)["runs"]
    assert all(s["segment_id"] != str(f.SEG_SYNTH) for r in runs for s in r["segments"])
