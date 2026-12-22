"""Container lifecycle on top of the typed Podman adapter.

Three creation flows are supported, all of them ending in the same validated
path: an existing authorised image, a DockerHub search/pull then deploy, and a
custom Dockerfile build then deploy (build policy lives in
:mod:`image_manager`).

Authorisation rules:

* the platform id (a UUID we issue) is the only identifier accepted from a
  request; a display name is never an authorisation key;
* every lookup re-checks ``owner_id`` against the record's owner;
* the security policy must accept the spec before anything runs, and the flags it
  returns are the only hardening flags used;
* quotas and wallet admission are checked before ``podman create``;
* no external port is published unless an approved port publisher exists.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Sequence

try:
    from .runtime_interface import (
        Allocation,
        ContainerSpec,
        ImageReference,
        NotFound,
        PodmanError,
        PolicyViolation,
        QuotaExceeded,
        ValidationError,
        utcnow,
    )
    from .security_policy import SecurityPolicy
except ImportError:  # direct import
    from runtime_interface import (  # type: ignore
        Allocation,
        ContainerSpec,
        ImageReference,
        NotFound,
        PodmanError,
        PolicyViolation,
        QuotaExceeded,
        ValidationError,
        utcnow,
    )
    from security_policy import SecurityPolicy  # type: ignore

RESTART_POLICIES = ("no", "on-failure", "unless-stopped")


@dataclass(frozen=True)
class Quotas:
    max_containers: int = 5
    max_total_cpu: float = 8.0
    max_total_ram_mib: int = 16384
    max_volumes: int = 5


@dataclass
class ContainerRecord:
    platform_id: str
    owner_id: str
    tenant_id: str
    name: str
    image: str
    state: str
    allocation: Allocation
    restart_policy: str
    created_at: datetime
    engine_id: Optional[str] = None
    network: Optional[str] = None
    volumes: Sequence[str] = ()
    ports: Sequence[str] = ()
    request_id: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {
            "container_id": self.platform_id,
            "owner_id": self.owner_id,
            "tenant_id": self.tenant_id,
            "name": self.name,
            "image": self.image,
            "state": self.state,
            "allocation": self.allocation.as_dict(),
            "restart_policy": self.restart_policy,
            "engine_id": self.engine_id,
            "network": self.network,
            "volumes": list(self.volumes),
            "ports": list(self.ports),
            "created_at": self.created_at.isoformat(),
            "request_id": self.request_id,
        }


class ContainerManager:
    def __init__(
        self,
        runtime: object,
        policy: SecurityPolicy,
        owner_id: str,
        tenant_id: str,
        *,
        quotas: Optional[Quotas] = None,
        admission: Optional[Callable[[Allocation], Dict[str, object]]] = None,
        port_publisher: Optional[object] = None,
        allow_restart_policies: Sequence[str] = RESTART_POLICIES,
    ) -> None:
        self.runtime = runtime
        self.policy = policy
        self.owner_id = owner_id
        self.tenant_id = tenant_id
        self.quotas = quotas or Quotas()
        self.admission = admission
        self.port_publisher = port_publisher
        self.allow_restart_policies = tuple(allow_restart_policies)
        self._records: Dict[str, ContainerRecord] = {}

    # -- validation -------------------------------------------------------
    def _check_quotas(self, allocation: Allocation) -> None:
        records = [r for r in self._records.values() if r.state not in ("deleted", "failed")]
        if len(records) >= self.quotas.max_containers:
            raise QuotaExceeded(
                f"container quota reached ({self.quotas.max_containers} per tenant)"
            )
        total_cpu = sum(float(r.allocation.cpu) for r in records) + float(allocation.cpu)
        total_ram = sum(r.allocation.ram_mib for r in records) + allocation.ram_mib
        if total_cpu > self.quotas.max_total_cpu:
            raise QuotaExceeded("tenant CPU quota would be exceeded")
        if total_ram > self.quotas.max_total_ram_mib:
            raise QuotaExceeded("tenant RAM quota would be exceeded")

    def _check_admission(self, allocation: Allocation) -> Dict[str, object]:
        if self.admission is None:
            return {"admitted": True, "note": "no wallet admission hook configured"}
        decision = self.admission(allocation)
        if not decision.get("admitted", False):
            raise QuotaExceeded(
                str(decision.get("message", "wallet admission rejected the request")),
                detail=str(decision.get("reason", "insufficient_credit")),
            )
        return decision

    def _check_ports(self, spec: ContainerSpec) -> List[str]:
        if not spec.ports:
            return []
        if self.port_publisher is None:
            raise PolicyViolation(
                "port publishing requires the approved gateway; containers are internal-only by default"
            )
        bindings = []
        for mapping in spec.ports:
            approved = self.port_publisher.approve(  # type: ignore[attr-defined]
                owner_id=self.owner_id, mapping=mapping
            )
            if not approved.get("approved"):
                raise PolicyViolation(
                    str(approved.get("reason", "port mapping was not approved"))
                )
            bindings.append(str(approved["binding"]))
        return bindings

    # -- creation ---------------------------------------------------------
    def _build_create_argv(
        self,
        spec: ContainerSpec,
        platform_id: str,
        policy_flags: Sequence[str],
        port_bindings: Sequence[str],
    ) -> List[str]:
        args = [
            "create",
            "--name", f"cm-{platform_id}",
            "--label", f"chmod777.owner={self.owner_id}",
            "--label", f"chmod777.tenant={self.tenant_id}",
            "--label", f"chmod777.platform_id={platform_id}",
            "--label", f"chmod777.display_name={spec.name}",
            "--restart", spec.restart_policy,
        ]
        args.extend(policy_flags)
        if spec.network:
            args.extend(["--network", spec.network])
        for binding in port_bindings:
            args.extend(["-p", binding])
        for volume in spec.volumes:
            mount = f"{volume.name}:{volume.container_path}"
            if volume.read_only:
                mount += ":ro"
            args.extend(["--volume", mount])
        for key, value in spec.env.items():
            args.extend(["--env", f"{key}={value}"])
        args.append(str(spec.image))
        args.extend(spec.command)
        return args

    def create_container(self, spec: ContainerSpec, request_id: str = "") -> ContainerRecord:
        if spec.owner_id != self.owner_id:
            raise PolicyViolation("container spec owner does not match the authenticated owner")
        if spec.tenant_id != self.tenant_id:
            raise PolicyViolation("container spec tenant does not match the runtime identity")
        if spec.restart_policy not in self.allow_restart_policies:
            raise ValidationError("restart policy not permitted for this tenant")
        self.policy.validate_command(spec.command)
        self._check_quotas(spec.allocation)
        decision = self.policy.evaluate(spec, request_id=request_id)
        self.policy.assert_allowed(decision)
        self._check_admission(spec.allocation)
        port_bindings = self._check_ports(spec)

        platform_id = str(uuid.uuid4())
        argv = self._build_create_argv(spec, platform_id, decision.flags, port_bindings)
        result = self.runtime.run(argv)
        if not result.ok:
            raise PodmanError(
                "podman create failed", detail=(result.stderr or result.stdout)[:400]
            )
        engine_id = result.stdout.strip() or None
        record = ContainerRecord(
            platform_id=platform_id,
            owner_id=self.owner_id,
            tenant_id=self.tenant_id,
            name=spec.name,
            image=str(spec.image),
            state="creating",
            allocation=spec.allocation,
            restart_policy=spec.restart_policy,
            created_at=utcnow(),
            engine_id=engine_id,
            network=spec.network,
            volumes=tuple(v.name for v in spec.volumes),
            ports=tuple(port_bindings),
            request_id=request_id,
        )
        self._records[platform_id] = record
        self._refresh_state(record)
        return record

    def run_container(self, spec: ContainerSpec, request_id: str = "") -> ContainerRecord:
        record = self.create_container(spec, request_id=request_id)
        return self.start(record.platform_id)

    # -- lookups ----------------------------------------------------------
    def _record(self, platform_id: str) -> ContainerRecord:
        record = self._records.get(platform_id)
        if record is None or record.owner_id != self.owner_id:
            raise NotFound("container not found")
        return record

    def _refresh_state(self, record: ContainerRecord) -> str:
        result = self.runtime.run(
            ["ps", "--all", "--format", "json", "--filter", f"label=chmod777.platform_id={record.platform_id}"]
        )
        if not result.ok:
            return record.state
        try:
            rows = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            return record.state
        if not rows:
            if record.state not in ("deleted", "creating"):
                record.state = "deleted"
            return record.state
        row = rows[0]
        state = str(row.get("State") or row.get("Status") or record.state).lower()
        mapping = {
            "created": "stopped",
            "configured": "stopped",
            "exited": "stopped",
            "stopped": "stopped",
            "running": "running",
            "paused": "paused",
            "removing": "deleting",
            "dead": "failed",
        }
        record.state = mapping.get(state, record.state)
        record.engine_id = str(row.get("Id") or row.get("ID") or record.engine_id or "")
        return record.state

    def list_containers(self, state: Optional[str] = None) -> List[Dict[str, object]]:
        for record in self._records.values():
            if record.state not in ("deleted",):
                self._refresh_state(record)
        rows = [r.as_dict() for r in self._records.values() if r.owner_id == self.owner_id]
        if state == "running":
            rows = [r for r in rows if r["state"] == "running"]
        elif state == "stopped":
            rows = [r for r in rows if r["state"] == "stopped"]
        return sorted(rows, key=lambda r: str(r["created_at"]))

    def list_running(self) -> List[Dict[str, object]]:
        return self.list_containers(state="running")

    def list_stopped(self) -> List[Dict[str, object]]:
        return self.list_containers(state="stopped")

    def get_status(self, platform_id: str) -> Dict[str, object]:
        record = self._record(platform_id)
        state = self._refresh_state(record)
        return {
            "container_id": platform_id,
            "state": state,
            "engine_id": record.engine_id,
            "name": record.name,
        }

    def get_details(self, platform_id: str) -> Dict[str, object]:
        record = self._record(platform_id)
        details: Dict[str, object] = {"record": record.as_dict()}
        if record.engine_id:
            result = self.runtime.run(
                ["inspect", "--type", "container", "--format", "json", record.engine_id]
            )
            if result.ok:
                try:
                    payload = json.loads(result.stdout)
                    record_inspect = payload[0] if isinstance(payload, list) and payload else payload
                    details["inspect"] = _redact_inspect(record_inspect)
                except json.JSONDecodeError:
                    details["inspect_error"] = "unparsable inspect output"
            else:
                details["inspect_error"] = result.stderr[:200]
        return details

    # -- lifecycle --------------------------------------------------------
    def _simple(self, platform_id: str, verb: str, *, expect_engine: bool = True) -> Dict[str, object]:
        record = self._record(platform_id)
        if expect_engine and not record.engine_id:
            raise PodmanError("container has no engine id yet")
        result = self.runtime.run([verb, record.engine_id or platform_id])
        if not result.ok:
            raise PodmanError(
                f"podman {verb} failed", detail=(result.stderr or result.stdout)[:300]
            )
        self._refresh_state(record)
        return {"container_id": platform_id, "action": verb, "state": record.state}

    def start(self, platform_id: str) -> ContainerRecord:
        self._simple(platform_id, "start")
        return self._record(platform_id)

    def stop(self, platform_id: str, timeout: int = 10) -> Dict[str, object]:
        record = self._record(platform_id)
        result = self.runtime.run(["stop", "--time", str(int(timeout)), record.engine_id or platform_id])
        if not result.ok:
            raise PodmanError("podman stop failed", detail=result.stderr[:300])
        self._refresh_state(record)
        return {"container_id": platform_id, "state": record.state}

    def restart(self, platform_id: str) -> Dict[str, object]:
        return self._simple(platform_id, "restart")

    def pause(self, platform_id: str) -> Dict[str, object]:
        return self._simple(platform_id, "pause")

    def resume(self, platform_id: str) -> Dict[str, object]:
        return self._simple(platform_id, "unpause")

    def delete(self, platform_id: str, *, force: bool = False) -> Dict[str, object]:
        record = self._record(platform_id)
        args = ["rm"]
        if force:
            args.append("--force")
        args.append(record.engine_id or platform_id)
        result = self.runtime.run(args)
        if not result.ok and "no such" not in (result.stderr or "").lower():
            raise PodmanError("podman rm failed", detail=result.stderr[:300])
        record.state = "deleted"
        return {"container_id": platform_id, "deleted": True}

    def logs(self, platform_id: str, tail: int = 200, since: Optional[str] = None) -> Dict[str, object]:
        record = self._record(platform_id)
        result = self.runtime.run(
            ["logs", "--tail", str(max(1, min(int(tail), 2000))), *( ["--since", since] if since else [] ), record.engine_id or platform_id]
        )
        if not result.ok:
            raise PodmanError("podman logs failed", detail=result.stderr[:300])
        return {
            "container_id": platform_id,
            "lines": result.stdout.splitlines()[-int(tail):],
            "truncated": result.truncated,
        }

    def stats(self, platform_id: str) -> Dict[str, object]:
        record = self._record(platform_id)
        result = self.runtime.run(["stats", "--no-stream", "--format", "json", record.engine_id or platform_id])
        if not result.ok:
            raise PodmanError("podman stats failed", detail=result.stderr[:300])
        try:
            payload = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            return {"container_id": platform_id, "supported": False, "raw": result.stdout[:400]}
        return {"container_id": platform_id, "supported": True, "stats": payload}

    def exec_command(self, platform_id: str, argv: Sequence[str]) -> Dict[str, object]:
        record = self._record(platform_id)
        if record.state != "running":
            raise ValidationError("exec is only available on a running container")
        if not argv:
            raise ValidationError("an exec command is required")
        self.policy.validate_command(tuple(argv))
        result = self.runtime.run(["exec", record.engine_id or platform_id, *[str(a) for a in argv]])
        return {
            "container_id": platform_id,
            "returncode": result.returncode,
            "stdout": result.stdout[-8000:],
            "stderr": result.stderr[-4000:],
        }

    def restart_policy_units(self, platform_id: str) -> Dict[str, object]:
        """Restart-after-reboot policy: generate a Quadlet unit, never a daemon."""
        record = self._record(platform_id)
        result = self.runtime.run(["generate", "systemd", "--files", "--name", f"cm-{platform_id}", record.engine_id or platform_id])
        return {
            "container_id": platform_id,
            "ok": result.ok,
            "files": [line for line in result.stdout.splitlines() if line.strip()],
            "note": "units are validated and installed by the host administrator, not by the web tier",
        }


def _redact_inspect(payload: object) -> object:
    """Strip environment values and registry credentials from inspect output."""
    if not isinstance(payload, dict):
        return payload
    redacted = dict(payload)
    config = dict(redacted.get("Config") or {})
    if "Env" in config:
        config["Env"] = [_redact_env_entry(entry) for entry in config["Env"]]
    redacted["Config"] = config
    for key in ("HostConfig",):
        host_config = dict(redacted.get(key) or {})
        host_config.pop("RegistryConfig", None)
        redacted[key] = host_config
    return redacted


SECRET_HINTS = ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "KEY", "CREDENTIAL")


def _redact_env_entry(entry: str) -> str:
    if "=" not in entry:
        return entry
    key, _ = entry.split("=", 1)
    if any(hint in key.upper() for hint in SECRET_HINTS):
        return f"{key}=***"
    return entry


def summarise(records: Sequence[ContainerRecord]) -> List[Dict[str, object]]:
    return [r.as_dict() for r in records]
