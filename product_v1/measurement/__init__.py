"""Measurement plan service (S3-C, #71). Contract §4 of
docs/interfaces/server_s2_s4_shared_contracts.md.

Only the reader/planner functions below may be exposed by the product MCP.
``request_measurement_change`` (M3.1 #154) validates and queues a change directly.
Approval, rejection, revocation and command issuance live in
``product_v1.measurement.approval`` (review data in ``.review``) and are reachable
only from the management CLI (``python -m product_v1.measurement.cli``) and the
owner-only management API (``product_v1.admin_api``). They are deliberately NOT
re-exported here.
"""
from .direct import request_measurement_change
from .errors import PlanError
from .service import (LIMITS, create_plan_draft, get_plan_status,
                      list_plannable_parameters)

__all__ = ["PlanError", "LIMITS", "list_plannable_parameters", "create_plan_draft",
           "get_plan_status", "request_measurement_change"]
