#!/usr/bin/env bash
# Local (non-public) test of the nginx ingress against a running product stack.
#
#   WORK=/scratch/dir ROMLOGGER_DIR=<dir with compose.production.yaml + .env.production> \
#   COMPOSE_PROJECT_NAME=<product project> API_UPSTREAM_PORT=28083 MCP_UPSTREAM_PORT=28090 \
#   deploy/ingress/local_ingress_test.sh
#
# * Dummy hostnames only (api/mcp.example.invalid); nginx on 127.0.0.1:28080 (project
#   rr-ingress-test). No tunnel, no DNS, nothing public.
# * A throwaway TLS stub on 127.0.0.1:28443 (self-signed, mcp.localhost) plays the role of
#   the Cloudflare edge: it overwrites CF-Connecting-IP, so check_ingress_log.sh can run over
#   https locally. This is a LOCAL check, not the real-ingress gate (#16).
# * Prints status codes only. `down` at the end removes only rr-ingress-test containers.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
: "${WORK:?set WORK}"; : "${ROMLOGGER_DIR:?set ROMLOGGER_DIR}"
mkdir -p "$WORK"
APIH=api.example.invalid; MCPH=mcp.example.invalid; PORT=28080
FAILED=0; ok() { echo "PASS $*"; }; ng() { echo "FAIL $*"; FAILED=1; }
code() { curl -s -o /dev/null -m 10 -w '%{http_code}' "$@"; }
G=(docker compose -p rr-ingress-test -f "$HERE/compose.ingress.yaml")
export API_HOST=$APIH MCP_HOST=$MCPH INGRESS_PORT=$PORT REGISTER_RATE=1r/m REGISTER_BURST=5
export API_UPSTREAM_PORT="${API_UPSTREAM_PORT:-28083}" MCP_UPSTREAM_PORT="${MCP_UPSTREAM_PORT:-28090}"

"${G[@]}" up -d nginx >/dev/null 2>&1
for _ in $(seq 1 20); do [ "$(code -H "Host: $MCPH" "http://127.0.0.1:$PORT/healthz")" = 200 ] && break; sleep 1; done
"${G[@]}" exec -T nginx nginx -t >/dev/null 2>&1 && ok "nginx -t" || ng "nginx -t"

binds="$(ss -ltnH | awk '{print $4}' | grep -E ":$PORT$" | sort -u | tr '\n' ' ')"
[ "$binds" = "127.0.0.1:$PORT " ] && ok "nginx listens on loopback only ($binds)" || ng "bind: $binds"

# Host-based routing / allowlist
A="http://127.0.0.1:$PORT"
t() { local want="$1" desc="$2"; shift 2; local got; got="$(code "$@")"; [ "$got" = "$want" ] && ok "$desc -> $got" || ng "$desc -> $got (want $want)"; }
t 200 "api host /health"                      -H "Host: $APIH" "$A/health"
t 401 "api host telemetry/recent unauth"      -H "Host: $APIH" "$A/api/agent/v1/telemetry/recent"
t 401 "api host POST status unauth"           -X POST -H "Host: $APIH" -H 'Content-Type: application/json' -d '{}' "$A/api/agent/v1/status"
t 404 "api host /healthz (MCP path) blocked"  -H "Host: $APIH" "$A/healthz"
t 404 "api host /mcp blocked"                 -X POST -H "Host: $APIH" "$A/mcp"
t 404 "api host /docs blocked"                -H "Host: $APIH" "$A/docs"
t 200 "mcp host /healthz"                     -H "Host: $MCPH" "$A/healthz"
t 200 "mcp host AS metadata"                  -H "Host: $MCPH" "$A/.well-known/oauth-authorization-server"
t 200 "mcp host PRM metadata"                 -H "Host: $MCPH" "$A/.well-known/oauth-protected-resource/mcp"
init='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}'
t 401 "mcp host POST /mcp unauth"             -X POST -H "Host: $MCPH" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d "$init" "$A/mcp"
t 404 "mcp host device API blocked"           -H "Host: $MCPH" "$A/api/agent/v1/telemetry/recent"
t 404 "mcp host /health (API path) blocked"   -H "Host: $MCPH" "$A/health"
curl -s -o /dev/null -m 5 -H "Host: other.invalid" "$A/health"; rc=$?
[ "$rc" = 52 ] && ok "unknown Host -> connection closed (444)" || ng "unknown Host curl rc=$rc"

# /register rate limit (per CF-Connecting-IP supplied by the trusted loopback hop)
reg() { code -X POST -H "Host: $MCPH" -H "CF-Connecting-IP: $1" -H 'Content-Type: application/json' \
          -d '{"client_name":"ingress-test","redirect_uris":["https://chatgpt.com/connector_platform_oauth_redirect"],"token_endpoint_auth_method":"none"}' "$A/register"; }
codes=""; for i in $(seq 1 8); do codes="$codes $(reg 192.0.2.10)"; done
n429="$(echo "$codes" | tr ' ' '\n' | grep -c '^429$')"
[ "$n429" -ge 2 ] && [ "$(echo "$codes" | awk '{print $1}')" != 429 ] && ok "/register burst from one client: 429 after burst ($codes )" || ng "/register codes:$codes"
[ "$(reg 192.0.2.20)" != 429 ] && ok "/register from another client IP not limited" || ng "per-IP key"

# Streaming / buffering: a stub upstream streams 5 chunks 1 s apart, then 3 MiB.
cat > "$WORK/stream_stub.py" <<'EOF'
import http.server, time, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.send_response(200); self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
        def chunk(b): self.wfile.write(b"%x\r\n%s\r\n" % (len(b), b)); self.wfile.flush()
        for i in range(5): chunk(b"data: tick %d\n\n" % i); time.sleep(1)
        chunk(b"x" * (3 * 1024 * 1024)); self.wfile.write(b"0\r\n\r\n")
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
EOF
python3 "$WORK/stream_stub.py" 28099 & stub=$!
S=(docker compose -p rr-ingress-stream -f "$HERE/compose.ingress.yaml")
INGRESS_PORT=28081 MCP_UPSTREAM_PORT=28099 "${S[@]}" up -d nginx >/dev/null 2>&1; sleep 2
out="$(curl -s -N -m 20 -X POST -H "Host: $MCPH" -o "$WORK/stream.out" -w '%{time_starttransfer} %{time_total} %{size_download}' http://127.0.0.1:28081/mcp)"
read -r ttfb total size <<<"$out"
python3 -c "import sys;t,T,s=map(float,sys.argv[1:]);sys.exit(0 if t<1.5 and T>=4 and s>3*1024*1024 else 1)" "$ttfb" "$total" "$size" \
  && ok "/mcp unbuffered streaming (first byte ${ttfb}s, total ${total}s, ${size} B passed)" || ng "streaming ttfb=$ttfb total=$total size=$size"
"${S[@]}" exec -T nginx sh -c 'nginx -T 2>/dev/null' | grep -q 'proxy_read_timeout 300s' && ok "/mcp read timeout 300s" || ng "timeout"
"${S[@]}" down >/dev/null 2>&1; kill "$stub" 2>/dev/null

# Local TLS stub as stand-in for the Cloudflare edge, then the #106 log checker.
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=mcp.localhost" \
  -addext "subjectAltName=DNS:mcp.localhost" -keyout "$WORK/tls.key" -out "$WORK/tls.crt" >/dev/null 2>&1
chmod 644 "$WORK/tls.key" "$WORK/tls.crt"   # throwaway, read by the stub container
cat > "$WORK/tls_stub.conf" <<EOF
server {
  listen 127.0.0.1:28443 ssl; server_name mcp.localhost;
  ssl_certificate /stub/tls.crt; ssl_certificate_key /stub/tls.key;
  access_log off;
  location / { proxy_pass http://127.0.0.1:$PORT; proxy_set_header Host $MCPH;
               proxy_set_header CF-Connecting-IP \$remote_addr; proxy_buffering off; }
}
EOF
docker rm -f rr-ingress-test-tlsstub >/dev/null 2>&1
docker run -d --name rr-ingress-test-tlsstub --network host -v "$WORK:/stub:ro" \
  -v "$WORK/tls_stub.conf:/etc/nginx/conf.d/default.conf:ro" nginx:stable-alpine@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce >/dev/null
sleep 2
: > "$WORK/ingress_nginx.log"
"${G[@]}" logs -f --no-color --no-log-prefix nginx > "$WORK/ingress_nginx.log" 2>&1 & lp=$!
sleep 1
CURL_CA_BUNDLE="$WORK/tls.crt" MCP_PUBLIC_URL=https://mcp.localhost:28443 LOG_FILES="$WORK/ingress_nginx.log" \
  ROMLOGGER_DIR="$ROMLOGGER_DIR" "$REPO/scripts/ops/check_ingress_log.sh"; rc=$?
[ "$rc" = 0 ] && ok "check_ingress_log.sh over local TLS stub (exit 0, nginx + product-mcp logs)" || ng "check_ingress_log.sh exit $rc"
# Forged CF-Connecting-IP sent to the edge stand-in is overwritten (all share one bucket).
codes=""; for i in 1 2 3 4 5 6 7 8; do codes="$codes $(code --cacert "$WORK/tls.crt" -X POST -H "CF-Connecting-IP: 198.51.100.$i" \
  -H 'Content-Type: application/json' -d '{"client_name":"x","redirect_uris":["https://chatgpt.com/connector_platform_oauth_redirect"]}' https://mcp.localhost:28443/register)"; done
echo "$codes" | grep -q 429 && ok "forged CF-Connecting-IP via edge stand-in does not bypass limit ($codes )" || ng "forged header bypass:$codes"
# Error-log path: upstream down on the MCP host must not log the query string.
marker="RLERR$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')"
E=(docker compose -p rr-ingress-err -f "$HERE/compose.ingress.yaml")
INGRESS_PORT=28082 MCP_UPSTREAM_PORT=28098 API_UPSTREAM_PORT=28097 "${E[@]}" up -d nginx >/dev/null 2>&1; sleep 2
c1="$(code -H "Host: $MCPH" "http://127.0.0.1:28082/auth/callback?code=$marker&state=$marker")"
c2="$(code -H "Host: $APIH" "http://127.0.0.1:28082/api/agent/v1/telemetry/recent?q=$marker")"
sleep 1
elog="$("${E[@]}" logs --no-color nginx 2>&1)"
echo "$elog" | grep -q "$marker" && n_api=1 || n_api=0
if ! echo "$elog" | grep "$marker" | grep -q "$MCPH"; then ok "upstream-down error on MCP host: no query in logs (status $c1)"; else ng "MCP error log leaks query"; fi
echo "     note: API host error log (warn) contains the request line on upstream failure: $([ $n_api = 1 ] && echo yes || echo no) (status $c2; no OAuth/token data on that host)"
"${E[@]}" down >/dev/null 2>&1

kill "$lp" 2>/dev/null; docker rm -f rr-ingress-test-tlsstub >/dev/null 2>&1
"${G[@]}" down >/dev/null 2>&1 && echo "cleanup: rr-ingress-test removed"
rm -f "$WORK/tls.key"
exit "$FAILED"
