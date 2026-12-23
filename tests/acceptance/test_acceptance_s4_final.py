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
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from acc_helpers import provision
from synthetic_client import SyntheticAgent, run_scenario

REPO = Path(__file__).resolve().parents[2]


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


def cli(*args: str) -> tuple[int, dict]:
    """Run the real S3-C management CLI as an operator would (DATABASE_URL from env)."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run([sys.executable, "-m", "product_v1.measurement.cli",
                           "--operator", "acceptance-operator", *args],
                          cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
    text = proc.stdout if proc.returncode == 0 else proc.stderr
    try:
        body = json.loads(text) if text.strip() else {}
    except json.JSONDecodeError:
        body = {"raw": text}
    return proc.returncode, body


def test_approval_cli_delivery_and_ack(populated, api, monkeypatch):
    """draft → CLI show/approve (hash restated) → CLI issue to a SIMULATED device →
    claim (all gates) → report received/applying/applied_unverified → Server-side
    quality from newly received observations. Synthetic device only."""
    ms = module_or_skip("product_v1.measurement", "create_plan_draft", "get_plan_status")
    module_or_skip("product_v1.measurement.cli", "main")
    a, b, agent = populated["a"], populated["b"], populated["agent"]
    planner = principal({"reader", "planner"}, a["vehicle_id"])
    draft = ms.create_plan_draft(planner, vehicle_id=a["vehicle_id"],
                                 purpose="synthetic acceptance delivery",
                                 parameters=[{"parameter_id": "P8", "rate_hz": None}],
                                 base_plan_revision_id=None, expires_in_seconds=3600)
    plan = draft["plan_revision_id"]
    assert draft["validation"]["ok"], draft["validation"]

    rc, shown = cli("show", "--plan-revision-id", plan)
    assert rc == 0 and shown["state"] == "draft"
    confirm = shown["confirm_hash"]
    wrong = ("0" if confirm[0] != "0" else "1") + confirm[1:]
    rc, err = cli("approve", "--plan-revision-id", plan, "--confirm-hash", wrong)
    assert rc != 0, "approval must require restating the exact content hash"
    assert ms.get_plan_status(planner, vehicle_id=a["vehicle_id"],
                              plan_revision_id=plan)["approval"]["state"] == "pending"
    rc, approved = cli("approve", "--plan-revision-id", plan, "--confirm-hash", confirm)
    assert rc == 0, approved

    # A device that is not marked simulated never receives a plan.
    rc, _ = cli("issue", "--plan-revision-id", plan, "--device-id", a["device_id"])
    assert rc != 0, "issue to a non-simulated device must be refused"
    rc, _ = cli("simulated-device", "--device-id", a["device_id"], "--on")
    assert rc == 0
    rc, issued = cli("issue", "--plan-revision-id", plan, "--device-id", a["device_id"])
    assert rc == 0 and issued["status"] == "queued", issued
    command = issued["command_id"]

    with api(populated["url"]) as client:
        dev = SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"],
                             seed=agent.seed)
        dev.profiles, dev._seq = dict(agent.profiles), agent._seq
        other = SyntheticAgent(client, b["device_id"], b["vehicle_id"], b["token"])
        # Gates: global claim switch and simulated-delivery switch are both required.
        assert dev.send(dev.ecu_records(1)).status_code == 200     # a plan waits for ECU values
        assert dev.reconcile().status_code == 200
        assert dev.claim().json()["status"] == "none"
        monkeypatch.setenv("ROMLOGGER_ENABLE_COMMAND_CLAIM", "true")
        assert dev.claim().json()["status"] == "none"
        monkeypatch.setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "true")
        assert other.reconcile().status_code == 200
        assert other.claim().json()["status"] == "none", "other vehicle got a command"
        lease = dev.claim().json()
        assert lease["status"] == "leased", lease
        assert lease["command"]["command_id"] == command
        mp = lease["command"]["measurement_plan"]
        assert mp["plan_revision_id"] == plan and mp["content_hash"] == shown["content_hash"]
        assert [p["parameter_id"] for p in mp["parameters"]] == ["P8"]
        stages = ms.get_plan_status(planner, vehicle_id=a["vehicle_id"],
                                    plan_revision_id=plan)["commands"][0]["stages"]
        assert (stages["accepted"], stages["delivery"]) == ("approved", "leased")

        rid, at = str(uuid4()), datetime.now(timezone.utc)
        dev.clock = lambda: at  # an exact resend carries the same reported_at
        assert dev.report(command, "received", report_id=rid).status_code == 200
        assert dev.report(command, "received", report_id=rid).status_code == 200  # replay
        dev.clock = None
        assert dev.report(command, "applying").status_code == 200
        missing = dev.report(command, "applied_unverified")
        assert missing.status_code == 422, missing.text
        assert missing.json()["error"]["code"] == "OBSERVED_PROFILE_REQUIRED"
        ok = dev.report(command, "applied_unverified",
                        observed_profile_revision_id=dev.profiles["ecu"])
        assert ok.status_code == 200, ok.text
        status = ms.get_plan_status(planner, vehicle_id=a["vehicle_id"], plan_revision_id=plan)
        stages = status["commands"][0]["stages"]
        assert stages["application"] == "applied_unverified"
        assert stages["quality"]["state"] == "awaiting_observations"
        # Quality is judged from observations the Server receives AFTER the report and
        # that were captured (device clock) after it: a resend of pre-apply data never counts.
        assert dev.send(dev.ecu_records(2, rpm0=2000.0)).status_code == 200  # T0 = pre-apply
        stages = ms.get_plan_status(planner, vehicle_id=a["vehicle_id"],
                                    plan_revision_id=plan)["commands"][0]["stages"]
        assert stages["quality"]["state"] == "awaiting_observations"
        after = datetime.now(timezone.utc) + timedelta(seconds=1)
        assert dev.send(dev.ecu_records(2, start=after, rpm0=3000.0)).status_code == 200
        stages = ms.get_plan_status(planner, vehicle_id=a["vehicle_id"],
                                    plan_revision_id=plan)["commands"][0]["stages"]
        assert stages["quality"]["state"] == "observed"
        assert "3000" not in json.dumps(stages), "quality must not expose values"
