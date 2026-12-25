"""Roles per vehicle: management API and AI callers (docs/interfaces/vehicle_access_v1.md).

Runs against DATABASE_URL like the other tests/test_product_v1*.py; synthetic data only.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from product_v1 import store, vehicle_access
from product_v1.read_model import _common as c
from product_v1.read_model import pg
from product_v1.read_model.fixtures import MockReadModel
from test_product_v1_admin_api_w3 import EXCHANGE, admin, agent, audit_rows, h, new_vehicle, post  # noqa: F401


@pytest.fixture
def user():
    return str(uuid4())


def member(uid: str) -> dict:
    return {"role": "viewer", "sub": "web:" + uid}


def share(admin, vid, uid, role="viewer", by=None, **kw):
    return post(admin, f"/admin/v1/vehicles/{vid}/access", {"user_id": uid, "role": role, **kw}, **(by or {}))


def expire(uid):
    with store.connect() as db:
        db.execute("UPDATE v1_vehicle_access SET expires_at=now() - interval '1 second' WHERE user_id=%s", (uid,))


def soon(**kw) -> str:
    return (datetime.now(timezone.utc) + timedelta(**kw)).isoformat()


def test_only_managers_get_in_and_only_to_their_vehicles(admin, user):  # noqa: F811
    mine, other = new_vehicle(admin)["vehicle_id"], new_vehicle(admin)["vehicle_id"]
    me = member(user)
    get = lambda path: admin.get(path, headers=h(**me))  # noqa: E731
    assert get("/admin/v1/vehicles").status_code == 403                # nothing shared
    assert share(admin, mine, user).status_code == 200
    assert get("/admin/v1/vehicles").status_code == 403                # viewer: read only
    assert share(admin, mine, user, "manager").status_code == 200
    assert [v["vehicle_id"] for v in get("/admin/v1/vehicles").json()["vehicles"]] == [mine]
    assert get("/admin/v1/me").json()["owner"] is False and get("/admin/v1/me").json()["vehicle_count"] == 1
    for path in (f"/admin/v1/vehicles/{other}", f"/admin/v1/devices?vehicle_id={other}",
                 f"/admin/v1/vehicles/{other}/enrollment-codes", f"/admin/v1/vehicles/{other}/logger-definition",
                 f"/admin/v1/display/requests?vehicle_id={other}", f"/admin/v1/display/options?vehicle_id={other}",
                 f"/admin/v1/plans?vehicle_id={other}"):
        assert get(path).status_code == 404, path
    for path, body in ((f"/admin/v1/vehicles/{other}/display-name", {"display_name": "x"}),
                       ("/admin/v1/enrollment-codes", {"vehicle_id": other}),
                       (f"/admin/v1/vehicles/{other}/access", {"user_id": user, "role": "viewer"}),
                       (f"/admin/v1/vehicles/{other}/access/remove", {"user_id": user})):
        assert post(admin, path, body, **me).status_code == 404, path
    # The same operations work on the vehicle they manage.
    assert post(admin, f"/admin/v1/vehicles/{mine}/display-name", {"display_name": "合成B"}, **me).status_code == 200
    expire(user)
    assert get("/admin/v1/vehicles").status_code == 403


def test_owner_only_operations(admin, user):  # noqa: F811
    vid = new_vehicle(admin)["vehicle_id"]
    share(admin, vid, user, "manager")
    me = member(user)
    for path in ("/admin/v1/settings", "/admin/v1/ai-access"):
        assert admin.get(path, headers=h()).status_code == 200, path
        assert admin.get(path, headers=h(**me)).status_code == 403, path
    assert admin.get("/admin/v1/vehicles/removed", headers=h(**me)).status_code == 403
    assert post(admin, f"/admin/v1/vehicles/{vid}/remove", {"confirm_vehicle_id": vid}, **me).status_code == 403
    # A removed vehicle is out of reach, and back with the same people when it is restored.
    assert post(admin, f"/admin/v1/vehicles/{vid}/remove", {"confirm_vehicle_id": vid}).status_code == 200
    assert admin.get("/admin/v1/vehicles", headers=h(**me)).status_code == 403
    assert post(admin, f"/admin/v1/vehicles/{vid}/restore", {}).status_code == 200
    assert admin.get("/admin/v1/vehicles", headers=h(**me)).status_code == 200


def test_manager_shares_with_viewers_only(admin, user):  # noqa: F811
    vid = new_vehicle(admin)["vehicle_id"]
    co_manager, friend = str(uuid4()), str(uuid4())
    share(admin, vid, user, "manager")
    share(admin, vid, co_manager, "manager")
    me = member(user)
    assert share(admin, vid, friend, by=me, show_position=True, expires_at=soon(days=1)).status_code == 200
    assert share(admin, vid, friend, "manager", by=me).status_code == 403
    assert share(admin, vid, co_manager, by=me).status_code == 403           # no demotion
    assert share(admin, vid, user, by=me).status_code == 403                 # nor of oneself
    remove = f"/admin/v1/vehicles/{vid}/access/remove"
    assert post(admin, remove, {"user_id": co_manager}, **me).status_code == 403
    assert post(admin, remove, {"user_id": friend}, **me).status_code == 200
    assert post(admin, remove, {"user_id": friend}, **me).status_code == 200  # already gone
    assert post(admin, remove, {"user_id": co_manager}).status_code == 200
    rows = [(r["action"], r["result"]) for r in audit_rows(vid)]
    assert rows.count(("vehicle.unshare", "ok")) == 3 and any(a == "vehicle.share" and o != "ok" for a, o in rows)


def test_input_is_checked(admin, user):  # noqa: F811
    vid = new_vehicle(admin)["vehicle_id"]
    assert share(admin, vid, user, expires_at=soon(seconds=-5)).json()["error"]["code"] == "expiry_in_past"
    for kw in ({"expires_at": "2099-01-01T00:00:00"}, {"show_position": "yes"}, {"extra": 1}):
        assert share(admin, vid, user, **kw).status_code == 422, kw
    assert share(admin, vid, "a b").status_code == 422 and share(admin, vid, user, "owner").status_code == 422
    assert share(admin, str(uuid4()), user).status_code == 404


def test_manager_adds_a_vehicle_and_the_device_remembers_who_paired_it(admin, agent, user):  # noqa: F811
    share(admin, new_vehicle(admin)["vehicle_id"], user, "manager")
    me = member(user)
    vid = post(admin, "/admin/v1/vehicles", {"display_name": "合成C"}, **me).json()["vehicle_id"]
    code = post(admin, "/admin/v1/enrollment-codes", {"vehicle_id": vid}, **me).json()["pairing_code"]
    paired = agent.post(EXCHANGE, json={"code": code})
    assert paired.status_code in (200, 201), paired.text
    [device] = admin.get(f"/admin/v1/devices?vehicle_id={vid}", headers=h(**me)).json()["devices"]
    assert device["registered_by"] == user


def test_ai_caller_gets_shared_vehicles_only(admin, user):  # noqa: F811
    a, b, off, late = (UUID(new_vehicle(admin)["vehicle_id"]) for _ in range(4))
    share(admin, a, user, allow_ai=True)
    share(admin, b, user, "manager", allow_ai=True)
    share(admin, off, user, "manager")
    share(admin, late, user, allow_ai=True, expires_at=soon(days=1))
    with store.connect() as db:
        db.execute("UPDATE v1_vehicle_access SET expires_at=now() WHERE vehicle_id=%s", (late,))
    with store.connect() as db:
        p = vehicle_access.ai_principal(db, "romlogger|" + user, user)
        nobody = vehicle_access.ai_principal(db, "romlogger|x", "x")
    assert p.vehicle_ids == {a, b} and nobody.vehicle_ids == nobody.roles == frozenset()
    assert p.for_vehicle(a).roles == {"reader"} and p.for_vehicle(b).roles == {"reader", "planner"}
    assert p.for_vehicle(a).vehicle_ids == {a} and p.for_vehicle(off).vehicle_ids == frozenset()
    assert p.for_vehicle(off).roles == frozenset()
    assert p.hides_position(a) and p.for_vehicle(a).hides_position(a) and not p.hides_position(b)


@pytest.mark.parametrize("model", ["postgres", "mock"])
def test_read_model_refuses_the_position(admin, user, model):  # noqa: F811
    vid = UUID(new_vehicle(admin)["vehicle_id"])
    share(admin, vid, user, allow_ai=True)
    with store.connect() as db:
        p = vehicle_access.ai_principal(db, "romlogger|" + user, user)
    m = pg
    if model == "mock":
        m = MockReadModel()
        vid = next(iter(m.data["vehicles"]))
        p = replace(p, vehicle_ids=frozenset({vid}), vehicle_roles={}, position_hidden=frozenset({vid}))
    ids = ["P8", "gnss.latitude"]
    window = {"select": {"parameter_ids": ids}, "scope": {"from": "2026-12-15T00:00:00Z", "to": "2026-12-15T01:00:00Z"}}
    for call, args in ((m.get_vehicle_status, {"parameter_ids": ids}), (m.query_telemetry, window), (m.get_telemetry_stats, window)):
        with pytest.raises(c.ReadError) as e:
            call(p, vehicle_id=str(vid), **args)
        assert e.value.code == "position_not_shared"
    assert not c.POSITION_IDS & set(str(m.list_parameters(p, vehicle_id=str(vid))).split("'"))
