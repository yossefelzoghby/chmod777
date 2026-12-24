"""Per-tenant Linux runtime identities for rootless Podman.

The brief is explicit that mapping every tenant onto one shared rootless account
does not give OS-level tenant isolation. This module therefore allocates a
distinct identity per tenant, with:

* its own uid/gid, home, storage root, ``XDG_RUNTIME_DIR`` and workspace;
* its own subordinate UID/GID ranges (``/etc/subuid`` / ``/etc/subgid``), so the
  user namespaces of two tenants never overlap;
* provisioning only through a narrow, trusted administrator helper. There is no
  ``sudo`` call, no shell, and no arbitrary command path in this module.

The helper contract is intentionally small: it can create one identity, report
whether it exists, and print the subordinate ranges. Everything else (which
tenant, which ranges) is decided here, and validated here.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Dict, List, Optional, Protocol, Sequence

try:
    from .podman_runtime import RuntimeIdentity
    from .runtime_interface import (
        Conflict,
        PolicyViolation,
        ValidationError,
    )
except ImportError:  # direct import
    from podman_runtime import RuntimeIdentity  # type: ignore
    from runtime_interface import Conflict, PolicyViolation, ValidationError  # type: ignore

USERNAME_RE = re.compile(r"^[a-z][a-z0-9-]{2,31}$")
MIN_SUBID_COUNT = 65536


class ProvisioningHelper(Protocol):
    """Trusted administrator helper. Narrow by design."""

    def ensure_identity(self, *, username: str, uid: int, gid: int, home: str) -> None:
        ...

    def identity_exists(self, username: str) -> bool:
        ...

    def subordinate_ranges(self, username: str) -> Dict[str, List[tuple]]:
        ...

    def ensure_subordinate(self, *, username: str, start: int, count: int, kind: str) -> None:
        ...


class CommandProvisioningHelper:
    """Helper that shells out to one allowlisted provisioning binary.

    In a deployment this is a small root-owned helper (or a systemd unit) with a
    fixed verb list; it is *not* ``sudo sh -c``. The class is provided so the
    integration is explicit, and it refuses to run if the binary is not
    configured.
    """

    ALLOWED_VERBS = frozenset({"ensure-identity", "exists", "subordinate-ranges", "ensure-subordinate"})

    def __init__(self, binary: str, timeout: int = 30) -> None:
        if not binary.startswith("/"):
            raise PolicyViolation("provisioning helper must be an absolute path")
        self.binary = binary
        self.timeout = timeout

    def _run(self, verb: str, *args: str) -> subprocess.CompletedProcess:
        if verb not in self.ALLOWED_VERBS:
            raise PolicyViolation(f"provisioning verb {verb!r} is not allowed")
        return subprocess.run(  # noqa: S603 - fixed binary, argv list, shell=False
            [self.binary, verb, *args],
            shell=False,
            capture_output=True,
            timeout=self.timeout,
            check=False,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
        )

    def ensure_identity(self, *, username: str, uid: int, gid: int, home: str) -> None:
        result = self._run("ensure-identity", username, str(uid), str(gid), home)
        if result.returncode != 0:
            raise Conflict(f"provisioning helper failed: {result.stderr.decode()[:200]}")

    def identity_exists(self, username: str) -> bool:
        return self._run("exists", username).returncode == 0

    def subordinate_ranges(self, username: str) -> Dict[str, List[tuple]]:
        import json

        result = self._run("subordinate-ranges", username)
        if result.returncode != 0:
            raise Conflict("could not read subordinate ranges")
        payload = json.loads(result.stdout or b"{}")
        return {
            "subuid": [tuple(r) for r in payload.get("subuid", [])],
            "subgid": [tuple(r) for r in payload.get("subgid", [])],
        }

    def ensure_subordinate(self, *, username: str, start: int, count: int, kind: str) -> None:
        if kind not in ("subuid", "subgid"):
            raise ValidationError("kind must be subuid or subgid")
        result = self._run("ensure-subordinate", username, kind, str(start), str(count))
        if result.returncode != 0:
            raise Conflict(f"could not provision {kind}: {result.stderr.decode()[:200]}")


class InMemoryProvisioningHelper:
    """Test double for the trusted helper (no host changes)."""

    def __init__(self) -> None:
        self.users: Dict[str, Dict[str, object]] = {}
        self.subordinate: Dict[str, Dict[str, List[tuple]]] = {}

    def ensure_identity(self, *, username: str, uid: int, gid: int, home: str) -> None:
        self.users[username] = {"uid": uid, "gid": gid, "home": home}

    def identity_exists(self, username: str) -> bool:
        return username in self.users

    def subordinate_ranges(self, username: str) -> Dict[str, List[tuple]]:
        return self.subordinate.get(username, {"subuid": [], "subgid": []})

    def ensure_subordinate(self, *, username: str, start: int, count: int, kind: str) -> None:
        self.subordinate.setdefault(username, {"subuid": [], "subgid": []})[kind].append(
            (start, count)
        )


@dataclass
class IdentityRecord:
    identity: RuntimeIdentity
    created_at: str
    provisioned: bool = False

    def as_dict(self) -> Dict[str, object]:
        return {
            "identity": self.identity.as_dict(),
            "created_at": self.created_at,
            "provisioned": self.provisioned,
        }


class IdentityManager:
    """Allocates and verifies one rootless identity per tenant."""

    def __init__(
        self,
        helper: ProvisioningHelper,
        *,
        base_uid: int = 30000,
        uid_stride: int = 1000,
        subid_base: int = 200000,
        subid_stride: int = MIN_SUBID_COUNT,
        home_template: str = "/srv/chmod777/tenants/{username}",
        runtime_template: str = "/run/user/{uid}",
    ) -> None:
        self.helper = helper
        self.base_uid = base_uid
        self.uid_stride = uid_stride
        self.subid_base = subid_base
        self.subid_stride = subid_stride
        self.home_template = home_template
        self.runtime_template = runtime_template
        self._by_tenant: Dict[str, IdentityRecord] = {}
        self._used_usernames: Dict[str, str] = {}
        self._used_uids: Dict[int, str] = {}
        self._used_ranges: List[tuple] = []

    # -- allocation -------------------------------------------------------
    def allocate(self, tenant_id: str, index: int) -> RuntimeIdentity:
        if not tenant_id:
            raise ValidationError("tenant_id is required")
        if tenant_id in self._by_tenant:
            return self._by_tenant[tenant_id].identity
        if index < 0:
            raise ValidationError("index must be non-negative")
        username = f"tenant{index:03d}"
        if not USERNAME_RE.match(username):
            raise ValidationError("generated username is invalid")
        if username in self._used_usernames and self._used_usernames[username] != tenant_id:
            raise Conflict("username already assigned to another tenant")
        uid = self.base_uid + index * self.uid_stride
        if uid in self._used_uids and self._used_uids[uid] != tenant_id:
            raise Conflict("uid already assigned to another tenant")
        sub_start = self.subid_base + index * self.subid_stride
        for used_start, used_count in self._used_ranges:
            if not (sub_start + self.subid_stride <= used_start or sub_start >= used_start + used_count):
                raise Conflict("subordinate id ranges would overlap between tenants")
        home = self.home_template.format(username=username, uid=uid)
        identity = RuntimeIdentity(
            tenant_id=tenant_id,
            username=username,
            uid=uid,
            gid=uid,
            home=home,
            storage_root=f"{home}/.local/share/containers/storage",
            runtime_dir=self.runtime_template.format(uid=uid),
            workspace_root=f"{home}/workspace",
            subuid_start=sub_start,
            subuid_count=self.subid_stride,
            subgid_start=sub_start,
            subgid_count=self.subid_stride,
        )
        self._validate_identity(identity)
        self._used_usernames[username] = tenant_id
        self._used_uids[uid] = tenant_id
        self._used_ranges.append((sub_start, self.subid_stride))
        record = IdentityRecord(identity=identity, created_at=self._now_iso())
        self._by_tenant[tenant_id] = record
        return identity

    def _validate_identity(self, identity: RuntimeIdentity) -> None:
        if identity.username in ("root", "podman", "docker"):
            raise PolicyViolation("reserved usernames may not be used as tenant identities")
        if identity.uid < 1000:
            raise PolicyViolation("tenant uids must be unprivileged system uids (>= 1000)")
        if identity.subuid_count < MIN_SUBID_COUNT or identity.subgid_count < MIN_SUBID_COUNT:
            raise PolicyViolation("each tenant needs at least 65536 subordinate uids and gids")
        if not identity.home.startswith("/srv/"):
            raise PolicyViolation("tenant home must live under the managed /srv tree")

    # -- provisioning -----------------------------------------------------
    def provision(self, tenant_id: str) -> IdentityRecord:
        record = self._by_tenant.get(tenant_id)
        if record is None:
            raise ValidationError("tenant has no allocated identity")
        identity = record.identity
        self.helper.ensure_identity(
            username=identity.username, uid=identity.uid, gid=identity.gid, home=identity.home
        )
        self.helper.ensure_subordinate(
            username=identity.username, start=identity.subuid_start,
            count=identity.subuid_count, kind="subuid",
        )
        self.helper.ensure_subordinate(
            username=identity.username, start=identity.subgid_start,
            count=identity.subgid_count, kind="subgid",
        )
        record.provisioned = True
        return record

    def verify(self, tenant_id: str) -> Dict[str, object]:
        """Confirm the host really has this identity and these ranges."""
        record = self._by_tenant.get(tenant_id)
        if record is None:
            raise ValidationError("tenant has no allocated identity")
        identity = record.identity
        exists = self.helper.identity_exists(identity.username)
        ranges = self.helper.subordinate_ranges(identity.username)
        subuid_ok = any(
            int(start) == identity.subuid_start and int(count) >= identity.subuid_count
            for start, count in ranges.get("subuid", [])
        )
        subgid_ok = any(
            int(start) == identity.subgid_start and int(count) >= identity.subgid_count
            for start, count in ranges.get("subgid", [])
        )
        return {
            "tenant_id": tenant_id,
            "username": identity.username,
            "identity_exists": exists,
            "subuid_ok": subuid_ok,
            "subgid_ok": subgid_ok,
            "ok": bool(exists and subuid_ok and subgid_ok),
        }

    def get(self, tenant_id: str) -> RuntimeIdentity:
        record = self._by_tenant.get(tenant_id)
        if record is None:
            raise ValidationError("tenant has no allocated identity")
        return record.identity

    def assert_isolated(self, tenant_a: str, tenant_b: str) -> Dict[str, object]:
        """Two tenants must never share a uid, home or subordinate range."""
        a, b = self.get(tenant_a), self.get(tenant_b)
        problems = []
        if a.uid == b.uid:
            problems.append("shared uid")
        if a.home == b.home:
            problems.append("shared home")
        if a.storage_root == b.storage_root:
            problems.append("shared storage")
        a_range = set(range(a.subuid_start, a.subuid_start + a.subuid_count))
        b_range = set(range(b.subuid_start, b.subuid_start + b.subuid_count))
        if a_range & b_range:
            problems.append("overlapping subuid range")
        return {
            "isolated": not problems,
            "problems": problems,
            "a": a.username,
            "b": b.username,
        }

    @staticmethod
    def _now_iso() -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()
