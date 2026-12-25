
# CHMOD777 — OS Provisioning System

## Final Independent Development Checkpoint

This section supersedes earlier progress summaries.

| Requirement | Status |
|---|---|
| Original OS configurations | 13 |
| Locally verified operating systems | 11/13 |
| Selected OS verification coverage | 11/11 |
| Original catalog verification coverage | 84.62% |
| Automated regression tests | 262/262 passed |
| Development template registry | Implemented and tested |
| Secure master importer | Implemented and tested |
| Unified development provisioning | 11 operating systems supported |
| Integration adapter | Implemented and tested |
| Real standalone Ubuntu demonstration | Passed |
| Windows 11 independent guest checks | 27/27 passed |
| New Windows 11 integration tests | 7/7 passed |
| Windows 11 Secure Boot and TPM 2.0 | Verified in independent guest testing |
| Main server registration guide | Completed |
| Main server registration | Pending |
| Production-approved templates | 0 |
| Production deployment | Disabled |

### Windows 11 Integration

Windows 11 Pro 25H2 is supported by the unified development
provisioning interface.

The interface validates Secure Boot and TPM 2.0 requirements,
uses trusted credential delivery, and handles cleanup of empty
temporary TPM state directories.

The seven new integration tests use mocked preparation artifacts.
Real Windows 11 provisioning through the unified interface
requires the verified master image and remains pending.

### Excluded Operating Systems

- Windows Server 2022 Desktop Experience.
- Windows Server 2022 Core.

These remain disabled and excluded from the current scope.

### Remaining Deployment Work

- Transfer and register all 11 verified masters on the main server.
- Obtain the Bedrock Linux, Windows 10 and Windows 11 masters.
- Exercise the registered Windows 11 master through the unified interface.
- Complete backend, virtualization and networking integration.
- Resolve outstanding OS-specific security and licensing requirements.
- Obtain explicit production deployment approval.

Local verification does not constitute production approval.

See INTEGRATION_GUIDE.md, SERVER_REGISTRATION.md,
standalone_demo_results.json and verification/windows-11.json.

---



## Historical Development Checkpoint — 2026-12-21

This checkpoint supersedes earlier progress figures.

| Requirement | Current Status |
|---|---|
| Operating system catalog | 13 configurations |
| Locally verified operating systems | 10/13 |
| OS verification coverage | 76.92% |
| Automated regression tests | 253/253 passed |
| Catalog verification metadata | Implemented |
| Development template registry | Implemented and tested |
| Secure master image importer | Implemented and tested |
| Unified provisioning interface | Implemented and tested |
| Backend integration adapter | Implemented and independently tested |
| Integration documentation | Completed |
| Standalone provisioning demo | Verified with a real Ubuntu VM |
| Main server registration guide | Completed |
| Main server image registration | Pending |
| Production-approved templates | 0 |
| Production deployment | Disabled |

### Latest Ubuntu Standalone Verification

- Registered master successfully imported and verified.
- Independent QCOW2 overlay and Cloud-init seed created.
- SSH readiness: 12.96 seconds.
- Cloud-init confirmation: 15.85 seconds.
- Desktop service confirmation: 16.87 seconds.
- Graceful shutdown and disk integrity verified.
- Master checksum remained unchanged.
- Temporary host credentials and seed removed.
- Ubuntu BIOS boot verified; UEFI remains unverified.

### Deferred Operating Systems

- Windows 11: Pending independent verification.
- Windows Server 2022 Desktop: Excluded from current scope.
- Windows Server 2022 Core: Excluded from current scope.

### Remaining Deployment Requirements

- Transfer and register verified master images on the main server.
- Obtain the Bedrock Linux and Windows 10 master images.
- Integrate with backend, virtualization and networking components.
- Verify production authorization, credential delivery and isolation.
- Complete outstanding OS-specific security and compatibility checks.
- Obtain explicit production deployment approval.

### Integration and Demonstration Documentation

- [Integration Guide](INTEGRATION_GUIDE.md)
- [Server Registration Guide](SERVER_REGISTRATION.md)
- [Standalone Demo Results](standalone_demo_results.json)

Local development verification does not constitute production approval.
The original 13-OS definition of done has not been fully satisfied.

---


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

Windows 10 is supported through the unified development
provisioning interface using its Windows-specific helper modules.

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
| Fedora | Local Verified |
| CentOS Stream | Passed (core provisioning) |
| Rocky Linux | Passed (core provisioning) |
| Linux Mint | Passed (core provisioning) |
| Arch Linux | Local Verified |
| FreeBSD | Local Verified |
| Bedrock Linux | Local Verified |
| Windows 10 | Verified locally (legacy restricted) |
| Windows 11 | Verified locally |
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
- Linux Mint checksum signatures were verified using a pinned
  release signing key fingerprint.
- Linux Mint uses private Firstboot seed files and systemd
  startup dependencies for SSH and LightDM.
- Linux Mint SSH public-key-only authentication and root login
  attempt rejection were verified in local development tests.
- Independent UEFI NVRAM files were verified for Linux Mint.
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
        linux_firstboot/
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
        mint_testing/

Installation images, virtual disks, private keys, passwords
and credential-containing seed files must not be committed.

Retired test instances must not be reused as master templates.

Host-side credential removal is not secure erasure of cached
guest provisioning data.

## Running Automated Tests

Execute from the repository root:

    python3 -m unittest discover -s provisioning/tests -v

Historical verification results:

- Total tests: 148
- Passed: 148
- Failed: 0
- Skipped: 0
- Latest recorded full-suite execution time: 3.538 seconds

The automated test suite covers catalog validation, image
verification, template management, disk isolation, Cloud-init,
guest identity validation, desktop password hash handling,
custom Linux Firstboot and real ISO generation.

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
- Automatic provisioning seed detachment before tenant access.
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
- verification/fedora.json
- verification/linux-mint.json
- verification/arch-linux.json
- verification/freebsd.json
- verification/bedrock-linux.json

## Historical Status

Required OS templates: 13

Locally verified required templates: 9

Pending local verification: 4

Production-approved templates: 0

Automated tests passed: 174

Automated tests failed: 0

Documented Ubuntu verification checks: 37/37

Documented Debian verification checks: 41/41

Documented CentOS verification checks: 44/44

Documented Rocky Linux verification checks: 48/48

Fedora documented verification checks: 48/48

Linux Mint documented verification checks: 70/70

Arch Linux documented verification checks: 87/87

FreeBSD documented verification checks: 85/85

Bedrock documented verification checks: 55/55

Total documented verification checks: 554/554

Production deployment: Disabled

Local verification indicates that the documented core
provisioning tests have passed. It does not indicate
production readiness or completion of every OS-specific
security requirement.


## Fedora Workstation 44 Verification

```text
FEDORA WORKSTATION 44 VERIFICATION
================================================

Operating system: Fedora 44 Workstation
Desktop environment: GNOME
Provisioning: Cloud-init NoCloud
Firmware: UEFI VERIFIED
SELinux status: ENFORCING

Master format: QCOW2
Master capacity: 30 GiB
Master storage consumption: 6.25 GiB
Master permissions: 0400

Independent instances tested: 2
Documented verification checks: 48/48
Automated regression tests: 131/131

SSH authentication: PASS
GNOME desktop sessions: PASS
Cloud-init provisioning: PASS
Independent machine identities: PASS
Independent instance identities: PASS
Independent SSH host keys: PASS
Independent private file contents: PASS
Graceful restart: PASS
Identity persistence: PASS
Data persistence: PASS
SELinux enforcement after restart: PASS
Final disk integrity: PASS
Master checksum preservation: PASS
Host-side credential cleanup: PASS

PERFORMANCE
------------------------------------------------

Clone 1 restart readiness: 14.38 seconds
Clone 2 restart readiness: 18.79 seconds
Average restart readiness: 16.585 seconds

Clone 1 RAM usage: 828 MiB
Clone 2 RAM usage: 844 MiB
Average RAM usage: 836 MiB

Overlay storage: Approximately 98 MiB per instance

LIMITATIONS
------------------------------------------------

Source checksum and signature evidence requires review.
Integrated provisioning evidence requires confirmation.
Cross-instance credential rejection requires confirmation.
Cross-instance file absence requires confirmation.
Independent UEFI NVRAM isolation requires confirmation.
Final graceful shutdown was not confirmed.
All final QCOW2 integrity checks passed.
SELinux tenants use unconfined_t.
Secure Boot and audio functionality remain unverified.
Production integration and approval remain pending.

Verification report: verification/fedora.json
```

## Linux Mint 22.3 Cinnamon Verification

- Operating system: Linux Mint 22.3 (Zena)
- Architecture: x86_64
- Desktop environment: Cinnamon
- Source: Official Linux Mint installation ISO
- Source SHA-256 checksum: Verified
- GPG checksum signature: Verified
- Signing key fingerprint: Verified
- CPU: 2 vCPU
- RAM: 4096 MiB
- Virtual disk: 30 GiB
- Firmware: UEFI verified
- Provisioning: Custom Linux Firstboot
- Independent instances tested: 2
- Documented verification checks: 70/70
- Automated regression tests: 148/148

### Verified Functionality

- Integrated provisioning manager execution.
- Secure master generalization.
- Independent read-only offline generalization inspection.
- Protected master template with permissions 0400.
- Independent QCOW2 overlay disks.
- Independent UEFI NVRAM files.
- Independent VM and owner UUIDs.
- Independent machine identities and hostnames.
- Independent SSH host keys.
- Independent tenant SSH key pairs.
- Independent desktop passwords.
- Successful custom Firstboot execution.
- SSH public-key authentication.
- VNC Cinnamon desktop authentication.
- Non-root tenant accounts.
- SSH password authentication rejection.
- Root SSH login attempt rejection.
- Cross-tenant SSH key rejection.
- Cross-tenant filesystem isolation.
- Provisioning seed detachment.
- Graceful shutdown and restart without provisioning media.
- Machine identity and SSH authentication persistence.
- Desktop password persistence.
- Tenant data persistence.
- Firstboot execution skipped after restart.
- Final QCOW2 integrity verification.
- Master checksum preservation.
- Host-side test credential and seed cleanup.

### Linux Mint Storage Measurements

| Measurement | Clone A | Clone B |
|---|---|---|
| Allocated RAM | 4096 MiB | 4096 MiB |
| Virtual disk | 30 GiB | 30 GiB |
| Final overlay storage | 55.8 MiB | 55.3 MiB |

Average overlay storage: 55.55 MiB.

Master storage consumption: Approximately 16.9 GiB.

Controlled boot timing and guest RAM measurements were
not collected.

### Linux Mint Implementation Improvements

- Secure SHA-512 crypt desktop password provisioning.
- Real ISO generation with private file permissions.
- Exclusive seed creation and overwrite prevention.
- Systemd startup dependencies for SSH and LightDM.
- SSH socket activation disabled and masked.
- Secure temporary administrator removal.
- Firstboot completion marker and restart protection.
- Permanent real ISO generation regression test.

### Linux Mint Limitations

- Production Libvirt integration remains pending.
- Production network isolation remains unverified.
- Production tenant authorization remains unverified.
- Secure production credential delivery remains pending.
- Authenticated production VNC access remains pending.
- Automatic seed detachment before tenant access remains pending.
- Desktop automount temporarily exposed provisioning media.
- Secure Boot and audio functionality remain unverified.
- Full effective SSH configuration was not independently
  re-evaluated through privileged inspection.
- Host-side credential deletion does not guarantee forensic erasure.
- Retired test disks must not be registered as production templates.
- Production approval remains pending.

See verification/linux-mint.json for detailed results.


## Arch Linux Verification

- Operating system: Arch Linux (rolling release)
- Architecture: x86_64
- Source: Official 2026.12.01 installation ISO
- Source SHA-256 checksum: Verified
- Official PGP signature: Verified
- Signing key fingerprint: Verified
- Kernel: 7.3.9-arch1-1
- OpenSSH: 10.6p2
- CPU: 2 vCPU
- RAM: 2048 MiB
- Virtual disk: 20 GiB
- Firmware: UEFI with systemd-boot
- Provisioning: Custom Linux Firstboot
- Independent instances tested: 2
- Documented verification checks: 87/87
- Automated regression tests: 156/156

### Verified Functionality

- Secure master installation and generalization.
- Offline verification of removed master identities.
- Read-only master template with permissions 0400.
- Independent QCOW2 overlays and UEFI NVRAM.
- Independent VM and owner identifiers.
- Independent hostnames and machine IDs.
- Independent MAC addresses and local service ports.
- Secure custom Firstboot execution.
- Independent SSH host keys authenticated offline.
- Public-key-only SSH authentication.
- Non-root tenant accounts without privileged groups.
- Root and removed administrator login rejection.
- Cross-tenant SSH key rejection.
- Cross-tenant filesystem isolation.
- Independent Pacman keyrings and GPG key identifiers.
- Restart without provisioning media.
- Machine identity and tenant data persistence.
- Firstboot skipped after successful provisioning.
- Graceful shutdown and final QCOW2 integrity checks.
- Master checksum preservation.
- Test and installation credential cleanup.

### Arch Linux Storage Measurements

| Measurement | Clone A | Clone B |
|---|---|---|
| Allocated RAM | 2048 MiB | 2048 MiB |
| Virtual disk | 20 GiB | 20 GiB |
| Final overlay storage | 131 MiB | 131 MiB |

Average overlay storage: Approximately 131 MiB.

Master storage consumption: Approximately 1.46 GiB.

Controlled boot timing and guest RAM measurements were
not collected.

### Arch Linux Implementation Improvements

- Arch-compatible SSH service startup dependencies.
- SSH socket and generator activation restrictions.
- Explicit PAM and authorized key source configuration.
- OpenSSH effective configuration parsing compatibility.
- Per-instance Pacman keyring initialization.
- Removal of inherited package signing identities.
- Extended Firstboot timeout for keyring initialization.
- Secure temporary administrator removal.
- Eight additional automated Arch security tests.

### Arch Linux Limitations

- Verification was performed in local WSL2 QEMU/KVM.
- Arch was tested as a headless operating system.
- Authenticated production VNC access remains unverified.
- Production Libvirt and network integration remain pending.
- Production tenant authorization remains unverified.
- Secure production credential delivery remains pending.
- Secure Boot and audio functionality were not tested.
- Controlled performance benchmarks were not performed.
- Host-side credential deletion is not forensic erasure.
- Retired test disks must not be registered for production.
- Production approval remains pending.

See verification/arch-linux.json for detailed results.


## FreeBSD 14.5 Verification

- Architecture: amd64
- Firmware: BIOS
- CPU: 2 vCPU
- RAM: 2048 MiB
- Virtual disk: 20 GiB
- Independent instances tested: 2
- Documented verification checks: 85/85
- Automated regression tests: 161/161
- Master storage: Approximately 1.59 GiB
- Clone A overlay: Approximately 10.38 MiB
- Clone B overlay: Approximately 10.38 MiB

Verified public-key-only authentication, independent guest identities,
cross-clone SSH key rejection, filesystem separation, persistent data,
restart without seed media, and missing-seed fail-closed behavior.

The corrected master template is freebsd-v2.qcow2.
The original master and retired test disks are excluded from deployment.

Verification was limited to local WSL2 QEMU/KVM.
Production network isolation, Libvirt integration, tenant authorization,
independent out-of-band host-key authentication, and authenticated
production VNC remain unverified.

Production approval remains pending.

See verification/freebsd.json for detailed results.


## Bedrock Linux 0.7.31 Verification

- Debian 12 base converted inside a disposable KVM guest.
- UEFI, 2 vCPU, 4096 MiB RAM and 30 GiB QCOW2.
- Two independent corrected instances and one sanitized-master smoke test.
- Secure SSH provisioning, identity and storage isolation.
- Missing-seed and unsupported-schema fail-closed behavior.
- Template manager validation and instance disk creation.
- Documented verification checks: 55/55.
- Automated regression tests: 185/185.

Production integration and approval remain pending.
See verification/bedrock-linux.json for evidence and limitations.

## Windows 10 Provisioning Verification

Windows 10 Pro 22H2 has successfully completed local provisioning verification.

- Generalized QCOW2 template using Windows Sysprep.
- Automated offline answer-file injection into an independent instance.
- Standard tenant account and graphical login verified.
- Administrator and Guest accounts disabled.
- Firewall profiles enabled.
- Independent firmware variables and disk storage.
- Guest data persistence and master integrity verified.
- Selected setup files audited for residual plaintext credentials.
- Production deployment remains disabled.

Current OS coverage: 10/13 (76.92%).
Automated regression tests: 185/185.
Documented verification checks: 554/554.

Detailed evidence is recorded in `verification/windows-10.json`.

## Windows 11 Pro 25H2 — Verification Checkpoint

- Master image created and integrity verified.
- Automated Windows Sysprep provisioning implemented.
- Secure Boot and TPM 2.0 verified in a real guest.
- VM A: 14/14 verification checks passed.
- VM B: successful boot, login and disk integrity check.
- VM B native and privileged Windows audits completed successfully.
- Automated regression tests: 185/185 passed.
- Fully verified OS coverage: 11/13 (84.62%).
- Windows 11 remains unavailable for production deployment.
- Remaining systems: Windows Server 2022 Desktop and Core.
- Evidence: `verification/windows-11.json`.

- Windows 11 final guest verification: 27/27 passed.

## Phase 10 — OS Catalog Completion Checkpoint

Date: 2026-12-22

Current agreed project scope:

- 11 included operating systems.
- 11 locally verified operating systems.
- Windows Server 2022 Desktop Experience and Core
  are explicitly excluded from the project scope.
- 13 historical catalog identifiers are preserved for
  backward compatibility.
- 272/272 automated regression tests passed.
- 12/12 dedicated catalog metadata tests passed.
- 13/13 dedicated integration adapter tests passed.

The catalog now contains:

- Explicit included/excluded scope metadata.
- OS version and architecture metadata.
- Protected template references and checksums.
- Minimum and recommended resource profiles.
- Proposed disk and network device models.
- Logical frontend logo identifiers.
- Official release-support sources.
- Local access verification metadata.
- Verification dates where supported by evidence.

Use list_public_templates(include_excluded=False)
to retrieve only the 11 included operating systems.

Remaining verification limitations:

- Proposed VirtIO hardware profiles require runtime confirmation.
- Logo identifiers require frontend asset mapping.
- Windows report publication dates are not exact testing dates.
- Some advertised VNC methods still require verification.
- Ubuntu UEFI runtime verification remains pending.
- Bedrock's fixed support deadline is unconfirmed.
- Vendor lifecycle support does not prove guest patch compliance.

Production deployment remains disabled.

## Phase 11 — Acquisition Evidence Review Checkpoint

Date: 2026-12-22

Unified acquisition evidence is recorded in
acquisition_evidence.json for all 11 included operating systems.

Results:

- Five systems have checksum and signature verification evidence.
- Debian and CentOS Stream integrity was revalidated.
- Independent Debian and CentOS signatures remain unconfirmed.
- Bedrock publisher digest matches the recorded teammate evidence.
- The incomplete Ubuntu ISO was quarantined.
- The registered Ubuntu master remains checksum-verified.
- Original Ubuntu master installation-media provenance remains unconfirmed.
- Windows acquisition artifacts and licensing evidence await team handover.
- Original acquisition dates and licensing metadata still require review.

No additional OS images were downloaded or installed.

Automated regression tests: 276/276 passed.
Dedicated acquisition evidence tests: 4/4 passed.

This checkpoint completes the acquisition evidence review.
It does not grant production approval or indicate that all
publisher authenticity and licensing gaps are resolved.

Production deployment remains disabled.

## Phase 12 — Master Template Registration Checkpoint

Date: 2026-12-22

### Registration results

- Included operating systems: 11.
- Physically registered and verified local master images: 8.
- Local registration coverage: 72.73%.
- Total registered master file size: 39.22 GiB.
- Pending teammate artifact handover: 3.
- Dedicated registration script tests: 12/12 passed.
- Automated regression tests: 288/288 passed.

### Registered local master images

| OS | Filename |
|---|---|
| Ubuntu Desktop | ubuntu.qcow2 |
| Debian | debian.qcow2 |
| CentOS Stream | centos-stream.qcow2 |
| Rocky Linux | rocky-linux.qcow2 |
| Fedora | fedora.qcow2 |
| Linux Mint | linux-mint.qcow2 |
| Arch Linux | arch-linux.qcow2 |
| FreeBSD | freebsd.qcow2 |

All eight local masters were registered and verified.
Imported master images remain read-only.
Original source masters were preserved.

### Pending teammate artifacts

- Bedrock Linux
- Windows 10
- Windows 11

These operating systems have independent verification
evidence but their master images have not yet been
registered on this development host through the unified
template registry.

### Reusable registration interface

Registration script:

    provisioning/scripts/register_masters.py

Verify an existing registered master:

    python3 -m provisioning.scripts.register_masters \
        --verify-only --os-id debian

Import masters from an administrator-selected directory:

    python3 -m provisioning.scripts.register_masters \
        --source-dir /path/to/transferred/masters \
        --os-id debian fedora

The source directory must contain the expected QCOW2
filenames. The existing secure importer and registry
perform template validation and registration.

The script rejects excluded operating systems, duplicate
identifiers, missing sources and symbolic image paths.

Preflight validation occurs before new imports. Imports
are sequential and do not constitute an atomic batch
transaction.

### Evidence

- master_registration_results.json
- scripts/register_masters.py
- tests/test_register_masters.py

### Remaining deployment requirements

- Receive and verify the three teammate master images.
- Transfer approved-for-transfer master files separately
  from the GitHub repository.
- Register and verify masters on the actual main server.
- Resolve outstanding acquisition evidence limitations.
- Complete production authorization and team integration.

The eight registered masters are development templates.
Production deployment remains disabled.

Windows Server 2022 Desktop Experience and Core are
explicitly excluded from the agreed project scope.
