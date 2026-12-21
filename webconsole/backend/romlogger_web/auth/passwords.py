"""Password hashing with argon2-cffi (Argon2id, library default parameters)."""
from __future__ import annotations

import re
import secrets
import unicodedata

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LEN, MAX_LEN = 12, 256
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._@-]{0,63}$")

_hasher = PasswordHasher()
_dummy_hash: str | None = None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def _dummy() -> str:
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _hasher.hash(secrets.token_urlsafe(24))
    return _dummy_hash


def verify(password_hash: str | None, password: str) -> bool:
    """Constant-shape check: unknown users / no password still run one Argon2 verify."""
    target = password_hash or _dummy()
    try:
        ok = _hasher.verify(target, password)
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
