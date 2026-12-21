"""Password hashing with argon2-cffi (Argon2id).

Parameters are explicit (OWASP minimum for Argon2id: m=19 MiB, t=2, p=1) instead of the
library default (64 MiB, p=4) and at most HASH_CONCURRENCY hashes run at the same time, so
an unauthenticated burst of logins cannot exhaust the container's memory (W6 review P1-1).
Hashes made with other parameters still verify and are re-hashed on the next login.
"""
from __future__ import annotations

import re
import secrets
import threading
import unicodedata

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LEN, MAX_LEN = 12, 256
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._@-]{0,63}$")

_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
HASH_CONCURRENCY = 2
HASH_WAIT_S = 10.0
_slots = threading.BoundedSemaphore(HASH_CONCURRENCY)


class Busy(RuntimeError):
    """Too many password hashes in progress (the caller answers 503)."""


def _bounded(fn, *args):
    if not _slots.acquire(timeout=HASH_WAIT_S):
        raise Busy("password hashing busy")
    try:
        return fn(*args)
    finally:
        _slots.release()
_dummy_hash: str | None = None


def hash_password(password: str) -> str:
    return _bounded(_hasher.hash, password)


def _dummy() -> str:
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _bounded(_hasher.hash, secrets.token_urlsafe(24))
    return _dummy_hash


def verify(password_hash: str | None, password: str) -> bool:
    """Constant-shape check: unknown users / no password still run one Argon2 verify."""
    target = password_hash or _dummy()
    try:
        ok = _bounded(_hasher.verify, target, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    return bool(ok and password_hash)


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def policy_error(password: str) -> str | None:
    if not isinstance(password, str):
        return "パスワードが不正です"
    if len(password) < MIN_LEN or len(password) > MAX_LEN:
        return f"パスワードは {MIN_LEN}〜{MAX_LEN} 文字にしてください"
    if "\x00" in password:
        return "パスワードに使えない文字が含まれています"
    return None


def normalize_username(username: str) -> str:
    return unicodedata.normalize("NFKC", username or "").strip().lower()


def valid_username(username_norm: str) -> bool:
    return bool(USERNAME_RE.match(username_norm))
