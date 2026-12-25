# docker_management - rootless Podman container subsystem (Member 4)

Daemonless container management on top of the **local rootless Podman CLI**, plus
the usage-event feed the billing engine consumes. No Docker daemon, no Docker
socket, no Docker SDK, no `podman-remote`, no `podman system service`.

## What is here

| Module | Responsibility |
| --- | --- |
| `runtime_interface.py` | Typed contracts: `ImageReference`, `Allocation`, `ContainerSpec`, `CommandResult`, `Job`, `RuntimeFacts`, error types |
| `podman_runtime.py` | The only module that starts a process: allowlisted subcommands, argument arrays, `shell=False`, pinned env, timeouts, bounded output, rootless verification, fail-closed |
| `identity_manager.py` | One Linux runtime identity per tenant (uid, home, storage, subuid/subgid ranges), provisioning through a narrow helper, isolation assertions |
| `workspace_manager.py` | Per-owner directories, path canonicalisation, traversal/symlink/percent-encoding rejection, quotas, safe tar/zip extraction |
| `dockerfile_manager.py` | Dockerfile/Containerfile create/list/read/update/delete with an internal id per file |
| `image_manager.py` | `list_images`, `search_local_images`, `inspect_image`, `remove_image`, `pull_image`/`get_pull_status`, `build_image`/`get_build_status`/`stream_build_logs`, `search_dockerhub`, `get_available_tags` |
| `registry_manager.py` | Docker Hub search and tag listing over HTTPS with a registry allowlist and typed rate-limit/network errors |
| `container_manager.py` | `create/run/start/stop/restart/pause/resume/delete/list/get_details/get_status`, logs, exec, quotas, wallet admission, port policy |
| `container_monitor.py` | `podman events` plus periodic `ps`/`inspect` reconciliation, emitted as normalized usage events |
| `runtime_tracker.py` | Uptime, CPU/RAM limits, I/O and network counters, session time kept separate from compute |
| `security_policy.py` | Deny-by-default evaluation, hardening flags, audit records without secrets, env redaction |
| `image_scanner.py` | Trivy adapter, digest + database-age recording, deny policy, audited admin exceptions, fail-closed |
| `network_adapter.py` | Per-tenant internal networks, approved-gateway port publishing, egress intent for Member 3 |

Supporting files: `tests/` (114 tests), `setup/` (host and dev scripts),
`fixtures/sample_podman_events.json`, `demo_podman_workflow.py`,
`real_host_checks.py`, `TEST_EVIDENCE.md`.

## Setup

Host (Ubuntu, run as root, once):

```bash
sudo docker_management/setup/setup_rootless_podman_ubuntu.sh tenant000 tenant001
```

This installs `podman`, `crun`, `passt`, `uidmap`, `fuse-overlayfs`, verifies
cgroups v2, creates each tenant user, gives each its **own** subordinate UID/GID
range in `/etc/subuid` and `/etc/subgid`, and enables lingering so containers can
come back after a reboot. It then prints the `podman info` verification.

Development (no root, no Podman):

```bash
docker_management/setup/setup_dev_env.sh      # venv + pinned deps + both test suites
python3 -m unittest discover -s docker_management/tests -t .
```

Real-host verification (as the tenant user, never root):

```bash
python3 docker_management/real_host_checks.py
```

## Example usage

```python
from decimal import Decimal
from docker_management.podman_runtime import AdapterConfig, PodmanAdapter, RuntimeIdentity
from docker_management.security_policy import HostSecurityContext, SecurityPolicy
from docker_management.container_manager import ContainerManager
from docker_management.runtime_interface import Allocation, ContainerSpec, ImageReference

identity = RuntimeIdentity(
    tenant_id="tenant-a", username="tenant000", uid=30000, gid=30000,
    home="/srv/chmod777/tenants/tenant000",
    storage_root="/srv/chmod777/tenants/tenant000/.local/share/containers/storage",
    runtime_dir="/run/user/30000",
    workspace_root="/srv/chmod777/tenants/tenant000/workspace",
    subuid_start=200000, subuid_count=65536,
    subgid_start=200000, subgid_count=65536,
)
adapter = PodmanAdapter(identity, AdapterConfig())
facts = adapter.ensure_rootless()          # raises RootlessRequired otherwise

policy = SecurityPolicy(HostSecurityContext(
    rootless_verified=facts.rootless,
    cgroup_version=facts.cgroup_version,
    apparmor_enabled=True,
))
manager = ContainerManager(adapter, policy, "tenant-a", "tenant-a")

spec = ContainerSpec(
    owner_id="tenant-a", tenant_id="tenant-a",
    image=ImageReference.parse("nginx:1.27"),
    name="web",
    allocation=Allocation(cpu=Decimal("1"), ram_mib=1024, disk_gib=5),
    command=("nginx", "-g", "daemon off;"),
    env={"MODE": "prod"},
)
record = manager.run_container(spec, request_id="req-42")
print(record.platform_id, record.engine_id, record.state)
```

The `podman create` this produces (captured from the simulated run in the demo):

```
podman create --name cm-<platform-id> \
  --label chmod777.owner=tenant-a --label chmod777.tenant=tenant-a \
  --label chmod777.platform_id=<platform-id> --label chmod777.display_name=web \
  --restart no \
  --security-opt no-new-privileges --security-opt seccomp=default \
  --cap-drop ALL --userns keep-id --pids-limit 512 \
  --memory 1024m --cpus 1 --tmpfs /tmp:rw,noexec,nosuid,size=64m --read-only \
  -p 127.0.0.1:20001:80/tcp --env MODE=demo docker.io/library/nginx:1.27
```

Denied requests raise a typed error instead of starting something weaker:

```python
>>> policy.evaluate(spec, privileged=True).as_dict()
{'allowed': False, 'violations': [{'code': 'privileged_forbidden', 'message': 'privileged containers are not permitted'}], 'flags': [], 'notes': []}
```

## Security decisions worth knowing

* **Rootless is verified, never assumed.** `facts()` parses `podman info`; a
  rootful daemon, cgroups v1, an unapproved OCI runtime, or a graph root outside
  the tenant's storage root all raise and stop the operation. There is no
  rootful fallback path in the code.
* **Ownership comes from server context.** Every lookup takes a platform UUID and
  re-checks the owner. Display names are labels, never authorisation.
* **Deny by default.** Privileged mode, host PID/IPC/network namespaces, host
  devices, added capabilities, unconfined profiles, host root mounts and runtime
  socket mounts are refused and audited.
* **Secrets stay out of output.** Inspect output has environment values with
  secret-looking names redacted; the audit log never records values.
* **Builds are untrusted code.** `RUN` executes. This module only allows builds in
  the trusted lab mode (`--network none`, no secret build args). Arbitrary
  untrusted builds need the per-tenant QEMU/KVM worker VM the brief requires,
  which is **not implemented here** and is documented as a restriction.

## Limitations (stated, not hidden)

1. **No real Podman run has been executed in this workspace.** The development
   sandbox has no Linux container host. All 114 tests run against a fake runtime,
   and the demo is explicitly simulated. `real_host_checks.py` is the checklist to
   run on the host; `TEST_EVIDENCE.md` marks each of its checks as NOT RUN.
2. No per-tenant QEMU/KVM worker VM for hostile workloads; such workloads must be
   refused until that exists.
3. Egress rules are recorded as intent for the firewall owner (Member 3). Rootless
   NAT alone does not isolate tenants.
4. Restart after reboot is generated as a Quadlet/systemd unit and installed by
   the host administrator, not by the web tier.
5. Rootless containers share the host kernel: escape and denial-of-service risk
   remains. Daemonless architecture is not claimed to be more secure.
6. `push` is in the subcommand allowlist but there is no manager that uses it in
   v1; registry writes are out of scope.

## Performance

Measured here only for the Python layers (sandbox, Python 3.10, single core):
the 114 container-management tests run in ~0.03 s, and building a `podman create`
argv plus running the security policy takes well under a millisecond per request.
Podman startup, image pull and build timings need the real host and are part of
`real_host_checks.py`; they are not measured yet.
