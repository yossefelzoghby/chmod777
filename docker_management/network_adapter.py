"""Per-tenant container networking and the port-publishing policy.

Defaults, and why:

* every tenant gets its own Podman network, created with ``--internal`` so
  containers have no route off the host by default;
* containers publish **no** ports unless the approved gateway approves a mapping.
  A container can therefore never be reached directly from outside the host, and
  a published port cannot be used to hop between tenants;
* egress is expressed as intent for the firewall owner (Member 3). This module
  records the rules and refuses to claim enforcement it does not perform:
  rootless NAT on its own does not isolate tenants.

The gateway contract is small: ``approve(owner_id, mapping)`` returns
``{"approved": bool, "binding": "127.0.0.1:8080:80", "reason": str}``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

try:
    from .runtime_interface import (
        PodmanError,
        PolicyViolation,
        PortMapping,
        ValidationError,
    )
except ImportError:  # direct import
    from runtime_interface import (  # type: ignore
        PodmanError,
        PolicyViolation,
        PortMapping,
        ValidationError,
    )

APPROVED_HOST_PORT_RANGE = range(20000, 30000)


@dataclass(frozen=True)
class EgressRule:
    tenant_id: str
    allow_hosts: Sequence[str]
    allow_ports: Sequence[int]
    deny_all_else: bool = True

    def as_dict(self) -> Dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "allow_hosts": list(self.allow_hosts),
            "allow_ports": list(self.allow_ports),
            "deny_all_else": self.deny_all_else,
            "enforced_by": "host firewall owner (Member 3); not enforced by this module",
        }


@dataclass
class GatewayPublisher:
    """Approved gateway: the only component allowed to publish a port."""

    host_bind: str = "127.0.0.1"
    allowed_ports: range = APPROVED_HOST_PORT_RANGE
    reservations: Dict[int, str] = field(default_factory=dict)

    def approve(self, *, owner_id: str, mapping: PortMapping) -> Dict[str, object]:
        if mapping.host_port is None:
            return {"approved": False, "reason": "a host port must be requested explicitly"}
        if mapping.host_port not in self.allowed_ports:
            return {
                "approved": False,
                "reason": "host port is outside the approved publishing range",
            }
        current = self.reservations.get(mapping.host_port)
        if current and current != owner_id:
            return {"approved": False, "reason": "host port is already published for another tenant"}
        self.reservations[mapping.host_port] = owner_id
        return {
            "approved": True,
            "binding": f"{self.host_bind}:{mapping.host_port}:{mapping.container_port}/{mapping.protocol}",
        }

    def release(self, host_port: int) -> None:
        self.reservations.pop(host_port, None)


class NetworkAdapter:
    def __init__(
        self,
        runtime: object,
        owner_id: str,
        tenant_id: str,
        *,
        gateway: Optional[GatewayPublisher] = None,
        egress_owner: str = "member-3-firewall",
    ) -> None:
        self.runtime = runtime
        self.owner_id = owner_id
        self.tenant_id = tenant_id
        self.gateway = gateway
        self.egress_owner = egress_owner
        self._rules: Dict[str, EgressRule] = {}

    # -- networks ---------------------------------------------------------
    @property
    def network_name(self) -> str:
        return f"cm-net-{self.tenant_id}"

    def ensure_tenant_network(self) -> Dict[str, object]:
        """Create the tenant's internal network if it does not exist yet."""
        existing = self.runtime.run(["network", "ls", "--format", "json"])
        if existing.ok:
            try:
                rows = json.loads(existing.stdout or "[]")
            except json.JSONDecodeError:
                rows = []
            for row in rows:
                if str(row.get("Name") or "") == self.network_name:
                    return {"network": self.network_name, "created": False}
        result = self.runtime.run(
            ["network", "create", "--internal", "--label", f"chmod777.tenant={self.tenant_id}", self.network_name]
        )
        if not result.ok:
            raise PodmanError("podman network create failed", detail=result.stderr[:300])
        return {"network": self.network_name, "created": True}

    def list_tenant_networks(self) -> List[str]:
        result = self.runtime.run(["network", "ls", "--format", "json"])
        if not result.ok:
            return []
        try:
            rows = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            return []
        return [
            str(row.get("Name"))
            for row in rows
            if str(row.get("Name") or "").startswith("cm-net-")
        ]

    # -- ports ------------------------------------------------------------
    def approve_ports(self, mappings: Sequence[PortMapping]) -> List[str]:
        if not mappings:
            return []
        if self.gateway is None:
            raise PolicyViolation(
                "port publishing requires the approved gateway; the default is no external exposure"
            )
        bindings = []
        for mapping in mappings:
            decision = self.gateway.approve(owner_id=self.owner_id, mapping=mapping)
            if not decision.get("approved"):
                raise PolicyViolation(str(decision.get("reason", "port mapping not approved")))
            bindings.append(str(decision["binding"]))
        return bindings

    # -- egress -----------------------------------------------------------
    def set_egress_policy(
        self, allow_hosts: Sequence[str], allow_ports: Sequence[int]
    ) -> Dict[str, object]:
        for host in allow_hosts:
            if not host or host.startswith("-") or " " in host:
                raise ValidationError("invalid egress host")
        for port in allow_ports:
            if not (1 <= int(port) <= 65535):
                raise ValidationError("invalid egress port")
        rule = EgressRule(
            tenant_id=self.tenant_id,
            allow_hosts=tuple(allow_hosts),
            allow_ports=tuple(int(p) for p in allow_ports),
        )
        self._rules[self.tenant_id] = rule
        return {
            **rule.as_dict(),
            "status": "pending",
            "note": f"rules must be applied by {self.egress_owner}; this module only records intent",
        }

    def egress_rules(self) -> List[Dict[str, object]]:
        return [rule.as_dict() for rule in self._rules.values()]

    # -- isolation checks -------------------------------------------------
    def assert_no_cross_tenant_network(self, other: "NetworkAdapter") -> Dict[str, object]:
        if self.tenant_id == other.tenant_id:
            raise ValidationError("compare two different tenants")
        same = self.network_name == other.network_name
        return {
            "isolated": not same,
            "a": self.network_name,
            "b": other.network_name,
            "note": "distinct internal networks; cross-tenant reachability is additionally "
            "blocked by the host firewall rules owned by Member 3",
        }

    def inspect_network(self) -> Dict[str, object]:
        result = self.runtime.run(["network", "inspect", "--format", "json", self.network_name])
        if not result.ok:
            return {"network": self.network_name, "exists": False}
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            return {"network": self.network_name, "exists": False}
        record = payload[0] if isinstance(payload, list) and payload else payload
        return {
            "network": self.network_name,
            "exists": True,
            "internal": bool(record.get("internal", False)) if isinstance(record, dict) else False,
            "subnets": [s.get("subnet") for s in (record.get("subnets") or [])] if isinstance(record, dict) else [],
        }
