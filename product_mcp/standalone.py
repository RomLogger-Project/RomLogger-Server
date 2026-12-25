"""Run the product MCP with the settings the owner edits in the Web Console (MCP_SETTINGS=db).

The public URL, whether AI access is on and which AI applications may connect come from
``v1_server_settings``; everything else still comes from the environment. While AI access is off
or the public URL is missing, every request except ``/healthz`` gets 503. A changed setting
restarts the server in place within a few seconds.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time

import psycopg
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from product_v1 import server_settings, store

from . import config

log = logging.getLogger("product_mcp")
POLL_S = 3.0
KEYS = ("public_url", "ai_enabled", "ai_clients")


def read() -> dict:
    with store.connect() as db:
        values = server_settings.load(db)
    return {k: values[k] for k in KEYS}


def environment(values: dict, env=None) -> dict | None:
    """The environment for config.load(), or None while AI access is not possible."""
    if not values["ai_enabled"] or not values["public_url"] or not values["ai_clients"]:
        return None
    env = dict(os.environ if env is None else env)
    env["MCP_BASE_URL"] = values["public_url"]
    redirects = [uri for name in values["ai_clients"] for uri in server_settings.AI_CLIENTS.get(name, ())]
    env["MCP_ALLOWED_REDIRECTS"] = ",".join(redirects)
    if values["public_url"].startswith("http://") or "local_apps" in values["ai_clients"]:
        # http is only ever this computer: server_settings.public_url() and AI_CLIENTS.
        env["MCP_ALLOW_INSECURE_LOOPBACK"] = "1"
    return env


def idle_app() -> Starlette:
    async def healthz(_: Request):
        return JSONResponse({"status": "ok", "backend": "off"})

    async def off(_: Request):
        return JSONResponse({"error": "ai_access_off"}, status_code=503)

    return Starlette(routes=[Route("/healthz", healthz), Route("/{path:path}", off, methods=["GET", "POST", "DELETE"])])


def watch(values: dict, changed, poll_s: float = POLL_S) -> None:
    """Call ``changed`` once when the stored settings differ from ``values``."""
    while True:
        time.sleep(poll_s)
        try:
            if read() != values:
                return changed()
        except psycopg.Error:
            continue                  # database restarting: keep serving, look again


def main() -> None:
    import uvicorn

    from .server import http_app

    store.require_schema()
    values = read()
    env = environment(values)
    if env is None:
        log.info("AI access is off or the public URL is not set")
        app = idle_app()
    else:
        app = http_app(config.load(env))
    server = uvicorn.Server(uvicorn.Config(
        app, host=os.environ.get("MCP_HOST", "127.0.0.1"), port=int(os.environ.get("MCP_PORT", "8090")),
        proxy_headers=False, server_header=False, log_level="info", access_log=False,
        timeout_graceful_shutdown=5))
    restart = threading.Event()

    def changed():
        restart.set()
        server.should_exit = True

    threading.Thread(target=watch, args=(values, changed), daemon=True).start()
    server.run()
    if restart.is_set():
        log.info("settings changed; restarting")
        os.execv(sys.executable, [sys.executable, "-m", "product_mcp"])
