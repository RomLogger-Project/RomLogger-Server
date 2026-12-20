"""Keep OAuth transaction ids / callback ``state`` out of the logs (#112, public gate #16).

FastMCP's OAuth proxy logs the transaction id (the ``state`` an IdP callback carries)
for an unknown or incomplete transaction. product_mcp disables the uvicorn access log
for the same reason (codes/state in query strings), so these records must not carry it
either. Only the argument of the known messages is replaced; the message, its level
and every other record are kept, and FastMCP itself is not modified.
"""
from __future__ import annotations

import logging

PROXY_LOGGER = "fastmcp.server.auth.oauth_proxy.proxy"
REDACTED = "<redacted>"
# Messages (format strings) whose every argument is a transaction id / state.
_REDACT_MESSAGES = frozenset({
    "IdP callback with invalid transaction ID: %s",
    "Transaction %s missing consent_token",
})


class OAuthIdRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.msg in _REDACT_MESSAGES and record.args:
            n = len(record.args) if isinstance(record.args, tuple) else 1
            record.args = (REDACTED,) * n
        return True


def install() -> None:
    """Attach the filter to FastMCP's OAuth proxy logger (idempotent)."""
    lg = logging.getLogger(PROXY_LOGGER)
    if not any(isinstance(f, OAuthIdRedactionFilter) for f in lg.filters):
        lg.addFilter(OAuthIdRedactionFilter())
