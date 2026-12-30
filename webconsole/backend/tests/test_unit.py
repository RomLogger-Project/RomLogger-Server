"""Pure unit tests (no database)."""
from datetime import date, datetime, timedelta, timezone


from fastapi.testclient import TestClient

from romlogger_web import queries as q
from authutil import logged_in, make_settings
from romlogger_web.app import create_app, csv_safe, local_day_bounds
from romlogger_web.contract import REQUIRED_COLUMNS, evaluate
from romlogger_web.queries import logs


def _cols(extra=(), drop=()):
    rows = [{"relname": t, "attname": c, "can_select": True, "can_write": False}
            for t, cs in REQUIRED_COLUMNS.items() for c in cs if (t, c) not in drop]
    rows += [{"relname": t, "attname": c, "can_select": True, "can_write": False} for t, c in extra]
    return rows


def test_merged_spans_do_not_overlap():
    t = [datetime(2026, 12, d, tzinfo=timezone.utc) for d in range(1, 10)]
    assert logs._merged([(t[4], t[6]), (t[0], t[2]), (t[1], t[3]), (t[5], t[5])]) == [(t[0], t[3]), (t[4], t[6])]
    assert logs._merged([(t[0], t[1]), (t[1], t[2])]) == [(t[0], t[2])]
    assert logs._merged([]) == []


def test_contract_ok():
    assert evaluate({}, [], _cols(), [], "0008_device_enrollment", ("0008_device_enrollment",)) == []


def test_contract_violations_are_reported():
    probs = evaluate({"rolsuper": True}, [{"relname": "v1_values", "priv": "INSERT"}],
                     _cols(extra=[("v1_devices", "token_sha256"), ("v1_enrollment_codes", "code_hmac")],
                           drop=[("v1_records", "captured_at")]),
                     [{"relname": "v1_reconciliations_id_seq"}], "0010_future", ("0008_device_enrollment", "0009_admin_audit"))
    text = "\n".join(probs)
    for needle in ("rolsuper", "INSERT on v1_values", "secret column readable: v1_devices.token_sha256",
                   "v1_enrollment_codes.code_hmac", "required column not readable: v1_records.captured_at",
                   "sequence privilege", "0010_future"):
        assert needle in text


def test_contract_unknown_version():
    assert evaluate({}, [], _cols(), [], None, ("x",))


def test_csv_safe_neutralises_formulas():
    for bad in ("=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx", "\rx", "|x", "%x"):
        assert csv_safe(bad).startswith("'")
    assert csv_safe("Engine Speed") == "Engine Speed"
    assert csv_safe(None) == ""


def test_local_day_bounds_tokyo():
    lo, hi = local_day_bounds(date(2026, 12, 10), date(2026, 12, 10), "Asia/Tokyo")
    assert lo == datetime(2026, 12, 9, 15, tzinfo=timezone.utc)
    assert hi == datetime(2026, 12, 10, 15, tzinfo=timezone.utc)


def test_track_breaks_and_distance():
    s = make_settings(None)
    t0 = datetime(2026, 12, 10, tzinfo=timezone.utc)
    pts = []
    for i in range(10):
        pts.append({"lat": 35.0 + i * 0.0001, "lon": 139.0, "speed": 11.0, "acc": 3.0,
                    "t": t0 + timedelta(seconds=i), "run_id": "r1", "segment_id": "s1"})
    # 60 s gap, then continue: must NOT be connected
    for i in range(10, 15):
        pts.append({"lat": 35.0 + i * 0.0001, "lon": 139.0, "speed": 11.0, "acc": 3.0,
                    "t": t0 + timedelta(seconds=i + 60), "run_id": "r1", "segment_id": "s1"})
    pts.append({"lat": 35.0015, "lon": 139.0, "speed": None, "acc": 500.0,   # inaccurate: dropped
                "t": t0 + timedelta(seconds=80), "run_id": "r1", "segment_id": "s1"})
    tr = q.build_track(pts, s)
    assert tr["segment_count"] == 2
    assert tr["fixes_dropped"] == 1
    # 9 + 4 steps of ~11.1 m, the 60 s jump is excluded
    assert 140 < tr["distance_m"] < 150


def test_breaks_inserted_between_points():
    t0 = datetime(2026, 12, 10, tzinfo=timezone.utc)
    rows = [{"t": t0, "value": 1.0, "run_id": 1, "segment_id": 1},
            {"t": t0 + timedelta(seconds=1), "value": 2.0, "run_id": 1, "segment_id": 1},
            {"t": t0 + timedelta(seconds=30), "value": 3.0, "run_id": 1, "segment_id": 1},
            {"t": t0 + timedelta(seconds=31), "value": 4.0, "run_id": 2, "segment_id": 9}]
    pts = q._with_breaks(rows, 5)
    assert pts.count(None) == 2 and pts[2] is None and pts[4] is None


def test_not_configured_fails_closed_but_health_ok():
    app = create_app(make_settings(None))
    with logged_in(app, "viewer") as c:
        assert c.get("/api/health").status_code == 200
        r = c.get("/api/vehicles")
        assert r.status_code == 503 and r.json()["error"]["code"] == "not_configured"
        assert c.get("/api/status").status_code == 503


def test_db_down_is_safe_503():
    app = create_app(make_settings("postgresql://romlogger_web:x@127.0.0.1:1/none"))
    with logged_in(app, "viewer") as c:
        r = c.get("/api/vehicles")
        assert r.status_code == 503
        body = r.text
        assert "127.0.0.1" not in body and "password" not in body.lower()


def test_security_headers():
    app = create_app(make_settings(None))
    with logged_in(app, "viewer") as c:
        r = c.get("/api/health")
        assert r.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff"


def test_only_hashed_assets_are_cached(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "font-abc123.woff2").write_bytes(b"x")
    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    with TestClient(create_app(make_settings(None, static_dir=str(tmp_path)))) as c:
        assert "immutable" in c.get("/assets/font-abc123.woff2").headers["cache-control"]
        # A missing asset falls back to index.html, which must never be cached.
        for path in ("/", "/favicon.svg", "/assets/missing.js", "/calendar"):
            assert c.get(path).headers["cache-control"] == "no-store", path


def test_bucket_points_break_on_segment_and_gap():
    rows = [{"b": 1, "seg": "a", "emin": 0.0, "emax": 9.0, "vlo": 1, "vhi": 2, "elo": 1.0, "ehi": 8.0},
            {"b": 2, "seg": "a", "emin": 10.0, "emax": 19.0, "vlo": 1, "vhi": 2, "elo": 11.0, "ehi": 18.0},
            {"b": 2, "seg": "b", "emin": 15.0, "emax": 19.0, "vlo": 5, "vhi": 6, "elo": 15.0, "ehi": 19.0},
            {"b": 4, "seg": "b", "emin": 40.0, "emax": 45.0, "vlo": 5, "vhi": 6, "elo": 41.0, "ehi": 44.0}]
    pts = q._bucket_points(rows, 5)
    assert pts.count(None) == 2          # segment change + 21 s gap
    assert pts[4] is None and pts[7] is None


def test_stationary_jitter_not_counted():
    s = make_settings(None)
    t0 = datetime(2026, 12, 10, tzinfo=timezone.utc)
    pts = [{"lat": 35.0 + (0.00002 if i % 2 else 0.0), "lon": 139.0, "speed": 0.1, "acc": 4.0,
            "t": t0 + timedelta(seconds=i), "run_id": "r", "segment_id": "s"} for i in range(600)]
    assert q.build_track(pts, s)["distance_m"] == 0.0


def test_track_breaks_at_point_without_coordinates():
    s = make_settings(None)
    t0 = datetime(2026, 12, 10, tzinfo=timezone.utc)
    pts = [{"lat": 35.0 + i * 0.0001, "lon": 139.0, "speed": 11.0, "acc": 4.0,
            "t": t0 + timedelta(seconds=i), "run_id": "r", "segment_id": "s"} for i in range(5)]
    pts.insert(3, {"lat": None, "lon": None, "speed": 11.0, "acc": None,   # speed only
                   "t": t0 + timedelta(seconds=2.5), "run_id": "r", "segment_id": "s"})
    tr = q.build_track(pts, s)
    assert tr["segment_count"] == 2 and tr["fixes_dropped"] == 1
    assert 30 < tr["distance_m"] < 36          # 2 + 1 steps of ~11.1 m; the step across is not counted
