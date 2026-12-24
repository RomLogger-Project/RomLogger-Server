"""State rules shared by the requester side (service) and the device side (delivery)."""

OPEN = ("queued", "waiting_ecu")
REPORT_STATES = ("waiting_ecu", "started", "rejected", "failed", "expired")
DEVICE_FINAL = ("started", "rejected", "failed", "expired")

# clock_timestamp(), not now(): the transaction may have waited for the vehicle lock, and the
# device counts the remaining seconds from this answer.
SELECT_SQL = """
    SELECT r.*, r.expires_at<=clock_timestamp() AS is_expired,
           extract(epoch FROM clock_timestamp()-r.issued_at)::float8 AS age_seconds,
           extract(epoch FROM r.expires_at-clock_timestamp())::float8 AS valid_for_seconds
    FROM v1_recording_requests r
"""


def overdue(row) -> bool:
    """True when the Server must close this open request as expired."""
    return row["status"] in OPEN and row["is_expired"]


def close(db, row, status, reason, run_id=None):
    db.execute("""UPDATE v1_recording_requests
                  SET status=%s,status_reason=%s,run_id=COALESCE(%s,run_id),updated_at=now()
                  WHERE recording_request_id=%s""",
               (status, reason, run_id, row["recording_request_id"]))


def close_overdue(db, row):
    # Same column set as the MCP role may update (db_roles.COLUMN_UPDATE).
    db.execute("""UPDATE v1_recording_requests
                  SET status='expired',status_reason='expired',updated_at=now()
                  WHERE recording_request_id=%s""", (row["recording_request_id"],))
