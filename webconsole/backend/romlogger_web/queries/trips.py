"""GNSS tracks: segmentation and distance estimate."""
from __future__ import annotations

import math  # noqa: F401
from datetime import datetime, timedelta, timezone  # noqa: F401
from uuid import UUID  # noqa: F401

from ..config import Settings  # noqa: F401
from .common import (MARKER_CLASS, POSITION_IDS, REAL, RECORD_VALUES, SYNTH, UNKNOWN, _cls, _iso,  # noqa: F401
                     _marker_keep, _ms, _run_cls_ctes, read_scattered)


# ----------------------------------------------------------------------- trips

def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


STATIONARY_MPS = 0.5          # both fixes slower than this: step not counted as distance
STATIONARY_MIN_STEP_M = 3.0   # without speed: steps shorter than this are not counted


def build_track(points: list[dict], s: Settings) -> dict:
    """Split GNSS fixes into continuous segments and estimate distance.

    A new segment starts at a run/segment change, a time gap > gnss_break_seconds,
    a GNSS observation without a latitude/longitude pair (dropped; the track is not
    drawn across it), a fix with accuracy worse than gnss_max_accuracy_m (dropped), or an implied
    jump speed > gnss_max_speed_mps. Distance is summed only inside segments, and
    steps where both fixes report < STATIONARY_MPS (or, without speed, steps shorter
    than STATIONARY_MIN_STEP_M) are not counted, so standing-still jitter adds nothing.
    """
    segs, cur, prev = [], [], None
    dropped = 0
    for p in points:
        if (p["lat"] is None or p["lon"] is None
                or (p["acc"] is not None and p["acc"] > s.gnss_max_accuracy_m)):
            dropped += 1
            if cur:
                segs.append(cur)
            cur, prev = [], None
            continue
        if prev is not None:
            dt = (p["t"] - prev["t"]).total_seconds()
            d = haversine_m(prev["lat"], prev["lon"], p["lat"], p["lon"])
            if (p["run_id"] != prev["run_id"] or p["segment_id"] != prev["segment_id"]
                    or dt > s.gnss_break_seconds or dt <= 0 or d / dt > s.gnss_max_speed_mps):
                segs.append(cur)
                cur = []
                p = {**p, "_d": 0.0}
            elif (p["speed"] is not None and prev["speed"] is not None
                  and p["speed"] < STATIONARY_MPS and prev["speed"] < STATIONARY_MPS):
                p = {**p, "_d": 0.0}      # both fixes report standing still: GNSS jitter
            elif p["speed"] is None and d < STATIONARY_MIN_STEP_M:
                p = {**p, "_d": 0.0}      # no speed reported and below noise floor
            else:
                p = {**p, "_d": d}
        else:
            p = {**p, "_d": 0.0}
        cur.append(p)
        prev = p
    if cur:
        segs.append(cur)
    segs = [g for g in segs if g]
    distance = sum(q["_d"] for g in segs for q in g)
    speeds = [q["speed"] for g in segs for q in g if q["speed"] is not None]
    moving = sum((g[-1]["t"] - g[0]["t"]).total_seconds() for g in segs if len(g) > 1)
    total = sum(len(g) for g in segs)
    budget = max(2, s.trip_track_max_points)
    track = []
    for g in segs:
        share = max(2, int(budget * len(g) / max(1, total)))
        step = max(1, math.ceil(len(g) / share))
        sel = g[::step]
        if sel[-1] is not g[-1]:
            sel.append(g[-1])
        track.append([[round(q["lat"], 6), round(q["lon"], 6), _ms(q["t"]),
                       None if q["speed"] is None else round(q["speed"], 2)] for q in sel])
    return {
        "segments": track, "segment_count": len(segs), "fixes_used": total, "fixes_dropped": dropped,
        "distance_m": round(distance, 1), "covered_s": round(moving, 1),
        "speed_mps": None if not speeds else {
            "max": max(speeds), "mean": sum(speeds) / len(speeds), "count": len(speeds)},
        "start": None if not segs else {"lat": round(segs[0][0]["lat"], 6), "lon": round(segs[0][0]["lon"], 6),
                                        "t": _ms(segs[0][0]["t"])},
        "end": None if not segs else {"lat": round(segs[-1][-1]["lat"], 6),
                                      "lon": round(segs[-1][-1]["lon"], 6), "t": _ms(segs[-1][-1]["t"])},
    }


def gnss_points(conn, vid: UUID, lo: datetime, hi: datetime, data: str, run_id: UUID | None,
                limit: int) -> list[dict]:
    with read_scattered(conn):
        return conn.execute(
            f"""SELECT r.record_id, r.run_id, r.segment_id, r.captured_at AS t,
                  max(v.value) FILTER (WHERE v.parameter_id='gnss.latitude') AS lat,
                  max(v.value) FILTER (WHERE v.parameter_id='gnss.longitude') AS lon,
                  max(v.value) FILTER (WHERE v.parameter_id='gnss.speed') AS speed,
                  max(v.value) FILTER (WHERE v.parameter_id='gnss.horizontal_accuracy') AS acc
                FROM v1_records r LEFT JOIN {RECORD_VALUES}
                  ON v.parameter_id IN ('gnss.latitude','gnss.longitude','gnss.speed','gnss.horizontal_accuracy')
                WHERE r.vehicle_id=%(v)s AND r.kind='observation' AND r.sensor_kind='gnss' AND {_cls(data)}
                  AND r.captured_at >= %(lo)s AND r.captured_at < %(hi)s
                  AND (%(run)s::uuid IS NULL OR r.run_id=%(run)s::uuid)
                GROUP BY r.record_id ORDER BY r.run_id, r.captured_at, r.record_id LIMIT %(lim)s""",
            {"v": vid, "lo": lo, "hi": hi, "run": run_id, "lim": limit + 1}).fetchall()
