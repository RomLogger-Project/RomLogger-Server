#!/usr/bin/env bash
# Minimal liveness / disk check for the production host (S5-B). Exit 0 = OK, 1 = alert.
# Run from a systemd timer or cron every 5 minutes; failures go to the journal / cron mail
# (or pipe the output to any notifier you already use). Prints no secrets.
#
#   ROMLOGGER_DIR=/opt/romlogger DISK_PATHS="/ /var/lib/docker /var/backups/romlogger" \
#   DISK_MAX_PCT=80 scripts/ops/romlogger_healthcheck.sh
set -uo pipefail

: "${ROMLOGGER_DIR:?set ROMLOGGER_DIR}"
DISK_PATHS="${DISK_PATHS:-/}"
DISK_MAX_PCT="${DISK_MAX_PCT:-80}"
API_URL="${API_URL:-http://127.0.0.1:18083/health}"
MCP_URL="${MCP_URL:-http://127.0.0.1:18090/healthz}"
compose=(docker compose -f "$ROMLOGGER_DIR/compose.production.yaml" --env-file "$ROMLOGGER_DIR/.env.production")
fail=0
alert() { echo "ALERT: $*"; fail=1; }

curl -fsS -m 5 -o /dev/null "$API_URL" || alert "api-v1 health failed"
curl -fsS -m 5 -o /dev/null "$MCP_URL" || alert "product-mcp healthz failed (DB/grants unreachable?)"
"${compose[@]}" exec -T db pg_isready -q -U romlogger -d romlogger || alert "PostgreSQL not ready"

for svc in db api-v1 product-mcp; do
  state="$("${compose[@]}" ps --format '{{.State}}' "$svc" 2>/dev/null | head -1)"
  [ "$state" = "running" ] || alert "$svc state=${state:-absent}"
done

for p in $DISK_PATHS; do
  [ -e "$p" ] || continue
  pct="$(df -P "$p" | awk 'NR==2 {gsub("%","",$5); print $5}')"
  [ "${pct:-100}" -lt "$DISK_MAX_PCT" ] || alert "disk $p at ${pct}% (limit ${DISK_MAX_PCT}%)"
done

# Newest COMPLETED ENCRYPTED backup (romlogger_*.dump.age) must be younger than 26 hours
# when BACKUP_DIR is given. Plaintext dumps and *.partial never count, except plaintext
# with ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST=1 (synthetic CI/Lab only).
if [ -n "${BACKUP_DIR:-}" ]; then
  if [ "${ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST:-}" = "1" ]; then pattern='romlogger_*.dump'
  else pattern='romlogger_*.dump.age'; fi
  newest="$(find "$BACKUP_DIR" -maxdepth 1 -type f -name "$pattern" -mmin -1560 | head -1)"
  [ -n "$newest" ] || alert "no completed $pattern newer than 26h in BACKUP_DIR"
fi

[ "$fail" -eq 0 ] && echo "ok"
exit "$fail"
