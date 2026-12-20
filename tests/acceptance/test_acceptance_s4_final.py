"""S4-final hooks: read model (S2), plan service (S3-C) and product MCP (S3-B).

Written against the shared contract (docs/interfaces/server_s2_s4_shared_contracts.md
§3/§4, v0.2) BEFORE those modules are integrated. Each check skips with an explicit
"NOT RUN (S4-final)" reason while its module is absent and turns on by itself once
the integration branch contains it. A skip here is never a PASS.

Data: the synthetic client's own records, so every read passes
``include_synthetic=True`` (synthetic rows are excluded by default).
"""
from __future__ import annotations

import importlib
import os
from uuid import UUID

import pytest

from acc_helpers import provision
from synthetic_client import SyntheticAgent, run_scenario


def module_or_skip(name: str, *attrs: str):
    try:
        mod = importlib.import_module(name)
    except ImportError:
        pytest.skip(f"NOT RUN (S4-final): {name} is not integrated yet")
    missing = [a for a in attrs if not hasattr(mod, a)]
    if missing:
        pytest.skip(f"NOT RUN (S4-final): {name} lacks {missing}")
    return mod


@pytest.fixture
def populated(head_db, api, use_db):
    a, b = provision(head_db, "A"), provision(head_db, "B")
    with api(head_db) as client:
        agent = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"])
        assert run_scenario(agent, batches=3, per_batch=5)["ok"]
    use_db(head_db)
    return {"url": head_db, "a": a, "b": b, "agent": agent}


def principal(roles, *vehicles):
    from product_v1.principal import Principal

    return Principal(subject="acceptance|synthetic", roles=frozenset(roles),
                     vehicle_ids=frozenset(UUID(v) for v in vehicles))


def test_read_model_latest_stats_and_search(populated):
    rm = module_or_skip("product_v1.read_model", "list_vehicles", "get_vehicle_status",
                        "query_telemetry", "get_telemetry_stats", "ReadError")
    a, b, agent = populated["a"], populated["b"], populated["agent"]
    reader = principal({"reader"}, a["vehicle_id"])

    vehicles = rm.list_vehicles(reader)["vehicles"]
    assert [v["vehicle_id"] for v in vehicles] == [a["vehicle_id"]]

    status = rm.get_vehicle_status(reader, vehicle_id=a["vehicle_id"], parameter_ids=["P8"],
                                   include_synthetic=True)
    latest = status["latest"]["P8"]
    assert latest["value"] == 1200.0 and latest["unit"] == "rpm"
    assert latest["synthetic"] is True and latest["sensor_kind"] == "ecu"
    hidden = rm.get_vehicle_status(reader, vehicle_id=a["vehicle_id"], parameter_ids=["P8"])
    assert hidden["latest"].get("P8", {}).get("value") is None, "synthetic leaked by default"

    rows = rm.query_telemetry(reader, vehicle_id=a["vehicle_id"],
                              scope={"run_ids": [agent.run_id]},
                              select={"parameter_ids": ["P8"]}, include_synthetic=True)
    assert rows["returned"] == 15 and all(r["synthetic"] for r in rows["rows"])
    stats = rm.get_telemetry_stats(reader, vehicle_id=a["vehicle_id"],
                                   scope={"run_ids": [agent.run_id]},
                                   select={"parameter_ids": ["P8"]}, include_synthetic=True)
    (group,) = stats["stats"]["P8"]
    assert (group["count"], group["min"], group["max"], group["unit"]) == (15, 800.0, 1200.0, "rpm")

    for who, vehicle in ((reader, b["vehicle_id"]),
                         (principal({"reader"}), a["vehicle_id"])):
        with pytest.raises(rm.ReadError) as err:
            rm.get_vehicle_status(who, vehicle_id=vehicle, parameter_ids=["P8"])
        assert err.value.code == "not_found"
    with pytest.raises(rm.ReadError) as err:
        rm.get_vehicle_status(principal({"planner"}, a["vehicle_id"]),
                              vehicle_id=a["vehicle_id"], parameter_ids=["P8"])
    assert err.value.code == "forbidden"


def test_plan_draft_needs_explicit_approval_before_delivery(populated, api, monkeypatch):
    ms = module_or_skip("product_v1.measurement", "list_plannable_parameters",
                        "create_plan_draft", "get_plan_status", "PlanError")
    a = populated["a"]
    planner = principal({"reader", "planner"}, a["vehicle_id"])

    plannable = ms.list_plannable_parameters(planner, vehicle_id=a["vehicle_id"], sensor_kind=None)
    verified = {p["parameter_id"]: p["verified"] for p in plannable["parameters"]}
    assert verified.get("P8") is True and verified.get("P9") is False

    draft = ms.create_plan_draft(planner, vehicle_id=a["vehicle_id"],
                                 purpose="synthetic acceptance",
                                 parameters=[{"parameter_id": "P8", "rate_hz": None}],
                                 base_plan_revision_id=None, expires_in_seconds=600)
    assert draft["state"] == "draft" and draft["approval"]["state"] == "pending"
    status = ms.get_plan_status(planner, vehicle_id=a["vehicle_id"],
                                plan_revision_id=draft["plan_revision_id"])
    assert status["approval"]["state"] == "pending" and status["commands"] == []
    with pytest.raises(ms.PlanError) as err:
        ms.create_plan_draft(principal({"reader"}, a["vehicle_id"]), vehicle_id=a["vehicle_id"],
                             purpose="x", parameters=[{"parameter_id": "P8", "rate_hz": None}],
                             base_plan_revision_id=None, expires_in_seconds=600)
    assert err.value.code == "forbidden"

    # Unapproved drafts are never delivered, even with claim enabled.
    monkeypatch.setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
    with api(populated["url"]) as client:
        agent = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"])
        assert agent.reconcile().status_code == 200
        assert agent.claim(draft["plan_revision_id"]).json()["status"] == "none"


def test_approval_cli_delivery_and_ack():
    module_or_skip("product_v1.measurement.cli")
    pytest.skip("NOT RUN (S4-final): approve via CLI → claim → report is assembled after "
                "S3-C integration fixes the CLI arguments")


def test_product_mcp_mock_oauth_end_to_end():
    module_or_skip("product_mcp")
    if not os.environ.get("ACCEPTANCE_MCP_URL"):
        pytest.skip("NOT RUN (S4-final): product MCP + mock OAuth E2E needs the S3-B "
                    "compose/service; set ACCEPTANCE_MCP_URL after integration")
