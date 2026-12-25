"""Who sees which vehicle and whether the position is shown (vehicle_access_v1.md)."""
from __future__ import annotations

import json
import re

import pytest

from authutil import add_user, logged_in, make_settings
from romlogger_web.app import create_app
from romlogger_web.db import Database

POSITION = ("gnss.latitude", "gnss.longitude")
DAY = {"date": "2026-12-10"}


@pytest.fixture(scope="module")
def app(pg):
    s = make_settings(pg["web_url"])
    db = Database(s)
    yield create_app(s, db)
    db.close()


@pytest.fixture()
def member(app, owner):
    """(client, grant): a user who is not an owner, and a function that shares a vehicle."""
    with logged_in(app, "viewer") as c:
        uid = c.get("/api/auth/session").json()["user"]["id"]

        def grant(vid, role="viewer", position=False, expires="1 hour", user=uid):
            owner.execute(
                """INSERT INTO v1_vehicle_access(user_id, vehicle_id, role, show_position, expires_at)
                   VALUES (%s,%s,%s,%s, now() + %s::interval) ON CONFLICT (user_id, vehicle_id) DO UPDATE SET
                   role=EXCLUDED.role, show_position=EXCLUDED.show_position, expires_at=EXCLUDED.expires_at""",
                (user, vid, role, position, expires))
        yield c, grant
    owner.execute("DELETE FROM v1_vehicle_access")


def paths(app) -> list[str]:
    return sorted(p for p, ops in app.openapi()["paths"].items() if p.startswith("/api/vehicles/{vid}") and "get" in ops)


QUERY = {"month": "2026-12", "date": "2026-12-10", "from_date": "2026-12-10", "to_date": "2026-12-10",
         "from": "2026-12-10T00:00:00Z", "to": "2026-12-10T01:00:00Z", "parameter_ids": "P8", "parameter_id": "P8", "x": "P8", "y": "P9", "targets": "day:2026-12-10",
         "username": "nobody"}


def test_every_vehicle_route_hides_other_vehicles(app, member, va, vb):
    """Also covers routes added later: they are taken from the app."""
    c, grant = member
    grant(va, "manager")
    found = paths(app)
    assert len(found) >= 15
    for p in found:
        url = re.sub(r"\{run_id\}", vb, p)
        query = {**QUERY, "run_id": vb} if p.endswith("/checks") else QUERY
        assert c.get(url.replace("{vid}", va), params=query).status_code in (200, 404), p
        r = c.get(url.replace("{vid}", vb), params=query)
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found", (p, r.text[:200])
        assert r.json()["error"]["message"] == "車両が見つかりません", p


def test_list_and_roles(client, member, va, vb):
    c, grant = member
    assert c.get("/api/vehicles").json() == {"items": []}
    grant(va)
    items = c.get("/api/vehicles").json()["items"]
    assert [(v["vehicle_id"], v["access"]) for v in items] == [(va, {"role": "viewer", "show_position": False})]
    grant(va, "manager")
    assert c.get("/api/vehicles").json()["items"][0]["access"] == {"role": "manager", "show_position": True}
    everything = client.get("/api/vehicles").json()["items"]
    assert {va, vb} <= {v["vehicle_id"] for v in everything}
    assert all(v["access"] == {"role": "owner", "show_position": True} for v in everything)


def test_expiry_and_removal_apply_to_an_open_session(member, owner, va):
    c, grant = member
    grant(va)
    assert c.get(f"/api/vehicles/{va}/overview").status_code == 200
    grant(va, expires="-1 second")
    assert c.get(f"/api/vehicles/{va}/overview").status_code == 404
    assert c.get("/api/vehicles").json() == {"items": []}
    grant(va)
    owner.execute("DELETE FROM v1_vehicle_access")
    assert c.get(f"/api/vehicles/{va}/overview").status_code == 404


def _coordinates(client, va) -> set[str]:
    """Latitudes and longitudes as printed, from what the owner sees."""
    out = set()
    for t in client.get(f"/api/vehicles/{va}/trips", params=DAY).json()["trips"]:
        for seg in (t["track"] or {}).get("segments", []):
            for lat, lon, *_ in seg:
                out |= {f"{lat:.4f}"[:7], f"{lon:.4f}"[:8]}
    return out


def test_position_is_hidden_unless_shared(client, member, va):
    c, grant = member
    coords = _coordinates(client, va)
    assert coords
    pattern = re.compile(r"(?<![\d.:])(?:" + "|".join(map(re.escape, sorted(coords))) + ")")
    grant(va)
    trips = c.get(f"/api/vehicles/{va}/trips", params=DAY)
    assert trips.json()["show_position"] is False
    tracks = [t["track"] for t in trips.json()["trips"] if t["track"]]
    assert tracks and all(t["segments"] == [] and t["start"] is None and t["end"] is None for t in tracks)
    assert any(t["distance_m"] > 0 for t in tracks)
    run = trips.json()["trips"][0]["run_id"]
    texts = [trips.text] + [c.get(f"/api/vehicles/{va}{p}").text for p in ("/overview", f"/runs/{run}", "/parameters")]
    csv = c.get(f"/api/vehicles/{va}/export.csv", params={"run_id": run})
    assert csv.status_code == 200
    assert not [x for x in POSITION if x in csv.text]
    for text in texts:
        hit = pattern.search(text)
        assert hit is None, text[hit.start() - 200:hit.end() + 40]
    for p, q in ((f"export.csv?run_id={run}", "&include_position=true"),
                 (f"export.csv?run_id={run}&parameter_ids={POSITION[0]}", "&include_position=true"),
                 ("export.zip?", "include_position=true"), ("export/estimate?all_runs=true", "&include_position=true"),
                 (f"export.zip?format=romraider&run_id={run}", "&include_position=true")):
        r = c.get(f"/api/vehicles/{va}/{p}{q}")
        assert (r.status_code, r.json()["error"]["code"]) == (403, "position_not_shared"), p
    grant(va, position=True)
    shown = c.get(f"/api/vehicles/{va}/trips", params=DAY).json()
    assert shown["show_position"] and any(t["track"] and t["track"]["segments"] for t in shown["trips"])
    assert c.get(f"/api/vehicles/{va}/export.csv", params={"run_id": run, "include_position": True}).status_code == 200


def test_shares_are_for_managers(app, client, member, owner, va, vb):
    c, grant = member
    friend, _ = add_user(app, "friend-1", "viewer")
    boss, _ = add_user(app, "boss-1", "owner")
    grant(va)
    for p in ("access", "access/user?username=friend-1"):
        assert c.get(f"/api/vehicles/{va}/{p}").status_code == 403
    grant(va, "manager")
    grant(va, user=friend, expires="-1 hour")
    grant(va, user="gone-user")
    owner.execute("UPDATE v1_devices SET registered_by=%s WHERE vehicle_id=%s AND revoked_at IS NULL", (friend, va))
    items = {i["user_id"]: i for i in c.get(f"/api/vehicles/{va}/access").json()["items"]}
    assert len(items) == 3 and items["gone-user"]["username"] is None
    f = items[friend]
    assert (f["username"], f["role"], f["expired"], f["active_devices"] > 0) == ("friend-1", "viewer", True, True)
    assert "password" not in json.dumps(items)

    find = lambda name: c.get(f"/api/vehicles/{va}/access/user", params={"username": name})  # noqa: E731
    assert find("Friend-1").json() == {"user_id": friend, "username": "friend-1"}
    assert find("friend").status_code == 404 and find("x" * 500).status_code == 404 and find("").status_code == 404
    assert (find("boss-1").status_code, find("boss-1").json()["error"]["code"]) == (409, "user_is_owner")
    assert client.get(f"/api/vehicles/{vb}/access").json() == {"items": []}
    assert boss
