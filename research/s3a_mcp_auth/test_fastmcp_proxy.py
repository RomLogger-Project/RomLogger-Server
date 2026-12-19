"""Candidate B tests: full OAuth 2.1 code+PKCE flow through FastMCP OAuthProxy with a dummy
upstream OIDC IdP (oidc-provider-mock). The test client emulates what ChatGPT does per the
OpenAI docs (PRM discovery, AS metadata, DCR, PKCE S256, resource parameter). It is NOT ChatGPT."""
import base64
import hashlib
import html
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import jwt
import pytest

pytest.importorskip("fastmcp", reason="candidate B needs its own venv (requirements-fastmcp.txt)")
from key_value.aio.stores.memory import MemoryStore
from mcp.server.auth.provider import AccessToken
from oidc_provider_mock import run_server_in_thread

from conftest import ServerThread, free_port
from fastmcp_proxy_server import build, build_azure

CHATGPT_CB = "https://chatgpt.com/connector_platform_oauth_redirect"
HDR = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "spike", "version": "0"}}}
TTL = 4


class UserinfoVerifier:
    """Test stand-in for upstream token validation (mock issues opaque tokens).
    In production AzureProvider uses JWKS/iss/aud validation of Entra v2 tokens."""

    def __init__(self, userinfo_url):
        self.url = userinfo_url

    async def verify_token(self, token):
        async with httpx.AsyncClient() as c:
            r = await c.get(self.url, headers={"Authorization": f"Bearer {token}"})
        if r.status_code != 200:
            return None
        return AccessToken(token=token, client_id="upstream", scopes=[], expires_at=int(time.time()) + 3600,
                           subject=r.json().get("sub"))

    required_scopes = []


@pytest.fixture(scope="module")
def env():
    with run_server_in_thread() as idp_srv:
        idp = f"http://localhost:{idp_srv.server_port}"
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        app = build(
            base_url=base,
            upstream={"authorization_endpoint": f"{idp}/oauth2/authorize",
                      "token_endpoint": f"{idp}/oauth2/token",
                      "client_id": "static-upstream-client", "client_secret": "dummy-secret-for-test"},
            token_verifier=UserinfoVerifier(f"{idp}/userinfo"),
            storage=MemoryStore(), jwt_signing_key=secrets.token_urlsafe(32), access_ttl=TTL,
        ).http_app(path="/mcp", stateless_http=True, json_response=True)
        with ServerThread(app, port):
            yield {"base": base, "url": f"{base}/mcp", "idp": idp}


def rpc(env, token, body):
    h = dict(HDR)
    if token:
        h["Authorization"] = f"Bearer {token}"
    return httpx.post(env["url"], headers=h, json=body, timeout=10)


def run_flow(env):
    """Emulate the documented ChatGPT connector flow. Returns (token_response, observations)."""
    obs = {}
    r = rpc(env, None, INIT)
    obs["unauth_status"] = r.status_code
    obs["www"] = r.headers.get("www-authenticate", "")
    prm_url = re.search(r'resource_metadata="([^"]+)"', obs["www"]).group(1)
    prm = httpx.get(prm_url).json()
    obs["prm"] = prm
    as_base = prm["authorization_servers"][0].rstrip("/")
    asm = httpx.get(f"{as_base}/.well-known/oauth-authorization-server").json()
    obs["asm"] = asm
    reg = httpx.post(asm["registration_endpoint"], json={
        "redirect_uris": [CHATGPT_CB], "client_name": "spike-chatgpt-emulator",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "client_secret_post"}).json()
    obs["reg"] = reg
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    q = {"response_type": "code", "client_id": reg["client_id"], "redirect_uri": CHATGPT_CB,
         "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
         "resource": prm["resource"]}
    if prm.get("scopes_supported"):
        q["scope"] = " ".join(prm["scopes_supported"])
    with httpx.Client(follow_redirects=False, timeout=10) as browser:
        r = browser.get(f"{asm['authorization_endpoint']}?{urlencode(q)}")
        # proxy -> consent page (follow local redirects until HTML)
        while r.status_code in (302, 303, 307) and r.headers["location"].startswith(env["base"]):
            r = browser.get(r.headers["location"])
        page = r.text
        obs["consent_shown"] = "consentForm" in page
        fields = dict(re.findall(r'name="(txn_id|csrf_token)"\s+value="([^"]+)"', page))
        r = browser.post(str(r.url), data={**{k: html.unescape(v) for k, v in fields.items()}, "action": "approve"})
        up = r.headers["location"]
        obs["upstream_authorize"] = up
        assert up.startswith(env["idp"])
        r = browser.post(up, data={"sub": "synthetic-user"})  # dummy IdP login
        r = browser.get(r.headers["location"])  # proxy /auth/callback
        while r.headers["location"].startswith(env["base"]):
            r = browser.get(r.headers["location"])
        cb = urlparse(r.headers["location"])
        obs["final_redirect"] = f"{cb.scheme}://{cb.netloc}{cb.path}"
        cbq = parse_qs(cb.query)
        obs["callback_iss"] = cbq.get("iss")
        assert cbq["state"] == [state]
    tok = httpx.post(asm["token_endpoint"], data={
        "grant_type": "authorization_code", "code": cbq["code"][0], "redirect_uri": CHATGPT_CB,
        "code_verifier": verifier, "client_id": reg["client_id"], "client_secret": reg.get("client_secret", ""),
        "resource": prm["resource"]})
    obs["token_status"] = tok.status_code
    return tok.json(), obs


def test_full_flow_and_rejections(env):
    tok, obs = run_flow(env)
    # discovery / metadata
    assert obs["unauth_status"] == 401
    assert obs["prm"]["resource"].rstrip("/") == env["url"]
    assert "S256" in obs["asm"]["code_challenge_methods_supported"]
    assert obs["asm"].get("registration_endpoint")
    assert obs["asm"].get("client_id_metadata_document_supported") is True
    assert obs["asm"].get("authorization_response_iss_parameter_supported") is True
    assert obs["callback_iss"] == [obs["asm"]["issuer"]]  # RFC 9207 iss on the client callback
    assert obs["consent_shown"] is True
    assert obs["final_redirect"] == CHATGPT_CB
    assert obs["token_status"] == 200, tok
    at = tok["access_token"]
    claims = jwt.decode(at, options={"verify_signature": False})
    assert claims["aud"] in (env["url"], [env["url"]]) or env["url"] in str(claims["aud"])
    # initialize / tools/list / tools/call with the proxy-issued token
    r = rpc(env, at, INIT)
    assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "s3a-spike-proxy"
    r = rpc(env, at, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert [t["name"] for t in r.json()["result"]["tools"]] == ["get_synthetic_status"]
    r = rpc(env, at, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                      "params": {"name": "get_synthetic_status", "arguments": {}}})
    res = r.json()["result"]
    assert not res.get("isError") and res["structuredContent"]["source_kind"] == "synthetic"
    # rejections
    assert rpc(env, at[:-4] + ("AAAA" if not at.endswith("AAAA") else "BBBB"), INIT).status_code == 401  # tampered
    assert rpc(env, "opaque-upstream-or-random", INIT).status_code == 401  # passthrough/random rejected
    forged = jwt.encode({**claims, "exp": int(time.time()) + 600}, "attacker-key-" + "x" * 32, algorithm="HS256")
    assert rpc(env, forged, INIT).status_code == 401  # wrong signing key
    time.sleep(TTL + 2)
    assert rpc(env, at, INIT).status_code == 401  # expired proxy token


def test_azure_provider_offline_shape(tmp_path):
    """No network to Entra: only verify metadata and the upstream redirect the proxy would emit."""
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    app = build_azure(base_url=base, tenant_id="00000000-0000-0000-0000-000000000000",
                      client_id="11111111-1111-1111-1111-111111111111", client_secret="dummy",
                      identifier_uri="api://11111111-1111-1111-1111-111111111111",
                      storage=MemoryStore(), jwt_signing_key=secrets.token_urlsafe(32),
                      ).http_app(path="/mcp", stateless_http=True, json_response=True)
    with ServerThread(app, port):
        env = {"base": base, "url": f"{base}/mcp", "idp": "https://login.microsoftonline.com"}
        r = rpc(env, None, INIT)
        assert r.status_code == 401
        prm = httpx.get(re.search(r'resource_metadata="([^"]+)"', r.headers["www-authenticate"]).group(1)).json()
        assert prm["scopes_supported"] == ["telemetry.read"]  # client-facing scope; prefixed only upstream
        asm = httpx.get(f"{base}/.well-known/oauth-authorization-server").json()
        assert "S256" in asm["code_challenge_methods_supported"]
        assert asm["registration_endpoint"] and asm["client_id_metadata_document_supported"] is True
        reg = httpx.post(asm["registration_endpoint"], json={"redirect_uris": [CHATGPT_CB],
                         "token_endpoint_auth_method": "client_secret_post"}).json()
        v = secrets.token_urlsafe(48)
        ch = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
        q = {"response_type": "code", "client_id": reg["client_id"], "redirect_uri": CHATGPT_CB,
             "code_challenge": ch, "code_challenge_method": "S256", "state": "s",
             "resource": prm["resource"], "scope": " ".join(prm["scopes_supported"])}
        with httpx.Client(follow_redirects=False) as b:
            r = b.get(f"{asm['authorization_endpoint']}?{urlencode(q)}")
            while r.status_code in (302, 303, 307) and r.headers["location"].startswith(base):
                r = b.get(r.headers["location"])
            f = dict(re.findall(r'name="(txn_id|csrf_token)"\s+value="([^"]+)"', r.text))
            r = b.post(str(r.url), data={**{k: html.unescape(x) for k, x in f.items()}, "action": "approve"})
        up = urlparse(r.headers["location"])
        upq = parse_qs(up.query)
        assert up.netloc == "login.microsoftonline.com"
        assert up.path == "/00000000-0000-0000-0000-000000000000/oauth2/v2.0/authorize"
        assert "resource" not in upq  # AADSTS9010010 avoided: resource filtered, scopes carry audience
        assert "api://11111111-1111-1111-1111-111111111111/telemetry.read" in upq["scope"][0]
        assert upq["redirect_uri"] == [f"{base}/auth/callback"]  # single static redirect registered in Entra
        assert upq.get("code_challenge_method") == ["S256"]
