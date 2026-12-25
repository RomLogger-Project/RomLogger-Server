"""Shared validation, limits, errors and cursor signing for the S2 read model.

Contract: docs/interfaces/server_s2_s4_shared_contracts.md §3 (v0.1) and the
S2 detail in docs/interfaces/read_model_v1.md. Standard library only: both the
PostgreSQL implementation and ``MockReadModel`` use these helpers so that the
argument rules, scope checks and error codes are identical.

Never put SQL text, location values or tokens into a ReadError message/details.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID

# ---- limits (v0.1; see docs/interfaces/read_model_v1.md §4) -----------------
MAX_RANGE = timedelta(days=7)
MAX_PARAMETER_IDS = 80         # a full measurement plan (79) in one answer
MAX_SCOPE_IDS = 100
STATUS_WINDOW_MAX = 3600
QUERY_LIMIT_DEFAULT, QUERY_LIMIT_MAX = 1000, 5000
RUNS_LIMIT_DEFAULT, RUNS_LIMIT_MAX = 50, 200
MAX_RESPONSE_BYTES = 1024 * 1024
STATEMENT_TIMEOUT_MS = 5000
CURSOR_TTL_SECONDS = 3600
CURSOR_MAX_CHARS = 4096
STALE_AFTER_DEFAULT = 10.0
STALE_AFTER_MAX = 86400.0

SOURCE_KINDS = ("ecu", "device_sensor", "synthetic")
SENSOR_KINDS = ("ecu", "gnss", "imu")
PARAM_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,120}$")

ERROR_CODES = frozenset({"not_found", "forbidden", "invalid_argument", "limit_exceeded",
                         "invalid_cursor", "unsupported", "timeout", "unavailable",
                         "position_not_shared"})


class ReadError(Exception):
    """Safe, transport-independent read error (MCP layer maps it to a tool error)."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        if code not in ERROR_CODES:
            raise ValueError("unknown read error code")
        self.code, self.message, self.details = code, message, details or {}
        super().__init__(f"{code}: {message}")

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "details": self.details}


def invalid(field: str, message: str = "invalid argument") -> ReadError:
    return ReadError("invalid_argument", message, {"field": field})


# ---- authorization ------------------------------------------------------------
def require_reader(principal) -> None:
    # Duck-typed so tests/adapters can pass product_v1.principal.Principal.
    if principal is None or not hasattr(principal, "has_role"):
        raise ReadError("forbidden", "caller identity required")
    if not principal.has_role("reader"):
        raise ReadError("forbidden", "reader role required")


def authorize_vehicle(principal, raw) -> UUID:
    """Return the vehicle UUID only if the principal may see it.

    Unknown, malformed-but-UUID and other-vehicle IDs all give the same
    ``not_found`` so existence is never disclosed.
    """
    require_reader(principal)
    vid = parse_uuid(raw, "vehicle_id")
    if not principal.may_access(vid):
        raise ReadError("not_found", "vehicle not found")
    return vid


POSITION_IDS = frozenset({"gnss.latitude", "gnss.longitude"})


def shown(principal, vid: UUID, parameter_ids) -> list:
    """``parameter_ids`` without those that are not shared with this caller."""
    hidden = POSITION_IDS if principal.hides_position(vid) else ()
    return [pid for pid in parameter_ids if pid not in hidden]


def check_position(principal, vid: UUID, parameter_ids) -> None:
    """Refuse latitude/longitude when they are not shared with this caller."""
    if principal.hides_position(vid) and POSITION_IDS.intersection(parameter_ids):
        raise ReadError("position_not_shared", "the position of this vehicle is not shared with you")


# ---- argument parsing ---------------------------------------------------------
def check_keys(args: dict, allowed: set, unsupported: set = frozenset()) -> None:
    for key in args:
        if key in unsupported:
            raise ReadError("unsupported", f"{key} is not supported in the MVP",
                            {"field": key})
        if key not in allowed:
            raise invalid(key, "unknown argument")


def parse_uuid(raw, field: str) -> UUID:
    if isinstance(raw, UUID):
        return raw
    if not isinstance(raw, str):
        raise invalid(field, "UUID string required")
    try:
        return UUID(raw)
    except ValueError:
        raise invalid(field, "UUID string required") from None


def parse_uuid_list(raw, field: str) -> list[UUID]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise invalid(field, "list required")
    if len(raw) > MAX_SCOPE_IDS:
        raise ReadError("limit_exceeded", "too many IDs", {"field": field, "max": MAX_SCOPE_IDS})
    out = [parse_uuid(x, field) for x in raw]
    return sorted(set(out), key=str)


def parse_time(raw, field: str) -> datetime | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise invalid(field, "ISO 8601 date-time string required")
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        raise invalid(field, "ISO 8601 date-time string required") from None
    if value.tzinfo is None:
        raise invalid(field, "timezone offset required")
    try:
        return value.astimezone(timezone.utc)
    except OverflowError:
        raise invalid(field, "date-time out of range") from None


def parse_bool(raw, field: str, default: bool = False) -> bool:
    if raw is None:
        return default
    if not isinstance(raw, bool):
        raise invalid(field, "boolean required")
    return raw


def parse_int(raw, field: str, default: int, low: int, high: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise invalid(field, "integer required")
    if raw < low:
        raise invalid(field, f"must be >= {low}")
    if raw > high:
        raise ReadError("limit_exceeded", f"must be <= {high}", {"field": field, "max": high})
    return raw


def parse_float(raw, field: str, default: float, low: float, high: float) -> float:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw != raw:
        raise invalid(field, "number required")
    if raw <= low:
        raise invalid(field, f"must be > {low}")
    if raw > high:
        raise ReadError("limit_exceeded", f"must be <= {high}", {"field": field, "max": high})
    return float(raw)


def parse_parameter_ids(raw, field: str, minimum: int) -> list[str]:
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        raise invalid(field, "list required")
    if len(raw) < minimum:
        raise invalid(field, f"at least {minimum} parameter_id required")
    if len(raw) > MAX_PARAMETER_IDS:
        raise ReadError("limit_exceeded", "too many parameter_ids",
                        {"field": field, "max": MAX_PARAMETER_IDS})
    for p in raw:
        if not isinstance(p, str) or not PARAM_RE.match(p):
            raise invalid(field, "invalid parameter_id")
    if len(set(raw)) != len(raw):
        raise invalid(field, "duplicate parameter_id")
    return list(raw)


def parse_kinds(raw, field: str, allowed: tuple) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or any(not isinstance(x, str) for x in raw):
        raise invalid(field, "list of strings required")
    if any(x not in allowed for x in raw):
        raise invalid(field, "unknown kind")
    return sorted(set(raw))


def parse_sensor_kind(raw, field: str = "sensor_kind") -> str | None:
    if raw is None:
        return None
    if raw not in SENSOR_KINDS:
        raise invalid(field, "sensor_kind must be ecu, gnss or imu")
    return raw


def bounded_range(start, end, *, now: datetime, require: bool, field: str = "scope"):
    """Apply the 7-day bound. ``require`` = no run/segment scope narrows the query.

    Missing ``to`` means now; missing ``from`` means ``to - 7 days`` when the
    query is otherwise unbounded. Ranges longer than 7 days are rejected.
    """
    if start is not None and end is not None and start > end:
        raise invalid(f"{field}.from", "from must not be after to")
    if end is None and (start is not None or require):
        end = now
    if start is None and require:
        try:
            start = end - MAX_RANGE
        except OverflowError:
            raise invalid(f"{field}.to", "date-time out of range") from None
    if start is not None and end is not None and end - start > MAX_RANGE:
        raise ReadError("limit_exceeded", "time range exceeds 7 days",
                        {"field": field, "max_seconds": int(MAX_RANGE.total_seconds())})
    return start, end


def parse_query_args(principal, args: dict, *, for_stats: bool, now: datetime) -> dict:
    """Normalize query_telemetry / get_telemetry_stats arguments."""
    # Role and vehicle scope first: an unauthorized caller learns nothing from
    # argument validation (and no database work happens before this).
    vid = authorize_vehicle(principal, args.get("vehicle_id"))
    allowed = {"vehicle_id", "scope", "select", "filters", "include_synthetic"}
    if not for_stats:
        allowed |= {"order", "limit", "cursor"}
    check_keys(args, allowed, unsupported={"where", "anchor"} | (
        {"order", "limit", "cursor"} if for_stats else set()))
    scope = args.get("scope") or {}
    if not isinstance(scope, dict):
        raise invalid("scope", "object required")
    check_keys(scope, {"run_ids", "segment_ids", "from", "to"},
               unsupported={"drive_session_ids", "task_ids"})
    select = args.get("select")
    if not isinstance(select, dict):
        raise invalid("select", "object with parameter_ids required")
    check_keys(select, {"parameter_ids"}, unsupported={"metadata_fields", "profile_revision_ids"})
    filters = args.get("filters") or {}
    if not isinstance(filters, dict):
        raise invalid("filters", "object required")
    check_keys(filters, {"source_kinds", "sensor_kinds"})
    include_synthetic = parse_bool(args.get("include_synthetic"), "include_synthetic")
    source_kinds = parse_kinds(filters.get("source_kinds"), "filters.source_kinds", SOURCE_KINDS)
    if "synthetic" in source_kinds and not include_synthetic:
        raise invalid("filters.source_kinds",
                      "synthetic requires include_synthetic=true")
    run_ids = parse_uuid_list(scope.get("run_ids"), "scope.run_ids")
    segment_ids = parse_uuid_list(scope.get("segment_ids"), "scope.segment_ids")
    raw_from = parse_time(scope.get("from"), "scope.from")
    raw_to = parse_time(scope.get("to"), "scope.to")
    if not for_stats and args.get("cursor") is not None:
        # Continuation page: the window was resolved and range-checked when the
        # cursor was issued and travels signed inside it (apply_cursor_bounds);
        # re-checking against the current clock would reject pages near 7 days.
        if raw_from is not None and raw_to is not None and raw_from > raw_to:
            raise invalid("scope.from", "from must not be after to")
        start, end = raw_from, raw_to
    else:
        start, end = bounded_range(raw_from, raw_to, now=now,
                                   require=not (run_ids or segment_ids))
    q = {
        "vehicle_id": vid,
        "run_ids": run_ids, "segment_ids": segment_ids, "from": start, "to": end,
        # As requested (before defaults); the cursor binds these and carries the
        # resolved bounds so later pages keep the first page's window.
        "requested_from": iso(raw_from), "requested_to": iso(raw_to),
        "parameter_ids": parse_parameter_ids(select.get("parameter_ids"),
                                             "select.parameter_ids", 1),
        "source_kinds": source_kinds,
        "sensor_kinds": parse_kinds(filters.get("sensor_kinds"), "filters.sensor_kinds",
                                    SENSOR_KINDS),
        "include_synthetic": include_synthetic,
    }
    check_position(principal, vid, q["parameter_ids"])
    if not for_stats:
        order = args.get("order") or {"by": "captured_at", "direction": "asc"}
        if not isinstance(order, dict):
            raise invalid("order", "object required")
        check_keys(order, {"by", "direction"})
        if order.get("by", "captured_at") != "captured_at":
            raise ReadError("unsupported", "only captured_at ordering is supported",
                            {"field": "order.by"})
        direction = order.get("direction", "asc")
        if direction not in ("asc", "desc"):
            raise invalid("order.direction", "asc or desc")
        q["direction"] = direction
        q["limit"] = parse_int(args.get("limit"), "limit", QUERY_LIMIT_DEFAULT, 1, QUERY_LIMIT_MAX)
        cursor = args.get("cursor")
        if cursor is not None and (not isinstance(cursor, str) or not cursor
                                   or len(cursor) > CURSOR_MAX_CHARS):
            raise ReadError("invalid_cursor", "cursor is invalid")
        q["cursor"] = cursor
    return q


def query_fingerprint(kind: str, q: dict) -> str:
    """Stable hash of the normalized filter set a cursor is bound to.

    For query/stats the *requested* bounds are bound (defaults depend on the
    clock); the resolved window travels inside the signed cursor instead.
    """
    body = {"kind": kind}
    time_keys = ("requested_from", "requested_to") if "requested_from" in q else ("from", "to")
    for key in ("vehicle_id", "run_ids", "segment_ids") + time_keys + ("parameter_ids",
                "source_kinds", "sensor_kinds", "include_synthetic", "direction", "limit"):
        if key in q:
            body[key] = q[key]
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str,
                                     separators=(",", ":")).encode()).hexdigest()


# ---- signed cursors -----------------------------------------------------------
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def cursor_secret() -> bytes:
    secret = os.environ.get("READ_CURSOR_SECRET", "")
    if len(secret.encode()) < 32:
        # Fail closed: never issue or accept unsigned/weakly signed cursors.
        raise ReadError("unavailable", "result paging is not configured on this server")
    return secret.encode()


def subject_tag(principal) -> str:
    # The cursor body is readable by the caller; bind the subject by hash only.
    return hashlib.sha256(principal.subject.encode()).hexdigest()[:32]


def sign_cursor(principal, fingerprint: str, snapshot: int, last: list, secret: bytes | None = None,
                now: float | None = None, bounds: list | None = None) -> str:
    body = {"v": 1, "s": subject_tag(principal), "f": fingerprint, "n": snapshot, "k": last,
            "b": bounds, "e": int((now or time.time()) + CURSOR_TTL_SECONDS)}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    mac = hmac.new(secret or cursor_secret(), raw, hashlib.sha256).digest()
    return _b64(raw) + "." + _b64(mac)


def open_cursor(principal, token: str, fingerprint: str, secret: bytes | None = None,
                now: float | None = None) -> tuple[int, list, list | None]:
    """Return (snapshot, last_key, bounds) or raise invalid_cursor (no reason disclosed)."""
    key = secret or cursor_secret()
    bad = ReadError("invalid_cursor", "cursor is invalid, expired or for another query")
    try:
        raw_part, mac_part = token.split(".")
        raw, mac = _unb64(raw_part), _unb64(mac_part)
    except (ValueError, TypeError):
        raise bad from None
    if not hmac.compare_digest(hmac.new(key, raw, hashlib.sha256).digest(), mac):
        raise bad
    try:
        body = json.loads(raw)
    except ValueError:
        raise bad from None
    if (not isinstance(body, dict) or body.get("v") != 1
            or body.get("s") != subject_tag(principal) or body.get("f") != fingerprint
            or not isinstance(body.get("n"), int) or not isinstance(body.get("k"), list)
            or not isinstance(body.get("e"), int) or body["e"] < (now or time.time())
            or len(body["k"]) != 2 or not all(isinstance(x, str) for x in body["k"])):
        raise bad
    bounds = body.get("b")
    if bounds is not None and (not isinstance(bounds, list) or len(bounds) != 2):
        raise bad
    return body["n"], body["k"], bounds


def cursor_bounds(q: dict) -> list:
    return [iso(q["from"]), iso(q["to"])]


def apply_cursor_bounds(q: dict, bounds) -> None:
    """Restore the resolved time window the first page used (query cursors only)."""
    if "requested_from" not in q:
        return
    if bounds is None:
        raise ReadError("invalid_cursor", "cursor is invalid, expired or for another query")
    try:
        q["from"] = parse_time(bounds[0], "cursor")
        q["to"] = parse_time(bounds[1], "cursor")
    except ReadError:
        raise ReadError("invalid_cursor", "cursor is invalid, expired or for another query") from None


# ---- result helpers -----------------------------------------------------------
def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    # Fixed microsecond precision: strings sort in time order and are unambiguous.
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def provenance(source_kind: str, sensor_kind: str | None) -> dict:
    return {"source_kind": source_kind, "sensor_kind": sensor_kind or "ecu",
            "synthetic": source_kind == "synthetic"}


def value_cell(value, unit, missing_reason=None) -> dict:
    return {"value": value, "unit": unit, "missing_reason": None if value is not None
            else (missing_reason or "not_measured")}


def json_size(obj) -> int:
    return len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode())


# Device status keys that are safe to show (no location, no token, no free text
# beyond the bounded Agent-supplied ecu_state). Unknown keys are dropped.
SAFE_STATUS_KEYS = ("logger_state", "logger_state_reason", "agent_version", "acquisition", "spool", "run_id",
                    "segment_id", "profile_revision_id", "ecu_state", "link_error_count")


def safe_status(state: dict) -> dict:
    out = {}
    for key in SAFE_STATUS_KEYS:
        if key in state:
            value = state[key]
            if key == "acquisition" and isinstance(value, dict):
                value = {k: value.get(k) for k in ("last_observed_at", "recent_hz", "drop_count")
                         if k in value}
            elif key == "spool" and isinstance(value, dict):
                value = {k: value.get(k) for k in ("unacked_records", "pending_bytes")
                         if k in value}
            out[key] = value
    return out


def merge_unit_groups(groups: list[dict]) -> list[dict]:
    """Merge per-(parameter, profile revision) aggregates into per-unit groups.

    Each input: {unit, profile_revision_id, count, min, max, sum, first, last}.
    Different units are never merged (no implicit conversion).
    """
    by_unit: dict = {}
    for g in groups:
        cur = by_unit.get(g["unit"])
        if cur is None:
            by_unit[g["unit"]] = cur = {"unit": g["unit"], "profile_revision_ids": [],
                                        "count": 0, "min": None, "max": None, "_sum": 0.0,
                                        "first_captured_at": None, "last_captured_at": None}
        cur["profile_revision_ids"].append(str(g["profile_revision_id"]))
        cur["count"] += g["count"]
        cur["_sum"] += g["sum"]
        cur["min"] = g["min"] if cur["min"] is None else min(cur["min"], g["min"])
        cur["max"] = g["max"] if cur["max"] is None else max(cur["max"], g["max"])
        if cur["first_captured_at"] is None or g["first"] < cur["first_captured_at"]:
            cur["first_captured_at"] = g["first"]
        if cur["last_captured_at"] is None or g["last"] > cur["last_captured_at"]:
            cur["last_captured_at"] = g["last"]
    out = []
    for unit in sorted(by_unit, key=lambda u: (u is None, u or "")):
        cur = by_unit[unit]
        cur["mean"] = cur.pop("_sum") / cur["count"] if cur["count"] else None
        cur["profile_revision_ids"] = sorted(set(cur["profile_revision_ids"]))
        cur["first_captured_at"] = iso(cur["first_captured_at"])
        cur["last_captured_at"] = iso(cur["last_captured_at"])
        out.append(cur)
    return out


# ---- shared result builders (used by PostgreSQL implementation and mock) -----
STATUS_AUTO_SCAN_ROWS = 200      # parameter_ids=[]: parameters seen in the latest N observations
NOTE_SEPARATE_OBSERVATIONS = (
    "latest values of different parameters may come from different observations; "
    "compare record_id/captured_at before treating them as simultaneous")
NOTE_SYNTHETIC_EXCLUDED = "synthetic observations are excluded (include_synthetic=false)"
NOTE_PARAMETERS_TRUNCATED = "parameter list truncated to 50 parameters"
NOTE_FUTURE_TIMESTAMP = (
    "some latest values have captured_at in the future relative to the Server clock "
    "(device clock skew suspected); they are marked stale and future_timestamp=true")
# Tolerated device-ahead skew before a captured_at counts as "future" (PR #88 review P2).
FUTURE_SKEW_SECONDS = 2.0
RESPONSE_HEADROOM = 16 * 1024


def latest_cell(hit: dict | None, now: datetime, stale_after: float) -> dict:
    if hit is None:
        return {**value_cell(None, None, "no_data"), "source_kind": None, "sensor_kind": None,
                "synthetic": None, "captured_at": None, "received_at": None, "age_seconds": None,
                "stale": True, "stale_after_seconds": stale_after, "future_timestamp": False,
                "record_id": None, "run_id": None, "segment_id": None, "profile_revision_id": None, "sequence": None}
    age = (now - hit["captured_at"]).total_seconds()
    # A captured_at ahead of the Server clock is never "fresh": the device clock
    # may be wrong. The stored original is not modified or discarded.
    future = age < -FUTURE_SKEW_SECONDS
    return {**value_cell(hit["value"], hit["unit"]),
            **provenance(hit["source_kind"], hit["sensor_kind"]),
            "captured_at": iso(hit["captured_at"]), "received_at": iso(hit["received_at"]),
            "age_seconds": round(age, 3), "stale": future or age > stale_after,
            "stale_after_seconds": stale_after, "future_timestamp": future, "record_id": str(hit["record_id"]),
            "run_id": str(hit["run_id"]), "segment_id": str(hit["segment_id"]),
            "profile_revision_id": str(hit["profile_revision_id"]), "sequence": hit["sequence"]}


def window_stat(pid: str, groups: list[dict], notes: list) -> dict:
    merged = merge_unit_groups(groups)
    keys = ("count", "min", "max", "mean", "unit", "first_captured_at", "last_captured_at")
    if not merged:
        return {"count": 0, "min": None, "max": None, "mean": None, "unit": None,
                "first_captured_at": None, "last_captured_at": None}
    if len(merged) == 1:
        return {k: merged[0][k] for k in keys}
    # Never aggregate across units: report count only and flag the conflict.
    notes.append(f"unit_conflict:{pid} (window_stats min/max/mean withheld; "
                 "use get_telemetry_stats for per-unit groups)")
    return {"count": sum(m["count"] for m in merged), "min": None, "max": None, "mean": None,
            "unit": None,
            "first_captured_at": min(m["first_captured_at"] for m in merged),
            "last_captured_at": max(m["last_captured_at"] for m in merged)}


def parameter_list(profiles: list, last: dict, caps: dict) -> dict:
    """profiles: [(profile_revision_id, created_at, sensor_kind, [(pid, name, unit)])]."""
    agg: dict = {}
    for prid, created, kind, params in sorted(profiles, key=lambda t: (t[1], str(t[0]))):
        for pid, name, unit in params:
            a = agg.setdefault(pid, {"parameter_id": pid, "profile_revision_ids": [],
                                     "units_seen": [], "sensor_kind": kind})
            # Latest profile revision (by creation) wins for name/unit/sensor_kind.
            a["name"], a["unit"], a["sensor_kind"] = name, unit, kind
            a["profile_revision_ids"].append(str(prid))
            if unit not in a["units_seen"]:
                a["units_seen"].append(unit)
    out = []
    for pid in sorted(agg):
        a = agg[pid]
        out.append({"parameter_id": pid, "name": a["name"], "unit": a["unit"],
                    "sensor_kind": a["sensor_kind"],
                    "profile_revision_ids": sorted(set(a["profile_revision_ids"])),
                    "units_seen": sorted(a["units_seen"], key=lambda u: (u is None, u or "")),
                    "last_captured_at": iso(last.get(pid)),
                    "capability_availability": caps.get(pid)})
    return {"parameters": out}


def parse_runs_args(principal, args: dict, resolve_vehicle) -> dict:
    vid = resolve_vehicle(principal, args.get("vehicle_id"))
    check_keys(args, {"vehicle_id", "from", "to", "limit", "cursor", "include_synthetic"})
    start, end = parse_time(args.get("from"), "from"), parse_time(args.get("to"), "to")
    if start is not None and end is not None and start > end:
        raise invalid("from", "from must not be after to")
    cursor = args.get("cursor")
    if cursor is not None and (not isinstance(cursor, str) or not cursor
                               or len(cursor) > CURSOR_MAX_CHARS):
        raise ReadError("invalid_cursor", "cursor is invalid")
    return {"vehicle_id": vid, "from": start, "to": end,
            "limit": parse_int(args.get("limit"), "limit", RUNS_LIMIT_DEFAULT, 1, RUNS_LIMIT_MAX),
            "include_synthetic": parse_bool(args.get("include_synthetic"), "include_synthetic"),
            "cursor": cursor}


class QueryPageBuilder:
    """Builds one query_telemetry page under the row and response-byte limits.

    Feed at most ``limit + 1`` rows in order; ``add`` returns False once the
    page is full (the extra row only proves that more data exists).
    Each row: record fields + ``values`` {pid: float} + ``declared`` (pids the
    row's profile declares) + ``units`` {pid: unit|None}.
    """

    def __init__(self, q: dict):
        self.q, self.rows, self.more = q, [], False
        self.bytes, self.last = 1024, None
        self.units: dict = {}
        self.synthetic = False

    def add(self, r: dict) -> bool:
        if len(self.rows) >= self.q["limit"]:
            self.more = True
            return False
        values = {}
        for pid in self.q["parameter_ids"]:
            if pid not in r["declared"]:
                values[pid] = value_cell(None, None, "not_in_profile")
            else:
                values[pid] = value_cell(r["values"].get(pid), r["units"][pid])
        row = {"record_id": str(r["record_id"]), "captured_at": iso(r["captured_at"]),
               "received_at": iso(r["received_at"]), "run_id": str(r["run_id"]),
               "segment_id": str(r["segment_id"]),
               "profile_revision_id": str(r["profile_revision_id"]), "sequence": r["sequence"],
               **provenance(r["source_kind"], r["sensor_kind"]), "values": values}
        size = json_size(row) + 1
        if self.rows and self.bytes + size > MAX_RESPONSE_BYTES - RESPONSE_HEADROOM:
            self.more = True
            return False
        self.rows.append(row)
        self.bytes += size
        self.last = [row["captured_at"], row["record_id"]]
        self.synthetic = self.synthetic or row["synthetic"]
        for pid in r["declared"]:
            self.units.setdefault(pid, set()).add(r["units"][pid])
        return True

    def finish(self, principal, snapshot: int, sign) -> dict:
        nxt = sign(self.last) if self.more and self.last is not None else None
        return {"columns": ["captured_at", "record_id"] + list(self.q["parameter_ids"]),
                "rows": self.rows, "returned": len(self.rows), "limit": self.q["limit"],
                "next_cursor": nxt, "truncated": nxt is not None,
                "snapshot_reference": f"ingest_seq:{snapshot}",
                "quality": {"contains_synthetic": self.synthetic,
                            "unit_conflicts": sorted(p for p, u in self.units.items() if len(u) > 1),
                            "time_sync": "unknown"}}


def stats_result(pids: list, groups: dict, synthetic: bool) -> dict:
    stats = {pid: merge_unit_groups([g for (p, _), g in groups.items() if p == pid])
             for pid in pids}
    return {"stats": stats,
            "quality": {"contains_synthetic": synthetic,
                        "unit_conflicts": sorted(p for p, s in stats.items() if len(s) > 1),
                        "time_sync": "unknown"}}
