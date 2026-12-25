"""SQLite auth store (contract §3).

One file (``WEB_AUTH_DB_PATH``) owned by the Web Console only. Tables are created
idempotently and the store is never wiped or re-initialised. Secrets that would let
someone log in are never stored in plain text: passwords as Argon2id hashes, session
IDs / OIDC state / binding cookies as SHA-256. A single connection guarded by a lock
serves the threadpool; WAL lets the CLI work on the same file concurrently.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              TEXT PRIMARY KEY,
    username        TEXT NOT NULL,
    username_norm   TEXT NOT NULL UNIQUE,
    role            TEXT NOT NULL CHECK (role IN ('owner', 'viewer')),
    password_hash   TEXT,
    disabled        INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    last_login_at   REAL
);
CREATE TABLE IF NOT EXISTS oidc_identities (
    issuer          TEXT NOT NULL,
    subject         TEXT NOT NULL,
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at      REAL NOT NULL,
    verified_at     REAL,
    UNIQUE (issuer, subject),
    UNIQUE (issuer, user_id)
);
CREATE TABLE IF NOT EXISTS sessions (
    id_hash         TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    method          TEXT NOT NULL CHECK (method IN ('local', 'oidc')),
    csrf_token      TEXT NOT NULL,
    created_at      REAL NOT NULL,
    last_seen_at    REAL NOT NULL,
    expires_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS login_failures (
    id              INTEGER PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('user', 'client')),
    key_hash        TEXT NOT NULL,
    at              REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS login_failures_key ON login_failures(kind, key_hash, at);
CREATE TABLE IF NOT EXISTS login_lockouts (
    kind            TEXT NOT NULL,
    key_hash        TEXT NOT NULL,
    locked_until    REAL NOT NULL,
    PRIMARY KEY (kind, key_hash)
);
CREATE TABLE IF NOT EXISTS oidc_pending (
    state_hash      TEXT PRIMARY KEY,
    nonce           TEXT NOT NULL,
    code_verifier   TEXT NOT NULL,
    purpose         TEXT NOT NULL CHECK (purpose IN ('login', 'link')),
    user_id         TEXT,
    binding_hash    TEXT NOT NULL,
    created_at      REAL NOT NULL,
    expires_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_codes (
    code_hash       TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    method          TEXT NOT NULL,
    redirect_uri    TEXT NOT NULL,
    code_challenge  TEXT NOT NULL,
    scope           TEXT NOT NULL,
    expires_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_tokens (
    token_hash      TEXT PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('access', 'refresh')),
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    method          TEXT NOT NULL,
    scope           TEXT NOT NULL,
    expires_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS oauth_tokens_user ON oauth_tokens(user_id);
CREATE TABLE IF NOT EXISTS settings (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_audit (
    id              INTEGER PRIMARY KEY,
    at              REAL NOT NULL,
    event           TEXT NOT NULL,
    actor           TEXT,
    result          TEXT NOT NULL,
    detail          TEXT
);
"""

MODES = ("local", "hybrid", "sso_only")


class AuthStoreError(RuntimeError):
    pass


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def actor_of(user_id: str | None) -> str | None:
    """Audit actor: first 16 hex of SHA-256(user_id). Never usernames/e-mails/subs."""
    return sha256_hex(user_id)[:16] if user_id else None


def _prepare_file(path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        if not os.access(path, os.R_OK | os.W_OK) or not os.access(path.parent, os.W_OK | os.X_OK):
            raise PermissionError("not writable")
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    except OSError as exc:
        raise AuthStoreError(
            f"WEB_AUTH_DB_PATH is not writable ({path}): {exc.__class__.__name__}. "
            "Mount a writable volume there (docs/interfaces/web_auth_v1.md §3).") from None


class AuthStore:
    def __init__(self, path: str, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        _prepare_file(self.path)
        try:
            self._conn = sqlite3.connect(str(self.path), check_same_thread=False,
                                         isolation_level=None, timeout=10)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA busy_timeout = 10000")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.executescript(SCHEMA)
            if "return_to" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(oidc_pending)")}:
                self._conn.execute("ALTER TABLE oidc_pending ADD COLUMN return_to TEXT")
        except sqlite3.Error as exc:
            raise AuthStoreError(f"WEB_AUTH_DB_PATH cannot be opened ({self.path}): {exc}") from None
        self._lock = threading.RLock()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def now(self) -> float:
        return float(self.clock())

    # ------------------------------------------------------------- primitives
    @contextmanager
    def tx(self):
        """Serialised write transaction (BEGIN IMMEDIATE)."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def one(self, sql: str, params=()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def all(self, sql: str, params=()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def backup_to(self, dest: str) -> None:
        """SQLite online backup into a new 0600 file (refuses to overwrite)."""
        fd = os.open(dest, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        target = sqlite3.connect(dest)
        try:
            with self._lock:
                self._conn.backup(target)
        finally:
            target.close()

    # ------------------------------------------------------------- settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return row["value"] if row else default

    def set_setting(self, conn, key: str, value: str) -> None:
        conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def mode(self) -> str:
        value = self.get_setting("auth_mode", "local")
        return value if value in MODES else "local"

    # ------------------------------------------------------------- audit
    def audit(self, event: str, result: str, user_id: str | None = None, detail: str | None = None,
              conn=None) -> None:
        sql = "INSERT INTO auth_audit(at, event, actor, result, detail) VALUES (?, ?, ?, ?, ?)"
        params = (self.now(), event, actor_of(user_id), result, detail)
        if conn is not None:
            conn.execute(sql, params)
        else:
            with self.tx() as c:
                c.execute(sql, params)

    # ------------------------------------------------------------- users
    def user_by_id(self, user_id: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM users WHERE id = ?", (user_id,))

    def user_by_name(self, username_norm: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM users WHERE username_norm = ?", (username_norm,))

    def users(self) -> list[sqlite3.Row]:
        return self.all("SELECT * FROM users ORDER BY username_norm")

    def create_user(self, username: str, username_norm: str, role: str,
                    password_hash: str | None, only_first_owner: bool = False) -> str:
        uid = str(uuid.uuid4())
        now = self.now()
        with self.tx() as c:
            if only_first_owner and c.execute("SELECT 1 FROM users WHERE role = 'owner' AND disabled = 0").fetchone():
                raise AuthStoreError("an owner already exists")
            if c.execute("SELECT 1 FROM users WHERE username_norm = ?", (username_norm,)).fetchone():
                raise AuthStoreError("username already exists")
            c.execute("INSERT INTO users(id, username, username_norm, role, password_hash, disabled, "
                      "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                      (uid, username, username_norm, role, password_hash, now, now))
        return uid

    def has_owner(self) -> bool:
        return self.one("SELECT 1 FROM users WHERE role = 'owner' AND disabled = 0") is not None

    # ------------------------------------------------------------- sessions (raw)
    def delete_sessions(self, conn, where: str, params=()) -> int:
        return conn.execute(f"DELETE FROM sessions WHERE {where}", params).rowcount

    def end_logins(self, conn, user_id: str | None = None, method: str | None = None) -> int:
        """End Web sessions and AI connections of a user and/or a login method (none = all).
        Returns the number of Web sessions."""
        conds = [(k, v) for k, v in (("user_id", user_id), ("method", method)) if v is not None]
        where = " AND ".join(f"{k} = ?" for k, _ in conds) or "1"
        params = [v for _, v in conds]
        for table in ("oauth_codes", "oauth_tokens"):
            conn.execute(f"DELETE FROM {table} WHERE {where}", params)
        return conn.execute(f"DELETE FROM sessions WHERE {where}", params).rowcount
