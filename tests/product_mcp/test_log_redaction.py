"""#112: OAuth callback state / transaction ids must not reach the logs (public gate #16).

FastMCP's OAuth proxy logs an invalid callback's ``state`` (the transaction id) at ERROR.
product_mcp installs a filter that replaces the argument of those known messages while
keeping the message itself and every other log record. The callback's HTTP behaviour
(rejection) must stay the same.
"""
import logging
import secrets

import httpx
import pytest

from conftest import base_env, free_port, running

PROXY_LOGGER = "fastmcp.server.auth.oauth_proxy.proxy"


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture(scope="module")
def srv(idp, tmp_path_factory):
    port = free_port()
    env = base_env(idp, port, tmp_path_factory.mktemp("store"), MCP_GRANTS="static",
                   MCP_ALLOW_STATIC_GRANTS="1", MCP_STATIC_GRANTS_JSON="{}")
    with running(env, port) as s:
        yield s


@pytest.fixture
def captured():
    h = _Capture()
    lg = logging.getLogger(PROXY_LOGGER)
    lg.addHandler(h)
    try:
        yield h
    finally:
        lg.removeHandler(h)


def test_invalid_callback_state_is_not_logged(srv, captured):
    marker = "RLDUMMY" + secrets.token_hex(8)
    r = httpx.get(f"{srv['base']}/auth/callback", params={"code": marker, "state": marker},
                  follow_redirects=False, timeout=10)
    # Behaviour unchanged: the unknown transaction is rejected (no redirect to a client).
    assert r.status_code == 400, r.status_code
    assert marker not in r.headers.get("location", "")

    texts = [rec.getMessage() for rec in captured.records]
    assert any("invalid transaction ID" in t for t in texts), texts   # message still emitted
    assert all(marker not in t for t in texts), texts                  # value redacted
    assert any("<redacted>" in t for t in texts), texts


def test_filter_only_touches_known_messages():
    from product_mcp.log_redaction import OAuthIdRedactionFilter

    f = OAuthIdRedactionFilter()
    known = logging.LogRecord(PROXY_LOGGER, logging.ERROR, __file__, 1,
                              "IdP callback with invalid transaction ID: %s", ("secret-state",), None)
    consent = logging.LogRecord(PROXY_LOGGER, logging.ERROR, __file__, 1,
                                "Transaction %s missing consent_token", ("secret-txn",), None)
    other = logging.LogRecord(PROXY_LOGGER, logging.ERROR, __file__, 1,
                              "IdP token exchange failed: %s", ("upstream said no",), None)
    assert f.filter(known) and f.filter(consent) and f.filter(other)          # never drops records
    assert known.getMessage() == "IdP callback with invalid transaction ID: <redacted>"
    assert consent.getMessage() == "Transaction <redacted> missing consent_token"
    assert other.getMessage() == "IdP token exchange failed: upstream said no"  # untouched


def test_filter_is_installed_once():
    from product_mcp.log_redaction import OAuthIdRedactionFilter, install

    install()
    install()
    filters = [f for f in logging.getLogger(PROXY_LOGGER).filters if isinstance(f, OAuthIdRedactionFilter)]
    assert len(filters) == 1
