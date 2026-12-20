#!/usr/bin/env bash
# S5-A Lab isolated smoke of the product-only production stack (synthetic data only).
#
#   S5A_WORK=/path/outside/repo scripts/s5a/lab_smoke.sh up|check|load|backup|restart|down
#
# * Dedicated Compose project (default rr-s5a-smoke), loopback-only ports 28083/28090
#   (override file generated in $S5A_WORK), disposable secrets generated into
#   $S5A_WORK/rldir/.env.production (umask 077, never inside the repo).
# * Prints status codes, counts and sizes only: never tokens, passwords or coordinates.
# * `down` removes only this project's containers, volumes and locally built images.
# * Synthetic Lab data only: backup/healthcheck run with
#   ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST=1 (backup encryption is mandatory since
#   PR #105; the evidence SHA 1b453dc predates it). Never use this script for real data.
set -euo pipefail
umask 077
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
: "${S5A_WORK:?set S5A_WORK to a scratch directory outside the repository}"
P="${S5A_PROJECT:-rr-s5a-smoke}"
API="http://127.0.0.1:${S5A_API_PORT:-28083}"
MCP="http://127.0.0.1:${S5A_MCP_PORT:-28090}"
RL="$S5A_WORK/rldir"; mkdir -p "$RL" "$S5A_WORK/backup"
ENVF="$RL/.env.production"; OVR="$S5A_WORK/ports.override.yaml"
C=(docker compose -p "$P" -f "$REPO/compose.production.yaml" -f "$OVR" --env-file "$ENVF")
OPS=("${C[@]}" --profile ops run --rm -T)
ok() { echo "PASS $*"; }
ng() { echo "FAIL $*"; FAILED=1; }
FAILED=0
rnd() { python3 -c "import secrets;print(secrets.token_urlsafe($1))"; }
sql() { "${C[@]}" exec -T db psql -U romlogger -d "${2:-romlogger}" -tAc "$1"; }
jget() { python3 -c "import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$1" "$2"; }
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
snap() { sql "select (select count(*) from v1_records),(select count(*) from v1_values),(select count(*) from v1_mcp_subjects),(select count(*) from v1_devices where revoked_at is null)"; }

prepare() {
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
EOF
  cat > "$OVR" <<EOF
services:
  api-v1:
    ports: !override
      - "127.0.0.1:${S5A_API_PORT:-28083}:8003"
  product-mcp:
    ports: !override
      - "127.0.0.1:${S5A_MCP_PORT:-28090}:8090"
EOF
  cp "$REPO/compose.production.yaml" "$RL/"
}

wait_healthy() {
  for _ in $(seq 1 60); do
    curl -fsS "$API/health" >/dev/null 2>&1 && curl -fsS "$MCP/healthz" >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}

cmd_up() {
  prepare
  # Build the ops-profile images too: a plain `up --build` leaves a stale ops image.
  "${C[@]}" --profile ops build -q >/dev/null 2>&1
  "${C[@]}" up -d --quiet-pull >/dev/null 2>&1
  wait_healthy && ok "stack healthy (api-v1 /health, product-mcp /healthz)" || ng "stack not healthy"
}

cmd_check() {
  local binds; binds="$(ss -ltnH | awk '{print $4}' | grep -E ":(${S5A_API_PORT:-28083}|${S5A_MCP_PORT:-28090})$" | sort -u | tr '\n' ' ')"
  [[ "$binds" =~ ^(127\.0\.0\.1:[0-9]+\ )+$ ]] && ok "loopback-only bind: $binds" || ng "bind: $binds"
  local svcs; svcs="$("${C[@]}" config --services | sort | tr '\n' ' ')"
  [ "$svcs" = "api-v1 db db-setup product-mcp " ] && ok "no PoC services ($svcs)" || ng "services: $svcs"
  local envs; envs="$("${C[@]}" exec -T api-v1 python -c 'import os;print(" ".join(sorted(k for k in os.environ if k.startswith(("DATABASE","ROMLOGGER","MCP","INGEST","AGENT","READ","POSTGRES")))))')"
  [ "$envs" = "DATABASE_URL ROMLOGGER_ENABLE_COMMAND_CLAIM ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY" ] \
    && ok "api-v1 env allowlist" || ng "api-v1 env: $envs"
  "${C[@]}" exec -T product-mcp python -c 'import os,sys;sys.exit(any(k in os.environ for k in ("POSTGRES_PASSWORD","INGEST_TOKEN","AGENT_TOKEN","MCP_TOKEN","ROMLOGGER_APP_DB_PASSWORD")))' \
    && ok "product-mcp gets no owner/app/PoC secrets" || ng "product-mcp env leak"
  local who='import os,psycopg;print(psycopg.connect(os.environ["DATABASE_URL"]).execute("select current_user").fetchone()[0])'
  [ "$("${C[@]}" exec -T api-v1 python -c "$who")" = romlogger_app ] && ok "api-v1 runs as romlogger_app" || ng "api-v1 role"
  [ "$("${C[@]}" exec -T product-mcp python -c "$who")" = romlogger_mcp ] && ok "product-mcp runs as romlogger_mcp" || ng "product-mcp role"
  [ "$("${C[@]}" exec -T api-v1 python -c 'import os;print(os.environ["ROMLOGGER_ENABLE_COMMAND_CLAIM"],os.environ["ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"])')" = "false false" ] \
    && ok "claim / simulated delivery off" || ng "claim flags"
  "${OPS[@]}" ops 2>/dev/null | grep -q 'schema is current' && ok "migrate check" || ng "migrate check"
  "${OPS[@]}" ops python -m product_v1.db_roles check 2>/dev/null | grep -q '"status": "ok"' && ok "db_roles check" || ng "db_roles check"
  local init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"s5a","version":"0"}}}'
  [ "$(code -X POST "$MCP/mcp" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d "$init")" = 401 ] \
    && ok "unauthenticated MCP 401" || ng "unauthenticated MCP"
  [ "$(code -X POST "$API/api/agent/v1/status" -H 'Content-Type: application/json' -d '{}')" = 401 ] && ok "unauthenticated device API 401" || ng "unauth API"
  [ "$(code -X POST "$API/api/agent/v1/status" -H 'Authorization: Bearer wrong' -H 'Content-Type: application/json' -d '{}')" = 401 ] && ok "wrong token 401" || ng "wrong token"

  # Devices on two synthetic vehicles (token files stay in $S5A_WORK, never printed).
  "${OPS[@]}" ops python -m product_v1.admin --display-name 'Synthetic vehicle S5A-A' 2>/dev/null > "$S5A_WORK/devA.json"
  "${OPS[@]}" ops python -m product_v1.admin --display-name 'Synthetic vehicle S5A-B' 2>/dev/null > "$S5A_WORK/devB.json"
  local A="$S5A_WORK/devA.json" B="$S5A_WORK/devB.json" out
  out="$(RL_DEVICE_TOKEN="$(jget "$A" device_token)" python3 "$REPO/scripts/acceptance/synthetic_client.py" --base-url "$API" \
        --device-id "$(jget "$A" device_id)" --vehicle-id "$(jget "$A" vehicle_id)")"
  echo "$out" | python3 -c 'import json,sys;d=json.load(sys.stdin);print("     batches",[(b["status"],b["inserted"],b["duplicates"]) for b in d["batches"]],"replay",d["replay"]);sys.exit(0 if d["ok"] else 1)' \
    && ok "synthetic client: profiles/capabilities/ECU+GNSS+IMU ACK, lost-ACK replay all duplicate" || ng "synthetic client"
  out="$(RL_DEVICE_TOKEN="$(jget "$A" device_token)" python3 "$REPO/scripts/acceptance/synthetic_client.py" --base-url "$API" \
        --device-id "$(jget "$A" device_id)" --vehicle-id "$(jget "$B" vehicle_id)" --batches 1 || true)"
  echo "$out" | python3 -c 'import json,sys;d=json.load(sys.stdin);sys.exit(0 if set(d["profiles"].values())=={403} and d["batches"][0]["status"]==403 else 1)' \
    && ok "other vehicle write 403" || ng "other vehicle write"
  local old new
  old="$(jget "$B" device_token)"
  "${OPS[@]}" ops python -m product_v1.credentials rotate --device-id "$(jget "$B" device_id)" 2>/dev/null > "$S5A_WORK/devB_rot.json"
  new="$(python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));print(d.get("device_token") or d.get("token"))' "$S5A_WORK/devB_rot.json")"
  [ "$(code -H "Authorization: Bearer $old" "$API/api/agent/v1/telemetry/recent")" = 401 ] \
    && [ "$(code -H "Authorization: Bearer $new" "$API/api/agent/v1/telemetry/recent")" = 200 ] \
    && ok "rotation: old 401 / new 200" || ng "rotation"
  "${OPS[@]}" ops python -m product_v1.credentials revoke --device-id "$(jget "$B" device_id)" >/dev/null 2>&1
  [ "$(code -H "Authorization: Bearer $new" "$API/api/agent/v1/telemetry/recent")" = 401 ] && ok "revoked 401" || ng "revoke"
  "${OPS[@]}" mcp-admin add-subject --subject 'https://issuer.s5a.invalid|s5a-user' --label s5a --actor s5a >/dev/null 2>&1 \
    && ok "MCP grant subject added (synthetic)" || ng "mcp-admin"
  local leaks; leaks="$("${C[@]}" logs api-v1 product-mcp 2>&1 | grep -cE "0\.123456|0\.654321|$old|$new|Bearer" || true)"
  [ "$leaks" = 0 ] && ok "no coordinates/tokens in logs" || ng "log leak count=$leaks"
}

cmd_load() {  # $1 = synthetic minutes
  local A="$S5A_WORK/devA.json" ids b0 b1 r0 r1
  ids="$("${C[@]}" ps -q db api-v1 product-mcp | tr '\n' ' ')"
  echo "idle:"; docker stats --no-stream --format '  {{.Name}} {{.CPUPerc}} {{.MemUsage}}' $ids
  sql checkpoint >/dev/null; b0="$(sql "select pg_database_size('romlogger')")"; r0="$(sql 'select count(*) from v1_records')"
  ( while sleep 2; do docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' $ids; done ) > "$S5A_WORK/stats.txt" 2>/dev/null &
  local sp=$!
  RL_DEVICE_TOKEN="$(jget "$A" device_token)" python3 "$REPO/scripts/s5a/lab_load.py" "$REPO" "$API" \
    "$(jget "$A" device_id)" "$(jget "$A" vehicle_id)" "${1:-10}"
  kill "$sp"; wait "$sp" 2>/dev/null || true
  sql checkpoint >/dev/null; b1="$(sql "select pg_database_size('romlogger')")"; r1="$(sql 'select count(*) from v1_records')"
  echo "db_size_before=$b0 db_size_after=$b1 delta=$((b1-b0)) records_before=$r0 records_after=$r1"
  sql "select relname, pg_total_relation_size(relid), pg_indexes_size(relid), n_live_tup from pg_stat_user_tables order by 2 desc limit 4"
  echo "peak during load:"
  for n in $(awk '{print $1}' "$S5A_WORK/stats.txt" | sort -u); do
    grep "^$n " "$S5A_WORK/stats.txt" | sort -k2 -g -r | head -1 | sed 's/^/  /'
  done
  docker system df -v 2>/dev/null | grep "${P}_pgdata" | awk '{print "  pgdata volume", $NF}'
}

cmd_backup() {
  local dump pw src dst
  COMPOSE_PROJECT_NAME="$P" ROMLOGGER_DIR="$RL" BACKUP_DIR="$S5A_WORK/backup" KEEP=2 \
    ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST=1 "$REPO/scripts/ops/romlogger_backup.sh"
  dump="$(ls -t "$S5A_WORK"/backup/romlogger_*.dump | head -1)"
  "${C[@]}" exec -T db dropdb -U romlogger --if-exists rl_restore
  "${C[@]}" exec -T db createdb -U romlogger rl_restore
  "${C[@]}" exec -T db pg_restore -U romlogger -d rl_restore --no-owner --no-privileges --exit-on-error --single-transaction < "$dump" \
    && ok "restore into empty rl_restore" || ng "restore"
  pw="$(grep '^POSTGRES_PASSWORD=' "$ENVF" | cut -d= -f2)"
  src="postgresql://romlogger:$pw@db:5432/romlogger"; dst="postgresql://romlogger:$pw@db:5432/rl_restore"
  "${OPS[@]}" ops python scripts/acceptance/disposable_pg.py digest --url "$src" 2>/dev/null > "$S5A_WORK/a.json"
  "${OPS[@]}" ops python scripts/acceptance/disposable_pg.py digest --url "$dst" 2>/dev/null > "$S5A_WORK/b.json"
  python3 "$REPO/scripts/acceptance/disposable_pg.py" compare "$S5A_WORK/a.json" "$S5A_WORK/b.json" \
    && ok "digest compare (per-table count + md5)" || ng "digest compare"
  "${OPS[@]}" -e DATABASE_URL="$dst" ops python -m product_v1.migrate check 2>/dev/null | grep -q 'schema is current' \
    && ok "migrate check on restored DB" || ng "migrate check restored"
  local before; before="$(sql 'select count(*) from v1_records' rl_restore)"
  if "${C[@]}" exec -T db pg_restore -U romlogger -d rl_restore --no-owner --no-privileges --exit-on-error --single-transaction < "$dump" >/dev/null 2>&1; then
    ng "restore into non-empty DB unexpectedly succeeded"
  else
    [ "$(sql 'select count(*) from v1_records' rl_restore)" = "$before" ] && ok "restore into non-empty DB fails, contents unchanged ($before records)" || ng "non-empty restore changed data"
  fi
  "${C[@]}" exec -T db dropdb -U romlogger rl_restore
}

cmd_restart() {
  local b a A="$S5A_WORK/devA.json"
  b="$(snap)"
  "${C[@]}" restart api-v1 product-mcp >/dev/null 2>&1
  "${C[@]}" down >/dev/null 2>&1
  "${C[@]}" up -d >/dev/null 2>&1
  wait_healthy && ok "healthy after restart + down/up" || ng "not healthy after restart"
  a="$(snap)"
  [ "$a" = "$b" ] && ok "data kept across restart+down/up (records|values|mcp_subjects|active_devices = $a)" || ng "persist $b -> $a"
  "${OPS[@]}" ops python -m product_v1.db_roles check 2>/dev/null | grep -q '"status": "ok"' && ok "db_roles check after restart" || ng "roles after restart"
  [ "$(code -H "Authorization: Bearer $(jget "$A" device_token)" "$API/api/agent/v1/telemetry/recent")" = 200 ] && ok "device token valid after restart" || ng "token after restart"
  RL_DEVICE_TOKEN="$(jget "$A" device_token)" python3 "$REPO/scripts/s5a/lab_load.py" "$REPO" "$API" \
    "$(jget "$A" device_id)" "$(jget "$A" vehicle_id)" 1 >/dev/null
  [ "$(snap)" = "$a" ] && ok "resend of committed records after restart = duplicates only" || ng "resend changed counts"
  COMPOSE_PROJECT_NAME="$P" ROMLOGGER_DIR="$RL" BACKUP_DIR="$S5A_WORK/backup" API_URL="$API/health" MCP_URL="$MCP/healthz" \
    ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST=1 \
    "$REPO/scripts/ops/romlogger_healthcheck.sh" >/dev/null && ok "romlogger_healthcheck.sh" || ng "healthcheck"
  docker inspect --format '{{.HostConfig.LogConfig.Type}} {{index .HostConfig.LogConfig.Config "max-size"}} {{.HostConfig.ReadonlyRootfs}}' \
    $("${C[@]}" ps -q api-v1 product-mcp) | sort -u | grep -qx 'json-file 10m true' && ok "log rotation 10m + read-only rootfs" || ng "logging/rootfs"
}

cmd_down() {
  "${C[@]}" --profile ops down -v --rmi local >/dev/null 2>&1 && ok "project $P removed (containers, volumes, local images)"
}

"cmd_${1:?up|check|load|backup|restart|down}" "${@:2}"
exit "$FAILED"
