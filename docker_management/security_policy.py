"""Container security policy: deny by default, harden what is allowed.

The policy is applied in two directions:

1. **Deny.** A request that asks for a privileged container, host namespaces,
   host devices, added capabilities, an unconfined profile, a host root mount or
   a runtime socket is refused, and the refusal is recorded with owner, resource
   and request id (never with secret values).
2. **Harden.** For an accepted request the policy returns the Podman flags that
   enforce confinement: ``no-new-privileges``, ``cap-drop=ALL``, a read-only root
   filesystem where compatible, a bounded ``/tmp`` tmpfs, cgroup v2 CPU/RAM/PID
   limits, the default seccomp profile, and AppArmor/SELinux where the host
   supports them.

If a control cannot be applied on the host, the request fails closed: a
container is never started with a security control silently disabled.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Mapping, Optional

try:
    from .runtime_interface import (
        Allocation,
        ContainerSpec,
        PolicyViolation,
        ValidationError,
    )
except ImportError:  # direct import
    from runtime_interface import (  # type: ignore
        Allocation,
        ContainerSpec,
        PolicyViolation,
        ValidationError,
    )

FORBIDDEN_CAPABILITIES = frozenset(
    {
        "SYS_ADMIN",
        "SYS_PTRACE",
        "SYS_MODULE",
        "SYS_RAWIO",
        "SYS_BOOT",
        "NET_ADMIN",
        "DAC_READ_SEARCH",
        "DAC_OVERRIDE",
        "ALL",
    }
)

FORBIDDEN_MOUNT_PATHS = (
    "/",
    "/etc",
    "/var/run",
    "/run",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/root",
    "/home",
)

SOCKET_PATH_FRAGMENTS = ("podman.sock", "docker.sock", "libvirt-sock", "/run/dbus")

SECRET_ENV_HINTS = ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "API_KEY", "PRIVATE_KEY", "CREDENTIAL")


@dataclass(frozen=True)
class HostSecurityContext:
    """What the host can actually enforce (from ``podman info`` and the OS)."""

    rootless_verified: bool
    cgroup_version: str
    seccomp_available: bool = True
    apparmor_enabled: bool = False
    selinux_enabled: bool = False
    pasta_networking: bool = True

    def as_dict(self) -> Dict[str, object]:
        return {
            "rootless_verified": self.rootless_verified,
            "cgroup_version": self.cgroup_version,
            "seccomp_available": self.seccomp_available,
            "apparmor_enabled": self.apparmor_enabled,
            "selinux_enabled": self.selinux_enabled,
            "pasta_networking": self.pasta_networking,
        }


@dataclass
class PolicyDecision:
    allowed: bool
    violations: List[Dict[str, str]] = field(default_factory=list)
    flags: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, object]:
        return {
            "allowed": self.allowed,
            "violations": list(self.violations),
            "flags": list(self.flags),
            "notes": list(self.notes),
        }


class SecurityAuditLog:
    """Records denied and accepted security events without secrets."""

    def __init__(self) -> None:
        self._events: List[Dict[str, object]] = []

    def record(
        self,
        *,
        outcome: str,
        owner_id: str,
        resource_id: str,
        request_id: str,
        code: str = "",
        detail: str = "",
        extra: Optional[Mapping[str, object]] = None,
    ) -> None:
        event = {
            "at": datetime.now(timezone.utc).isoformat(),
            "outcome": outcome,
            "owner_id": owner_id,
            "resource_id": resource_id,
            "request_id": request_id,
            "code": code,
            "detail": detail,
        }
        if extra:
            event.update({k: v for k, v in extra.items() if k not in ("env", "password", "token")})
        self._events.append(event)

    def events(self) -> List[Dict[str, object]]:
        return list(self._events)

    def denials(self) -> List[Dict[str, object]]:
        return [e for e in self._events if e["outcome"] == "denied"]


def redact_env(env: Mapping[str, str]) -> Dict[str, str]:
    """Return env keys with secret-looking values replaced by ``***``."""
    redacted = {}
    for key, value in env.items():
        if any(hint in key.upper() for hint in SECRET_ENV_HINTS):
            redacted[key] = "***"
        else:
            redacted[key] = value
    return redacted


class SecurityPolicy:
    def __init__(
        self,
        context: HostSecurityContext,
        *,
        pids_limit: int = 512,
        tmpfs_size: str = "64m",
        audit: Optional[SecurityAuditLog] = None,
    ) -> None:
        self.context = context
        self.pids_limit = pids_limit
        self.tmpfs_size = tmpfs_size
        self.audit = audit or SecurityAuditLog()

    # -- evaluation -------------------------------------------------------
    def evaluate(
        self,
        spec: ContainerSpec,
        *,
        request_id: str = "",
        privileged: bool = False,
        host_network: bool = False,
        host_pid: bool = False,
        host_ipc: bool = False,
        capabilities: Optional[List[str]] = None,
        security_opt: Optional[List[str]] = None,
        host_mounts: Optional[List[str]] = None,
        devices: Optional[List[str]] = None,
    ) -> PolicyDecision:
        violations: List[Dict[str, str]] = []
        flags: List[str] = []
        notes: List[str] = []

        def deny(code: str, message: str) -> None:
            violations.append({"code": code, "message": message})

        if not self.context.rootless_verified:
            deny("rootless_required", "rootless mode could not be verified; refusing to start")
        if self.context.cgroup_version != "v2":
            deny("cgroup_v2_required", "cgroups v2 is required for CPU/RAM/PID limits")
        if not self.context.seccomp_available:
            deny("seccomp_required", "the default seccomp profile is unavailable")
        if privileged:
            deny("privileged_forbidden", "privileged containers are not permitted")
        if host_network:
            deny("host_network_forbidden", "host networking is not permitted")
        if host_pid:
            deny("host_pid_forbidden", "host PID namespace sharing is not permitted")
        if host_ipc:
            deny("host_ipc_forbidden", "host IPC namespace sharing is not permitted")
        for capability in capabilities or []:
            if capability.upper() in FORBIDDEN_CAPABILITIES or capability.upper() not in {
                "NET_BIND_SERVICE",
            }:
                deny("capability_forbidden", f"capability {capability} is not permitted")
        for option in security_opt or []:
            lowered = option.lower()
            if "unconfined" in lowered or "label=disable" in lowered:
                deny("unconfined_forbidden", f"security option {option} is not permitted")
        for device in devices or []:
            deny("device_forbidden", "host devices may not be passed into a container")
        for mount in host_mounts or []:
            self._check_host_mount(mount, deny)
        for volume in spec.volumes:
            if volume.container_path.rstrip("/") in FORBIDDEN_MOUNT_PATHS:
                deny("host_root_mount_forbidden", "mounting a host root path is not permitted")
            if any(fragment in volume.container_path for fragment in SOCKET_PATH_FRAGMENTS):
                deny("socket_mount_forbidden", "container runtime sockets may not be mounted")

        if violations:
            self.audit.record(
                outcome="denied",
                owner_id=spec.owner_id,
                resource_id=spec.name,
                request_id=request_id,
                code=violations[0]["code"],
                detail=violations[0]["message"],
                extra={"violations": [v["code"] for v in violations]},
            )
            return PolicyDecision(allowed=False, violations=violations, notes=notes)

        # Hardening flags, applied to every accepted container.
        flags.extend(
            [
                "--security-opt", "no-new-privileges",
                "--security-opt", "seccomp=default",
                "--cap-drop", "ALL",
                "--userns", "keep-id",
                "--pids-limit", str(self.pids_limit),
                "--memory", f"{int(spec.allocation.ram_mib)}m",
                "--cpus", str(spec.allocation.cpu),
                "--tmpfs", f"/tmp:rw,noexec,nosuid,size={self.tmpfs_size}",
            ]
        )
        if self.context.apparmor_enabled:
            flags.extend(["--security-opt", "apparmor=chmod777-default"])
        elif self.context.selinux_enabled:
            flags.extend(["--security-opt", "label=type:container_t"])
        else:
            notes.append("no LSM profile applied: neither AppArmor nor SELinux is enabled on the host")
        if spec.read_only_rootfs:
            flags.append("--read-only")
        else:
            notes.append("read-only root filesystem disabled by request")
        self.audit.record(
            outcome="allowed",
            owner_id=spec.owner_id,
            resource_id=spec.name,
            request_id=request_id,
            code="ok",
            detail="container spec accepted",
            extra={"read_only_rootfs": spec.read_only_rootfs},
        )
        return PolicyDecision(allowed=True, flags=flags, notes=notes)

    def _check_host_mount(self, mount: str, deny) -> None:
        source = mount.split(":", 1)[0]
        if any(fragment in mount for fragment in SOCKET_PATH_FRAGMENTS):
            deny("socket_mount_forbidden", "container runtime sockets may not be mounted")
            return
        if not source.startswith("/"):
            deny("host_mount_forbidden", "host bind mounts must be explicitly approved volumes")
            return
        normalised = source.rstrip("/") or "/"
        if normalised in FORBIDDEN_MOUNT_PATHS:
            deny("host_root_mount_forbidden", f"host path {normalised} may not be mounted")
        else:
            deny("host_mount_forbidden", "arbitrary host bind mounts are not permitted")

    # -- helpers ----------------------------------------------------------
    def assert_allowed(self, decision: PolicyDecision) -> None:
        if not decision.allowed:
            first = decision.violations[0]
            raise PolicyViolation(first["message"], detail=first["code"])

    @staticmethod
    def validate_command(command: tuple) -> None:
        for arg in command:
            if not isinstance(arg, str):
                raise ValidationError("command arguments must be strings")
            if "\x00" in arg or "\n" in arg:
                raise ValidationError("command arguments may not contain control characters")
            if len(arg) > 4096:
                raise ValidationError("command argument too long")
        if command and re.search(r"[;&|`$><]", " ".join(command)):
            # A shell metacharacter is not dangerous with shell=False, but it
            # usually means the caller expected a shell. Refuse it loudly.
            raise ValidationError(
                "command arguments contain shell metacharacters; commands are executed "
                "directly, without a shell"
            )
