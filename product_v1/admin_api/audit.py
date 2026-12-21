"""Minimal append-only audit for management API changes (shared contract §3, W3/W4).

Stores time, action, target and result plus the SHA-256 of the principal subject
(``web:<user_id>`` from the Web assertion). Never stores secrets, pairing codes, tokens,
JWTs, e-mail addresses or free text; the DB CHECK constraints in migration 0009 reject
anything outside the allowed shapes.

Usage (W3-A routers, W4-A plans)::

    audit.record(db, principal, "device.revoke", "device", device_id, "ok")
    audit.record(db, principal, "plan.approve", "plan_revision", pid, "denied:conflict")

``record_new`` opens its own short transaction (for business functions that manage
their own connection). A failed audit write raises ``AuditError``. Two router policies:

* W3 (vehicles, devices, enrollment codes): the change and its audit row share one
  transaction, or the router answers 500 ``audit_failed`` - never silently unaudited.
* W4 (plans): the measurement service commits in its own transaction (and records
  decided_by/approved_by atomically there), so the audit row is written afterwards and
  the response carries ``audit_recorded: false`` if it could not be written
  (docs/interfaces/admin_api_v1_plans.md).
"""
from __future__ import annotations

import hashlib
import re

from .. import store
from ..principal import Principal

ACTION_RE = re.compile(r"^[a-z_]{1,32}(\.[a-z_]{1,32}){1,2}$")
KIND_RE = re.compile(r"^[a-z_]{1,32}$")
TARGET_RE = re.compile(r"^[0-9A-Za-z-]{1,64}$")
RESULT_RE = re.compile(r"^(ok|(denied|error):[a-z_]{1,40})$")


class AuditError(RuntimeError):
    pass


def subject_sha256(subject: str) -> str:
    return hashlib.sha256(subject.encode("utf-8")).hexdigest()


def _check(action: str, target_kind: str, target_id, result: str) -> str | None:
    tid = None if target_id is None else str(target_id)
    if not ACTION_RE.fullmatch(action) or not KIND_RE.fullmatch(target_kind):
        raise AuditError("invalid audit action or target kind")
    if tid is not None and not TARGET_RE.fullmatch(tid):
        raise AuditError("invalid audit target id")
    if not RESULT_RE.fullmatch(result):
        raise AuditError("invalid audit result")
    return tid


def record(db, principal: Principal, action: str, target_kind: str, target_id, result: str) -> None:
    """Insert one audit row using the caller's connection/transaction."""
    tid = _check(action, target_kind, target_id, result)
    db.execute("""INSERT INTO v1_admin_audit(subject_sha256,action,target_kind,target_id,result)
                  VALUES (%s,%s,%s,%s,%s)""",
               (subject_sha256(principal.subject), action, target_kind, tid, result))


def record_new(principal: Principal, action: str, target_kind: str, target_id, result: str) -> None:
    """Insert one audit row in its own transaction. Raises AuditError on any failure."""
    tid = _check(action, target_kind, target_id, result)
    try:
        with store.connect() as db:
            record(db, principal, action, target_kind, tid, result)
    except AuditError:
        raise
    except Exception as exc:  # noqa: BLE001 - the cause may carry connection details
        raise AuditError("audit write failed") from exc


def result_for(code: str, denied: bool = True) -> str:
    """``denied:<code>`` / ``error:<code>`` with the code reduced to [a-z_]."""
    safe = re.sub(r"[^a-z_]", "_", code.lower())[:40] or "unknown"
    return ("denied:" if denied else "error:") + safe
