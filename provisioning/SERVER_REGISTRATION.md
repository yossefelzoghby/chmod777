
# CHMOD777 — Server Template Registration Guide

## 1. Purpose

This guide describes the transfer and registration of verified
operating system master images on the dedicated application host.

The images are stored outside GitHub.

Registration enables development provisioning only.
It does not grant production deployment approval.

## 2. Required Master Images

| Operating System | Destination Filename |
|---|---|
| Ubuntu Desktop | ubuntu.qcow2 |
| Debian 13 | debian.qcow2 |
| CentOS Stream 10 | centos-stream.qcow2 |
| Rocky Linux 9.9 | rocky-linux.qcow2 |
| Fedora 44 | fedora.qcow2 |
| Linux Mint 22.3 | linux-mint.qcow2 |
| Arch Linux | arch-linux.qcow2 |
| FreeBSD | freebsd.qcow2 |
| Bedrock Linux | bedrock-linux.qcow2 |
| Windows 10 | windows-10.qcow2 |
| Windows 11 | windows-11.qcow2 |

Windows 11 is supported for development registration.

Windows Server 2022 Desktop and Core are excluded from
the current active scope.

## 3. Original Master Locations

The following paths are relative to the original developer's
chmod777_storage directory.

| OS | Original Master Path |
|---|---|
| Ubuntu | desktop_testing/ubuntu-desktop-master.qcow2 |
| Debian | debian_testing/templates/debian.qcow2 |
| CentOS | centos_testing/templates/centos-stream.qcow2 |
| Rocky | rocky_testing/templates/rocky-linux.qcow2 |
| Fedora | fedora_testing/templates/fedora.qcow2 |
| Linux Mint | mint_testing/templates/linux-mint.qcow2 |
| Arch Linux | arch_testing/templates/arch-linux.qcow2 |
| FreeBSD | freebsd_testing/templates/freebsd-v2.qcow2 |

Bedrock Linux, Windows 10 and Windows 11 masters must be supplied by
the developer responsible for their preparation.

The eight located master images occupy approximately
39.22 GiB in total.

## 4. Transfer Requirements

Transfer only the verified master QCOW2 files.

Do not transfer:

- Test instance overlays.
- Temporary SSH keys.
- Cloud-init seed images.
- Test passwords.
- Test VM configurations.
- Temporary NVRAM files.
- Unnecessary installation ISOs.
- Existing host-specific registry entries.

Registry entries must be regenerated on the destination host.

Use an authorized transfer method such as secure file transfer
or a trusted external storage device.

Preserve all original source masters.

## 5. Prepare the Destination Host

Use the authorized provisioning service account.

Do not run the provisioning commands using sudo unless
the host administrator has explicitly designed that workflow.

Ensure the updated provisioning source code is available.

From the repository root, check the environment:

```bash
python3 --version
qemu-img --version
command -v cloud-localds
df -h "$HOME"
```

Create a private incoming directory:

```bash
mkdir -p "$HOME/chmod777_incoming"
chmod 700 "$HOME/chmod777_incoming"
```

Place the transferred images in this directory using
the filenames specified in Section 2.

Ensure sufficient storage exists for both incoming files
and their securely imported copies.

## 6. Secure Template Registration

Run the following from the repository root on the
destination host, using the authorized provisioning account.

```bash
(
    set -euo pipefail
    umask 077

    python3 - <<'PY'
from pathlib import Path

from provisioning.catalog_manager import get_template
from provisioning.template_importer import import_template
from provisioning.template_registry import load_registered_template
from provisioning.template_manager import TEMPLATES_DIR

incoming = Path.home() / "chmod777_incoming"

systems = [
    "ubuntu",
    "debian",
    "centos-stream",
    "rocky-linux",
    "fedora",
    "linux-mint",
    "arch-linux",
    "freebsd",
    "bedrock-linux",
    "windows-10",
    "windows-11"
]

registered = []
missing = []

for os_id in systems:

    print(f"\n===== {os_id.upper()} =====", flush=True)

    template = get_template(os_id)

    assert template["verification_status"] == "locally_verified"
    assert template["available"] is False
    assert template["approved_for_deployment"] is False

    source = incoming / f"{os_id}.qcow2"

    destination = Path(TEMPLATES_DIR) / f"{os_id}.qcow2"

    if destination.exists() or destination.is_symlink():

        load_registered_template(os_id)

        registered.append(os_id)

        print("PASS: Existing registered master verified")

        continue

    if not source.is_file():

        missing.append(os_id)

        print("PENDING: Master image not supplied")

        continue

    if source.is_symlink():

        raise ValueError("Symbolic source rejected.")

    import_template(os_id, str(source))

    load_registered_template(os_id)

    registered.append(os_id)

    print("PASS: Master imported and registered")

print("\n===== REGISTRATION SUMMARY =====")

print(f"Registered and verified: {len(registered)}/11")
print("Registered systems:", ", ".join(registered))
print("Missing systems:", ", ".join(missing) or "None")
print("Production deployment remains disabled")

if missing:
    raise SystemExit(2)
PY
)
```

If an existing template fails registry verification,
stop and investigate. Do not overwrite it automatically.

Missing images must be supplied before their registration
can be completed.

## 7. Verify the Destination Installation

```bash
python3 -m provisioning.standalone_demo --catalog
python3 -m provisioning.standalone_demo --verify ubuntu
python3 -m unittest discover -s provisioning/tests
```

A successful registry check confirms the image is registered
and valid for development provisioning.

It does not establish production VM readiness.

Run the standalone preparation demo using a newly generated,
dedicated test SSH public key:

```bash
python3 -m provisioning.standalone_demo \
    --prepare \
    --ssh-public-key /path/to/demo_key.pub
```

The preparation command creates instance artifacts.
It does not start a virtual machine.

The operator must arrange subsequent VM lifecycle testing
and safely retire temporary credentials and artifacts.

## 8. Storage Layout

Default runtime storage:

    ~/chmod777_storage/
        templates/
        template_registry/
        instances/
        cloud_init/
        quarantine/

The incoming directory is separate from runtime storage.

Keep master images read-only.

Do not commit images, registry runtime files, credentials
or instance artifacts to GitHub.

## 9. Current Verification Evidence

- 262 automated regression tests passed.
- 11 locally verified operating system configurations.
- 1 real registered Ubuntu standalone demonstration passed.
- Ubuntu SSH readiness: 12.96 seconds.
- Ubuntu Cloud-init confirmation: 15.85 seconds.
- Ubuntu desktop service confirmation: 16.87 seconds.
- Master checksum unchanged after VM shutdown.

See:

    provisioning/standalone_demo_results.json
    provisioning/INTEGRATION_GUIDE.md
    provisioning/verification/

## 10. Deployment Restrictions

All production availability flags must remain disabled
until the required integration and security reviews
are completed.

The main server still requires validation of:

- Libvirt integration.
- Host service-account permissions.
- Backend tenant authorization.
- Network isolation.
- Authenticated remote console access.
- Credential lifecycle.
- Firmware compatibility.
- Operating system support and licensing.

Windows 10 is a legacy-restricted configuration.

Development registration must not be interpreted as
production approval.


## Windows 11 Host Requirements

Check that the authorized virtualization host has an appropriate
TPM emulator and compatible Secure Boot OVMF firmware.

Windows 11 preparation requires a verified registered master,
independent firmware variables, protected TPM state storage
and trusted credential delivery.

The Windows 11 unified interface has passed mocked integration
tests. Real deployment through this interface remains pending.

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
