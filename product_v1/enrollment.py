"""#101: one-time pairing code issuance (local admin CLI) and anonymous exchange.

Contract: docs/interfaces/device_enrollment_v1.md (v1.0). Runbook: docs/ops/device_enrollment.md.

Safety properties
- The 8-digit code is generated with ``secrets`` and persisted only as
  ``HMAC-SHA256(ROMLOGGER_ENROLLMENT_SECRET, code)``. Without a >=32-byte secret both
  issuance and exchange are disabled (fail closed).
- A code is bound to an EXISTING vehicle by the operator. The anonymous exchange can
  neither choose nor create a vehicle.
- Consuming the code and creating the device happen in ONE transaction; the code row is
  locked (``FOR UPDATE``) so concurrent exchanges of the same code succeed at most once.
- The plaintext device token is returned once; only its SHA-256 is stored (same as the
  existing admin/credentials tools). Nothing here ever re-issues a token on its own.
- Exchange attempts are counted in PostgreSQL (shared by every worker and across
  restarts) per source and globally. Forwarded headers are trusted only from
  ``ROMLOGGER_TRUSTED_PROXIES``.
- Codes, tokens and the secret never appear in exceptions, error bodies or logs. The
  CLI prints the code exactly once to the operator.
"""
import argparse
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
from datetime import datetime
from uuid import UUID, uuid4

import psycopg

from . import store

CODE_RE = re.compile(r"^[0-9]{8}$")
SECRET_ENV = "ROMLOGGER_ENROLLMENT_SECRET"
MIN_SECRET_BYTES = 32
DEFAULT_TTL_SECONDS = 300
MIN_TTL_SECONDS, MAX_TTL_SECONDS = 60, 900
WINDOW_MINUTES = 10
DEFAULT_SOURCE_LIMIT = 10
DEFAULT_GLOBAL_LIMIT = 30
GLOBAL_BUCKET = "global"


class EnrollmentError(Exception):
    """Safe, value-free error for the exchange API."""

    def __init__(self, status: int, code: str, message: str, retryable: bool = False,
                 retry_after: int | None = None):
        self.status, self.code, self.message = status, code, message
        self.retryable, self.retry_after = retryable, retry_after
        super().__init__(code)


def rejected() -> EnrollmentError:
    # Invalid, expired, consumed and revoked codes are intentionally indistinguishable.
    return EnrollmentError(400, "ENROLLMENT_CODE_REJECTED",
                           "Pairing code is invalid, expired or already used; "
                           "request a new code")


def unavailable() -> EnrollmentError:
    return EnrollmentError(503, "ENROLLMENT_UNAVAILABLE",
                           "Device enrollment is not enabled on this server")


# ---------------------------------------------------------------- configuration

def secret_key() -> bytes | None:
    raw = os.environ.get(SECRET_ENV, "")
    value = raw.encode("utf-8")
    return value if len(value) >= MIN_SECRET_BYTES else None


def enabled() -> bool:
    return secret_key() is not None


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if 1 <= value <= 1000 else default


def limits() -> tuple[int, int]:
    return (_int_env("ROMLOGGER_ENROLLMENT_SOURCE_LIMIT", DEFAULT_SOURCE_LIMIT),
            _int_env("ROMLOGGER_ENROLLMENT_GLOBAL_LIMIT", DEFAULT_GLOBAL_LIMIT))


def allow_insecure_http() -> bool:
    # Local tests only. Production never sets this (HTTPS is terminated by the proxy).
    return os.environ.get("ROMLOGGER_ENROLLMENT_ALLOW_HTTP", "").lower() == "true"


def trusted_proxies() -> list:
    nets = []
    for item in os.environ.get("ROMLOGGER_TRUSTED_PROXIES", "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue  # ignore malformed entries: never widens trust
    return nets


def _is_trusted(addr: str | None, nets: list) -> bool:
    if not addr or not nets:
        return False
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return any(ip in net for net in nets)


def client_context(peer: str | None, headers) -> tuple[str, bool]:
    """Return (source address, is_https) honoring forwarded headers only from
    configured trusted proxies. ``headers`` is a case-insensitive mapping."""
    nets = trusted_proxies()
    source = peer or "unknown"
    https = False
    if _is_trusted(peer, nets):
        forwarded = [p.strip() for p in (headers.get("x-forwarded-for") or "").split(",")
                     if p.strip()]
        # Walk right-to-left past our own proxies; the first untrusted hop is the client.
        for hop in reversed(forwarded):
            source = hop
            if not _is_trusted(hop, nets):
                break
        proto = (headers.get("x-forwarded-proto") or "").split(",")[-1].strip().lower()
        https = proto == "https"
    return source, https


# ---------------------------------------------------------------- primitives

def _mac(key: bytes, label: str, value: str) -> str:
    return hmac.new(key, f"{label}:{value}".encode("utf-8"), hashlib.sha256).hexdigest()


def code_hmac(key: bytes, code: str) -> str:
    return _mac(key, "romlogger-enrollment-code-v1", code)


def source_bucket(key: bytes, source: str) -> str:
    # IPv6 clients usually control a whole /64, so count the /64 as one source.
    # The raw client address is not stored either.
    try:
        ip = ipaddress.ip_address(source)
        if ip.version == 6 and ip.ipv4_mapped is None:
            source = str(ipaddress.ip_network(f"{ip}/64", strict=False))
        elif ip.version == 6:
            source = str(ip.ipv4_mapped)
    except ValueError:
        pass
    return "src:" + _mac(key, "romlogger-enrollment-source-v1", source)[:40]


def generate_code() -> str:
    return f"{secrets.randbelow(10 ** 8):08d}"


def display_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


# ---------------------------------------------------------------- rate limiting

def _count(db, bucket: str, limit: int) -> int | None:
    """Record one attempt; return Retry-After seconds when over the limit.

    Retry-After is the time until enough minute slots age out of the window for the
    bucket to drop back to the limit (not merely until the oldest slot expires)."""
    db.execute("""
        INSERT INTO v1_enrollment_attempts(bucket,slot,attempts)
        VALUES (%s, date_trunc('minute', now()), 1)
        ON CONFLICT (bucket,slot)
        DO UPDATE SET attempts = v1_enrollment_attempts.attempts + 1
    """, (bucket,))
    rows = db.execute(f"""
        SELECT attempts,
               extract(epoch FROM (slot + interval '{WINDOW_MINUTES} minutes' - now())) AS ages_out
        FROM v1_enrollment_attempts
        WHERE bucket=%s AND slot > now() - interval '{WINDOW_MINUTES} minutes'
        ORDER BY slot
    """, (bucket,)).fetchall()
    total = sum(r["attempts"] for r in rows)
    if total <= limit:
        return None
    for r in rows:
        total -= r["attempts"]
        if total < limit:  # the next attempt would then be allowed
            return max(1, math.ceil(float(r["ages_out"])))
    return WINDOW_MINUTES * 60


def check_rate_limit(key: bytes, source: str) -> None:
    """Committed before the code is evaluated, so failed guesses always count.

    The per-source bucket is checked first; a blocked source does not consume the
    global budget. Without trusted proxies every request behind the proxy shares one
    source, which is stricter (fail closed), not weaker."""
    source_limit, global_limit = limits()
    with store.connect() as db:
        wait = _count(db, source_bucket(key, source), source_limit)
        if wait is None:
            wait = _count(db, GLOBAL_BUCKET, global_limit)
        # No DELETE here: the runtime role has none. Old slots are pruned by the owner
        # CLI (issue / reset-rate-limit), and only the last window is ever summed.
    if wait is not None:
        raise EnrollmentError(429, "ENROLLMENT_RATE_LIMITED",
                              "Too many pairing attempts; wait before retrying",
                              retryable=True, retry_after=wait)


# ---------------------------------------------------------------- exchange

def exchange(code: str, source: str) -> dict:
    key = secret_key()
    if key is None:
        raise unavailable()
    if not isinstance(code, str) or not CODE_RE.fullmatch(code):
        raise rejected()  # API validates first; defensive only
    check_rate_limit(key, source)
    token = secrets.token_urlsafe(48)
    fingerprint = hashlib.sha256(token.encode("utf-8")).hexdigest()
    device_id = uuid4()
    with store.connect() as db:
        row = db.execute("""
            SELECT c.enrollment_id, c.vehicle_id, c.issued_by, v.display_name
            FROM v1_enrollment_codes c JOIN v1_vehicles v USING (vehicle_id)
            WHERE c.code_hmac=%s AND c.consumed_at IS NULL AND c.revoked_at IS NULL
              AND c.expires_at > now() AND v.removed_at IS NULL
            FOR UPDATE OF c
        """, (code_hmac(key, code),)).fetchone()
        if not row:
            raise rejected()
        db.execute("""INSERT INTO v1_devices(device_id,vehicle_id,token_sha256,registered_by)
                      VALUES (%s,%s,%s,%s)""", (device_id, row["vehicle_id"], fingerprint, row["issued_by"]))
        done = db.execute("""
            UPDATE v1_enrollment_codes SET consumed_at=now(), device_id=%s
            WHERE enrollment_id=%s AND consumed_at IS NULL AND revoked_at IS NULL
            RETURNING enrollment_id
        """, (device_id, row["enrollment_id"])).fetchone()
        if not done:  # unreachable under the row lock; never leave a half-made device
            db.rollback()
            raise rejected()
    return {
        "device_id": str(device_id),
        "vehicle_id": str(row["vehicle_id"]),
        "vehicle_display_name": row["display_name"],
        "device_token": token,
    }


# ---------------------------------------------------------------- admin (CLI only)

class AdminError(ValueError):
    pass


def issue_code(vehicle_id: UUID, ttl_seconds: int = DEFAULT_TTL_SECONDS,
               issued_by: str | None = None) -> dict:
    key = secret_key()
    if key is None:
        raise AdminError(f"{SECRET_ENV} is not set (>= {MIN_SECRET_BYTES} bytes); "
                         "enrollment is disabled")
    if not MIN_TTL_SECONDS <= ttl_seconds <= MAX_TTL_SECONDS:
        raise AdminError(f"ttl must be {MIN_TTL_SECONDS}..{MAX_TTL_SECONDS} seconds")
    for _ in range(8):
        code = generate_code()
        enrollment_id = uuid4()
        try:
            with store.connect() as db:
                vehicle = db.execute(
                    "SELECT vehicle_id,display_name FROM v1_vehicles"
                    " WHERE vehicle_id=%s AND removed_at IS NULL",
                    (vehicle_id,)).fetchone()
                if not vehicle:
                    raise AdminError("Unknown vehicle_id (create it with product_v1.admin)")
                prune_attempts(db)
                # Re-issuing supersedes every still-pending code for the vehicle.
                db.execute("""UPDATE v1_enrollment_codes SET revoked_at=now()
                              WHERE vehicle_id=%s AND consumed_at IS NULL
                                AND revoked_at IS NULL""", (vehicle_id,))
                row = db.execute("""
                    INSERT INTO v1_enrollment_codes(enrollment_id,vehicle_id,code_hmac,expires_at,issued_by)
                    VALUES (%s,%s,%s, now() + make_interval(secs => %s), %s)
                    RETURNING expires_at
                """, (enrollment_id, vehicle_id, code_hmac(key, code), ttl_seconds, issued_by)).fetchone()
        except psycopg.errors.UniqueViolation:
            continue  # same code value issued before; draw again
        return {
            "enrollment_id": str(enrollment_id),
            "vehicle_id": str(vehicle["vehicle_id"]),
            "vehicle_display_name": vehicle["display_name"],
            "pairing_code": code,
            "pairing_code_display": display_code(code),
            "expires_at": row["expires_at"].isoformat(),
            "warning": "Shown once. Enter it on the device before it expires; "
                       "do not paste it into issues, chats or logs.",
        }
    raise AdminError("Could not allocate a unique code; retry")


def _iso(value: datetime | None):
    return value.isoformat() if value else None


def vehicle_status(vehicle_id: UUID, limit: int = 10) -> dict:
    with store.connect() as db:
        vehicle = db.execute("SELECT display_name FROM v1_vehicles WHERE vehicle_id=%s",
                             (vehicle_id,)).fetchone()
        if not vehicle:
            raise AdminError("Unknown vehicle_id")
        rows = db.execute("""
            SELECT c.enrollment_id,c.created_at,c.expires_at,c.consumed_at,c.revoked_at,
                   c.device_id, d.revoked_at AS device_revoked_at, now() AS db_now
            FROM v1_enrollment_codes c LEFT JOIN v1_devices d USING (device_id)
            WHERE c.vehicle_id=%s ORDER BY c.created_at DESC LIMIT %s
        """, (vehicle_id, limit)).fetchall()
    codes = []
    for r in rows:
        state = ("consumed" if r["consumed_at"] else "revoked" if r["revoked_at"]
                 else "expired" if r["expires_at"] <= r["db_now"] else "pending")
        codes.append({
            "enrollment_id": str(r["enrollment_id"]), "state": state,
            "created_at": _iso(r["created_at"]), "expires_at": _iso(r["expires_at"]),
            "consumed_at": _iso(r["consumed_at"]), "revoked_at": _iso(r["revoked_at"]),
            "device_id": str(r["device_id"]) if r["device_id"] else None,
            "device_state": (None if not r["device_id"] else
                             "revoked" if r["device_revoked_at"] else "active"),
        })
    return {"vehicle_id": str(vehicle_id), "vehicle_display_name": vehicle["display_name"],
            "codes": codes}


def revoke_pending(vehicle_id: UUID) -> dict:
    with store.connect() as db:
        n = db.execute("""UPDATE v1_enrollment_codes SET revoked_at=now()
                          WHERE vehicle_id=%s AND consumed_at IS NULL
                            AND revoked_at IS NULL""", (vehicle_id,)).rowcount
    return {"vehicle_id": str(vehicle_id), "revoked_codes": n}


def prune_attempts(db) -> int:
    return db.execute("DELETE FROM v1_enrollment_attempts "
                      "WHERE slot < now() - interval '1 day'").rowcount


def reset_rate_limit() -> dict:
    with store.connect() as db:
        n = db.execute("DELETE FROM v1_enrollment_attempts").rowcount
    return {"deleted_attempt_rows": n}


def main():
    parser = argparse.ArgumentParser(
        description="RomLogger v1 device pairing codes (local admin only, not an API)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("issue", help="issue a one-time code for an existing vehicle")
    p.add_argument("--vehicle-id", type=UUID, required=True)
    p.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS)
    p = sub.add_parser("status", help="recent codes of a vehicle (never shows codes)")
    p.add_argument("--vehicle-id", type=UUID, required=True)
    p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("revoke", help="revoke every pending code of a vehicle")
    p.add_argument("--vehicle-id", type=UUID, required=True)
    sub.add_parser("reset-rate-limit", help="clear exchange attempt counters")
    args = parser.parse_args()
    store.require_schema()
    try:
        if args.command == "issue":
            result = issue_code(args.vehicle_id, args.ttl_seconds)
        elif args.command == "status":
            result = vehicle_status(args.vehicle_id, max(1, min(args.limit, 100)))
        elif args.command == "revoke":
            result = revoke_pending(args.vehicle_id)
        else:
            result = reset_rate_limit()
    except AdminError as exc:
        parser.exit(2, f"ERROR: {exc}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
