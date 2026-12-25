"""Analysis screen: time series, comparison, distribution, pairing (scatter), quality.

Comparison-style endpoints take ``targets``: up to 4 comma-separated tokens
  run:<uuid>                 a whole run
  day:YYYY-MM-DD             a calendar day in ``tz`` (display TZ by default)
  range:<ISO>/<ISO>          an explicit window (time zone required, max series span)
Every target is evaluated separately; real and synthetic data are never merged.
"""
from __future__ import annotations

import re
from datetime import timedelta
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Query, Request

from .. import queries as q
from ..db import DataError
from ..drive_checks import check_run
from ..http import DataQ, Ctx, _parse_date, _parse_dt, _pids, bad, local_day_bounds
from ..queries import analysis as qa
from ..queries import pairing as qp
from ..queries import quality as qq

TARGET_RE = re.compile(r"^(run|day|range):(.{1,80})$")


def _span_label(lo, hi, tz: str) -> str:
    a, b = lo.astimezone(ZoneInfo(tz)), hi.astimezone(ZoneInfo(tz))
    return f"{a:%Y-%m-%d %H:%M} – {b:%H:%M}" if a.date() == b.date() else f"{a:%Y-%m-%d %H:%M} – {b:%m-%d %H:%M}"


def parse_targets(conn, c: Ctx, vid: UUID, raw: str, tz: str) -> list[qa.Target]:
    tokens = [x.strip() for x in (raw or "").split(",") if x.strip()]
    if not tokens:
        raise bad("targets を1つ以上指定してください（run:<id>、day:YYYY-MM-DD、range:<from>/<to>）")
    if len(tokens) > qa.MAX_TARGETS:
        raise bad(f"targets は最大 {qa.MAX_TARGETS} 件です", "too_many_targets")
    if len(set(tokens)) != len(tokens):
        raise bad("targets に同じ対象が重複しています")
    out = []
    for tok in tokens:
        m = TARGET_RE.match(tok)
        if not m:
            raise bad("targets の形式が不正です（run:<id>、day:YYYY-MM-DD、range:<from>/<to>）")
        kind, val = m.groups()
        if kind == "run":
            try:
                run_id = UUID(val)
            except ValueError:
                raise bad("記録の ID が不正です") from None
            if q.run_vehicle(conn, run_id) != vid:
                raise DataError(404, "not_found", "記録が見つかりません")
            span = q.run_span(conn, vid, run_id)
            lo, hi = (span[0], span[1] + timedelta(microseconds=1)) if span else (None, None)
            if lo is not None and hi - lo > timedelta(hours=c.s.series_max_span_hours):
                raise bad(f"記録の長さが {c.s.series_max_span_hours} 時間を超えるため比較できません。"
                          "時間範囲を指定してください", "range_too_large")
            out.append(qa.Target(tok, "run", lo, hi, run_id, label=_span_label(lo, hi, tz) if lo else "記録"))
        elif kind == "day":
            d = _parse_date(val, "day")
            lo, hi = local_day_bounds(d, d, tz)
            out.append(qa.Target(tok, "day", lo, hi, None, label=d.isoformat()))
        else:
            parts = val.split("/")
            if len(parts) != 2:
                raise bad("range は <from>/<to> で指定してください")
            lo, hi = _parse_dt(parts[0], "range.from"), _parse_dt(parts[1], "range.to")
            if hi <= lo:
                raise bad("range の終了は開始より後にしてください")
            if hi - lo > timedelta(hours=c.s.series_max_span_hours):
                raise bad(f"時間範囲は最大 {c.s.series_max_span_hours} 時間です", "range_too_large")
            out.append(qa.Target(tok, "range", lo, hi, None, label=_span_label(lo, hi, tz)))
    return out


def register(app, c: Ctx) -> None:
    s, database, checker = c.s, c.database, c.checker
    vehicle_scope, tz_of = c.vehicle_scope, c.tz_of

    def _window(conn, vid, run_id, from_, to, max_hours):
        if run_id is not None:
            if q.run_vehicle(conn, run_id) != vid:
                raise DataError(404, "not_found", "記録が見つかりません")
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

    def _no_position(pids):
        if any(p in q.POSITION_IDS for p in pids):
            raise bad("緯度・経度は解析では扱いません（走行履歴を使用してください）", "position_not_allowed")

    @app.get("/api/vehicles/{vid}/series")
    def series(request: Request, vid: UUID, parameter_ids: str, data: DataQ = "real", run_id: UUID | None = None,
               from_: Annotated[str | None, Query(alias="from")] = None, to: str | None = None,
               time_basis: Annotated[str, Query(pattern="^(captured|received)$")] = "captured",
               max_points: Annotated[int | None, Query(ge=50)] = None):
        checker.require()
        pids = _pids(parameter_ids, s.series_max_params, True)
        _no_position(pids)
        mp = min(max_points or s.series_max_points, s.series_max_points)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            win = _window(conn, vid, run_id, from_, to, s.series_max_span_hours)
            if win is None:
                return {"series": [], "markers": [], "window": None, "time_basis": time_basis,
                        "data": data, "notes": ["empty_run"]}
            return q.series(conn, s, vid, pids, win[0], win[1], data, run_id, time_basis, mp)

    @app.get("/api/vehicles/{vid}/analysis/compare")
    def compare(request: Request, vid: UUID, targets: str, parameter_ids: str, data: DataQ = "real", tz: str | None = None):
        checker.require()
        pids = _pids(parameter_ids, s.series_max_params, True)
        _no_position(pids)
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            return qa.compare(conn, vid, pids, parse_targets(conn, c, vid, targets, z), data)

    @app.get("/api/vehicles/{vid}/analysis/histogram")
    def histogram(request: Request, vid: UUID, targets: str, parameter_id: str, data: DataQ = "real", tz: str | None = None,
                  bins: Annotated[int, Query(ge=1, le=qa.MAX_HIST_BINS)] = qa.DEFAULT_HIST_BINS):
        checker.require()
        pid = _pids(parameter_id, 1, True)[0]
        _no_position([pid])
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            return qa.histogram(conn, vid, pid, parse_targets(conn, c, vid, targets, z), data, bins)

    @app.get("/api/vehicles/{vid}/analysis/pairs")
    def pairs(request: Request, vid: UUID, targets: str, x: str, y: str, data: DataQ = "real", tz: str | None = None,
              tolerance_ms: Annotated[int, Query(ge=0, le=qp.MAX_TOLERANCE_MS)] = 250):
        checker.require()
        px, py = _pids(x, 1, True)[0], _pids(y, 1, True)[0]
        _no_position([px, py])
        if px == py:
            raise bad("x と y には別の項目を指定してください")
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            return qp.pairs(conn, vid, px, py, parse_targets(conn, c, vid, targets, z), data, tolerance_ms)

    @app.get("/api/vehicles/{vid}/analysis/checks")
    def checks(request: Request, vid: UUID, run_id: UUID, data: DataQ = "real"):
        checker.require()
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            win = _window(conn, vid, run_id, None, None, s.series_max_span_hours)
            return {"run_id": str(run_id), "data": data,
                    "window": None if win is None else {"from": q._iso(win[0]), "to": q._iso(win[1])},
                    **check_run(conn, vid, run_id, q.profiles(conn, vid), data == "synthetic")}

    @app.get("/api/vehicles/{vid}/analysis/quality")
    def quality(request: Request, vid: UUID, targets: str, data: DataQ = "real", tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid, request)
            return qq.quality(conn, vid, parse_targets(conn, c, vid, targets, z), data)
