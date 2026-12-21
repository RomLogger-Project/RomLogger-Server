"""Login attempt limiting persisted in the auth store (contract §4.5).

Per normalised username (whether or not it exists): 5 failures in 15 minutes lock it
for 15 minutes; while locked, even the right password gets 429. Per client address: 30
failures in 15 minutes lock it for 15 minutes. The client address is the real client only
when it comes from a trusted proxy header (WEB_TRUSTED_PROXIES + WEB_CLIENT_IP_HEADER);
otherwise every client behind the HTTPS entrance shares the entrance's address, so a client
lock then only refuses *failed* attempts (429 instead of 401) and never blocks a correct
password - one anonymous party must not be able to lock everybody out (W6 review P1-2). Keys are stored as SHA-256 so no
unknown usernames or IP addresses are kept in clear. Recovery: wait, or CLI ``unlock``.
"""
from __future__ import annotations

import threading
import time
from collections import deque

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

    def locked_kinds(self, keys: dict[str, str]) -> set[str]:
        now = self.store.now()
        out = set()
        for kind, key in keys.items():
            row = self.store.one("SELECT locked_until FROM login_lockouts WHERE kind = ? AND key_hash = ?",
                                 (kind, key))
            if row and row["locked_until"] > now:
                out.add(kind)
        return out

    def locked(self, keys: dict[str, str]) -> bool:
        return bool(self.locked_kinds(keys))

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


class StartThrottle:
    """In-memory sliding window for unauthenticated ``POST /api/auth/oidc/start`` (W6 review
    P2-3): per client address and globally, so a flood cannot evict real pending SSO logins
    or tie up workers while the IdP is down. Resets on restart (pending rows expire anyway)."""

    def __init__(self, per_client: int = 10, total: int = 120, window_s: float = 60.0):
        self.per_client, self.total, self.window = per_client, total, window_s
        self._all: deque = deque()
        self._by: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, client: str) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._all and now - self._all[0] > self.window:
                self._all.popleft()
            q = self._by.setdefault(client, deque())
            while q and now - q[0] > self.window:
                q.popleft()
            if len(self._all) >= self.total or len(q) >= self.per_client:
                return False
            self._all.append(now)
            q.append(now)
            if len(self._by) > 10000:            # drop idle clients
                self._by = {k: v for k, v in self._by.items() if v}
            return True
