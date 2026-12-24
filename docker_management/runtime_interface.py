"""Typed contracts shared by the container-management modules.

Everything the managers exchange with the runtime is a typed object; nothing is
a shell string. The adapter in :mod:`podman_runtime` is the only module that
turns these objects into a process invocation, and it does so with argument
arrays and ``shell=False``.

Identifiers
-----------
``platform_id`` is the opaque UUID this platform issues. The engine id (Podman
container/image id) is stored next to it but is never used as an authorisation
key: ownership is always re-derived from trusted server context.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

DEFAULT_REGISTRY = "docker.io"

IMAGE_NAME_RE = re.compile(r"^[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*$")
TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
DIGEST_RE = re.compile(r"^sha256:[a-f0-9]{64}$")
CONTAINER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
PORT_RANGE = range(1, 65536)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PodmanError(Exception):
    """Base class. ``code`` is safe to return to an API client."""

    code = "podman_error"
    http_status = 500

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def as_error(self) -> Dict[str, str]:
        payload = {"code": self.code, "message": self.message}
        if self.detail:
            payload["detail"] = self.detail
        return payload


class PodmanUnavailable(PodmanError):
    code = "runtime_unavailable"
    http_status = 503


class RootlessRequired(PodmanError):
    """Raised instead of silently falling back to rootful execution."""

    code = "rootless_required"
    http_status = 503


class ValidationError(PodmanError):
    code = "invalid_request"
    http_status = 400


class PolicyViolation(PodmanError):
    code = "policy_violation"
    http_status = 403


class NotFound(PodmanError):
    code = "not_found"
    http_status = 404


class QuotaExceeded(PodmanError):
    code = "quota_exceeded"
    http_status = 409


class Conflict(PodmanError):
    code = "conflict"
    http_status = 409


class JobError(PodmanError):
    code = "job_error"
    http_status = 500


@dataclass(frozen=True)
class CommandResult:
    argv: Tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float
    truncated: bool = False
    simulated: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def as_dict(self) -> Dict[str, object]:
        return {
            "argv": list(self.argv),
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_seconds": round(self.duration_seconds, 4),
            "truncated": self.truncated,
            "simulated": self.simulated,
        }


@dataclass(frozen=True)
class ImageReference:
    """A fully qualified OCI reference: registry/repository[:tag][@digest]."""

    registry: str
    repository: str
    tag: Optional[str] = None
    digest: Optional[str] = None

    def __str__(self) -> str:
        ref = f"{self.registry}/{self.repository}"
        if self.tag:
            ref += f":{self.tag}"
        if self.digest:
            ref += f"@{self.digest}"
        return ref

    @property
    def short_name(self) -> str:
        return self.repository.split("/")[-1]

    @classmethod
    def parse(cls, text: str, *, default_registry: str = DEFAULT_REGISTRY) -> "ImageReference":
        if not text or not isinstance(text, str):
            raise ValidationError("image reference is required")
        if any(c in text for c in ("\n", "\r", "\x00", " ")):
            raise ValidationError("image reference contains illegal characters")
        if text.startswith("-"):
            raise ValidationError("image reference may not start with '-'")
        raw = text
        digest = None
        if "@" in raw:
            raw, digest = raw.split("@", 1)
            if not DIGEST_RE.match(digest):
                raise ValidationError("digest must be sha256:<64 hex chars>")
        tag = None
        if ":" in raw.rsplit("/", 1)[-1]:
            raw, tag = raw.rsplit(":", 1)
            if not TAG_RE.match(tag):
                raise ValidationError("invalid image tag")
        parts = raw.split("/")
        if len(parts) == 1:
            registry = default_registry
            repository = f"library/{parts[0]}"
        elif len(parts) >= 2 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
            registry = parts[0]
            repository = "/".join(parts[1:])
        else:
            registry = default_registry
            repository = raw
        for segment in repository.split("/"):
            if not IMAGE_NAME_RE.match(segment):
                raise ValidationError(f"invalid repository segment {segment!r}")
        return cls(registry=registry, repository=repository, tag=tag, digest=digest)


@dataclass(frozen=True)
class Allocation:
    """Resource allocation: decimal CPU, MiB RAM, GiB disk."""

    cpu: Decimal
    ram_mib: int
    disk_gib: int

    def __post_init__(self) -> None:
        if not isinstance(self.cpu, Decimal):
            object.__setattr__(self, "cpu", Decimal(str(self.cpu)))
        if not (Decimal("0.1") <= self.cpu <= Decimal("32")):
            raise ValidationError("cpu must be between 0.1 and 32")
        if not (64 <= int(self.ram_mib) <= 262144):
            raise ValidationError("ram_mib must be between 64 and 262144")
        if not (0 <= int(self.disk_gib) <= 1024):
            raise ValidationError("disk_gib must be between 0 and 1024")

    def as_dict(self) -> Dict[str, str]:
        return {
            "cpu": str(self.cpu),
            "ram_mib": str(self.ram_mib),
            "disk_gib": str(self.disk_gib),
        }


@dataclass(frozen=True)
class PortMapping:
    container_port: int
    host_port: Optional[int] = None
    protocol: str = "tcp"

    def __post_init__(self) -> None:
        if self.container_port not in PORT_RANGE:
            raise ValidationError("container_port out of range")
        if self.host_port is not None and self.host_port not in PORT_RANGE:
            raise ValidationError("host_port out of range")
        if self.protocol not in ("tcp", "udp"):
            raise ValidationError("protocol must be tcp or udp")


@dataclass(frozen=True)
class VolumeMount:
    """A named per-tenant volume. Host paths are never accepted from clients."""

    name: str
    container_path: str
    read_only: bool = False

    def __post_init__(self) -> None:
        if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$", self.name):
            raise ValidationError("invalid volume name")
        if not self.container_path.startswith("/") or ".." in self.container_path.split("/"):
            raise ValidationError("volume container_path must be an absolute path without '..'")


@dataclass(frozen=True)
class ContainerSpec:
    owner_id: str
    tenant_id: str
    image: ImageReference
    name: str
    allocation: Allocation
    command: Tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    ports: Tuple[PortMapping, ...] = ()
    volumes: Tuple[VolumeMount, ...] = ()
    restart_policy: str = "no"
    read_only_rootfs: bool = True
    network: Optional[str] = None
    labels: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.owner_id or not self.tenant_id:
            raise ValidationError("owner_id and tenant_id are required")
        if not CONTAINER_NAME_RE.match(self.name):
            raise ValidationError("invalid container display name")
        if self.restart_policy not in ("no", "on-failure", "unless-stopped"):
            raise ValidationError("unsupported restart policy")
        for key in self.env:
            if not ENV_KEY_RE.match(key):
                raise ValidationError(f"invalid environment variable name {key!r}")
        for arg in self.command:
            if not isinstance(arg, str) or "\x00" in arg:
                raise ValidationError("invalid command argument")


@dataclass(frozen=True)
class ImageInfo:
    image_id: str
    reference: str
    digest: Optional[str]
    size_bytes: int
    created_at: Optional[datetime]
    architecture: Optional[str]
    owner_id: str
    repository: str = ""
    tag: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {
            "image_id": self.image_id,
            "reference": self.reference,
            "repository": self.repository,
            "tag": self.tag,
            "digest": self.digest,
            "size_bytes": self.size_bytes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "architecture": self.architecture,
            "owner_id": self.owner_id,
        }


@dataclass
class Job:
    job_id: str
    kind: str
    owner_id: str
    state: str = "pending"  # pending | running | succeeded | failed | cancelled
    created_at: datetime = field(default_factory=utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    progress: List[str] = field(default_factory=list)
    result: Dict[str, object] = field(default_factory=dict)
    error: Optional[str] = None
    cancelled: bool = False

    def as_dict(self) -> Dict[str, object]:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "owner_id": self.owner_id,
            "state": self.state,
            "created_at": self.created_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "progress": list(self.progress),
            "result": dict(self.result),
            "error": self.error,
        }


@dataclass(frozen=True)
class RuntimeFacts:
    """Verified facts from ``podman info``; used to fail closed."""

    version: str
    rootless: bool
    cgroup_version: str
    oci_runtime: str
    graph_root: str
    network_backend: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {
            "version": self.version,
            "rootless": self.rootless,
            "cgroup_version": self.cgroup_version,
            "oci_runtime": self.oci_runtime,
            "graph_root": self.graph_root,
            "network_backend": self.network_backend,
        }


class PodmanRuntime(Protocol):
    """The narrow surface the managers are allowed to use."""

    def facts(self) -> RuntimeFacts:  # pragma: no cover - protocol
        ...

    def run(self, args: Sequence[str]) -> CommandResult:  # pragma: no cover - protocol
        ...


class ContainerMonitor(Protocol):
    def poll(self, now: Optional[datetime] = None) -> List[Dict[str, object]]:  # pragma: no cover
        ...
