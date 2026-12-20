"""S5-C: offline facts the real Entra / ChatGPT acceptance steps depend on (no network to Entra).

docs/ops/product_mcp_entra_chatgpt_setup.md tells the owner which Entra settings and
ChatGPT redirect URIs to expect. These assertions pin the fastmcp 4.2.10 behaviour behind
those instructions so a dependency bump that changes them fails CI instead of the live run.
"""
import base64
import hashlib
import html
import re
import secrets
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest

from conftest import INIT, ServerThread, free_port, rpc
from test_config_and_entra import GOOD

from product_mcp import config

TENANT = GOOD["MCP_ENTRA_TENANT_ID"]
CLIENT = GOOD["MCP_ENTRA_CLIENT_ID"]
STABLE_CB = "https://chatgpt.com/connector_platform_oauth_redirect"
CALLBACK_ID_CB = "https://chatgpt.com/connector/oauth/abc123"


@pytest.fixture()
def entra_server(tmp_path):
    from product_mcp.server import http_app

    port = free_port()
    env = {**GOOD, "MCP_BASE_URL": f"http://127.0.0.1:{port}", "MCP_ALLOW_INSECURE_LOOPBACK": "1",
           "MCP_BACKEND": "mock", "MCP_GRANTS": "static", "MCP_ALLOW_STATIC_GRANTS": "1",
           "MCP_STATIC_GRANTS_JSON": "{}", "MCP_STORAGE_DIR": str(tmp_path / "s")}
    settings = config.load(env)
    with ServerThread(http_app(settings), port):
        yield env["MCP_BASE_URL"]


def _metadata(base):
    r = rpc({"url": base + "/mcp"}, None, INIT)
    assert r.status_code == 401
    prm = httpx.get(re.search(r'resource_metadata="([^"]+)"', r.headers["www-authenticate"]).group(1)).json()
    asm = httpx.get(f"{base}/.well-known/oauth-authorization-server").json()
    return prm, asm


def _upstream_authorize(base, asm, prm, redirect_uri):
    reg = httpx.post(asm["registration_endpoint"], json={"redirect_uris": [redirect_uri],
                     "token_endpoint_auth_method": "client_secret_post"})
    assert reg.status_code in (200, 201), reg.text
    reg = reg.json()
    v = secrets.token_urlsafe(48)
    ch = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
    q = {"response_type": "code", "client_id": reg["client_id"], "redirect_uri": redirect_uri,
         "code_challenge": ch, "code_challenge_method": "S256", "state": "s",
         "resource": prm["resource"], "scope": " ".join(prm["scopes_supported"])}
    with httpx.Client(follow_redirects=False) as b:
        r = b.get(f"{asm['authorization_endpoint']}?{urlencode(q)}")
        while r.status_code in (302, 303, 307) and r.headers["location"].startswith(base):
            r = b.get(r.headers["location"])
        f = dict(re.findall(r'name="(txn_id|csrf_token)"\s+value="([^"]+)"', r.text))
        r = b.post(str(r.url), data={**{k: html.unescape(x) for k, x in f.items()}, "action": "approve"})
    up = urlparse(r.headers["location"])
    return up, parse_qs(up.query)


def test_metadata_matches_chatgpt_requirements(entra_server):
    """OpenAI Apps SDK auth: S256 required; iss in every response -> ChatGPT uses the stable redirect."""
    prm, asm = _metadata(entra_server)
    assert prm["resource"] == entra_server + "/mcp"
    assert prm["authorization_servers"] == [entra_server + "/"]
    assert asm["issuer"] == entra_server + "/"
    assert asm["code_challenge_methods_supported"] == ["S256"]
    assert asm["authorization_response_iss_parameter_supported"] is True
    assert asm["token_endpoint_auth_methods_supported"] == ["none"]  # DCR clients are public (PKCE)
    assert set(asm["scopes_supported"]) == {"telemetry.read", "plan.draft"}
    assert not {"openid", "email", "profile"} & set(asm["scopes_supported"])  # ChatGPT asks no OIDC scopes
    assert "client_id_metadata_document_supported" not in asm  # CIMD off -> ChatGPT falls back to DCR


@pytest.mark.parametrize("redirect_uri", [STABLE_CB, CALLBACK_ID_CB])
def test_upstream_entra_request_shape(entra_server, redirect_uri):
    """What Entra receives: tenant v2.0 endpoint, fixed /auth/callback, prefixed scopes + offline_access only."""
    prm, asm = _metadata(entra_server)
    up, q = _upstream_authorize(entra_server, asm, prm, redirect_uri)
    assert (up.scheme, up.netloc) == ("https", "login.microsoftonline.com")
    assert up.path == f"/{TENANT}/oauth2/v2.0/authorize"
    assert q["client_id"] == [CLIENT]
    assert q["redirect_uri"] == [f"{entra_server}/auth/callback"]  # the only redirect URI Entra needs
    assert q["prompt"] == ["select_account"]
    assert sorted(q["scope"][0].split()) == sorted([
        f"api://{CLIENT}/telemetry.read", f"api://{CLIENT}/plan.draft", "offline_access"])
    assert "resource" not in q


def test_unlisted_redirect_is_rejected_at_registration(entra_server):
    _, asm = _metadata(entra_server)
    r = httpx.post(asm["registration_endpoint"], json={"redirect_uris": ["https://evil.example/cb"],
                   "token_endpoint_auth_method": "none"})
    assert r.status_code == 400


def test_entra_token_validation_targets_v2_issuer_and_own_audience(tmp_path):
    """Access tokens must be v2 (requestedAccessTokenVersion=2): v1 tokens carry iss=sts.windows.net."""
    from product_mcp.auth import build_auth

    auth = build_auth(config.load({**GOOD, "MCP_STORAGE_DIR": str(tmp_path / "s")}))
    v = auth._token_validator
    assert v.issuer == f"https://login.microsoftonline.com/{TENANT}/v2.0"
    assert v.jwks_uri == f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
    assert set(v.audience) == {CLIENT, f"api://{CLIENT}"}
    assert v.required_scopes == ["telemetry.read"]
