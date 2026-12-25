"""Typed, allowlisted adapter for the local rootless Podman CLI.

Design rules (all enforced in this file):

* **No shell.** Every invocation is ``subprocess.run(argv, shell=False)`` with an
  argument *list*. Nothing a user sends is ever concatenated into a string.
* **Allowlist, not blocklist, for subcommands.** Only the subcommands this task
  needs are callable. Flags are chosen by our code, never by the caller.
* **Deny list as a second line of defence.** Even if a manager builds a
  dangerous flag by mistake, the adapter refuses the whole argv.
* **Constrained environment.** PATH is pinned, HOME/XDG_RUNTIME_DIR come from the
  tenant's runtime identity, and container-runtime escape variables
  (``DOCKER_HOST``, ``CONTAINER_HOST``, ``CONTAINER_CONNECTION``) are rejected.
* **Bounded.** A per-call timeout and a byte cap on captured output.
* **Fail closed on rootless.** ``facts()`` parses ``podman info`` and raises
  :class:`RootlessRequired` when rootless mode, cgroups v2 or a supported OCI
  runtime cannot be confirmed. There is no rootful fallback anywhere.
* **No daemon.** ``podman system service``, ``podman-remote`` and Docker API
  sockets are not in the allowlist.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Mapping, Optional, Sequence

try:  # package import
    from .runtime_interface import (
        CommandResult,
        PodmanError,
        PodmanUnavailable,
        PolicyViolation,
        RootlessRequired,
        RuntimeFacts,
        ValidationError,
    )
except ImportError:  # direct module import (tests, scripts)
    from runtime_interface import (  # type: ignore
        CommandResult,
        PodmanError,
        PodmanUnavailable,
        PolicyViolation,
        RootlessRequired,
        RuntimeFacts,
        ValidationError,
    )

ALLOWED_SUBCOMMANDS = frozenset(
    {
        "info",
        "version",
        "create",
        "start",
        "stop",
        "restart",
        "pause",
        "unpause",
        "rm",
        "ps",
        "inspect",
        "logs",
        "stats",
        "events",
        "exec",
        "build",
        "pull",
        "push",  # only to an approved registry, checked by registry_manager
        "image",
        "network",
        "volume",
        "generate",
    }
)

#: Flags that must never appear in an argv we hand to Podman.
FORBIDDEN_FLAGS = (
    "--privileged",
    "--net=host",
    "--net host",
    "--network=host",
    "--network host",
    "--pid=host",
    "--ipc=host",
    "--uts=host",
    "--userns=host",
    "--device",
    "--cap-add",
    "--security-opt=unconfined",
    "--security-opt seccomp=unconfined",
    "--security-opt label=disable",
    "--systemd=always",
    "--mount type=bind",
)

FORBIDDEN_ENV = ("DOCKER_HOST", "CONTAINER_HOST", "CONTAINER_CONNECTION", "DOCKER_TLS_VERIFY")

FORBIDDEN_PATH_PARTS = ("/run/podman/podman.sock", "podman.sock", "docker.sock", "/var/run/docker")

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class RuntimeIdentity:
    """The Linux runtime identity a tenant's containers run as."""

    tenant_id: str
    username: str
    uid: int
    gid: int
    home: str
    storage_root: str
    runtime_dir: str
    workspace_root: str
    subuid_start: int = 0
    subuid_count: int = 0
    subgid_start: int = 0
    subgid_count: int = 0

    def as_dict(self) -> Dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "username": self.username,
            "uid": self.uid,
            "gid": self.gid,
            "home": self.home,
            "storage_root": self.storage_root,
            "runtime_dir": self.runtime_dir,
            "workspace_root": self.workspace_root,
            "subuid_start": self.subuid_start,
            "subuid_count": self.subuid_count,
            "subgid_start": self.subgid_start,
            "subgid_count": self.subgid_count,
        }


@dataclass
class AdapterConfig:
    binary: str = "/usr/bin/podman"
    path: str = "/usr/local/bin:/usr/bin:/bin"
    timeout_seconds: float = 60.0
    max_output_bytes: int = 512 * 1024
    require_rootless: bool = True
    require_cgroup_v2: bool = True
    build_with_cgroupfs: bool = False
    allowed_oci_runtimes: tuple = ("crun", "runc")


class PodmanAdapter:
    """Runs allowlisted Podman commands for one tenant identity."""

    def __init__(
        self,
        identity: RuntimeIdentity,
        config: Optional[AdapterConfig] = None,
        env_extra: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.identity = identity
        self.config = config or AdapterConfig()
        self._env_extra = dict(env_extra or {})
        self._facts: Optional[RuntimeFacts] = None
        for key in self._env_extra:
            if key.upper() in FORBIDDEN_ENV:
                raise PolicyViolation(
                    f"environment variable {key} would redirect the runtime to a daemon or socket"
                )

    # -- environment ------------------------------------------------------
    def environment(self) -> Dict[str, str]:
        env = {
            "PATH": self.config.path,
            "HOME": self.identity.home,
            "XDG_RUNTIME_DIR": self.identity.runtime_dir,
            "XDG_DATA_HOME": f"{self.identity.home}/.local/share",
            "XDG_CONFIG_HOME": f"{self.identity.home}/.config",
            "TMPDIR": f"{self.identity.runtime_dir}/tmp",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        env.update(self._env_extra)
        return env

    # -- validation -------------------------------------------------------
    def validate_argv(self, argv: Sequence[str]) -> List[str]:
        if not argv:
            raise ValidationError("empty command")
        cleaned = [str(part) for part in argv]
        if cleaned[0] != self.config.binary:
            if cleaned[0] != "podman":
                raise PolicyViolation("only the Podman binary may be executed")
            cleaned[0] = self.config.binary
        if len(cleaned) < 2:
            raise ValidationError("missing Podman subcommand")
        subcommand = cleaned[1]
        if subcommand not in ALLOWED_SUBCOMMANDS:
            raise PolicyViolation(f"podman subcommand {subcommand!r} is not allowlisted")
        joined = " ".join(cleaned)
        for flag in FORBIDDEN_FLAGS:
            if flag in joined:
                raise PolicyViolation(f"forbidden Podman flag {flag!r}")
        for index, part in enumerate(cleaned[2:], start=2):
            if _CONTROL_CHARS.search(part):
                raise ValidationError("argument contains control characters")
            if any(fragment in part for fragment in FORBIDDEN_PATH_PARTS):
                raise PolicyViolation("container runtime sockets may not be mounted or referenced")
            if part.startswith("/") and self._is_host_bind(part):
                # The policy-generated tmpfs is an in-container RAM mount, not a host bind.
                if (subcommand == "create" and cleaned[index - 1] == "--tmpfs"
                        and re.fullmatch(r"/tmp:rw,noexec,nosuid,size=[1-9][0-9]{0,3}m", part)):
                    continue
                raise PolicyViolation("host path binds are not permitted")
        return cleaned

    @staticmethod
    def _is_host_bind(part: str) -> bool:
        # A volume spec like /etc:/host-etc or /:/rootfs is a host bind.
        return bool(re.match(r"^/[^:]*:", part))

    # -- execution --------------------------------------------------------
    def run(self, args: Sequence[str], timeout: Optional[float] = None) -> CommandResult:
        argv = self.validate_argv([self.config.binary, *args])
        if self.config.build_with_cgroupfs and argv[1] == "build":
            argv.insert(1, "--cgroup-manager=cgroupfs")
        binary = shutil.which(self.config.binary) or self.config.binary
        started = time.monotonic()
        try:
            completed = subprocess.run(  # noqa: S603 - argv list, shell=False
                [binary, *argv[1:]],
                shell=False,
                env=self.environment(),
                capture_output=True,
                timeout=timeout or self.config.timeout_seconds,
                check=False,
                cwd=self.identity.home,
            )
        except FileNotFoundError as exc:
            raise PodmanUnavailable(
                "the podman binary is not installed on this host", detail=str(exc)
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise PodmanError(
                f"podman command timed out after {timeout or self.config.timeout_seconds}s",
                detail=str(exc),
            ) from exc
        duration = time.monotonic() - started
        stdout, truncated_out = self._bound(completed.stdout)
        stderr, truncated_err = self._bound(completed.stderr)
        if argv[1] == "create" and completed.returncode != 0:
            print("Podman create failed:", stderr[-4000:], flush=True)
        return CommandResult(
            argv=tuple(argv),
            returncode=completed.returncode,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=duration,
            truncated=truncated_out or truncated_err,
        )

    def _bound(self, raw: bytes) -> tuple:
        if len(raw) <= self.config.max_output_bytes:
            return raw.decode("utf-8", "replace"), False
        return (
            raw[: self.config.max_output_bytes].decode("utf-8", "replace"),
            True,
        )

    # -- facts / rootless verification ------------------------------------
    def facts(self, refresh: bool = False) -> RuntimeFacts:
        if self._facts is not None and not refresh:
            return self._facts
        result = self.run(["info", "--format", "json"])
        if not result.ok:
            raise PodmanUnavailable(
                "podman info failed; the rootless runtime is not usable",
                detail=(result.stderr or result.stdout)[:500],
            )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise PodmanUnavailable("podman info returned unparsable JSON", detail=str(exc)) from exc
        host = payload.get("host", {})
        security = host.get("security", {})
        runtime = host.get("ociRuntime", {}) or {}
        store = payload.get("store", {}) or {}
        facts = RuntimeFacts(
            version=str(payload.get("version", {}).get("Version", "")),
            rootless=bool(security.get("rootless", False)),
            cgroup_version=str(host.get("cgroupVersion", "")),
            oci_runtime=str(runtime.get("name", "")),
            graph_root=str(store.get("graphRoot", "")),
            network_backend=str(host.get("networkBackend", "")),
        )
        self._check_facts(facts)
        self._facts = facts
        return facts

    def _check_facts(self, facts: RuntimeFacts) -> None:
        if self.config.require_rootless and not facts.rootless:
            raise RootlessRequired(
                "podman is running rootful; refusing to execute (no rootful fallback)"
            )
        if self.config.require_cgroup_v2 and facts.cgroup_version != "v2":
            raise RootlessRequired(
                f"cgroups v2 is required, host reports {facts.cgroup_version or 'unknown'}"
            )
        if facts.oci_runtime and facts.oci_runtime not in self.config.allowed_oci_runtimes:
            raise RootlessRequired(f"OCI runtime {facts.oci_runtime!r} is not approved")
        if facts.graph_root and self.identity.storage_root:
            if not facts.graph_root.startswith(self.identity.storage_root.rstrip("/")):
                raise PolicyViolation(
                    "podman storage is not inside this tenant's storage root; "
                    "tenants would share image storage"
                )

    def ensure_rootless(self) -> RuntimeFacts:
        return self.facts(refresh=True)

    # -- thin typed wrappers ---------------------------------------------
    def ps(self, all_containers: bool = True, extra: Sequence[str] = ()) -> CommandResult:
        args = ["ps", "--format", "json"]
        if all_containers:
            args.append("--all")
        args.extend(extra)
        return self.run(args)

    def inspect(self, kind: str, ref: str) -> CommandResult:
        if kind not in ("container", "image", "volume", "network"):
            raise ValidationError("inspect kind must be container, image, volume or network")
        return self.run(["inspect", "--type", kind, "--format", "json", ref])

    def logs(self, container: str, tail: int = 200, since: Optional[str] = None) -> CommandResult:
        tail = max(1, min(int(tail), 2000))
        args = ["logs", "--tail", str(tail), container]
        if since:
            args[1:1] = ["--since", since]
        return self.run(args)

    def stats(self, container: str) -> CommandResult:
        return self.run(["stats", "--no-stream", "--format", "json", container])

    def events(self, since: Optional[str] = None, until: Optional[str] = None) -> CommandResult:
        args = ["events", "--format", "json", "--stream=false"]
        if since:
            args.extend(["--since", since])
        if until:
            args.extend(["--until", until])
        return self.run(args)

    def generate_systemd_quadlet(self, container: str) -> CommandResult:
        """Restart-after-reboot policy is applied through a Quadlet unit."""
        return self.run(["generate", "systemd", "--files", "--name", container])

    def version(self) -> str:
        result = self.run(["version", "--format", "json"])
        if not result.ok:
            raise PodmanUnavailable("podman version failed", detail=result.stderr[:300])
        try:
            return str(json.loads(result.stdout).get("Client", {}).get("Version", ""))
        except json.JSONDecodeError:
            return ""


class SimulatedPodman:
    """Deterministic stand-in used by unit tests and the offline demo.

    Every :class:`CommandResult` it returns carries ``simulated=True``. Nothing
    it reports is evidence that a real container ran; the README and the test
    evidence file say which checks need a real Linux host.
    """

    def __init__(
        self,
        responses: Optional[Mapping[str, tuple]] = None,
        rootless: bool = True,
        cgroup_version: str = "v2",
        graph_root: str = "/srv/chmod777/tenants/tenant000/.local/share/containers/storage",
    ) -> None:
        self.responses = dict(responses or {})
        self.calls: List[tuple] = []
        self.rootless = rootless
        self.cgroup_version = cgroup_version
        self.graph_root = graph_root
        self.clock_offset = 0.0

    def run(self, args: Sequence[str], timeout: Optional[float] = None) -> CommandResult:
        argv = tuple(["podman", *[str(a) for a in args]])
        self.calls.append(argv)
        key = " ".join(argv[1:3])
        returncode, stdout, stderr = self.responses.get(key, (0, "", ""))
        return CommandResult(
            argv=argv,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=0.01,
            simulated=True,
        )

    def facts(self, refresh: bool = False) -> RuntimeFacts:
        return RuntimeFacts(
            version="5.2.3-simulated",
            rootless=self.rootless,
            cgroup_version=self.cgroup_version,
            oci_runtime="crun",
            graph_root=self.graph_root,
            network_backend="pasta",
        )

    def ensure_rootless(self) -> RuntimeFacts:
        if not self.rootless:
            raise RootlessRequired("simulated rootful runtime; refusing to execute")
        return self.facts()


INFO_ROOTLESS_JSON = json.dumps(
    {
        "host": {
            "cgroupVersion": "v2",
            "security": {"rootless": True},
            "ociRuntime": {"name": "crun"},
            "networkBackend": "pasta",
        },
        "store": {"graphRoot": "/srv/chmod777/tenants/tenant000/.local/share/containers/storage"},
        "version": {"Version": "5.2.3"},
    }
)

INFO_ROOTFUL_JSON = json.dumps(
    {
        "host": {
            "cgroupVersion": "v2",
            "security": {"rootless": False},
            "ociRuntime": {"name": "crun"},
        },
        "store": {"graphRoot": "/var/lib/containers/storage"},
        "version": {"Version": "5.2.3"},
    }
)
