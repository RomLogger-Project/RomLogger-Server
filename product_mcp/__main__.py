"""python -m product_mcp — run the authenticated product MCP over Streamable HTTP."""
import logging
import os

import uvicorn

from . import config
from .server import http_app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if os.environ.get("MCP_SETTINGS", "").strip() == "db":
        from . import standalone
        return standalone.main()
    settings = config.load()
    # TLS terminates at the existing reverse proxy; base_url (https) is what clients see.
    uvicorn.run(http_app(settings), host=settings.host, port=settings.port,
                proxy_headers=False, server_header=False, log_level="info",
                # access log would record /authorize and /auth/callback query strings (codes, state)
                access_log=False)


if __name__ == "__main__":
    main()
