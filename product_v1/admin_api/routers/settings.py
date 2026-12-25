"""Server settings and AI access (contract docs/interfaces/admin_api_v1.md §8)."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field

from ... import ai_access, server_settings, store
from ...principal import Principal
from .. import audit
from ..auth import require_owner
from ..errors import AdminHTTPError, bad_request
from .common import Body, audited, deny

router = APIRouter(prefix="/admin/v1", dependencies=[Depends(require_owner)])

MESSAGES = {
    "invalid_public_url": "公開URLは https://example.com の形で入力してください",
    "public_url_needs_https": "公開URLは https で始まる必要があります",
    "setting_locked": "この設定はサーバーの環境変数で固定されています",
    "invalid_value": "入力が不正です",
    "invalid_subject": "利用者IDは「発行元|ID」の形で入力してください",
    "invalid_role": "権限の組み合わせが不正です",
    "invalid_label": "表示名は 1〜200 文字にしてください",
    "unknown_vehicle": "車両が見つかりません",
}


class SettingsBody(Body):
    public_url: str | None = None
    plan_delivery: bool | None = None
    announce_gzip: bool | None = None
    ai_enabled: bool | None = None
    ai_clients: list[str] | None = Field(default=None, max_length=10)


class AccessBody(Body):
    subject: str = Field(max_length=512)
    label: str | None = Field(default=None, max_length=200)
    roles: list[str] = Field(max_length=2)
    vehicle_ids: list[UUID] = Field(max_length=1000)


def _error(code: str) -> AdminHTTPError:
    if code == "setting_locked":
        return AdminHTTPError(409, code, MESSAGES[code])
    return bad_request(MESSAGES.get(code, "入力が不正です"), code)


@router.get("/settings")
def get_settings():
    with store.connect() as db:
        return server_settings.view(db)


@router.post("/settings")
def change_settings(body: SettingsBody, p: Principal = Depends(require_owner)):
    changes = body.model_dump(exclude_none=True)
    try:
        with store.connect() as db:
            server_settings.save(db, changes)
            for key in changes:      # same transaction as the change
                audit.record(db, p, "settings.change", "setting", key.replace("_", "-"), "ok")
            return server_settings.view(db)
    except server_settings.SettingError as exc:
        raise deny(p, "settings.change", "setting", exc.key.replace("_", "-"), _error(exc.code)) from None


@router.get("/ai-access")
def get_ai_access():
    return {"local_issuer": ai_access.LOCAL_ISSUER, "access": ai_access.list_access()}


@router.post("/ai-access")
def change_ai_access(body: AccessBody, p: Principal = Depends(require_owner)):
    actor = "web:" + audit.subject_sha256(p.subject)[:16]
    try:
        ai_access.set_access(actor, body.subject, body.roles, body.vehicle_ids, body.label)
    except ai_access.AccessError as exc:
        raise deny(p, "ai_access.change", "ai_user", None, _error(exc.code)) from None
    audited(p, "ai_access.change", "ai_user", audit.subject_sha256(body.subject)[:16], "ok")
    return get_ai_access()
