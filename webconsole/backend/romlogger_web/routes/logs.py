"""Log calendar, run list and run detail."""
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

    @app.get("/api/vehicles/{vid}/calendar")
    def calendar(request: Request, vid: UUID, month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")],
                 tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        y, m = map(int, month.split("-"))
        first = date(y, m, 1)
        last = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
        lo, hi = local_day_bounds(first, last, z)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            return {"month": month, "tz": z, "days": q.calendar(conn, vid, z, lo, hi)}

    @app.get("/api/vehicles/{vid}/runs")
    def runs(request: Request, vid: UUID, from_date: str | None = None, to_date: str | None = None,
             data: DataAllQ = "all", tz: str | None = None,
             limit: Annotated[int, Query(ge=1, le=200)] = 50,
             offset: Annotated[int, Query(ge=0, le=100000)] = 0):
        checker.require()
        z = tz_of(tz)
        lo = hi = None
        if from_date or to_date:
            if not (from_date and to_date):
                raise bad("from_date と to_date は両方指定してください")
            d0, d1 = _parse_date(from_date, "from_date"), _parse_date(to_date, "to_date")
            if d1 < d0:
                raise bad("to_date は from_date 以降にしてください")
            if (d1 - d0).days + 1 > s.runs_max_days:
                raise bad(f"期間は最大 {s.runs_max_days} 日です", "range_too_large")
            lo, hi = local_day_bounds(d0, d1, z)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            res = q.runs(conn, vid, lo, hi, data, z, limit, offset)
        return {**res, "tz": z, "limit": limit, "offset": offset}

    @app.get("/api/vehicles/{vid}/runs/{run_id}")
    def run_detail(request: Request, vid: UUID, run_id: UUID, tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            res = q.run_detail(conn, vid, run_id, z)
        if res is None:
            raise DataError(404, "not_found", "記録が見つかりません")
        return res
