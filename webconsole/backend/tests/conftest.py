"""Integration fixtures: an isolated PostgreSQL 16 database per test session.

Set WEB_TEST_PG_ADMIN_URL to a role that may CREATE DATABASE / CREATE ROLE
(e.g. postgresql://admin:pw@127.0.0.1:5432/postgres). Without it the DB tests are
skipped, unless WEB_TEST_REQUIRED=1 (CI), where a missing URL is an error so a skip
can never be reported as a pass.
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "backend"))

import synthdb  # noqa: E402
from romlogger_web.app import create_app  # noqa: E402
from romlogger_web.config import Settings  # noqa: E402
from romlogger_web.db import Database  # noqa: E402

ADMIN = os.environ.get("WEB_TEST_PG_ADMIN_URL")


@pytest.fixture(scope="session")
def pg():
    if not ADMIN:
        if os.environ.get("WEB_TEST_REQUIRED") == "1":
            pytest.fail("WEB_TEST_PG_ADMIN_URL is required (WEB_TEST_REQUIRED=1)")
        pytest.skip("WEB_TEST_PG_ADMIN_URL not set")
    name = "rlweb_test_" + secrets.token_hex(4)
    pw = "t_" + secrets.token_urlsafe(18)
    os.environ["_RLWEB_TEST_PW"] = pw
    info = synthdb.create(ADMIN, name, "_RLWEB_TEST_PW", 0.0)
    owner_url = psycopg.conninfo.make_conninfo(ADMIN, dbname=name)
    web_url = psycopg.conninfo.make_conninfo(ADMIN, dbname=name, user="romlogger_web", password=pw)
    yield {"name": name, "owner_url": owner_url, "web_url": web_url, "ids": info["ids"],
           "records": info["records"]}
    synthdb.drop(ADMIN, name)


def make_settings(url: str | None, **kw) -> Settings:
    return Settings(database_url=url, **kw)


@pytest.fixture(scope="session")
def client(pg):
    s = make_settings(pg["web_url"])
    db = Database(s)
    app = create_app(s, db)
    with TestClient(app) as c:
        yield c
    db.close()


@pytest.fixture()
def owner(pg):
    with psycopg.connect(pg["owner_url"], autocommit=True) as conn:
        yield conn


@pytest.fixture(scope="session")
def va(pg):
    return pg["ids"]["vehicle_a"]


@pytest.fixture(scope="session")
def vb(pg):
    return pg["ids"]["vehicle_b"]
