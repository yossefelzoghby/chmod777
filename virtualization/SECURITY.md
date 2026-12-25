# Task 1 — Virtualization Security

## 1. Trust Boundary

Untrusted components include:

- Tenant requests.
- Browser-provided data.
- Guest operating systems.
- Guest workloads.

Trusted components include:

- Authorized worker process.
- Trusted account provider.
- Approved template catalog.
- Approved network inventory.
- Protected worker database.
- Local hypervisor management interface.

The local synthetic CLI is restricted
to authorized laboratory operators.

Selecting tenant A or B in the CLI is
not production authentication.

## 2. Libvirt Access

The worker uses:

    qemu:///system

Libvirt management privileges are highly sensitive.

Tenants, frontend processes and ordinary
backend application accounts must not
receive direct Libvirt socket access.

The dedicated worker account is:

    chmod777-vm

Only trusted operators may execute worker
management commands.

## 3. Authorization

The worker validates actor identity,
account state and resource ownership.

Authorization must occur before
mutating VM operations.

Administrative cross-owner access requires:

- Explicit resource.manage_all permission.
- Non-empty audit reason.

Force stop requires vm.force_stop.

Host metrics require host.metrics.

Recovery and outbox methods are
internal worker operations.

They are not tenant-facing interfaces.

## 4. Host Confinement

Required host protections:

- KVM device permissions.
- cgroups v2.
- Enforcing AppArmor.
- Restricted worker service account.
- Protected storage.
- Local hypervisor management.

Active managed guest confinement is
checked through Libvirt security labels.

Do not disable confinement to resolve
installation or permission problems.

A host readiness check does not by itself
prove guest confinement.

## 5. Storage Protection

Approved base images must be:

- Trusted.
- Checksum verified.
- Independent QCOW2 images.
- Protected against unauthorized modification.

Writable resources are separated
by owner UUID and VM UUID.

Canonical paths and backing chains
must be validated.

Symlink escapes and unauthorized
disk references must be rejected.

Deleting VM metadata does not automatically
confirm physical storage release.

## 6. Domain Configuration

Only generated and validated domain XML
may be used.

Reject unsupported:

- Raw user-supplied XML.
- QEMU command-line overrides.
- Arbitrary host paths.
- Host device passthrough.
- Host filesystem mounts.
- Unauthorized network interfaces.

Approved firmware and device profiles
control valid guest configurations.

## 7. Firmware and TPM

Applicable guests use individual managed
NVRAM and TPM state.

Windows 11 configuration requires
UEFI, Secure Boot and TPM 2.0.

Actual firmware behavior must be
verified on the host and inside the guest.

Unconfirmed firmware removal requires
authorized operator review.

## 8. Networking

The worker accepts only approved
tenant-owned network mappings.

The synthetic isolated networks are
for independent testing.

Member 3 is responsible for comprehensive
production firewall and packet isolation.

Cross-user connectivity tests must be
performed on actual guest resources.

A limited connectivity probe is not
proof of comprehensive network security.

## 9. Console Access

VNC must remain private and local.

Production remote access must use
an authorized gateway.

Never expose an unauthenticated
VNC endpoint publicly.

SSH credentials must be protected.

Disposable shared laboratory SSH
host keys must not be reused in production.

## 10. Recovery

Ambiguous resources must remain
protected until ownership and actual
hypervisor state are confirmed.

Do not automatically delete unidentified
domains, disks or firmware resources.

Invalid metadata must prevent unsafe
resource allocation.

Uncertain runtime must be recorded
as uncertain rather than invented.

## 11. Security Tests

Automated development checks cover:

- Cross-owner access rejection.
- Invalid resource identifiers.
- Unsafe domain XML.
- Wrong network references.
- Unexpected backing images.
- Unauthorized disk access.
- Public VNC rejection.
- Disabled confinement rejection.
- Conflicting resource requests.
- Invalid metadata.

Real acceptance must separately verify:

- Actual QEMU guest confinement.
- Actual storage permissions.
- Actual domain and disk isolation.
- Actual network attachment restrictions.
- Tenant A and B operation rejection.
- Actual local console endpoints.

## 12. Evidence Handling

Keep private:

- VM credentials.
- SSH private keys.
- Local settings.
- Runtime databases.
- Internal network details.
- Raw recovery logs.
- Sensitive screenshots.

Publish only reviewed and sanitized evidence.

## 13. Known Limitations

Real host security has not yet been
independently demonstrated.

Production authentication integration
is outstanding.

Comprehensive production network isolation
requires Member 3 validation.

Shared resource control across the VM,
container and backend services requires
integration agreement.

No claim of production security certification
is made by this document.