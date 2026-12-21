"""Long-format CSV export (streamed)."""
from __future__ import annotations

from datetime import date, timedelta  # noqa: F401
from typing import Annotated  # noqa: F401
from uuid import UUID  # noqa: F401

from fastapi import Query  # noqa: F401

from .. import queries as q  # noqa: F401
from ..db import DataError  # noqa: F401
from ..http import (DataAllQ, DataQ, Ctx, _parse_date, _parse_dt, _pids, bad,  # noqa: F401
                    local_day_bounds)
import csv  # noqa: E402
import io  # noqa: E402
import logging  # noqa: E402
from datetime import datetime, timezone  # noqa: E402,F401
from zoneinfo import ZoneInfo  # noqa: E402

from fastapi.responses import StreamingResponse  # noqa: E402

from ..http import csv_safe  # noqa: E402

log = logging.getLogger("romlogger_web")


def register(app, c: Ctx) -> None:
    s, database, checker = c.s, c.database, c.checker
    vehicle_scope, tz_of = c.vehicle_scope, c.tz_of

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
