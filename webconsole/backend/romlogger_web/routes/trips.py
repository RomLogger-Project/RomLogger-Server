"""GNSS trips (tracks and distance estimate)."""
from __future__ import annotations

from datetime import date, timedelta  # noqa: F401
from typing import Annotated  # noqa: F401
from uuid import UUID  # noqa: F401

from fastapi import Query, Request  # noqa: F401

from .. import queries as q  # noqa: F401
from ..db import DataError  # noqa: F401
from ..http import (DataAllQ, DataQ, Ctx, _parse_date, _parse_dt, _pids, bad,  # noqa: F401
                    local_day_bounds)


def register(app, c: Ctx) -> None:
    s, database, checker = c.s, c.database, c.checker
    vehicle_scope, tz_of = c.vehicle_scope, c.tz_of

    @app.get("/api/vehicles/{vid}/trips")
    def trips(request: Request, vid: UUID, date_: Annotated[str | None, Query(alias="date")] = None,
              run_id: UUID | None = None, data: DataQ = "real", tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        with database.read() as conn:
            access = vehicle_scope(conn, vid, request)
            if run_id is not None:
                if q.run_vehicle(conn, run_id) != vid:
                    raise DataError(404, "not_found", "記録が見つかりません")
                span = q.run_span(conn, vid, run_id)
                if span is None:
                    return {"date": None, "tz": z, "data": data, "trips": [], "show_position": access.position}
                lo, hi = span[0], span[1] + timedelta(microseconds=1)
                if hi - lo > timedelta(hours=48):
                    raise bad("記録が長すぎるため、日付を指定してください", "range_too_large")
            elif date_:
                d = _parse_date(date_, "date")
                lo, hi = local_day_bounds(d, d, z)
            else:
                raise bad("date または run_id を指定してください")
            pts = q.gnss_points(conn, vid, lo, hi, data, run_id, s.trip_max_points)
            if len(pts) > s.trip_max_points:
                raise bad("位置情報が多すぎます。記録を 1 件指定してください", "too_many_points")
            day_runs = q.runs(conn, vid, lo, hi, data, z, 200, 0)["items"]
        by_run: dict = {}
        for p in pts:
            by_run.setdefault(str(p["run_id"]), []).append(p)
        out = []
        for r in day_runs:
            if run_id is not None and r["run_id"] != str(run_id):
                continue
            track = q.build_track(by_run[r["run_id"]], s) if by_run.get(r["run_id"]) else None
            if track and not access.position:         # distance and speed only
                track.update(segments=[], start=None, end=None)
            out.append({**r, "track": track})
        return {"date": date_, "tz": z, "data": data, "trips": out, "show_position": access.position,
                "rules": {"break_seconds": s.gnss_break_seconds,
                          "max_accuracy_m": s.gnss_max_accuracy_m,
                          "max_speed_mps": s.gnss_max_speed_mps,
                          "stationary_mps": q.STATIONARY_MPS,
                          "stationary_min_step_m": q.STATIONARY_MIN_STEP_M}}
