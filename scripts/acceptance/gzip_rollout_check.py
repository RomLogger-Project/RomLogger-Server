"""gzip 受信の Lab 確認（合成データ専用、標準ライブラリのみ）。本番の実車の端末では使わない。

  python lab_gzip_check.py <base_url> <device.json> old|on|off|bench

device.json は `python -m product_v1.admin --display-name ...` の出力。
old: 対応前の版（L1・L8） / on: 通知あり（L3〜L5） / off: 通知停止（L7） / bench: 応答時間（L6）
トークンは表示しない。1つでも FAIL なら exit 1。
"""
import gzip, json, random, statistics, sys, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from uuid import uuid4

base, dev, mode = sys.argv[1].rstrip("/") + "/api/agent/v1", json.load(open(sys.argv[2])), sys.argv[3]
PATH, failed = "/telemetry/batches", 0


def call(method, path, body=None, encoding=None):
    h = {"Authorization": "Bearer " + dev["device_token"], "Content-Type": "application/json",
         "User-Agent": "romlogger-lab-check"}
    if encoding:
        h["Content-Encoding"] = encoding
    req = urllib.request.Request(base + path, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.headers.get("Accept-Encoding"), json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Accept-Encoding"), json.loads(e.read() or b"{}")


def check(name, ok, info=""):
    global failed
    failed |= not ok
    print("PASS" if ok else "FAIL", name, info, flush=True)


ids = {"protocol_version": 1, "device_id": dev["device_id"], "vehicle_id": dev["vehicle_id"]}
profile, names = str(uuid4()), [f"P{i}" for i in range(12)]
s, _, b = call("PUT", f"/profile-revisions/{profile}", json.dumps({
    **ids, "profile_revision_id": profile, "logger_definition_fingerprint": "lab-gzip-check",
    "parameters": [{"parameter_id": n, "name": n, "unit": "u"} for n in names]}).encode())
check("profile", s == 201, s)


def records(n=128):
    seg, t = str(uuid4()), datetime.now(timezone.utc)
    return [{"record_id": str(uuid4()), "kind": "observation", "segment_id": seg, "sequence": i,
             "captured_at": (t + timedelta(milliseconds=i)).isoformat(), "source_kind": "synthetic",
             "profile_revision_id": profile,
             "values": [{"parameter_id": p, "value": round(random.uniform(0, 7000), 2)} for p in names]}
            for i in range(n)]


def body(recs, run=None):
    return json.dumps({**ids, "batch_id": str(uuid4()), "run_id": run or str(uuid4()), "records": recs}).encode()


def ack(b, inserted, duplicate):
    return (b.get("status"), b.get("inserted_count"), b.get("duplicate_count")) == ("committed", inserted, duplicate)


def stored(recs):
    s, _, b = call("GET", "/telemetry/recent?limit=500")
    got = {r["record_id"]: r for r in b.get("rows", [])}
    pairs = lambda values: [(v["parameter_id"], float(v["value"])) for v in values]
    return s == 200 and all(r["record_id"] in got and got[r["record_id"]]["sequence"] == r["sequence"]
                            and pairs(got[r["record_id"]]["values"]) == pairs(r["values"]) for r in recs)


want = {"old": None, "on": "gzip", "off": None}.get(mode)
if mode == "bench":
    took = {"plain": [], "gzip": []}
    for i in range(30):
        for kind in (("plain", "gzip") if i % 2 else ("gzip", "plain")):
            data = body(records())
            data = gzip.compress(data, 6) if kind == "gzip" else data
            t = time.perf_counter()
            s, _, b = call("POST", PATH, data, "gzip" if kind == "gzip" else None)
            took[kind].append((time.perf_counter() - t) * 1000)
            if not (s == 200 and ack(b, 128, 0)):
                check(f"bench {kind}", False, s)
    print({k: f"median {statistics.median(v):.0f} ms, max {max(v):.0f} ms" for k, v in took.items()})
else:
    recs = records()
    s, h, b = call("POST", PATH, body(recs))
    check("plain batch stored", s == 200 and ack(b, 128, 0) and stored(recs), s)
    check("announcement", h == want, repr(h))
    recs, run = records(), str(uuid4())
    plain = body(recs, run)
    packed = gzip.compress(plain, 6)
    s, h, b = call("POST", PATH, packed, "gzip")
    if mode == "old":
        check("old Server refuses gzip with 400", s == 400 and h is None, s)
        s, _, b = call("POST", PATH, plain)
        check("plain resend stores every record", s == 200 and ack(b, 128, 0) and stored(recs), s)
    else:
        check("gzip batch stored", s == 200 and ack(b, 128, 0) and stored(recs) and h == want,
              f"{s} {len(plain)} -> {len(packed)} bytes")
        s, _, b = call("POST", PATH, body(recs, run))
        check("plain resend is all duplicates", s == 200 and ack(b, 0, 128), s)
        recs, run = records(), str(uuid4())
        plain = body(recs, run)
        packed = gzip.compress(plain)
        for name, data, enc, status, code in (
                ("truncated gzip", packed[:-5], "gzip", 400, "INVALID_CONTENT_ENCODING"),
                ("unsupported encoding", packed, "br", 415, "UNSUPPORTED_CONTENT_ENCODING"),
                ("decoded over 512 KiB", gzip.compress(plain + b" " * 524288), "gzip", 413, "PAYLOAD_TOO_LARGE")):
            s, h, b = call("POST", PATH, data, enc)
            check(name, (s, b.get("error", {}).get("code"), h) == (status, code, want), s)
        s, _, b = call("POST", PATH, body(recs, run))
        check("refused batches stored nothing", s == 200 and ack(b, 128, 0), s)
sys.exit(int(failed))
