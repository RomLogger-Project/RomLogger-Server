"""S4-final (#72): synthetic client → ingest → approval CLI → simulated delivery →
authenticated product MCP (mock OIDC IdP) on a disposable PostgreSQL 16 at head.

Reuses the S3-B harness (tests/product_mcp/conftest.py: base_env / running /
authorize / idp_scopes / oidc-provider-mock). It emulates the ChatGPT connector
OAuth flow against the real FastMCP proxy; it is NOT ChatGPT or Entra (that gate
stays BLOCKED on human setup). Needs product_mcp/requirements-dev.txt.

Also measures the real MCP response size: the tool result is sent both as
``structuredContent`` and as JSON text in ``content`` (MCP spec), so the HTTP body
is about twice the ``MCP_MAX_RESPONSE_BYTES`` check, which only sizes the result
dict once. Results go to ``$ACCEPTANCE_EVIDENCE_DIR/mcp_response_bytes.json``.
"""
from __future__ import annotations

import importlib.util
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from acc_helpers import provision
from synthetic_client import FAKE_LAT, SyntheticAgent

REPO = Path(__file__).resolve().parents[2]
REQUIRED = os.environ.get("ACCEPTANCE_REQUIRED") == "1"
if importlib.util.find_spec("fastmcp") is None:
    if REQUIRED:
        raise RuntimeError("ACCEPTANCE_REQUIRED=1 needs product_mcp/requirements-dev.txt (fastmcp)")
    pytest.skip("NOT RUN (S4-final): fastmcp not installed (product_mcp/requirements-dev.txt)",
                allow_module_level=True)

_spec = importlib.util.spec_from_file_location("product_mcp_harness",
                                               REPO / "tests" / "product_mcp" / "conftest.py")
H = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(H)

from test_acceptance_s4_final import cli  # noqa: E402

CURSOR_SECRET = "acceptance-only-read-cursor-secret-0123456789abcdef"


@pytest.fixture(scope="module")
def idp():
    with H.run_server_in_thread() as srv:
        yield f"http://localhost:{srv.server_port}"


def grant(url: str, subject: str, *cmds: tuple[str, dict]) -> None:
    from product_mcp import admin as admin_mod

    for cmd, extra in cmds:
        args = type("A", (), {"subject": subject, "role": None, "vehicle": None, "label": None,
                              "actor": "acceptance", "cmd": cmd, **extra})
        admin_mod.run(args, url)


@pytest.fixture
def stack(head_db, idp, use_db, monkeypatch, tmp_path):
    """Disposable DB at head + product MCP (product backend, DB grants) on loopback."""
    use_db(head_db)
    monkeypatch.setenv("READ_CURSOR_SECRET", CURSOR_SECRET)
    servers = []

    def start(**extra):
        port = H.free_port()
        env = H.base_env(idp, port, tmp_path / f"store{port}", MCP_BACKEND="product",
                         MCP_GRANTS="db", DATABASE_URL=head_db, **extra)
        ctx = H.running(env, port)
        srv = ctx.__enter__()
        servers.append(ctx)
        return srv

    yield {"url": head_db, "start": start}
    for ctx in reversed(servers):
        ctx.__exit__(None, None, None)


def recent_agent(client, ident) -> SyntheticAgent:
    agent = SyntheticAgent(client, ident["device_id"], ident["vehicle_id"], ident["token"])
    assert all(v == 201 for v in agent.register_profiles().values())
    assert agent.register_capabilities().status_code == 201
    return agent


def test_s4_final_end_to_end_through_mcp(stack, api, monkeypatch, caplog):
    caplog.set_level("DEBUG")
    url = stack["url"]
    a, b = provision(url, "A"), provision(url, "B")
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=90)

    # 1) synthetic device: capabilities + ECU/GNSS/IMU raw records + ACK (+ lost-ACK replay)
    with api(url) as client:
        agent = recent_agent(client, a)
        ecu = agent.ecu_records(25, start=start)          # P8 = 800..3200 rpm
        extra = agent.gnss_records(3, start=start) + agent.imu_records(4, start=start)
        assert agent.send(ecu[:15]).status_code == 200
        assert agent.send(ecu[15:] + extra).status_code == 200
        assert agent.send(ecu[:15]).json()["duplicate_count"] == 15
        other = recent_agent(client, b)
        assert other.send(other.ecu_records(3, start=start)).status_code == 200

    # 2) MCP subject: reader+planner on vehicle A only (server-side grants, not token claims)
    srv = stack["start"]()
    sub = "acc-" + uuid4().hex[:8]
    subject = f"{srv['idp'].split('/.well-known')[0]}|{sub}"
    grant(url, subject, ("add-subject", {}), ("grant-role", {"role": "reader"}),
          ("grant-role", {"role": "planner"}), ("grant-vehicle", {"vehicle": a["vehicle_id"]}))
    with H.idp_scopes("telemetry.read", "plan.draft"):
        at = H.authorize(srv, sub)["token"]["access_token"]
    call = lambda name, args=None: H.tool_result(H.call(srv, at, name, args))  # noqa: E731
    V = a["vehicle_id"]

    assert [v["vehicle_id"] for v in call("list_vehicles")["vehicles"]] == [V]
    st = call("get_vehicle_status", {"vehicle_id": V, "parameter_ids": ["P8", "gnss.latitude"],
                                     "window_seconds": 3600, "include_synthetic": True,
                                     "stale_after_seconds": 3600})
    assert st["latest"]["P8"]["value"] == 800.0 + 100 * 24 and st["latest"]["P8"]["synthetic"]
    assert st["window_stats"]["P8"]["count"] == 25
    # an authorised reader gets the (fake) position; it must still never be logged (step 5)
    assert st["latest"]["gnss.latitude"]["value"] == FAKE_LAT
    assert st["latest"]["gnss.latitude"]["sensor_kind"] == "gnss"
    hidden = call("get_vehicle_status", {"vehicle_id": V, "parameter_ids": ["P8"]})
    assert hidden["latest"].get("P8", {}).get("value") is None, "synthetic shown by default"

    seen, cursor, pages = [], None, 0
    while True:
        args = {"vehicle_id": V, "select": {"parameter_ids": ["P8"]}, "include_synthetic": True,
                "scope": {"run_ids": [agent.run_id]}, "limit": 10}
        if cursor:
            args["cursor"] = cursor
        page = call("query_telemetry", args)
        assert "tool_error" not in page, page
        seen += [r["values"]["P8"]["value"] for r in page["rows"]]
        pages, cursor = pages + 1, page["next_cursor"]
        if not cursor:
            break
    assert pages == 3 and seen == [800.0 + 100 * i for i in range(25)]
    stats = call("get_telemetry_stats", {"vehicle_id": V, "select": {"parameter_ids": ["P8"]},
                                         "scope": {"run_ids": [agent.run_id]},
                                         "include_synthetic": True})
    (g,) = stats["stats"]["P8"]
    assert (g["unit"], g["count"], g["min"], g["max"]) == ("rpm", 25, 800.0, 3200.0)

    # 3) MCP draft → human CLI approval → simulated delivery → reports → quality via MCP
    draft = call("submit_plan_draft", {"vehicle_id": V, "purpose": "synthetic S4-final",
                                       "parameters": [{"parameter_id": "P8"}]})
    assert draft["state"] == "draft" and draft["approval"]["state"] == "pending", draft
    plan = draft["plan_revision_id"]
    rc, shown = cli("show", "--plan-revision-id", plan)
    assert rc == 0
    assert cli("approve", "--plan-revision-id", plan, "--confirm-hash", shown["confirm_hash"])[0] == 0
    assert cli("simulated-device", "--device-id", a["device_id"], "--on")[0] == 0
    rc, issued = cli("issue", "--plan-revision-id", plan, "--device-id", a["device_id"])
    assert rc == 0, issued
    monkeypatch.setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
    monkeypatch.setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
    with api(url) as client:
        dev = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"], seed=agent.seed)
        dev.profiles, dev._seq = dict(agent.profiles), agent._seq
        assert dev.send(dev.ecu_records(1)).status_code == 200     # a plan waits for ECU values
        assert dev.reconcile().status_code == 200
        lease = dev.claim().json()
        assert lease["status"] == "leased" and lease["command"]["command_id"] == issued["command_id"]
        for state in ("received", "applying"):
            assert dev.report(issued["command_id"], state).status_code == 200
        assert dev.report(issued["command_id"], "applied_unverified",
                          observed_profile_revision_id=dev.profiles["ecu"]).status_code == 200
        # Pre-apply data resent late never counts (PR #88 review P1); post-apply capture does.
        assert dev.send(dev.ecu_records(2, start=start + timedelta(seconds=60))).status_code == 200
        pre = call("get_plan_status", {"vehicle_id": V, "plan_revision_id": plan})
        assert pre["commands"][0]["stages"]["quality"]["state"] == "awaiting_observations"
        after = datetime.now(timezone.utc) + timedelta(seconds=1)
        assert dev.send(dev.ecu_records(2, start=after)).status_code == 200
    status = call("get_plan_status", {"vehicle_id": V, "plan_revision_id": plan})
    stages = status["commands"][0]["stages"]
    assert (status["approval"]["state"], stages["delivery"], stages["application"],
            stages["quality"]["state"]) == ("approved", "delivered", "applied_unverified", "observed")

    assert status["approval"]["basis"] == "manual"

    # 3b) M3.1 #154: one MCP call, no approval or issue step -> the same delivery and result
    r = call("apply_measurement_plan", {"vehicle_id": V, "purpose": "synthetic direct change",
                                        "parameters": [{"parameter_id": "P8", "rate_hz": 10}],
                                        "device_id": str(uuid4())})
    assert (r["accepted"], r["reason"]) == (False, "device_not_permitted")
    listed = call("list_plannable_parameters", {"vehicle_id": V, "sensor_kind": "ecu"})   # S11: sent over HTTP
    assert listed["capability_snapshot_id"] and "P8" in {p["parameter_id"] for p in listed["parameters"]}
    r = call("apply_measurement_plan", {"vehicle_id": V, "purpose": "synthetic direct change",
                                        "parameters": [{"parameter_id": "P8", "rate_hz": 5}]})
    assert (r["accepted"], r["state"], r["applied"]) == (True, "queued", False), r
    direct = {"vehicle_id": V, "plan_revision_id": r["plan_revision_id"]}
    assert call("get_plan_status", direct)["outcome"] == "waiting_for_device"
    with api(url) as client:
        seq = dev._seq
        dev = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"], seed=agent.seed)
        dev.profiles, dev._seq = dict(agent.profiles), seq
        assert dev.report(issued["command_id"], "verified",
                          observed_profile_revision_id=dev.profiles["ecu"]).status_code == 200
        assert dev.send(dev.ecu_records(1)).status_code == 200     # a plan waits for ECU values
        assert dev.reconcile("acceptance-rev-2").status_code == 200
        lease = dev.claim(revision="acceptance-rev-2").json()
        assert lease["command"]["command_id"] == r["command_id"], lease
        for state in ("received", "applying"):
            assert dev.report(r["command_id"], state).status_code == 200
        assert dev.report(r["command_id"], "applied_unverified",
                          observed_profile_revision_id=dev.profiles["ecu"]).status_code == 200
        assert call("get_plan_status", direct)["outcome"] == "applied_not_observed"
        after = datetime.now(timezone.utc) + timedelta(seconds=1)
        assert dev.send(dev.ecu_records(2, start=after)).status_code == 200
    done = call("get_plan_status", direct)
    assert (done["outcome"], done["approval"]["basis"]) == ("observed_synthetic", "direct_request")

    # 3c) S12 #94: MCP display request -> device pull -> held -> applied, readable through MCP
    r = call("apply_display_preset", {"vehicle_id": V, "widgets": [{"parameterId": "ecu.boost", "scale": 2}]})
    assert "accepted" not in r, r                          # unknown key: refused by the tool schema
    r = call("apply_display_preset", {"vehicle_id": V, "name": "synthetic", "widgets": [
        {"parameterId": "ecu.boost"}, {"parameterId": "P8", "label": "RPM", "min": 0, "max": 8000}]})
    assert (r["accepted"], r["state"], r["applied"]) == (True, "queued", False), r
    shown = {"vehicle_id": V, "display_request_id": r["display_request_id"]}
    with api(url) as client:
        base = {"protocol_version": 1, "device_id": a["device_id"], "vehicle_id": V}
        h = {"Authorization": "Bearer " + a["token"]}
        d = client.post("/api/agent/v1/display/claim", headers=h, json=base).json()["display"]
        assert d["preset"] == r["preset"]
        for state, extra in (("held", {"result_reason": "stop_state_unknown"}),
                             ("applied", {"displayed_preset_id": "custom", "displayed_preset_version": 1})):
            assert client.post(f"/api/agent/v1/display/{d['display_request_id']}/reports", headers=h, json={
                **base, "display_request_id": d["display_request_id"], "report_id": str(uuid4()), "state": state,
                "reported_at": datetime.now(timezone.utc).isoformat(), **extra}).status_code == 200
            assert call("get_display_status", shown)["request"]["outcome"] == state

    # 3d) recording start: MCP request -> device pull -> started with data, readable through MCP
    r = call("start_recording", {"vehicle_id": V})
    assert (r["accepted"], r["started"], r["state"]) == (True, False, "queued"), r
    asked = {"vehicle_id": V, "recording_request_id": r["recording_request_id"]}
    assert call("get_recording_status", asked)["request"]["outcome"] == "waiting_for_device"
    with api(url) as client:
        d = client.post("/api/agent/v1/recording/claim", headers=h, json=base).json()["recording"]
        assert client.post(f"/api/agent/v1/recording/{d['recording_request_id']}/reports", headers=h, json={
            **base, "recording_request_id": d["recording_request_id"], "report_id": str(uuid4()),
            "state": "started", "run_id": dev.run_id,
            "reported_at": datetime.now(timezone.utc).isoformat()}).status_code == 200
    q = call("get_recording_status", asked)["request"]
    assert (q["outcome"], q["data_received"]) == ("started", True)

    # 4) denials: other vehicle, unauthenticated, grant revocation (same token), disabled subject
    for tool, args in (("get_vehicle_status", {"vehicle_id": b["vehicle_id"], "parameter_ids": ["P8"]}),
                       ("query_telemetry", {"vehicle_id": b["vehicle_id"],
                                            "select": {"parameter_ids": ["P8"]}}),
                       ("get_plan_status", {"vehicle_id": b["vehicle_id"], "plan_revision_id": plan})):
        assert call(tool, args)["tool_error"]["code"] == "not_found"
    assert H.rpc(srv, None, H.INIT).status_code == 401
    assert H.rpc(srv, "not-a-token", H.INIT).status_code == 401
    grant(url, subject, ("revoke-vehicle", {"vehicle": V}))
    assert call("get_vehicle_status", {"vehicle_id": V})["tool_error"]["code"] == "not_found"
    assert call("list_vehicles")["vehicles"] == []
    grant(url, subject, ("grant-vehicle", {"vehicle": V}), ("disable", {}))
    denied = call("list_vehicles")
    assert denied.get("vehicles", []) == [] or "tool_error" in denied

    # 5) location values and tokens never reach the logs
    text = caplog.text
    for secret in (str(FAKE_LAT), at, a["token"]):
        assert secret not in text, "location value or token leaked into logs"


def test_expired_access_token_is_rejected(stack):
    srv = stack["start"](MCP_ACCESS_TOKEN_TTL="2")
    sub = "acc-exp-" + uuid4().hex[:6]
    subject = f"{srv['idp'].split('/.well-known')[0]}|{sub}"
    grant(stack["url"], subject, ("add-subject", {}), ("grant-role", {"role": "reader"}))
    with H.idp_scopes("telemetry.read"):
        at = H.authorize(srv, sub)["token"]["access_token"]
    assert H.rpc(srv, at, H.INIT).status_code == 200
    time.sleep(3.5)
    assert H.rpc(srv, at, H.INIT).status_code == 401


def _seed_wide(url, api, n_records=1500, n_params=20):
    ident = provision(url, "wide")
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    with api(url) as client:
        agent = SyntheticAgent(client, ident["device_id"], ident["vehicle_id"], ident["token"])
        pids = [f"P{100 + i}" for i in range(n_params)]
        body = agent.envelope(profile_revision_id=str(uuid4()),
                              logger_definition_fingerprint="acceptance-wide",
                              parameters=[{"parameter_id": p, "name": f"Synthetic {p}",
                                           "unit": "unit"} for p in pids])
        assert agent.call("PUT", "/profile-revisions/" + body["profile_revision_id"],
                          body).status_code == 201
        agent.profiles["ecu"] = body["profile_revision_id"]
        recs = [agent._obs("ecu", start + timedelta(milliseconds=200 * i),
                           {p: 1000.0 + i + j / 7 for j, p in enumerate(pids)})
                for i in range(n_records)]
        for i in range(0, len(recs), 100):  # wire v1: at most 128 records per batch
            assert agent.send(recs[i:i + 100]).status_code == 200
    return ident, agent, pids


def _sizes(resp) -> dict:
    raw = resp.content
    text = raw.decode()
    if text.startswith("event:") or "\ndata:" in text or text.startswith("data:"):
        text = "".join(line[5:].strip() for line in text.splitlines() if line.startswith("data:"))
    body = json.loads(text)
    result = body["result"]
    structured = result.get("structuredContent")
    content_text = "".join(c.get("text", "") for c in result.get("content", []))
    return {"http_body_bytes": len(raw),
            "structured_compact_bytes": len(json.dumps(structured, ensure_ascii=False,
                                                       separators=(",", ":")).encode())
            if structured is not None else 0,
            "content_text_bytes": len(content_text.encode()),
            "is_error": bool(result.get("isError")),
            "rows": len(structured["rows"]) if structured and "rows" in structured else None,
            "next_cursor": bool(structured and structured.get("next_cursor"))}


def test_mcp_response_bytes_and_page_budget(stack, api):
    """Largest read-model page (≈1 MiB budget) must pass the MCP cap; record wire size."""
    url = stack["url"]
    ident, agent, pids = _seed_wide(url, api)
    results = {}
    for cap in (None, "262144"):
        extra = {} if cap is None else {"MCP_MAX_RESPONSE_BYTES": cap}
        srv = stack["start"](**extra)
        sub = "acc-bytes-" + uuid4().hex[:6]
        subject = f"{srv['idp'].split('/.well-known')[0]}|{sub}"
        grant(url, subject, ("add-subject", {}), ("grant-role", {"role": "reader"}),
              ("grant-vehicle", {"vehicle": ident["vehicle_id"]}))
        with H.idp_scopes("telemetry.read"):
            at = H.authorize(srv, sub)["token"]["access_token"]
        args = {"vehicle_id": ident["vehicle_id"], "select": {"parameter_ids": pids},
                "include_synthetic": True, "scope": {"run_ids": [agent.run_id]}, "limit": 5000}
        resp = H.call(srv, at, "query_telemetry", args)
        assert resp.status_code == 200
        size = _sizes(resp)
        if not size["is_error"]:
            # follow every page: rows are complete and each page stays within the cap
            total, cursor, page_sizes = size["rows"], None, [size["http_body_bytes"]]
            body = H.tool_result(resp)
            cursor = body["next_cursor"]
            while cursor:
                nxt = H.call(srv, at, "query_telemetry", {**args, "cursor": cursor})
                s = _sizes(nxt)
                assert not s["is_error"], H.tool_result(nxt)
                page_sizes.append(s["http_body_bytes"])
                total += s["rows"]
                cursor = H.tool_result(nxt)["next_cursor"]
            size.update(total_rows=total, pages=len(page_sizes), max_http_body=max(page_sizes))
        else:
            size["tool_error"] = H.tool_result(resp)["tool_error"]["code"]
        results["default_1MiB" if cap is None else f"cap_{cap}"] = size

    default = results["default_1MiB"]
    assert not default["is_error"], "a full read-model page must not hit the default MCP cap"
    assert default["total_rows"] == 1500 and default["pages"] >= 2
    assert default["structured_compact_bytes"] <= 1024 * 1024
    results["note"] = ("MCP_MAX_RESPONSE_BYTES sizes the result dict once; the HTTP body carries "
                       "it twice (structuredContent + content text)")
    results["cap_262144_expected"] = ("limit_exceeded: read model pages up to ~1 MiB; with a "
                                      "smaller MCP cap clients must lower `limit`")
    out = os.environ.get("ACCEPTANCE_EVIDENCE_DIR")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        Path(out, "mcp_response_bytes.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
    assert results["cap_262144"].get("tool_error") == "limit_exceeded"
