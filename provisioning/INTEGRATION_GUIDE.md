
# CHMOD777 — OS Provisioning Integration Guide

## 1. Purpose

The OS provisioning subsystem is responsible for:

- Operating system catalog management.
- Trusted master template verification.
- Secure template importing and registration.
- Independent QCOW2 instance disk creation.
- Guest identity configuration.
- Cloud-init and first-boot configuration.
- Windows automated provisioning.
- Preparation of artifacts for the virtualization engine.

The subsystem does not directly manage production VM lifecycle,
tenant networking, billing, or backend authorization.

## 2. Integration Status

- Catalog configurations: 13
- Locally verified required operating systems: 11
- Deferred operating systems: 2
- Automated regression tests: 262 passed
- Production deployment approval: Disabled
- Integration adapter: Implemented and independently tested

Local verification does not constitute production approval.

## 3. Operating System Identifiers

| OS | Canonical OS ID | Provisioning Method |
|---|---|---|
| Ubuntu Desktop | ubuntu | cloud_init |
| Debian 13 | debian | cloud_init |
| CentOS Stream 10 | centos-stream | cloud_init |
| Rocky Linux 9.9 | rocky-linux | cloud_init |
| Fedora 44 | fedora | cloud_init |
| Linux Mint | linux-mint | linux_firstboot |
| Arch Linux | arch-linux | linux_firstboot |
| FreeBSD | freebsd | freebsd_firstboot |
| Bedrock Linux | bedrock-linux | bedrock_firstboot |
| Windows 10 | windows-10 | windows_sysprep |
| Windows 11 | windows-11 | windows_sysprep |

Backend and frontend components should use these canonical IDs
and the versions reported by the provisioning catalog.

Version-specific identifiers from other subsystems must not
be silently mapped to different operating system versions.

## 4. Deferred Operating Systems

The following configurations remain registered but unavailable:

- windows-server-2022-desktop
- windows-server-2022-core

Windows 11 has completed independent verification and
mock-based unified integration testing.

Windows Server editions are currently excluded from the
active project scope.

## 5. Integration Interface

Import the integration adapter:

```python
from provisioning.integration_adapter import (
    ProvisioningAdapter,
    list_public_templates
)

adapter = ProvisioningAdapter()
```

### Public Catalog

```python
templates = list_public_templates()
```

This provides catalog metadata for presentation by the backend.

The public catalog does not expose master disk paths, instance
disk paths, seed paths, passwords, or private SSH keys.

All templates remain unavailable for production deployment.

### Production Validation

```python
adapter.validate_template("ubuntu")
```

Returns False while production deployment is disabled.

### Development Template Validation

```python
adapter.validate_development_template("ubuntu")
```

Checks whether the master template is registered and passes
the registry validation process.

A successful result does not authorize production deployment.

### Development Instance Preparation

```python
result = adapter.prepare_development_instance(
    vm_id=vm_id,
    os_id=os_id,
    identity_config=identity_config,
    trusted_context=trusted_context,
    credential_sink=credential_sink
)
```

The trusted backend worker must generate the VM identifier,
derive the owner from authenticated server-side context,
and validate the resource allocation before calling this method.

Linux and Unix identity configuration includes a hostname,
username, and validated public SSH key.

Windows provisioning uses the identity fields accepted by
the registered provisioning module and requires a trusted
credential handler.

The credential handler receives:

```python
credential_sink(owner_id, vm_id, password)
```

This callback is a development integration contract.
A production credential storage and delivery mechanism
must be implemented and verified separately.

## 6. Backend Integration — Member 5

The backend is responsible for:

1. Authenticating the requesting user.
2. Validating tenant ownership and authorization.
3. Generating unique VM identifiers.
4. Validating resource quotas and reservations.
5. Scheduling a trusted provisioning job.
6. Calling the provisioning adapter from the trusted worker.
7. Passing prepared artifacts to the virtualization engine.
8. Recording provisioning and deployment status.
9. Handling failures and credential lifecycle securely.

The backend must not accept arbitrary template paths,
expected checksums, owner identifiers, or development-mode
overrides directly from untrusted clients.

Internal artifact paths and credentials must not be exposed
through public API responses or application logs.

The existing backend provider integration requires team review
before production use.

## 7. Virtualization Integration — Member 1

The virtualization engine receives prepared instance artifacts.

Depending on the operating system, these may include:

- Independent QCOW2 instance disk.
- Cloud-init or first-boot seed.
- Firmware configuration.
- Per-instance UEFI NVRAM.
- VM resource configuration.
- Operating system identity.

Windows 10 and Windows 11 use offline answer-file injection into the
instance disk and may not require a separate seed ISO.

The virtualization engine is responsible for:

1. Validating the prepared artifact configuration.
2. Creating the virtual machine definition.
3. Selecting verified and compatible firmware.
4. Providing independent NVRAM where required.
5. Attaching the independent instance disk.
6. Attaching provisioning media when required.
7. Configuring networking through the networking subsystem.
8. Starting and monitoring the virtual machine.
9. Verifying first-boot completion.
10. Handling shutdown, restart and deletion.
11. Coordinating artifact and credential cleanup.

The master template must never be attached as a writable
instance disk.

Ubuntu's requested UEFI configuration requires separate
verification because local template testing did not establish
UEFI compatibility.

## 8. Storage Architecture

VM images are maintained outside the Git repository.

Default storage root:

    ~/chmod777_storage/

Relevant directories:

    templates/
    instances/
    cloud_init/
    template_registry/
    quarantine/

Additional OS-specific runtime directories may be created
by the corresponding provisioning modules.

Master images must be imported and registered before use.

Master image checksums must match the verified catalog.

Test instances, seed images, temporary credentials,
private keys and virtual machine disks must not be
committed to GitHub.

## 9. Security Boundaries

- Master templates remain read-only.
- Instance disks are created independently.
- Template checksums are derived from trusted metadata.
- Deferred operating systems are rejected.
- Production availability remains disabled.
- Windows credentials are passed to a trusted callback,
  rather than returned as a public response.

Provisioning validation does not replace backend authorization.

Production network isolation, authenticated console access,
credential storage, licensing, host permissions and full
Libvirt integration require separate verification.

Runtime artifacts may contain sensitive data and must remain
protected until their lifecycle is safely completed.

## 10. Automated Testing

Run from the repository root:

```bash
python3 -m unittest discover -s provisioning/tests
```

Current verified result:

    Ran 262 tests
    OK

These tests include catalog validation, template registration,
template importing, unified provisioning, artifact generation,
and integration adapter behavior.

Mock-based integration tests do not establish successful
production deployment.

## 11. Remaining Work

### OS Provisioning

- Reusable standalone provisioning demonstration: completed.
- Server-side import and registration of verified masters.
- Real Windows 11 unified-interface boot verification when its master image is supplied.
- Final documentation and branch synchronization.

### Cross-Team Integration

- Backend provider integration.
- Virtualization engine integration.
- Network security integration.
- Frontend catalog integration.
- Production security and deployment approval.

## 12. Git Workflow

Repository branch:

    feature/os-provisioning

Changes are maintained within the provisioning subsystem.

No merge into main, development, or other feature branches
is required for this independent implementation.


## Windows 11 Integration Requirements

Windows 11 requires UEFI, Secure Boot and TPM 2.0.

The virtualization engine must consume the prepared firmware,
NVRAM and TPM state artifacts and configure a compatible
TPM emulator before boot.

Unexpected nonempty TPM state directories require operator
reconciliation rather than automatic recursive deletion.

Windows 11 integration has passed seven mock-based tests.
Real boot through this unified interface remains pending.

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
