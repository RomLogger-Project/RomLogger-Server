#!/usr/bin/env bash
# Public-readiness check (S5-B, gate #16): OAuth query strings, Authorization/Cookie headers
# and request bodies must not appear in any access/application log.
#
#   MCP_PUBLIC_URL=https://mcp.example.net LOG_FILES="/var/log/nginx/mcp_access.log /var/log/nginx/error.log" \
#   ROMLOGGER_DIR=/opt/romlogger scripts/ops/check_ingress_log.sh
#
# Sends synthetic requests carrying a random marker (never a real code/token) to the OAuth
# and MCP paths through the TLS entry, then searches LOG_FILES and the product-mcp
# container logs for it.
#
# Exit codes (unverified is never reported as ok):
#   0 = every request reached the service, every log was read, marker absent everywhere
#   1 = marker found in a log (public exposure BLOCKED)
#   2 = usage error or NOT VERIFIED (entry unreachable / TLS failure / no HTTP response /
#       service health not confirmed / a log could not be read or fetched)
set -uo pipefail

die2() { echo "NOT VERIFIED: $*" >&2; exit 2; }

: "${MCP_PUBLIC_URL:?set MCP_PUBLIC_URL (https origin of the MCP host)}"
: "${LOG_FILES:?set LOG_FILES (space-separated access/error log files of the TLS entry)}"
: "${ROMLOGGER_DIR:?set ROMLOGGER_DIR (product-mcp container logs are required)}"
case "$MCP_PUBLIC_URL" in https://*) ;; *) die2 "MCP_PUBLIC_URL must be an https:// origin";; esac

marker="RLDUMMY$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
base="${MCP_PUBLIC_URL%/}"
q="code=${marker}&state=${marker}&client_id=${marker}&redirect_uri=https%3A%2F%2F${marker}.invalid%2Fcb"

# One request: curl must succeed at the transport level (DNS/TCP/TLS) and return an HTTP
# status. Any HTTP status (including the expected 4xx) counts as "reached".
send() {
  local code rc
  code="$(curl -sS -o /dev/null -m 10 -w '%{http_code}' "$@")"; rc=$?
  [ "$rc" -eq 0 ] || die2 "curl failed (exit $rc) for a request to ${base}"
  case "$code" in [1-5][0-9][0-9]) ;; *) die2 "no HTTP response (status '$code') from ${base}";; esac
}

# The entry must route to product-mcp itself: its health endpoint answers 200.
health="$(curl -sS -o /dev/null -m 10 -w '%{http_code}' "${base}/healthz")"; rc=$?
[ "$rc" -eq 0 ] || die2 "curl failed (exit $rc) for ${base}/healthz"
[ "$health" = "200" ] || die2 "${base}/healthz returned '$health' (not the product-mcp service?)"

for path in "/auth/callback?${q}" "/authorize?${q}&response_type=code" "/consent?${q}" "/mcp?${q}"; do
  send -H "Authorization: Bearer ${marker}" -H "Cookie: s=${marker}" "${base}${path}"
done
send -X POST -H "Authorization: Basic ${marker}" \
  -d "grant_type=authorization_code&code=${marker}&code_verifier=${marker}" "${base}/token"
send -X POST -H 'Content-Type: application/json' \
  -d "{\"client_name\":\"${marker}\",\"redirect_uris\":[\"https://${marker}.invalid/cb\"]}" "${base}/register"
sleep "${CHECK_INGRESS_SETTLE_SECONDS:-3}"

# search FILE: 0 = marker found, 1 = absent, anything else = could not search.
search() { grep -qF -- "$marker" "$1"; }

found=0
for f in $LOG_FILES; do
  [ -f "$f" ] && [ -r "$f" ] || die2 "cannot read log file $f"
  search "$f"; rc=$?
  case "$rc" in
    0) echo "FOUND in $f"; found=1;;
    1) ;;
    *) die2 "could not search $f (grep exit $rc)";;
  esac
done

# product-mcp logs: fetch to a file first so a fetch failure is never mistaken for
# "marker absent". Empty output (logging suppressed) is fine.
tmp="$(mktemp)"; trap 'rm -f "$tmp"' EXIT
docker compose -f "$ROMLOGGER_DIR/compose.production.yaml" --env-file "$ROMLOGGER_DIR/.env.production" \
  logs --no-color --since 10m product-mcp > "$tmp" 2>&1; rc=$?
[ "$rc" -eq 0 ] || die2 "could not fetch product-mcp container logs (docker exit $rc)"
search "$tmp"; rc=$?
case "$rc" in
  0) echo "FOUND in product-mcp container logs"; found=1;;
  1) ;;
  *) die2 "could not search product-mcp logs (grep exit $rc)";;
esac

if [ "$found" -eq 0 ]; then echo "ok: synthetic OAuth query/header/body marker not logged"; fi
exit "$found"
