"""Shared harness for product MCP tests (separate venv: product_mcp/requirements-dev.txt).

The OAuth flow below emulates what the ChatGPT connector does according to the
OpenAI docs (PRM discovery, AS metadata, DCR, PKCE S256, ``resource``) against
the real FastMCP proxy and an OSS mock OIDC IdP (oidc-provider-mock). It is
NOT ChatGPT; a real ChatGPT/Entra connection is a separate human-run gate.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import html
import json
import re
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest
import uvicorn

pytest.importorskip("fastmcp", reason="product MCP tests need product_mcp/requirements-dev.txt")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from oidc_provider_mock import _storage as idp_storage  # noqa: E402
from oidc_provider_mock import run_server_in_thread  # noqa: E402

CHATGPT_CB = "https://chatgpt.com/connector_platform_oauth_redirect"
HDR = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "pytest", "version": "0"}}}
BASE_IDP_SCOPES = ("openid", "profile", "email")


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ServerThread:
    def __init__(self, app, port: int):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError("server did not start")

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=10)


@contextlib.contextmanager
def idp_scopes(*extra):
    """Which non-OIDC scopes the mock IdP will grant (it silently drops unknown ones)."""
    old = idp_storage.Client.SCOPES_SUPPORTED
    idp_storage.Client.SCOPES_SUPPORTED = BASE_IDP_SCOPES + tuple(extra)
    try:
        yield
    finally:
        idp_storage.Client.SCOPES_SUPPORTED = old


@pytest.fixture(scope="session")
def idp():
    with run_server_in_thread() as srv:
        yield f"http://localhost:{srv.server_port}"


def base_env(idp_url: str, port: int, storage: Path, **extra) -> dict:
    env = {
        "MCP_BASE_URL": f"http://127.0.0.1:{port}",
        "MCP_ALLOW_INSECURE_LOOPBACK": "1",
        "MCP_AUTH_PROVIDER": "oidc",
        "MCP_ALLOW_OIDC_TEST_PROVIDER": "1",
        "MCP_OIDC_CONFIG_URL": f"{idp_url}/.well-known/openid-configuration",
        "MCP_OIDC_CLIENT_ID": "static-upstream-client",
        "MCP_OIDC_CLIENT_SECRET": "test-only-upstream-secret",
        "MCP_JWT_SIGNING_KEY": "test-only-signing-key-" + "k" * 32,
        "MCP_STORAGE_ENCRYPTION_KEY": "test-only-storage-key-" + "s" * 32,
        "MCP_STORAGE_DIR": str(storage),
        "MCP_BACKEND": "mock",
    }
    env.update(extra)
    return env


@contextlib.contextmanager
def running(env: dict, port: int):
    from product_mcp import config
    from product_mcp.server import http_app

    settings = config.load(env)
    with ServerThread(http_app(settings), port):
        yield {"base": env["MCP_BASE_URL"], "url": env["MCP_BASE_URL"] + "/mcp", "idp": env["MCP_OIDC_CONFIG_URL"]}


def rpc(srv, token, body):
    h = dict(HDR)
    if token:
        h["Authorization"] = f"Bearer {token}"
    return httpx.post(srv["url"], headers=h, json=body, timeout=15)


def call(srv, token, name, arguments=None, rid=10):
    r = rpc(srv, token, {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                         "params": {"name": name, "arguments": arguments or {}}})
    return r


def tool_result(r):
    assert r.status_code == 200, (r.status_code, r.text[:300])
    body = r.json()
    if "error" in body:
        return {"jsonrpc_error": body["error"]}
    res = body["result"]
    if res.get("isError"):
        text = res["content"][0]["text"]
        try:
            return {"tool_error": json.loads(text)["error"]}
        except (ValueError, KeyError):
            return {"tool_error": {"code": "?", "message": text}}
    return res["structuredContent"]


def authorize(srv, sub: str, scopes: list[str] | None = None) -> dict:
    """Full code+PKCE flow. Returns {"token": <token response>, "client": <registration>, "obs": {...}}."""
    obs = {}
    r = rpc(srv, None, INIT)
    obs["unauth_status"] = r.status_code
    obs["www"] = r.headers.get("www-authenticate", "")
    prm = httpx.get(re.search(r'resource_metadata="([^"]+)"', obs["www"]).group(1)).json()
    obs["prm"] = prm
    as_base = prm["authorization_servers"][0].rstrip("/")
    asm = httpx.get(f"{as_base}/.well-known/oauth-authorization-server").json()
    obs["asm"] = asm
    reg = httpx.post(asm["registration_endpoint"], json={
        "redirect_uris": [CHATGPT_CB], "client_name": "pytest-chatgpt-emulator",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "client_secret_post"}).json()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    q = {"response_type": "code", "client_id": reg["client_id"], "redirect_uri": CHATGPT_CB,
         "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
         "resource": prm["resource"], "scope": " ".join(scopes if scopes is not None else prm["scopes_supported"])}
    with httpx.Client(follow_redirects=False, timeout=15) as browser:
        r = browser.get(f"{asm['authorization_endpoint']}?{urlencode(q)}")
        while r.status_code in (302, 303, 307) and r.headers["location"].startswith(srv["base"]):
            r = browser.get(r.headers["location"])
        obs["consent_shown"] = "consentForm" in r.text
        fields = dict(re.findall(r'name="(txn_id|csrf_token)"\s+value="([^"]+)"', r.text))
        r = browser.post(str(r.url), data={**{k: html.unescape(v) for k, v in fields.items()}, "action": "approve"})
        up = r.headers["location"]
        obs["upstream_authorize"] = up
        r = browser.post(up, data={"sub": sub})  # mock IdP login
        r = browser.get(r.headers["location"])
        while r.headers["location"].startswith(srv["base"]):
            r = browser.get(r.headers["location"])
        cb = urlparse(r.headers["location"])
        obs["final_redirect"] = f"{cb.scheme}://{cb.netloc}{cb.path}"
        cbq = parse_qs(cb.query)
        assert cbq["state"] == [state]
    tok = httpx.post(asm["token_endpoint"], data={
        "grant_type": "authorization_code", "code": cbq["code"][0], "redirect_uri": CHATGPT_CB,
        "code_verifier": verifier, "client_id": reg["client_id"], "client_secret": reg.get("client_secret", ""),
        "resource": prm["resource"]})
    obs["token_status"] = tok.status_code
    return {"token": tok.json(), "client": reg, "asm": asm, "prm": prm, "obs": obs}


def refresh(flow: dict) -> httpx.Response:
    reg = flow["client"]
    return httpx.post(flow["asm"]["token_endpoint"], data={
        "grant_type": "refresh_token", "refresh_token": flow["token"]["refresh_token"],
        "client_id": reg["client_id"], "client_secret": reg.get("client_secret", ""),
        "resource": flow["prm"]["resource"]})
