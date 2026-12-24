"""Synthetic Agent wire-v1 client for Server MVP acceptance (#72, S4).

Plays the role of a vehicle Agent against the *product* API only
(``/api/agent/v1``). It never talks to an ECU, a real GNSS/IMU device, the
PoC ``/ingest`` or any MCP. Every observation it sends is
``source_kind="synthetic"`` and every coordinate is a fake point near
0°N 0°E (open ocean), never a vehicle location.

Retry rule (wire v1): a batch that did not receive a success ACK is resent
with the SAME record IDs; the Server returns ``duplicate_count`` for records
it had already committed.

Library use (pytest, any object with ``request(method, url, json=, headers=)``
such as ``fastapi.testclient.TestClient``)::

    agent = SyntheticAgent(transport, device_id, vehicle_id, token)
    agent.register_profiles(); agent.send(agent.ecu_records(5))

CLI (stdlib only, so it also runs inside the product container)::

    RL_DEVICE_TOKEN=... python scripts/acceptance/synthetic_client.py \
        --base-url http://127.0.0.1:18083 --device-id ... --vehicle-id ...

The CLI prints a JSON summary with counts and status codes only: no token,
no coordinate values.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

ROOT = "/api/agent/v1"
NS = uuid5(NAMESPACE_URL, "https://github.com/zawa356/RomRaiderServer/acceptance/synthetic")
T0 = datetime(2026, 12, 20, 0, 0, 0, tzinfo=timezone.utc)

ECU_PARAMS = (("P8", "Engine Speed", "rpm"), ("P13", "Throttle Opening Angle", "%"),
              ("P2", "Coolant Temperature", "C"))
GNSS_PARAMS = (("gnss.latitude", "deg"), ("gnss.longitude", "deg"), ("gnss.altitude", "m"),
               ("gnss.speed", "m/s"), ("gnss.bearing", "deg"),
               ("gnss.horizontal_accuracy", "m"))
IMU_PARAMS = (("imu.accel_x", "m/s^2"), ("imu.accel_y", "m/s^2"), ("imu.accel_z", "m/s^2"),
              ("imu.gyro_x", "rad/s"), ("imu.gyro_y", "rad/s"), ("imu.gyro_z", "rad/s"))
# Fake coordinates: open ocean near 0°N 0°E. Tests grep logs for these strings.
FAKE_LAT, FAKE_LON = 0.123456, 0.654321


def iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def sid(seed: str, *parts) -> str:
    """Deterministic UUID so a scenario can be replayed byte-for-byte."""
    return str(uuid5(NS, "/".join([seed, *map(str, parts)])))


class UrlTransport:
    """Minimal stdlib HTTP transport with the TestClient-like interface used here."""

    class Response:
        def __init__(self, status: int, body: bytes):
            self.status_code, self._body = status, body

        def json(self):
            return json.loads(self._body.decode("utf-8")) if self._body else None

        @property
        def text(self) -> str:
            return self._body.decode("utf-8", "replace")

    def __init__(self, base_url: str, timeout: float = 15.0):
        self.base_url, self.timeout = base_url.rstrip("/"), timeout

    def request(self, method: str, url: str, json=None, headers=None):  # noqa: A002
        data = None if json is None else _json_bytes(json)
        hdrs = dict(headers or {})
        if data is not None:
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base_url + url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return self.Response(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            return self.Response(exc.code, exc.read())


def _json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")


@dataclass
class SyntheticAgent:
    transport: object
    device_id: str
    vehicle_id: str
    token: str
    seed: str = field(default_factory=lambda: uuid4().hex)
    run_id: str = ""
    profiles: dict = field(default_factory=dict)
    segments: dict = field(default_factory=dict)
    clock: object = None  # callable returning an aware datetime; default = now
    _seq: int = 0

    def __post_init__(self):
        self.run_id = self.run_id or sid(self.seed, "run")
        for kind in ("ecu", "gnss", "imu"):
            self.segments[kind] = sid(self.seed, "segment", kind)

    def now(self) -> datetime:
        return self.clock() if self.clock else datetime.now(timezone.utc)

    # -- HTTP -----------------------------------------------------------
    @property
    def headers(self) -> dict:
        return {"Authorization": "Bearer " + self.token}

    def call(self, method: str, path: str, body=None, headers=None):
        return self.transport.request(method, ROOT + path, json=body,
                                      headers=self.headers if headers is None else headers)

    def envelope(self, **extra) -> dict:
        return {"protocol_version": 1, "device_id": self.device_id,
                "vehicle_id": self.vehicle_id, **extra}

    # -- profiles / capabilities ---------------------------------------
    def profile_body(self, kind: str, legacy: bool = False) -> dict:
        if kind == "ecu":
            params = [{"parameter_id": p, "name": n, "unit": u} for p, n, u in ECU_PARAMS]
        else:
            table = GNSS_PARAMS if kind == "gnss" else IMU_PARAMS
            params = [{"parameter_id": p, "name": p, "unit": u} for p, u in table]
        body = self.envelope(profile_revision_id=sid(self.seed, "profile", kind, legacy),
                             logger_definition_fingerprint=f"acceptance-synthetic-{kind}-v1",
                             parameters=params)
        if not legacy:  # an old Agent never sent sensor_kind (implicit ecu)
            body["sensor_kind"] = kind
        return body

    def register_profile(self, kind: str, legacy: bool = False):
        body = self.profile_body(kind, legacy)
        self.profiles[kind] = body["profile_revision_id"]
        return self.call("PUT", "/profile-revisions/" + body["profile_revision_id"], body)

    def register_profiles(self, kinds=("ecu", "gnss", "imu")) -> dict:
        return {k: self.register_profile(k).status_code for k in kinds}

    def capability_body(self) -> dict:
        params = [{"parameter_id": p, "name": n, "unit": u,
                   "availability": "verified_readable", "evidence": "synthetic acceptance"}
                  for p, n, u in ECU_PARAMS]
        params.append({"parameter_id": "P9", "name": "Vehicle Speed", "unit": "km/h",
                       "availability": "unknown", "evidence": "not checked"})
        return self.envelope(logger_version="acceptance-synthetic-logger",
                             definition_fingerprint="acceptance-synthetic-definition",
                             ecu_identity="synthetic-ecu", observed_at=iso(T0), parameters=params)

    def register_capabilities(self):
        return self.call("PUT", "/capability-snapshots/" + sid(self.seed, "capabilities"),
                         self.capability_body())

    # -- observations ---------------------------------------------------
    def _obs(self, kind: str, at: datetime, values: dict) -> dict:
        seq, self._seq = self._seq, self._seq + 1
        return {"kind": "observation", "record_id": sid(self.seed, "record", seq),
                "segment_id": self.segments[kind], "sequence": seq, "captured_at": iso(at),
                "source_kind": "synthetic", "profile_revision_id": self.profiles[kind],
                "values": [{"parameter_id": p, "value": v} for p, v in values.items()]}

    def ecu_records(self, n: int, start: datetime = T0, rpm0: float = 800.0) -> list[dict]:
        return [self._obs("ecu", start + timedelta(milliseconds=200 * i),
                          {"P8": rpm0 + 100.0 * i, "P13": 10.0 + i, "P2": 85.0})
                for i in range(n)]

    def gnss_records(self, n: int, start: datetime = T0) -> list[dict]:
        return [self._obs("gnss", start + timedelta(seconds=i),
                          {"gnss.latitude": FAKE_LAT, "gnss.longitude": FAKE_LON,
                           "gnss.altitude": 12.5, "gnss.speed": 10.0 + i,
                           "gnss.bearing": 90.0, "gnss.horizontal_accuracy": 4.0})
                for i in range(n)]

    def imu_records(self, n: int, start: datetime = T0) -> list[dict]:
        return [self._obs("imu", start + timedelta(milliseconds=100 * i),
                          {"imu.accel_x": 0.1 * i, "imu.accel_y": -0.2, "imu.accel_z": 9.81,
                           "imu.gyro_x": 0.01, "imu.gyro_y": 0.0, "imu.gyro_z": -0.03})
                for i in range(n)]

    def batch(self, records: list[dict], batch_id: str | None = None) -> dict:
        return self.envelope(batch_id=batch_id or str(uuid4()), run_id=self.run_id,
                             records=records)

    def send(self, records: list[dict], batch_id: str | None = None):
        return self.call("POST", "/telemetry/batches", self.batch(records, batch_id))

    def send_until_acked(self, records: list[dict], attempts: int = 5,
                         backoff_s: float = 0.0) -> tuple[object, int]:
        """Resend the same records (new batch_id each try) until a 200 ACK."""
        last = None
        for i in range(1, attempts + 1):
            last = self.send(records)
            if last.status_code == 200:
                return last, i
            if last.status_code not in (502, 503, 504):
                return last, i
            time.sleep(backoff_s * i)
        return last, attempts

    # -- status / commands ---------------------------------------------
    def status(self, logger_state: str = "logging"):
        return self.call("POST", "/status", self.envelope(
            reported_at=iso(self.now()), agent_version="acceptance-synthetic",
            logger_state=logger_state,
            acquisition={"last_observed_at": iso(T0), "recent_hz": 5.0, "drop_count": 0},
            spool={"unacked_records": 0, "pending_bytes": 0}))

    def recent(self):
        return self.call("GET", "/telemetry/recent")

    def reconcile(self, revision: str = "acceptance-rev-1"):
        return self.call("POST", "/reconcile", self.envelope(
            reported_at=iso(self.now()), client_state_revision=revision,
            current_run_id=self.run_id))

    def claim(self, plan_revision_id: str | None = None, revision: str = "acceptance-rev-1"):
        return self.call("POST", "/commands/claim", self.envelope(
            current_plan_revision_id=plan_revision_id, client_state_revision=revision))

    def report(self, command_id: str, state: str, report_id: str | None = None, **extra):
        return self.call("POST", f"/commands/{command_id}/report", self.envelope(
            command_id=command_id, report_id=report_id or str(uuid4()), state=state,
            reported_at=iso(self.now()), **extra))


def run_scenario(agent: SyntheticAgent, batches: int = 3, per_batch: int = 5) -> dict:
    """Default smoke: profiles → capabilities → ECU/GNSS/IMU → lost-ACK replay → status."""
    out = {"profiles": agent.register_profiles(),
           "capabilities": agent.register_capabilities().status_code, "batches": []}
    first = None
    for i in range(batches):
        records = (agent.ecu_records(per_batch, T0 + timedelta(seconds=10 * i))
                   + agent.gnss_records(1, T0 + timedelta(seconds=10 * i))
                   + agent.imu_records(2, T0 + timedelta(seconds=10 * i)))
        first = first or records
        resp, tries = agent.send_until_acked(records)
        body = resp.json() if resp.status_code == 200 else {}
        out["batches"].append({"status": resp.status_code, "attempts": tries,
                               "inserted": body.get("inserted_count"),
                               "duplicates": body.get("duplicate_count")})
    replay = agent.send(first)  # simulate "commit succeeded, HTTP response lost"
    rbody = replay.json() if replay.status_code == 200 else {}
    out["replay"] = {"status": replay.status_code, "inserted": rbody.get("inserted_count"),
                     "duplicates": rbody.get("duplicate_count")}
    out["status"] = agent.status().status_code
    out["ok"] = (all(v in (200, 201) for v in out["profiles"].values())
                 and out["capabilities"] in (200, 201)
                 and all(b["status"] == 200 for b in out["batches"])
                 and out["replay"]["status"] == 200
                 and out["replay"]["duplicates"] == len(first)
                 and out["status"] == 200)
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Synthetic product Agent (acceptance only)")
    p.add_argument("--base-url", default="http://127.0.0.1:18083")
    p.add_argument("--device-id", required=True, type=UUID)
    p.add_argument("--vehicle-id", required=True, type=UUID)
    p.add_argument("--token-env", default="RL_DEVICE_TOKEN",
                   help="environment variable holding the device token (never a CLI arg)")
    p.add_argument("--seed", default=None)
    p.add_argument("--batches", type=int, default=3)
    p.add_argument("--per-batch", type=int, default=5)
    args = p.parse_args(argv)
    token = os.environ.get(args.token_env)
    if not token:
        print(f"{args.token_env} is not set", file=sys.stderr)
        return 2
    agent = SyntheticAgent(UrlTransport(args.base_url), str(args.device_id),
                           str(args.vehicle_id), token, seed=args.seed or uuid4().hex)
    summary = run_scenario(agent, args.batches, args.per_batch)
    json.dump(summary, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
