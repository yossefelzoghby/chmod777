<div align="center">

# chmod777

### Secure private cloud management platform

Manage virtual machines, rootless containers and cloud resources through a unified web portal.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Control%20Plane-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-TypeScript-61DAFB?logo=react&logoColor=black)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Database-4169E1?logo=postgresql&logoColor=white)
![QEMU](https://img.shields.io/badge/QEMU-KVM-FF6600)
![Podman](https://img.shields.io/badge/Podman-Rootless-892CA0?logo=podman&logoColor=white)

![Regression](https://img.shields.io/badge/Regression-954%20passed-238636)
![Development](https://img.shields.io/badge/Deployment-Local%20lab-2563EB)

**Nile University · Cloud Computing and Networking**

[Features](#features) · [Architecture](#architecture) · [Getting started](#getting-started) · [Testing](#testing) · [Documentation](#documentation)

</div>

---

## Overview

**chmod777** is an integrated cloud management system developed to explore how cloud platforms provision, operate, secure and account for computing resources. It brings together virtualization, operating-system provisioning, container management, network security, identity management and usage-based billing.

The platform provides a browser-based experience backed by real QEMU/KVM virtual machines and rootless Podman containers. The integrated laptop deployment is designed for coursework and controlled demonstrations; the repository also contains independent infrastructure components and production-candidate adapters.

Podman implements Docker-compatible container workflows and was approved as a Docker alternative for this project.

## Features

| Area | Capabilities |
| --- | --- |
| Virtual machines | Interactive creation wizard, JSON configuration import/export, CPU/RAM/disk allocation, QCOW2 overlays, start, stop, shutdown, restart, pause, resume and deletion |
| OS provisioning | Verified template catalog, guest firstboot, SSH key provisioning, BIOS/UEFI, Windows 11 Secure Boot and TPM 2.0 |
| Networking | Per-VM network namespaces, controlled IPv4 internet access, nftables filtering, restricted host/private-network access and approved network selection |
| Remote access | Browser VNC, eligible guest SSH, container terminal, authenticated console tickets and guest host-key verification |
| Containers | Rootless Podman, Docker Hub search and pull, local image search, Dockerfile creation and image builds, image inspection and vulnerability scanning, container lifecycle and logs |
| Security | Account authentication, administrator MFA, CSRF protection, access control, quota enforcement, audit events and runtime admission checks |
| CloudTokens | Virtual credits, resource-based pricing, usage tracking, runtime-based cost estimates and resource admission |
| Administration | User activation/deactivation, resource inventory, account management and audit visibility |

### Virtual machine catalog

The repository contains Linux, FreeBSD and Windows provisioning profiles, including Ubuntu, Debian, Fedora, Linux Mint, Arch Linux, Rocky Linux, CentOS Stream, Bedrock Linux, FreeBSD and Windows 11.

Availability in the integrated portal depends on the locally installed and verified template, supported firmware, guest configuration and host capacity. Windows 11 and Ubuntu were demonstrated with real guest boot and HTTPS access. Not every catalog entry has completed end-to-end acceptance on the integrated deployment.

## Architecture

```mermaid
flowchart TD
    U["User / Administrator"] --> UI["React + TypeScript dashboard"]
    UI -->|"HTTPS / authenticated console"| API["FastAPI control plane"]
    API --> DB[("PostgreSQL")]
    API -->|"Private Unix socket"| RW["Local runtime worker"]
    API --> BILL["CloudTokens and admission"]
    RW --> VM["QEMU / KVM"]
    RW --> CON["Rootless Podman"]
    VM --> DISK["QCOW2 overlays and OS templates"]
    VM --> NET["Per-VM namespace + nftables"]
    CON --> REG["Docker Hub / local images"]
    CON --> SCAN["Trivy image scanning"]
```

The web application manages accounts and workloads through the control plane. A separate local runtime worker handles the QEMU and Podman operations without inheriting database credentials. The local portal uses persistent database state and a private runtime socket. Independent Libvirt, networking and billing modules support further production-oriented integration and validation.

### Repository structure

```text
chmod777/
├── backend/          FastAPI APIs, identity, administration and database
├── billing/          CloudTokens pricing, wallet, ledger and usage
├── config/           Shared configuration
├── contracts/        OpenAPI and integration contracts
├── docker_management/ Rootless Podman, images and containers
├── docs/             User manual and project/testing report
├── frontend/         React dashboard, wizards and browser consoles
├── integration/      Local portal, runtime worker and host integration
├── networking/       Network policies, isolation and remote access
├── provisioning/     OS catalog, templates and guest provisioning
├── scripts/          Host preparation and authorized lab tooling
├── tests/            Project-level tests
├── virtualization/   QEMU/KVM and Libvirt engine
├── PORTAL-INTEGRATION.md
└── Start-Integrated-Cloud.cmd
```

## Getting started

### 1. Prerequisites

The demonstrated installation uses a prepared Windows machine running Ubuntu 24.04 in WSL2 with working KVM acceleration. A new installation requires appropriate host configuration, not just a repository clone.

- Node.js compatible with the frontend's `package.json`, npm, and Python 3.12.
- Ubuntu 24.04 with `/dev/kvm`, QEMU, PostgreSQL, nftables and the approved VM network helper.
- OVMF firmware; swtpm and the required Secure Boot firmware for Windows 11.
- Rootless Podman and Trivy for container execution and mandatory image scanning.
- Sufficient CPU, RAM and disk space, and registered, integrity-verified QCOW2 master images.
- Administrator-approved forwarding and a root-owned guest network helper, configured for the trusted local operator.

See [Portal integration](PORTAL-INTEGRATION.md) and the [host integration guide](virtualization/HOST_INTEGRATION.md) for prerequisites and operational boundaries before configuring a new host.

### 2. Clone the repository

```bash
git clone https://github.com/yossefelzoghby/chmod777.git
cd chmod777
```

### 3. Launch on the prepared Windows host

Run **`Start-Integrated-Cloud.cmd`** from the repository root in Windows (PowerShell example):

```powershell
.\Start-Integrated-Cloud.cmd
```

The launcher builds the API-backed frontend and starts the local PostgreSQL database, runtime worker and HTTPS service in WSL. It can install missing dependencies on first launch, subject to host permissions and installer prompts.

Open **<https://localhost:8443>**, verify the expected local TLS certificate, and sign in using the local account configured by the application. Keep the launcher running while using the portal.

The OS master images are not distributed in this repository. The default template location is `~/chmod777_storage/templates`; missing images remain unavailable. Runtime files and credentials are stored outside the repository.

### 4. Example workflows

**Virtual machine:** Select Create VM → available operating system → CPU, memory, disk and guest identity → network and connection method → Review → Submit. Alternatively, import a valid JSON configuration using the VM wizard.

**Container:** Search Docker Hub → pull an explicit image tag → save a Dockerfile → build and scan the image → launch a container → open its terminal → stop or delete it when finished.

See the [user manual](docs/chmod777-User-Manual.docx) for step-by-step examples.

## Testing

Final regression evidence: **25 December 2026**. The table combines the successful backend rerun with unchanged results from the other test suites.

| Test suite | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Backend | 117 | 0 | 0 |
| Billing | 64 | 0 | 0 |
| Podman management | 116 | 0 | 0 |
| Networking | 132 | 0 | 0 |
| OS provisioning | 288 | 0 | 0 |
| Virtualization | 203 | 0 | 30 |
| Integration | 34 | 0 | 0 |
| **Total** | **954** | **0** | **30** |

Additional verification:

- **192 Python subtests** passed, counted separately.
- **65 frontend checks and tests** passed (55 core checks and 10 Vitest tests); TypeScript type checking passed.
- PostgreSQL concurrency testing passed for duplicate-job prevention, quota admission, reserved resource accounting and distinct lifecycle events using synthetic compute.
- Live PostgreSQL authentication contention and recovery checks passed.
- Real Ubuntu and Windows 11 boot and HTTPS connectivity were demonstrated.
- A custom Podman image was built, scanned and run; its terminal returned the expected application output.

To run the automated suites from a prepared development environment with the documented test dependencies and host tools installed:

```bash
for suite in backend/tests billing/tests docker_management/tests \
  networking/tests provisioning/tests virtualization/tests integration; do
  python -m pytest "$suite" -q -p no:cacheprovider || break
done
```

Frontend:

```bash
cd frontend
npm ci
npm test
npm run typecheck
```

Concurrency tests must use an isolated test database. The separate real Libvirt acceptance procedures require an authorized Linux lab host; do not run them against production workloads.

Full methodology and limitations are recorded in the [project and testing report](docs/chmod777-Project-and-Testing-Report.docx).

## Security and deployment boundaries

The integrated portal demonstrates a **trusted single-operator local deployment**. It is not certified as a secure public multi-tenant cloud. Keep the HTTPS endpoint local; do not expose the runtime socket, credentials, TLS private keys or arbitrary host mounts.

Security-related features include rootless execution, approved image scanning, input validation, constrained guest networking and authenticated console access. The custom Podman AppArmor profile, production host confinement, complete cross-tenant isolation, physical storage quota enforcement and full production billing integration still require separate host-specific validation.

Local image builds use the selected Dockerfile without external context archives or build-network access. The local runtime also restricts arbitrary port publication, host volumes and restart policies. The 30 skipped real Libvirt tests are not counted as passed.


## Network protocols and connectivity

| Protocol / technology | Role in chmod777 | Evidence and boundary |
|---|---|---|
| IPv4 | Guest addressing and routing | Used |
| TCP | Reliable transport for HTTPS, SSH and management connections | Used |
| UDP | Transport for DNS and commonly DHCP | Used by services |
| DNS | Name resolution using namespace resolver configuration | Demonstrated from Ubuntu guest |
| DHCP | Dynamic address assignment when supplied by a guest network/provider; the demonstrated helper assigns a deterministic /30 itself | Do not claim helper runs DHCP server |
| ICMP | Ping and diagnostics; echo may be filtered even when HTTPS works | Path-dependent |
| ARP | IPv4 neighbor/MAC resolution on Ethernet-style links | Underlying network behavior |
| NAT / MASQUERADE | Controlled outbound IPv4 translation | Implemented |
| nftables | Input/forward filtering, private-range blocking and egress restrictions | Implemented |
| SSH | Encrypted guest shell access with host-key verification | Eligible guests |
| VNC / RFB | Remote graphical VM console | Demonstrated |
| HTTPS / TLS | Encrypted browser-to-portal traffic; local certificate is self-signed | Demonstrated |
| HTTP / JSON | Frontend-to-FastAPI API requests | Implemented |
| WebSocket / WSS | Interactive browser console/terminal streams | Implemented |
| QMP | QEMU lifecycle management over protected Unix socket | Implemented |
| Unix domain sockets | Private local IPC and QEMU monitor endpoints | Implemented |
| PostgreSQL wire protocol | API/worker database communication | Implemented |


### Per-VM network path

The demonstrated local helper creates a dedicated Linux network namespace for each VM and connects it to the host using a veth pair. It assigns a deterministic `/30` IPv4 address pair, configures the guest default route and namespace resolver file, and installs nftables input, forward and postrouting chains. Guest-originated IPv4 traffic is checked for the expected source address; private, loopback, link-local and reserved destinations are blocked; forwarding is restricted to the approved egress interface; and approved outbound traffic is masqueraded. IPv6 is dropped on this helper path.

DNS resolution and HTTPS were tested from the Ubuntu guest. A private host address was unreachable from the guest namespace as intended. ICMP echo may be filtered even when TCP/HTTPS works, so ping failure alone does not prove internet failure.

**DHCP clarification:** the demonstrated per-VM helper assigns deterministic addresses itself. Do not describe that helper as a DHCP server. DHCP may be provided by other guest network/provider configurations where applicable.

## Security architecture

| Layer | Controls |
|---|---|
| **Browser and identity** | HTTPS, account authentication, session cookies, CSRF, authorization and role/ownership checks. |
| **FastAPI control plane** | Schema validation, request limits, resource ownership, quotas, audit events and job orchestration. |
| **Runtime boundary** | Separate local runtime worker, restricted operations and private IPC; workload processes do not receive DB credentials. |
| **VM isolation** | QEMU/KVM, QCOW2 overlays, per-VM namespaces/veth, nftables, controlled egress and authenticated console tickets. |
| **Container isolation** | Rootless Podman, private storage, image scanning, constrained runtime options and restrictions on privileged mode/host mounts. |
| **Data and billing** | PostgreSQL persistent state, transactional resource accounting, usage events and CloudTokens ledger. |


The integrated laptop deployment is a trusted single-operator local lab, not a certified public multi-tenant cloud. Host AppArmor is enabled, but the custom `chmod777-default` per-container profile was unavailable in WSL and its enforcement is not claimed. The cgroup manager may fall back to `cgroupfs` where no systemd user session exists. Physical storage quota enforcement, complete cross-tenant isolation, production host confinement and production billing-worker integration require separate host-specific acceptance. Keep the portal local; never expose runtime sockets, TLS private keys, database credentials or arbitrary host mounts.

## Errors encountered and how they were resolved

| Symptom | Root cause | Resolution / lesson |
|---|---|---|
| Windows 11 INACCESSIBLE_BOOT_DEVICE (0x7B) | Storage controller did not match the boot drivers in the guest. | Selected SATA for Windows 11; Linux retained VirtIO storage. Windows boot was subsequently demonstrated. |
| Windows guest had no network | The tested Windows image lacked a usable driver for the selected VirtIO NIC. | Selected e1000e for Windows 11; Linux retained VirtIO networking. Guest internet/HTTPS was subsequently demonstrated. |
| Ping failed while HTTPS worked | ICMP echo may be filtered or unsupported along a NAT path. | Test DNS and HTTPS separately; ping is not the sole connectivity test. |
| Guest could not reach private host address | Intentional nftables isolation policy. | Verified public IPv4/HTTPS egress separately while host/private access remained blocked. |
| Podman build cgroup/systemd and crun authorization error | WSL lacked a systemd user session for the configured cgroup manager. | Used cgroupfs fallback in the local WSL environment and inspected full runtime errors; not production certification. |
| Podman create: AppArmor profile unavailable | Custom chmod777-default profile was not installed/available in WSL. | Corrected capability detection; host AppArmor remained enabled. Per-container custom profile enforcement remains unverified. |
| PostgreSQL polling lock timeout | Polling waited on authentication row locks held by other transactions. | Used SKIP LOCKED, rolled back partial locks and returned retryable 503; write locks retained. Live contention/recovery and revoked/unknown 401 checks passed. |
| Nested Dockerfile paths rejected | Validation originally accepted only root-level paths. | Allowed safe relative paths such as demo/Dockerfile; rejected absolute paths and traversal/dot segments. Keep API/OpenAPI contract aligned. |


The debugging approach was evidence-first: capture complete logs, identify whether the failure was in the host, guest, network, runtime or database layer, inspect live state, make a narrow correction, then rerun automated or live verification. A successful image scan is not proof of zero vulnerabilities, and passing unit tests do not replace host-level security acceptance.

## Documentation

| Guide | Description |
| --- | --- |
| [User manual](docs/chmod777-User-Manual.docx) | Launching and using the portal, VM creation and container workflows |
| [Project and testing report](docs/chmod777-Project-and-Testing-Report.docx) | Architecture, requirements traceability, verification results and limitations |
| [Portal integration](PORTAL-INTEGRATION.md) | Host prerequisites, startup and local security boundary |
| [Virtualization engine](virtualization/README.md) | QEMU/KVM and independent Libvirt implementation |
| [Authorized host integration](virtualization/HOST_INTEGRATION.md) | Lab installation and real acceptance procedures |
| [Network security](networking/README.md) | Network policy, admission and isolation |
| [OS provisioning](provisioning/README.md) | Templates and guest setup |
| [Podman runtime](docker_management/README.md) | Container management and image workflows |
| [CloudTokens billing](billing/README.md) | Pricing and usage accounting |
| [Backend](backend/README.md) | API and control plane |
| [Frontend](frontend/README.md) | Web interface and development |
| [OpenAPI contract](contracts/openapi.yaml) | API schema |

## Team and development

Developed collaboratively for the Cloud Computing and Networking course at Nile University. The six technical areas are virtualization, OS provisioning, networking and security, Podman and billing, backend and administration, and the frontend experience.

Use feature branches and review changes before merging into the shared codebase. Keep VM images, databases, credentials, runtime data and private logs out of Git; use only approved templates and test infrastructure.

---

<div align="center">

**chmod777** — Learn cloud computing by building and operating a cloud platform.

</div>
