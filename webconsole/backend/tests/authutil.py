"""Test helpers: real users in a temporary auth store, logged in through the real
``POST /api/auth/login`` endpoint. There is no test-only bypass in product code."""
from __future__ import annotations

import contextlib
import secrets
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from romlogger_web.auth import passwords
from romlogger_web.config import Settings

BASE = "https://testserver"
ORIGIN = {"Origin": BASE}
PRE = {"Origin": BASE, "X-RomLogger-CSRF": "1"}


def temp_auth_path() -> str:
    return str(Path(tempfile.mkdtemp(prefix="rlweb_auth_")) / "auth.sqlite3")


def make_settings(url: str | None, **kw) -> Settings:
    """Settings with a fresh temporary auth store (all data APIs need a session)."""
    kw.setdefault("auth_db_path", temp_auth_path())
    return Settings(database_url=url, **kw)


def add_user(app, username: str, role: str = "owner", password: str | None = None) -> tuple[str, str]:
    """Create a user in the app's auth store (same path as the CLI). Returns (user_id, password)."""
    password = password or ("pw-" + secrets.token_urlsafe(12))
    norm = passwords.normalize_username(username)
    uid = app.state.auth.store.create_user(norm, norm, role, passwords.hash_password(password))
    return uid, password


def login(c: TestClient, username: str, password: str):
    return c.post("/api/auth/login", json={"username": username, "password": password}, headers=PRE)


def authenticate(c: TestClient, username: str, password: str) -> dict:
    """Log the client in and make its later POSTs carry Origin + the session CSRF token."""
    r = login(c, username, password)
    assert r.status_code == 200, r.text
    c.headers.update({"Origin": BASE, "X-RomLogger-CSRF": r.json()["csrf_token"]})
    return r.json()


@contextlib.contextmanager
def logged_in(app, role: str = "owner", username: str | None = None):
    with TestClient(app, base_url=BASE) as c:
        name = username or f"{role}-{secrets.token_hex(3)}"
        _, pw = add_user(app, name, role)
        authenticate(c, name, pw)
        yield c
