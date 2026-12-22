# Task 1 — Virtualization Engine

## Overview

The virtualization engine manages virtual machines using
real QEMU/KVM and Libvirt operations.

Mock execution remains available for automated
development tests.

The real engine does not substitute simulated
hypervisor results for production results.

## Implementation Structure

| Component | Responsibility |
|---|---|
| vm_manager.py | Mock VM manager |
| libvirt_connection.py | Mock hypervisor adapter |
| disk_manager.py | Mock disk manager |
| domain_builder.py | Domain configuration helpers |
| real_vm_manager.py | Real VM management and authorization |
| real_libvirt_connection.py | Actual Libvirt operations |
| real_disk_manager.py | Actual QCOW2 operations |
| real_domain_builder.py | Validated real domain XML |
| real_domain_security.py | Domain security verification |
| real_firmware_manager.py | Firmware and TPM lifecycle |
| real_resource_manager.py | Host capacity and reservations |
| real_monitor.py | Actual host and VM monitoring |
| real_runtime_tracker.py | Observed runtime accounting |
| real_event_store.py | Durable real event outbox |
| lifecycle_listener.py | Libvirt event subscription |
| recovery_manager.py | State reconciliation and recovery |
| host_reboot_probe.py | Host reboot recovery probe |
| standalone_real_demo.py | Authorized operator CLI |
| validators.py | Shared validation and authorization |

## Supported VM Operations

- Creation.
- Domain registration.
- Startup.
- Graceful shutdown.
- Force stop.
- Restart.
- Pause.
- Resume.
- Deletion.
- Storage retention.
- Storage release.
- Listing.
- Inspection.
- Resource updates.
- VM monitoring.
- Host monitoring.

## Resource Management

Default host reservations:

- Two logical CPUs.
- 4096 MiB RAM.
- 10 GiB storage.

Resource availability is evaluated using actual host
measurements and persistent VM allocation records.

The worker serializes mutating operations using
a shared Linux operation lock.

All participating worker processes must use
the same trusted inventory and storage configuration.

## Runtime Events

The engine records confirmed observations,
allocation snapshots and uncertain intervals.

Events are persisted before consumption.

Consumers must deduplicate event IDs.

Token deductions are outside Task 1 scope.

## Security

Ownership and permissions are validated by the worker.

Templates and networks must be approved.

Writable VM storage is separated by tenant and VM UUID.

VNC is restricted to a local endpoint.

AppArmor enforcement must not be disabled.

The local synthetic tenant provider is for
authorized laboratory tests only.

## Independent Scope

Task 1 implements virtualization functionality.

Complete OS catalog integration, production packet
isolation, authentication, billing, container management
and frontend integration belong to other team tasks.

## Documentation

See:

- HOST_INTEGRATION.md
- INTEGRATION_CONTRACT.md
- SECURITY.md
- PROJECT_REPORT.md
- TEST_REPORT.md

## Verification Status

Development regression testing has passed
for the previously recorded Windows test run.

The new CLI unit tests have also passed
in an independent software-only environment.

Real KVM guest execution has not yet been demonstrated.

Implementation status is not equivalent
to production acceptance.