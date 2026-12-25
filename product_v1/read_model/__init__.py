"""S2 read model: PostgreSQL v1_* reference layer for the product MCP (#69).

Contract: docs/interfaces/server_s2_s4_shared_contracts.md §3; S2 details in
docs/interfaces/read_model_v1.md. No MCP/FastAPI imports. Every function takes
a verified ``Principal`` first and checks the reader role and vehicle scope
itself (in addition to the MCP layer). ``MockReadModel`` exposes the same
functions as methods over fabricated data.
"""
from ._common import ReadError
from .fixtures import MockReadModel
from .pg import (check_drive, find_moments, get_drive_report, get_telemetry_stats, get_vehicle_status, list_measurement_runs,
                 list_parameters, list_vehicles, query_telemetry)

FUNCTIONS = ("list_vehicles", "get_vehicle_status", "list_parameters",
             "list_measurement_runs", "query_telemetry", "get_telemetry_stats",
             "check_drive", "get_drive_report", "find_moments")

__all__ = ["ReadError", "MockReadModel", "FUNCTIONS", *FUNCTIONS]
