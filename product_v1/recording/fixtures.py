"""MockRecordingService: DB-free stand-in for the MCP mock backend. It has no device."""
from ..display.fixtures import MockDisplayService
from ..measurement.direct import _refused
from ..measurement.errors import PlanError


class MockRecordingService(MockDisplayService):
    def request_recording_start(self, principal, vehicle_id, **_):
        self._check(principal, "planner", vehicle_id)
        return _refused("no_permitted_device")

    def get_recording_status(self, principal, vehicle_id, recording_request_id=None):
        self._check(principal, "reader", vehicle_id)
        if recording_request_id is not None:
            raise PlanError("not_found", "Recording request not found")
        return {"request": None, "device": None}
