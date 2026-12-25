"""Vehicles, overview and parameter catalog."""
from __future__ import annotations

from datetime import date, timedelta  # noqa: F401
from typing import Annotated  # noqa: F401
from uuid import UUID  # noqa: F401

from fastapi import Query, Request  # noqa: F401

from .. import queries as q  # noqa: F401
from .. import vehicle_access as va
from ..db import DataError  # noqa: F401
from ..http import (DataAllQ, DataQ, Ctx, _parse_date, _parse_dt, _pids, bad,  # noqa: F401
                    local_day_bounds)


def register(app, c: Ctx) -> None:
    database, checker = c.database, c.checker
    vehicle_scope, tz_of = c.vehicle_scope, c.tz_of

    # ------------------------------------------------------------- data
    @app.get("/api/vehicles")
    def vehicles(request: Request):
        checker.require()
        with database.read() as conn:
            allowed = va.all_vehicles(conn, request.state.principal)
            items = q.list_vehicles(conn, None if allowed is None else list(allowed))
        for v in items:
            v["access"] = (va.OWNER if allowed is None else allowed[UUID(v["vehicle_id"])]).view()
        return {"items": items}

    @app.get("/api/vehicles/{vid}/overview")
    def overview(request: Request, vid: UUID, tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            return q.overview(conn, vid, z)

    @app.get("/api/vehicles/{vid}/parameters")
    def parameters(request: Request, vid: UUID, run_id: UUID | None = None):
        checker.require()
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            if run_id is not None and q.run_vehicle(conn, run_id) != vid:
                raise DataError(404, "not_found", "記録が見つかりません")
            return {"items": q.parameter_catalog(conn, vid, run_id)}
