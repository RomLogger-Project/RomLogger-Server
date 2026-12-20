"""Unauthenticated dynamic client registrations expire (no unbounded growth of the persistent store)."""
import json
import time

import httpx

from conftest import CHATGPT_CB, authorize, base_env, call, free_port, idp_scopes, running, tool_result

V1 = "00000000-0000-4000-8000-0000000000a1"


def _register(base):
    asm = httpx.get(f"{base}/.well-known/oauth-authorization-server").json()
    r = httpx.post(asm["registration_endpoint"], json={
        "redirect_uris": [CHATGPT_CB], "token_endpoint_auth_method": "client_secret_post"})
    assert r.status_code == 201, r.text
    return asm, r.json()["client_id"]


def _authorize_status(base, asm, client_id):
    q = {"response_type": "code", "client_id": client_id, "redirect_uri": CHATGPT_CB, "state": "s",
         "code_challenge": "x" * 43, "code_challenge_method": "S256", "resource": f"{base}/mcp"}
    return httpx.get(asm["authorization_endpoint"], params=q, follow_redirects=False).status_code


def test_abandoned_registration_expires_and_issued_tokens_keep_working(idp, tmp_path):
    port = free_port()
    grants = json.dumps({f"{idp}|alice": {"roles": ["reader"], "vehicle_ids": [V1]}})
    env = base_env(idp, port, tmp_path / "s", MCP_GRANTS="static", MCP_ALLOW_STATIC_GRANTS="1",
                   MCP_STATIC_GRANTS_JSON=grants, MCP_CLIENT_REGISTRATION_TTL="3")
    with running(env, port) as srv:
        asm, abandoned = _register(srv["base"])
        assert _authorize_status(srv["base"], asm, abandoned) in (302, 303, 307, 200)
        with idp_scopes("telemetry.read"):
            flow = authorize(srv, "alice")
        time.sleep(4.5)
        assert _authorize_status(srv["base"], asm, abandoned) == 400  # expired, unknown client
        files = [p for p in (tmp_path / "s").rglob("*") if p.is_file()]
        assert not any(abandoned in p.read_text(errors="ignore") for p in files)
        assert tool_result(call(srv, flow["token"]["access_token"], "list_vehicles"))["vehicles"]
