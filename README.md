# chmod777 — Virtualization Engine

Secure Multi-Tenant Private Cloud Management Platform.

## Task 1 — Virtualization Engine

Branch: feature/virtualization

Independent QEMU/KVM and Libvirt virtualization engine.

## Implementation

The project provides:

- Mock virtualization adapter for development tests.
- Separate real Libvirt hypervisor adapter.
- VM lifecycle management.
- QCOW2 storage management.
- BIOS and UEFI domain configuration.
- Windows 11 Secure Boot and TPM 2.0 configuration.
- Host resource management.
- VM monitoring.
- Durable lifecycle events.
- Runtime checkpoints.
- Tenant authorization.
- Failure recovery.
- Standalone operator CLI.
- Ubuntu laboratory setup scripts.
- Real virtualization acceptance tests.

The real engine never silently falls back to mock execution.

## Development Tests

Install development dependencies:

```bash
python -m pip install -r virtualization/requirements-real.txt
```

Execute:

```bash
python -m pytest virtualization/tests -v
```

Mock and unit tests can run on Windows.

Real virtualization acceptance requires an authorized
Ubuntu Linux host with working KVM and Libvirt.

## Authorized Ubuntu Lab

Run from a trusted repository checkout.

```bash
sudo bash scripts/virtualization_host_setup.sh
sudo bash scripts/virtualization_host_check.sh
```

Prepare approved guest images before running acceptance.

See virtualization/HOST_INTEGRATION.md for complete
installation and operational instructions.

## Real Acceptance

```bash
sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_acceptance.sh
```

This command must only be executed against dedicated
authorized test resources.

## Documentation

- [Virtualization Engine](virtualization/README.md)
- [Installation and User Manual](virtualization/HOST_INTEGRATION.md)
- [Integration Contract](virtualization/INTEGRATION_CONTRACT.md)
- [Security Documentation](virtualization/SECURITY.md)
- [Project Report](virtualization/PROJECT_REPORT.md)
- [Test Report](virtualization/TEST_REPORT.md)

## Repository Rules

- Work only on feature/virtualization.
- Do not overwrite other team members' implementation.
- Do not commit VM images, databases, credentials or private logs.
- Do not merge into development without team review.

## Current Status

The real implementation and independent acceptance
procedures are present.

Real guest boot, performance, security confinement,
physical storage accounting and recovery remain
subject to actual Ubuntu laboratory verification.

The host must not be declared ready until the
required verification has succeeded.