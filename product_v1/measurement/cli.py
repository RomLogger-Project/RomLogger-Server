"""Management CLI for measurement plans (#71). Operator-run, never exposed via MCP/API.

Examples (synthetic environments only):
  python -m product_v1.measurement.cli --operator alice list-parameters --vehicle-id V
  python -m product_v1.measurement.cli --operator alice draft --vehicle-id V \
      --purpose "idle check" --param P8 --param P9:5 --expires-in 3600
  python -m product_v1.measurement.cli --operator alice show --plan-revision-id P
  python -m product_v1.measurement.cli --operator alice approve --plan-revision-id P \
      --confirm-hash 0123456789ab [--accept-unverified]
  python -m product_v1.measurement.cli --operator alice issue --plan-revision-id P \
      --device-id D
  python -m product_v1.measurement.cli --operator alice reject|revoke --plan-revision-id P
  python -m product_v1.measurement.cli --operator alice simulated-device --device-id D --on
  python -m product_v1.measurement.cli --operator alice resolve-unknown --command-id C \
      --as failed|cancelled --reason "checked on device: plan not applied" --device-state-checked

``approve`` requires the operator to restate the plan content hash prefix shown
by ``show``; there is no automatic or AI-driven approval path. Output is JSON.

``resolve-unknown`` (M3 #144) closes an UNKNOWN command - or an EXPIRED one the
device left in received/applying/applied_unverified - as failed/cancelled only
after the operator checked the device's actual state; it never marks success and
never re-delivers. Do not put secrets, tokens or locations in ``--reason``.
"""
import argparse
import json
import sys
from uuid import UUID

from .. import store
from ..principal import Principal
from . import approval, service
from .errors import PlanError


def _vehicle_of_plan(plan_id):
    with store.connect() as db:
        row = db.execute("SELECT vehicle_id FROM v1_measurement_plans WHERE plan_revision_id=%s",
                         (plan_id,)).fetchone()
    if row is None:
        raise PlanError("not_found", "Plan revision not found")
    return row["vehicle_id"]


def _vehicle_of_device(device_id):
    with store.connect() as db:
        row = db.execute("SELECT vehicle_id FROM v1_devices WHERE device_id=%s",
                         (device_id,)).fetchone()
    if row is None:
        raise PlanError("not_found", "Device not found")
    return row["vehicle_id"]


def _vehicle_of_command(command_id):
    with store.connect() as db:
        row = db.execute("SELECT vehicle_id FROM v1_command_requests WHERE command_id=%s",
                         (command_id,)).fetchone()
    if row is None:
        raise PlanError("not_found", "Command not found")
    return row["vehicle_id"]


def _principal(operator, roles, vehicle_id):
    # Local operator with DB access == trusted management context. The operator
    # name is recorded as approved_by/decided_by for audit.
    return Principal("cli:" + operator, frozenset(roles), frozenset({vehicle_id}))


def _param(text):
    pid, sep, rate = text.partition(":")
    return {"parameter_id": pid, "rate_hz": float(rate) if sep else None}


def build_parser():
    ap = argparse.ArgumentParser(prog="python -m product_v1.measurement.cli",
                                 description="RomLogger measurement plan management")
    ap.add_argument("--operator", required=True, help="Human operator name (audit)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list-parameters")
    p.add_argument("--vehicle-id", type=UUID, required=True)
    p.add_argument("--sensor-kind", choices=("ecu", "gnss", "imu"))
    p = sub.add_parser("draft")
    p.add_argument("--vehicle-id", type=UUID, required=True)
    p.add_argument("--purpose", required=True)
    p.add_argument("--param", action="append", type=_param, required=True,
                   help="PARAMETER_ID or PARAMETER_ID:RATE_HZ (repeatable)")
    p.add_argument("--base-plan-revision-id", type=UUID)
    p.add_argument("--expires-in", type=int, default=3600)
    for name in ("show", "status"):
        p = sub.add_parser(name)
        p.add_argument("--plan-revision-id", type=UUID, required=True)
    p = sub.add_parser("approve")
    p.add_argument("--plan-revision-id", type=UUID, required=True)
    p.add_argument("--confirm-hash", required=True)
    p.add_argument("--approval-seconds", type=int, default=3600)
    p.add_argument("--accept-unverified", action="store_true")
    p.add_argument("--reason")
    for name in ("reject", "revoke"):
        p = sub.add_parser(name)
        p.add_argument("--plan-revision-id", type=UUID, required=True)
        p.add_argument("--reason")
    p = sub.add_parser("issue")
    p.add_argument("--plan-revision-id", type=UUID, required=True)
    p.add_argument("--device-id", type=UUID, required=True)
    p.add_argument("--expires-in", type=int, default=900)
    p.add_argument("--expected-profile-revision-id", type=UUID)
    p = sub.add_parser("simulated-device")
    p.add_argument("--device-id", type=UUID, required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--on", action="store_true")
    g.add_argument("--off", action="store_true")
    p = sub.add_parser("resolve-unknown",
                       help="Close an UNKNOWN or expired stalled command after checking the device")
    p.add_argument("--command-id", type=UUID, required=True)
    p.add_argument("--as", dest="resolved_status", choices=("failed", "cancelled"),
                   required=True)
    p.add_argument("--reason", required=True, help="What was checked on the device (1-500)")
    p.add_argument("--device-state-checked", action="store_true",
                   help="Required: the device's actual state was checked by a person")
    return ap


def run(argv=None) -> dict:
    args = build_parser().parse_args(argv)
    op = args.operator.strip()
    if not op:
        raise PlanError("invalid_argument", "Operator name required", {"field": "operator"})
    c = args.cmd
    if c == "list-parameters":
        return service.list_plannable_parameters(
            _principal(op, {"reader"}, args.vehicle_id), args.vehicle_id, args.sensor_kind)
    if c == "draft":
        return service.create_plan_draft(
            _principal(op, {"planner"}, args.vehicle_id), args.vehicle_id, args.purpose,
            args.param, args.base_plan_revision_id, args.expires_in)
    if c == "simulated-device":
        vid = _vehicle_of_device(args.device_id)
        return approval.set_device_delivery_mode(
            _principal(op, {"admin"}, vid), args.device_id, bool(args.on))
    if c == "resolve-unknown":
        vid = _vehicle_of_command(args.command_id)
        return approval.resolve_unknown_command(
            _principal(op, {"approver"}, vid), args.command_id, args.resolved_status,
            args.reason, bool(args.device_state_checked))
    vid = _vehicle_of_plan(args.plan_revision_id)
    who = _principal(op, {"approver"}, vid)
    if c in ("show", "status"):
        return approval.show_plan(who, args.plan_revision_id)
    if c == "approve":
        return approval.approve_plan(who, args.plan_revision_id, args.confirm_hash,
                                     args.approval_seconds, args.accept_unverified, args.reason)
    if c == "reject":
        return approval.reject_plan(who, args.plan_revision_id, args.reason)
    if c == "revoke":
        return approval.revoke_approval(who, args.plan_revision_id, args.reason)
    if c == "issue":
        return approval.issue_apply_command(who, args.plan_revision_id, args.device_id,
                                            args.expires_in, args.expected_profile_revision_id)
    raise PlanError("unsupported", "Unknown command")


def main(argv=None) -> int:
    try:
        result = run(argv)
    except PlanError as exc:
        print(json.dumps({"error": exc.to_dict()}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
