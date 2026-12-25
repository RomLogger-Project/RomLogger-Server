"""Vehicles, profiles and the parameter catalog."""
from __future__ import annotations

import math  # noqa: F401
from datetime import datetime, timedelta, timezone  # noqa: F401
from uuid import UUID  # noqa: F401

from ..config import Settings  # noqa: F401
from .common import (MARKER_CLASS, POSITION_IDS, REAL, SYNTH, UNKNOWN, _cls, _iso, _marker_keep,  # noqa: F401
                     _ms, _run_cls_ctes)


# --------------------------------------------------------------------- catalog

def profiles(conn, vid: UUID) -> dict:
    """profile_revision_id -> {sensor_kind, created_at, params{pid: (name, unit)}}."""
    out = {}
    for row in conn.execute(
            """SELECT profile_revision_id, created_at, payload FROM v1_profile_revisions
               WHERE vehicle_id=%s ORDER BY created_at, profile_revision_id""", (vid,)):
        payload = row["payload"] if isinstance(row["payload"], dict) else {}
        params = {}
        for p in payload.get("parameters") or []:
            if isinstance(p, dict) and isinstance(p.get("parameter_id"), str):
                params[p["parameter_id"]] = (p.get("name"), p.get("unit"))
        out[row["profile_revision_id"]] = {
            "sensor_kind": payload.get("sensor_kind") or "ecu",
            "created_at": row["created_at"], "params": params}
    return out


def vehicle_exists(conn, vid: UUID) -> bool:
    return conn.execute("SELECT 1 FROM v1_vehicles WHERE vehicle_id=%s AND removed_at IS NULL",
                        (vid,)).fetchone() is not None


def run_vehicle(conn, run_id: UUID) -> UUID | None:
    row = conn.execute("SELECT vehicle_id FROM v1_runs WHERE run_id=%s", (run_id,)).fetchone()
    return row["vehicle_id"] if row else None


def list_vehicles(conn, ids: list[UUID] | None = None) -> list[dict]:
    """``ids``: only these vehicles (None = all)."""
    vehicles = conn.execute(
        "SELECT vehicle_id, display_name, created_at FROM v1_vehicles "
        "WHERE removed_at IS NULL AND (%(ids)s::uuid[] IS NULL OR vehicle_id = ANY(%(ids)s::uuid[])) "
        "ORDER BY display_name, vehicle_id",
        {"ids": ids}).fetchall()
    devices = conn.execute(
        """SELECT d.device_id, d.vehicle_id, d.display_name, d.revoked_at, d.created_at,
                  s.reported_at, s.received_at AS status_received_at,
                  s.state->>'logger_state' AS logger_state,
                  s.state->>'agent_version' AS agent_version
           FROM v1_devices d LEFT JOIN v1_device_status s ON s.device_id = d.device_id
           WHERE %(ids)s::uuid[] IS NULL OR d.vehicle_id = ANY(%(ids)s::uuid[])
           ORDER BY d.created_at, d.device_id""", {"ids": ids}).fetchall()
    out = []
    for v in vehicles:
        out.append({
            "vehicle_id": str(v["vehicle_id"]), "display_name": v["display_name"],
            "created_at": _iso(v["created_at"]),
            "devices": [{
                "device_id": str(d["device_id"]), "display_name": d["display_name"],
                "created_at": _iso(d["created_at"]),
                "revoked": d["revoked_at"] is not None, "revoked_at": _iso(d["revoked_at"]),
                "status_reported_at": _iso(d["reported_at"]),
                "status_received_at": _iso(d["status_received_at"]),
                "logger_state": d["logger_state"], "agent_version": d["agent_version"],
            } for d in devices if d["vehicle_id"] == v["vehicle_id"]],
        })
    return out


def parameter_catalog(conn, vid: UUID, run_id: UUID | None = None) -> list[dict]:
    """Parameters declared by the vehicle's profile revisions (optionally: used in a run).

    Name/unit of the latest profile revision win; all units seen are listed so a
    unit change is visible. Capability availability comes from the latest snapshot.
    """
    profs = profiles(conn, vid)
    if run_id is not None:
        used = {r["profile_revision_id"] for r in conn.execute(
            "SELECT DISTINCT profile_revision_id FROM v1_segments WHERE run_id=%s "
            "AND profile_revision_id IS NOT NULL", (run_id,))}
        profs = {k: p for k, p in profs.items() if k in used}
    caps = {}
    snap = conn.execute(
        """SELECT snapshot_id, observed_at FROM v1_capability_snapshots WHERE vehicle_id=%s
           ORDER BY observed_at DESC, snapshot_id DESC LIMIT 1""", (vid,)).fetchone()
    if snap:
        for row in conn.execute(
                "SELECT parameter_id, availability FROM v1_capability_parameters WHERE snapshot_id=%s",
                (snap["snapshot_id"],)):
            caps[row["parameter_id"]] = row["availability"]
    acc: dict[str, dict] = {}
    for prid, p in sorted(profs.items(), key=lambda kv: (kv[1]["created_at"], str(kv[0]))):
        for pid, (name, unit) in p["params"].items():
            a = acc.setdefault(pid, {"parameter_id": pid, "units_seen": [], "profile_revision_ids": []})
            a.update(name=name, unit=unit, sensor_kind=p["sensor_kind"])
            if unit not in a["units_seen"]:
                a["units_seen"].append(unit)
            a["profile_revision_ids"].append(str(prid))
    out = []
    for pid in sorted(acc, key=lambda x: (acc[x]["sensor_kind"], x)):
        a = acc[pid]
        a["unit_conflict"] = len(a["units_seen"]) > 1
        a["capability"] = caps.get(pid)
        a["is_position"] = pid in POSITION_IDS
        out.append(a)
    return out
