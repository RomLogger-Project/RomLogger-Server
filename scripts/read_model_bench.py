"""S2 read-model timing on a small SYNTHETIC dataset (disposable DB only).

Usage: DATABASE_URL=... READ_CURSOR_SECRET=... python scripts/read_model_bench.py [rows] [params]
Inserts one synthetic vehicle directly into v1_* tables (source_kind='synthetic'),
then times the six read functions. Never run against a production database.
"""
import os
import sys
import time
from uuid import uuid4

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from psycopg.types.json import Jsonb  # noqa: E402

from product_v1 import store  # noqa: E402
from product_v1 import read_model as rm  # noqa: E402
from product_v1.principal import Principal  # noqa: E402

rows = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
nparams = int(sys.argv[2]) if len(sys.argv) > 2 else 10
vid, did, prid, run, seg = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
pids = [f"P{i}" for i in range(nparams)]
t = time.perf_counter()
with store.connect() as db:
    db.execute("INSERT INTO v1_vehicles VALUES (%s,'Synthetic bench vehicle')", (vid,))
    db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
               (did, vid, uuid4().hex + uuid4().hex))
    db.execute("""INSERT INTO v1_profile_revisions(profile_revision_id,device_id,vehicle_id,payload,content_hash)
        VALUES (%s,%s,%s,%s,%s)""", (prid, did, vid, Jsonb({"parameters": [
        {"parameter_id": p, "name": p, "unit": "u"} for p in pids]}), "0" * 64))
    db.execute("INSERT INTO v1_runs VALUES (%s,%s,%s)", (run, did, vid))
    db.execute("INSERT INTO v1_segments VALUES (%s,%s,%s)", (seg, run, prid))
    db.execute("""INSERT INTO v1_records(record_id,device_id,vehicle_id,run_id,segment_id,kind,sequence,
          captured_at,source_kind,profile_revision_id,content_hash,payload,ingest_seq,sensor_kind)
        SELECT gen_random_uuid(),%s,%s,%s,%s,'observation',g,now()-interval '1 hour'+g*interval '100 ms',
          'synthetic',%s,repeat('0',64),'{}'::jsonb,g,'ecu' FROM generate_series(1,%s) g""",
               (did, vid, run, seg, prid, rows))
    db.execute("INSERT INTO v1_ingest_clock VALUES (%s,%s)", (vid, rows))
    db.execute("""INSERT INTO v1_values SELECT r.record_id,p,random()*1000
        FROM v1_records r, unnest(%s::text[]) p WHERE r.vehicle_id=%s""", (pids, vid))
    db.execute("""INSERT INTO v1_latest_values SELECT vehicle_id,p,true,record_id,captured_at,ingest_seq
        FROM v1_records, unnest(%s::text[]) p WHERE vehicle_id=%s AND ingest_seq=%s""", (pids, vid, rows))
print(f"seed: {rows} observations x {nparams} params in {time.perf_counter()-t:.1f}s")
pr = Principal("bench|reader", frozenset({"reader"}), frozenset({vid}))
V = str(vid)
sel = {"parameter_ids": pids[:5]}


def timed(label, fn, **kw):
    t = time.perf_counter()
    out = fn(pr, **kw)
    print(f"{label}: {1000*(time.perf_counter()-t):.0f} ms")
    return out


timed("list_vehicles", rm.list_vehicles)
timed("get_vehicle_status(5 pids, 60s)", rm.get_vehicle_status, vehicle_id=V,
      parameter_ids=pids[:5], include_synthetic=True)
timed("get_vehicle_status(auto)", rm.get_vehicle_status, vehicle_id=V, include_synthetic=True)
timed("list_parameters", rm.list_parameters, vehicle_id=V, include_synthetic=True)
timed("list_measurement_runs", rm.list_measurement_runs, vehicle_id=V, include_synthetic=True)
q = timed("query_telemetry first page (1000)", rm.query_telemetry, vehicle_id=V, select=sel,
          include_synthetic=True)
t, pages, total, cur = time.perf_counter(), 1, q["returned"], q["next_cursor"]
while cur:
    q = rm.query_telemetry(pr, vehicle_id=V, select=sel, include_synthetic=True, cursor=cur)
    pages, total, cur = pages + 1, total + q["returned"], q["next_cursor"]
print(f"query_telemetry full paging: {total} rows / {pages} pages in "
      f"{1000*(time.perf_counter()-t):.0f} ms (excluding first page)")
q = timed("query_telemetry limit=5000", rm.query_telemetry, vehicle_id=V, select=sel,
          include_synthetic=True, limit=5000)
timed("get_telemetry_stats(5 pids, all rows)", rm.get_telemetry_stats, vehicle_id=V, select=sel,
      include_synthetic=True)
