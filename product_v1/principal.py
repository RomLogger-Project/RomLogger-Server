"""Shared, transport-independent caller identity for product v1 read/plan services.

Contract: docs/interfaces/server_s2_s4_shared_contracts.md §2 (S2-S4 sprint).
No MCP, FastAPI or OAuth imports here. The MCP service builds a Principal only
from a *verified* access token plus the server-side grant store; request bodies
never contribute identity, roles or vehicle scope. Device (vehicle terminal)
Bearer tokens are never converted into a Principal.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from uuid import UUID

ROLES = frozenset({"reader", "planner", "approver", "admin"})


@dataclass(frozen=True)
class Principal:
    subject: str                      # stable IdP subject (e.g. issuer|sub); opaque, never logged in full
    roles: frozenset[str]             # subset of ROLES, from the server grant store
    vehicle_ids: frozenset[UUID]      # vehicles this subject may see; empty == none (fail closed)
    # Different roles per vehicle (docs/interfaces/vehicle_access_v1.md). Empty: ``roles`` holds
    # for every vehicle. Use ``for_vehicle`` before calling a service for one vehicle.
    vehicle_roles: Mapping[UUID, frozenset[str]] = field(default_factory=dict, hash=False)
    position_hidden: frozenset[UUID] = frozenset()   # vehicles whose latitude/longitude are not shown

    def __post_init__(self):
        if not isinstance(self.subject, str) or not self.subject:
            raise ValueError("principal subject required")
        unknown = set(self.roles).union(*self.vehicle_roles.values()) - ROLES
        if unknown:
            raise ValueError("unknown role")
        for v in self.vehicle_ids:
            if not isinstance(v, UUID):
                raise ValueError("vehicle_ids must be UUID")

    def has_role(self, role: str) -> bool:
        return role in self.roles

    def may_access(self, vehicle_id: UUID) -> bool:
        return vehicle_id in self.vehicle_ids

    def for_vehicle(self, vehicle_id: UUID) -> "Principal":
        """The same caller with exactly the roles held on ``vehicle_id``, and only that vehicle."""
        return replace(self, vehicle_ids=self.vehicle_ids & {vehicle_id}, vehicle_roles={},
                       roles=self.vehicle_roles.get(vehicle_id, frozenset()) if self.vehicle_roles else self.roles)

    def hides_position(self, vehicle_id: UUID) -> bool:
        return vehicle_id in self.position_hidden
