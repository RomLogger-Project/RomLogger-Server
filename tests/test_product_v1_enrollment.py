"""#101 device pairing enrollment against real PostgreSQL (synthetic values only).

Contract: docs/interfaces/device_enrollment_v1.md v1.0 (acceptance examples E1-E10).
"""
import hashlib
import threading
from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from product_v1 import credentials, enrollment, store
from product_v1.api import app

PATH = "/api/agent/v1/enrollment/exchange"
SECRET = "ci_only_enrollment_secret_" + "x" * 32


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv(enrollment.SECRET_ENV, SECRET)
    for name in ("ROMLOGGER_ENROLLMENT_ALLOW_HTTP", "ROMLOGGER_TRUSTED_PROXIES",
                 "ROMLOGGER_ENROLLMENT_SOURCE_LIMIT", "ROMLOGGER_ENROLLMENT_GLOBAL_LIMIT"):
        monkeypatch.delenv(name, raising=False)
    store.require_schema()
    enrollment.reset_rate_limit()
    yield
    enrollment.reset_rate_limit()


@pytest.fixture
def client():
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def make_vehicle(name="合成テスト車両"):
    vehicle = uuid4()
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle, name))
    return vehicle


def make_device(vehicle):
    device, token = uuid4(), "ci_existing_" + uuid4().hex
    with store.connect() as db:
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device, vehicle, hashlib.sha256(token.encode()).hexdigest()))
    return device, token


def device_count(vehicle):
    with store.connect() as db:
        return db.execute("SELECT count(*) AS n FROM v1_devices WHERE vehicle_id=%s",
                          (vehicle,)).fetchone()["n"]


def auth(token):
    return {"Authorization": "Bearer " + token}


def error_shape(resp):
    body = resp.json()
    body.pop("request_id")
    return resp.status_code, body


def test_e1_e9_happy_path_then_existing_auth_and_ingest(client):
    vehicle = make_vehicle()
    _, existing_token = make_device(vehicle)
    issued = enrollment.issue_code(vehicle)
    code = issued["pairing_code"]
    assert len(code) == 8 and code.isdigit()
    assert issued["pairing_code_display"] == code[:4] + "-" + code[4:]

    resp = client.post(PATH, json={"code": code})
    assert resp.status_code == 201, resp.text
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert set(body) == {"device_id", "vehicle_id", "vehicle_display_name", "device_token"}
    assert body["vehicle_id"] == str(vehicle)
    assert body["vehicle_display_name"] == "合成テスト車両"
    token = body["device_token"]

    with store.connect() as db:
        row = db.execute("SELECT * FROM v1_enrollment_codes WHERE enrollment_id=%s",
                         (issued["enrollment_id"],)).fetchone()
        dev = db.execute("SELECT * FROM v1_devices WHERE device_id=%s",
                         (body["device_id"],)).fetchone()
    # Neither the code nor the token is stored in plaintext.
    assert row["code_hmac"] == enrollment.code_hmac(SECRET.encode(), code)
    assert code not in row["code_hmac"]
    assert row["consumed_at"] is not None and str(row["device_id"]) == body["device_id"]
    assert dev["token_sha256"] == hashlib.sha256(token.encode()).hexdigest()
    assert str(dev["vehicle_id"]) == str(vehicle)

    # E9: the new credentials work on the existing Bearer paths, incl. ingest + ACK.
    assert client.get("/api/agent/v1/telemetry/recent", headers=auth(token)).status_code == 200
    profile_id = str(uuid4())
    profile = {"protocol_version": 1, "device_id": body["device_id"],
               "vehicle_id": body["vehicle_id"], "profile_revision_id": profile_id,
               "logger_definition_fingerprint": "ci-synthetic-definition-v1",
               "parameters": [{"parameter_id": "P8", "name": "Engine Speed", "unit": "rpm"}]}
    put = client.put("/api/agent/v1/profile-revisions/" + profile_id, json=profile,
                     headers=auth(token))
    assert put.status_code == 201, put.text
    record_id = str(uuid4())
    batch = {"protocol_version": 1, "batch_id": str(uuid4()), "device_id": body["device_id"],
             "vehicle_id": body["vehicle_id"], "run_id": str(uuid4()),
             "records": [{"kind": "observation", "record_id": record_id,
                          "segment_id": str(uuid4()), "sequence": 0,
                          "captured_at": "2026-12-20T00:00:00Z", "source_kind": "synthetic",
                          "profile_revision_id": profile_id,
                          "values": [{"parameter_id": "P8", "value": 800.0}]}]}
    ack = client.post("/api/agent/v1/telemetry/batches", json=batch, headers=auth(token))
    assert ack.status_code == 200, ack.text
    assert ack.json()["status"] == "committed" and ack.json()["inserted_count"] == 1
    # Cross-vehicle body is rejected by the existing scope check.
    other = make_vehicle("other synthetic vehicle")
    bad = dict(profile, vehicle_id=str(other), profile_revision_id=str(uuid4()))
    assert client.put("/api/agent/v1/profile-revisions/" + bad["profile_revision_id"],
                      json=bad, headers=auth(token)).status_code == 403

    # Existing device token is untouched.
    assert client.get("/api/agent/v1/telemetry/recent",
                      headers=auth(existing_token)).status_code == 200
    status = enrollment.vehicle_status(vehicle)
    assert status["codes"][0]["state"] == "consumed"
    assert status["codes"][0]["device_id"] == body["device_id"]
    assert code not in str(status)

    # E10: revoking the enrolled device uses the existing credentials tool.
    credentials.revoke_device(body["device_id"])
    assert client.get("/api/agent/v1/telemetry/recent", headers=auth(token)).status_code == 401
    assert client.get("/api/agent/v1/telemetry/recent",
                      headers=auth(existing_token)).status_code == 200


def test_e2_e4_reused_expired_unknown_revoked_are_identical(client):
    vehicle = make_vehicle()
    used = enrollment.issue_code(vehicle)["pairing_code"]
    assert client.post(PATH, json={"code": used}).status_code == 201

    expired_vehicle = make_vehicle()
    expired = enrollment.issue_code(expired_vehicle)
    with store.connect() as db:
        db.execute("""UPDATE v1_enrollment_codes SET created_at=now()-interval '20 minutes',
                      expires_at=now()-interval '1 second' WHERE enrollment_id=%s""",
                   (expired["enrollment_id"],))

    revoked_vehicle = make_vehicle()
    revoked = enrollment.issue_code(revoked_vehicle)["pairing_code"]
    assert enrollment.revoke_pending(revoked_vehicle)["revoked_codes"] == 1

    superseded_vehicle = make_vehicle()
    first = enrollment.issue_code(superseded_vehicle)["pairing_code"]
    second = enrollment.issue_code(superseded_vehicle)["pairing_code"]

    before = (device_count(expired_vehicle), device_count(revoked_vehicle))
    shapes = set()
    for code in (used, expired["pairing_code"], revoked, first, "99999999"):
        if code == "99999999" and code in (used, expired["pairing_code"], revoked, second):
            continue
        resp = client.post(PATH, json={"code": code})
        assert resp.headers["cache-control"] == "no-store"
        status, body = error_shape(resp)
        assert code not in resp.text
        shapes.add((status, str(body)))
    assert len(shapes) == 1
    status, body = shapes.pop()
    assert status == 400 and "ENROLLMENT_CODE_REJECTED" in body
    assert (device_count(expired_vehicle), device_count(revoked_vehicle)) == before
    states = [c["state"] for c in enrollment.vehicle_status(expired_vehicle)["codes"]]
    assert states == ["expired"]
    # The re-issued code still works.
    assert client.post(PATH, json={"code": second}).status_code == 201


@pytest.mark.parametrize("payload", [
    {"code": "0123-4567"}, {"code": "1234567"}, {"code": "123456789"}, {"code": 12345678},
    {"code": "１２３４５６７８"}, {"code": " 12345678"}, {},
    {"code": "01234567", "vehicle_id": "7d1e2f30-4a5b-4c6d-8e9f-0a1b2c3d4e5f"},
    {"code": "01234567", "device_id": "3f9a8c4e-1b2d-4e6f-9a0b-1c2d3e4f5a6b"},
])
def test_e5_e6_invalid_format_and_client_ids_are_rejected(client, payload):
    resp = client.post(PATH, json=payload)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "INVALID_REQUEST"
    assert resp.headers["cache-control"] == "no-store"
    for value in payload.values():
        assert str(value) not in resp.text


def test_non_json_and_oversized_body(client):
    assert client.post(PATH, content=b"not json",
                       headers={"Content-Type": "application/json"}).status_code == 422
    big = client.post(PATH, content=b" " * 1025, headers={"Content-Type": "application/json"})
    assert big.status_code == 413 and big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_e8_https_required_and_trusted_proxy_only(monkeypatch):
    vehicle = make_vehicle()
    code = enrollment.issue_code(vehicle)["pairing_code"]
    with TestClient(app, base_url="http://testserver") as plain:
        resp = plain.post(PATH, json={"code": code})
        assert resp.status_code == 403 and resp.json()["error"]["code"] == "HTTPS_REQUIRED"
        assert resp.headers["cache-control"] == "no-store"
        # A forwarded header from an untrusted peer is ignored.
        resp = plain.post(PATH, json={"code": code}, headers={"X-Forwarded-Proto": "https"})
        assert resp.status_code == 403
    assert device_count(vehicle) == 0
    # Same request is accepted through a configured trusted proxy.
    monkeypatch.setenv("ROMLOGGER_TRUSTED_PROXIES", "10.0.0.0/8")
    with TestClient(app, base_url="http://testserver", client=("10.1.2.3", 50000)) as proxied:
        resp = proxied.post(PATH, json={"code": code},
                            headers={"X-Forwarded-Proto": "https",
                                     "X-Forwarded-For": "192.0.2.10"})
        assert resp.status_code == 201, resp.text


def test_disabled_without_or_with_short_secret(client, monkeypatch):
    vehicle = make_vehicle()
    for value in (None, "too_short_secret"):
        if value is None:
            monkeypatch.delenv(enrollment.SECRET_ENV)
        else:
            monkeypatch.setenv(enrollment.SECRET_ENV, value)
        assert not enrollment.enabled()
        with pytest.raises(enrollment.AdminError):
            enrollment.issue_code(vehicle)
        resp = client.post(PATH, json={"code": "01234567"})
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "ENROLLMENT_UNAVAILABLE"
        assert resp.json()["error"]["retryable"] is False
        assert SECRET not in resp.text


def test_secret_change_invalidates_outstanding_codes(client, monkeypatch):
    vehicle = make_vehicle()
    code = enrollment.issue_code(vehicle)["pairing_code"]
    monkeypatch.setenv(enrollment.SECRET_ENV, "ci_only_rotated_secret_" + "y" * 32)
    assert client.post(PATH, json={"code": code}).status_code == 400


def test_issue_requires_existing_vehicle_and_bounded_ttl():
    with pytest.raises(enrollment.AdminError):
        enrollment.issue_code(uuid4())
    vehicle = make_vehicle()
    for ttl in (59, 901):
        with pytest.raises(enrollment.AdminError):
            enrollment.issue_code(vehicle, ttl)
    with store.connect() as db:
        assert db.execute("SELECT count(*) AS n FROM v1_enrollment_codes WHERE vehicle_id=%s",
                          (vehicle,)).fetchone()["n"] == 0


def test_code_collision_is_redrawn(monkeypatch):
    first = enrollment.issue_code(make_vehicle())["pairing_code"]
    other = first
    while other == first:
        other = enrollment.generate_code()
    draws = iter([first, other])
    monkeypatch.setattr(enrollment, "generate_code", lambda: next(draws))
    assert enrollment.issue_code(make_vehicle())["pairing_code"] == other


def test_concurrent_exchange_of_one_code_succeeds_once():
    vehicle = make_vehicle()
    code = enrollment.issue_code(vehicle)["pairing_code"]
    results, barrier = [], threading.Barrier(8)

    def worker(i):
        barrier.wait()
        try:
            results.append(("ok", enrollment.exchange(code, f"198.51.100.{i}")))
        except enrollment.EnrollmentError as exc:
            results.append(("err", exc.code))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    oks = [r for r in results if r[0] == "ok"]
    assert len(oks) == 1, results
    assert sorted(r[1] for r in results if r[0] == "err") == ["ENROLLMENT_CODE_REJECTED"] * 7
    assert device_count(vehicle) == 1


def test_database_failure_rolls_back_code_consumption(client, monkeypatch):
    vehicle = make_vehicle()
    _, existing_token = make_device(make_vehicle())
    code = enrollment.issue_code(vehicle)["pairing_code"]
    # Force the device INSERT to violate token uniqueness inside the transaction.
    monkeypatch.setattr(enrollment.secrets, "token_urlsafe", lambda n: existing_token)
    resp = client.post(PATH, json={"code": code})
    assert resp.status_code == 409, resp.text
    assert existing_token not in resp.text and code not in resp.text
    assert device_count(vehicle) == 0
    assert enrollment.vehicle_status(vehicle)["codes"][0]["state"] == "pending"
    monkeypatch.undo()
    monkeypatch.setenv(enrollment.SECRET_ENV, SECRET)
    assert client.post(PATH, json={"code": code}).status_code == 201


def test_e7_source_rate_limit_then_global_limit(monkeypatch):
    monkeypatch.setenv("ROMLOGGER_TRUSTED_PROXIES", "10.0.0.1/32")
    monkeypatch.setenv("ROMLOGGER_ENROLLMENT_GLOBAL_LIMIT", "15")
    vehicle = make_vehicle()
    code = enrollment.issue_code(vehicle)["pairing_code"]
    wrong = "00000000" if code != "00000000" else "00000001"

    def post(c, value, src):
        return c.post(PATH, json={"code": value},
                      headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": src})

    with TestClient(app, client=("10.0.0.1", 40000)) as c:
        for _ in range(10):
            assert post(c, wrong, "192.0.2.1").status_code == 400
        limited = post(c, wrong, "192.0.2.1")
        assert limited.status_code == 429
        err = limited.json()["error"]
        assert err["code"] == "ENROLLMENT_RATE_LIMITED" and err["retryable"] is True
        assert 1 <= int(limited.headers["retry-after"]) <= 600
        assert limited.headers["cache-control"] == "no-store"
        # Even the correct code is refused while the source is limited.
        assert post(c, code, "192.0.2.1").status_code == 429
        # A blocked source does not burn the global budget: 5 more from another source.
        for _ in range(5):
            assert post(c, wrong, "192.0.2.2").status_code == 400
        # Global limit (15) now applies to every source.
        assert post(c, code, "192.0.2.3").status_code == 429
        assert device_count(vehicle) == 0
        # Counters live in PostgreSQL, i.e. shared by workers and kept across restarts.
        with store.connect() as db:
            assert db.execute("SELECT sum(attempts) AS n FROM v1_enrollment_attempts "
                              "WHERE bucket='global'").fetchone()["n"] >= 16
            stored = str(db.execute("SELECT bucket FROM v1_enrollment_attempts").fetchall())
        assert "192.0.2.1" not in stored  # source addresses are stored only as HMAC
        enrollment.reset_rate_limit()
        assert post(c, code, "192.0.2.3").status_code == 201


def test_untrusted_forwarded_for_cannot_rotate_source(monkeypatch):
    vehicle = make_vehicle()
    enrollment.issue_code(vehicle)
    with TestClient(app, base_url="https://testserver") as c:
        for i in range(10):
            assert c.post(PATH, json={"code": "00000000"},
                          headers={"X-Forwarded-For": f"203.0.113.{i}"}).status_code in (400,)
        assert c.post(PATH, json={"code": "00000000"},
                      headers={"X-Forwarded-For": "203.0.113.99"}).status_code == 429


def test_client_context_parsing(monkeypatch):
    h = {"x-forwarded-for": "198.51.100.7, 10.0.0.5", "x-forwarded-proto": "https"}
    assert enrollment.client_context("10.0.0.9", h) == ("10.0.0.9", False)
    monkeypatch.setenv("ROMLOGGER_TRUSTED_PROXIES", "10.0.0.0/24, not-a-cidr")
    assert enrollment.client_context("10.0.0.9", h) == ("198.51.100.7", True)
    assert enrollment.client_context("192.0.2.1", h) == ("192.0.2.1", False)
    assert enrollment.client_context("10.0.0.9", {}) == ("10.0.0.9", False)


def test_migration_constraints():
    vehicle = make_vehicle()
    with store.connect() as db:
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("""INSERT INTO v1_enrollment_codes(enrollment_id,vehicle_id,code_hmac,
                          expires_at,consumed_at) VALUES (%s,%s,%s,now()+interval '1 minute',now())""",
                       (uuid4(), vehicle, "a" * 64))
    with store.connect() as db:
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("""INSERT INTO v1_enrollment_codes(enrollment_id,vehicle_id,code_hmac,
                          expires_at) VALUES (%s,%s,%s,now()+interval '1 minute')""",
                       (uuid4(), vehicle, "Z" * 64))
    with store.connect() as db:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            db.execute("""INSERT INTO v1_enrollment_codes(enrollment_id,vehicle_id,code_hmac,
                          expires_at) VALUES (%s,%s,%s,now()+interval '1 minute')""",
                       (uuid4(), uuid4(), "b" * 64))


def test_admin_vehicle_only_creates_no_device(monkeypatch, capsys):
    import json
    import sys
    from product_v1 import admin
    monkeypatch.setattr(sys, "argv", ["admin", "--vehicle-only", "--display-name", "ci vehicle"])
    admin.main()
    vehicle = json.loads(capsys.readouterr().out)["vehicle_id"]
    assert device_count(vehicle) == 0
    assert enrollment.issue_code(vehicle)["vehicle_display_name"] == "ci vehicle"


def test_ipv6_sources_are_bucketed_by_64():
    key = SECRET.encode()
    assert enrollment.source_bucket(key, "2001:db8:1:2::1") == \
        enrollment.source_bucket(key, "2001:db8:1:2:ffff::9")
    assert enrollment.source_bucket(key, "2001:db8:1:2::1") != \
        enrollment.source_bucket(key, "2001:db8:1:3::1")
    assert enrollment.source_bucket(key, "::ffff:192.0.2.1") == \
        enrollment.source_bucket(key, "192.0.2.1")


def test_retry_after_covers_until_bucket_is_back_under_limit():
    bucket = "src:ci-retry-after"
    with store.connect() as db:
        # 6 attempts 9 minutes ago (ages out in ~60 s), 6 attempts 3 minutes ago (~420 s).
        db.execute("""INSERT INTO v1_enrollment_attempts(bucket,slot,attempts) VALUES
            (%s, date_trunc('minute', now()) - interval '9 minutes', 6),
            (%s, date_trunc('minute', now()) - interval '3 minutes', 6)""", (bucket, bucket))
        wait = enrollment._count(db, bucket, 10)
    # 13 in window; dropping the oldest slot leaves 7 < 10, so ~1 minute, not more.
    assert 1 <= wait <= 60
    with store.connect() as db:
        db.execute("""UPDATE v1_enrollment_attempts SET attempts=12
                      WHERE bucket=%s AND slot < now() - interval '5 minutes'""", (bucket,))
        db.execute("""UPDATE v1_enrollment_attempts SET attempts=2
                      WHERE bucket=%s AND slot < now() - interval '2 minutes'
                        AND slot > now() - interval '5 minutes'""", (bucket,))
        wait = enrollment._count(db, bucket, 3)
    # 12 + 2 + 2 (current) = 16 > 3; must wait until both older slots age out (~420 s).
    assert 360 <= wait <= 420
