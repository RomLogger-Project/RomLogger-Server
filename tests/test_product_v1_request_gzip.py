"""#148: optional gzip request bodies on telemetry/batches (synthetic data only).

Contract: docs/interfaces/server_agent_wire_v1.md §4.6.
"""
from uuid import uuid4
import gzip
import json
import zlib

import pytest

from product_v1 import store
from tests.test_product_v1_ingest_resilience import ROOT, batch, one, rows, subject  # noqa: F401

PATH = f"{ROOT}/telemetry/batches"
LIMIT = 512 * 1024


def send(subject, content, encoding="gzip", **headers):
    return subject["client"].post(PATH, content=content, headers={
        **subject["headers"], "Content-Type": "application/json",
        **({"Content-Encoding": encoding} if encoding else {}), **headers})


def encoded(payload):
    return json.dumps(payload).encode()


def sample(subject, count=3):
    run, segment = uuid4(), uuid4()
    return run, batch(subject, run, [one(subject, run, i, segment) for i in range(count)])


def refused(response, status, code):
    assert response.status_code == status, response.text
    body = response.json()
    assert body["error"]["code"] == code and body["error"]["retryable"] is False
    assert body["request_id"]
    # Every answer of a gzip-capable Server says so, including refusals.
    assert response.headers["accept-encoding"] == "gzip"
    return body["error"]


def test_gzip_batch_is_stored_and_acked_like_the_plain_one(subject):
    run_a, plain = sample(subject)
    run_b, packed = sample(subject)
    first = send(subject, encoded(plain), encoding=None)
    second = send(subject, gzip.compress(encoded(packed)))
    assert first.status_code == second.status_code == 200, second.text
    a, b = first.json(), second.json()
    assert b["batch_id"] == packed["batch_id"]
    assert {k: v for k, v in a.items() if k.endswith("count") or k == "status"} == \
           {k: v for k, v in b.items() if k.endswith("count") or k == "status"}
    values = lambda run: [(r["sequence"], r["payload"]["values"]) for r in rows(subject, run)[0]]
    assert values(run_a) == values(run_b) and len(values(run_b)) == 3


def test_same_records_resent_uncompressed_are_duplicates(subject):
    run, payload = sample(subject)
    assert send(subject, gzip.compress(encoded(payload))).json()["inserted_count"] == 3
    again = send(subject, encoded({**payload, "batch_id": str(uuid4())}), encoding=None)
    assert again.status_code == 200
    assert (again.json()["inserted_count"], again.json()["duplicate_count"]) == (0, 3)
    assert len(rows(subject, run)[0]) == 3


@pytest.mark.parametrize("encoding", ["GZIP", " gzip ", "x-gzip"])
def test_gzip_token_spellings(subject, encoding):
    _, payload = sample(subject)
    assert send(subject, gzip.compress(encoded(payload)), encoding=encoding).status_code == 200


@pytest.mark.parametrize("encoding", [None, "identity", ""])
def test_uncompressed_clients_are_unchanged_and_learn_about_gzip(subject, encoding):
    _, payload = sample(subject)
    response = send(subject, encoded(payload), encoding=encoding)
    assert response.status_code == 200
    assert response.headers["accept-encoding"] == "gzip"


def test_chunked_gzip_without_content_length(subject):
    _, payload = sample(subject)
    data = gzip.compress(encoded(payload))
    response = send(subject, iter([data[:7], data[7:40], data[40:]]))
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("encoding", ["br", "deflate", "gzip, gzip", "zstd"])
def test_other_encodings_are_refused(subject, encoding):
    run, payload = sample(subject)
    refused(send(subject, gzip.compress(encoded(payload)), encoding=encoding),
            415, "UNSUPPORTED_CONTENT_ENCODING")
    assert rows(subject, run)[0] == []


@pytest.mark.parametrize("damage", [
    lambda d: b"",
    lambda d: d[:-1],                       # trailer cut
    lambda d: d[:len(d) // 2],              # stream cut
    lambda d: d[:-8] + bytes(8),            # wrong CRC and length
    lambda d: d + b"x",                     # data after the member
    lambda d: d + d,                        # second member
    lambda d: gzip.decompress(d),           # not gzip at all
    lambda d: zlib.compress(gzip.decompress(d)),
])
def test_damaged_gzip_is_refused_and_nothing_is_stored(subject, damage):
    run, payload = sample(subject)
    refused(send(subject, damage(gzip.compress(encoded(payload)))),
            400, "INVALID_CONTENT_ENCODING")
    assert rows(subject, run)[0] == []


def test_the_limit_applies_to_the_decoded_body(subject):
    _, payload = sample(subject)
    body = encoded(payload)
    exact = body + b" " * (LIMIT - len(body))
    assert send(subject, gzip.compress(exact)).status_code == 200
    refused(send(subject, gzip.compress(exact + b" ")), 413, "PAYLOAD_TOO_LARGE")


def test_the_same_limit_applies_to_the_encoded_body(subject):
    _, payload = sample(subject)
    # An empty deflate block adds 5 encoded bytes and no output.
    big = gzip.compress(encoded(payload))[:10] + b"\x00\x00\x00\xff\xff" * (LIMIT // 5 + 1)
    refused(send(subject, big), 413, "PAYLOAD_TOO_LARGE")
    refused(send(subject, iter([big])), 413, "PAYLOAD_TOO_LARGE")


def test_expansion_bomb_stops_at_the_limit():
    from product_v1.request_encoding import DecodedTooLarge, GzipBody
    bomb = gzip.compress(bytes(200 * 1024 * 1024), compresslevel=9)
    assert len(bomb) < LIMIT
    body = GzipBody(LIMIT)
    with pytest.raises(DecodedTooLarge):
        body.feed(bomb)
    assert body.size <= LIMIT + 1


def test_authentication_is_still_required(subject):
    _, payload = sample(subject)
    data = gzip.compress(encoded(payload))
    assert send(subject, data, Authorization="Bearer wrong").status_code == 401


def test_schema_errors_are_reported_as_for_plain_json(subject):
    _, payload = sample(subject)
    payload["records"][1]["values"] = []
    a = send(subject, encoded(payload), encoding=None)
    b = send(subject, gzip.compress(encoded(payload)))
    assert a.status_code == b.status_code == 422
    assert a.json()["error"] == b.json()["error"]


def test_other_paths_do_not_announce_or_decode_gzip(subject):
    body = {"protocol_version": 1, "device_id": subject["device"],
            "vehicle_id": subject["vehicle"], "client_state_revision": "1"}
    plain = subject["client"].post(f"{ROOT}/commands/claim", json=body,
                                   headers=subject["headers"])
    assert plain.status_code == 200 and "accept-encoding" not in plain.headers
    packed = subject["client"].post(
        f"{ROOT}/commands/claim", content=gzip.compress(encoded(body)),
        headers={**subject["headers"], "Content-Type": "application/json",
                 "Content-Encoding": "gzip"})
    assert packed.status_code == 400 and "accept-encoding" not in packed.headers


def test_storage_failure_is_never_an_ack(subject, monkeypatch):
    from psycopg import OperationalError
    def down(*_):
        raise OperationalError("synthetic")
    monkeypatch.setattr(store, "ingest_batch", down)
    _, payload = sample(subject)
    response = send(subject, gzip.compress(encoded(payload)))
    assert response.status_code == 503 and response.json()["error"]["retryable"] is True
    assert response.headers["accept-encoding"] == "gzip"


@pytest.mark.parametrize("value, announced", [
    ("", True), ("true", True), (" TRUE ", True), ("false", False), ("off", False)])
def test_the_announcement_can_be_stopped_while_gzip_is_still_received(
        subject, monkeypatch, value, announced):
    monkeypatch.setenv("ROMLOGGER_ANNOUNCE_GZIP", value)
    run, payload = sample(subject)
    stored = send(subject, gzip.compress(encoded(payload)))
    assert stored.status_code == 200 and len(rows(subject, run)[0]) == 3
    _, plain = sample(subject)
    for response in (stored, send(subject, encoded(plain), encoding=None),
                     send(subject, b"broken"), send(subject, b"x", encoding="br")):
        assert ("accept-encoding" in response.headers) is announced
