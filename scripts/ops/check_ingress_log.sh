#!/usr/bin/env bash
# Public-readiness check (S5-B): OAuth query strings, Authorization/Cookie headers and
# request bodies must not appear in any access/application log.
#
#   MCP_PUBLIC_URL=https://mcp.example.net LOG_FILES="/var/log/nginx/mcp_access.log" \
#   ROMLOGGER_DIR=/opt/romlogger scripts/ops/check_ingress_log.sh
#
# Sends synthetic requests carrying a random marker (never a real code/token) to the OAuth
# and MCP paths, then searches LOG_FILES and the product-mcp container logs for it.
# Exit 0 = marker absent everywhere, 1 = marker found (public exposure BLOCKED), 2 = usage.
set -uo pipefail
: "${MCP_PUBLIC_URL:?set MCP_PUBLIC_URL (https origin of the MCP host)}"
: "${LOG_FILES:?set LOG_FILES (space-separated access/error log files of the TLS entry)}"
marker="RLDUMMY$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
base="${MCP_PUBLIC_URL%/}"
q="code=${marker}&state=${marker}&client_id=${marker}&redirect_uri=https%3A%2F%2F${marker}.invalid%2Fcb"

for path in "/auth/callback?${q}" "/authorize?${q}&response_type=code" "/consent?${q}" "/mcp?${q}"; do
  curl -s -o /dev/null -m 10 -H "Authorization: Bearer ${marker}" -H "Cookie: s=${marker}" "${base}${path}" || true
done
curl -s -o /dev/null -m 10 -X POST -H "Authorization: Basic ${marker}" \
  -d "grant_type=authorization_code&code=${marker}&code_verifier=${marker}" "${base}/token" || true
curl -s -o /dev/null -m 10 -X POST -H 'Content-Type: application/json' \
  -d "{\"client_name\":\"${marker}\",\"redirect_uris\":[\"https://${marker}.invalid/cb\"]}" "${base}/register" || true
sleep 3

found=0
for f in $LOG_FILES; do
  [ -r "$f" ] || { echo "cannot read $f" >&2; exit 2; }
  if grep -q "$marker" "$f"; then echo "FOUND in $f"; found=1; fi
done
if [ -n "${ROMLOGGER_DIR:-}" ]; then
  if docker compose -f "$ROMLOGGER_DIR/compose.production.yaml" --env-file "$ROMLOGGER_DIR/.env.production" \
       logs --since 5m product-mcp 2>&1 | grep -q "$marker"; then
    echo "FOUND in product-mcp container logs"; found=1
  fi
fi
if [ "$found" -eq 0 ]; then echo "ok: synthetic OAuth query/header/body marker not logged"; fi
exit "$found"
