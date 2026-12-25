"""AI callers who are not owners: vehicles shared in the Web Console (vehicle_access_v1.md §5).

The token check is FastMCP's real introspection client against a stand-in for the Web Console,
so this also shows that ``web_role`` reaches the authorization.
"""
from __future__ import annotations

import os
from uuid import UUID, uuid4

import psycopg
import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from conftest import ServerThread, base_env, call, free_port, tool_result

DB = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DB, reason="DATABASE_URL not set")
from product_v1.read_model.fixtures import MockReadModel  # noqa: E402

VEHICLES = sorted(MockReadModel().data["vehicles"], key=str)
A, B = VEHICLES[:2]
WINDOW = {"scope": {"from": "2026-12-15T00:00:00Z", "to": "2026-12-15T01:00:00Z"}}


@pytest.fixture()
def shared(tmp_path):
    """(call(token, tool, args), user): tokens are ``<web_role>:<user id>``."""
    from fastmcp.server.auth.providers.introspection import IntrospectionTokenVerifier
    from product_mcp import backends, config
    from product_mcp.authz import PgGrantStore
    from product_mcp.server import build_server

    async def introspect(request):
        role, _, uid = (await request.form())["token"].partition(":")
        extra = {} if role == "none" else {"web_role": role}
        return JSONResponse({"active": True, "iss": "romlogger", "sub": uid, "client_id": "romlogger-mcp",
                             "scope": "telemetry.read plan.draft", **extra})

    web, port = free_port(), free_port()
    settings = config.load(base_env("http://localhost:1", port, tmp_path / "s", DATABASE_URL=DB))
    auth = IntrospectionTokenVerifier(introspection_url=f"http://127.0.0.1:{web}/", client_id="x",
                                      client_secret="y", required_scopes=["telemetry.read"])
    app = build_server(settings, backends.load("mock"), PgGrantStore(DB), auth).http_app(
        stateless_http=True, json_response=True)
    user = str(uuid4())
    with psycopg.connect(DB, autocommit=True) as db:
        for vid in (A, B):
            db.execute("INSERT INTO v1_vehicles(vehicle_id, display_name) VALUES (%s,'synthetic') "
                       "ON CONFLICT DO NOTHING", (vid,))
    with ServerThread(Starlette(routes=[Route("/", introspect, methods=["POST"])]), web), ServerThread(app, port):
        srv = {"url": f"http://127.0.0.1:{port}/mcp"}
        yield (lambda token, tool, args=None: tool_result(call(srv, token, tool, args))), user
    with psycopg.connect(DB, autocommit=True) as db:
        db.execute("DELETE FROM v1_vehicle_access WHERE user_id=%s", (user,))


def share(user, vid: UUID, role="viewer", position=False, ai=True):
    with psycopg.connect(DB, autocommit=True) as db:
        db.execute("""INSERT INTO v1_vehicle_access(user_id, vehicle_id, role, show_position, allow_ai)
                      VALUES (%s,%s,%s,%s,%s) ON CONFLICT (user_id, vehicle_id) DO UPDATE SET role=EXCLUDED.role,
                      show_position=EXCLUDED.show_position, allow_ai=EXCLUDED.allow_ai""",
                   (user, vid, role, position, ai))


def test_only_shared_vehicles_and_roles(shared):
    ask, user = shared
    token = "viewer:" + user
    assert ask(token, "get_my_access")["granted"] is False
    assert ask(token, "list_vehicles")["tool_error"]["code"] == "forbidden"
    share(user, A)
    assert [v["vehicle_id"] for v in ask(token, "list_vehicles")["vehicles"]] == [str(A)]
    assert ask(token, "list_parameters", {"vehicle_id": str(B)})["tool_error"]["code"] == "not_found"
    share(user, B, "manager")
    # The planner role on B does not open planning on A.
    assert ask(token, "start_recording", {"vehicle_id": str(A)})["tool_error"]["code"] == "forbidden"
    assert ask(token, "start_recording", {"vehicle_id": str(B)}).get("tool_error", {}).get("code") != "forbidden"
    share(user, B, "manager", ai=False)
    assert ask(token, "list_parameters", {"vehicle_id": str(B)})["tool_error"]["code"] == "not_found"


def test_position_is_not_given_to_the_ai(shared):
    ask, user = shared
    token = "viewer:" + user
    share(user, A)
    a = {"vehicle_id": str(A), "include_synthetic": True}
    for tool, args in (("get_vehicle_status", {}), ("list_parameters", {}), ("list_measurement_runs", {}),
                       ("query_telemetry", {**WINDOW, "select": {"parameter_ids": ["P8"]}})):
        out = ask(token, tool, {**a, **args})
        assert "tool_error" not in out and "gnss.latitude" not in str(out), (tool, str(out)[:300])
    ids = {"parameter_ids": ["gnss.latitude"]}
    for tool, args in (("get_vehicle_status", ids), ("query_telemetry", {**WINDOW, "select": ids}),
                       ("get_telemetry_stats", {**WINDOW, "select": ids}),
                       ("get_drive_report", ids),
                       ("find_moments", {"conditions": [{"parameter_id": "gnss.latitude", "op": ">", "value": 0}]})):
        assert ask(token, tool, {**a, **args})["tool_error"]["code"] == "position_not_shared", tool
    share(user, A, position=True)
    assert "gnss.latitude" in str(ask(token, "list_parameters", a))


def test_a_tool_that_forgets_the_position_is_stopped(shared, monkeypatch):
    ask, user = shared
    share(user, A)
    monkeypatch.setattr("product_v1.read_model._common.POSITION_IDS", frozenset())
    out = ask("viewer:" + user, "list_parameters", {"vehicle_id": str(A), "include_synthetic": True})
    assert out["tool_error"]["code"] == "position_not_shared"


@pytest.mark.parametrize("role", ["owner", "none", "Owner"])
def test_grants_of_the_settings_page_are_for_owners(shared, role):
    ask, user = shared
    subject = "romlogger|" + user
    with psycopg.connect(DB, autocommit=True) as db:
        db.execute("INSERT INTO v1_mcp_subjects(subject) VALUES (%s)", (subject,))
        db.execute("INSERT INTO v1_mcp_role_grants(subject, role) VALUES (%s,'reader')", (subject,))
        db.execute("INSERT INTO v1_mcp_vehicle_grants(subject, vehicle_id) VALUES (%s,%s)", (subject, A))
    assert ask(f"{role}:{user}", "get_my_access")["granted"] is (role == "owner")
