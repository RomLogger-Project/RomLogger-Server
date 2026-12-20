"""Select the data backends behind the MCP tools.

``product``: the S2 read model (``product_v1.read_model``) and, when present,
the S3-C plan service (``product_v1.measurement``), both on PostgreSQL.
If the read model is not installed the service refuses to start (fail closed)
instead of falling back to synthetic data. The plan tools are registered only
when the plan service exists.

``mock``: synthetic in-process stand-ins (``mock_backend``), for Step A / CI.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass

from . import mock_backend

READ_FUNCS = ("list_vehicles", "get_vehicle_status", "list_parameters",
              "list_measurement_runs", "query_telemetry", "get_telemetry_stats")
PLAN_FUNCS = ("list_plannable_parameters", "create_plan_draft", "get_plan_status")


@dataclass
class Backends:
    read: object
    plan: object | None
    error_types: tuple[type[BaseException], ...]
    synthetic_only: bool


def _module(name: str):
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name and name.startswith(exc.name):
            return None
        raise


def load(kind: str) -> Backends:
    if kind == "mock":
        # Prefer the contract owners' synthetic mocks (S2 / S3-C) once they are in the tree;
        # the in-package stand-ins only cover the gap until those branches are integrated.
        errors: list[type[BaseException]] = [mock_backend.MockError]
        read_mod = _module("product_v1.read_model")
        if read_mod is not None and hasattr(read_mod, "MockReadModel"):
            read, errors = read_mod.MockReadModel(), errors + [read_mod.ReadError]
        else:
            read = mock_backend.MockReadModel()
        plan_mod = _module("product_v1.measurement")
        plan_fx = _module("product_v1.measurement.fixtures") if plan_mod is not None else None
        if plan_fx is not None and hasattr(plan_fx, "MockPlanService"):
            plan = plan_fx.MockPlanService(vehicle_ids=(mock_backend.VEHICLE_1, mock_backend.VEHICLE_2))
            errors = errors + [plan_mod.PlanError]
        else:
            plan = mock_backend.MockPlanService()
        return Backends(read, plan, tuple(errors), True)
    read = _module("product_v1.read_model")
    if read is None or not all(callable(getattr(read, f, None)) for f in READ_FUNCS):
        raise RuntimeError("product_v1.read_model is not available; refusing to start with MCP_BACKEND=product")
    errors = [read.ReadError]
    plan = _module("product_v1.measurement")
    if plan is not None and all(callable(getattr(plan, f, None)) for f in PLAN_FUNCS):
        errors.append(plan.PlanError)
    else:
        plan = None
    return Backends(read, plan, tuple(errors), False)
