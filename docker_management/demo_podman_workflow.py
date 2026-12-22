#!/usr/bin/env python3
"""Offline walkthrough of the container subsystem.

This demo runs with :class:`SimulatedPodman`, a deterministic stand-in for the
Podman CLI. **Nothing here proves that a container ran.** It exercises the code
paths (validation, policy, lifecycle, usage events, billing hand-off) so they can
be reviewed without a Linux host, and every command result it uses is marked
``simulated=True``.

For the real checks, run ``python3 docker_management/real_host_checks.py`` on a
Linux host with rootless Podman installed (see ``docker_management/setup/``).

    python3 -m docker_management.demo_podman_workflow
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from billing.billing_worker import BillingWorker  # noqa: E402
from billing.event_consumer import EventConsumer  # noqa: E402
from billing.storage_interface import InMemoryStorage  # noqa: E402
from billing.usage_tracker import UsageTracker  # noqa: E402
from billing.wallet import WalletService  # noqa: E402
from docker_management.container_manager import ContainerManager  # noqa: E402
from docker_management.container_monitor import ContainerMonitorAdapter  # noqa: E402
from docker_management.dockerfile_manager import DockerfileManager  # noqa: E402
from docker_management.image_manager import ImageManager  # noqa: E402
from docker_management.network_adapter import GatewayPublisher, NetworkAdapter  # noqa: E402
from docker_management.podman_runtime import RuntimeIdentity, SimulatedPodman  # noqa: E402
from docker_management.registry_manager import RegistryManager  # noqa: E402
from docker_management.runtime_interface import (  # noqa: E402
    Allocation,
    ImageReference,
    PortMapping,
)
from docker_management.security_policy import HostSecurityContext, SecurityPolicy  # noqa: E402
from docker_management.workspace_manager import WorkspaceManager  # noqa: E402

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)


def fake_podman() -> SimulatedPodman:
    return SimulatedPodman(
        responses={
            "create --name": (0, "engine-abc123", ""),
            "image ls": (
                0,
                json.dumps(
                    [
                        {
                            "Id": "sha256:aaa",
                            "Repository": "docker.io/library/nginx",
                            "Tag": "1.27",
                            "Digest": "sha256:" + "a" * 64,
                            "Size": 142000000,
                            "CreatedAt": "2026-01-02T00:00:00Z",
                            "Architecture": "amd64",
                        }
                    ]
                ),
                "",
            ),
            "pull docker.io": (0, "pulled docker.io/library/redis:7.2\n", ""),
            "build --file": (0, "step 1/2 FROM alpine\nstep 2/2 CMD echo\n", ""),
            "ps --all": (
                0,
                json.dumps(
                    [
                        {
                            "Id": "engine-abc123",
                            "Names": "cm-demo",
                            "State": "running",
                            "Labels": {
                                "chmod777.owner": "tenant-a",
                                "chmod777.platform_id": "demo-platform-id",
                            },
                            "StartedAt": T0.isoformat(),
                        }
                    ]
                ),
                "",
            ),
            "logs --tail": (0, "ready\n", ""),
        }
    )


def main() -> int:
    print("Container subsystem walkthrough (SIMULATED runtime - no containers run)\n")
    identity = RuntimeIdentity(
        tenant_id="tenant-a",
        username="tenant000",
        uid=30000,
        gid=30000,
        home="/srv/chmod777/tenants/tenant000",
        storage_root="/srv/chmod777/tenants/tenant000/.local/share/containers/storage",
        runtime_dir="/run/user/30000",
        workspace_root="/srv/chmod777/tenants/tenant000/workspace",
        subuid_start=200000,
        subuid_count=65536,
        subgid_start=200000,
        subgid_count=65536,
    )
    runtime = fake_podman()
    facts = runtime.facts()
    print(f"runtime facts (simulated): rootless={facts.rootless} cgroups={facts.cgroup_version} "
          f"oci={facts.oci_runtime}")

    policy = SecurityPolicy(HostSecurityContext(rootless_verified=True, cgroup_version="v2"))
    tmp = tempfile.TemporaryDirectory()
    workspace = WorkspaceManager(tmp.name)
    workspace.ensure_owner_root("tenant-a")

    dockerfiles = DockerfileManager(workspace)
    record = dockerfiles.create_dockerfile(
        "tenant-a",
        "web",
        "FROM docker.io/library/python:3.12-slim\nCMD [\"python\", \"-m\", \"http.server\"]\n",
        project="proj",
    )
    print(f"dockerfile created: {record.relative_path} (id {record.internal_id}, v{record.version})")

    registry = RegistryManager(
        transport=lambda url, headers, timeout: (200, {"results": []})
    )
    images = ImageManager(runtime, "tenant-a", "tenant-a", registry, workspace)
    print(f"local images: {[i.reference for i in images.list_images()]}")
    print(f"dockerhub search (offline stub): {images.search_dockerhub('nginx')}")

    network = NetworkAdapter(runtime, "tenant-a", "tenant-a", gateway=GatewayPublisher())
    print(f"tenant network: {network.ensure_tenant_network()}")

    wallet_storage = InMemoryStorage()
    wallets = WalletService(wallet_storage, clock=lambda: T0)
    wallets.create_wallet("tenant-a")
    tracker = UsageTracker(wallet_storage)
    consumer = EventConsumer(wallet_storage, tracker)

    manager = ContainerManager(
        runtime,
        policy,
        "tenant-a",
        "tenant-a",
        admission=lambda allocation: {"admitted": True},
        port_publisher=network.gateway,
    )
    spec = ContainerSpecFactory.build()
    container = manager.run_container(spec, request_id="req-demo-1")
    print(f"container {container.name}: state reported by the simulated ps={container.state} "
          f"engine={container.engine_id} platform={container.platform_id}")

    print("hardening flags sent to podman create:")
    create_call = [c for c in runtime.calls if c[1] == "create"][0]
    print("  " + " ".join(create_call))

    denied = policy.evaluate(spec, privileged=True)
    print(f"privileged request denied: {not denied.allowed} ({denied.violations[0]['code']})")

    # Usage events -> billing
    monitor = ContainerMonitorAdapter(runtime, "tenant-a", "tenant-a", default_allocation=spec.allocation)
    consumer.consume_dict(
        {
            "event_id": "demo-start",
            "owner_id": "tenant-a",
            "resource_id": container.platform_id,
            "resource_type": "container",
            "event_type": "start",
            "occurred_at": T0.isoformat(),
            "state_before": None,
            "state_after": "running",
            "allocation": {"cpu": "1", "ram_mib": 1024, "disk_gib": 5},
            "sequence": 1,
        }
    )
    clock = {"now": T0}
    worker = BillingWorker(wallet_storage, wallets, tracker, clock=lambda: clock["now"])
    for _ in range(60):
        clock["now"] = clock["now"] + timedelta(minutes=1)
        worker.run_once()
    spending = wallets.spending_summary("tenant-a")
    print(f"after 1 simulated hour: charged {spending['charged_ct']} CT, "
          f"balance {spending['balance_ct']} CT, reconcile "
          f"{'ok' if wallets.reconcile('tenant-a')['ok'] else 'MISMATCH'}")
    print(f"monitor snapshot (simulated): {monitor.current_states()}")
    print("\nReminder: every result above came from the simulated runtime. The real-host")
    print("checks are listed in docker_management/TEST_EVIDENCE.md and are NOT yet run.")
    tmp.cleanup()
    return 0


class ContainerSpecFactory:
    @staticmethod
    def build():
        from docker_management.runtime_interface import ContainerSpec

        return ContainerSpec(
            owner_id="tenant-a",
            tenant_id="tenant-a",
            image=ImageReference.parse("nginx:1.27"),
            name="web",
            allocation=Allocation(cpu=Decimal("1"), ram_mib=1024, disk_gib=5),
            ports=(PortMapping(container_port=80, host_port=20001),),
            env={"MODE": "demo"},
        )


if __name__ == "__main__":
    raise SystemExit(main())
