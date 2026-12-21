#!/bin/sh
# W5/W6 Lab acceptance for the Web Console stack (synthetic only, isolated project).
#
#   sh scripts/acceptance/web_w5_lab.sh [--keep]
#
# Steps: fresh random env in ./.lab/w5 -> build -> up (real migrations, db_roles, web role,
# mock IdP) -> synthetic seed -> Web users via the auth CLI -> loopback checks -> W6 auth flow
# (local/hybrid/sso_only, assertion forgery) -> W3/W4 flow through a local owner session ->
# IdP stopped + web restart: SSO fails closed, CLI recovery -> restart: auth store persists,
# backup -> admin API stopped: viewer keeps working -> log scan for secrets -> down -v.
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
for v in LAB_ASSERTION_KEY LAB_OIDC_CLIENT_SECRET LAB_WEB_OWNER_PASSWORD LAB_WEB_VIEWER_PASSWORD; do
  grep -q "^$v=" "$DIR/lab.env" || { umask 077; echo "$v=$(rnd)" >> "$DIR/lab.env"; umask 022; }
done
. "$DIR/lab.env"
cleanup() { if [ "$KEEP" != "--keep" ]; then $P --profile seed --profile ops --profile flow down -v --remove-orphans >/dev/null 2>&1 || true; fi; }
trap cleanup EXIT

if [ -z "${LAB_SKIP_BUILD:-}" ]; then echo "== build"; $P build db-setup web idp; fi   # LAB_SKIP_BUILD=1: images prebuilt
echo "== up"; $P up -d --wait db; $P up -d --wait web api-v1 admin-api; $P up -d idp
echo "== seed"; $P --profile seed run --rm --no-deps seed | tail -1
B=http://127.0.0.1:$LAB_WEB_PORT
ok=0; for i in $(seq 1 60); do curl -fsS "$B/api/health" >/dev/null 2>&1 && ok=1 && break; sleep 2; done
[ $ok = 1 ] || { echo "web did not start"; $P logs --tail 50 web; exit 1; }
for i in $(seq 1 30); do curl -fsS "http://127.0.0.1:$LAB_AGENT_PORT/health" >/dev/null 2>&1 && break; sleep 2; done

FAIL=0
chk() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1 (got $2, want $3)"; FAIL=1; fi; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
JAR="$DIR/owner.jar"; : > "$JAR"; chmod 600 "$JAR"
echo "== Web users (auth CLI, first start)"
chk lab.setup_required "$(curl -s "$B/api/auth/config" | python3 -c "import json,sys;print(json.load(sys.stdin)['setup_required'],end='')")" True
chk lab.no_user.status "$(code "$B/api/status")" 401
mkuser() {  # $1 command, $2 username, $3 password; the password goes through a 0600 file in tmpfs
  $P exec -T -e PW="$3" web sh -c 'umask 077; printf %s "$PW" > /tmp/pw && python -m romlogger_web.auth.cli "$0" --username "$1" $2 --password-file /tmp/pw; rc=$?; rm -f /tmp/pw; exit $rc' "$1" "$2" "${4:-}"
}
mkuser create-owner lab-owner "$LAB_WEB_OWNER_PASSWORD" >/dev/null && echo "PASS lab.cli.create_owner" || { echo "FAIL lab.cli.create_owner"; FAIL=1; }
mkuser add-user lab-viewer "$LAB_WEB_VIEWER_PASSWORD" "--role viewer" >/dev/null && echo "PASS lab.cli.add_viewer" || { echo "FAIL lab.cli.add_viewer"; FAIL=1; }
login() {
  printf '{"username":"lab-owner","password":"%s"}' "$LAB_WEB_OWNER_PASSWORD" | curl -s -o /dev/null -w '%{http_code}' -c "$JAR" \
    -H "Origin: $B" -H 'X-RomLogger-CSRF: 1' -H 'Content-Type: application/json' --data-binary @- "$B/api/auth/login"
}
st() { curl -s -b "$JAR" "$B/api/status" | python3 -c "import json,sys;v=json.load(sys.stdin).get('$1');print(v.get('code') if isinstance(v,dict) else v,end='')"; }
echo "== loopback checks"
chk lab.login "$(login)" 200
chk lab.status.admin "$(st admin)" ok
chk lab.status.contract "$(st contract)" ok
chk lab.spa.index "$(code "$B/")" 200
chk lab.spa.login "$(code "$B/login")" 200
chk lab.vehicles.no_session "$(code "$B/api/vehicles")" 401
chk lab.vehicles "$(code -b "$JAR" "$B/api/vehicles")" 200
chk lab.admin.no_session "$(code "$B/api/admin/me")" 401
chk lab.admin.port_not_published "$(code --max-time 3 http://127.0.0.1:8095/healthz || true)" 000

echo "== W6 auth flow (A1/A2/B1/B2/C1)"
if $P --profile flow run --rm --no-deps authflow --phase main > "$DIR/authflow.json"; then echo "PASS lab.authflow"; else echo "FAIL lab.authflow"; FAIL=1; fi
python3 -c "import json;d=json.load(open('$DIR/authflow.json'));print('authflow passed=%s failed=%s' % (d['passed'], d['failed']))" || true
# The auth flow ends in sso_only; the W3/W4 flow below uses local owner/viewer sessions.
$P exec -T web python -m romlogger_web.auth.cli set-mode local >/dev/null
chk relogin.after_sso_only "$(login)" 200      # sso_only revoked the earlier local session

echo "== W3/W4 flow"
if $P --profile flow run --rm --no-deps flow > "$DIR/flow.json"; then echo "PASS lab.flow"; else echo "FAIL lab.flow"; FAIL=1; fi
python3 -c "import json;d=json.load(open('$DIR/flow.json'));print('flow passed=%s failed=%s' % (d['passed'], d['failed']))" || true

if [ "${LAB_BULK_HOURS:-0}" != "0" ]; then
  echo "== CSV bench (bulk ${LAB_BULK_HOURS} h)"
  VA=a8789c54-fdda-50ae-9ee3-1ac89203dbaa   # fictional vehicle_a of synthdb (fixed uuid5)
  RID=$($P exec -T db psql -U romlogger -d rlweb_w5lab -qAt -c "SELECT r.run_id FROM v1_records r WHERE r.vehicle_id='$VA' GROUP BY r.run_id ORDER BY count(*) DESC LIMIT 1")
  U="$B/api/vehicles/$VA/export.csv?data=real&run_id=$RID&include_markers=true"
  curl -s -b "$JAR" "$B/api/vehicles/$VA/export/estimate?data=real&run_id=$RID&include_markers=true" > "$DIR/csv_estimate.json"
  : > "$DIR/csv_bench.txt"; : > "$DIR/csv_mem.txt"
  ( while :; do docker stats --no-stream --format '{{.MemUsage}}' rl-web-w5-lab-web-1 >> "$DIR/csv_mem.txt" 2>/dev/null; sleep 1; done ) & MEMPID=$!
  for enc in plain gzip; do for i in 1 2 3; do
    H=""; [ $enc = gzip ] && H="Accept-Encoding: gzip"
    curl -s -b "$JAR" -o /dev/null -H "${H:-X-Bench: 1}" -w "$enc total=%{time_total}s ttfb=%{time_starttransfer}s bytes=%{size_download} http=%{http_code}\n" "$U" >> "$DIR/csv_bench.txt"
  done; done
  kill $MEMPID 2>/dev/null || true
  cat "$DIR/csv_bench.txt"; echo "estimate: $(cat "$DIR/csv_estimate.json")"
  echo "peak web memory: $(sed 's| /.*||' "$DIR/csv_mem.txt" | sort -h | tail -1)"
  grep -q "http=200" "$DIR/csv_bench.txt" && echo "PASS csv.bench" || { echo "FAIL csv.bench"; FAIL=1; }
fi

echo "== IdP stopped + web restarted (B2 fail closed, CLI recovery)"
$P exec -T web python -m romlogger_web.auth.cli set-mode sso_only >/dev/null 2>&1 \
  && echo "PASS lab.cli.set_mode_sso_only" || { echo "FAIL lab.cli.set_mode_sso_only"; FAIL=1; }
$P stop idp >/dev/null; $P restart web >/dev/null
for i in $(seq 1 60); do curl -fsS "$B/api/health" >/dev/null 2>&1 && break; sleep 2; done
if $P --profile flow run --rm --no-deps authflow --phase idp-down > "$DIR/authflow_idpdown.json"; then echo "PASS lab.authflow.idp_down"; else echo "FAIL lab.authflow.idp_down"; FAIL=1; fi
chk relogin.after_recovery "$(login)" 200
echo "== web restarted again (E1 auth store persists, backup)"
$P restart web >/dev/null
for i in $(seq 1 60); do curl -fsS "$B/api/health" >/dev/null 2>&1 && break; sleep 2; done
chk persist.old_session_valid "$(code -b "$JAR" "$B/api/vehicles")" 200
if $P --profile flow run --rm --no-deps authflow --phase persist > "$DIR/authflow_persist.json"; then echo "PASS lab.authflow.persist"; else echo "FAIL lab.authflow.persist"; FAIL=1; fi
chk persist.db_still_0009 "$($P exec -T db psql -U romlogger -d rlweb_w5lab -qAt -c 'SELECT version_num FROM v1_alembic_version')" 0009_admin_audit

echo "== admin API stopped"
$P stop admin-api >/dev/null
sleep 2
chk adminoff.status.admin "$(st admin)" unavailable
chk adminoff.vehicles "$(code -b "$JAR" "$B/api/vehicles")" 200
chk adminoff.admin_me "$(code -b "$JAR" "$B/api/admin/me")" 503
chk adminoff.agent_health "$(code "http://127.0.0.1:$LAB_AGENT_PORT/health")" 200

echo "== secret scan of container logs"
n=$($P logs --no-color 2>&1 | grep -c -E "eyJ[A-Za-z0-9_-]{10,}|Bearer [A-Za-z0-9]|device_token\"?: *\"[A-Za-z0-9]|rl_session=|$LAB_WEB_OWNER_PASSWORD|$LAB_WEB_VIEWER_PASSWORD|$LAB_OIDC_CLIENT_SECRET|$LAB_ASSERTION_KEY" || true)
chk logs.no_secrets "$n" 0
n=$(cat "$DIR"/authflow*.json "$DIR/flow.json" 2>/dev/null | grep -c -E "$LAB_WEB_OWNER_PASSWORD|$LAB_WEB_VIEWER_PASSWORD|$LAB_OIDC_CLIENT_SECRET|$LAB_ASSERTION_KEY|$LAB_INTERNAL_TOKEN" || true)
chk results.no_secrets "$n" 0

python3 - "$DIR" "$FAIL" <<'PY'
import json, subprocess, sys
d, fail = sys.argv[1], sys.argv[2]
sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
json.dump({"head": sha, "result": "FAIL" if fail == "1" else "PASS"}, open(f"{d}/result.json", "w"))
PY
echo "== result: $( [ $FAIL = 0 ] && echo PASS || echo FAIL )"
exit $FAIL
