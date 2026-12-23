"""K-Line (SSM2) capacity check for directly requested changes (M3.1 #154).

Same time model and acceptance rule as the Android app (``KLineCapacity.kt``, rc.4): one
request/response per polling cycle at 4800 bps 8N1 plus 8 ms, and 90 % of the resulting
maximum rate. The 8 ms was measured on the owner's car (2026-12-22, X270 with RomRaider:
cycle = 35.1 ms + 8.33 ms per address, up to 10 addresses). Longer requests are extrapolated.

Only rates that somebody asked for are checked. The app reads those one request at a time;
its faster continuous answers are used only when no rate is given, so they do not count here.

The Server does not know how many bytes a parameter needs, so it counts ONE address each:
the cheapest case. An accepted plan can still be too slow (multi-byte items), and the
device decides that. The app prices only the items it can actually read, so with many
unverified items this check can be the stricter one.

The owner's ECU answered requests of up to 43 addresses and none of 44 (2026-12-23), so the app
puts at most 40 in one request and splits the rest; every further request costs another 35.1 ms.
The speed of split reads is not measured yet. Items of the transmission need a request of their
own, which only the device knows; it refuses a rate it cannot keep.
"""
from math import ceil, floor

BYTE_MS = 10 * 1000 / 4800
REQUEST_MAX = 40                     # addresses in one request
PAUSE_MS, MARGIN = 8.0, 0.9          # ECU latency + adapter gap; share of the maximum
# Lowest rates the app accepts (ProfileLimits in MeasurementProfileValidator.kt).
MIN_HZ = {"ecu": 0.1, "gnss": 0.2, "imu": 1.0}


def recommended_max_hz(parameters: int) -> float:
    """Highest accepted ECU rate for this many items, rounded down to 0.1 Hz."""
    requests = ceil(parameters / REQUEST_MAX)
    request, response = 5 + 2, 5 + 1  # bytes of one request without its addresses
    cycle_ms = requests * ((request + response) * BYTE_MS + PAUSE_MS) + parameters * (3 + 1) * BYTE_MS
    return floor(1000 / cycle_ms * MARGIN * 10) / 10


def plan_rates(requested, entries):
    """Return (requested, problems).

    A sensor kind is polled in one cycle, so it has one rate; clients refuse mixed rates.
    An omitted ECU rate takes the plan's other ECU rate. With no ECU rate at all it stays
    None: the device reads as fast as it can, so there is no rate that could be missed."""
    problems, rates = [], {}
    for kind, lowest in MIN_HZ.items():
        named = {p["rate_hz"] for p in requested if p["rate_hz"] is not None
                 and entries.get(p["parameter_id"], {}).get("sensor_kind") == kind}
        rates[kind] = named
        if len(named) > 1:
            problems.append({"severity": "error", "code": "MIXED_RATES", "sensor_kind": kind,
                             "rates_hz": sorted(named)})
        if named and min(named) < lowest:
            problems.append({"severity": "error", "code": "RATE_TOO_LOW", "sensor_kind": kind,
                             "min_rate_hz": lowest})
    ecu = [p for p in requested if entries.get(p["parameter_id"], {}).get("sensor_kind") == "ecu"]
    if len(rates["ecu"]) != 1:
        return requested, problems
    limit = recommended_max_hz(len(ecu))
    rate = next(iter(rates["ecu"]))
    if rate > limit:
        problems.append({"severity": "error", "code": "KLINE_CAPACITY", "count": len(ecu),
                         "requested_rate_hz": rate, "max_rate_hz": limit,
                         "basis": "estimate_one_byte_per_parameter"})
    ids = {p["parameter_id"] for p in ecu}
    return [{**p, "rate_hz": rate} if p["parameter_id"] in ids else p for p in requested], problems
