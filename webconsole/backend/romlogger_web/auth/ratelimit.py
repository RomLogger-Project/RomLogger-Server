"""Login attempt limiting persisted in the auth store (contract §4.5).

Per normalised username (whether or not it exists): 5 failures in 15 minutes lock it
for 15 minutes. Per client address: 30 failures in 15 minutes lock it for 15 minutes.
While locked, even the right password gets 429. Keys are stored as SHA-256 so no
unknown usernames or IP addresses are kept in clear. Recovery: wait, or CLI ``unlock``.
"""
from __future__ import annotations

from .store import AuthStore, sha256_hex

WINDOW_S = 15 * 60.0
LOCK_S = 15 * 60.0
LIMITS = {"user": 5, "client": 30}


def user_key(username_norm: str) -> str:
    return sha256_hex("user:" + username_norm)


def client_key(address: str) -> str:
    return sha256_hex("client:" + (address or "unknown"))


class RateLimiter:
    def __init__(self, store: AuthStore):
        self.store = store

    def locked(self, keys: dict[str, str]) -> bool:
        now = self.store.now()
        for kind, key in keys.items():
            row = self.store.one("SELECT locked_until FROM login_lockouts WHERE kind = ? AND key_hash = ?",
                                 (kind, key))
            if row and row["locked_until"] > now:
                return True
        return False

    def fail(self, keys: dict[str, str]) -> bool:
        """Record one failure per key; returns True when a key became locked."""
        now = self.store.now()
        newly = False
        with self.store.tx() as c:
            c.execute("DELETE FROM login_failures WHERE at < ?", (now - WINDOW_S,))
            c.execute("DELETE FROM login_lockouts WHERE locked_until <= ?", (now,))
            for kind, key in keys.items():
                c.execute("INSERT INTO login_failures(kind, key_hash, at) VALUES (?, ?, ?)", (kind, key, now))
                n = c.execute("SELECT COUNT(*) FROM login_failures WHERE kind = ? AND key_hash = ? AND at >= ?",
                              (kind, key, now - WINDOW_S)).fetchone()[0]
                if n >= LIMITS[kind]:
                    c.execute("INSERT INTO login_lockouts(kind, key_hash, locked_until) VALUES (?, ?, ?) "
                              "ON CONFLICT(kind, key_hash) DO UPDATE SET locked_until = excluded.locked_until",
                              (kind, key, now + LOCK_S))
                    c.execute("DELETE FROM login_failures WHERE kind = ? AND key_hash = ?", (kind, key))
                    newly = True
        return newly

    def clear_user(self, conn, username_norm: str) -> None:
        key = user_key(username_norm)
        conn.execute("DELETE FROM login_failures WHERE kind = 'user' AND key_hash = ?", (key,))
        conn.execute("DELETE FROM login_lockouts WHERE kind = 'user' AND key_hash = ?", (key,))

    def clear_all(self, conn) -> None:
        conn.execute("DELETE FROM login_failures")
        conn.execute("DELETE FROM login_lockouts")
