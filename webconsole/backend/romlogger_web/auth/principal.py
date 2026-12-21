from dataclasses import dataclass


@dataclass(frozen=True)
class WebPrincipal:
    user_id: str
    username: str
    role: str      # "owner" | "viewer"
    method: str    # "local" | "oidc"
    session_ref: str
