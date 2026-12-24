# Test evidence - docker_management

Environment used for these results: development sandbox, Linux x86_64,
Python 3.10.12, no Podman installed, no Linux container host.
Command: `python3 -m unittest discover -s docker_management/tests -t .`

**114 tests, all passing (OK).** Run time ~0.03 s.

## Automated tests: expected vs actual

| # | Check | Expected | Actual | Result |
| --- | --- | --- | --- | --- |
| 1 | `--privileged` in argv | `PolicyViolation` | `PolicyViolation` | PASS |
| 2 | `--net=host`, `--pid=host`, `--ipc=host` | refused | refused | PASS |
| 3 | `--cap-add SYS_ADMIN` | refused | refused | PASS |
| 4 | `--security-opt seccomp=unconfined` | refused | refused | PASS |
| 5 | Non-allowlisted subcommand (`system service`, `run`, `compose`, `secret`) | `PolicyViolation` | `PolicyViolation` | PASS |
| 6 | Host bind mount `/etc:/host-etc` | `PolicyViolation` | `PolicyViolation` | PASS |
| 7 | Podman socket reference in a volume | `PolicyViolation` | `PolicyViolation` | PASS |
| 8 | Control characters in an argument | `ValidationError` | `ValidationError` | PASS |
| 9 | Shell metacharacter reaches Podman as a literal argument | `a;b` stays one argv element | one element, `shell=False` | PASS |
| 10 | `DOCKER_HOST` in the adapter environment | `PolicyViolation` | `PolicyViolation` | PASS |
| 11 | Minimal environment (no `DOCKER_HOST`, no `SSH_AUTH_SOCK`) | absent | absent | PASS |
| 12 | Rootful `podman info` | `RootlessRequired` | `RootlessRequired` | PASS |
| 13 | cgroups v1 host | `RootlessRequired` | `RootlessRequired` | PASS |
| 14 | Unapproved OCI runtime (`kata`) | `RootlessRequired` | `RootlessRequired` | PASS |
| 15 | Graph root outside the tenant storage root | `PolicyViolation` | `PolicyViolation` | PASS |
| 16 | Path traversal `../secret`, `default/../../etc/passwd` | refused | refused | PASS |
| 17 | Percent-encoded traversal `..%2fsecret` | `PolicyViolation` | `PolicyViolation` | PASS |
| 18 | Absolute path `/etc/cron.d/evil` | `PolicyViolation` | `PolicyViolation` | PASS |
| 19 | Symlink escape out of the owner workspace | `PolicyViolation` | `PolicyViolation` | PASS |
| 20 | Cross-owner read | `NotFound` | `NotFound` | PASS |
| 21 | Per-file quota | `QuotaExceeded` | `QuotaExceeded` | PASS |
| 22 | Tar member `../escape.txt` | `PolicyViolation` | `PolicyViolation` | PASS |
| 23 | Tar member `/etc/passwd` | `PolicyViolation` | `PolicyViolation` | PASS |
| 24 | Tar symlink member | `PolicyViolation` | `PolicyViolation` | PASS |
| 25 | Tar FIFO member | `PolicyViolation` | `PolicyViolation` | PASS |
| 26 | Zip member `../escape.txt` | `PolicyViolation` | `PolicyViolation` | PASS |
| 27 | Archive entry-count limit | `QuotaExceeded` | `QuotaExceeded` | PASS |
| 28 | Dockerfile without `FROM` | `ValidationError` | `ValidationError` | PASS |
| 29 | Dockerfile whose first instruction is not `FROM` | `ValidationError` | `ValidationError` | PASS |
| 30 | Duplicate Dockerfile name in a project | `ValidationError` | `ValidationError` | PASS |
| 31 | Dockerfile CRUD + version bump | v1 -> v2, then deleted | v1 -> v2, then deleted | PASS |
| 32 | Host root mount `/:/host` in the security policy | `host_root_mount_forbidden` | `host_root_mount_forbidden` | PASS |
| 33 | Socket volume in the security policy | `socket_mount_forbidden` | `socket_mount_forbidden` | PASS |
| 34 | Rootless unverified / cgroups v1 in the policy | denied | denied | PASS |
| 35 | Accepted spec gets hardening flags | `no-new-privileges`, `seccomp=default`, `--cap-drop ALL`, `--userns keep-id`, `--pids-limit`, `--memory`, `--cpus`, `--tmpfs`, `--read-only` | all present | PASS |
| 36 | Audit log contains no secret values | no `password` substring | none | PASS |
| 37 | Inspect output redacts secret env values | `hunter2` absent, `MODE=prod` present | as expected | PASS |
| 38 | `exec` with `sh -c "id; rm -rf /"` | `ValidationError` | `ValidationError` | PASS |
| 39 | Container owner mismatch | `PolicyViolation` | `PolicyViolation` | PASS |
| 40 | Two containers with the same display name | distinct platform ids | distinct | PASS |
| 41 | Container quota (2) | third create `QuotaExceeded` | `QuotaExceeded` | PASS |
| 42 | Wallet admission rejection | `QuotaExceeded` | `QuotaExceeded` | PASS |
| 43 | Ports requested with no gateway | `PolicyViolation` | `PolicyViolation` | PASS |
| 44 | Host port outside the approved range | `PolicyViolation` | `PolicyViolation` | PASS |
| 45 | Port already published for another tenant | `PolicyViolation` | `PolicyViolation` | PASS |
| 46 | Approved binding form | `127.0.0.1:20001:80/tcp` | same | PASS |
| 47 | Lifecycle create -> pause -> resume -> stop -> delete | states as expected | as expected | PASS |
| 48 | `exec` on a non-running container | `ValidationError` | `ValidationError` | PASS |
| 49 | Logs `tail=2` returns last two lines | `["line2","line3"]` | same | PASS |
| 50 | Unknown platform id | `NotFound` | `NotFound` | PASS |
| 51 | Restart policy not permitted for the tenant | `ValidationError` | `ValidationError` | PASS |
| 52 | Image reference `nginx` fully qualified | `docker.io/library/nginx` | same | PASS |
| 53 | Invalid references (`-rm`, `NGINX`, `nginx:bad tag`, `nginx@sha256:xyz`) | `ValidationError` | `ValidationError` | PASS |
| 54 | Unapproved registry (`ghcr.io`) | `ValidationError` | `ValidationError` | PASS |
| 55 | Docker Hub search/tags via a stub transport | parsed hits/tags | parsed | PASS |
| 56 | Registry 429 / 404 / network failure | typed errors | typed errors | PASS |
| 57 | Pull without an explicit tag | `ValidationError` | `ValidationError` | PASS |
| 58 | Pull failure (`manifest unknown`) | job `failed` + error text | same | PASS |
| 59 | Remove image that a container uses | `PolicyViolation` | `PolicyViolation` | PASS |
| 60 | Build with `network="host"` | `PolicyViolation` | `PolicyViolation` | PASS |
| 61 | Build with a secret build arg | `PolicyViolation` | `PolicyViolation` | PASS |
| 62 | Build argv contains `--network none` | present | present | PASS |
| 63 | Monitor drops another tenant's events | `[]` | `[]` | PASS |
| 64 | Monitor ignores unknown actions (`exec`) | `[]` | `[]` | PASS |
| 65 | Reconciliation drift is flagged `uncertain` | `uncertain=True`, `source=reconcile` | same | PASS |
| 66 | Reconciliation with no drift | `[]` | `[]` | PASS |
| 67 | Tracker uptime / limits / counters | 3600 s, 0.5 CPU, 512 MiB, io 1024/2048, net 10/20 | same | PASS |
| 68 | Terminal session is not compute runtime | uptime 3600 s, session 600 s | same | PASS |
| 69 | Tenant network created with `--internal` | `--internal` present | present | PASS |
| 70 | Critical finding denied; clean scan allowed | denied / allowed | denied / allowed | PASS |
| 71 | Unavailable scan fails closed | denied | denied | PASS |
| 72 | Stale scanner database denied | denied | denied | PASS |
| 73 | Scan exception needs an admin and is audited | `ValidationError` for user, audit record for admin | as expected | PASS |
| 74 | New digest requires a rescan | `True` / `False` | as expected | PASS |
| 75 | Trivy JSON parsed (digest, severities, db age) | 1 CRITICAL, digest recorded, db age < 48 h | same | PASS |
| 76 | Missing scanner binary reported unavailable | `available=False` | `available=False` | PASS |

## Real-host checks: NOT RUN

`real_host_checks.py` exists and is ready, but **no Podman exists in this
environment**, so none of these were executed. They must be run on the target
Ubuntu host as the tenant user:

| Check | Status |
| --- | --- |
| `podman info` reports rootless, cgroups v2, crun | NOT RUN (no podman on this host) |
| Pull `docker.io/library/alpine:3.20` | NOT RUN |
| Build an image from a Dockerfile with `--network none` | NOT RUN |
| Create and start a container, verify state `running` | NOT RUN |
| Verify cgroup v2 CPU/RAM limits on the running container | NOT RUN |
| `exec` inside the container, verify a non-root user | NOT RUN |
| Privileged and host-network requests refused on the real adapter | NOT RUN |
| Pause/resume verified against real Podman | NOT RUN |
| `podman events` stream returns lifecycle events | NOT RUN |
| Cleanup (stop, delete container and images) | NOT RUN |
| Podman startup / build wall-clock timings | NOT RUN (no numbers invented) |
| Two-tenant isolation with two real identities | NOT RUN (needs two provisioned users) |

The demo (`python3 -m docker_management.demo_podman_workflow`) uses a simulated
runtime and says so in its output. No result in this file was produced by a real
container.
