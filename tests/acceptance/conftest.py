"""Server MVP acceptance (#72, S4) on disposable PostgreSQL 16 databases.

Every test creates its own ``rl_acc_*`` database through
``ACCEPTANCE_PG_ADMIN_URL`` (a maintenance DB URL whose role has CREATEDB) and
drops it afterwards. Nothing here may point at a production, VPS or PoC DB.

* ``ACCEPTANCE_PG_ADMIN_URL`` unset → the whole suite is skipped (NOT RUN),
  unless ``ACCEPTANCE_REQUIRED=1`` (CI), where a missing URL is an error so a
  silent skip can never be reported as PASS.
* ``pg_dump``/``pg_restore`` must be PostgreSQL 16 client tools (or newer).
"""
from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "acceptance"), str(HERE)]

import disposable_pg as dpg  # noqa: E402

ADMIN = os.environ.get("ACCEPTANCE_PG_ADMIN_URL")
REQUIRED = os.environ.get("ACCEPTANCE_REQUIRED") == "1"


def pytest_collection_modifyitems(config, items):
    if ADMIN:
        return
    if REQUIRED:
        raise pytest.UsageError("ACCEPTANCE_REQUIRED=1 but ACCEPTANCE_PG_ADMIN_URL is not set")
    skip = pytest.mark.skip(reason="NOT RUN: ACCEPTANCE_PG_ADMIN_URL not set")
    for item in items:
        if str(HERE) in str(item.fspath):
            item.add_marker(skip)


@pytest.fixture
def disposable():
    """Factory: ``url = disposable("label")`` → empty rl_acc_ database (auto-dropped)."""
    made = []

    def make(label: str = "db") -> str:
        name = f"rl_acc_{label}_{uuid4().hex[:10]}"
        made.append(name)
        return dpg.create(ADMIN, name)

    yield make
    for name in made:
        dpg.drop(ADMIN, name)


@pytest.fixture
def head_db(disposable):
    url = disposable("head")
    result = dpg.migrate(url, "head")
    assert result.returncode == 0, result.stderr
    return url


@pytest.fixture
def use_db(monkeypatch):
    """Point product_v1 (store/api/credentials read DATABASE_URL per call) at a DB."""
    def point(url: str) -> str:
        monkeypatch.setenv("DATABASE_URL", url)
        return url
    return point


@contextlib.contextmanager
def api_client(url: str, monkeypatch, raise_server_exceptions: bool = True):
    from fastapi.testclient import TestClient
    from product_v1.api import app

    monkeypatch.setenv("DATABASE_URL", url)
    with TestClient(app, raise_server_exceptions=raise_server_exceptions) as client:
        yield client


@pytest.fixture
def api(monkeypatch):
    def open_(url: str, raise_server_exceptions: bool = True):
        return api_client(url, monkeypatch, raise_server_exceptions)
    return open_
