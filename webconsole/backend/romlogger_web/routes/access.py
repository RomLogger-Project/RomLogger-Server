"""Who a vehicle is shared with (docs/interfaces/vehicle_access_v1.md §4).

Only reads: the user names are here (auth store), the access rows in PostgreSQL. Changes go
through ``/api/admin/vehicles/{vid}/access``.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import Request

from .. import vehicle_access as va
from ..auth import passwords
from ..db import DataError
from ..http import Ctx
from ..queries.common import _iso


def register(app, c: Ctx) -> None:
    users = app.state.auth.store

    @app.get("/api/vehicles/{vid}/access")
    def shares(request: Request, vid: UUID):
        c.checker.require()
        with c.database.read() as conn:
            if not c.vehicle_scope(conn, vid, request).manage:
                raise DataError(403, "forbidden", "この操作の権限がありません")
            rows = va.shares(conn, vid)
        names = {u["id"]: u for u in users.users()}
        return {"items": [{
            "user_id": r["user_id"], "username": names[r["user_id"]]["username"] if r["user_id"] in names else None,
            "disabled": r["user_id"] in names and bool(names[r["user_id"]]["disabled"]),
            "role": r["role"], "show_position": r["show_position"], "allow_ai": r["allow_ai"],
            "expires_at": _iso(r["expires_at"]), "expired": r["expired"],
            "active_devices": r["active_devices"]} for r in rows]}

    @app.get("/api/vehicles/{vid}/access/user")
    def find_user(request: Request, vid: UUID, username: str):
        """The id of exactly this user name: a manager can share without seeing all users."""
        c.checker.require()
        with c.database.read() as conn:
            if not c.vehicle_scope(conn, vid, request).manage:
                raise DataError(403, "forbidden", "この操作の権限がありません")
        norm = passwords.normalize_username(username) if len(username) <= 256 else ""
        user = users.user_by_name(norm) if passwords.valid_username(norm) else None
        if user is None or user["disabled"]:
            raise DataError(404, "user_not_found", "このユーザー名の利用者は見つかりません")
        if user["role"] == "owner":
            raise DataError(409, "user_is_owner", "オーナーは、共有しなくてもすべての車両を使えます")
        return {"user_id": user["id"], "username": user["username"]}
