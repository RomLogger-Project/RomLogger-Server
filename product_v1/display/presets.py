"""Display presets in the Android app's own JSON format (schemaVersion 1), and their checks.

``builtin_presets.json`` holds the same definitions as the app's BuiltInDisplayPresets.kt.
A custom preset is built here from a short item list, so only known keys can ever be sent.
"""
import json
import re
from math import isfinite
from pathlib import Path

from .. import sensors

SCHEMA_VERSION = 1
CUSTOM_ID = "custom"
STYLES = ("ANALOG", "DIGITAL", "BAR")
LIMITS = {"max_widgets": 12, "max_name": 40, "max_label": 24, "max_decimals": 4,
          "min_stale_ms": 500, "max_stale_ms": 600_000, "max_abs": 1_000_000}
BUILT_IN = {p["presetId"]: p for p in json.loads(
    Path(__file__).with_name("builtin_presets.json").read_text(encoding="utf-8"))}

# The app's fixed ECU vocabulary (StandardParameters.kt): id -> (name, unit).
ECU_VOCABULARY = {
    "ecu.engine_speed": ("Engine Speed", "rpm"),
    "ecu.boost": ("Manifold Relative Pressure", "kPa"),
    "ecu.throttle": ("Throttle Opening Angle", "%"),
    "ecu.coolant_temp": ("Coolant Temperature", "C"),
    "ecu.intake_air_temp": ("Intake Air Temperature", "C"),
    "ecu.vehicle_speed": ("Vehicle Speed", "km/h"),
    "ecu.iam": ("IAM", "multiplier"),
    "ecu.knock_correction": ("Knock Correction", "deg"),
    "ecu.ignition_timing": ("Ignition Timing", "deg"),
    "ecu.afr": ("A/F Sensor #1", "AFR"),
    "ecu.maf": ("Mass Airflow", "g/s"),
    "ecu.battery_voltage": ("Battery Voltage", "V"),
}
# source unit -> {displayed unit: scale}; the first entry is the default. Any other unit
# can only be shown as it is.
CONVERSIONS = {
    "C": {"°C": 1.0, "C": 1.0},
    "m/s^2": {"m/s²": 1.0, "m/s^2": 1.0},
    "multiplier": {"": 1.0, "multiplier": 1.0},
    "m/s": {"m/s": 1.0, "km/h": 3.6},
}
WIDGET_KEYS = ("parameterId", "label", "unit", "style", "min", "max", "warnLow", "warnHigh",
               "decimals", "staleAfterMs")
_DEFAULTS = {}
for _p in BUILT_IN.values():
    for _w in _p["widgets"]:
        _DEFAULTS.setdefault(_w["parameterId"], _w)

_BAD_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069<>]|://|\bwww\.", re.I)
# The phone's mounting direction is unknown: an IMU axis must not be named after the vehicle.
_VEHICLE_AXIS = re.compile(r"横|前後|左右|上下|lateral|longitudinal", re.I)


def items(entries: dict) -> dict:
    """Displayable items: the app's vocabulary plus the vehicle's known parameters.
    ``entries`` is ``measurement.service._catalog``; its units win (they were reported)."""
    out = {pid: {"parameter_id": pid, "name": name, "unit": unit, "sensor_kind": "ecu",
                 "availability": "unknown"} for pid, (name, unit) in ECU_VOCABULARY.items()}
    for pid, e in entries.items():
        out[pid] = {k: e[k] for k in ("parameter_id", "name", "unit", "sensor_kind", "availability")}
    return out


def display_units(unit: str) -> dict:
    return CONVERSIONS.get(unit, {unit: 1.0})


def defaults(item: dict) -> dict | None:
    """The built-in look of this item, when its unit still fits."""
    w = _DEFAULTS.get(item["parameter_id"])
    return w if w and w["unit"] in display_units(item["unit"]) else None


def _text(value, limit) -> bool:
    return (isinstance(value, str) and 0 < len(value.strip()) and len(value) <= limit
            and not _BAD_TEXT.search(value))


def _number(value) -> bool:
    return type(value) in (int, float) and isfinite(value) and abs(value) <= LIMITS["max_abs"]


def build_custom(name, widgets, known: dict) -> tuple[dict | None, list[dict]]:
    """Return (preset without version, problems). Omitted keys take the built-in look."""
    problems = []

    def bad(code, pid=None, **facts):
        problems.append({"code": code, **({"parameter_id": pid} if pid else {}), **facts})

    if not _text(name, LIMITS["max_name"]):
        bad("INVALID_NAME", max_length=LIMITS["max_name"])
    if not isinstance(widgets, list) or not 1 <= len(widgets) <= LIMITS["max_widgets"]:
        bad("WIDGET_COUNT", max_widgets=LIMITS["max_widgets"])
        return None, problems
    out, seen = [], set()
    for i, w in enumerate(widgets):
        pid = w.get("parameterId") if isinstance(w, dict) else None
        if not isinstance(pid, str):
            bad("INVALID_WIDGET", index=i)
            continue
        unknown = sorted(str(k)[:40] for k in set(w) - set(WIDGET_KEYS))
        if unknown:
            bad("UNKNOWN_FIELD", pid[:120], field=unknown[0])
            continue
        item = known.get(pid)
        if item is None:
            bad("UNKNOWN_PARAMETER", pid[:120])
            continue
        if pid in seen:
            bad("DUPLICATE_PARAMETER", pid)
            continue
        seen.add(pid)
        if item["availability"] == "unsupported":
            bad("UNSUPPORTED_PARAMETER", pid)
        given = {k: v for k, v in w.items() if v is not None}
        units, look = display_units(item["unit"]), defaults(item) or {}
        unit = given.get("unit", look.get("unit", next(iter(units))))
        if not isinstance(unit, str) or unit not in units:
            bad("UNIT_MISMATCH", pid, supported=list(units))
            continue
        if look and unit != look["unit"] and units[unit] != look.get("scale", 1.0):
            look = {k: look[k] for k in ("label", "style", "staleAfterMs")}   # other range
        ranged = "min" in given or "max" in given
        r = {"parameterId": pid,
             "label": given.get("label", look.get("label", item["name"][:LIMITS["max_label"]])),
             "unit": unit, "style": given.get("style", look.get("style", "DIGITAL")),
             "min": given.get("min", look.get("min")), "max": given.get("max", look.get("max"))}
        for k in ("warnLow", "warnHigh"):
            # A built-in warning level belongs to the built-in range.
            v = given.get(k, None if ranged else look.get(k))
            if v is not None:
                r[k] = v
        r["decimals"] = given.get("decimals", look.get("decimals", 1))
        r["staleAfterMs"] = given.get("staleAfterMs", look.get("staleAfterMs", 2000))
        if units[unit] != 1.0:
            r["scale"] = units[unit]
        if not _text(r["label"], LIMITS["max_label"]):
            bad("INVALID_LABEL", pid, max_length=LIMITS["max_label"])
        elif item["sensor_kind"] == "imu" and _VEHICLE_AXIS.search(r["label"]):
            bad("VEHICLE_AXIS_LABEL", pid)
        if r["style"] not in STYLES:
            bad("UNKNOWN_STYLE", pid, supported=list(STYLES))
        if r["min"] is None or r["max"] is None:
            bad("RANGE_REQUIRED", pid)
        elif not _number(r["min"]) or not _number(r["max"]) or r["min"] >= r["max"]:
            bad("INVALID_RANGE", pid)
        warn = [r[k] for k in ("warnLow", "warnHigh") if k in r]
        if not all(_number(v) for v in warn) or (len(warn) == 2 and warn[0] >= warn[1]):
            bad("INVALID_WARNING_LEVEL", pid)
        if type(r["decimals"]) is not int or not 0 <= r["decimals"] <= LIMITS["max_decimals"]:
            bad("INVALID_DECIMALS", pid, max_decimals=LIMITS["max_decimals"])
        if type(r["staleAfterMs"]) is not int or not (
                LIMITS["min_stale_ms"] <= r["staleAfterMs"] <= LIMITS["max_stale_ms"]):
            bad("INVALID_STALE_TIME", pid, min=LIMITS["min_stale_ms"], max=LIMITS["max_stale_ms"])
        out.append(r)
    if problems:
        return None, problems
    return {"schemaVersion": SCHEMA_VERSION, "presetId": CUSTOM_ID, "name": name.strip(),
            "widgets": out}, []
