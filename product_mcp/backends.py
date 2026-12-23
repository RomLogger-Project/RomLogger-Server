"""Select the data backends behind the MCP tools.

``product``: the S2 read model (``product_v1.read_model``) and the S3-C plan
service (``product_v1.measurement``, planner/reader functions only, including the direct
change request of M3.1 #154; manual approval lives in ``product_v1.measurement.approval``
and is never imported here), the display service (``product_v1.display``, S12) and
the recording start (``product_v1.recording``).

``mock``: the contract owners' synthetic fixtures (``MockReadModel`` /
``MockPlanService``) for CI and local demos. No real data, no database reads.
"""
from __future__ import annotations

from dataclasses import dataclass

from product_v1 import display, measurement, read_model, recording
from product_v1.display.fixtures import MockDisplayService
from product_v1.measurement.fixtures import MockPlanService
from product_v1.read_model.fixtures import VEHICLE_1, VEHICLE_2
from product_v1.recording.fixtures import MockRecordingService

READ_FUNCS = read_model.FUNCTIONS
PLAN_FUNCS = ("list_plannable_parameters", "create_plan_draft", "get_plan_status",
              "request_measurement_change")
DISPLAY_FUNCS = ("request_display_change", "get_display_status")
RECORDING_FUNCS = ("request_recording_start", "get_recording_status")
ERROR_TYPES = (read_model.ReadError, measurement.PlanError)


@dataclass
class Backends:
    read: object
    plan: object | None
    error_types: tuple[type[BaseException], ...]
    synthetic_only: bool
    display: object | None = None
    recording: object | None = None


def load(kind: str) -> Backends:
    if kind == "mock":
        return Backends(read_model.MockReadModel(), MockPlanService(vehicle_ids=(VEHICLE_1, VEHICLE_2)),
                        ERROR_TYPES, True, MockDisplayService((VEHICLE_1, VEHICLE_2)),
                        MockRecordingService((VEHICLE_1, VEHICLE_2)))
    if kind != "product":
        raise ValueError("unknown backend")
    missing = [f for f in READ_FUNCS if not callable(getattr(read_model, f, None))] + \
              [f for f in PLAN_FUNCS if not callable(getattr(measurement, f, None))] + \
              [f for f in DISPLAY_FUNCS if not callable(getattr(display, f, None))] + \
              [f for f in RECORDING_FUNCS if not callable(getattr(recording, f, None))]
    if missing:
        raise RuntimeError(f"backend functions missing: {missing}; refusing to start")
    return Backends(read_model, measurement, ERROR_TYPES, False, display, recording)
