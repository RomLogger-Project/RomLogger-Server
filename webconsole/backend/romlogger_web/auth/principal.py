"""The authenticated identity shared by every auth method (contract §2)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WebPrincipal:
    user_id: str          # internal stable ID (UUID4 string)
    username: str         # display only; never logged or audited
    role: str             # "owner" | "viewer"
    method: str           # "local" | "oidc" (how this session authenticated)
    session_ref: str      # first 16 hex of SHA-256(session id), for log correlation
