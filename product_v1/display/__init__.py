"""Display preset delivery (S12, #76 #94). Contract: docs/interfaces/display_delivery_v1.md.

Changes only WHAT the device shows, never what it measures. Kept apart from the
measurement commands so that a display waiting for the vehicle to stop cannot hold up a
measurement change. ``.delivery`` is the device side (Agent API).
"""
from .service import (cancel_display_request, get_display_status, list_display_options,
                      list_display_requests, request_display_change)

__all__ = ["cancel_display_request", "get_display_status", "list_display_options",
           "list_display_requests", "request_display_change"]
