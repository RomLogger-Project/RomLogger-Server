"""#151 standing plan delivery: receipt re-check (#150), expired queue entries, delivery switch.

Synthetic mock device on PostgreSQL 16 only; no vehicle, ECU or phone is involved.
"""
from pathlib import Path

import pytest

from product_v1 import store
from product_v1.measurement import approval
from product_v1.measurement.errors import PlanError
from tests.test_product_v1_measurement_delivery import approved_plan, env, status  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def sql(text, *args):
    with store.connect() as db:
        cur = db.execute(text, args)
        return cur.fetchone() if cur.description else None


def db_status(cid):
    return sql("SELECT status FROM v1_command_requests WHERE command_id=%s", cid)["status"]


def leased(env):
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    dev.reconcile()
    assert dev.claim()["command"]["command_id"] == cmd["command_id"]
    return dev, d, cmd["command_id"]


def _revoke(env, d, cid):
    approval.revoke_approval(env["who"]("approver"), d["plan_revision_id"], "changed my mind")


def _expire_command(env, d, cid):
    sql("""UPDATE v1_command_requests SET issued_at=now()-interval '2 minutes',
           expires_at=now()-interval '1 second' WHERE command_id=%s""", cid)


def _expire_approval(env, d, cid):
    sql("""UPDATE v1_approval_scopes SET starts_at=now()-interval '2 minutes',
           expires_at=now()-interval '1 second' WHERE approval_scope_id=
           (SELECT approval_scope_id FROM v1_command_requests WHERE command_id=%s)""", cid)


def _supersede(env, d, cid):
    approved_plan(env, params=("P8",))


def _device_off(env, d, cid):
    approval.set_device_delivery_mode(env["who"]("admin"), env["dev"].device, False)


def _switch_off(env, d, cid):
    env["monkeypatch"].setenv("ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY", "false")


INVALIDATE = [_revoke, _expire_approval, _supersede, _device_off, _switch_off]


@pytest.mark.parametrize("invalidate", INVALIDATE)
def test_receipt_of_a_no_longer_valid_plan_is_refused(env, invalidate):  # noqa: F811
    dev, d, cid = leased(env)
    invalidate(env, d, cid)
    r = dev.report(cid, "received")
    assert r.status_code == 409 and r.json()["error"]["code"] == "COMMAND_STATE_CONFLICT"
    # Not queued again and not claimed to be unexecuted: the device must settle it.
    assert db_status(cid) == "unknown"
    assert dev.report(cid, "received").status_code == 409
    # A client that stops on the refusal closes it, which unblocks the device.
    assert dev.report(cid, "rejected", result_reason="server_refused").status_code == 200
    assert dev.reconcile(last_command_id=cid)["status"] == "aligned"


@pytest.mark.parametrize("also_revoked", [False, True])
def test_late_receipt_of_an_expired_command_closes_without_blocking(env, also_revoked):  # noqa: F811
    """Both clients check expires_at themselves and report `expired` (review P2)."""
    dev, d, cid = leased(env)
    if also_revoked:
        _revoke(env, d, cid)
    _expire_command(env, d, cid)
    _expire_approval(env, d, cid)
    assert dev.report(cid, "received").status_code == (409 if also_revoked else 200)
    assert dev.report(cid, "expired", result_reason="expired_before_apply").status_code == 200
    assert db_status(cid) == "expired"
    _, new = approved_plan(env, params=("P8",), issue_to=dev)
    dev.reconcile(last_command_id=cid)
    assert dev.claim()["command"]["command_id"] == new["command_id"]


def test_client_that_applies_despite_the_refusal_is_still_recorded_truthfully(env):  # noqa: F811
    """Android keeps going after a 409 on received; its later evidence must not be lost."""
    dev, d, cid = leased(env)
    _revoke(env, d, cid)
    assert dev.report(cid, "received").status_code == 409
    assert dev.report(cid, "applying").status_code == 200
    prof = dev.profile(["P8", "P13"])
    for state in ("applied_unverified", "verified"):
        assert dev.report(cid, state, observed_profile_revision_id=prof).status_code == 200
    s = status(env, d)
    assert s["state"] == "revoked" and s["commands"][0]["stages"]["application"] == "verified"


def test_revoke_after_accepted_receipt_does_not_block_the_result(env):  # noqa: F811
    dev, d, cid = leased(env)
    assert dev.report(cid, "received").status_code == 200
    _revoke(env, d, cid)
    assert dev.report(cid, "applying").status_code == 200
    assert dev.report(cid, "failed", result_reason="synthetic").status_code == 200
    assert db_status(cid) == "failed"


def test_expired_queue_entry_is_shown_expired_and_can_be_issued_again(env):  # noqa: F811
    dev = env["dev"]
    d, cmd = approved_plan(env, issue_to=dev)
    approver = env["who"]("approver")
    with pytest.raises(PlanError):          # still waiting: no duplicate delivery
        approval.issue_apply_command(approver, d["plan_revision_id"], dev.device)
    _expire_command(env, d, cmd["command_id"])
    c = status(env, d)["commands"][0]
    assert c["status"] == "expired"
    assert c["stages"]["delivery"] == "not_delivered" and c["stages"]["application"] == "expired"
    again = approval.issue_apply_command(approver, d["plan_revision_id"], dev.device)
    assert db_status(cmd["command_id"]) == "expired"
    dev.reconcile()
    assert dev.claim()["command"]["command_id"] == again["command_id"]


def test_expired_lease_still_blocks_reissue(env):  # noqa: F811
    """Once a device took the command, expiry is no proof that it did not run."""
    dev, d, cid = leased(env)
    _expire_command(env, d, cid)
    with pytest.raises(PlanError) as e:
        approval.issue_apply_command(env["who"]("approver"), d["plan_revision_id"], dev.device)
    assert e.value.code == "conflict" and db_status(cid) == "leased"


def test_only_the_permitted_device_gets_a_plan_when_delivery_is_always_on(env):  # noqa: F811
    from tests.test_product_v1_measurement_delivery import make_device
    d, _ = approved_plan(env, issue_to=env["dev"])
    other = make_device(env["client"], env["vehicle"])
    with pytest.raises(PlanError):
        approval.issue_apply_command(env["who"]("approver"), d["plan_revision_id"], other.device)
    other.reconcile()
    assert other.claim()["status"] == "none"


def test_production_compose_has_one_default_off_switch_for_every_service():
    want = "${ROMLOGGER_PLAN_DELIVERY:-false}"
    for name in ("compose.production.yaml", "compose.webconsole.yaml"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for var in ("ROMLOGGER_ENABLE_COMMAND_CLAIM", "ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"):
            # api-v1 and product-mcp in the first file, admin-api in the overlay
            n = 2 if name == "compose.production.yaml" else 1
            assert text.count(f"{var}: {want}") == n, (name, var)
