"""MockReadModel: in-memory, synthetic-only stand-in for the S2 read model.

For S3-B (product MCP) and S4 to develop against before/without PostgreSQL.
It implements the same functions, argument validation, scope checks,
error codes, result keys and signed cursors as ``product_v1.read_model``
(contract §3/§5). It is NOT a performance or SQL reference.

Every value here is fabricated. Vehicles are "Synthetic vehicle N", UUIDs are
fixed placeholders, and coordinates are open-ocean points near 0°N 0°E. Rows
labelled ``source_kind="ecu"``/``"device_sensor"`` only demonstrate how
non-synthetic provenance is presented; they are not measurements.
"""
from datetime import datetime, timedelta, timezone
from uuid import UUID

from . import _common as c
from . import analysis as a
from . import drive_checks

T0 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
MOCK_NOW = T0 + timedelta(seconds=125)
MOCK_CURSOR_SECRET = b"mock-read-model-cursor-secret-not-for-production"

VEHICLE_1 = UUID("00000000-0000-4000-8000-0000000000a1")
VEHICLE_2 = UUID("00000000-0000-4000-8000-0000000000a2")
DEVICE_1 = UUID("00000000-0000-4000-8000-0000000000d1")
DEVICE_2 = UUID("00000000-0000-4000-8000-0000000000d2")
RUN_1 = UUID("00000000-0000-4000-8000-0000000000e1")      # vehicle 1, ECU + GNSS
RUN_2 = UUID("00000000-0000-4000-8000-0000000000e2")      # vehicle 1, synthetic only
RUN_3 = UUID("00000000-0000-4000-8000-0000000000e3")      # vehicle 2
SEG_ECU = UUID("00000000-0000-4000-8000-0000000000f1")
SEG_ECU_ALT_UNIT = UUID("00000000-0000-4000-8000-0000000000f2")
SEG_GNSS = UUID("00000000-0000-4000-8000-0000000000f3")
SEG_SYNTH = UUID("00000000-0000-4000-8000-0000000000f4")
SEG_V2 = UUID("00000000-0000-4000-8000-0000000000f5")
PROFILE_ECU = UUID("00000000-0000-4000-8000-0000000000b1")
PROFILE_ECU_ALT_UNIT = UUID("00000000-0000-4000-8000-0000000000b2")
PROFILE_GNSS = UUID("00000000-0000-4000-8000-0000000000b3")
PROFILE_V2 = UUID("00000000-0000-4000-8000-0000000000b4")


def _rid(n: int) -> UUID:
    return UUID(int=(0x00000000_0000_4000_8000_100000000000 + n))


def build_dataset() -> dict:
    """Deterministic synthetic dataset covering the contract's edge cases.

    - PROFILE_ECU (P8 rpm, P2 C, P13 %) 1 Hz for 60 s, P13 missing on every 10th row.
    - PROFILE_ECU_ALT_UNIT declares P8 in "rev/s" (unit conflict for stats).
    - GNSS segment (device_sensor) at 0.5 Hz with fake open-ocean coordinates.
    - A late-arriving old ECU row (received last, captured early): must not win "latest".
    - Synthetic-only run (excluded unless include_synthetic=true).
    """
    profiles = {
        PROFILE_ECU: {"vehicle_id": VEHICLE_1, "sensor_kind": "ecu", "created_at": T0,
                      "params": {"P8": ("Engine Speed", "rpm"), "P2": ("Coolant Temp", "C"),
                                 "P13": ("Throttle Opening", "%")}},
        PROFILE_ECU_ALT_UNIT: {"vehicle_id": VEHICLE_1, "sensor_kind": "ecu",
                               "created_at": T0 + timedelta(seconds=70),
                               "params": {"P8": ("Engine Speed", "rev/s")}},
        PROFILE_GNSS: {"vehicle_id": VEHICLE_1, "sensor_kind": "gnss", "created_at": T0,
                       "params": {"gnss.latitude": ("Latitude", "deg"),
                                  "gnss.longitude": ("Longitude", "deg"),
                                  "gnss.speed": ("Ground speed", "m/s")}},
        PROFILE_V2: {"vehicle_id": VEHICLE_2, "sensor_kind": "ecu", "created_at": T0,
                     "params": {"P8": ("Engine Speed", "rpm")}},
    }
    runs = {RUN_1: (VEHICLE_1, DEVICE_1), RUN_2: (VEHICLE_1, DEVICE_1), RUN_3: (VEHICLE_2, DEVICE_2)}
    segments = {SEG_ECU: (RUN_1, PROFILE_ECU), SEG_ECU_ALT_UNIT: (RUN_1, PROFILE_ECU_ALT_UNIT),
                SEG_GNSS: (RUN_1, PROFILE_GNSS), SEG_SYNTH: (RUN_2, PROFILE_ECU),
                SEG_V2: (RUN_3, PROFILE_V2)}
    records, n, seq = [], 0, {RUN_1: 0, RUN_2: 0, RUN_3: 0}

    def add(vehicle, run, seg, at, source, sensor, values, received=None):
        nonlocal n
        n += 1
        records.append({"record_id": _rid(n), "vehicle_id": vehicle, "device_id": runs[run][1],
                        "run_id": run, "segment_id": seg, "profile_revision_id": segments[seg][1],
                        "sequence": seq[run], "captured_at": at,
                        "received_at": received or at + timedelta(milliseconds=300),
                        "ingest_seq": n, "source_kind": source, "sensor_kind": sensor,
                        "values": values})
        seq[run] += 1

    for i in range(1, 60):  # i=0 is delivered late, below
        vals = {"P8": 800.0 + 40 * i, "P2": 80.0 + i / 10}
        if i % 10:
            vals["P13"] = float(i % 50)
        add(VEHICLE_1, RUN_1, SEG_ECU, T0 + timedelta(seconds=i), "ecu", "ecu", vals)
        if i % 2 == 0:
            add(VEHICLE_1, RUN_1, SEG_GNSS, T0 + timedelta(seconds=i, milliseconds=500),
                "device_sensor", "gnss",
                {"gnss.latitude": 0.001 * i, "gnss.longitude": -0.001 * i, "gnss.speed": 10.0})
    for i in range(70, 120):
        add(VEHICLE_1, RUN_1, SEG_ECU_ALT_UNIT, T0 + timedelta(seconds=i), "ecu", "ecu",
            {"P8": 50.0 + i / 10})
    for i in range(0, 30):
        add(VEHICLE_1, RUN_2, SEG_SYNTH, T0 + timedelta(seconds=90 + i), "synthetic", "ecu",
            {"P8": 9000.0, "P2": 99.0, "P13": 99.0})
    for i in range(0, 20):
        add(VEHICLE_2, RUN_3, SEG_V2, T0 + timedelta(seconds=100 + i), "ecu", "ecu",
            {"P8": 700.0})
    # Late arrival: captured first, received last (higher ingest_seq).
    add(VEHICLE_1, RUN_1, SEG_ECU, T0, "ecu", "ecu", {"P8": 1.0, "P2": 1.0, "P13": 1.0},
        received=MOCK_NOW - timedelta(seconds=1))
    status = {DEVICE_1: {"vehicle_id": VEHICLE_1, "reported_at": MOCK_NOW - timedelta(seconds=4),
                         "received_at": MOCK_NOW - timedelta(seconds=4),
                         "state": {"logger_state": "logging", "agent_version": "mock-1",
                                   "acquisition": {"last_observed_at": None, "recent_hz": 1.0,
                                                   "drop_count": 0},
                                   "spool": {"unacked_records": 0, "pending_bytes": 0},
                                   "run_id": str(RUN_1)}}}
    vehicles = {VEHICLE_1: "Synthetic vehicle 1", VEHICLE_2: "Synthetic vehicle 2"}
    capabilities = {VEHICLE_1: {"P8": "verified_readable", "P2": "verified_readable",
                                "P13": "possibly_supported"}}
    return {"vehicles": vehicles, "profiles": profiles, "runs": runs, "segments": segments,
            "records": records, "status": status, "capabilities": capabilities}


class MockReadModel:
    """Same public functions as ``product_v1.read_model`` (methods here)."""

    def __init__(self, dataset: dict | None = None, now: datetime = MOCK_NOW,
                 cursor_secret: bytes = MOCK_CURSOR_SECRET):
        self.data = dataset or build_dataset()
        self.now = now
        self.secret = cursor_secret

    # -- helpers --
    def _snapshot(self, vid) -> int:
        return max((r["ingest_seq"] for r in self.data["records"] if r["vehicle_id"] == vid),
                   default=0)

    def _unit(self, prid, pid):
        p = self.data["profiles"][prid]["params"].get(pid)
        return p[1] if p else None

    def _obs(self, vid, include_synthetic, snapshot=None):
        for r in self.data["records"]:
            if r["vehicle_id"] != vid:
                continue
            if not include_synthetic and r["source_kind"] == "synthetic":
                continue
            if snapshot is not None and r["ingest_seq"] > snapshot:
                continue
            yield r

    # -- contract §3 --
    def list_vehicles(self, principal, **args):
        c.require_reader(principal)
        c.check_keys(args, set())
        out = []
        for vid in sorted(principal.vehicle_ids, key=str):
            if vid not in self.data["vehicles"]:
                continue
            last = max((r["received_at"] for r in self.data["records"]
                        if r["vehicle_id"] == vid and r["source_kind"] != "synthetic"),
                       default=None)
            out.append({"vehicle_id": str(vid), "display_name": self.data["vehicles"][vid],
                        "last_received_at": c.iso(last)})
        return {"vehicles": out}

    def get_vehicle_status(self, principal, **args):
        vid = self._vehicle(principal, args.get("vehicle_id"))
        c.check_keys(args, {"vehicle_id", "parameter_ids", "window_seconds", "include_synthetic",
                            "stale_after_seconds"})
        pids = c.parse_parameter_ids(args.get("parameter_ids"), "parameter_ids", 0)
        c.check_position(principal, vid, pids)
        window = c.parse_int(args.get("window_seconds"), "window_seconds", 60, 1,
                             c.STATUS_WINDOW_MAX)
        synth = c.parse_bool(args.get("include_synthetic"), "include_synthetic")
        stale_after = c.parse_float(args.get("stale_after_seconds"), "stale_after_seconds",
                                    c.STALE_AFTER_DEFAULT, 0, c.STALE_AFTER_MAX)
        rows = sorted(self._obs(vid, synth), key=lambda r: (r["captured_at"], r["ingest_seq"]),
                      reverse=True)
        notes = [c.NOTE_SEPARATE_OBSERVATIONS]
        if not synth:
            notes.append(c.NOTE_SYNTHETIC_EXCLUDED)
        if not pids:
            seen = c.shown(principal, vid, sorted({p for r in rows[:c.STATUS_AUTO_SCAN_ROWS] for p in r["values"]}))
            if len(seen) > c.MAX_PARAMETER_IDS:
                notes.append(c.NOTE_PARAMETERS_TRUNCATED)
            pids = seen[:c.MAX_PARAMETER_IDS]
        latest, stats = {}, {}
        start = self.now - timedelta(seconds=window)
        for pid in pids:
            hit = next((r for r in rows if pid in r["values"]), None)
            latest[pid] = c.latest_cell(
                None if hit is None else {**hit, "value": hit["values"][pid],
                                          "unit": self._unit(hit["profile_revision_id"], pid)},
                self.now, stale_after)
            groups = {}
            for r in rows:
                if pid in r["values"] and r["captured_at"] >= start:
                    g = groups.setdefault(r["profile_revision_id"], {
                        "unit": self._unit(r["profile_revision_id"], pid),
                        "profile_revision_id": r["profile_revision_id"], "count": 0,
                        "min": None, "max": None, "sum": 0.0, "first": None, "last": None})
                    x = r["values"][pid]
                    g["count"] += 1
                    g["sum"] += x
                    g["min"] = x if g["min"] is None else min(g["min"], x)
                    g["max"] = x if g["max"] is None else max(g["max"], x)
                    g["first"] = r["captured_at"] if g["first"] is None else min(g["first"], r["captured_at"])
                    g["last"] = r["captured_at"] if g["last"] is None else max(g["last"], r["captured_at"])
            stats[pid] = c.window_stat(pid, list(groups.values()), notes)
        device = None
        for did, st in self.data["status"].items():
            if st["vehicle_id"] == vid:
                device = {"device_id": str(did), "reported_at": c.iso(st["reported_at"]),
                          "received_at": c.iso(st["received_at"]),
                          "state": c.safe_status(st["state"])}
        return {"vehicle_id": str(vid), "server_time": c.iso(self.now), "device": device,
                "latest": latest, "window_stats": stats, "notes": notes}

    def list_parameters(self, principal, **args):
        vid = self._vehicle(principal, args.get("vehicle_id"))
        c.check_keys(args, {"vehicle_id", "sensor_kind", "include_synthetic"})
        kind = c.parse_sensor_kind(args.get("sensor_kind"))
        synth = c.parse_bool(args.get("include_synthetic"), "include_synthetic")
        profiles = [(prid, p) for prid, p in self.data["profiles"].items()
                    if p["vehicle_id"] == vid and (kind is None or p["sensor_kind"] == kind)]
        last = {}
        for r in self._obs(vid, synth):
            for pid in r["values"]:
                last[pid] = max(last.get(pid, r["captured_at"]), r["captured_at"])
        caps = self.data["capabilities"].get(vid, {})
        return c.parameter_list(
            [(prid, p["created_at"], p["sensor_kind"],
              [(pid, *p["params"][pid]) for pid in c.shown(principal, vid, p["params"])]) for prid, p in profiles],
            last, caps)

    def list_measurement_runs(self, principal, **args):
        q = c.parse_runs_args(principal, args, self._vehicle)
        snapshot, after = self._page_start(principal, q, "runs")
        agg, visible_segs = {}, set()
        for r in self._obs(q["vehicle_id"], q["include_synthetic"], snapshot):
            visible_segs.add(r["segment_id"])
            a = agg.setdefault(r["run_id"], {"first": r["captured_at"], "last": r["captured_at"],
                                             "count": 0})
            a["first"] = min(a["first"], r["captured_at"])
            a["last"] = max(a["last"], r["captured_at"])
            a["count"] += 1
        items = []
        for run_id, a in agg.items():
            if q["from"] is not None and a["last"] < q["from"]:
                continue
            if q["to"] is not None and a["first"] > q["to"]:
                continue
            key = [c.iso(a["last"]), str(run_id)]
            if after is not None and not (key[0], key[1]) < (after[0], after[1]):
                continue
            items.append((key, run_id, a))
        items.sort(key=lambda t: (t[0][0], t[0][1]), reverse=True)
        page, more = items[:q["limit"]], len(items) > q["limit"]
        runs = []
        for key, run_id, a in page:
            segs = [{"segment_id": str(sid), "profile_revision_id": str(prid),
                     "sensor_kind": self.data["profiles"][prid]["sensor_kind"]}
                    for sid, (rid, prid) in sorted(self.data["segments"].items(), key=lambda t: str(t[0]))
                    if rid == run_id and sid in visible_segs]
            runs.append({"run_id": str(run_id), "device_id": str(self.data["runs"][run_id][1]),
                         "first_captured_at": c.iso(a["first"]), "last_captured_at": c.iso(a["last"]),
                         "observation_count": a["count"], "segments": segs})
        nxt = (c.sign_cursor(principal, c.query_fingerprint("runs", q), snapshot, page[-1][0],
                             self.secret, self.now.timestamp()) if more else None)
        return {"runs": runs, "next_cursor": nxt}

    def query_telemetry(self, principal, **args):
        q = c.parse_query_args(principal, args, for_stats=False, now=self.now)
        snapshot, after = self._page_start(principal, q, "query")
        rows = [r for r in self._scoped(q, snapshot)]
        desc = q["direction"] == "desc"
        rows.sort(key=lambda r: (r["captured_at"], str(r["record_id"])), reverse=desc)
        if after is not None:
            k = (c.parse_time(after[0], "cursor"), after[1])
            rows = [r for r in rows if ((r["captured_at"], str(r["record_id"])) < k if desc
                                        else (r["captured_at"], str(r["record_id"])) > k)]
        builder = c.QueryPageBuilder(q)
        for r in rows[:q["limit"] + 1]:
            units = {pid: self._unit(r["profile_revision_id"], pid) for pid in q["parameter_ids"]}
            declared = {pid for pid in q["parameter_ids"] if units[pid] is not None}
            if not builder.add({**r, "declared": declared, "units": units}):
                break
        return builder.finish(principal, snapshot,
                              lambda last: c.sign_cursor(principal, c.query_fingerprint("query", q),
                                                         snapshot, last, self.secret,
                                                         self.now.timestamp(),
                                                         bounds=c.cursor_bounds(q)))

    def get_telemetry_stats(self, principal, **args):
        q = c.parse_query_args(principal, args, for_stats=True, now=self.now)
        groups = {}
        synthetic = False
        for r in self._scoped(q, None):
            for pid in q["parameter_ids"]:
                if pid not in r["values"]:
                    continue
                synthetic = synthetic or r["source_kind"] == "synthetic"
                g = groups.setdefault((pid, r["profile_revision_id"]), {
                    "unit": self._unit(r["profile_revision_id"], pid),
                    "profile_revision_id": r["profile_revision_id"], "count": 0, "min": None,
                    "max": None, "sum": 0.0, "first": None, "last": None})
                x, at = r["values"][pid], r["captured_at"]
                g["count"] += 1
                g["sum"] += x
                g["min"] = x if g["min"] is None else min(g["min"], x)
                g["max"] = x if g["max"] is None else max(g["max"], x)
                g["first"] = at if g["first"] is None else min(g["first"], at)
                g["last"] = at if g["last"] is None else max(g["last"], at)
        return c.stats_result(q["parameter_ids"], groups, synthetic)

    # -- whole-drive analysis (analysis.py) --
    def _analysis_rows(self, principal, q, args):
        self._vehicle(principal, args.get("vehicle_id"))
        rows = sorted(self._obs(q["vehicle_id"], q["include_synthetic"]),
                      key=lambda r: (r["captured_at"], str(r["record_id"])))
        runs = q["run_ids"]
        if q["newest"] and rows:
            runs = [max(rows, key=lambda r: (r["captured_at"], str(r["run_id"])))["run_id"]]
        lo = None if q["from"] is None else a.floor_bucket(q["from"])
        return [r for r in rows if (not runs or r["run_id"] in runs)
                and (lo is None or r["captured_at"] >= lo)
                and (q["to"] is None or a.floor_bucket(r["captured_at"]) < q["to"])]

    def check_drive(self, principal, **args):
        q = a.parse_check(principal, args)
        self._vehicle(principal, args.get("vehicle_id"))
        rows = sorted(self._obs(q["vehicle_id"], q["include_synthetic"]),
                      key=lambda r: (r["captured_at"], str(r["record_id"])))
        rows = [r for r in rows if r["run_id"] == (q["run_id"] or rows[-1]["run_id"])]
        synthetic = all(r["source_kind"] == "synthetic" for r in rows)
        rows = [r for r in rows if (r["source_kind"] == "synthetic") == synthetic]
        if not rows:
            return a.build_check(None, None)
        profiles, cells = self.data["profiles"], {}
        for r in rows:
            for pid, x in r["values"].items():
                k = cells.setdefault((a.floor_bucket(r["captured_at"]), r["segment_id"], pid), {
                    "segment_id": r["segment_id"], "profile_revision_id": r["profile_revision_id"],
                    "parameter_id": pid, "bucket_start": a.floor_bucket(r["captured_at"]), "n": 0,
                    "lo": x, "hi": x, "first_at": r["captured_at"]})
                k.update(n=k["n"] + 1, lo=min(k["lo"], x), hi=max(k["hi"], x), last_at=r["captured_at"])
        known = drive_checks.resolve(profiles)

        def read(steps):
            return [{**r, "parameter_id": pid, "value": x} for r in rows
                    if (r["segment_id"], a.floor_bucket(r["captured_at"])) in set(steps)
                    for pid, x in r["values"].items() if pid in known]
        result = drive_checks.evaluate(profiles, [x for _, x in sorted(cells.items(), key=lambda kv: (
            kv[0][0], str(kv[0][1]), kv[0][2])) if x["parameter_id"] in known], read)
        return a.build_check({"run_id": rows[0]["run_id"], "first": rows[0]["captured_at"],
                              "last": rows[-1]["captured_at"], "synthetic": synthetic}, result)

    def get_drive_report(self, principal, **args):
        q = a.parse_report(principal, args, self.now)
        rows = self._analysis_rows(principal, q, args)
        spans: dict = {}
        for r in rows:
            s = spans.setdefault(r["segment_id"], {"run_id": r["run_id"], "segment_id": r["segment_id"],
                                                   "profile_revision_id": r["profile_revision_id"],
                                                   "first": r["captured_at"]})
            s["last"] = r["captured_at"]
        plan = a.plan_report(q, list(spans.values()), self.data["profiles"])
        grouped: dict = {}
        for r in rows:
            start = a.floor_bucket(r["captured_at"])
            i = int((start - plan["bounds"][r["run_id"]][0]).total_seconds() // plan["width"])
            for pid, x in r["values"].items():
                if pid in plan["parameter_ids"]:
                    synthetic = r["source_kind"] == "synthetic"
                    g = grouped.setdefault((r["run_id"], r["profile_revision_id"], pid, i, synthetic), ([], set()))
                    g[0].append(x)
                    g[1].add(start)
        return a.build_report(q, plan, [
            {"run_id": run, "profile_revision_id": prid, "parameter_id": pid, "slice": i,
             "synthetic": synthetic, "n": len(xs), "buckets": len(starts), "total": sum(xs),
             "lo": min(xs), "hi": max(xs)}
            for (run, prid, pid, i, synthetic), (xs, starts) in grouped.items()], self.data["profiles"])

    def find_moments(self, principal, **args):
        q = a.parse_moments(principal, args, self.now)
        rows = self._analysis_rows(principal, q, args)
        test = {"<": lambda x, y: x < y, "<=": lambda x, y: x <= y,
                ">": lambda x, y: x > y, ">=": lambda x, y: x >= y}
        moments = a.group_moments(q, [r for r in rows if (q["from"] is None or r["captured_at"] >= q["from"])
                                      and (q["to"] is None or r["captured_at"] < q["to"])
                                      and all(p in r["values"] and test[op](r["values"][p], x)
                                              for p, op, x in q["conditions"])])
        context = [{"i": i, "parameter_id": pid, "profile_revision_id": r["profile_revision_id"],
                    "n": 1, "total": x, "lo": x, "hi": x}
                   for i, m in enumerate(moments)
                   for r in self._obs(q["vehicle_id"], q["include_synthetic"])
                   if r["run_id"] == m["run_id"] and m["lo"] <= r["captured_at"] <= m["hi"]
                   for pid, x in r["values"].items() if pid in q["parameter_ids"]]
        return a.build_moments(q, moments, None, context, self.data["profiles"])

    # -- internals --
    def _vehicle(self, principal, raw):
        vid = c.authorize_vehicle(principal, raw)
        if vid not in self.data["vehicles"]:
            raise c.ReadError("not_found", "vehicle not found")
        return vid

    def _page_start(self, principal, q, kind):
        if q.get("cursor") is None:
            return self._snapshot(q["vehicle_id"]), None
        snapshot, last, bounds = c.open_cursor(principal, q["cursor"],
                                               c.query_fingerprint(kind, q), self.secret,
                                               self.now.timestamp())
        c.apply_cursor_bounds(q, bounds)
        return snapshot, last

    def _scoped(self, q, snapshot):
        for r in self._obs(q["vehicle_id"], q["include_synthetic"], snapshot):
            if q["run_ids"] and r["run_id"] not in q["run_ids"]:
                continue
            if q["segment_ids"] and r["segment_id"] not in q["segment_ids"]:
                continue
            if q["from"] is not None and r["captured_at"] < q["from"]:
                continue
            if q["to"] is not None and r["captured_at"] > q["to"]:
                continue
            if q["source_kinds"] and r["source_kind"] not in q["source_kinds"]:
                continue
            if q["sensor_kinds"] and r["sensor_kind"] not in q["sensor_kinds"]:
                continue
            params = self.data["profiles"][r["profile_revision_id"]]["params"]
            if not any(pid in params for pid in q["parameter_ids"]):
                continue
            yield r
