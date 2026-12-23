"""Starting a recording on request (contract docs/interfaces/recording_start_v1.md).

Asks the device to start READING and storing; nothing is written to the ECU. Kept apart from
the measurement commands so that neither can hold up the other. ``.delivery`` is the device
side (Agent API).
"""
from .service import get_recording_status, request_recording_start

__all__ = ["get_recording_status", "request_recording_start"]
