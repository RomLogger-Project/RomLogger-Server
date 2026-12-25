"""Shared HTTP helpers for the read routes (validation, time windows, CSV safety)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Callable
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Query, Request

from . import queries as q
from . import vehicle_access as va
from .config import Settings
from .contract import ContractChecker
from .db import Database, DataError

PID_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
DataQ = Annotated[str, Query(pattern="^(real|synthetic)$")]
DataAllQ = Annotated[str, Query(pattern="^(real|synthetic|all)$")]


def bad(message: str, code: str = "invalid_request") -> DataError:
    return DataError(422, code, message)


def _parse_date(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise bad(f"{name} は YYYY-MM-DD で指定してください") from None


def _parse_dt(value: str, name: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise bad(f"{name} は ISO 8601（タイムゾーン付き）で指定してください") from None
    if dt.tzinfo is None:
        raise bad(f"{name} にはタイムゾーンが必要です")
    return dt.astimezone(timezone.utc)


def local_day_bounds(d_from: date, d_to: date, tz: str) -> tuple[datetime, datetime]:
    """[start of d_from, start of d_to + 1 day) in tz, returned in UTC."""
    z = ZoneInfo(tz)
    lo = datetime.combine(d_from, time(0), tzinfo=z).astimezone(timezone.utc)
    hi = datetime.combine(d_to + timedelta(days=1), time(0), tzinfo=z).astimezone(timezone.utc)
    return lo, hi


def _pids(raw: str | None, maximum: int, required: bool) -> list[str]:
    items = [p.strip() for p in (raw or "").split(",") if p.strip()]
    if required and not items:
        raise bad("parameter_ids を1つ以上指定してください")
    if len(items) > maximum:
        raise bad(f"parameter_ids は最大 {maximum} 件です", "too_many_parameters")
    for p in items:
        if not PID_RE.match(p):
            raise bad("parameter_ids に使えない文字が含まれています")
    return list(dict.fromkeys(items))


_FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n", "|", "%")


def csv_safe(value) -> str:
    """Neutralise spreadsheet formula injection in TEXT cells (numbers stay numeric)."""
    if value is None:
        return ""
    s = str(value)
    if s and s[0] in _FORMULA:
        return "'" + s
    return s


@dataclass
class Ctx:
    """What a route module needs; built once in create_app."""
    s: Settings
    database: Database
    checker: ContractChecker
    display_tz: Callable[[], str]

    def vehicle_scope(self, conn, vid: UUID, request: Request) -> va.Access:
        """Every route about one vehicle calls this first. A vehicle that is not shared
        with the user looks exactly like one that does not exist."""
        access = va.for_vehicle(conn, request.state.principal, vid)
        if access is None or not q.vehicle_exists(conn, vid):
            raise DataError(404, "not_found", "車両が見つかりません")
        return access

    def tz_of(self, tz: str | None) -> str:
        name = tz or self.display_tz()
        try:
            ZoneInfo(name)
        except Exception:  # noqa: BLE001
            raise bad("tz が不正です") from None
        return name


Register = Callable[["object", Ctx], None]
