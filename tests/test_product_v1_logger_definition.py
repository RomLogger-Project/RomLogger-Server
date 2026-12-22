"""Logger definition registration and delivery (PG16, synthetic XML only).

Contract: docs/interfaces/logger_definition_delivery_v1.md. Restricted DB roles are covered in
tests/acceptance/test_acceptance_s5_db_roles.py.
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import secrets
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from admin_api_keys import env_for, install_signer, signed
from product_v1 import logger_definition as definitions
from product_v1 import store
from product_v1.admin_api.app import create_app
from product_v1.api import app as agent_app

ROOT = "/api/agent/v1/logger-definition"
SUBSET = ('<!DOCTYPE logger [\r\n<!ELEMENT logger ( protocols ) >\r\n'
          '<!ATTLIST logger version CDATA #IMPLIED >\r\n'
          '<!ATTLIST conversion format ( 0 | 0.0 | 0.00) #REQUIRED >\r\n]>\r\n')


def xml(marker="a", doctype=SUBSET, root="logger", head='<?xml version="1.0" encoding="UTF-8"?>\r\n'):
    return (f'{head}{doctype}<!-- 合成 {marker} -->\r\n<{root} version="370"><protocols>'
            f'<protocol id="SSM"/></protocols></{root}>\r\n').encode()


@pytest.fixture
def admin(monkeypatch):
    env_for(monkeypatch)
    with TestClient(create_app()) as c:
        yield install_signer(c)


@pytest.fixture
def agent():
    with TestClient(agent_app) as c:
        yield c


def new_vehicle():
    vehicle_id = uuid4()
    with store.connect() as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,'合成車両')", (vehicle_id,))
    return vehicle_id


def new_device(vehicle_id):
    token, device_id = secrets.token_urlsafe(32), uuid4()
    with store.connect() as db:
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device_id, vehicle_id, hashlib.sha256(token.encode()).hexdigest()))
    return {"device_id": str(device_id), "vehicle_id": str(vehicle_id),
            "headers": {"Authorization": "Bearer " + token}}


@pytest.fixture
def device():
    return new_device(new_vehicle())


def check(agent, d, **changes):
    body = {"protocol_version": 1, "device_id": d["device_id"], "vehicle_id": d["vehicle_id"], **changes}
    return agent.post(f"{ROOT}/check", json=body, headers=d["headers"])


def content(agent, d, sha256, **headers):
    return agent.get(f"{ROOT}/{sha256}/content", headers={**d["headers"], **headers})


def register(admin, vehicle_id, data, label="logger_synthetic.xml"):
    return admin.post(f"/admin/v1/vehicles/{vehicle_id}/logger-definition", headers=signed(),
                      json={"file_label": label, "content_base64": base64.b64encode(data).decode()})


def error(response):
    return response.status_code, response.json()["error"]["code"]


def test_register_check_and_fetch_the_exact_bytes(admin, agent, device):
    r = check(agent, device)
    assert r.status_code == 200 and r.json() == {"status": "none", "definition": None}
    assert "no-store" in r.headers["cache-control"]

    # A realistic size, with BOM, CRLF and an internal DTD subset.
    data = b"\xef\xbb\xbf" + xml().replace(b"<protocols>", b"<protocols>" + b"<!-- pad -->\r\n" * 165_000)
    assert 2_200_000 < len(data) < 2_600_000
    created = register(admin, device["vehicle_id"], data)
    assert created.status_code == 201, created.text
    sha256 = hashlib.sha256(data).hexdigest()
    assert created.json()["sha256"] == sha256 and created.json()["definition_version"] == "370"

    offered = check(agent, device).json()
    assert offered == {"status": "available", "definition": {
        "sha256": sha256, "size_bytes": len(data), "file_label": "logger_synthetic.xml",
        "registered_at": created.json()["registered_at"]}}

    plain = content(agent, device, sha256, **{"Accept-Encoding": "identity"})
    assert plain.status_code == 200 and plain.content == data
    assert plain.headers["content-type"] == "application/xml"
    assert plain.headers["content-length"] == str(len(data))
    assert plain.headers["cache-control"] == "private, no-store"
    with agent.stream("GET", f"{ROOT}/{sha256}/content",
                      headers={**device["headers"], "Accept-Encoding": "gzip"}) as r:
        raw = b"".join(r.iter_raw())
        assert r.headers["content-encoding"] == "gzip"
    assert len(raw) < len(data) // 2 and gzip.decompress(raw) == data


def test_replace_same_content_remove_and_history(admin, agent, device):
    vid = device["vehicle_id"]
    a, b = xml("a"), xml("b")
    first = register(admin, vid, a).json()
    again = register(admin, vid, a, label="renamed.xml")
    assert again.status_code == 200
    assert again.json() == {**first, "status": "already_registered"}

    second = register(admin, vid, b).json()
    assert check(agent, device).json()["definition"]["sha256"] == second["sha256"]
    # Replaced between check and fetch.
    assert error(content(agent, device, first["sha256"])) == (404, "DEFINITION_NOT_FOUND")

    path = f"/admin/v1/vehicles/{vid}/logger-definition/remove"
    stale = admin.post(path, headers=signed(), json={"confirm_sha256": first["sha256"]})
    assert error(stale) == (409, "conflict")
    removed = admin.post(path, headers=signed(), json={"confirm_sha256": second["sha256"]})
    assert removed.status_code == 200 and removed.json()["status"] == "removed"
    assert check(agent, device).json() == {"status": "none", "definition": None}
    assert error(content(agent, device, second["sha256"])) == (404, "DEFINITION_NOT_FOUND")
    assert error(admin.post(path, headers=signed(), json={"confirm_sha256": second["sha256"]})) == (404, "not_found")

    # Going back to an earlier file is a new registration; ended content is erased.
    back = register(admin, vid, a)
    assert back.status_code == 201 and back.json()["definition_id"] != first["definition_id"]
    with store.connect() as db:
        rows = db.execute("""SELECT sha256, content IS NULL AS erased, ended_at IS NULL AS live
                             FROM v1_logger_definitions WHERE vehicle_id=%s ORDER BY registered_at""", (vid,)).fetchall()
        audit = db.execute("""SELECT action,target_kind,result FROM v1_admin_audit
                              WHERE target_id = ANY(%s) ORDER BY at""",
                           ([vid, first["definition_id"], second["definition_id"]],)).fetchall()
    assert [(r["erased"], r["live"]) for r in rows] == [(True, False), (True, False), (False, True)]
    assert {"action": "logger_definition.remove", "target_kind": "logger_definition", "result": "ok"} in audit
    assert {"action": "logger_definition.remove", "target_kind": "vehicle", "result": "denied:conflict"} in audit


def test_device_scope_authentication_and_other_vehicle(admin, agent, device):
    other = new_device(new_vehicle())
    sha256 = register(admin, device["vehicle_id"], xml()).json()["sha256"]
    assert check(agent, other).json()["status"] == "none"
    assert error(content(agent, other, sha256)) == (404, "DEFINITION_NOT_FOUND")
    assert error(check(agent, device, vehicle_id=other["vehicle_id"])) == (403, "DEVICE_SCOPE")
    assert error(check(agent, device, protocol_version=2)) == (426, "UNSUPPORTED_PROTOCOL_VERSION")
    assert error(check(agent, device, extra=1)) == (422, "INVALID_REQUEST")
    assert agent.post(f"{ROOT}/check", json={}).status_code == 401
    # A re-paired device of the same vehicle needs no new registration.
    assert check(agent, new_device(device["vehicle_id"])).json()["definition"]["sha256"] == sha256
    with store.connect() as db:
        db.execute("UPDATE v1_devices SET revoked_at=now() WHERE device_id=%s", (device["device_id"],))
    assert error(check(agent, device)) == (401, "UNAUTHORIZED")
    assert error(content(agent, device, sha256)) == (401, "UNAUTHORIZED")


@pytest.mark.parametrize("doctype", ["", "<!DOCTYPE logger>", '<!DOCTYPE logger SYSTEM "logger.dtd">', SUBSET])
def test_accepted_doctypes(doctype):
    assert definitions.inspect(xml(doctype=doctype)) == "370"


@pytest.mark.parametrize("head", ["", '<?xml version="1.0"?>', '<?xml version="1.0" encoding="utf-8"?>',
                                  '<?xml version="1.0" encoding="UTF8"?>'])
def test_accepted_utf8_declarations(head):
    assert definitions.inspect(xml(head=head)) == "370"
    assert definitions.inspect(b"\xef\xbb\xbf" + xml(head=head)) == "370"


@pytest.mark.parametrize("data,code", [
    (b"", "definition_size"),
    (xml().decode().encode("utf-16"), "definition_encoding"),
    (xml().replace("合成".encode(), b"\x8d\x87"), "definition_encoding"),
    (xml(head='<?xml version="1.0" encoding="Shift_JIS"?>'), "definition_encoding"),
    (xml(head='<?xml version="1.0" encoding="US-ASCII"?>'), "definition_encoding"),
    (xml(doctype='<!DOCTYPE logger [<!ENTITY a "b">]>'), "definition_entity"),
    (xml(doctype='<!DOCTYPE logger [<!ENTITY % p SYSTEM "file:///etc/passwd">%p;]>'), "definition_entity"),
    (xml()[:-20], "definition_malformed"),
    (b"not xml", "definition_malformed"),
    (xml(root="roms", doctype=""), "definition_root"),
])
def test_refused_files(admin, agent, device, data, code):
    assert error(register(admin, device["vehicle_id"], data)) == (422, code)
    assert check(agent, device).json()["status"] == "none"


def test_size_limit_is_exact(admin, device):
    data = xml()
    full = data + b" " * (definitions.MAX_BYTES - len(data))
    assert register(admin, device["vehicle_id"], full).status_code == 201
    assert error(register(admin, device["vehicle_id"], full + b" ")) == (422, "definition_size")
    huge = register(admin, device["vehicle_id"], b" " * (12 * 1024 * 1024))
    assert error(huge) == (413, "too_large")


def test_bad_requests_and_unknown_vehicle(admin, device):
    path = f"/admin/v1/vehicles/{device['vehicle_id']}/logger-definition"
    for body in ({}, {"file_label": "a.xml", "content_base64": "%%"},
                 {"file_label": "a.xml", "content_base64": "", "x": 1}, []):
        assert error(admin.post(path, headers=signed(), json=body)) == (422, "invalid_request")
    for label in ("", " ", "a\nb.xml", "x" * 129):
        assert error(register(admin, device["vehicle_id"], xml(), label=label)) == (422, "definition_label")
    assert error(register(admin, uuid4(), xml())) == (404, "not_found")
    assert admin.get(path).status_code == 401
    assert error(admin.get(path, headers=signed(role="viewer"))) == (403, "forbidden")


def test_overview_shows_what_each_device_reports(admin, agent, device):
    vid = device["vehicle_id"]
    path = f"/admin/v1/vehicles/{vid}/logger-definition"
    assert admin.get(path, headers=signed()).json()["definition"] is None
    created = register(admin, vid, xml()).json()

    def report(fingerprint):
        r = agent.put(f"/api/agent/v1/capability-snapshots/{uuid4()}", headers=device["headers"], json={
            "protocol_version": 1, "device_id": device["device_id"], "vehicle_id": vid,
            "logger_version": "test", "definition_fingerprint": fingerprint,
            "observed_at": "2026-12-22T00:00:00Z", "parameters": []})
        assert r.status_code == 201, r.text

    def state():
        shown = admin.get(path, headers=signed()).json()
        assert "content" not in json.dumps(shown)
        assert shown["definition"] == {k: v for k, v in created.items() if k != "status"}
        return [(d["device_id"], d["state"]) for d in shown["devices"]]

    assert state() == [(device["device_id"], "unknown")]
    report("0" * 64)
    assert state() == [(device["device_id"], "different")]
    report(created["sha256"])
    assert state() == [(device["device_id"], "current")]


def test_concurrent_registrations_leave_one_current(device):
    files = [xml(str(i)) for i in range(6)]
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda f: definitions.register(device["vehicle_id"], "a.xml", f), files))
    assert {r["status"] for r in results} == {"registered"}
    with store.connect() as db:
        assert db.execute("""SELECT count(*) AS n FROM v1_logger_definitions
                             WHERE vehicle_id=%s AND ended_at IS NULL""", (device["vehicle_id"],)).fetchone()["n"] == 1


def test_rows_can_only_be_ended(device):
    ident = definitions.register(device["vehicle_id"], "a.xml", xml())["definition_id"]
    for statement in ("UPDATE v1_logger_definitions SET file_label='b' WHERE definition_id=%s",
                      "UPDATE v1_logger_definitions SET content='x' WHERE definition_id=%s",
                      "UPDATE v1_logger_definitions SET ended_at=now() WHERE definition_id=%s",
                      "DELETE FROM v1_logger_definitions WHERE definition_id=%s"):
        with pytest.raises(psycopg.errors.IntegrityError), store.connect() as db:
            db.execute(statement, (ident,))


def test_cli(capsys, tmp_path, agent, device):
    file = tmp_path / "logger_synthetic.xml"
    file.write_bytes(xml("cli"))
    vehicle = ["--vehicle-id", device["vehicle_id"]]

    def run(*argv):
        code = definitions.main(list(argv))
        return code, json.loads(capsys.readouterr().out)

    code, made = run("register", *vehicle, "--file", str(file))
    assert code == 0 and made["status"] == "registered" and made["file_label"] == file.name
    assert content(agent, device, made["sha256"]).content == file.read_bytes()
    assert run("show", *vehicle)[1]["definition"]["sha256"] == made["sha256"]
    assert run("remove", *vehicle, "--confirm-sha256", "0" * 64)[1]["error"]["code"] == "conflict"
    assert run("remove", *vehicle, "--confirm-sha256", made["sha256"])[0] == 0
    file.write_bytes(b"<roms/>")
    code, refused = run("register", *vehicle, "--file", str(file))
    assert code == 1 and refused["error"]["code"] == "definition_root"
    assert run("register", *vehicle, "--file", str(tmp_path / "none"))[1]["error"]["code"] == "file_unreadable"
