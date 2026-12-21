"""Long-format CSV export (streamed) and its pre-check estimate.

Request flow (both endpoints share ``_plan``):
1. validate the request and the window (run or local calendar days);
2. in one read transaction: take the ``received_at`` cut-off and count the rows
   (the count, the limit check and the streamed rows use the same cut-off);
3. ``export.csv`` streams the CSV from a server-side cursor in a second read
   transaction. PostgreSQL builds each line's text (``queries.export``), Python only
   adds the value and joins a batch, so memory stays bounded by one batch.

Transfer: when the client accepts gzip the body is gzip-compressed while streaming
(``Content-Encoding: gzip``; browsers save the decompressed CSV). The CSV is very
repetitive (UUIDs, timestamps), so this cuts the bytes on the Tunnel by ~10x.
"""
from __future__ import annotations

import csv
import io
import logging
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import Request
from fastapi.responses import StreamingResponse
from psycopg.rows import tuple_row

from .. import queries as q
from ..db import DataError
from ..http import Ctx, DataQ, _parse_date, _pids, bad, csv_safe, local_day_bounds
from ..queries import export as qx

log = logging.getLogger("romlogger_web")

HEADER = ["record_id", "run_id", "segment_id", "record_kind", "captured_at_utc",
          "captured_at_local({tz})", "received_at_utc", "data_class", "source_kind",
          "sensor_kind", "parameter_id", "parameter_name", "unit", "value",
          "event_type", "profile_revision_id", "sequence"]
INCOMPLETE_LIMIT = ("\r\n#EXPORT_INCOMPLETE: 出力行数が上限を超えたため途中で打ち切りました。"
                    "このファイルは不完全です\r\n")
INCOMPLETE_ERROR = "\r\n#EXPORT_INCOMPLETE: 出力が途中で中断されました。このファイルは不完全です\r\n"
FETCH_ROWS = 5000          # server-side cursor batch (one FETCH must stay under statement_timeout)
GZIP_LEVEL = 1             # fastest level: ~1 s CPU per 260 MB, still ~10x smaller (docs/api.md)
# Average bytes per CSV line measured on the synthetic 1 h run (ECU 8 Hz + IMU 20 Hz + GNSS):
# 261,017,859 B / 789,122 rows. Used only for the size estimate shown before download.
EST_BYTES_PER_ROW = 331
EST_GZIP_RATIO = 0.11


@dataclass
class _Plan:
    params: dict
    rows: int
    tz: str
    filename: str


def _name_unit_arrays(profs: dict) -> dict:
    """(profile_revision_id, parameter_id) -> pre-formatted "name,unit" CSV fragment,
    as parallel arrays for queries.export.EXPORT_LINE_JOIN."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="")
    prids, pids, frags = [], [], []
    for prid, prof in profs.items():
        for pid, (name, unit) in prof.get("params", {}).items():
            buf.seek(0), buf.truncate()
            w.writerow([csv_safe(name), csv_safe(unit)])
            prids.append(prid), pids.append(pid), frags.append(buf.getvalue())
    return {"nm_prid": prids, "nm_pid": pids, "nm_frag": frags}


def _accepts_gzip(request: Request) -> bool:
    for part in request.headers.get("accept-encoding", "").lower().split(","):
        token, _, rest = part.strip().partition(";")
        if token.strip() == "gzip":
            return rest.replace(" ", "") not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return False


def register(app, c: Ctx) -> None:
    s, database, checker = c.s, c.database, c.checker
    vehicle_scope, tz_of = c.vehicle_scope, c.tz_of

    def _plan(vid, data, run_id, from_date, to_date, parameter_ids, include_position,
              include_markers, tz) -> _Plan:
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
                      "markers": include_markers, "tz": z, "cut": None}
            # Same received_at cut-off for the pre-count and the streamed rows. The
            # time zone is also checked here, so PostgreSQL rejecting it is a 422 and
            # not a broken file after the headers were sent.
            params["cut"] = conn.execute("SELECT now() AS t, now() AT TIME ZONE %(tz)s AS l",
                                         params).fetchone()["t"]
            n = conn.execute(qx.export_query(data, "count(*) AS n"), params).fetchone()["n"]
        fname = f"romlogger_{data}_{(str(run_id)[:8] if run_id else f'{from_date}_{to_date}')}.csv"
        return _Plan(params, n, z, fname)

    def _too_large(n: int) -> DataError:
        return DataError(413, "export_too_large",
                         f"出力行数 {n} が上限 {s.export_max_rows} を超えます。期間や項目を絞ってください")

    @app.get("/api/vehicles/{vid}/export/estimate")
    def export_estimate(vid: UUID, data: DataQ = "real", run_id: UUID | None = None,
                        from_date: str | None = None, to_date: str | None = None,
                        parameter_ids: str | None = None, include_position: bool = False,
                        include_markers: bool = True, tz: str | None = None):
        """Row count and an approximate size, for the confirmation shown before download."""
        p = _plan(vid, data, run_id, from_date, to_date, parameter_ids, include_position,
                  include_markers, tz)
        return {"rows": p.rows, "max_rows": s.export_max_rows, "over_limit": p.rows > s.export_max_rows,
                "estimated_bytes": p.rows * EST_BYTES_PER_ROW,
                "estimated_gzip_bytes": int(p.rows * EST_BYTES_PER_ROW * EST_GZIP_RATIO),
                "estimate_basis": "average line length of the synthetic 1 h run; actual size varies"}

    @app.get("/api/vehicles/{vid}/export.csv")
    def export_csv(request: Request, vid: UUID, data: DataQ = "real", run_id: UUID | None = None,
                   from_date: str | None = None, to_date: str | None = None,
                   parameter_ids: str | None = None, include_position: bool = False,
                   include_markers: bool = True, tz: str | None = None):
        p = _plan(vid, data, run_id, from_date, to_date, parameter_ids, include_position,
                  include_markers, tz)
        if p.rows > s.export_max_rows:
            raise _too_large(p.rows)
        gz = _accepts_gzip(request)
        header_line = ",".join(HEADER).replace("{tz}", p.tz)

        def text_chunks():
            yield "\ufeff" + header_line + "\r\n"
            written = 0
            try:
                with database.read() as conn2:
                    # unit/name definitions from the same snapshot as the rows
                    names = _name_unit_arrays(q.profiles(conn2, vid))
                    cur = conn2.cursor(name="export", row_factory=tuple_row)
                    cur.itersize = FETCH_ROWS
                    cur.execute(qx.export_query(
                        data, qx.EXPORT_LINE_COLUMNS,
                        "ORDER BY r.captured_at, r.record_id, v.parameter_id LIMIT %(lim)s",
                        join=qx.EXPORT_LINE_JOIN),
                        {**p.params, **names, "lim": s.export_max_rows + 1})
                    while True:
                        batch = cur.fetchmany(FETCH_ROWS)
                        if not batch:
                            break
                        over = written + len(batch) > s.export_max_rows
                        if over:   # row limit enforced while streaming too
                            batch = batch[:s.export_max_rows - written]
                        yield "".join([pre + post + "\r\n" if v is None else f"{pre}{v!r}{post}\r\n"
                                       for pre, v, post in batch])
                        written += len(batch)
                        if over:
                            yield INCOMPLETE_LIMIT
                            return
            except Exception:  # noqa: BLE001 - headers are already sent; mark the file
                log.warning("export aborted after %d rows", written)
                yield INCOMPLETE_ERROR

        def body():
            if not gz:
                for t in text_chunks():
                    yield t.encode("utf-8")
                return
            comp = zlib.compressobj(GZIP_LEVEL, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
            for t in text_chunks():
                out = comp.compress(t.encode("utf-8"))
                if out:
                    yield out
            yield comp.flush()

        headers = {"Content-Disposition": f'attachment; filename="{p.filename}"',
                   "X-Export-Rows": str(p.rows), "Vary": "Accept-Encoding",
                   "Cache-Control": "no-store"}
        if gz:
            headers["Content-Encoding"] = "gzip"
        return StreamingResponse(body(), media_type="text/csv; charset=utf-8", headers=headers)
