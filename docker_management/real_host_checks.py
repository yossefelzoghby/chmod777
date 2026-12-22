#!/usr/bin/env python3
"""Real-host verification for the rootless Podman subsystem.

Run this on the target Linux host (Ubuntu with cgroups v2, rootless Podman, crun,
pasta) as the tenant's own unprivileged user - never as root:

    python3 docker_management/real_host_checks.py

It prints one line per check with PASS/FAIL and exits non-zero if anything fails.
Nothing in this file runs in the development sandbox used to author the code: the
sandbox has no Podman and no Linux container host, so these checks are recorded as
NOT RUN until someone executes them on the host. See TEST_EVIDENCE.md.

The script only creates throw-away resources under the current user's own
storage: one image pull (alpine), one tiny build, one container, and it deletes
what it created.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docker_management.container_manager import ContainerManager  # noqa: E402
from docker_management.dockerfile_manager import DockerfileManager  # noqa: E402
from docker_management.image_manager import ImageManager  # noqa: E402
from docker_management.podman_runtime import AdapterConfig, PodmanAdapter, RuntimeIdentity  # noqa: E402
from docker_management.registry_manager import RegistryManager  # noqa: E402
from docker_management.runtime_interface import (  # noqa: E402
    Allocation,
    ContainerSpec,
    ImageReference,
    PolicyViolation,
)
from docker_management.security_policy import HostSecurityContext, SecurityPolicy  # noqa: E402
from docker_management.workspace_manager import WorkspaceManager  # noqa: E402

RESULTS = []


def check(name: str, fn) -> None:
    try:
        detail = fn()
        RESULTS.append((name, True, detail or ""))
        print(f"PASS  {name}  {detail or ''}")
    except Exception as exc:  # noqa: BLE001 - this is a test harness
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))
        print(f"FAIL  {name}  {type(exc).__name__}: {exc}")


def current_identity() -> RuntimeIdentity:
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or "unknown"
    home = os.path.expanduser("~")
    uid = os.getuid()
    return RuntimeIdentity(
        tenant_id=f"host-check-{user}",
        username=user,
        uid=uid,
        gid=os.getgid(),
        home=home,
        storage_root=os.path.join(home, ".local", "share", "containers", "storage"),
        runtime_dir=os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}"),
        workspace_root=os.path.join(home, "chmod777-workspace"),
    )


def main() -> int:
    if os.geteuid() == 0:
        print("Refusing to run as root: these checks verify rootless behaviour.")
        return 2
    if shutil.which("podman") is None:
        print("podman is not installed; run docker_management/setup/setup_rootless_podman_ubuntu.sh first")
        return 2

    identity = current_identity()
    adapter = PodmanAdapter(identity, AdapterConfig(binary=shutil.which("podman") or "podman"))
    facts_holder = {}

    def facts():
        facts = adapter.ensure_rootless()
        facts_holder["facts"] = facts
        return f"podman {facts.version} rootless={facts.rootless} cgroups={facts.cgroup_version} oci={facts.oci_runtime}"

    check("rootless runtime facts (podman info)", facts)

    context = HostSecurityContext(
        rootless_verified=bool(facts_holder.get("facts") and facts_holder["facts"].rootless),
        cgroup_version=facts_holder.get("facts").cgroup_version if facts_holder.get("facts") else "unknown",
        apparmor_enabled=Path("/sys/module/apparmor").exists(),
        selinux_enabled=Path("/sys/fs/selinux/enforce").exists(),
    )
    policy = SecurityPolicy(context)
    workspace = WorkspaceManager(tempfile.mkdtemp(prefix="chmod777-hostcheck-"))
    workspace.ensure_owner_root(identity.tenant_id)
    registry = RegistryManager()
    images = ImageManager(adapter, identity.tenant_id, identity.tenant_id, registry, workspace)
    dockerfiles = DockerfileManager(workspace)
    manager = ContainerManager(adapter, policy, identity.tenant_id, identity.tenant_id)

    def pull():
        job = images.pull_image("docker.io/library/alpine:3.20")
        assert job.state == "succeeded", job.error
        return "alpine:3.20 pulled"

    check("pull image from Docker Hub", pull)

    def build():
        dockerfiles.create_dockerfile(
            identity.tenant_id,
            "hostcheck",
            "FROM docker.io/library/alpine:3.20\nRUN adduser -D app\nUSER app\nCMD [\"sleep\", \"300\"]\n",
            project="hostcheck",
        )
        job = images.build_image(
            "hostcheck/hostcheck", "docker.io/library/chmod777-hostcheck:1", "hostcheck"
        )
        assert job.state == "succeeded", job.error
        return "image built with --network none"

    check("build image from Dockerfile", build)

    created = {}

    def create():
        spec = ContainerSpec(
            owner_id=identity.tenant_id,
            tenant_id=identity.tenant_id,
            image=ImageReference.parse("docker.io/library/chmod777-hostcheck:1"),
            name="hostcheck",
            allocation=Allocation(cpu=1, ram_mib=256, disk_gib=1),
            command=("sleep", "300"),
        )
        record = manager.run_container(spec, request_id="hostcheck")
        created["id"] = record.platform_id
        time.sleep(2)
        status = manager.get_status(record.platform_id)
        assert status["state"] == "running", status
        return f"container {record.platform_id} running"

    check("create and start container", create)

    def limits():
        details = manager.get_details(created["id"])
        inspect = details.get("inspect") or {}
        host_config = inspect.get("HostConfig") or {}
        nano = host_config.get("NanoCpus") or 0
        memory = host_config.get("Memory") or 0
        assert nano == 1_000_000_000, f"NanoCpus={nano}"
        assert memory == 256 * 1024 * 1024, f"Memory={memory}"
        return f"cpu={nano/1e9} ram_mib={memory // (1024*1024)}"

    check("cgroup v2 limits enforced", limits)

    def exec_check():
        result = manager.exec_command(created["id"], ["id", "-u"])
        assert result["returncode"] == 0, result
        uid = result["stdout"].strip()
        return f"container user uid={uid} (non-root expected)"

    check("exec inside container", exec_check)

    def security_denials():
        spec = ContainerSpec(
            owner_id=identity.tenant_id,
            tenant_id=identity.tenant_id,
            image=ImageReference.parse("docker.io/library/alpine:3.20"),
            name="hostcheck-denied",
            allocation=Allocation(cpu=1, ram_mib=128, disk_gib=1),
        )
        decision = policy.evaluate(spec, privileged=True)
        assert not decision.allowed
        try:
            adapter.run(["create", "--privileged", "docker.io/library/alpine:3.20"])
        except PolicyViolation:
            pass
        else:
            raise AssertionError("adapter accepted --privileged")
        try:
            adapter.run(["create", "--net=host", "docker.io/library/alpine:3.20"])
        except PolicyViolation:
            pass
        else:
            raise AssertionError("adapter accepted host networking")
        return "privileged and host-network requests refused"

    check("security denials (privileged, host network)", security_denials)

    def pause_resume():
        manager.pause(created["id"])
        assert manager.get_status(created["id"])["state"] == "paused"
        manager.resume(created["id"])
        assert manager.get_status(created["id"])["state"] == "running"
        return "pause/resume verified"

    check("pause and resume", pause_resume)

    def events():
        result = adapter.events()
        assert result.ok, result.stderr[:200]
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        assert lines, "no events returned"
        actions = sorted({json.loads(line).get("Action") for line in lines if line.startswith("{")})
        return f"{len(lines)} events, actions={actions}"

    check("podman events stream", events)

    def cleanup():
        manager.stop(created["id"])
        manager.delete(created["id"], force=True)
        images.remove_image("docker.io/library/chmod777-hostcheck:1", force=True)
        images.remove_image("docker.io/library/alpine:3.20", force=True)
        return "container and images removed"

    check("cleanup", cleanup)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print("failed: " + ", ".join(name for name, _, _ in failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
