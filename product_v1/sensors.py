"""#68 fixed GNSS/IMU parameter catalog (raw values, no fusion/correction).

A GNSS/IMU profile revision may only declare parameters from this catalog and
must use exactly the listed unit. The coordinate system is part of the
parameter definition, so a value can never be reinterpreted later.

- GNSS position: WGS84 geodetic latitude/longitude in decimal degrees.
- GNSS altitude: metres above the WGS84 ellipsoid (Android Location#getAltitude).
- GNSS speed: ground speed in m/s; bearing: degrees clockwise from true north.
- Accuracies: 1-sigma/68 % radius as reported by the device, never negative.
- IMU: device (phone) body frame as defined by Android SensorEvent, raw.
  Acceleration INCLUDES gravity (TYPE_ACCELEROMETER); angular rate in rad/s.
  No vehicle-frame correction, lateral-G derivation or attitude fusion.

Missing values are simply omitted from an observation (never 0/last value).
"""
from math import inf

SENSOR_KINDS = ("ecu", "gnss", "imu")
RESERVED_PREFIXES = ("gnss.", "imu.")

# parameter_id -> (unit, inclusive minimum, maximum, max_inclusive)
CATALOG = {
    "gnss": {
        "gnss.latitude": ("deg", -90.0, 90.0, True),
        "gnss.longitude": ("deg", -180.0, 180.0, True),
        "gnss.altitude": ("m", -inf, inf, True),
        "gnss.speed": ("m/s", 0.0, inf, True),
        "gnss.bearing": ("deg", 0.0, 360.0, False),
        "gnss.horizontal_accuracy": ("m", 0.0, inf, True),
        "gnss.vertical_accuracy": ("m", 0.0, inf, True),
        "gnss.speed_accuracy": ("m/s", 0.0, inf, True),
        "gnss.bearing_accuracy": ("deg", 0.0, 360.0, True),
    },
    "imu": {
        "imu.accel_x": ("m/s^2", -inf, inf, True),
        "imu.accel_y": ("m/s^2", -inf, inf, True),
        "imu.accel_z": ("m/s^2", -inf, inf, True),
        "imu.gyro_x": ("rad/s", -inf, inf, True),
        "imu.gyro_y": ("rad/s", -inf, inf, True),
        "imu.gyro_z": ("rad/s", -inf, inf, True),
    },
}

# Observation source_kind allowed for each acquisition domain.
ALLOWED_SOURCES = {
    "ecu": ("ecu", "synthetic"),
    "gnss": ("device_sensor", "synthetic"),
    "imu": ("device_sensor", "synthetic"),
}


def profile_problem(sensor_kind: str, parameters: list[dict]):
    """Return (code, message, parameter_id) for an invalid definition or None."""
    if sensor_kind == "ecu":
        for p in parameters:
            if p["parameter_id"].startswith(RESERVED_PREFIXES):
                return ("RESERVED_PARAMETER_ID",
                        "GNSS/IMU parameter IDs require a gnss/imu profile",
                        p["parameter_id"])
        return None
    catalog = CATALOG[sensor_kind]
    for p in parameters:
        spec = catalog.get(p["parameter_id"])
        if spec is None:
            return ("UNKNOWN_SENSOR_PARAMETER",
                    "Parameter is not defined for this sensor kind", p["parameter_id"])
        if p["unit"] != spec[0]:
            return ("SENSOR_UNIT_MISMATCH",
                    "Unit differs from the sensor parameter definition", p["parameter_id"])
    return None


def value_problem(sensor_kind: str, values: list[dict]):
    """Return (code, parameter_id) for an out-of-range/incomplete record or None.

    Never return the value itself: location data must not leak into errors.
    """
    if sensor_kind == "ecu":
        return None
    catalog = CATALOG[sensor_kind]
    for v in values:
        _, low, high, high_inclusive = catalog[v["parameter_id"]]
        x = v["value"]
        if x < low or x > high or (not high_inclusive and x >= high):
            return ("VALUE_OUT_OF_RANGE", v["parameter_id"])
    if sensor_kind == "gnss":
        ids = {v["parameter_id"] for v in values}
        if ("gnss.latitude" in ids) != ("gnss.longitude" in ids):
            return ("INCOMPLETE_POSITION", "gnss.latitude/gnss.longitude")
    return None
