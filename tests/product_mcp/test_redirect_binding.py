"""#116: /authorize must use a redirect_uri registered by that client_id (RFC 9700 §2.1).

The global allowlist (MCP_ALLOWED_REDIRECTS) restricts what may be registered via DCR;
at authorization time a client may only use the URIs it registered itself, so one
client cannot swap in another client's (also allowlisted) callback.
"""
import httpx
import pytest

from conftest import base_env, free_port, running

CHATGPT = "https://chatgpt.com/connector_platform_oauth_redirect"
CHATGPT_WILD = "https://chatgpt.com/connector/oauth/*"
CLAUDE = "https://claude.ai/api/mcp/auth_callback"
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


@pytest.fixture(scope="module")
def srv(idp, tmp_path_factory):
    port = free_port()
    env = base_env(idp, port, tmp_path_factory.mktemp("store"), MCP_GRANTS="static",
                   MCP_ALLOW_STATIC_GRANTS="1", MCP_STATIC_GRANTS_JSON="{}",
                   MCP_ALLOWED_REDIRECTS=",".join([CHATGPT, CHATGPT_WILD, CLAUDE]))
    with running(env, port) as s:
        yield s


def register(srv, redirect):
    r = httpx.post(f"{srv['base']}/register", json={
        "client_name": "redirect-binding-test", "redirect_uris": [redirect],
        "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"]}, timeout=10)
    assert r.status_code == 201, (r.status_code, r.text[:200])
    return r.json()["client_id"]


def authorize(srv, client_id, redirect):
    return httpx.get(f"{srv['base']}/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect,
        "code_challenge": CHALLENGE, "code_challenge_method": "S256", "state": "s",
        "scope": "telemetry.read", "resource": f"{srv['base']}/mcp"}, follow_redirects=False, timeout=10)


def to_consent(r):
    return r.status_code == 302 and "/consent" in r.headers.get("location", "")


@pytest.mark.parametrize("registered", [CHATGPT, "https://chatgpt.com/connector/oauth/abc123", CLAUDE])
def test_registered_redirect_succeeds(srv, registered):
    cid = register(srv, registered)
    assert to_consent(authorize(srv, cid, registered))


@pytest.mark.parametrize("registered,swapped", [
    (CLAUDE, CHATGPT),                                         # Claude client -> ChatGPT callback
    (CHATGPT, CLAUDE),                                         # ChatGPT client -> Claude callback
    ("https://chatgpt.com/connector/oauth/abc123", "https://chatgpt.com/connector/oauth/other"),
])
def test_other_clients_allowlisted_redirect_is_rejected(srv, registered, swapped):
    cid = register(srv, registered)
    r = authorize(srv, cid, swapped)
    assert r.status_code == 400, (r.status_code, r.headers.get("location"))
    assert not r.headers.get("location", "").startswith(swapped)   # no redirect to the swapped URI


def test_unlisted_redirect_still_rejected(srv):
    cid = register(srv, CLAUDE)
    assert authorize(srv, cid, "https://evil.example/cb").status_code == 400
