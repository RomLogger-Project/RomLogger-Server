"""K-Line (SSM2) capacity check for directly requested changes (M3.1 #154).

Same time model and acceptance rule as the Android app (``KLineCapacity.kt``): one
request/response per polling cycle at 4800 bps 8N1, 20 ms ECU latency, 5 ms adapter gap,
and 80 % of the resulting maximum rate. The latency, gap and margin are ASSUMPTIONS, not
vehicle measurements.

The Server does not know how many bytes a parameter needs, so it counts ONE address each:
the cheapest possible case. A refusal here is therefore also a refusal on the device; an
accepted plan can still be too slow (multi-byte items), and the device decides that.
"""
from math import floor

BYTE_MS = 10 * 1000 / 4800
LATENCY_MS, GAP_MS, MARGIN = 20.0, 5.0, 0.8
DEFAULT_ECU_HZ = 5.0           # the app's default when a plan names no ECU rate
KINDS = ("ecu", "gnss", "imu")


def recommended_max_hz(parameters: int) -> float:
    """Highest accepted ECU rate for this many items, rounded down to 0.1 Hz."""
    request, response = 5 + 2 + 3 * parameters, 5 + 1 + parameters
    cycle_ms = (request + response) * BYTE_MS + LATENCY_MS + GAP_MS
    return floor(1000 / cycle_ms * MARGIN * 10) / 10


def plan_rates(requested, entries):
    """Return (requested with ECU rates filled in, problems).

    A sensor kind is polled in one cycle, so it has one rate; clients refuse mixed rates.
    An omitted ECU rate takes the plan's other ECU rate, else a default that fits."""
    problems, rates = [], {}
    for kind in KINDS:
        named = {p["rate_hz"] for p in requested if p["rate_hz"] is not None
                 and entries.get(p["parameter_id"], {}).get("sensor_kind") == kind}
        rates[kind] = named
        if len(named) > 1:
            problems.append({"severity": "error", "code": "MIXED_RATES", "sensor_kind": kind,
                             "rates_hz": sorted(named)})
    ecu = [p for p in requested if entries.get(p["parameter_id"], {}).get("sensor_kind") == "ecu"]
    if not ecu or len(rates["ecu"]) > 1:
        return requested, problems
    limit = recommended_max_hz(len(ecu))
    rate = next(iter(rates["ecu"])) if rates["ecu"] else min(DEFAULT_ECU_HZ, limit)
    if rate > limit:
        problems.append({"severity": "error", "code": "KLINE_CAPACITY", "count": len(ecu),
                         "requested_rate_hz": rate, "max_rate_hz": limit,
                         "basis": "estimate_one_byte_per_parameter"})
    ids = {p["parameter_id"] for p in ecu}
    return [{**p, "rate_hz": rate} if p["parameter_id"] in ids else p for p in requested], problems
