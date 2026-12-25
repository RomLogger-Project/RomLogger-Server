"""MCP_SETTINGS=db: the settings of the Web Console decide how the MCP server runs."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from product_mcp import config, standalone

BASE = {
    "MCP_AUTH_PROVIDER": "local", "MCP_WEB_URL": "http://web:8091", "MCP_WEB_CLIENT_SECRET": "w" * 40,
    "MCP_JWT_SIGNING_KEY": "s" * 40, "MCP_STORAGE_ENCRYPTION_KEY": "e" * 40, "MCP_BACKEND": "mock",
    "DATABASE_URL": "postgresql://unused", "MCP_STORAGE_DIR": "/tmp/unused", "READ_CURSOR_SECRET": "r" * 40,
}
ON = {"public_url": "https://car.example.test", "ai_enabled": True, "ai_clients": ["claude"]}


@pytest.mark.parametrize("change", [{"ai_enabled": False}, {"public_url": ""}, {"ai_clients": []}])
def test_off_without_address_or_client(change):
    assert standalone.environment({**ON, **change}, BASE) is None


def test_allowed_clients_become_the_redirect_list():
    env = standalone.environment(ON, BASE)
    assert env["MCP_BASE_URL"] == ON["public_url"]
    assert env["MCP_ALLOWED_REDIRECTS"] == "https://claude.ai/api/mcp/auth_callback"
    assert "MCP_ALLOW_INSECURE_LOOPBACK" not in env
    cfg = config.load(env)
    assert cfg.provider == "local" and cfg.base_url == ON["public_url"]


@pytest.mark.parametrize("name,value", [("MCP_WEB_URL", ""), ("MCP_WEB_URL", "web:8091"), ("MCP_WEB_CLIENT_SECRET", "short")])
def test_local_provider_needs_the_web_console(name, value):
    with pytest.raises(config.ConfigError, match=name):
        config.load({**standalone.environment(ON, BASE), name: value})


def test_everything_but_health_is_refused_while_off():
    with TestClient(standalone.idle_app()) as client:
        assert client.get("/healthz").status_code == 200
        for r in (client.post("/mcp", json={}), client.get("/authorize"), client.get("/")):
            assert r.status_code == 503


def test_watch_reports_a_change_once(monkeypatch):
    seen = iter([ON, ON, {**ON, "ai_enabled": False}])
    monkeypatch.setattr(standalone, "read", lambda: next(seen))
    calls = []
    standalone.watch(ON, lambda: calls.append(1), poll_s=0)
    assert calls == [1]


def test_admin_cli_without_an_os_user(monkeypatch):
    """#163: ``show`` works in a container user without a name; changes ask for --actor."""
    from argparse import Namespace

    from product_mcp import admin

    def no_user():
        raise KeyError("getpwuid(): uid not found: 10001")

    monkeypatch.setattr(admin.getpass, "getuser", no_user)
    assert admin._actor(Namespace(cmd="show", actor=None)) is None
    assert admin._actor(Namespace(cmd="disable", actor="zed")) == "zed"
    with pytest.raises(SystemExit, match="--actor"):
        admin._actor(Namespace(cmd="disable", actor=None))
