"""Candidate A tests: official SDK resource server + dummy JWKS IdP (test key generated per run)."""
import asyncio
import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from conftest import ServerThread, free_port
from sdk_rs_server import StaticBearerVerifier, JWTVerifier, build

ISSUER = "https://login.example.test/00000000-0000-0000-0000-000000000000/v2.0"  # Entra-shaped dummy
SCOPE = "telemetry.read"
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "spike", "version": "0"}}}
HDR = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def env():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="k1", use="sig", alg="RS256")
    idp_port, mcp_port = free_port(), free_port()
    idp = Starlette(routes=[Route("/keys", lambda r: JSONResponse({"keys": [jwk]}))])
    resource = f"http://127.0.0.1:{mcp_port}/mcp"
    verifier = JWTVerifier(jwks_url=f"http://127.0.0.1:{idp_port}/keys", issuer=ISSUER, audience=resource)
    app = build(resource_url=resource, issuer=ISSUER, verifier=verifier, required_scopes=[SCOPE]).streamable_http_app()

    def mint(*, k=key, kid="k1", iss=ISSUER, aud=resource, scp=SCOPE, exp_in=300):
        now = int(time.time())
        return jwt.encode({"iss": iss, "aud": aud, "sub": "synthetic-user", "azp": "dummy-client",
                           "scp": scp, "iat": now, "nbf": now - 5, "exp": now + exp_in},
                          k, algorithm="RS256", headers={"kid": kid})

    with ServerThread(idp, idp_port), ServerThread(app, mcp_port):
        yield {"url": resource, "mint": mint, "other": other, "base": f"http://127.0.0.1:{mcp_port}"}


def post(env, token=None, body=INIT):
    h = dict(HDR)
    if token:
        h["Authorization"] = f"Bearer {token}"
    return httpx.post(env["url"], headers=h, json=body, timeout=10)


def test_protected_resource_metadata(env):
    r = httpx.get(env["base"] + "/.well-known/oauth-protected-resource/mcp", timeout=10)
    assert r.status_code == 200
    m = r.json()
    assert m["resource"] == env["url"]
    assert m["authorization_servers"] == [ISSUER]
    assert m["scopes_supported"] == [SCOPE]


def test_no_token_401_with_resource_metadata(env):
    r = post(env)
    assert r.status_code == 401
    www = r.headers["www-authenticate"]
    assert www.startswith("Bearer ") and 'resource_metadata="' in www and "oauth-protected-resource/mcp" in www


@pytest.mark.parametrize("case", ["garbage", "wrong_key", "wrong_iss", "wrong_aud", "expired"])
def test_bad_tokens_401(env, case):
    m = env["mint"]
    tok = {"garbage": "not-a-jwt",
           "wrong_key": m(k=env["other"]),
           "wrong_iss": m(iss="https://evil.example.test/v2.0"),
           "wrong_aud": m(aud="api://some-other-api"),
           "expired": m(exp_in=-10)}[case]
    r = post(env, tok)
    assert r.status_code == 401, r.text
    assert "resource_metadata=" in r.headers["www-authenticate"]


def test_out_of_scope_403(env):
    r = post(env, env["mint"](scp="telemetry.write"))
    assert r.status_code == 403
    assert 'error="insufficient_scope"' in r.headers["www-authenticate"]


def test_valid_token_initialize_list_call_with_sdk_client(env):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async def run():
        async with streamablehttp_client(env["url"], headers={"Authorization": f"Bearer {env['mint']()}"}) as (r, w, _):
            async with ClientSession(r, w) as s:
                init = await s.initialize()
                tools = await s.list_tools()
                res = await s.call_tool("get_synthetic_status", {})
                return init, tools, res

    init, tools, res = asyncio.run(run())
    assert init.serverInfo.name == "s3a-spike"
    assert [t.name for t in tools.tools] == ["get_synthetic_status"]
    payload = res.structuredContent or json.loads(res.content[0].text)
    assert not res.isError and payload["source_kind"] == "synthetic"


def test_static_bearer_variant():
    secret = "x" * 40
    port = free_port()
    app = build(resource_url=f"http://127.0.0.1:{port}/mcp", issuer="https://unused.example.test",
                verifier=StaticBearerVerifier(secret, [SCOPE]), required_scopes=[SCOPE]).streamable_http_app()
    with ServerThread(app, port):
        e = {"url": f"http://127.0.0.1:{port}/mcp"}
        assert post(e).status_code == 401
        assert post(e, "y" * 40).status_code == 401
        assert post(e, secret).status_code == 200
