"""Step B end-to-end on real PostgreSQL 16: synthetic device ingest (real product API, device Bearer)
-> S2 read model (``product_v1.read_model``) -> authenticated product MCP (mock OIDC IdP).

All data is fabricated; coordinates are open-ocean points near 0N 0E.
"""
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest

from conftest import authorize, base_env, call, free_port, idp_scopes, rpc, running, tool_result

DB = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="DATABASE_URL not set")
ROOT = "/api/agent/v1"


@pytest.fixture(scope="module")
def seeded(idp):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from product_mcp import admin as admin_mod
    from product_v1 import api, store

    store_ok = True
    try:
        store.require_schema()
    except RuntimeError:
        store_ok = False  # child branch: store.SCHEMA_VERSION may lag the 0007 head
    if not store_ok:
        pytest.skip("store.SCHEMA_VERSION does not match head")
    vids = []
    with TestClient(api.app) as client:
        for n in (1, 2):
            vid, dev = uuid4(), uuid4()
            token = "ci_mcp_" + uuid4().hex + uuid4().hex
            with psycopg.connect(DB, autocommit=True) as db:
                db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                           (vid, f"Synthetic vehicle MCP {n}"))
                db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                           (dev, vid, hashlib.sha256(token.encode()).hexdigest()))
            h = {"Authorization": "Bearer " + token}
            prof = str(uuid4())
            r = client.put(f"{ROOT}/profile-revisions/{prof}", headers=h, json={
                "protocol_version": 1, "device_id": str(dev), "vehicle_id": str(vid), "profile_revision_id": prof,
                "logger_definition_fingerprint": "ci-mcp",
                "parameters": [{"parameter_id": "P8", "name": "Engine speed", "unit": "rpm"},
                               {"parameter_id": "P2", "name": "Coolant", "unit": "C"}]})
            assert r.status_code == 201, r.text
            now = datetime.now(UTC).replace(microsecond=0)
            run, seg = str(uuid4()), str(uuid4())
            recs = [{"kind": "observation", "record_id": str(uuid4()), "segment_id": seg, "sequence": i,
                     "captured_at": (now - timedelta(seconds=30 - i)).isoformat().replace("+00:00", "Z"),
                     "source_kind": "ecu", "profile_revision_id": prof,
                     "values": [{"parameter_id": "P8", "value": 1000.0 + i}, {"parameter_id": "P2", "value": 80.0}]}
                    for i in range(25)]
            r = client.post(f"{ROOT}/telemetry/batches", headers=h, json={
                "protocol_version": 1, "batch_id": str(uuid4()), "device_id": str(dev), "vehicle_id": str(vid),
                "run_id": run, "records": recs})
            assert r.status_code == 200, r.text
            vids.append(str(vid))
    subject = f"{idp}|e2e-" + uuid4().hex[:8]
    ns = lambda **kw: type("A", (), {"subject": subject, "role": None, "vehicle": None, "label": None,  # noqa: E731
                                     "actor": "pytest", **kw})
    admin_mod.run(ns(cmd="add-subject"), DB)
    admin_mod.run(ns(cmd="grant-role", role="reader"), DB)
    admin_mod.run(ns(cmd="grant-vehicle", vehicle=vids[0]), DB)
    return {"subject": subject, "sub": subject.split("|", 1)[1], "mine": vids[0], "other": vids[1]}


@pytest.fixture(scope="module")
def srv(idp, seeded, tmp_path_factory):
    os.environ.setdefault("READ_CURSOR_SECRET", "ci-only-read-cursor-secret-0123456789abcdef")
    port = free_port()
    env = base_env(idp, port, tmp_path_factory.mktemp("s"), MCP_BACKEND="product", MCP_GRANTS="db",
                   DATABASE_URL=DB)
    with running(env, port) as s, idp_scopes("telemetry.read"):
        s["at"] = authorize(s, seeded["sub"])["token"]["access_token"]
        yield s


def test_read_tools_registered(srv):
    tools = {t["name"] for t in rpc(srv, srv["at"], {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]}
    assert {"list_vehicles", "get_vehicle_status", "list_parameters", "list_measurement_runs",
            "query_telemetry", "get_telemetry_stats", "check_drive", "get_drive_report", "find_moments"} <= tools


def test_status_paging_stats_on_real_pg(srv, seeded):
    at, v = srv["at"], seeded["mine"]
    assert [x["vehicle_id"] for x in tool_result(call(srv, at, "list_vehicles"))["vehicles"]] == [v]
    st = tool_result(call(srv, at, "get_vehicle_status", {"vehicle_id": v, "parameter_ids": ["P8", "P2"],
                                                          "window_seconds": 3600, "stale_after_seconds": 3600}))
    assert st["latest"]["P8"]["value"] == 1024.0 and st["latest"]["P8"]["unit"] == "rpm"
    assert st["latest"]["P8"]["synthetic"] is False and st["latest"]["P8"]["stale"] is False
    assert st["window_stats"]["P8"]["count"] == 25
    seen, cursor, pages = [], None, 0
    while True:
        args = {"vehicle_id": v, "select": {"parameter_ids": ["P8"]}, "limit": 10}
        if cursor:
            args["cursor"] = cursor
        page = tool_result(call(srv, at, "query_telemetry", args))
        seen += [r["values"]["P8"]["value"] for r in page["rows"]]
        pages += 1
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert pages == 3 and seen == [1000.0 + i for i in range(25)]
    stats = tool_result(call(srv, at, "get_telemetry_stats", {"vehicle_id": v, "select": {"parameter_ids": ["P8"]}}))
    g = stats["stats"]["P8"][0]
    assert (g["unit"], g["count"], g["min"], g["max"]) == ("rpm", 25, 1000.0, 1024.0)
    runs = tool_result(call(srv, at, "list_measurement_runs", {"vehicle_id": v}))
    assert runs["runs"][0]["observation_count"] == 25
    report = tool_result(call(srv, at, "get_drive_report", {"vehicle_id": v}))
    p8 = next(p for p in report["parameters"] if p["parameter_id"] == "P8")
    assert (p8["count"], p8["min"], p8["max"]) == (25, 1000, 1024) and p8["series"]["mean"]
    found = tool_result(call(srv, at, "find_moments", {
        "vehicle_id": v, "conditions": [{"parameter_id": "P8", "op": ">=", "value": 1020}],
        "context_parameter_ids": ["P2"], "run_ids": [runs["runs"][0]["run_id"]],
        "from": runs["runs"][0]["first_captured_at"]}))
    assert sum(m["records"] for m in found["moments"]) == 5 and found["moments"][0]["values"]["P2"]


def test_denials_on_real_pg(srv, seeded):
    at = srv["at"]
    r = tool_result(call(srv, at, "query_telemetry", {"vehicle_id": seeded["other"], "select": {"parameter_ids": ["P8"]}}))
    assert r["tool_error"]["code"] == "not_found"
    r = tool_result(call(srv, at, "query_telemetry", {
        "vehicle_id": seeded["mine"], "select": {"parameter_ids": ["P8"]},
        "scope": {"from": "2026-01-01T00:00:00Z", "to": "2026-02-01T00:00:00Z"}}))
    assert r["tool_error"]["code"] == "limit_exceeded"
    page = tool_result(call(srv, at, "query_telemetry", {"vehicle_id": seeded["mine"],
                                                         "select": {"parameter_ids": ["P8"]}, "limit": 5}))
    bad = page["next_cursor"][:-3] + ("AAA" if not page["next_cursor"].endswith("AAA") else "BBB")
    r = tool_result(call(srv, at, "query_telemetry", {"vehicle_id": seeded["mine"],
                                                      "select": {"parameter_ids": ["P8"]}, "limit": 5, "cursor": bad}))
    assert r["tool_error"]["code"] == "invalid_cursor"
    # cursor bound to the query: reuse with different select is rejected
    r = tool_result(call(srv, at, "query_telemetry", {"vehicle_id": seeded["mine"],
                                                      "select": {"parameter_ids": ["P2"]}, "limit": 5,
                                                      "cursor": page["next_cursor"]}))
    assert r["tool_error"]["code"] == "invalid_cursor"
    assert json.dumps(r).find("SELECT") < 0


def test_plan_draft_through_real_service(srv, seeded):
    """planner role + plan.draft scope -> real product_v1.measurement draft; never approved by MCP."""
    from product_mcp import admin as admin_mod
    ns = type("A", (), {"subject": seeded["subject"], "role": "planner", "vehicle": None, "label": None,
                        "actor": "pytest", "cmd": "grant-role"})
    at = srv["at"]  # token consented to telemetry.read only -> plan tool hidden
    tools = {t["name"] for t in rpc(srv, at, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]}
    assert "submit_plan_draft" not in tools and "get_plan_status" in tools
    admin_mod.run(ns, DB)
    with idp_scopes("telemetry.read", "plan.draft"):
        at = authorize(srv, seeded["sub"])["token"]["access_token"]
    v = seeded["mine"]
    plannable = tool_result(call(srv, at, "list_plannable_parameters", {"vehicle_id": v}))
    pids = [p["parameter_id"] for p in plannable["parameters"]] or ["P8"]
    d = tool_result(call(srv, at, "submit_plan_draft", {
        "vehicle_id": v, "purpose": "synthetic MCP E2E draft", "parameters": [{"parameter_id": pids[0]}]}))
    assert "tool_error" not in d, d
    assert d["state"] == "draft" and d["approval"]["state"] == "pending"
    s = tool_result(call(srv, at, "get_plan_status", {"vehicle_id": v, "plan_revision_id": d["plan_revision_id"]}))
    assert s["approval"]["state"] == "pending" and s["commands"] == []
    other = tool_result(call(srv, at, "get_plan_status", {"vehicle_id": seeded["other"],
                                                          "plan_revision_id": d["plan_revision_id"]}))
    assert other["tool_error"]["code"] == "not_found"
