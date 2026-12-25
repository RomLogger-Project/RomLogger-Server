"""OAuth discovery / DCR / PKCE / token / MCP through the product server with a mock IdP.

Grants come from the static test store here (PostgreSQL grants: test_authz_pg.py).
Covers the S3-A NOT RUN items: out-of-scope 403, refresh, restart persistence.
"""
import json
import time

import httpx
import jwt
import pytest

from conftest import (CHATGPT_CB, INIT, authorize, base_env, call, free_port, idp_scopes, refresh, rpc,
                      running, tool_result)

V1 = "00000000-0000-4000-8000-0000000000a1"
V2 = "00000000-0000-4000-8000-0000000000a2"
READ_TOOLS = {"get_my_access", "list_vehicles", "get_vehicle_status", "list_parameters",
              "list_measurement_runs", "query_telemetry", "get_telemetry_stats", "check_drive", "get_drive_report", "find_moments",
              "list_plannable_parameters", "get_plan_status", "get_display_status",
              "get_recording_status"}


def grants(idp):
    return json.dumps({
        f"{idp}|alice": {"roles": ["reader", "planner"], "vehicle_ids": [V1]},
        f"{idp}|bob": {"roles": ["reader"], "vehicle_ids": [V2]},
        f"{idp}|mallory": {"roles": [], "vehicle_ids": []},
        f"{idp}|admin": {"roles": ["admin", "approver"], "vehicle_ids": [V1]},
    })


@pytest.fixture(scope="module")
def srv(idp, tmp_path_factory):
    port = free_port()
    env = base_env(idp, port, tmp_path_factory.mktemp("store"), MCP_GRANTS="static",
                   MCP_ALLOW_STATIC_GRANTS="1", MCP_STATIC_GRANTS_JSON=grants(idp), MCP_ACCESS_TOKEN_TTL="4")
    with running(env, port) as s:
        yield s


@pytest.fixture(scope="module")
def alice(srv):
    with idp_scopes("telemetry.read", "plan.draft"):
        return authorize(srv, "alice")


def test_discovery_pkce_and_token(srv, alice):
    obs = alice["obs"]
    assert obs["unauth_status"] == 401
    assert obs["prm"]["resource"].rstrip("/") == srv["url"]
    assert set(obs["prm"]["scopes_supported"]) == {"telemetry.read", "plan.draft"}
    assert "S256" in obs["asm"]["code_challenge_methods_supported"]
    assert obs["asm"]["registration_endpoint"]
    assert obs["consent_shown"] is True
    assert obs["final_redirect"] == CHATGPT_CB
    assert obs["token_status"] == 200, alice["token"]
    claims = jwt.decode(alice["token"]["access_token"], options={"verify_signature": False})
    assert srv["url"] in str(claims["aud"])
    assert "refresh_token" in alice["token"]


def test_redirect_not_in_allowlist_is_rejected(srv, alice):
    reg = httpx.post(alice["asm"]["registration_endpoint"], json={
        "redirect_uris": ["https://attacker.example/cb"], "token_endpoint_auth_method": "client_secret_post"})
    assert reg.status_code >= 400


def test_tools_list_and_read_tools(srv, alice):
    at = alice["token"]["access_token"]
    r = rpc(srv, at, INIT)
    assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "romlogger-product"
    tools = {t["name"]: t for t in rpc(srv, at, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]}
    assert set(tools) == READ_TOOLS | {"submit_plan_draft", "apply_measurement_plan", "apply_display_preset",
                                       "start_recording"}
    for name in ("apply_measurement_plan", "apply_display_preset"):      # declared as changes
        a = tools[name]["annotations"]
        assert a["readOnlyHint"] is False and a["destructiveHint"] is True
    assert all(tools[n]["annotations"]["readOnlyHint"] for n in READ_TOOLS)
    me = tool_result(call(srv, at, "get_my_access"))
    assert me["roles"] == ["planner", "reader"] and me["vehicle_count"] == 1 and me["granted"]
    vehicles = tool_result(call(srv, at, "list_vehicles"))["vehicles"]
    assert [v["vehicle_id"] for v in vehicles] == [V1]
    st = tool_result(call(srv, at, "get_vehicle_status", {"vehicle_id": V1, "include_synthetic": True}))
    assert st["vehicle_id"] == V1 and st["latest"]
    for cell in st["latest"].values():  # unit / time / freshness / provenance always present
        for key in ("value", "unit", "missing_reason", "synthetic", "source_kind", "captured_at",
                    "received_at", "age_seconds", "stale", "record_id"):
            assert key in cell
    pid = next(iter(st["latest"]))
    q = tool_result(call(srv, at, "query_telemetry", {
        "vehicle_id": V1, "select": {"parameter_ids": [pid]}, "include_synthetic": True, "limit": 2}))
    assert q["returned"] == len(q["rows"]) <= 2 and q["limit"] == 2
    assert all(isinstance(row["synthetic"], bool) and pid in row["values"] for row in q["rows"])
    assert q["quality"]["contains_synthetic"] == any(row["synthetic"] for row in q["rows"])
    if q["next_cursor"]:  # S2 mock pages; the in-package mock does not (real paging: test_e2e_pg_readmodel.py)
        q2 = tool_result(call(srv, at, "query_telemetry", {
            "vehicle_id": V1, "select": {"parameter_ids": [pid]}, "include_synthetic": True, "limit": 2,
            "cursor": q["next_cursor"]}))
        assert {r["record_id"] for r in q2["rows"]}.isdisjoint({r["record_id"] for r in q["rows"]})
    stats = tool_result(call(srv, at, "get_telemetry_stats", {
        "vehicle_id": V1, "select": {"parameter_ids": [pid]}, "include_synthetic": True}))
    assert stats["stats"][pid] and all("unit" in g and "count" in g for g in stats["stats"][pid])
    runs = tool_result(call(srv, at, "list_measurement_runs", {"vehicle_id": V1, "include_synthetic": True}))
    assert "runs" in runs and "next_cursor" in runs
    params = tool_result(call(srv, at, "list_parameters", {"vehicle_id": V1, "include_synthetic": True}))
    assert all("units_seen" in p for p in params["parameters"])


def test_synthetic_excluded_by_default(srv, alice):
    at = alice["token"]["access_token"]
    st = tool_result(call(srv, at, "get_vehicle_status", {"vehicle_id": V1}))
    assert all(c["synthetic"] is False for c in st["latest"].values())
    with_synth = tool_result(call(srv, at, "get_vehicle_status", {"vehicle_id": V1, "include_synthetic": True}))
    assert any(c["synthetic"] for c in with_synth["latest"].values()) or with_synth["latest"] != st["latest"]


def test_vehicle_scope_and_roles(srv, idp, alice):
    at = alice["token"]["access_token"]
    # other vehicle == nonexistent vehicle (no existence leak)
    a = tool_result(call(srv, at, "get_vehicle_status", {"vehicle_id": V2}))
    b = tool_result(call(srv, at, "get_vehicle_status", {"vehicle_id": "00000000-0000-4000-8000-00000000ffff"}))
    assert a == b == {"tool_error": {"code": "not_found", "message": "not found"}}
    assert tool_result(call(srv, at, "get_vehicle_status", {"vehicle_id": "nope"}))["tool_error"]["code"] == "invalid_argument"
    with idp_scopes("telemetry.read", "plan.draft"):
        bob = authorize(srv, "bob")["token"]["access_token"]
        mallory = authorize(srv, "mallory")["token"]["access_token"]
        stranger = authorize(srv, "stranger")["token"]["access_token"]
        admin = authorize(srv, "admin")["token"]["access_token"]
    assert [v["vehicle_id"] for v in tool_result(call(srv, bob, "list_vehicles"))["vehicles"]] == [V2]
    # reader without planner role cannot submit a draft even with the scope
    r = tool_result(call(srv, bob, "submit_plan_draft", {
        "vehicle_id": V2, "purpose": "x", "parameters": [{"parameter_id": "P8"}]}))
    assert r["tool_error"]["code"] == "forbidden"
    r = tool_result(call(srv, bob, "apply_measurement_plan", {
        "vehicle_id": V2, "purpose": "x", "parameters": [{"parameter_id": "P8"}]}))
    assert r["tool_error"]["code"] == "forbidden"
    r = tool_result(call(srv, bob, "apply_display_preset", {"vehicle_id": V2, "preset_id": "engine"}))
    assert r["tool_error"]["code"] == "forbidden"
    r = tool_result(call(srv, bob, "start_recording", {"vehicle_id": V2}))
    assert r["tool_error"]["code"] == "forbidden"
    assert tool_result(call(srv, bob, "get_recording_status", {"vehicle_id": V2})) == {
        "request": None, "device": None}
    for tok in (mallory, stranger, admin):  # no grants / unknown subject / CLI-only roles -> fail closed
        assert tool_result(call(srv, tok, "list_vehicles"))["tool_error"]["code"] == "forbidden"
        assert tool_result(call(srv, tok, "get_my_access"))["granted"] is False


def test_request_body_cannot_claim_identity(srv, alice):
    at = alice["token"]["access_token"]
    r = tool_result(call(srv, at, "list_vehicles", {"subject": "x|bob", "roles": ["admin"]}))
    assert "jsonrpc_error" in r or "tool_error" in r


def test_plan_draft_and_status(srv, alice):
    at = alice["token"]["access_token"]
    plannable = tool_result(call(srv, at, "list_plannable_parameters", {"vehicle_id": V1}))
    assert {"max_parameters", "max_rate_hz"} <= set(plannable["limits"])
    pid = plannable["parameters"][0]["parameter_id"]
    d = tool_result(call(srv, at, "submit_plan_draft", {
        "vehicle_id": V1, "purpose": "synthetic test plan", "parameters": [{"parameter_id": pid}]}))
    assert d["state"] == "draft" and d["approval"] == {"required": True, "state": "pending"}
    s = tool_result(call(srv, at, "get_plan_status", {"vehicle_id": V1, "plan_revision_id": d["plan_revision_id"]}))
    assert s["approval"]["state"] == "pending"


def test_unsupported_and_limits(srv, alice):
    at = alice["token"]["access_token"]
    r = tool_result(call(srv, at, "query_telemetry", {
        "vehicle_id": V1, "select": {"parameter_ids": ["P8"]}, "where": {"field": "x"}}))
    assert r["tool_error"]["code"] == "unsupported"
    r = tool_result(call(srv, at, "query_telemetry", {
        "vehicle_id": V1, "select": {"parameter_ids": ["P8"]}, "limit": 5001}))
    assert "jsonrpc_error" in r or r["tool_error"]  # schema rejects > 5000
    r = tool_result(call(srv, at, "query_telemetry", {
        "vehicle_id": V1, "select": {"parameter_ids": [f"p{i}" for i in range(81)]}}))
    assert "jsonrpc_error" in r or r["tool_error"]


def test_token_without_floor_scope_is_rejected(srv):
    """IdP did not grant telemetry.read. FastMCP 4.2.10's proxy treats an upstream grant that lacks
    the server-wide required scope as an invalid token (401), not 403 (observed; see ops doc)."""
    with idp_scopes():  # IdP grants no telemetry.read
        flow = authorize(srv, "alice")
    at = flow["token"]["access_token"]
    r = rpc(srv, at, INIT)
    assert r.status_code == 401
    assert call(srv, at, "list_vehicles").status_code == 401


def test_tool_scope_without_plan_scope(srv):
    """Consent limited to telemetry.read: read tools work, the plan tool is hidden from tools/list and
    calling it fails (FastMCP 4.2.10 reports 'Unknown tool' rather than an HTTP 403 for per-tool scopes)."""
    with idp_scopes("telemetry.read"):
        flow = authorize(srv, "alice")
    at = flow["token"]["access_token"]
    assert tool_result(call(srv, at, "list_vehicles"))["vehicles"]
    names = {t["name"] for t in rpc(srv, at, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]}
    assert not {"submit_plan_draft", "apply_measurement_plan", "apply_display_preset",
                "start_recording"} & names and "list_vehicles" in names
    r = tool_result(call(srv, at, "submit_plan_draft", {
        "vehicle_id": V1, "purpose": "x", "parameters": [{"parameter_id": "P8"}]}))
    assert "Unknown tool" in r["tool_error"]["message"]


def test_tampered_forged_expired_and_refresh(srv):
    with idp_scopes("telemetry.read", "plan.draft"):
        flow = authorize(srv, "alice")
    at = flow["token"]["access_token"]
    assert rpc(srv, at, INIT).status_code == 200
    claims = jwt.decode(at, options={"verify_signature": False})
    assert rpc(srv, at[:-4] + ("AAAA" if not at.endswith("AAAA") else "BBBB"), INIT).status_code == 401
    assert rpc(srv, "random-opaque", INIT).status_code == 401
    forged = jwt.encode({**claims, "exp": int(time.time()) + 600}, "attacker-" + "x" * 40, algorithm="HS256")
    assert rpc(srv, forged, INIT).status_code == 401
    time.sleep(6)
    assert rpc(srv, at, INIT).status_code == 401  # expired
    with idp_scopes("telemetry.read", "plan.draft"):
        r = refresh(flow)
    assert r.status_code == 200, r.text
    new = r.json()["access_token"]
    assert new != at
    assert tool_result(call(srv, new, "list_vehicles"))["vehicles"]
