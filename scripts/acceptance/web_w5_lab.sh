#!/bin/sh
# W5 Lab acceptance for the Web Console stack (synthetic only, isolated project).
#
#   sh scripts/acceptance/web_w5_lab.sh [--keep]
#
# Steps: fresh random env + TEST keys in ./.lab/w5 -> build -> up (real migrations,
# db_roles, web role) -> synthetic seed -> loopback checks -> W3/W4 flow (36 checks)
# -> admin API stopped: viewer keeps working -> log scan for secrets -> down -v.
# Touches only the compose project "rl-web-w5-lab". No sudo, no host config, no prune.
# Results: ./.lab/w5/result.json (no secrets). Exit code non-zero on any FAIL.
# LAB_BULK_HOURS=1: also seed a 1 h high-rate run and time its CSV export (W2-B re-measure,
# 3x plain + 3x gzip, peak container memory) into ./.lab/w5/csv_bench.txt.
set -eu
cd "$(dirname "$0")/../.."
KEEP=${1:-}
P="docker compose -p rl-web-w5-lab -f compose.webconsole.lab.yaml --env-file .lab/w5/lab.env"
DIR=.lab/w5
mkdir -p "$DIR"; chmod 755 .lab "$DIR"
rnd() { python3 -c "import secrets;print(secrets.token_urlsafe(32))"; }
if [ ! -f "$DIR/lab.env" ]; then
  umask 077
  {
    echo "LAB_OWNER_PASSWORD=$(rnd)"; echo "LAB_APP_PASSWORD=$(rnd)"; echo "LAB_MCP_PASSWORD=$(rnd)"
    echo "LAB_ADMIN_PASSWORD=$(rnd)"; echo "LAB_WEB_PASSWORD=$(rnd)"; echo "LAB_INTERNAL_TOKEN=$(rnd)"
    echo "LAB_ENROLLMENT_SECRET=$(rnd)"; echo "LAB_UID=$(id -u)"
    echo "LAB_AGENT_PORT=${LAB_AGENT_PORT:-28183}"; echo "LAB_WEB_PORT=${LAB_WEB_PORT:-28191}"
  } > "$DIR/lab.env"
  umask 022
fi
# W6-C: Web -> admin-api assertion key (added to an existing lab.env as well).
grep -q '^LAB_ASSERTION_KEY=' "$DIR/lab.env" || { umask 077; echo "LAB_ASSERTION_KEY=$(rnd)" >> "$DIR/lab.env"; umask 022; }
. "$DIR/lab.env"
cleanup() { if [ "$KEEP" != "--keep" ]; then $P --profile seed --profile ops --profile flow down -v --remove-orphans >/dev/null 2>&1 || true; fi; }
trap cleanup EXIT

if [ -z "${LAB_SKIP_BUILD:-}" ]; then echo "== build"; $P build db-setup web; fi   # LAB_SKIP_BUILD=1: images prebuilt
if [ ! -f "$DIR/jwks.json" ]; then
  docker run --rm --user "$(id -u)" -v "$PWD/$DIR:/out" --entrypoint python romlogger-server:w5lab \
    scripts/acceptance/w5_keys.py /out lab-kid >/dev/null
  chmod 644 "$DIR/jwks.json"
fi
echo "== up"; $P up -d --wait db; $P up -d --wait web api-v1 admin-api
echo "== seed"; $P --profile seed run --rm --no-deps seed | tail -1
B=http://127.0.0.1:$LAB_WEB_PORT
ok=0; for i in $(seq 1 60); do curl -fsS "$B/api/status" >/dev/null 2>&1 && ok=1 && break; sleep 2; done
[ $ok = 1 ] || { echo "web did not start"; $P logs --tail 50 web; exit 1; }
for i in $(seq 1 30); do curl -fsS "http://127.0.0.1:$LAB_AGENT_PORT/health" >/dev/null 2>&1 && break; sleep 2; done

FAIL=0
chk() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1 (got $2, want $3)"; FAIL=1; fi; }
st() { curl -s "$B/api/status" | python3 -c "import json,sys;v=json.load(sys.stdin).get('$1');print(v.get('code') if isinstance(v,dict) else v,end='')"; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
echo "== loopback checks"
chk lab.status.admin "$(st admin)" ok
chk lab.status.contract "$(st contract)" ok
chk lab.spa.index "$(code "$B/")" 200
chk lab.vehicles "$(code "$B/api/vehicles")" 200
chk lab.admin.no_jwt "$(code "$B/api/admin/me")" 401
chk lab.admin.port_not_published "$(code --max-time 3 http://127.0.0.1:8095/healthz || true)" 000

# NOTE (W6-C): web_w5_flow.py still authenticates with a Cloudflare-Access-style JWT; after the
# W6 Web login is integrated it must log in via /api/auth/login (session + CSRF) instead.
echo "== W3/W4 flow"
if $P --profile flow run --rm --no-deps flow > "$DIR/flow.json"; then echo "PASS lab.flow"; else echo "FAIL lab.flow"; FAIL=1; fi
python3 -c "import json;d=json.load(open('$DIR/flow.json'));print('flow passed=%s failed=%s' % (d['passed'], d['failed']))" || true

if [ "${LAB_BULK_HOURS:-0}" != "0" ]; then
  echo "== CSV bench (bulk ${LAB_BULK_HOURS} h)"
  VA=a8789c54-fdda-50ae-9ee3-1ac89203dbaa   # fictional vehicle_a of synthdb (fixed uuid5)
  RID=$($P exec -T db psql -U romlogger -d rlweb_w5lab -qAt -c "SELECT r.run_id FROM v1_records r WHERE r.vehicle_id='$VA' GROUP BY r.run_id ORDER BY count(*) DESC LIMIT 1")
  U="$B/api/vehicles/$VA/export.csv?data=real&run_id=$RID&include_markers=true"
  curl -s "$B/api/vehicles/$VA/export/estimate?data=real&run_id=$RID&include_markers=true" > "$DIR/csv_estimate.json"
  : > "$DIR/csv_bench.txt"; : > "$DIR/csv_mem.txt"
  ( while :; do docker stats --no-stream --format '{{.MemUsage}}' rl-web-w5-lab-web-1 >> "$DIR/csv_mem.txt" 2>/dev/null; sleep 1; done ) & MEMPID=$!
  for enc in plain gzip; do for i in 1 2 3; do
    H=""; [ $enc = gzip ] && H="Accept-Encoding: gzip"
    curl -s -o /dev/null -H "${H:-X-Bench: 1}" -w "$enc total=%{time_total}s ttfb=%{time_starttransfer}s bytes=%{size_download} http=%{http_code}\n" "$U" >> "$DIR/csv_bench.txt"
  done; done
  kill $MEMPID 2>/dev/null || true
  cat "$DIR/csv_bench.txt"; echo "estimate: $(cat "$DIR/csv_estimate.json")"
  echo "peak web memory: $(sed 's| /.*||' "$DIR/csv_mem.txt" | sort -h | tail -1)"
  grep -q "http=200" "$DIR/csv_bench.txt" && echo "PASS csv.bench" || { echo "FAIL csv.bench"; FAIL=1; }
fi

echo "== admin API stopped"
$P stop admin-api >/dev/null
sleep 2
chk adminoff.status.admin "$(st admin)" unavailable
chk adminoff.vehicles "$(code "$B/api/vehicles")" 200
chk adminoff.admin_me "$(code "$B/api/admin/me")" 503
chk adminoff.agent_health "$(code "http://127.0.0.1:$LAB_AGENT_PORT/health")" 200

echo "== secret scan of container logs"
n=$($P logs --no-color 2>&1 | grep -c -E 'eyJ[A-Za-z0-9_-]{10,}|Bearer [A-Za-z0-9]|device_token"?: *"[A-Za-z0-9]' || true)
chk logs.no_secrets "$n" 0

python3 - "$DIR" "$FAIL" <<'PY'
import json, subprocess, sys
d, fail = sys.argv[1], sys.argv[2]
sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
json.dump({"head": sha, "result": "FAIL" if fail == "1" else "PASS"}, open(f"{d}/result.json", "w"))
PY
echo "== result: $( [ $FAIL = 0 ] && echo PASS || echo FAIL )"
exit $FAIL
