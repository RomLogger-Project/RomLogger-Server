"""Plan service error type (same code system as read_model.ReadError, contract §3/§4)."""

CODES = frozenset({"not_found", "forbidden", "invalid_argument", "limit_exceeded",
                   "conflict", "invalid_cursor", "unsupported", "timeout", "unavailable"})


class PlanError(Exception):
    """Safe error. message/details never contain SQL, tokens or location values."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        if code not in CODES:
            raise ValueError("unknown plan error code")
        self.code, self.message, self.details = code, message, dict(details or {})
        super().__init__(message)

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "details": self.details}
