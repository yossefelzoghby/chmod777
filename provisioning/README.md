
# CHMOD777 — OS Provisioning System

## Overview

The provisioning module provides a secure and reusable
architecture for preparing operating system templates and
independent virtual machine instances.

The system targets QEMU/KVM and Libvirt on a dedicated
Linux virtualization host.

## Main Features

- Operating system catalog with 13 required templates.
- Official installation media and checksum verification.
- Cryptographic image signature verification where available.
- Trusted download source validation.
- Image quarantine and verification manifests.
- Read-only QCOW2 master templates.
- Independent QCOW2 instance overlays.
- Guest identity and resource validation.
- SSH public key provisioning.
- Desktop password hash support.
- Linux and FreeBSD first-boot provisioning.
- Windows unattended configuration and Sysprep helpers.
- Independent UEFI firmware and TPM state preparation.
- Automated security and regression tests.

## Architecture

    Trusted Backend Context
              |
              v
    Provisioning Manager
              |
              +-- OS Catalog
              |
              +-- Image Manager
              |
              +-- Template Manager
              |       |
              |       +-- QCOW2 Master
              |       +-- Instance Overlay
              |
              +-- Seed Manager
                      |
                      +-- Cloud-init
                      +-- Linux Firstboot
                      +-- FreeBSD Firstboot
                      +-- Bedrock Firstboot

Windows provisioning helpers currently use a separate
development preparation path.

## Main Components

| Component | Responsibility |
|---|---|
| os_catalog.json | OS metadata and resource requirements |
| catalog_manager.py | Catalog and resource validation |
| image_manager.py | Image acquisition and integrity verification |
| manifest_manager.py | Image verification records |
| template_manager.py | Master verification and independent overlays |
| provisioning_manager.py | Instance preparation and identity validation |
| seed_manager.py | Provisioning method selection |
| cloud_init/ | Cloud-init configuration and seed generation |
| linux/ | Custom Linux first-boot provisioning |
| freebsd/ | FreeBSD first-boot provisioning |
| bedrock/ | Bedrock provisioning preparation |
| windows/ | Windows identity, Sysprep, firmware and TPM helpers |
| tests/ | Automated verification and regression tests |
| verification/ | Operating system verification reports |

## Supported Operating Systems

| Operating System | Local Verification |
|---|---|
| Ubuntu Desktop | Passed (core provisioning) |
| Debian | Passed (core provisioning) |
| Fedora | Pending |
| CentOS Stream | Passed (core provisioning) |
| Rocky Linux | Passed (core provisioning) |
| Linux Mint | Pending |
| Arch Linux | Pending |
| FreeBSD | Pending |
| Bedrock Linux | Pending |
| Windows 10 | Pending |
| Windows 11 | Pending |
| Windows Server 2022 Desktop | Pending |
| Windows Server 2022 Core | Pending |

Ubuntu Server was also tested as an additional development
prototype.

All catalog templates remain unavailable for production
deployment until the required approval process is completed.

## Security Architecture

- Master templates are protected with read-only permissions.
- Each instance receives an independent writable overlay.
- Image integrity is verified using SHA-256.
- SHA-512 was used during official Debian image verification.
- Official Ubuntu checksum signatures were verified.
- Rocky Linux checksum signatures were verified using a
  pinned official release key fingerprint.
- Untrusted image sources are rejected by the image manager.
- Guest identifiers and resource configurations are validated.
- SSH private keys are excluded from Cloud-init provisioning responses.
- Cloud-init configuration disables SSH password authentication.
- Root SSH login is disabled in the verified Ubuntu template.
- Desktop password hashes are stored in protected seed artifacts.
- Independent UEFI NVRAM files are used for Debian, CentOS
  and Rocky Linux instances.
- SELinux enforcement was verified on CentOS and Rocky Linux.
- Production availability remains disabled until approval.

Signature verification during image acquisition does not
automatically authorize a template for production deployment.

Backend authentication and authorization must establish the
trusted ownership context before provisioning is requested.

The development provisioning interfaces do not independently
authenticate or authorize production users.

SELinux enforcement does not establish complete tenant
confinement. CentOS and Rocky Linux guest accounts currently
use unconfined_t.

## Storage Architecture

Runtime artifacts are stored outside the Git repository:

    ~/chmod777_storage/
        images/
        templates/
        instances/
        quarantine/
        cloud_init/
        manifests/

Development verification artifacts may be stored in separate
test directories:

    ~/chmod777_storage/
        acquisition/
        boot_testing/
        desktop_testing/
        debian_testing/
        centos_testing/
        rocky_testing/

Installation images, virtual disks, private keys, passwords
and credential-containing seed files must not be committed.

Retired test instances must not be reused as master templates.

Host-side credential removal is not secure erasure of cached
guest provisioning data.

## Running Automated Tests

Execute from the repository root:

    python3 -m unittest discover -s provisioning/tests -v

Current verified results:

- Total tests: 131
- Passed: 131
- Failed: 0
- Latest execution time: 3.645 seconds

The automated test suite covers catalog validation, image
verification, template management, disk isolation, Cloud-init,
guest identity validation and desktop password hash handling.

## Ubuntu Desktop Verification

- Operating system: Ubuntu 24.04.5 LTS
- Architecture: x86_64
- Installation source: Official Ubuntu 24.04.4 ISO
- Installation checksum signature: Verified
- CPU: 2 vCPU
- RAM: 4096 MiB
- Virtual disk: 30 GiB
- Provisioning: Cloud-init NoCloud
- Successfully booted instances: 3
- Original verification checks: 37/37
- SSH authentication: Passed
- VNC graphical login: Passed on two original clones
- Storage isolation: Passed
- Independent guest identities: Passed
- Restart persistence: Passed
- Graceful shutdown: Passed
- Integrated provisioning: Passed
- Integrated VM boot: Passed
- Master integrity: Passed
- Host-side credential cleanup: Passed

### Ubuntu Performance

| Measurement | Result |
|---|---|
| SSH readiness | 13.07 seconds |
| Cloud-init completion confirmed | 13.59 seconds |
| Desktop service confirmed | 13.76 seconds |
| Master disk consumption | Approximately 9.3 GiB |
| Integrated instance overlay | Approximately 28 MiB |
| Observed RAM usage | Approximately 803 MiB |

Performance measurements represent one local WSL2 QEMU/KVM
integration test and are not production guarantees.

Desktop service readiness does not represent complete
graphical login time.

UEFI compatibility verification remains pending for Ubuntu.

See verification/ubuntu-desktop.json for detailed results.

## Debian 13 Verification

- Operating system: Debian GNU/Linux 13 (trixie)
- Architecture: x86_64
- Source: Official Debian Generic Cloud image
- Source SHA-512 checksum: Verified
- CPU: 2 vCPU
- RAM: 2048 MiB
- Virtual disk: 20 GiB
- Provisioning: Cloud-init NoCloud
- Firmware: UEFI verified
- Independent instances: 2
- Documented verification checks: 41/41
- Integrated provisioning: Passed
- SSH authentication: Passed
- Independent machine identities: Passed
- Independent instance identities: Passed
- Independent SSH host keys: Passed
- Independent UEFI NVRAM: Passed
- Cross-instance SSH key rejection: Passed
- Identity and storage isolation: Passed
- Graceful restart and persistence: Passed
- Graceful shutdown: Passed
- Master integrity: Passed
- Host-side credential cleanup: Passed

### Debian Performance

| Measurement | Clone 1 | Clone 2 | Average |
|---|---|---|---|
| SSH readiness | 10.87s | 9.67s | 10.27s |
| Cloud-init confirmation | 11.29s | 10.03s | 10.66s |
| Restart SSH readiness | 8.75s | 8.48s | 8.62s |
| Observed RAM usage | 257 MiB | 259 MiB | 258 MiB |
| Instance overlay storage | 29 MiB | 30 MiB | 29.5 MiB |

Master storage consumption: 962 MiB.

Performance measurements represent two local WSL2 QEMU/KVM
integration runs.

### Debian Limitations

- VNC console testing remains pending.
- Independent image signature verification remains pending.
- Additional offline guest generalization inspection remains pending.
- SSH password and root login rejection were not independently tested.
- UEFI was verified, but Secure Boot was not tested.
- Production integration and approval remain pending.

See verification/debian.json for detailed results.

## CentOS Stream 10 Verification

- Operating system: CentOS Stream 10 (Coughlan)
- Architecture: x86_64
- Source: Official CentOS GenericCloud image
- Source SHA-256 checksum: Verified
- CPU: 2 vCPU
- RAM: 2048 MiB
- Virtual disk: 25 GiB
- Provisioning: Cloud-init NoCloud
- Firmware: UEFI verified
- Independent instances: 2
- Documented verification checks: 44/44
- Integrated provisioning: Passed
- SSH authentication: Passed
- Independent machine identities: Passed
- Independent instance identities: Passed
- Independent SSH host keys: Passed
- Independent UEFI NVRAM: Passed
- Cross-instance SSH key rejection: Passed
- Identity and storage isolation: Passed
- SELinux enforcement: Passed
- SELinux enforcement after restart: Passed
- Graceful restart and persistence: Passed
- Graceful shutdown: Passed
- Master integrity: Passed
- Host-side credential cleanup: Passed

### CentOS Performance

| Measurement | Clone 1 | Clone 2 | Average |
|---|---|---|---|
| SSH readiness | 9.74s | 9.40s | 9.57s |
| Cloud-init confirmation | 10.11s | 9.72s | 9.915s |
| Restart SSH readiness | 8.44s | 8.34s | 8.39s |
| Observed RAM usage | 400 MiB | 392 MiB | 396 MiB |
| Instance overlay storage (approx.) | 115 MiB | 115 MiB | 115 MiB |

Master storage consumption: 1.74 GiB.

Performance measurements represent two local WSL2 QEMU/KVM
integration runs.

### CentOS Limitations

- VNC console testing remains pending.
- Independent image signature verification remains pending.
- Additional offline guest generalization inspection remains pending.
- SSH password and root login rejection were not independently tested.
- UEFI was verified, but Secure Boot was not tested.
- SELinux is enforcing, but tenants use unconfined_t.
- Additional SELinux tenant confinement remains unverified.
- Production integration and approval remain pending.

See verification/centos-stream.json for detailed results.

## Rocky Linux 9.9 Verification

- Operating system: Rocky Linux 9.9 (Blue Onyx)
- Architecture: x86_64
- Source: Official Rocky Linux GenericCloud Base image
- Source SHA-256 checksum: Verified
- GPG detached signature: Verified
- Signing key fingerprint: Verified
- Signed image checksum: Verified
- CPU: 2 vCPU
- RAM: 2048 MiB
- Virtual disk: 25 GiB
- Provisioning: Cloud-init NoCloud
- Firmware: UEFI verified
- Independent instances: 2
- Documented verification checks: 48/48
- Integrated provisioning: Passed
- Operating system version verification: Passed
- SSH authentication: Passed
- Independent machine identities: Passed
- Independent instance identities: Passed
- Independent SSH host keys: Passed
- Independent UEFI NVRAM: Passed
- Cross-instance SSH key rejection: Passed
- Identity and storage isolation: Passed
- SELinux enforcement: Passed
- SELinux enforcement after restart: Passed
- Graceful restart and persistence: Passed
- Graceful shutdown: Passed
- Master integrity: Passed
- Host-side credential cleanup: Passed

### Rocky Linux Signature Verification

The official image checksum was authenticated using a detached
GPG signature and the pinned Rocky Linux release key fingerprint:

    21CB256AE16FC54C6E652949702D426D350D275D

The downloaded image matched the cryptographically signed
SHA-256 checksum.

A temporary GPG keyring was used during verification.

This verifies the image against the pinned release key,
but does not automatically grant production approval.

### Rocky Linux Performance

| Measurement | Clone 1 | Clone 2 | Average |
|---|---|---|---|
| SSH readiness | 12.82s | 12.33s | 12.575s |
| Cloud-init confirmation | 13.13s | 12.64s | 12.885s |
| Restart SSH readiness | 8.48s | 8.39s | 8.435s |
| Observed RAM usage | 408 MiB | 435 MiB | 421.5 MiB |
| Instance overlay storage (approx.) | 99 MiB | 102 MiB | 100.5 MiB |

Master storage consumption: 1.18 GiB.

Performance measurements represent two local WSL2 QEMU/KVM
integration runs.

### Rocky Linux Test Incident

The original fixed isolation test filename already existed
in both guest instances.

A UUID-based filename was used for a new isolation test.

Both instances successfully demonstrated independent storage,
and the new test data persisted after graceful restart.

The origin of the original files remains unconfirmed.

### Rocky Linux Limitations

- VNC console testing remains pending.
- Additional offline guest generalization inspection remains pending.
- SSH password and root login rejection were not independently tested.
- UEFI was verified, but Secure Boot was not tested.
- SELinux is enforcing, but tenants use unconfined_t.
- Additional SELinux tenant confinement remains unverified.
- The original isolation test file origin remains unconfirmed.
- Production integration and approval remain pending.

See verification/rocky-linux.json for detailed results.

## Operating System Performance Comparison

| Measurement | Ubuntu Desktop | Debian 13 | CentOS Stream 10 | Rocky Linux 9.9 |
|---|---|---|---|---|
| vCPU | 2 | 2 | 2 | 2 |
| Allocated RAM | 4096 MiB | 2048 MiB | 2048 MiB | 2048 MiB |
| Virtual disk | 30 GiB | 20 GiB | 25 GiB | 25 GiB |
| SSH readiness | 13.07s | 10.27s | 9.57s | 12.575s |
| Cloud-init confirmation | 13.59s | 10.66s | 9.915s | 12.885s |
| Observed RAM usage | 803 MiB | 258 MiB | 396 MiB | 421.5 MiB |
| Master storage | 9.3 GiB | 962 MiB | 1.74 GiB | 1.18 GiB |
| Overlay storage (approx.) | 28 MiB | 29.5 MiB | 115 MiB | 100.5 MiB |
| Documented checks | 37/37 | 41/41 | 44/44 | 48/48 |

These measurements represent different operating system
configurations and resource profiles. They are not controlled
comparative benchmarks or production performance guarantees.

## Integration Interfaces

The provisioning module currently exposes development
interfaces including:

- list_templates()
- get_template(os_id)
- validate_profile(os_id, resources)
- verify_template(os_id, expected_checksum)
- prepare_instance(vm_id, os_id, identity_config, trusted_context)
- prepare_test_instance(...)
- get_provisioning_status()

The development preparation interface is not a production
deployment authorization mechanism.

## Production Requirements

The following requirements remain outstanding:

- Production Libvirt integration.
- Trusted template registration and approval.
- Integrated production signature verification workflow.
- Backend authentication and tenant authorization integration.
- Production network isolation.
- Automatic credential generation and secure delivery.
- Authenticated VNC access.
- Ubuntu UEFI compatibility verification.
- Debian VNC console verification.
- CentOS VNC console verification.
- Rocky Linux VNC console verification.
- Independent Debian image signature verification.
- Independent CentOS image signature verification.
- Additional CentOS and Rocky Linux SELinux tenant confinement.
- Investigation of the original Rocky Linux isolation test files.
- Remaining OS-specific live verification.
- Production benchmarking.
- Final integration with virtualization and backend modules.

## Verification Reports

See:

- OS_COMPATIBILITY.txt
- verification/ubuntu-desktop.json
- verification/ubuntu-server.json
- verification/debian.json
- verification/centos-stream.json
- verification/rocky-linux.json

## Current Status

Required OS templates: 13

Locally verified required templates: 4

Pending local verification: 9

Production-approved templates: 0

Automated tests passed: 131

Automated tests failed: 0

Documented Ubuntu verification checks: 37/37

Documented Debian verification checks: 41/41

Documented CentOS verification checks: 44/44

Documented Rocky Linux verification checks: 48/48

Total documented verification checks: 170/170

Production deployment: Disabled

Local verification indicates that the documented core
provisioning tests have passed. It does not indicate
production readiness or completion of every OS-specific
security requirement.
