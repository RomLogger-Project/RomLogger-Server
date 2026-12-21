#!/usr/bin/env bash
# Lab rehearsal of the production upgrade 0008 -> 0009 with an EXISTING DB volume
# (PR #131 review P1-1). Follows webconsole/docs/ops/operations.md §6 step by step.
#
#   UPG_WORK=/scratch/dir/outside/repo bash scripts/acceptance/web_upgrade_0008_0009.sh [--keep]
#
# 1. Old stack: compose.production.yaml of the 0008 base (default: merge-base with
#    origin/main), synthetic device + ingest + MCP grant subject  -> snapshot
# 2. Backup (pg_dump -Fc, synthetic only) and keep the old images under :pre0009 tags
# 3. Pre-build all new images while the old stack keeps running
# 4. Window: stop api-v1/product-mcp -> new db-setup (migrate 0009 + db_roles) must exit 0
#    -> recreate api-v1/product-mcp from the new images -> health, same data, old device
#    token still valid, new ingest ACK, MCP 401 without auth, MCP subject kept
# 5. Old api image refuses 0009 (why api-v1/product-mcp must be updated in the window)
# 6. Web (romlogger_web) + admin API (TEST JWKS) on the overlay; viewer sees the old data
# 7. Web-only rollback (rm -sf web admin-api): Server keeps running, volumes kept
#
# Dedicated project (default rl-web-upg-lab), loopback ports 28383/28390/28391, disposable
# secrets in $UPG_WORK (umask 077). Prints counts/status only; never tokens or passwords.
# The end removes only this project's containers, volumes and images (unless --keep).
set -euo pipefail
umask 077
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
: "${UPG_WORK:?set UPG_WORK to a scratch directory outside the repository}"
mkdir -p "$UPG_WORK"; UPG_WORK="$(cd "$UPG_WORK" && pwd)"
P="${UPG_PROJECT:-rl-web-upg-lab}"
APIP="${UPG_API_PORT:-28383}" MCPP="${UPG_MCP_PORT:-28390}" WEBP="${UPG_WEB_PORT:-28391}"
API="http://127.0.0.1:$APIP" MCP="http://127.0.0.1:$MCPP" WEB="http://127.0.0.1:$WEBP"
KEEP="${1:-}"
OLD_REF="${UPG_OLD_REF:-$(git -C "$REPO" merge-base HEAD origin/main)}"
OLD="$UPG_WORK/old"
ENVF="$UPG_WORK/.env.production" OVR="$UPG_WORK/lab.override.yaml" KEYS="$UPG_WORK/keys"
OVR_OLD="$UPG_WORK/lab.override.old.yaml"   # old compose has no web/admin-api services
FAILED=0
ok() { echo "PASS $*"; }
ng() { echo "FAIL $*"; FAILED=1; }
rnd() { python3 -c "import secrets;print(secrets.token_urlsafe($1))"; }
jget() { python3 -c "import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$1" "$2"; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

COLD=(docker compose -p "$P" -f "$OLD/compose.production.yaml" -f "$OVR_OLD" --env-file "$ENVF")
CNEW=(docker compose -p "$P" -f "$REPO/compose.production.yaml" -f "$REPO/compose.webconsole.yaml" -f "$OVR" --env-file "$ENVF")
sql() { "${CNEW[@]}" exec -T db psql -U romlogger -d romlogger -tAc "$1"; }
snap() { sql "select (select count(*) from v1_vehicles),(select count(*) from v1_records),(select count(*) from v1_values),(select count(*) from v1_mcp_subjects),(select count(*) from v1_devices where revoked_at is null)"; }
wait_server() {
  for _ in $(seq 1 90); do
    curl -fsS "$API/health" >/dev/null 2>&1 && curl -fsS "$MCP/healthz" >/dev/null 2>&1 && return 0; sleep 2
  done; return 1
}
cleanup() {
  [ "$KEEP" = "--keep" ] && return 0
  "${CNEW[@]}" --profile ops --profile admin down -v --rmi local >/dev/null 2>&1 || true
  docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E "^$P-.*:pre0009$" | xargs -r docker image rm >/dev/null 2>&1 || true
  git -C "$REPO" worktree remove --force "$OLD" >/dev/null 2>&1 || true
}
trap cleanup EXIT
# UPG_BUILD_HOOK (optional): command run as `$UPG_BUILD_HOOK old|new <repo dir> <project>` instead
# of `compose build`, for environments that need extra build settings (e.g. a TLS proxy CA).
build_images() {
  if [ -n "${UPG_BUILD_HOOK:-}" ]; then $UPG_BUILD_HOOK "$1" "$2" "$P"
  elif [ "$1" = old ]; then "${COLD[@]}" --profile ops build -q
  else "${CNEW[@]}" --profile ops --profile admin build -q; fi
}

# ---------------------------------------------------------------- prepare
[ -d "$OLD" ] || (umask 022; git -C "$REPO" worktree add --detach "$OLD" "$OLD_REF" >/dev/null 2>&1)   # 022: files are COPYed into images run as uid 10001
grep -q 'SCHEMA_VERSION = "0008_device_enrollment"' "$OLD/product_v1/store.py" \
  && ok "old base $(git -C "$OLD" rev-parse --short HEAD) requires 0008" || { ng "old base is not 0008"; exit 1; }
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
ROMLOGGER_ADMIN_ACCESS_AUD=lab-aud-upgrade-0123456789
ROMLOGGER_ADMIN_ACCESS_ISSUER=https://lab-team.cloudflareaccess.invalid
ROMLOGGER_ADMIN_OWNER_EMAILS=owner@example.invalid
WEB_ADMIN_API_URL=http://admin-api:8095
EOF
mkdir -p "$KEYS"; chmod 755 "$KEYS"
# Lab-only override: loopback test ports, and the admin API reads a TEST JWKS file instead
# of Cloudflare's URL (no real IdP). Production uses ROMLOGGER_ADMIN_ACCESS_JWKS_URL.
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
    ports: !override
      - "127.0.0.1:$WEBP:8080"
  admin-api:
    environment:
      ROMLOGGER_ADMIN_ACCESS_JWKS_URL: ""
      ROMLOGGER_ADMIN_ACCESS_JWKS_FILE: /keys/jwks.json
    volumes:
      - "$KEYS/jwks.json:/keys/jwks.json:ro"
EOF
sed -n '1,/^  web:/p' "$OVR" | sed '$d' > "$OVR_OLD"

# ---------------------------------------------------------------- 1. old stack (0008)
echo "== 1. old stack"
build_images old "$OLD" >/dev/null 2>&1 || { ng "old build"; exit 1; }
"${COLD[@]}" up -d --quiet-pull >/dev/null 2>&1
wait_server && ok "old stack healthy" || { ng "old stack not healthy"; exit 1; }
[ "$(sql 'select version_num from v1_alembic_version')" = 0008_device_enrollment ] && ok "DB at 0008" || ng "DB not at 0008"
"${COLD[@]}" --profile ops run --rm -T ops python -m product_v1.admin --display-name 'Synthetic vehicle UPG-A' 2>/dev/null > "$UPG_WORK/devA.json"
A="$UPG_WORK/devA.json"
RL_DEVICE_TOKEN="$(jget "$A" device_token)" python3 "$REPO/scripts/acceptance/synthetic_client.py" --base-url "$API" \
  --device-id "$(jget "$A" device_id)" --vehicle-id "$(jget "$A" vehicle_id)" > "$UPG_WORK/ingest_old.json" \
  && ok "old ingest ACK" || ng "old ingest"
"${COLD[@]}" --profile ops run --rm -T mcp-admin add-subject --subject 'https://issuer.upg.invalid|upg-user' --label upg --actor upg >/dev/null 2>&1 \
  && ok "old MCP subject added" || ng "old mcp-admin"
S0="$(snap)"; echo "     snapshot vehicles|records|values|mcp_subjects|active_devices = $S0"

# ---------------------------------------------------------------- 2. backup + old image tags
echo "== 2. backup"
"${CNEW[@]}" exec -T db pg_dump -U romlogger -d romlogger -Fc > "$UPG_WORK/pre0009.dump"
"${CNEW[@]}" exec -T db pg_restore --list < "$UPG_WORK/pre0009.dump" >/dev/null 2>&1 \
  && ok "pre-upgrade dump readable ($(wc -c < "$UPG_WORK/pre0009.dump") bytes)" || ng "dump"
for s in api-v1 product-mcp; do docker tag "$P-$s" "$P-$s:pre0009"; done && ok "old images kept as :pre0009"

# ---------------------------------------------------------------- 3. pre-build new images
echo "== 3. pre-build"
build_images new "$REPO" >/dev/null 2>&1 && ok "new images built" || { ng "new build"; exit 1; }
docker run --rm --user "$(id -u)" -v "$KEYS:/out" --entrypoint python "$P-db-setup" \
  scripts/acceptance/w5_keys.py /out lab-kid >/dev/null && chmod 644 "$KEYS/jwks.json"
curl -fsS "$API/health" >/dev/null && ok "old stack still serving during build" || ng "old stack down during build"

# ---------------------------------------------------------------- 4. upgrade window
echo "== 4. window"
"${CNEW[@]}" stop api-v1 product-mcp >/dev/null 2>&1
"${CNEW[@]}" run --rm --no-deps -T db-setup >/dev/null 2>&1 && ok "new db-setup exit 0" || { ng "new db-setup failed"; exit 1; }
[ "$(sql 'select version_num from v1_alembic_version')" = 0009_admin_audit ] && ok "DB at 0009" || ng "DB not at 0009"
[ "$(sql "select count(*) from pg_roles where rolname='romlogger_admin'")" = 1 ] && ok "romlogger_admin created" || ng "admin role"
"${CNEW[@]}" --profile ops run --rm -T ops python -m product_v1.db_roles check 2>/dev/null | grep -q '"status": "ok"' \
  && ok "db_roles check" || ng "db_roles check"
"${CNEW[@]}" up -d --no-deps --force-recreate api-v1 product-mcp >/dev/null 2>&1
wait_server && ok "new api-v1/product-mcp healthy" || ng "new server not healthy"
S1="$(snap)"; [ "$S1" = "$S0" ] && ok "data kept across upgrade ($S1)" || ng "data changed $S0 -> $S1"
[ "$(code -H "Authorization: Bearer $(jget "$A" device_token)" "$API/api/agent/v1/telemetry/recent")" = 200 ] \
  && ok "pre-upgrade device token valid" || ng "old token"
RL_DEVICE_TOKEN="$(jget "$A" device_token)" python3 "$REPO/scripts/acceptance/synthetic_client.py" --base-url "$API" \
  --device-id "$(jget "$A" device_id)" --vehicle-id "$(jget "$A" vehicle_id)" --seed upg-after > "$UPG_WORK/ingest_new.json" \
  && ok "ingest ACK after upgrade" || ng "ingest after upgrade"
init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"upg","version":"0"}}}'
[ "$(code -X POST "$MCP/mcp" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d "$init")" = 401 ] \
  && ok "MCP unauthenticated 401" || ng "MCP auth"
[ "$(sql "select count(*) from v1_mcp_subjects where label='upg' and disabled_at is null")" = 1 ] \
  && ok "MCP grant subject kept and enabled" || ng "MCP subject"

# ---------------------------------------------------------------- 5. old image vs 0009
echo "== 5. old image refuses 0009"
APPURL="postgresql://romlogger_app:$(grep ^ROMLOGGER_APP_DB_PASSWORD= "$ENVF" | cut -d= -f2)@db:5432/romlogger"
if docker run --rm --network "${P}_default" -e DATABASE_URL="$APPURL" --entrypoint python "$P-api-v1:pre0009" \
     -c "from product_v1 import store; store.require_schema()" >/dev/null 2>&1; then
  ng "old api image accepted 0009 (unexpected)"
else
  ok "old api image refuses 0009 -> api-v1/product-mcp must move to the new images in the window"
fi

# ---------------------------------------------------------------- 6. web + admin
echo "== 6. web + admin"
"${CNEW[@]}" --profile ops run --rm -T web-role-setup >/dev/null 2>&1 && ok "web-role-setup" || ng "web-role-setup"
"${CNEW[@]}" --profile admin up -d --no-deps web admin-api >/dev/null 2>&1
for _ in $(seq 1 60); do curl -fsS "$WEB/api/status" >/dev/null 2>&1 && break; sleep 2; done
st() { curl -s "$WEB/api/status" | python3 -c "import json,sys;v=json.load(sys.stdin).get('$1');print(v.get('code') if isinstance(v,dict) else v,end='')"; }
[ "$(st contract)" = ok ] && ok "web contract ok on upgraded DB" || ng "web contract $(st contract)"
for _ in $(seq 1 15); do [ "$(st admin)" = ok ] && break; sleep 2; done
[ "$(st admin)" = ok ] && ok "admin ok" || ng "admin $(st admin)"
VID="$(jget "$A" vehicle_id)"
[ "$(code "$WEB/api/vehicles/$VID/overview")" = 200 ] && ok "viewer reads pre-upgrade vehicle" || ng "viewer overview"
[ "$(code "$WEB/api/admin/me")" = 401 ] && ok "admin without JWT 401" || ng "admin no jwt"

# ---------------------------------------------------------------- 7. web-only rollback
echo "== 7. web-only rollback"
"${CNEW[@]}" rm -sf web admin-api >/dev/null 2>&1
curl -fsS "$API/health" >/dev/null && curl -fsS "$MCP/healthz" >/dev/null && ok "Server keeps running without web/admin" || ng "server after web rollback"
[ "$(snap | cut -d'|' -f1)" = "$(echo "$S0" | cut -d'|' -f1)" ] && ok "vehicles unchanged after web rollback" || ng "vehicles changed"
docker volume ls -q | grep -qx "${P}_pgdata" && docker volume ls -q | grep -qx "${P}_product_mcp_store" \
  && ok "pgdata and MCP store volumes kept" || ng "volumes"
leaks="$("${CNEW[@]}" logs 2>&1 | grep -cE "$(jget "$A" device_token)|Bearer [A-Za-z0-9]|eyJ[A-Za-z0-9_-]{10,}" || true)"
[ "$leaks" = 0 ] && ok "no tokens/JWT in logs" || ng "log leak count=$leaks"

echo "== result: $([ $FAILED = 0 ] && echo PASS || echo FAIL)"
exit $FAILED
