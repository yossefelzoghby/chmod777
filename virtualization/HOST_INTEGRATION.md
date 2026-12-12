# Virtualization Engine — Production Host Integration

## 1. Purpose

This document describes the remaining implementation
and verification required to move from mock development
to actual QEMU/KVM virtualization.

The current mock implementation does not execute
real virtual machines.

## 2. Target Host Requirements

- Dedicated Ubuntu Linux host.
- Supported x86-64 processor.
- Hardware virtualization support.
- Intel VT-x or AMD-V.
- Accessible /dev/kvm.
- Sufficient RAM and SSD capacity.
- cgroups v2.
- Active mandatory access-control confinement.
- Stable private network address.

Exact host specifications must be recorded during
deployment.

## 3. Required Host Components

- QEMU.
- KVM.
- Libvirt.
- qemu-img.
- OVMF.
- swtpm.
- Appropriate guest firmware and drivers.

Package versions must be selected, tested, and recorded
on the actual target host.

No package versions have been verified in the
current Windows mock environment.

## 4. Host Inspection

The proposed host inspection script is located at:

scripts/virtualization_host_check.sh

Run on the authorized Linux host:

    bash scripts/virtualization_host_check.sh

The script performs inspection only.

It does not install packages or configure networking.

## 5. Real Hypervisor Adapter

Implement the production Libvirt connection layer.

Required capabilities:

- Connect to the authorized local Libvirt service.
- Define validated virtual machine domains.
- Start and stop domains.
- Suspend and resume domains.
- Restart domains.
- Query actual domain state.
- Update supported resource allocations.
- Remove authorized domains.
- Retrieve actual runtime metrics.
- Subscribe to lifecycle events.
- Reconcile state after failures.

The current mock adapter must remain available only
for explicitly configured development and testing.

The current adapter does not provide real domain
execution.

## 6. Real Disk Management

Implement actual QCOW2 storage management.

Required controls:

- Approved immutable base images.
- Independent per-VM writable overlays.
- Canonical path validation.
- Symlink escape prevention.
- Backing-chain verification.
- Disk ownership validation.
- Physical storage capacity checks.
- Protected image permissions.
- Safe disk growth.
- Verified storage release.
- Partial failure cleanup.

Guest filesystem expansion is separate from
virtual disk expansion.

## 7. Real OS Integration

Coordinate with Member 2 to obtain verified
operating system templates.

Actual image files must remain outside Git.

The final catalog must mark unavailable or unverified
templates as disabled.

Validate representative Linux, FreeBSD, and Windows
guests and integrate the complete 13-profile catalog.

Windows 11 requires verified compatible firmware,
Secure Boot configuration, TPM 2.0, and independent
per-instance state.

## 8. Network Integration

Coordinate with Member 3.

Required capabilities:

- Approved tenant network assignment.
- Tenant traffic isolation.
- Restricted management-network access.
- Local or protected VNC endpoints.
- Authorized SSH access.
- Authenticated console gateway integration.

Network isolation must be tested using real guest
traffic, not inferred from XML configuration.

## 9. Security Deployment

- Separate the public backend from privileged workers.
- Restrict Libvirt access to authorized VM workers.
- Never expose Libvirt sockets to tenants.
- Never accept arbitrary hypervisor commands.
- Preserve mandatory access-control confinement.
- Keep VM writable resources isolated.
- Prevent unauthorized host device access.
- Audit administrative operations.
- Revalidate account permissions before execution.
- Fail closed when required security controls fail.

## 10. Resource Reservation Integration

Coordinate resource allocation with Members 4 and 5.

The production reservation service must account for:

- VM CPU and RAM allocations.
- Container allocations.
- Host operating system overhead.
- Database and gateway services.
- Physical and logical storage usage.
- Tenant quotas.
- Concurrent operations.
- Billing admission.

Development SQLite serialization must not be treated
as a verified distributed reservation mechanism.

## 11. Production Recovery

The real worker must support:

- Reconciliation of actual Libvirt domain state.
- Detection of missing or orphaned disks.
- Detection of incomplete provisioning operations.
- Recovery of pending lifecycle events.
- Idempotent processing of repeated jobs.
- Safe cleanup of partially created resources.
- Handling of missed lifecycle notifications.
- Identification of uncertain runtime intervals.

Do not invent exact timestamps for transitions
that were not observed.

Do not automatically delete user storage during
account deactivation or billing exhaustion.

External hypervisor operations cannot be rolled back
using a SQLite transaction alone.

## 12. Production Acceptance Checklist

- [ ] Host inventory completed.
- [ ] Hardware virtualization verified.
- [ ] Libvirt access verified.
- [ ] Package versions recorded.
- [ ] Protected storage configured.
- [ ] Real Libvirt adapter implemented.
- [ ] Real QCOW2 manager implemented.
- [ ] Guest provisioning integrated.
- [ ] Linux guest boot verified.
- [ ] FreeBSD guest boot verified.
- [ ] Windows guest boot verified.
- [ ] Windows 11 firmware and TPM verified.
- [ ] Multiple real VMs executed.
- [ ] Tenant network isolation verified.
- [ ] Real SSH and VNC verified.
- [ ] Resource limits verified.
- [ ] Real monitoring verified.
- [ ] Real lifecycle events verified.
- [ ] Worker recovery verified.
- [ ] Host restart recovery verified.
- [ ] Backend integration verified.
- [ ] Billing integration verified.
- [ ] Performance measurements recorded.
- [ ] Final security review completed.

## 13. Current Handover Status

Mock implementation: Completed.

Automated development tests: 123/123 passed.

Measured statement coverage: 100%.

Measured branch coverage: 100%.

Real hypervisor implementation: Pending.

Production integration: Pending.

The current module is suitable for development
review and mock integration preparation, but not
production execution.