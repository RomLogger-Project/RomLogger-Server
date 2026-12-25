"""#72 synthetic client acceptance on a disposable PG16 DB at migration head.

Covers the device-facing half of the S4 flow that exists before S2/S3
integration: capability registration → ECU/GNSS/IMU raw records + ACK,
communication loss / resend / duplicates, old-Agent compatibility, other
vehicle / revoked / unauthenticated rejection and location-value protection.
The MCP/read/plan half lives in test_acceptance_s4_final.py.
"""
from __future__ import annotations

import logging
from uuid import UUID, uuid4

import psycopg
import pytest

from acc_helpers import provision, scalar
from synthetic_client import FAKE_LAT, FAKE_LON, SyntheticAgent, run_scenario

COORD_STRINGS = (str(FAKE_LAT), str(FAKE_LON))


@pytest.fixture
def two(head_db, api):
    a, b = provision(head_db, "A"), provision(head_db, "B")
    with api(head_db, raise_server_exceptions=False) as client:
        yield (head_db, client,
               SyntheticAgent(client, a["device_id"], a["vehicle_id"], a["token"]),
               SyntheticAgent(client, b["device_id"], b["vehicle_id"], b["token"]))


def test_full_device_flow_with_provenance(two):
    url, _, agent, _ = two
    summary = run_scenario(agent, batches=3, per_batch=5)
    assert summary["ok"], summary
    with psycopg.connect(url) as db:
        rows = db.execute("""SELECT sensor_kind, source_kind, count(*) FROM v1_records
            WHERE vehicle_id=%s GROUP BY 1,2 ORDER BY 1""", (agent.vehicle_id,)).fetchall()
        caps = db.execute("SELECT count(*) FROM v1_capability_snapshots WHERE vehicle_id=%s",
                          (agent.vehicle_id,)).fetchone()[0]
    assert rows == [("ecu", "synthetic", 15), ("gnss", "synthetic", 3), ("imu", "synthetic", 6)]
    assert caps == 1


def test_resend_after_storage_outage_keeps_record_ids(two, monkeypatch):
    """503 (no ACK) → Agent resends the SAME records → exactly-once storage."""
    url, _, agent, _ = two
    agent.register_profiles()
    from product_v1 import server_settings, store

    # Every answer reads a cached server setting. If its ten seconds end during the outage below,
    # that read would take one of the two simulated failures away from the resend.
    monkeypatch.setattr(server_settings, "announce_gzip", lambda: False)
    real, calls = store.connect, {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] <= 2:
            raise psycopg.OperationalError("synthetic outage")
        return real()

    records = agent.ecu_records(4) + agent.gnss_records(1)
    monkeypatch.setattr(store, "connect", flaky)
    resp, attempts = agent.send_until_acked(records, attempts=5)
    monkeypatch.setattr(store, "connect", real)
    assert attempts == 3 and resp.status_code == 200, resp.text
    assert resp.json()["inserted_count"] == 5 and resp.json()["duplicate_count"] == 0
    lost_ack = agent.send(records)  # commit OK but the response was lost → resend
    assert lost_ack.json()["duplicate_count"] == 5 and lost_ack.json()["inserted_count"] == 0
    assert scalar(url, "SELECT count(*) FROM v1_records WHERE vehicle_id=%s",
                  (agent.vehicle_id,)) == 5


def test_duplicate_and_conflicting_records(two):
    _, _, agent, _ = two
    agent.register_profiles(("ecu",))
    records = agent.ecu_records(3)
    assert agent.send(records).json()["inserted_count"] == 3
    partial = records[1:] + agent.ecu_records(1)
    got = agent.send(partial).json()
    assert got["duplicate_count"] == 2 and got["inserted_count"] == 1
    tampered = dict(records[0], values=[{"parameter_id": "P8", "value": 9999.0}])
    conflict = agent.send([tampered])
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "RECORD_ID_CONFLICT"


def test_old_agent_without_sensor_kind_is_ecu(two):
    url, _, agent, _ = two
    assert agent.register_profile("ecu", legacy=True).status_code == 201
    assert "sensor_kind" not in agent.profile_body("ecu", legacy=True)
    assert agent.send(agent.ecu_records(2)).status_code == 200
    assert scalar(url, """SELECT array_agg(DISTINCT sensor_kind) FROM v1_records
                          WHERE vehicle_id=%s""", (agent.vehicle_id,)) == ["ecu"]


def test_other_vehicle_revoked_and_unauthenticated_are_rejected(two, use_db):
    url, client, a, b = two
    a.register_profiles(("ecu",))
    assert a.send(a.ecu_records(2)).status_code == 200
    # B's valid token cannot write as A's vehicle/device.
    impostor = SyntheticAgent(client, a.device_id, a.vehicle_id, b.token)
    impostor.profiles = dict(a.profiles)
    assert impostor.send(impostor.ecu_records(1)).status_code == 403
    assert impostor.register_profile("ecu").status_code == 403
    # B's diagnostic read never contains A's records.
    seen = b.recent().json()
    assert a.run_id not in str(seen)
    # Missing / wrong token.
    assert a.call("GET", "/telemetry/recent", headers={}).status_code == 401
    assert a.call("GET", "/telemetry/recent",
                  headers={"Authorization": "Bearer wrong"}).status_code == 401
    # Revoked device: immediately 401 for every endpoint.
    use_db(url)
    from product_v1 import credentials

    credentials.revoke_device(UUID(a.device_id))
    assert a.send(a.ecu_records(1)).status_code == 401
    assert a.status().status_code == 401
    # Rotation: old token dead, new token works.
    rotated = credentials.rotate_device(UUID(b.device_id))
    assert b.status().status_code == 401
    b.token = rotated["device_token"]
    assert b.status().status_code == 200


def test_location_values_and_tokens_stay_out_of_logs_and_errors(two, caplog):
    _, _, agent, _ = two
    caplog.set_level(logging.DEBUG)
    agent.register_profiles(("gnss",))
    assert agent.send(agent.gnss_records(2)).status_code == 200
    bad = agent.gnss_records(1)
    for v in bad[0]["values"]:
        if v["parameter_id"] == "gnss.latitude":
            v["value"] = 123.456789  # out of range on purpose
    rejected = agent.send(bad)
    assert rejected.status_code == 422, rejected.text
    assert "123.456789" not in rejected.text
    wrong_vehicle = SyntheticAgent(agent.transport, agent.device_id, str(uuid4()), agent.token)
    wrong_vehicle.profiles = dict(agent.profiles)
    assert wrong_vehicle.send(wrong_vehicle.gnss_records(1)).status_code == 403
    text = caplog.text
    for secret in (*COORD_STRINGS, "123.456789", agent.token):
        assert secret not in text, "location value or token leaked into logs"
