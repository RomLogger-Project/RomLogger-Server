"""Real product API plus a line-based requester for the Android display E2E (synthetic only).

Started by LiveDisplayDeliveryE2ETest.kt. First output line: connection facts of a new synthetic
vehicle/device. Then one JSON command per input line, one JSON answer per output line.
DATABASE_URL must be a disposable database at the migration head.
"""
import json
import os
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4

import httpx
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from product_v1 import display, measurement, store  # noqa: E402
from product_v1.api import app  # noqa: E402
from product_v1.measurement import approval  # noqa: E402
from product_v1.measurement.errors import PlanError  # noqa: E402
from product_v1.principal import Principal  # noqa: E402
from tests.test_product_v1_measurement_delivery import make_device  # noqa: E402

os.environ["ROMLOGGER_ENABLE_COMMAND_CLAIM"] = "true"
os.environ["ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"] = "true"
store.require_schema()

server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
while not server.started:
    time.sleep(0.05)
url = "http://127.0.0.1:%d" % server.servers[0].sockets[0].getsockname()[1]

vehicle = uuid4()
with store.connect() as db:
    db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
               (vehicle, "Synthetic display E2E"))
dev = make_device(httpx.Client(base_url=url), vehicle)
dev.capabilities([("P8", "verified_readable"), ("P13", "verified_readable")])


def who(*roles):
    return Principal("test|display-e2e", frozenset(roles), frozenset({vehicle}))


def measure(params):
    return measurement.request_measurement_change(
        who("planner"), vehicle, "synthetic E2E", [{"parameter_id": p, "rate_hz": 2} for p in params])


def run_plan(ok):
    """The measurement side is a mock device: only its result matters to the display."""
    dev.reconcile()
    lease = dev.claim()["command"]
    states = ("received", "applying", "applied_unverified", "verified") if ok else (
        "received", "applying", "failed")
    profile = None
    for state in states:
        kw = {}
        if state in ("applied_unverified", "verified"):
            profile = profile or dev.apply(lease["measurement_plan"])
            kw = {"observed_profile_revision_id": profile}
        r = dev.report(lease["command_id"], state, **kw)
        assert r.status_code == 200, r.text
    return {"plan_revision_id": lease["plan_revision_id"]}


def permit(on):
    approval.set_device_delivery_mode(who("admin"), dev.device, on)
    return {}


COMMANDS = {
    "permit": permit, "measure": measure, "run_plan": run_plan,
    "ask": lambda **kw: display.request_display_change(who("planner"), vehicle, **kw),
    "status": lambda **kw: display.get_display_status(who("reader"), vehicle, **kw),
    "cancel": lambda **kw: display.cancel_display_request(who("planner"), vehicle, **kw),
}
permit(True)
print(json.dumps({"url": url, "vehicle_id": str(vehicle), "device_id": dev.device,
                  "token": dev.h["Authorization"].removeprefix("Bearer ")}), flush=True)
for line in sys.stdin:
    cmd = json.loads(line)
    try:
        answer = COMMANDS[cmd["do"]](**cmd.get("args", {}))
    except PlanError as e:
        answer = {"error": e.code}
    print(json.dumps(answer, default=str), flush=True)
