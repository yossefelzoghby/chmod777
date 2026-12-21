# Task 1 — Authorized Host Installation and User Manual

## 1. Host Requirements

Use a dedicated authorized Ubuntu x86-64 Linux host.

Required:

- Hardware-assisted virtualization.
- Accessible /dev/kvm.
- QEMU/KVM.
- Libvirt.
- qemu-img.
- OVMF.
- swtpm.
- Python 3.
- cgroups v2.
- Enforcing AppArmor.
- Sufficient RAM, CPU and storage.

Nested virtualization must not be assumed available.

The final host network configuration must be
coordinated with the networking engineer.

Do not run laboratory scripts on an existing
production hypervisor.

## 2. Host Installation

From a trusted repository checkout readable by
the dedicated worker account:

```bash
sudo bash scripts/virtualization_host_setup.sh
```

Check prerequisites:

```bash
sudo bash scripts/virtualization_host_check.sh
```

Expected prerequisites:

- Ubuntu detected.
- KVM device accessible.
- Libvirt available.
- Worker permissions available.
- Required tools installed.
- AppArmor enabled.
- Protected storage available.

Retain the actual output privately.

Installed package versions are recorded by the setup script.

Exact tested version pins must be finalized after
successful host acceptance.

## 3. Protected Storage

Storage root:

    /var/lib/libvirt/images/chmod777

Directories:

    templates/
    instances/
    runtime/

Templates contain approved read-only base images.

Instances contain tenant-specific writable VM resources.

Runtime contains inventory, event records, locks,
settings and private laboratory credentials.

Do not manually change ownership or permissions
to bypass Libvirt confinement.

Do not grant tenant access to these directories.

## 4. Prepare Linux Test Image

Use an authorized bootable Ubuntu QCOW2 image
with independently verified SHA-256.

The image must support BIOS, Virtio, DHCP,
OpenSSH and Python 3.

Install image preparation tools:

```bash
sudo apt-get update
sudo apt-get install -y libguestfs-tools openssh-client python3-pytest
```

Prepare a disposable guest image:

```bash
sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_image.sh \
    /authorized/ubuntu.qcow2 VERIFIED_SHA256
```

Replace the path and checksum with actual approved values.

The script creates a temporary image and laboratory
SSH credentials.

Execute the exact preparation command printed
by the image preparation script.

Alternatively, an already prepared trusted image
can be installed using:

```bash
sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_prepare.sh \
    /authorized/prepared.qcow2 VERIFIED_SHA256 \
    /authorized/lab_private_key \
    /authorized/lab_known_hosts \
    labvm
```

The known_hosts file must contain the verified
host key under alias chmod777-lab-guest.

Disposable shared template host keys are permitted
only for these synthetic laboratory guests.

They must not be reused in production.

The preparation script creates two local
test networks:

- chmod777-lab
- chmod777-lab-b

The script checks for conflicting networks and routes.

It refuses to replace existing laboratory data.

## 5. Configure Operator Commands

Execute the following in Bash from the repository root:

```bash
SETTINGS=/var/lib/libvirt/images/chmod777/runtime/lab_settings.json

vm() {
    sudo -u chmod777-vm /usr/bin/python3 \
        -m virtualization.standalone_real_demo \
        --settings "$SETTINGS" "$@"
}
```

This function is available in the current shell.

Every command must be executed only by an
authorized local laboratory operator.

## 6. Health Check

```bash
vm health
vm host-metrics
```

A readiness result means host prerequisites
appear available.

It is not proof of guest boot.

## 7. Create Two Linux VMs

```bash
vm --tenant a create
vm --tenant b create
```

Record each returned VM UUID.

Replace the placeholders below with
the returned UUID values:

```bash
VM_A=REPLACE_WITH_VM_A_UUID
VM_B=REPLACE_WITH_VM_B_UUID
```

Start both virtual machines:

```bash
vm --tenant a start --vm-id "$VM_A"
vm --tenant b start --vm-id "$VM_B"
```

Check actual domain state:

```bash
vm --tenant a status --vm-id "$VM_A"
vm --tenant b status --vm-id "$VM_B"
```

A running domain still requires guest-level
boot and connectivity verification.

## 8. VM Inspection and Monitoring

```bash
vm --tenant a list
vm --tenant a details --vm-id "$VM_A"
vm --tenant a metrics --vm-id "$VM_A" --samples 3 --interval 1
vm host-metrics
```

CPU utilization requires multiple observed samples.

The first sample may be unavailable.

Unavailable and stale values must never
be interpreted as zero.

## 9. Lifecycle Operations

Pause:

```bash
vm --tenant a pause --vm-id "$VM_A"
```

Resume:

```bash
vm --tenant a resume --vm-id "$VM_A"
```

Restart:

```bash
vm --tenant a restart --vm-id "$VM_A"
```

Graceful shutdown:

```bash
vm --tenant a shutdown --vm-id "$VM_A"
```

Force stop is a separate authorized operation.

Only use it after inspecting actual state
and any pending recovery:

```bash
vm --tenant a force-stop --vm-id "$VM_A" --confirm
```

Force stop can cause guest data loss.

## 10. Update CPU, RAM and Disk

The VM must first be stopped.

Example:

```bash
vm --tenant a update --vm-id "$VM_A" \
    --vcpu 4 \
    --ram-mib 4096 \
    --disk-gib 40 \
    --confirm
```

Resource changes remain subject to
actual capacity validation.

Disk shrinking is not supported.

Expanding a QCOW2 virtual disk does not
automatically expand the guest filesystem.

## 11. Storage Retention and Release

Delete a stopped VM while retaining storage:

```bash
vm --tenant a delete --vm-id "$VM_A" \
    --retain-disk --confirm
```

Release retained storage explicitly:

```bash
vm --tenant a release-storage --vm-id "$VM_A" --confirm
```

This operation removes the retained VM storage.

Never execute it against data that must be preserved.

Storage release must be confirmed by the
worker and physical storage checks.

## 12. Lifecycle Worker Service

Install the supervised worker:

```bash
sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_worker_service.sh
```

The script installs Task 1 code into:

    /opt/chmod777-virtualization

Inspect the service:

```bash
sudo systemctl status chmod777-virtualization.service
```

Inspect recent observations:

```bash
sudo journalctl -u chmod777-virtualization.service -n 100 --no-pager
```

After changing worker source or approved templates,
reinstall or restart the appropriate worker service.

The production authentication provider is
not part of this laboratory service.

## 13. Real Acceptance Tests

Do not run destructive tests against handover
or production VM resources.

Stop the laboratory listener before acceptance:

```bash
sudo systemctl stop chmod777-virtualization.service
```

If the service has not been installed,
proceed without the stop command.

Execute:

```bash
sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_acceptance.sh
```

Review the private evidence directory printed
by the script.

Inspect all failures and skips.

Restore the listener service after testing,
if previously installed:

```bash
sudo systemctl start chmod777-virtualization.service
```

## 14. FreeBSD and Windows 11

Use approved, bootable and authorized images.

The FreeBSD image must support the configured
Virtio devices and selected firmware.

The Windows image must be authorized and
compatible with UEFI, Secure Boot and TPM 2.0.

Stop the worker and suspend other management
operations before importing templates.

FreeBSD example:

```bash
sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_add_template.sh \
    freebsd /authorized/freebsd.qcow2 VERIFIED_SHA256 bios
```

Windows example:

```bash
sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_add_template.sh \
    windows-11 /authorized/windows11.qcow2 VERIFIED_SHA256 uefi
```

Use the actual minimum allocation printed
during template import.

Example FreeBSD configuration:

```bash
vm --tenant a create \
    --os-id freebsd \
    --name FreeBSD-Test \
    --vcpu 2 \
    --ram-mib 2048 \
    --disk-gib 30 \
    --no-ssh
```

Example Windows configuration:

```bash
vm --tenant a create \
    --os-id windows-11 \
    --name Windows11-Test \
    --vcpu 2 \
    --ram-mib 4096 \
    --disk-gib 64 \
    --no-ssh
```

Increase disk allocation if required by
the approved image profile.

Start each test VM separately if the host
cannot safely accommodate simultaneous guests.

Verify actual guest boot through an
authorized local console.

For Windows, verify from the guest:

- UEFI boot.
- Secure Boot.
- TPM 2.0.
- Guest storage availability.
- Successful restart.

A valid domain configuration is not
proof of successful guest boot.

## 15. Local VNC Verification

VNC must remain bound to a protected
local endpoint.

An authorized operator can inspect the
actual display using:

```bash
sudo virsh -c qemu:///system vncdisplay "vm-$VM_A"
```

Use an authorized local console client.

Never expose an unauthenticated VNC port
to the public network.

Production remote console authorization
belongs to the networking module.

## 16. Failure Recovery

Run diagnostic checks:

```bash
sudo bash scripts/virtualization_host_recovery.sh
```

Then reconcile:

```bash
vm reconcile
```

Review:

- Unfinished operations.
- Missing or inconsistent VM metadata.
- Unexpected domain states.
- Missing storage.
- Orphaned disks.
- Unconfirmed storage releases.
- Pending firmware cleanup.
- Quarantined lifecycle observations.

Do not manually delete unidentified files.

An orphan or missing path alone is not
proof of legitimate storage release.

Retry operations only after trusted state
and ownership have been verified.

## 17. Host Reboot Recovery Test

Run only on a dedicated authorized host
during a planned maintenance window.

Stop competing laboratory operations.

Configure the probe:

```bash
probe() {
    sudo -u chmod777-vm env AUTHORIZED_KVM_LAB=YES \
        /usr/bin/python3 \
        -m virtualization.host_reboot_probe \
        --settings "$SETTINGS" "$1" --confirm
}
```

Before the separately authorized host reboot:

```bash
probe before
```

Record the actual evidence.

After manually rebooting the authorized host,
repeat host checks and recreate shell variables
and Bash functions as necessary.

```bash
sudo bash scripts/virtualization_host_check.sh
sudo bash scripts/virtualization_host_recovery.sh
probe after
```

Verify guest boot separately through SSH.

After collecting required evidence:

```bash
probe cleanup
```

The probe does not reboot the host automatically.

## 18. Networking Handover

Prepare two persistent disposable Linux VMs
using separate synthetic owners and approved networks.

Provide the networking engineer with:

- Authorized host access.
- Confirmed KVM availability.
- VM identifiers.
- Verified VM state.
- Approved network identifiers.
- Authorized SSH access.
- Protected local VNC access.

Transfer credentials through an approved
secure channel.

Do not claim readiness before host,
guest boot and connectivity verification.

## 19. Evidence

Retain privately:

- Host specifications.
- Installed package versions.
- Terminal output.
- Provisioning measurements.
- Guest boot measurements.
- VM metrics.
- Security verification.
- Recovery results.
- Sanitized screenshots.

Never publish private keys, credentials,
runtime databases or unreviewed logs.