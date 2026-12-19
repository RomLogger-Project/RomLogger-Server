"""Server-side GNSS/IMU observation contract (Issue #68).

This module is the single source of truth for which parameter IDs, units and
value ranges a GNSS or IMU profile/observation may use. ECU profiles are not
affected: they keep free-form RomRaider parameter IDs and units.

Axes kept separate on purpose (docs/interfaces/server_agent_wire_v1.md §4.5):
  * sensor kind  : ecu | gnss | imu           (what produced the value)
  * provenance   : measured | synthetic       (real sensor or synthetic test)

The wire field ``source_kind`` encodes both for observations without changing
the meaning of the pre-existing values ``ecu`` and ``synthetic`` (= ECU).
"""
from math import isfinite

# observation source_kind -> (sensor_kind, provenance)
OBSERVATION_SOURCES = {
    "ecu": ("ecu", "measured"),
    "synthetic": ("ecu", "synthetic"),
    "gnss": ("gnss", "measured"),
    "synthetic_gnss": ("gnss", "synthetic"),
    "imu": ("imu", "measured"),
    "synthetic_imu": ("imu", "synthetic"),
}
EVENT_SOURCES = ("agent", "ecu", "synthetic")
SENSOR_KINDS = ("ecu", "gnss", "imu")

# Parameter catalogue: parameter_id -> (unit, lower, lower_inclusive, upper, upper_inclusive)
# None bound = only the generic finite-number rule applies.
# GNSS: WGS84 geodetic coordinates, raw device fix values (Android Location semantics).
# IMU : device/sensor frame (not vehicle frame), raw values incl. gravity, no correction.
CATALOGUE = {
    "gnss": {
        "gnss.latitude": ("deg", -90.0, True, 90.0, True),
        "gnss.longitude": ("deg", -180.0, True, 180.0, True),
        "gnss.altitude": ("m", None, True, None, True),            # WGS84 ellipsoid height
        "gnss.speed": ("m/s", 0.0, True, None, True),               # ground speed
        "gnss.bearing": ("deg", 0.0, True, 360.0, False),           # true north, clockwise
        "gnss.horizontal_accuracy": ("m", 0.0, True, None, True),   # 68% radius
        "gnss.vertical_accuracy": ("m", 0.0, True, None, True),
    },
    "imu": {
        "imu.accel_x": ("m/s^2", None, True, None, True),
        "imu.accel_y": ("m/s^2", None, True, None, True),
        "imu.accel_z": ("m/s^2", None, True, None, True),
        "imu.gyro_x": ("rad/s", None, True, None, True),
        "imu.gyro_y": ("rad/s", None, True, None, True),
        "imu.gyro_z": ("rad/s", None, True, None, True),
    },
}

POSITION_PAIR = ("gnss.latitude", "gnss.longitude")


def profile_sensor_kind(profile_payload: dict) -> str:
    """Legacy profiles have no sensor_kind and are ECU profiles."""
    return profile_payload.get("sensor_kind") or "ecu"


def profile_problem(profile_payload: dict):
    """Return (code, parameter_id) when a GNSS/IMU profile violates the catalogue."""
    kind = profile_sensor_kind(profile_payload)
    if kind == "ecu":
        return None
    allowed = CATALOGUE[kind]
    for p in profile_payload["parameters"]:
        spec = allowed.get(p["parameter_id"])
        if spec is None:
            return "SENSOR_PARAMETER_UNKNOWN", p["parameter_id"]
        if p["unit"] != spec[0]:
            return "SENSOR_UNIT_MISMATCH", p["parameter_id"]
    return None


def _in_range(value: float, spec) -> bool:
    _, lo, lo_inc, hi, hi_inc = spec
    if not isfinite(value):
        return False
    if lo is not None and (value < lo or (value == lo and not lo_inc)):
        return False
    if hi is not None and (value > hi or (value == hi and not hi_inc)):
        return False
    return True


def observation_problem(source_kind: str, profile_payload: dict, values: list):
    """Return (code, parameter_id|None) or None. Never returns the measured value itself."""
    sensor, _ = OBSERVATION_SOURCES[source_kind]
    if sensor != profile_sensor_kind(profile_payload):
        return "SOURCE_PROFILE_MISMATCH", None
    if sensor == "ecu":
        return None
    catalogue = CATALOGUE[sensor]
    present = set()
    for v in values:
        spec = catalogue.get(v["parameter_id"])
        if spec is None:  # profile was validated, but stay fail-closed
            return "SENSOR_PARAMETER_UNKNOWN", v["parameter_id"]
        if not _in_range(float(v["value"]), spec):
            return "VALUE_OUT_OF_RANGE", v["parameter_id"]
        present.add(v["parameter_id"])
    if sensor == "gnss" and len(present.intersection(POSITION_PAIR)) == 1:
        return "INCOMPLETE_POSITION", None
    return None
