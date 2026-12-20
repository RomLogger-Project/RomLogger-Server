"""Response size cap, cursor tampering, safe error conversion (no internal detail leaks)."""
import json

import pytest

from conftest import authorize, base_env, call, free_port, idp_scopes, running, tool_result

from product_mcp import backends as backends_mod
from product_mcp import mock_backend

V1 = "00000000-0000-4000-8000-0000000000a1"


class HugeAndBroken(mock_backend.MockReadModel):
    def list_vehicles(self, principal):
        return {"vehicles": [{"vehicle_id": V1, "display_name": "x" * 10000, "last_received_at": None}]}

    def list_parameters(self, principal, **kw):
        raise RuntimeError("SELECT secret FROM v1_devices -- token=abc lat=35.0")

    def list_measurement_runs(self, principal, **kw):
        raise mock_backend.MockError("invalid_argument", "SQL detail must not leak",
                                     {"field": "from", "sql": "SELECT 1", "token": "abc"})


@pytest.fixture
def srv(idp, tmp_path, monkeypatch):
    real = backends_mod.load

    def fake(kind):
        b = real("mock")
        b.read = HugeAndBroken()
        return b
    monkeypatch.setattr(backends_mod, "load", fake)
    port = free_port()
    grants = json.dumps({f"{idp}|alice": {"roles": ["reader"], "vehicle_ids": [V1]}})
    env = base_env(idp, port, tmp_path / "s", MCP_GRANTS="static", MCP_ALLOW_STATIC_GRANTS="1",
                   MCP_STATIC_GRANTS_JSON=grants, MCP_MAX_RESPONSE_BYTES="4096")
    with running(env, port) as s, idp_scopes("telemetry.read"):
        s["at"] = authorize(s, "alice")["token"]["access_token"]
        yield s


def test_response_cap(srv):
    r = tool_result(call(srv, srv["at"], "list_vehicles"))
    assert r["tool_error"]["code"] == "limit_exceeded" and r["tool_error"]["details"] == {"max": 4096}


def test_unexpected_error_is_masked(srv, caplog):
    caplog.set_level("DEBUG")
    r = call(srv, srv["at"], "list_parameters", {"vehicle_id": V1})
    logged = caplog.text
    assert "SELECT" not in logged and "token=abc" not in logged and "35.0" not in logged
    assert "error=RuntimeError" in logged
    assert "SELECT" not in r.text and "token" not in r.text and "35.0" not in r.text
    assert tool_result(r)["tool_error"]["code"] == "unavailable"


def test_backend_error_details_are_filtered(srv):
    r = call(srv, srv["at"], "list_measurement_runs", {"vehicle_id": V1})
    assert "SELECT" not in r.text and "abc" not in r.text and "must not leak" not in r.text
    assert tool_result(r)["tool_error"] == {"code": "invalid_argument", "message": "invalid argument",
                                            "details": {"field": "from"}}


def test_tampered_cursor_rejected(idp, tmp_path):
    port = free_port()
    grants = json.dumps({f"{idp}|alice": {"roles": ["reader"], "vehicle_ids": [V1]}})
    env = base_env(idp, port, tmp_path / "s", MCP_GRANTS="static", MCP_ALLOW_STATIC_GRANTS="1",
                   MCP_STATIC_GRANTS_JSON=grants)
    with running(env, port) as s, idp_scopes("telemetry.read"):
        at = authorize(s, "alice")["token"]["access_token"]
        r = tool_result(call(s, at, "query_telemetry", {
            "vehicle_id": V1, "select": {"parameter_ids": ["engine_speed"]}, "include_synthetic": True,
            "limit": 1, "cursor": "forged.cursor.value"}))
        assert r["tool_error"]["code"] == "invalid_cursor"
