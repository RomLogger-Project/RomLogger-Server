"""S5-A synthetic load for DB growth measurement (synthetic only, fake coords)."""
import json, os, sys, time
from datetime import timedelta
sys.path.insert(0, sys.argv[1])
from scripts.acceptance.synthetic_client import SyntheticAgent, UrlTransport, T0

base, dev, veh, minutes = sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])
a = SyntheticAgent(UrlTransport(base), dev, veh, os.environ["RL_DEVICE_TOKEN"], seed="s5a-load-" + dev[:8])
a.register_profiles(); a.register_capabilities()
start = T0 + timedelta(hours=1)
t0 = time.time(); n = 0; codes = {}
for m in range(minutes):
    for s in range(0, 60, 5):          # 5-second slices
        at = start + timedelta(seconds=60 * m + s)
        recs = a.ecu_records(25, at) + a.gnss_records(5, at) + a.imu_records(50, at)  # ECU 5Hz, GNSS 1Hz, IMU 10Hz
        r = a.send(recs); codes[r.status_code] = codes.get(r.status_code, 0) + 1
        n += len(recs) if r.status_code == 200 else 0
print(json.dumps({"minutes": minutes, "records": n, "status_codes": codes, "elapsed_s": round(time.time() - t0, 1)}))
