"""Long-format CSV export: the row query (count / stream) and the CSV line built in SQL."""
from __future__ import annotations

from .common import MARKER_CLASS, _cls, _marker_keep, _run_cls_ctes


# ---------------------------------------------------------------------- export

# The rows are read in short steps in (captured_at, record_id) order through the
# (vehicle_id, captured_at, record_id) index: at most ``n`` records per step, each step one
# short statement. One statement over the whole export (count, or sort of all rows) grows
# with the data and hit statement_timeout on real drives.
#   1. STEP_SQL: the key of the last record of the step and the runs whose gap/event class
#      must be known. It counts ALL records of the vehicle, so sparse filters still advance.
#   2. step_lines_query: the CSV lines of the records after ``k`` up to that key.
# ``cut`` (received_at upper bound, fixed when the export starts) keeps late uploads out,
# although every step is a transaction of its own.

STEP_SQL = """SELECT count(*) AS n,
    (array_agg(s.captured_at ORDER BY s.captured_at DESC, s.record_id DESC))[1] AS last_t,
    (array_agg(s.record_id ORDER BY s.captured_at DESC, s.record_id DESC))[1] AS last_id,
    array_agg(DISTINCT s.run_id) FILTER (WHERE s.kind IN ('gap','event')
      AND s.source_kind='agent' AND (%(run)s::uuid IS NULL OR s.run_id=%(run)s::uuid)) AS agent_runs
  FROM (SELECT r.captured_at, r.record_id, r.run_id, r.kind, r.source_kind
        FROM v1_records r
        WHERE r.vehicle_id=%(v)s AND r.captured_at < %(hi)s
          AND (r.captured_at, r.record_id) > (%(kt)s::timestamptz, %(kid)s::uuid)
        ORDER BY r.captured_at, r.record_id LIMIT %(n)s) s"""

# Class of the agent gap/event records of a run (see common.MARKER_CLASS).
RUN_CLASS_SQL = f"""WITH {_run_cls_ctes("SELECT unnest(%(ids)s::uuid[]) AS run_id")}
  SELECT run_id, has_s, has_r FROM arun"""

# Upper estimate of the rows without reading v1_values: observations per profile revision
# (the caller multiplies by the items the revision defines) and gap/event records.
def estimate_query(data: str) -> str:
    return f"""SELECT r.profile_revision_id, count(*) AS n
      FROM v1_records r
      WHERE r.vehicle_id=%(v)s AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
        AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
        AND r.received_at <= %(cut)s
        AND ((r.kind='observation' AND {_cls(data)}) OR (%(markers)s AND r.kind IN ('gap','event')))
      GROUP BY r.profile_revision_id"""


DATA_CLASS_OUT = f"""CASE WHEN r.kind = 'observation' THEN
    CASE WHEN r.source_kind='synthetic' THEN 'synthetic' ELSE 'real' END
  ELSE {MARKER_CLASS} END"""

# ------------------------------------------------------------ CSV text in SQL
# The CSV line is assembled by PostgreSQL (C) instead of a Python csv.writer per
# row; this was ~75 % of the export time. Every fragment below reproduces the
# output of the former Python formatter byte for byte (tests/test_export.py
# compares both on the synthetic DB):
#   - UTC times: datetime.isoformat() with "+00:00" -> "Z"; microseconds only when
#     non-zero (".ffffff", 6 digits);
#   - local time: isoformat() with "+HH:MM" (":SS" only when the offset has seconds);
#   - text cells: http.csv_safe() (formula neutralisation), then csv.writer
#     QUOTE_MINIMAL quoting (quote when the cell contains , " CR or LF; "" escapes).
# ``value`` stays a float column: Python repr() keeps the former number format
# ("1.0", "1e-05", 17 significant digits), which PostgreSQL's float8 output differs from.

def _sql_safe(expr: str) -> str:
    """http.csv_safe() in SQL (NULL -> NULL; the caller COALESCEs)."""
    return (f"CASE WHEN left({expr},1) IN ('=','+','-','@',E'\\t',E'\\r',E'\\n','|','%%') "
            f"THEN '''' || {expr} ELSE {expr} END")


def _sql_quote(expr: str) -> str:
    """csv.writer QUOTE_MINIMAL for one cell; NULL -> ''."""
    return (f"COALESCE(CASE WHEN strpos({expr}, ',') > 0 OR strpos({expr}, '\"') > 0 "
            f"OR strpos({expr}, E'\\r') > 0 OR strpos({expr}, E'\\n') > 0 "
            f"THEN '\"' || replace({expr}, '\"', '\"\"') || '\"' ELSE {expr} END, '')")


def _sql_text(expr: str) -> str:
    return _sql_quote(f"({_sql_safe(expr)})")


def _sql_utc(expr: str) -> str:
    return (f"replace(to_char({expr} AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), "
            f"'.000000', '') || 'Z'")


def _sql_local() -> str:
    """Local time from the ``lt`` lateral (EXPORT_LINE_JOIN): one AT TIME ZONE per row."""
    return ("replace(to_char(lt.loc, 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', '') "
            "|| CASE WHEN lt.off < 0 THEN '-' ELSE '+' END "
            "|| lpad((abs(lt.off) / 3600)::text, 2, '0') || ':' "
            "|| lpad((abs(lt.off) %% 3600 / 60)::text, 2, '0') "
            "|| CASE WHEN abs(lt.off) %% 60 <> 0 THEN ':' || lpad((abs(lt.off) %% 60)::text, 2, '0') ELSE '' END")


# Names/units come from the profile definitions read in the same transaction; the
# caller passes them as parallel arrays of pre-formatted "name,unit" CSV fragments.
# source_kind / sensor_kind / data_class are fixed vocabularies (schema CHECKs and
# DATA_CLASS_OUT), so they need neither neutralisation nor quoting.
EXPORT_LINE_COLUMNS = f"""
  r.record_id::text || ',' || r.run_id::text || ',' || COALESCE(r.segment_id::text, '') || ','
  || r.kind || ',' || {_sql_utc('r.captured_at')} || ',' || {_sql_local()} || ','
  || {_sql_utc('r.received_at')} || ',' || ({DATA_CLASS_OUT}) || ','
  || r.source_kind || ',' || CASE WHEN r.kind='observation' THEN COALESCE(r.sensor_kind,'ecu') ELSE '' END || ','
  || {_sql_text('v.parameter_id')} || ',' || COALESCE(nm.frag, ',') || ',' AS pre,
  v.value,
  ',' || {_sql_text('ev.event_type')}
  || ',' || COALESCE(r.profile_revision_id::text, '') || ',' || COALESCE(r.sequence::text, '') AS post"""

# ``OFFSET 0`` keeps the planner from inlining the laterals, so each value is computed
# once per row instead of once per use.
EXPORT_LINE_JOIN = """
      CROSS JOIN LATERAL (SELECT l.loc, extract(epoch FROM l.loc - l.utc)::int AS off
        FROM (SELECT r.captured_at AT TIME ZONE %(tz)s AS loc,
                     r.captured_at AT TIME ZONE 'UTC' AS utc OFFSET 0) l) AS lt
      CROSS JOIN LATERAL (SELECT CASE WHEN r.kind <> 'observation'
        THEN left(r.payload->>'event_type', 120) END AS event_type) AS ev
      LEFT JOIN unnest(%(nm_prid)s::uuid[], %(nm_pid)s::text[], %(nm_frag)s::text[]) AS nm(prid, pid, frag)
        ON nm.prid = r.profile_revision_id AND nm.pid = v.parameter_id"""


def step_lines_query(data: str) -> str:
    """CSV lines (pre, value, post) of one step. ``OFFSET 0`` in the values lateral forces
    an index lookup per record, whatever the planner estimates."""
    return f"""WITH r AS MATERIALIZED (
        SELECT r.record_id, r.run_id, r.segment_id, r.kind, r.captured_at, r.received_at,
          r.source_kind, r.sensor_kind, r.profile_revision_id, r.sequence, r.payload
        FROM v1_records r
        WHERE r.vehicle_id=%(v)s AND r.captured_at < %(hi)s
          AND (r.captured_at, r.record_id) > (%(kt)s::timestamptz, %(kid)s::uuid)
        ORDER BY r.captured_at, r.record_id LIMIT %(n)s)
      SELECT {EXPORT_LINE_COLUMNS}
      FROM r
      LEFT JOIN unnest(%(ar_run)s::uuid[], %(ar_s)s::boolean[], %(ar_r)s::boolean[])
        AS arun(run_id, has_s, has_r) ON arun.run_id = r.run_id
      LEFT JOIN LATERAL (SELECT v.parameter_id, v.value FROM v1_values v
        WHERE r.kind='observation' AND v.record_id = r.record_id
          AND (cardinality(%(pids)s::text[]) = 0 OR v.parameter_id = ANY(%(pids)s::text[]))
          AND (%(pos)s OR v.parameter_id <> ALL(%(posids)s::text[]))
        OFFSET 0) v ON true{EXPORT_LINE_JOIN}
      WHERE (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid) AND r.received_at <= %(cut)s
        AND ((r.kind='observation' AND {_cls(data)} AND v.parameter_id IS NOT NULL)
             OR (%(markers)s AND r.kind IN ('gap','event') AND {_marker_keep(data)}))
      ORDER BY r.captured_at, r.record_id, v.parameter_id"""


def step_wide_query(data: str) -> str:
    """The ECU records of one step with their values as arrays (RomRaider format)."""
    return f"""WITH r AS MATERIALIZED (
        SELECT r.record_id, r.run_id, r.kind, r.captured_at, r.received_at,
          r.source_kind, r.sensor_kind, r.profile_revision_id
        FROM v1_records r
        WHERE r.vehicle_id=%(v)s AND r.captured_at < %(hi)s
          AND (r.captured_at, r.record_id) > (%(kt)s::timestamptz, %(kid)s::uuid)
        ORDER BY r.captured_at, r.record_id LIMIT %(n)s)
      SELECT r.captured_at, r.profile_revision_id, v.pids, v.vals
      FROM r CROSS JOIN LATERAL (
        SELECT array_agg(v.parameter_id) AS pids, array_agg(v.value) AS vals
        FROM v1_values v WHERE v.record_id = r.record_id
          AND v.parameter_id <> ALL(%(posids)s::text[]) OFFSET 0) v
      WHERE (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid) AND r.received_at <= %(cut)s
        AND r.kind='observation' AND COALESCE(r.sensor_kind,'ecu')='ecu' AND {_cls(data)}
        AND v.pids IS NOT NULL
      ORDER BY r.captured_at, r.record_id"""
