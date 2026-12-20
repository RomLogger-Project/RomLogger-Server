"""Fail-closed configuration, and the Entra (AzureProvider) shape offline (no network to Entra)."""
import base64
import hashlib
import html
import re
import secrets
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest

from conftest import CHATGPT_CB, INIT, ServerThread, free_port, rpc

from product_mcp import config

GOOD = {
    "MCP_BASE_URL": "https://mcp.example.invalid",
    "MCP_AUTH_PROVIDER": "entra",
    "MCP_ENTRA_TENANT_ID": "00000000-0000-0000-0000-000000000000",
    "MCP_ENTRA_CLIENT_ID": "11111111-1111-1111-1111-111111111111",
    "MCP_ENTRA_CLIENT_SECRET": "dummy-not-a-secret",
    "MCP_JWT_SIGNING_KEY": "k" * 40,
    "MCP_STORAGE_ENCRYPTION_KEY": "s" * 40,
    "MCP_STORAGE_DIR": "/tmp/unused",
    "DATABASE_URL": "postgresql://u@h/db",
}


def test_good_production_shape_loads():
    s = config.load(GOOD)
    assert s.provider == "entra" and s.backend == "product" and s.grants == "db"
    assert s.resource_url == "https://mcp.example.invalid/mcp"
    assert s.host == "127.0.0.1"  # container sets MCP_HOST=0.0.0.0 explicitly
    assert "client_secret" not in repr(s) and "dummy-not-a-secret" not in repr(s)


@pytest.mark.parametrize("change,match", [
    ({"MCP_BASE_URL": "http://mcp.example.invalid"}, "https"),
    ({"MCP_BASE_URL": "http://127.0.0.1:8090"}, "https"),           # loopback http needs explicit opt-in
    ({"MCP_BASE_URL": "https://mcp.example.invalid/mcp"}, "origin"),
    ({"MCP_ENTRA_TENANT_ID": "common"}, "single tenant"),
    ({"MCP_ENTRA_CLIENT_SECRET": ""}, "MCP_ENTRA_CLIENT_SECRET"),
    ({"MCP_JWT_SIGNING_KEY": "short"}, ">= 32"),
    ({"MCP_STORAGE_ENCRYPTION_KEY": ""}, "MCP_STORAGE_ENCRYPTION_KEY"),
    ({"DATABASE_URL": ""}, "DATABASE_URL"),
    ({"MCP_GRANTS": "static", "MCP_STATIC_GRANTS_JSON": "{}"}, "test-only"),
    ({"MCP_AUTH_PROVIDER": "none"}, "entra or oidc"),
    ({"MCP_ALLOWED_REDIRECTS": "http://evil.example/cb"}, "https"),
    ({"MCP_ALLOWED_REDIRECTS": "http://localhost/cb"}, "https"),      # loopback http needs the opt-in
    ({"MCP_ALLOWED_REDIRECTS": "javascript://localhost/x"}, "https"),
])
def test_insecure_or_incomplete_config_refuses_to_start(change, match):
    with pytest.raises(config.ConfigError, match=match):
        config.load({**GOOD, **change})


def test_product_backend_refuses_without_read_model(monkeypatch):
    import importlib

    from product_mcp import backends
    try:
        importlib.import_module("product_v1.read_model")
        has_s2 = True
    except ModuleNotFoundError:
        has_s2 = False
    if has_s2 and callable(getattr(importlib.import_module("product_v1.read_model"), "query_telemetry", None)):
        pytest.skip("S2 read model present")
    with pytest.raises(RuntimeError, match="refusing to start"):
        backends.load("product")


def test_entra_proxy_metadata_and_upstream_redirect(tmp_path):
    from product_mcp.server import http_app

    port = free_port()
    env = {**GOOD, "MCP_BASE_URL": f"http://127.0.0.1:{port}", "MCP_ALLOW_INSECURE_LOOPBACK": "1",
           "MCP_BACKEND": "mock", "MCP_GRANTS": "static", "MCP_ALLOW_STATIC_GRANTS": "1",
           "MCP_STATIC_GRANTS_JSON": "{}", "MCP_STORAGE_DIR": str(tmp_path / "s")}
    with ServerThread(http_app(config.load(env)), port):
        base = env["MCP_BASE_URL"]
        srv = {"url": base + "/mcp"}
        r = rpc(srv, None, INIT)
        assert r.status_code == 401
        prm = httpx.get(re.search(r'resource_metadata="([^"]+)"', r.headers["www-authenticate"]).group(1)).json()
        assert set(prm["scopes_supported"]) == {"telemetry.read", "plan.draft"}
        asm = httpx.get(f"{base}/.well-known/oauth-authorization-server").json()
        assert "S256" in asm["code_challenge_methods_supported"] and asm["registration_endpoint"]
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
        assert "resource" not in upq  # AADSTS9010010 avoided
        assert "api://11111111-1111-1111-1111-111111111111/telemetry.read" in upq["scope"][0]
        assert "api://11111111-1111-1111-1111-111111111111/plan.draft" in upq["scope"][0]
        assert upq["redirect_uri"] == [f"{base}/auth/callback"]
        assert upq["code_challenge_method"] == ["S256"]
