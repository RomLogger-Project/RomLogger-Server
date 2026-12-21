"""RomLogger Web Console API + static SPA (read-only).

No login/session of its own: authentication is delegated to Cloudflare Access
(optional JWT re-verification in access.py). Every data endpoint first checks the
DB read contract (contract.py) and fails closed with 503 when it is not met.
"""
from __future__ import annotations

import csv
import io
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from . import __version__, queries as q
from .access import HEADER as ACCESS_HEADER, AccessVerifier
from .config import Settings, load
from .contract import ContractChecker
from .db import Database, DataError

log = logging.getLogger("romlogger_web")

PID_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
DataQ = Annotated[str, Query(pattern="^(real|synthetic)$")]
DataAllQ = Annotated[str, Query(pattern="^(real|synthetic|all)$")]

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
}


def _csp(tiles_origin: str) -> str:
    # Map tiles are the only possible external fetch, and only after explicit opt-in.
    img = "'self' data: blob:" + (f" {tiles_origin}" if tiles_origin else "")
    return ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            f"img-src {img}; connect-src 'self'; font-src 'self' data:; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


TILE_ORIGIN = "https://tile.openstreetmap.org"


def _err(exc: DataError) -> JSONResponse:
    return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status)


def bad(message: str, code: str = "invalid_request") -> DataError:
    return DataError(422, code, message)


def _parse_date(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise bad(f"{name} は YYYY-MM-DD で指定してください") from None


def _parse_dt(value: str, name: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise bad(f"{name} は ISO 8601（タイムゾーン付き）で指定してください") from None
    if dt.tzinfo is None:
        raise bad(f"{name} にはタイムゾーンが必要です")
    return dt.astimezone(timezone.utc)


def local_day_bounds(d_from: date, d_to: date, tz: str) -> tuple[datetime, datetime]:
    """[start of d_from, start of d_to + 1 day) in tz, returned in UTC."""
    z = ZoneInfo(tz)
    lo = datetime.combine(d_from, time(0), tzinfo=z).astimezone(timezone.utc)
    hi = datetime.combine(d_to + timedelta(days=1), time(0), tzinfo=z).astimezone(timezone.utc)
    return lo, hi


def _pids(raw: str | None, maximum: int, required: bool) -> list[str]:
    items = [p.strip() for p in (raw or "").split(",") if p.strip()]
    if required and not items:
        raise bad("parameter_ids を1つ以上指定してください")
    if len(items) > maximum:
        raise bad(f"parameter_ids は最大 {maximum} 件です", "too_many_parameters")
    for p in items:
        if not PID_RE.match(p):
            raise bad("parameter_ids に使えない文字が含まれています")
    return list(dict.fromkeys(items))


_FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n", "|", "%")


def csv_safe(value) -> str:
    """Neutralise spreadsheet formula injection in TEXT cells (numbers stay numeric)."""
    if value is None:
        return ""
    s = str(value)
    if s and s[0] in _FORMULA:
        return "'" + s
    return s


def create_app(settings: Settings | None = None, db: Database | None = None,
               verifier: AccessVerifier | None = None) -> FastAPI:
    s = settings or load()
    database = db or Database(s)
    checker = ContractChecker(database, s)
    if verifier is None and s.access_enabled:
        verifier = AccessVerifier(s.access_team_domain, s.access_aud)

    app = FastAPI(title="RomLogger Web Console", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
    app.state.settings, app.state.db, app.state.checker = s, database, checker

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if verifier is not None and not await run_in_threadpool(
                verifier.verify, request.headers.get(ACCESS_HEADER)):
            resp = JSONResponse({"error": {"code": "forbidden", "message": "アクセスが拒否されました"}},
                                status_code=403)
        else:
            resp = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        resp.headers.setdefault("Content-Security-Policy", _csp(TILE_ORIGIN))
        return resp

    @app.exception_handler(DataError)
    async def data_error(_request: Request, exc: DataError):
        return _err(exc)

    def vehicle_scope(conn, vid: UUID):
        if not q.vehicle_exists(conn, vid):
            raise DataError(404, "not_found", "車両が見つかりません")

    def tz_of(tz: str | None) -> str:
        name = tz or s.display_tz
        try:
            ZoneInfo(name)
        except Exception:  # noqa: BLE001
            raise bad("tz が不正です") from None
        return name

    # ------------------------------------------------------------- meta
    @app.get("/api/health")
    def health():
        """Liveness only (no DB access)."""
        return {"status": "ok", "version": __version__}

    @app.get("/api/status")
    def status():
        result = checker.check(force=True)
        body = {"version": __version__, "display_tz": s.display_tz,
                "contract": {k: result[k] for k in ("ok", "code", "schema_version", "problems")},
                "verified_schema_versions": list(s.schema_versions),
                "access_jwt_verification": s.access_enabled,
                "limits": {"series_max_params": s.series_max_params,
                           "series_max_span_hours": s.series_max_span_hours,
                           "series_max_points": s.series_max_points,
                           "runs_max_days": s.runs_max_days,
                           "export_max_rows": s.export_max_rows,
                           "export_max_span_days": s.export_max_span_days,
                           "gnss_break_seconds": s.gnss_break_seconds,
                           "gnss_max_accuracy_m": s.gnss_max_accuracy_m,
                           "series_break_seconds": s.series_break_seconds},
                "map_tiles": {"default": "off", "provider_origin": TILE_ORIGIN}}
        return JSONResponse(body, status_code=200 if result["ok"] else 503)

    # ------------------------------------------------------------- data
    @app.get("/api/vehicles")
    def vehicles():
        checker.require()
        with database.read() as conn:
            return {"items": q.list_vehicles(conn)}

    @app.get("/api/vehicles/{vid}/overview")
    def overview(vid: UUID, tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid)
            return q.overview(conn, vid, z)

    @app.get("/api/vehicles/{vid}/parameters")
    def parameters(vid: UUID, run_id: UUID | None = None):
        checker.require()
        with database.read() as conn:
            vehicle_scope(conn, vid)
            if run_id is not None and q.run_vehicle(conn, run_id) != vid:
                raise DataError(404, "not_found", "run が見つかりません")
            return {"items": q.parameter_catalog(conn, vid, run_id)}

    @app.get("/api/vehicles/{vid}/calendar")
    def calendar(vid: UUID, month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")],
                 tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        y, m = map(int, month.split("-"))
        first = date(y, m, 1)
        last = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
        lo, hi = local_day_bounds(first, last, z)
        with database.read() as conn:
            vehicle_scope(conn, vid)
            return {"month": month, "tz": z, "days": q.calendar(conn, vid, z, lo, hi)}

    @app.get("/api/vehicles/{vid}/runs")
    def runs(vid: UUID, from_date: str | None = None, to_date: str | None = None,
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
            vehicle_scope(conn, vid)
            res = q.runs(conn, vid, lo, hi, data, z, limit, offset)
        return {**res, "tz": z, "limit": limit, "offset": offset}

    @app.get("/api/vehicles/{vid}/runs/{run_id}")
    def run_detail(vid: UUID, run_id: UUID, tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid)
            res = q.run_detail(conn, vid, run_id, z)
        if res is None:
            raise DataError(404, "not_found", "run が見つかりません")
        return res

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

    @app.get("/api/vehicles/{vid}/trips")
    def trips(vid: UUID, date_: Annotated[str | None, Query(alias="date")] = None,
              run_id: UUID | None = None, data: DataQ = "real", tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        with database.read() as conn:
            vehicle_scope(conn, vid)
            if run_id is not None:
                if q.run_vehicle(conn, run_id) != vid:
                    raise DataError(404, "not_found", "run が見つかりません")
                span = q.run_span(conn, vid, run_id)
                if span is None:
                    return {"date": None, "tz": z, "data": data, "trips": []}
                lo, hi = span[0], span[1] + timedelta(microseconds=1)
                if hi - lo > timedelta(hours=48):
                    raise bad("run が長すぎるため日付を指定してください", "range_too_large")
            elif date_:
                d = _parse_date(date_, "date")
                lo, hi = local_day_bounds(d, d, z)
            else:
                raise bad("date または run_id を指定してください")
            pts = q.gnss_points(conn, vid, lo, hi, data, run_id, s.trip_max_points)
            if len(pts) > s.trip_max_points:
                raise bad("GNSS点が多すぎます。run を指定してください", "too_many_points")
            day_runs = q.runs(conn, vid, lo, hi, data, z, 200, 0)["items"]
        by_run: dict = {}
        for p in pts:
            by_run.setdefault(str(p["run_id"]), []).append(p)
        out = []
        for r in day_runs:
            if run_id is not None and r["run_id"] != str(run_id):
                continue
            out.append({**r, "track": q.build_track(by_run.get(r["run_id"], []), s)
                        if by_run.get(r["run_id"]) else None})
        return {"date": date_, "tz": z, "data": data, "trips": out,
                "rules": {"break_seconds": s.gnss_break_seconds,
                          "max_accuracy_m": s.gnss_max_accuracy_m,
                          "max_speed_mps": s.gnss_max_speed_mps,
                          "stationary_mps": q.STATIONARY_MPS,
                          "stationary_min_step_m": q.STATIONARY_MIN_STEP_M}}

    @app.get("/api/vehicles/{vid}/export.csv")
    def export_csv(vid: UUID, data: DataQ = "real", run_id: UUID | None = None,
                   from_date: str | None = None, to_date: str | None = None,
                   parameter_ids: str | None = None, include_position: bool = False,
                   include_markers: bool = True, tz: str | None = None):
        checker.require()
        z = tz_of(tz)
        pids = _pids(parameter_ids, 200, False)
        if not include_position and any(p in q.POSITION_IDS for p in pids):
            raise bad("緯度・経度を出力するには include_position=true を明示してください",
                      "position_not_selected")
        with database.read() as conn:
            vehicle_scope(conn, vid)
            if run_id is not None:
                if q.run_vehicle(conn, run_id) != vid:
                    raise DataError(404, "not_found", "run が見つかりません")
                span = q.run_span(conn, vid, run_id)
                lo, hi = (span[0], span[1] + timedelta(microseconds=1)) if span else (
                    datetime(1970, 1, 1, tzinfo=timezone.utc),) * 2
            elif from_date and to_date:
                d0, d1 = _parse_date(from_date, "from_date"), _parse_date(to_date, "to_date")
                if d1 < d0:
                    raise bad("to_date は from_date 以降にしてください")
                if (d1 - d0).days + 1 > s.export_max_span_days:
                    raise bad(f"期間は最大 {s.export_max_span_days} 日です", "range_too_large")
                lo, hi = local_day_bounds(d0, d1, z)
            else:
                raise bad("run_id または from_date/to_date を指定してください")
            params = {"v": vid, "lo": lo, "hi": hi, "run": run_id, "pids": pids,
                      "pos": include_position, "posids": list(q.POSITION_IDS),
                      "markers": include_markers, "cut": None}
            # Same received_at cut-off for the pre-count and the streamed rows.
            params["cut"] = conn.execute("SELECT now() AS t").fetchone()["t"]
            n = conn.execute(q.export_query(data, "count(*) AS n"), params).fetchone()["n"]
            if n > s.export_max_rows:
                raise DataError(413, "export_too_large",
                                f"出力行数 {n} が上限 {s.export_max_rows} を超えます。期間や項目を絞ってください")
        zone = ZoneInfo(z)
        header = ["record_id", "run_id", "segment_id", "record_kind", "captured_at_utc",
                  f"captured_at_local({z})", "received_at_utc", "data_class", "source_kind",
                  "sensor_kind", "parameter_id", "parameter_name", "unit", "value",
                  "event_type", "profile_revision_id", "sequence"]
        fname = f"romlogger_{data}_{(str(run_id)[:8] if run_id else f'{from_date}_{to_date}')}.csv"

        def rows():
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\r\n")
            buf.write("\ufeff")
            w.writerow(header)
            yield buf.getvalue()
            buf.seek(0), buf.truncate()
            written = 0
            try:
                with database.read() as conn2:
                    # unit/name definitions from the same snapshot as the rows
                    profs = q.profiles(conn2, vid)
                    cur = conn2.cursor(name="export")
                    cur.itersize = 2000
                    cur.execute(q.export_query(
                        data, q.EXPORT_COLUMNS,
                        "ORDER BY r.captured_at, r.record_id, v.parameter_id LIMIT %(lim)s"),
                        {**params, "lim": s.export_max_rows + 1})
                    for r in cur:
                        if written >= s.export_max_rows:   # row limit enforced while streaming too
                            yield buf.getvalue()
                            buf.seek(0), buf.truncate()
                            yield ("\r\n#EXPORT_INCOMPLETE: 出力行数が上限を超えたため途中で打ち切りました。"
                                   "このファイルは不完全です\r\n")
                            return
                        name = unit = None
                        if r["parameter_id"] is not None:
                            name, unit = (profs.get(r["profile_revision_id"]) or {}).get(
                                "params", {}).get(r["parameter_id"], (None, None))
                        w.writerow([
                            r["record_id"], r["run_id"], r["segment_id"] or "", r["kind"],
                            q._iso(r["captured_at"]), r["captured_at"].astimezone(zone).isoformat(),
                            q._iso(r["received_at"]),
                            r["data_class"],
                            r["source_kind"], r["sensor_kind"] or "", csv_safe(r["parameter_id"]),
                            csv_safe(name), csv_safe(unit),
                            "" if r["value"] is None else repr(float(r["value"])),
                            csv_safe(r["event_type"]), r["profile_revision_id"] or "",
                            "" if r["sequence"] is None else r["sequence"]])
                        written += 1
                        if written % 2000 == 0:
                            yield buf.getvalue()
                            buf.seek(0), buf.truncate()
                yield buf.getvalue()
            except Exception:  # noqa: BLE001 - headers are already sent; mark the file
                log.warning("export aborted after %d rows", written)
                yield "\r\n#EXPORT_INCOMPLETE: 出力が途中で中断されました。このファイルは不完全です\r\n"

        return StreamingResponse(rows(), media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="{fname}"', "X-Export-Rows": str(n)})

    # ------------------------------------------------------------- SPA
    static = Path(s.static_dir) if s.static_dir else None
    if static and static.is_dir():
        index = static / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise DataError(404, "not_found", "API が見つかりません")
            target = (static / path).resolve()
            if path and target.is_file() and static.resolve() in target.parents:
                return FileResponse(target)
            return FileResponse(index)

    return app
