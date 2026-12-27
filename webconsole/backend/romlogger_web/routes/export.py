"""Long-format CSV export (streamed), all runs as one ZIP, and the pre-check estimate.

- ``export.csv``: one run or local calendar days as one CSV.
- ``export.zip``: every run of the vehicle, one run or a range of days, one CSV per run
  (split at ``ZIP_PART_ROWS`` so each file opens in a spreadsheet). No row limit.
  ``format=romraider`` writes RomRaider Logger compatible files instead (``romraider.py``:
  ECU items only, one file per set of measured items; no item selection).
- ``export/estimate``: an upper estimate of the rows, for the page. It is only a hint:
  when it cannot be computed in time ``rows`` is null and the download still works.

Reading: ``_Reader`` walks the records in time order in short steps (``queries.export``),
each step a read transaction of its own. The size of the export therefore never runs into
``statement_timeout``, and no connection is held while the client is slow. A step that
times out is repeated with fewer records. PostgreSQL builds each line's text, Python only
adds the value, so memory stays bounded by one step.

Transfer: when the client accepts gzip the CSV is gzip-compressed while streaming
(``Content-Encoding: gzip``; browsers save the decompressed CSV). The CSV is very
repetitive (UUIDs, timestamps), so this cuts the bytes on the Tunnel by ~10x.
"""
from __future__ import annotations

import csv
import io
import logging
import zipfile
import zlib
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import StreamingResponse
from psycopg.rows import tuple_row

from .. import queries as q
from .. import romraider
from .. import vehicle_access as va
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
INCOMPLETE_ZIP = "出力が途中で中断されました。この ZIP には一部の記録しか入っていません。\r\n"
NO_MATCHING_DATA = "条件に合うデータがありません。\r\n"
NO_ECU_DATA = "この対象には、RomRaider 形式で出力できる ECU の記録がありません。\r\n"
STEP_RECORDS = 1000        # records per step (one record has up to ~64 values)
STEP_MIN_RECORDS = 10      # smallest step tried after timeouts
ZIP_PART_ROWS = 1_000_000  # rows per CSV in the ZIP (spreadsheets stop at 1,048,576)
GZIP_LEVEL = 1             # fastest level: ~1 s CPU per 260 MB, still ~10x smaller (docs/api.md)
# Average bytes per CSV line measured on the synthetic 1 h run (ECU 8 Hz + IMU 20 Hz + GNSS):
# 261,017,859 B / 789,122 rows. Used only for the size estimate shown before download.
EST_BYTES_PER_ROW = 331
EST_GZIP_RATIO = 0.11
# RomRaider format: time and line end, then one short number per item.
EST_WIDE_ROW, EST_WIDE_VALUE, EST_WIDE_RATIO = 10, 7, 0.3
NIL = UUID(int=0)
FormatQ = Literal["long", "romraider"]


@dataclass(frozen=True)
class _Scope:
    """What to export: half-open window ``[lo, hi)``, optionally of one run."""
    vid: UUID
    data: str
    tz: str
    lo: datetime
    hi: datetime
    run: UUID | None
    pids: list
    pos: bool
    markers: bool
    cut: datetime          # received_at upper bound, fixed when the request starts

    def params(self) -> dict:
        return {"v": self.vid, "lo": self.lo, "hi": self.hi, "run": self.run, "pids": self.pids,
                "pos": self.pos, "posids": list(q.POSITION_IDS), "markers": self.markers,
                "tz": self.tz, "cut": self.cut}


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


class _Reader:
    """Reads scopes step by step; the names and run classes are kept between scopes."""

    def __init__(self, database, vid: UUID):
        self.database, self.step = database, STEP_RECORDS
        self.classes: dict[UUID, tuple[bool, bool]] = {}
        with database.read() as conn:
            self.names = _name_unit_arrays(q.profiles(conn, vid))

    _query = staticmethod(qx.step_lines_query)

    @staticmethod
    def _format(rows: list) -> list:
        return [pre + post + "\r\n" if v is None else f"{pre}{v!r}{post}\r\n"
                for pre, v, post in rows]

    def _read_step(self, scope: _Scope, key: tuple) -> tuple[list, tuple | None]:
        """Lines after ``key`` and the next key (None = finished)."""
        params = {**scope.params(), **self.names, "kt": key[0], "kid": key[1], "n": self.step}
        with self.database.read() as conn:
            st = conn.execute(qx.STEP_SQL, params, prepare=False).fetchone()
            if not st["n"]:
                return [], None
            new = [i for i in st["agent_runs"] or [] if i not in self.classes] if scope.markers else []
            if new:
                for r in conn.execute(qx.RUN_CLASS_SQL, {"ids": new}, prepare=False):
                    self.classes[r["run_id"]] = (r["has_s"], r["has_r"])
            runs = [i for i in st["agent_runs"] or [] if i in self.classes]
            params.update(ar_run=runs, ar_s=[self.classes[i][0] for i in runs],
                          ar_r=[self.classes[i][1] for i in runs])
            rows = conn.cursor(row_factory=tuple_row).execute(
                self._query(scope.data), params, prepare=False).fetchall()
        return rows, ((st["last_t"], st["last_id"]) if st["n"] == self.step else None)

    def steps(self, scope: _Scope):
        """Yield the formatted rows of each step (a list; CSV lines here)."""
        key = (scope.lo, NIL)
        while key is not None:
            try:
                rows, key = self._read_step(scope, key)
            except DataError as e:
                if e.code != "db_timeout" or self.step <= STEP_MIN_RECORDS:
                    raise
                self.step = max(STEP_MIN_RECORDS, self.step // 4)
                continue
            self.step = min(STEP_RECORDS, self.step * 2)
            if rows:
                yield self._format(rows)


class _WideReader(_Reader):
    """The ECU records (time, profile revision, item ids, values) instead of CSV lines."""

    def __init__(self, database, vid: UUID):
        super().__init__(database, vid)
        with database.read() as conn:
            self.defined = {i: p["params"] for i, p in q.profiles(conn, vid).items()}

    _query = staticmethod(qx.step_wide_query)

    @staticmethod
    def _format(rows: list) -> list:
        return rows

    def records(self, scope: _Scope):
        for rows in self.steps(scope):
            yield from rows


class _Sink:
    """Write-only target of the streamed ZIP; ``take`` returns what was written since."""

    def __init__(self):
        self.buf = bytearray()

    def write(self, b) -> int:
        self.buf += b
        return len(b)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        out = bytes(self.buf)
        self.buf.clear()
        return out


def _header_line(tz: str) -> str:
    return "\ufeff" + ",".join(HEADER).replace("{tz}", tz) + "\r\n"


def _long_files(z: zipfile.ZipFile, reader: _Reader, runs: list[tuple[str, _Scope]]):
    """Write one CSV per run; ``runs`` = (file name without extension, scope)."""
    empty = True
    for name, scope in runs:
        part, written, f = 0, 0, None
        try:
            for lines in reader.steps(scope):
                if f is None or written + len(lines) > ZIP_PART_ROWS:
                    if f is not None:
                        f.close()
                    part, written = part + 1, 0
                    f = z.open(f"{name}{f'_part{part}' if part > 1 else ''}.csv", "w")
                    f.write(_header_line(scope.tz).encode("utf-8"))
                    empty = False
                f.write("".join(lines).encode("utf-8"))
                written += len(lines)
                yield
        except Exception:
            if f is not None:
                f.write(INCOMPLETE_ERROR.encode("utf-8"))
            raise
        finally:
            if f is not None:
                f.close()
    if empty:
        z.writestr("NO_DATA.txt", NO_MATCHING_DATA.encode("utf-8-sig"))


def _romraider_files(z: zipfile.ZipFile, reader: _WideReader, runs: list[tuple[str, _Scope]]):
    """Write the RomRaider format files, named like RomRaider names its logs."""
    names: set[str] = set()
    for _, scope in runs:
        zone, f, lines = ZoneInfo(scope.tz), None, []
        try:
            for x in romraider.logs(reader.records(scope), lambda i: reader.defined.get(i, {})):
                if isinstance(x, str):
                    lines.append(x)
                    if len(lines) >= STEP_RECORDS:
                        f.write("".join(lines).encode("utf-8"))
                        lines.clear()
                        yield
                    continue
                if f is not None:
                    f.write("".join(lines).encode("utf-8"))
                    f.close()
                start, header = x
                stem = name = f"romraiderlog_{start.astimezone(zone):%Y%m%d_%H%M%S}"
                n = 1
                while name in names:
                    n += 1
                    name = f"{stem}_{n}"
                names.add(name)
                f, lines = z.open(name + ".csv", "w"), [header]
        finally:
            if f is not None:
                f.write("".join(lines).encode("utf-8"))
                f.close()
        yield
    if not names:
        z.writestr("NO_ECU_DATA.txt", NO_ECU_DATA.encode("utf-8-sig"))


def _zip_body(files, reader: _Reader, runs: list[tuple[str, _Scope]]):
    """The ZIP as byte chunks; ``files`` writes the members and yields now and then."""
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, compresslevel=GZIP_LEVEL) as z:
        try:
            for _ in files(z, reader, runs):
                if sink.buf:
                    yield sink.take()
        except Exception as e:  # noqa: BLE001 - headers are already sent; mark the ZIP
            log.warning("zip export aborted: %s", getattr(e, "code", type(e).__name__))
            z.writestr("EXPORT_INCOMPLETE.txt", INCOMPLETE_ZIP.encode("utf-8-sig"))
        yield sink.take()
    yield sink.take()


def register(app, c: Ctx) -> None:
    s, database, checker = c.s, c.database, c.checker
    vehicle_scope, tz_of = c.vehicle_scope, c.tz_of

    def _cut(conn, z: str) -> datetime:
        # The time zone is also checked here, so PostgreSQL rejecting it is a 422 and not
        # a broken file after the headers were sent.
        return conn.execute("SELECT now() AS t, now() AT TIME ZONE %(tz)s AS l",
                            {"tz": z}).fetchone()["t"]

    def _allowed(conn, vid, include_position, request) -> None:
        access = vehicle_scope(conn, vid, request)
        if include_position:
            va.require_position(access)

    def _scope(request, vid, data, run_id, from_date, to_date, parameter_ids, include_position,
               include_markers, tz) -> _Scope:
        checker.require()
        z = tz_of(tz)
        pids = _pids(parameter_ids, 200, False)
        if not include_position and any(p in q.POSITION_IDS for p in pids):
            raise bad("緯度・経度を出力するには include_position=true を明示してください",
                      "position_not_selected")
        with database.read() as conn:
            _allowed(conn, vid, include_position, request)
            if run_id is not None:
                if q.run_vehicle(conn, run_id) != vid:
                    raise DataError(404, "not_found", "記録が見つかりません")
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
            return _Scope(vid, data, z, lo, hi, run_id, pids, include_position,
                          include_markers, _cut(conn, z))

    def _all_scope(request, vid, data, include_position, include_markers, tz) -> _Scope:
        checker.require()
        z = tz_of(tz)
        with database.read() as conn:
            _allowed(conn, vid, include_position, request)
            cut = _cut(conn, z)
        return _Scope(vid, data, z, datetime(1970, 1, 1, tzinfo=timezone.utc),
                      datetime(2200, 1, 1, tzinfo=timezone.utc), None, [], include_position,
                      include_markers, cut)

    def _estimate_rows(scope: _Scope) -> int | None:
        est = _estimate(scope)
        return est and est[0]

    def _estimate(scope: _Scope, wide: bool = False) -> tuple[int, int] | None:
        """Upper estimate of (rows, bytes): values missing from a record are not known here.
        None when it takes too long."""
        try:
            with database.read() as conn:
                profs = q.profiles(conn, scope.vid)
                counts = conn.execute(qx.estimate_query(scope.data), scope.params()).fetchall()
        except DataError as e:
            if e.code != "db_timeout":
                raise
            return None
        if wide:
            ecu = [(r["n"], len(profs[r["profile_revision_id"]]["params"])) for r in counts
                   if (profs.get(r["profile_revision_id"]) or {}).get("sensor_kind") == "ecu"]
            return sum(n for n, _ in ecu), sum(n * (EST_WIDE_ROW + EST_WIDE_VALUE * k) for n, k in ecu)
        rows = 0
        for r in counts:
            if r["profile_revision_id"] is None:      # gap/event: one line each
                rows += r["n"]
                continue
            defined = (profs.get(r["profile_revision_id"]) or {}).get("params", {})
            rows += r["n"] * sum(1 for p in defined if (not scope.pids or p in scope.pids)
                                 and (scope.pos or p not in q.POSITION_IDS))
        return rows, rows * EST_BYTES_PER_ROW

    @app.get("/api/vehicles/{vid}/export/estimate")
    def export_estimate(request: Request, vid: UUID, data: DataQ = "real", run_id: UUID | None = None,
                        from_date: str | None = None, to_date: str | None = None,
                        parameter_ids: str | None = None, include_position: bool = False,
                        include_markers: bool = True, tz: str | None = None,
                        all_runs: bool = False, format: FormatQ = "long"):
        """Upper estimate of rows and size, shown before the download."""
        if all_runs:
            scope, limit = _all_scope(request, vid, data, include_position, include_markers, tz), None
        else:
            scope, limit = _scope(request, vid, data, run_id, from_date, to_date, parameter_ids,
                                  include_position, include_markers, tz), s.export_max_rows
        wide = format == "romraider"
        if wide:                    # always a ZIP: no row limit
            limit = None
        n, size = _estimate(scope, wide) or (None, None)
        ratio = EST_WIDE_RATIO if wide else EST_GZIP_RATIO
        return {"rows": n, "max_rows": limit,
                "over_limit": n is not None and limit is not None and n > limit,
                "estimated_bytes": size,
                "estimated_gzip_bytes": None if size is None else int(size * ratio),
                "estimate_basis": "ECU observations x typical number length; actual size varies" if wide else
                                  "observations x defined items (upper estimate); average line "
                                  "length of the synthetic 1 h run; actual size varies"}

    @app.get("/api/vehicles/{vid}/export.csv")
    def export_csv(request: Request, vid: UUID, data: DataQ = "real", run_id: UUID | None = None,
                   from_date: str | None = None, to_date: str | None = None,
                   parameter_ids: str | None = None, include_position: bool = False,
                   include_markers: bool = True, tz: str | None = None):
        scope = _scope(request, vid, data, run_id, from_date, to_date, parameter_ids, include_position,
                       include_markers, tz)
        n = _estimate_rows(scope)
        if n is not None and n > s.export_max_rows:
            raise DataError(413, "export_too_large", f"出力行数（最大 {n}）が上限 {s.export_max_rows} を"
                            "超えます。期間や項目を絞るか、すべての記録を ZIP で出力してください")
        reader = _Reader(database, vid)
        gz = _accepts_gzip(request)

        def text_chunks():
            yield _header_line(scope.tz)
            written = 0
            try:
                for lines in reader.steps(scope):
                    room = s.export_max_rows - written
                    yield "".join(lines[:room])
                    if len(lines) > room:
                        yield INCOMPLETE_LIMIT
                        return
                    written += len(lines)
            except Exception as e:  # noqa: BLE001 - headers are already sent; mark the file
                log.warning("export aborted after %d rows: %s", written,
                            getattr(e, "code", type(e).__name__))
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

        fname = f"romlogger_{data}_{(str(run_id)[:8] if run_id else f'{from_date}_{to_date}')}.csv"
        headers = {"Content-Disposition": f'attachment; filename="{fname}"',
                   "Vary": "Accept-Encoding", "Cache-Control": "no-store"}
        if gz:
            headers["Content-Encoding"] = "gzip"
        return StreamingResponse(body(), media_type="text/csv; charset=utf-8", headers=headers)

    @app.get("/api/vehicles/{vid}/export.zip")
    def export_zip(request: Request, vid: UUID, data: DataQ = "real", include_position: bool = False,
                   include_markers: bool = True, tz: str | None = None, format: FormatQ = "long",
                   run_id: UUID | None = None, from_date: str | None = None, to_date: str | None = None,
                   parameter_ids: str | None = None):
        """Every run that has observations of the data class (or one run, or the runs in a
        range of days): one CSV per run, or RomRaider format files."""
        if parameter_ids and (format == "romraider" or not (run_id or from_date or to_date)):
            raise bad("項目は、標準の形式で記録または期間を指定したときだけ選べます")
        if run_id or from_date or to_date:
            base = _scope(request, vid, data, run_id, from_date, to_date, parameter_ids, include_position,
                          include_markers, tz)
        else:
            base = _all_scope(request, vid, data, include_position, include_markers, tz)
        with database.read() as conn:
            ids = [run_id] if run_id else [r["run_id"] for r in conn.execute(
                "SELECT run_id FROM v1_runs WHERE vehicle_id=%s", (vid,))]
            aggs = q.run_aggregates(conn, vid, ids) if ids else []
        obs = "real_obs" if data == q.REAL else "synth_obs"
        aggs = sorted((a for a in aggs if a[obs] and a["last"] >= base.lo and a["first"] < base.hi), key=lambda a: (a["first"], a["run_id"]))
        if not aggs:
            raise DataError(404, "no_data", "出力できる記録がありません")
        zone = ZoneInfo(base.tz)
        runs = [(f"romlogger_{data}_{a['first'].astimezone(zone):%Y-%m-%d_%H%M%S}_{str(a['run_id'])[:8]}",
                 replace(base, run=a["run_id"], lo=max(base.lo, a["first"]),
                         hi=min(base.hi, a["last"] + timedelta(microseconds=1))))
                for a in aggs]
        wide = format == "romraider"
        what = (str(run_id)[:8] if run_id else f"{from_date}_{to_date}" if from_date else
                f"all_{base.cut.astimezone(zone):%Y-%m-%d}")
        fname = f"romlogger_{data}_{'romraider_' if wide else ''}{what}.zip"
        body = (_zip_body(_romraider_files, _WideReader(database, vid), runs) if wide else
                _zip_body(_long_files, _Reader(database, vid), runs))
        return StreamingResponse(body, media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="{fname}"',
                                          "Cache-Control": "no-store"})
