#!/usr/bin/env bash
# W6 E1 Lab rehearsal: an EXISTING 0009 stack (main before W6: Web without its own login)
# moves to the W6 Web (own login, auth store volume) + admin API (Web-signed assertion).
#
#   UPG_WORK=/scratch/dir/outside/repo bash scripts/acceptance/web_w6_upgrade.sh [--keep]
#
# 1. Old stack: compose.production.yaml + compose.webconsole.yaml of the pre-W6 base
#    (default: merge-base with origin/main), synthetic device + ingest + MCP grant subject,
#    old Web viewer (no login)                                       -> snapshot, pg_dump
# 2. Pre-build the new web/admin images while the old stack keeps running
# 3. Switch ONLY web (+ admin-api): no db-setup, no migration, api-v1/product-mcp untouched
# 4. New Web: 401 without login, setup_required, first owner via the auth CLI, login,
#    contract ok on the same 0009 DB, pre-upgrade data visible, admin via assertion
# 5. Server unaffected: old device token valid, ingest ACK, MCP subject kept, MCP 401
# 6. Web restart: session survives (auth store volume); CLI backup is a usable store
# 7. Web-only rollback to the old image, then forward again: owner still logs in
#
# Dedicated project (default rl-web-w6-upg), loopback ports 28483/28490/28491, disposable
# secrets in $UPG_WORK (umask 077). Prints status only; never tokens or passwords.
set -euo pipefail
umask 077
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
: "${UPG_WORK:?set UPG_WORK to a scratch directory outside the repository}"
mkdir -p "$UPG_WORK"; UPG_WORK="$(cd "$UPG_WORK" && pwd)"
P="${UPG_PROJECT:-rl-web-w6-upg}"
APIP="${UPG_API_PORT:-28483}" MCPP="${UPG_MCP_PORT:-28490}" WEBP="${UPG_WEB_PORT:-28491}"
API="http://127.0.0.1:$APIP" MCP="http://127.0.0.1:$MCPP" WEB="http://127.0.0.1:$WEBP"
KEEP="${1:-}"
OLD_REF="${UPG_OLD_REF:-$(git -C "$REPO" merge-base HEAD origin/main)}"
OLD="$UPG_WORK/old"
ENVF="$UPG_WORK/.env.production" OVR="$UPG_WORK/lab.override.yaml"
JAR="$UPG_WORK/owner.jar"
FAILED=0
ok() { echo "PASS $*"; }
ng() { echo "FAIL $*"; FAILED=1; }
rnd() { python3 -c "import secrets;print(secrets.token_urlsafe($1))"; }
jget() { python3 -c "import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$1" "$2"; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
COLD=(docker compose -p "$P" -f "$OLD/compose.production.yaml" -f "$OLD/compose.webconsole.yaml" -f "$OVR" --env-file "$ENVF")
CNEW=(docker compose -p "$P" -f "$REPO/compose.production.yaml" -f "$REPO/compose.webconsole.yaml" -f "$OVR" --env-file "$ENVF")
sql() { "${CNEW[@]}" exec -T db psql -U romlogger -d romlogger -tAc "$1"; }
snap() { sql "select (select count(*) from v1_vehicles),(select count(*) from v1_records),(select count(*) from v1_values),(select count(*) from v1_mcp_subjects),(select count(*) from v1_devices where revoked_at is null)"; }
wait_server() {
  for _ in $(seq 1 90); do
    curl -fsS "$API/health" >/dev/null 2>&1 && curl -fsS "$MCP/healthz" >/dev/null 2>&1 && return 0; sleep 2
  done; return 1
}
wait_web() { for _ in $(seq 1 60); do curl -fsS "$WEB/api/health" >/dev/null 2>&1 && return 0; sleep 2; done; return 1; }
login() {
  printf '{"username":"upg-owner","password":"%s"}' "$OWNER_PW" | curl -s -o /dev/null -w '%{http_code}' -c "$JAR" \
    -H "Origin: $WEB" -H 'X-RomLogger-CSRF: 1' -H 'Content-Type: application/json' --data-binary @- "$WEB/api/auth/login"
}
st() { curl -s -b "$JAR" "$WEB/api/status" | python3 -c "import json,sys;v=json.load(sys.stdin).get('$1');print(v.get('code') if isinstance(v,dict) else v,end='')"; }
cleanup() {
  [ "$KEEP" = "--keep" ] && return 0
  "${CNEW[@]}" --profile ops --profile admin down -v --rmi local >/dev/null 2>&1 || true
  docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E "^$P-web:prew6$" | xargs -r docker image rm >/dev/null 2>&1 || true
  git -C "$REPO" worktree remove --force "$OLD" >/dev/null 2>&1 || true
}
trap cleanup EXIT
# UPG_BUILD_HOOK (optional): `$UPG_BUILD_HOOK old|new <repo dir> <project>` instead of compose build.
build_images() {
  if [ -n "${UPG_BUILD_HOOK:-}" ]; then $UPG_BUILD_HOOK "$1" "$2" "$P"
  elif [ "$1" = old ]; then "${COLD[@]}" --profile ops build -q
  else "${CNEW[@]}" --profile admin build -q web admin-api; fi
}

# ---------------------------------------------------------------- prepare
[ -d "$OLD" ] || (umask 022; git -C "$REPO" worktree add --detach "$OLD" "$OLD_REF" >/dev/null 2>&1)
grep -q 'SCHEMA_VERSION = "0009_admin_audit"' "$OLD/product_v1/store.py" && ! [ -d "$OLD/webconsole/backend/romlogger_web/auth" ] \
  && ok "old base $(git -C "$OLD" rev-parse --short HEAD): 0009, Web without login" || { ng "old base is not pre-W6 0009"; exit 1; }
diff -rq "$OLD/product_v1/migrations" "$REPO/product_v1/migrations" >/dev/null 2>&1 \
  && ok "no new or changed migration in W6" || ng "migrations differ from the old base"
OWNER_PW="$(rnd 24)"
[ -s "$ENVF" ] || cat > "$ENVF" <<EOF
POSTGRES_PASSWORD=$(rnd 24)
ROMLOGGER_APP_DB_PASSWORD=$(rnd 24)
ROMLOGGER_MCP_DB_PASSWORD=$(rnd 24)
MCP_ENTRA_TENANT_ID=00000000-0000-4000-8000-000000000001
MCP_ENTRA_CLIENT_ID=00000000-0000-4000-8000-000000000002
MCP_ENTRA_CLIENT_SECRET=$(rnd 24)
MCP_BASE_URL=https://mcp.invalid
MCP_JWT_SIGNING_KEY=$(rnd 48)
MCP_STORAGE_ENCRYPTION_KEY=$(rnd 48)
READ_CURSOR_SECRET=$(rnd 48)
ROMLOGGER_ENROLLMENT_SECRET=$(rnd 32)
ROMLOGGER_WEB_DB_PASSWORD=$(rnd 24)
ROMLOGGER_ADMIN_DB_PASSWORD=$(rnd 24)
ROMLOGGER_ADMIN_INTERNAL_TOKEN=$(rnd 32)
ROMLOGGER_ADMIN_WEB_ASSERTION_KEY=$(rnd 48)
WEB_ADMIN_API_URL=http://admin-api:8095
EOF
grep -q "^WEB_ADMIN_API_URL=" "$ENVF" || echo "WEB_ADMIN_API_URL=http://admin-api:8095" >> "$ENVF"   # reused env files too
# Lab-only: loopback test ports; plain-HTTP loopback cookie for the new Web.
cat > "$OVR" <<EOF
services:
  api-v1:
    ports: !override
      - "127.0.0.1:$APIP:8003"
  product-mcp:
    ports: !override
      - "127.0.0.1:$MCPP:8090"
  web:
    image: $P-web
    environment:
      WEB_COOKIE_SECURE: "false"
    ports: !override
      - "127.0.0.1:$WEBP:8080"
EOF

# ---------------------------------------------------------------- 1. old stack (0009, Web without login)
echo "== 1. old stack"
build_images old "$OLD" >/dev/null 2>&1 || { ng "old build"; exit 1; }
"${COLD[@]}" up -d --quiet-pull >/dev/null 2>&1
wait_server && ok "old stack healthy" || { ng "old stack not healthy"; exit 1; }
[ "$(sql 'select version_num from v1_alembic_version')" = 0009_admin_audit ] && ok "DB at 0009" || ng "DB not at 0009"
"${COLD[@]}" --profile ops run --rm -T web-role-setup >/dev/null 2>&1 && ok "old web-role-setup" || ng "old web-role-setup"
"${COLD[@]}" up -d --no-deps web >/dev/null 2>&1
wait_web && [ "$(code "$WEB/api/status")" = 200 ] && ok "old Web serves data without login (pre-W6 behaviour)" || ng "old web"
"${COLD[@]}" --profile ops run --rm -T ops python -m product_v1.admin --display-name 'Synthetic vehicle W6UPG-A' 2>/dev/null > "$UPG_WORK/devA.json"
A="$UPG_WORK/devA.json"
RL_DEVICE_TOKEN="$(jget "$A" device_token)" python3 "$REPO/scripts/acceptance/synthetic_client.py" --base-url "$API" \
  --device-id "$(jget "$A" device_id)" --vehicle-id "$(jget "$A" vehicle_id)" > "$UPG_WORK/ingest_old.json" \
  && ok "old ingest ACK" || ng "old ingest"
"${COLD[@]}" --profile ops run --rm -T mcp-admin add-subject --subject 'https://issuer.upg.invalid|upg-user' --label upg --actor upg >/dev/null 2>&1 \
  && ok "MCP subject added" || ng "mcp-admin"
S0="$(snap)"; echo "     snapshot vehicles|records|values|mcp_subjects|active_devices = $S0"
"${CNEW[@]}" exec -T db pg_dump -U romlogger -d romlogger -Fc > "$UPG_WORK/prew6.dump"
[ -s "$UPG_WORK/prew6.dump" ] && ok "pre-switch dump ($(wc -c < "$UPG_WORK/prew6.dump") bytes)" || ng "dump"
docker tag "$P-web" "$P-web:prew6" && ok "old web image kept as :prew6"

# ---------------------------------------------------------------- 2. pre-build
echo "== 2. pre-build"
build_images new "$REPO" >/dev/null 2>&1 && ok "new web/admin images built" || { ng "new build"; exit 1; }
curl -fsS "$API/health" >/dev/null && ok "Server still serving during build" || ng "server down during build"

# ---------------------------------------------------------------- 3. switch web only
echo "== 3. switch web (+ admin-api) only"
API_ID0="$("${CNEW[@]}" ps -q api-v1)" MCP_ID0="$("${CNEW[@]}" ps -q product-mcp)"
"${CNEW[@]}" --profile admin up -d --no-deps --force-recreate web admin-api >/dev/null 2>&1
wait_web && ok "new web up" || ng "new web not up"
[ "$("${CNEW[@]}" ps -q api-v1)" = "$API_ID0" ] && [ "$("${CNEW[@]}" ps -q product-mcp)" = "$MCP_ID0" ] \
  && ok "api-v1 / product-mcp containers untouched" || ng "server containers recreated"
[ "$(sql 'select version_num from v1_alembic_version')" = 0009_admin_audit ] && ok "DB still 0009 (no migration)" || ng "DB version changed"

# ---------------------------------------------------------------- 4. new web
echo "== 4. new web login"
[ "$(code "$WEB/api/status")" = 401 ] && ok "status without login 401" || ng "status not protected"
VID="$(jget "$A" vehicle_id)"
[ "$(code "$WEB/api/vehicles/$VID/overview")" = 401 ] && ok "data without login 401" || ng "data not protected"
curl -s "$WEB/api/auth/config" | grep -q '"setup_required":true' && ok "setup_required before the first owner" || ng "setup_required"
"${CNEW[@]}" exec -T -e PW="$OWNER_PW" web sh -c 'umask 077; printf %s "$PW" > /tmp/pw && python -m romlogger_web.auth.cli create-owner --username upg-owner --password-file /tmp/pw; rc=$?; rm -f /tmp/pw; exit $rc' >/dev/null \
  && ok "first owner via CLI" || ng "create-owner"
: > "$JAR"; chmod 600 "$JAR"
[ "$(login)" = 200 ] && ok "owner local login" || ng "login"
[ "$(st contract)" = ok ] && ok "web contract ok on the existing 0009 DB" || ng "contract $(st contract)"
for _ in $(seq 1 15); do [ "$(st admin)" = ok ] && break; sleep 2; done
[ "$(st admin)" = ok ] && ok "admin ok (Web-signed assertion)" || ng "admin $(st admin)"
[ "$(code -b "$JAR" "$WEB/api/vehicles/$VID/overview")" = 200 ] && ok "pre-upgrade vehicle visible" || ng "overview"
[ "$(code -b "$JAR" "$WEB/api/admin/me")" = 200 ] && ok "owner admin /me through the Web" || ng "admin me"
S1="$(snap)"; [ "$S1" = "$S0" ] && ok "data unchanged by the switch ($S1)" || ng "data changed $S0 -> $S1"

# ---------------------------------------------------------------- 5. server unaffected
echo "== 5. server"
[ "$(code -H "Authorization: Bearer $(jget "$A" device_token)" "$API/api/agent/v1/telemetry/recent")" = 200 ] \
  && ok "pre-switch device token valid" || ng "old token"
RL_DEVICE_TOKEN="$(jget "$A" device_token)" python3 "$REPO/scripts/acceptance/synthetic_client.py" --base-url "$API" \
  --device-id "$(jget "$A" device_id)" --vehicle-id "$(jget "$A" vehicle_id)" --seed w6-after > "$UPG_WORK/ingest_new.json" \
  && ok "ingest ACK after the switch" || ng "ingest after switch"
init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"upg","version":"0"}}}'
[ "$(code -X POST "$MCP/mcp" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d "$init")" = 401 ] \
  && ok "MCP unauthenticated 401" || ng "MCP auth"
[ "$(sql "select count(*) from v1_mcp_subjects where label='upg' and disabled_at is null")" = 1 ] \
  && ok "MCP grant subject kept" || ng "MCP subject"

# ---------------------------------------------------------------- 6. restart / backup
echo "== 6. web restart and auth store backup"
"${CNEW[@]}" restart web >/dev/null 2>&1; wait_web
[ "$(code -b "$JAR" "$WEB/api/vehicles")" = 200 ] && ok "session survives a web restart" || ng "session lost on restart"
# No `| grep -q` here: with pipefail an early grep exit can SIGPIPE the writer (Lab finding).
bk_status="$("${CNEW[@]}" exec -T web python -m romlogger_web.auth.cli backup --out /data/auth-backup.sqlite3 >/dev/null 2>&1 \
  && "${CNEW[@]}" exec -T -e WEB_AUTH_DB_PATH=/data/auth-backup.sqlite3 web python -m romlogger_web.auth.cli status 2>/dev/null || true)"
case "$bk_status" in *"user upg-owner: role=owner"*) ok "CLI backup is a usable auth store" ;; *) ng "backup" ;; esac
"${CNEW[@]}" exec -T web rm -f /data/auth-backup.sqlite3 >/dev/null 2>&1 || true

# ---------------------------------------------------------------- 7. web-only rollback and forward
echo "== 7. web-only rollback"
"${CNEW[@]}" rm -sf web admin-api >/dev/null 2>&1
curl -fsS "$API/health" >/dev/null && curl -fsS "$MCP/healthz" >/dev/null && ok "Server keeps running without web/admin" || ng "server after rm"
docker volume ls -q | grep -qx "${P}_web-auth" && ok "web-auth volume kept" || ng "web-auth volume missing"
docker tag "$P-web:prew6" "$P-web" && "${COLD[@]}" up -d --no-deps web >/dev/null 2>&1 && wait_web \
  && [ "$(code "$WEB/api/status")" = 200 ] && ok "rollback to the pre-W6 web image works on the same DB" || ng "rollback web"
"${COLD[@]}" rm -sf web >/dev/null 2>&1
build_images new "$REPO" >/dev/null 2>&1
"${CNEW[@]}" --profile admin up -d --no-deps web admin-api >/dev/null 2>&1; wait_web
: > "$JAR"; [ "$(login)" = 200 ] && ok "forward again: owner still logs in (auth store kept)" || ng "forward login"
[ "$(snap | cut -d'|' -f1)" = "$(echo "$S0" | cut -d'|' -f1)" ] && ok "vehicles unchanged" || ng "vehicles changed"
leaks="$("${CNEW[@]}" logs 2>&1 | grep -cE "$(jget "$A" device_token)|$OWNER_PW|rl_session=|Bearer [A-Za-z0-9]|eyJ[A-Za-z0-9_-]{10,}" || true)"
[ "$leaks" = 0 ] && ok "no tokens/passwords/cookies in logs" || ng "log leak count=$leaks"

echo "== result: $([ $FAILED = 0 ] && echo PASS || echo FAIL)"
exit $FAILED
