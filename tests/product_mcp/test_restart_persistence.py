"""Client registrations, issued tokens and refresh survive a process restart (S3-A NOT RUN item),
and only with the same signing key / store encryption key."""
import json

from conftest import authorize, base_env, call, free_port, idp_scopes, refresh, running, tool_result

V1 = "00000000-0000-4000-8000-0000000000a1"


def _env(idp, port, store, **kw):
    grants = json.dumps({f"{idp}|alice": {"roles": ["reader"], "vehicle_ids": [V1]}})
    return base_env(idp, port, store, MCP_GRANTS="static", MCP_ALLOW_STATIC_GRANTS="1",
                    MCP_STATIC_GRANTS_JSON=grants, **kw)


def test_tokens_and_refresh_survive_restart(idp, tmp_path):
    port = free_port()
    env = _env(idp, port, tmp_path / "store")
    with running(env, port) as srv, idp_scopes("telemetry.read"):
        flow = authorize(srv, "alice")
        at = flow["token"]["access_token"]
        assert tool_result(call(srv, at, "list_vehicles"))["vehicles"]
    # store at rest is encrypted: no upstream JWT (id_token), token field names or user id in plain text
    blob = b"".join(p.read_bytes() for p in (tmp_path / "store").rglob("*") if p.is_file())
    assert blob, "persistent store is empty"
    for needle in (b"eyJ", b"refresh_token", b"id_token", b"alice"):
        assert needle not in blob

    with running(env, port) as srv, idp_scopes("telemetry.read"):  # new process state, same volume/keys
        assert tool_result(call(srv, at, "list_vehicles"))["vehicles"]
        r = refresh(flow)
        assert r.status_code == 200, r.text
        assert tool_result(call(srv, r.json()["access_token"], "list_vehicles"))["vehicles"]


def test_restart_with_rotated_keys_invalidates_sessions(idp, tmp_path):
    port = free_port()
    env = _env(idp, port, tmp_path / "store")
    with running(env, port) as srv, idp_scopes("telemetry.read"):
        flow = authorize(srv, "alice")
    rotated = {**env, "MCP_JWT_SIGNING_KEY": "rotated-signing-key-" + "r" * 32}
    with running(rotated, port) as srv:
        assert call(srv, flow["token"]["access_token"], "list_vehicles").status_code == 401
    rotated_store = {**env, "MCP_STORAGE_ENCRYPTION_KEY": "rotated-storage-key-" + "q" * 32}
    with running(rotated_store, port) as srv:
        assert call(srv, flow["token"]["access_token"], "list_vehicles").status_code == 401
