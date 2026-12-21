"""Time series for the analysis screen."""
from __future__ import annotations

from datetime import date, timedelta  # noqa: F401
from typing import Annotated  # noqa: F401
from uuid import UUID  # noqa: F401

from fastapi import Query  # noqa: F401

from .. import queries as q  # noqa: F401
from ..db import DataError  # noqa: F401
from ..http import (DataAllQ, DataQ, Ctx, _parse_date, _parse_dt, _pids, bad,  # noqa: F401
                    local_day_bounds)


def register(app, c: Ctx) -> None:
    s, database, checker = c.s, c.database, c.checker
    vehicle_scope = c.vehicle_scope

    def _window(conn, vid, run_id, from_, to, max_hours):
        if run_id is not None:
            if q.run_vehicle(conn, run_id) != vid:
                raise DataError(404, "not_found", "run が見つかりません")
            span = q.run_span(conn, vid, run_id)
            if span is None:
                return None
            lo, hi = span[0], span[1] + timedelta(microseconds=1)
            if from_:
                lo = max(lo, _parse_dt(from_, "from"))
            if to:
                hi = min(hi, _parse_dt(to, "to"))
        else:
            if not (from_ and to):
                raise bad("run_id または from/to を指定してください")
            lo, hi = _parse_dt(from_, "from"), _parse_dt(to, "to")
        if hi <= lo:
            raise bad("to は from より後にしてください")
        if hi - lo > timedelta(hours=max_hours):
            raise bad(f"時間範囲は最大 {max_hours} 時間です", "range_too_large")
        return lo, hi

    @app.get("/api/vehicles/{vid}/series")
    def series(vid: UUID, parameter_ids: str, data: DataQ = "real", run_id: UUID | None = None,
               from_: Annotated[str | None, Query(alias="from")] = None, to: str | None = None,
               time_basis: Annotated[str, Query(pattern="^(captured|received)$")] = "captured",
               max_points: Annotated[int | None, Query(ge=50)] = None):
        checker.require()
        pids = _pids(parameter_ids, s.series_max_params, True)
        if any(p in q.POSITION_IDS for p in pids):
            raise bad("緯度・経度は解析グラフでは扱いません（走行履歴を使用してください）", "position_not_allowed")
        mp = min(max_points or s.series_max_points, s.series_max_points)
        with database.read() as conn:
            vehicle_scope(conn, vid)
            win = _window(conn, vid, run_id, from_, to, s.series_max_span_hours)
            if win is None:
                return {"series": [], "markers": [], "window": None, "time_basis": time_basis,
                        "data": data, "notes": ["empty_run"]}
            return q.series(conn, s, vid, pids, win[0], win[1], data, run_id, time_basis, mp)
