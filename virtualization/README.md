# chmod777 — Virtualization Engine

## 1. Project Overview

chmod777 is a secure multi-tenant private cloud management
platform designed to manage virtual machines, containers,
network resources, user accounts, and virtual cloud billing.

The virtualization module is responsible for virtual machine
management, resource allocation, security validation,
monitoring, runtime tracking, and lifecycle event generation.

## 2. Development Status

Current status: Mock Development Completed and Tested.

The engine currently operates using a simulated hypervisor.

No operating system images or real virtual machines are
required to execute the development environment.

Real QEMU/KVM and Libvirt integration remains pending.

## 3. Implemented Features

### Virtual Machine Management

- Create virtual machines.
- Start virtual machines.
- Gracefully shut down virtual machines in simulation.
- Force stop virtual machines.
- Restart virtual machines.
- Pause and resume virtual machines.
- Delete virtual machines.
- Retain or release virtual storage.
- Rename virtual machines.
- Update CPU, RAM, and disk allocations.
- Retrieve VM details and status.

### Resource Management

- CPU allocation validation.
- Memory allocation validation.
- Storage allocation validation.
- Host resource reservation.
- Resource capacity enforcement.
- Concurrent request serialization.
- Resource release after VM deletion.

### Security

- UUID-based resource identification.
- Trusted actor context.
- Tenant ownership validation.
- Administrative permission checks.
- Administrative audit reasons.
- Disabled account rejection.
- Cross-tenant access prevention.
- Approved network validation.
- Host path and arbitrary XML rejection.
- Disk ownership validation.
- Protected base image policy.
- Production mock-mode rejection.

### Monitoring

- VM state monitoring.
- Allocated CPU and RAM reporting.
- Allocated disk reporting.
- Host capacity reporting.
- Running, stopped, and paused VM counts.
- Explicit unavailable metrics.

Actual hypervisor utilization metrics are not fabricated.

### Runtime Tracking

- Current running interval.
- Accumulated running duration.
- Accumulated paused duration.
- Compute reservation duration.
- Runtime preservation during simulated restart.

### Event Management

- Persistent VM lifecycle events.
- Unique event identifiers.
- Event sequence numbers.
- Resource allocation snapshots.
- Event replay.
- Event acknowledgment.
- Atomic database transactions.

## 4. Supported Mock OS Profiles

| Operating System | vCPU | RAM MiB | Disk GiB |
|---|---:|---:|---:|
| FreeBSD | 2 | 2048 | 20 |
| Arch Linux | 2 | 2048 | 20 |
| Ubuntu | 2 | 4096 | 30 |
| Linux Mint | 2 | 4096 | 30 |
| Fedora | 2 | 4096 | 30 |
| Debian | 2 | 2048 | 20 |
| Bedrock Linux | 2 | 4096 | 30 |
| CentOS Stream | 2 | 2048 | 25 |
| Rocky Linux | 2 | 2048 | 25 |
| Windows 10 | 4 | 6144 | 64 |
| Windows 11 | 4 | 8192 | 80 |
| Windows Server 2022 Desktop | 4 | 8192 | 80 |
| Windows Server 2022 Core | 2 | 4096 | 40 |

These values are development fixtures, not verified
vendor minimum requirements.

All 13 configuration profiles were tested using the
mock virtual machine lifecycle.

Actual guest installation and compatibility remain
subject to real host testing.

## 5. Architecture

Backend Control Plane
        |
        v
Virtualization Manager
        |
        +-- Security Validators
        +-- Resource Manager
        +-- Disk Manager
        +-- Domain XML Builder
        +-- Runtime Tracker
        +-- VM Monitor
        +-- Event Store
        |
        v
Mock Hypervisor

The future production architecture will replace the
mock execution layer with a real Libvirt implementation
and coordinate external resource management services.

## 6. Module Structure

virtualization/
    __init__.py
    validators.py
    libvirt_connection.py
    domain_builder.py
    disk_manager.py
    resource_manager.py
    event_store.py
    runtime_tracker.py
    vm_monitor.py
    vm_manager.py
    standalone_demo.py
    README.md
    TEST_REPORT.md
    INTEGRATION_CONTRACT.md
    HOST_INTEGRATION.md
    TEST_RESULTS.txt
    COVERAGE_REPORT.txt
    tests/
        test_virtualization.py
        test_advanced_virtualization.py
        test_edge_cases.py

## 7. Requirements

- Python 3.10 or newer.
- Python Standard Library.
- SQLite through Python's sqlite3 module.

Optional development dependency:

- coverage==7.18.0

The recorded tests were executed using Python 3.14.5
on Microsoft Windows.

No QEMU, KVM, Docker, Podman, ISO images, or real VM
disks are required for mock testing.

## 8. Running the Standalone Demo

Windows CMD:

```cmd
set APP_ENV=development
python -m virtualization.standalone_demo
```

The demo creates a simulated Ubuntu VM and demonstrates
its lifecycle, resource resizing, authorization checks,
monitoring, deletion, and billing event generation.

## 9. Running Automated Tests

```cmd
python -m unittest discover -s virtualization/tests -v
```

## 10. Measuring Code Coverage

```cmd
python -m pip install coverage==7.18.0
python -m coverage erase
python -m coverage run --branch --source=virtualization --omit="*/tests/*,*/standalone_demo.py" -m unittest discover -s virtualization/tests -v
python -m coverage report -m
python -m coverage html
```

## 11. Verified Test Results

| Metric | Result |
|---|---:|
| Original Tests | 28 |
| Advanced Tests | 80 |
| Edge Case Tests | 15 |
| Total Tests | 123 |
| Passed Tests | 123 |
| Failed Tests | 0 |
| Errors | 0 |
| Statement Coverage | 100% |
| Branch Coverage | 100% |
| Covered Statements | 480/480 |
| Covered Branches | 124/124 |
| Recorded Coverage Run | 2.205 seconds |

Coverage applies to the measured implementation.

Eight statements were excluded by the coverage
configuration or default exclusion rules.

Test files and the standalone demo were omitted
from coverage measurement.

Full coverage does not prove the absence of defects.

## 12. Backend Integration

The backend must construct TrustedContext using
verified authentication and authorization information.

Browser-supplied owner IDs and permissions must
never be treated as trusted identity.

VMManager exposes internal management operations.

VMError provides a machine-readable error code
and a human-readable error message.

See INTEGRATION_CONTRACT.md for interface details.

## 13. Billing Integration

The virtualization module generates lifecycle events.

The billing module is responsible for calculating
resource charges, maintaining wallets, and deducting
Cloud Tokens.

All current virtualization events are simulated.

Production billing must reject simulated events.

## 14. Resource Reservation Policy

The development engine conservatively reserves CPU
and memory for every non-deleted VM.

Storage remains allocated until its release
is explicitly recorded.

Paused and stopped states are distinguished.

Shared VM and container reservations, tenant quotas,
and billing admission require final backend integration.

## 15. Production Limitations

The following are not implemented or verified:

- Real Libvirt execution adapter.
- Real QEMU/KVM virtual machine execution.
- Actual QCOW2 overlay management.
- Physical disk path and backing-chain security.
- Real operating system installation.
- Real SSH and VNC connections.
- Actual tenant network packet isolation.
- Real hypervisor monitoring.
- Libvirt lifecycle event subscriptions.
- Hypervisor crash reconciliation.
- Final PostgreSQL and backend integration.
- Production-grade distributed resource reservations.

SQLite is used for independent mock development.

The current implementation must not be represented
as a production-ready hypervisor.

See HOST_INTEGRATION.md for the remaining work.

## 16. Repository Workflow

Feature branch: feature/virtualization

Integration branch: development

Stable branch: main

Do not commit operating system images, QCOW2 disks,
credentials, runtime databases, private keys, or
generated Python cache files.

All integration changes require reviewed pull requests.

## 17. Final Development Assessment

The mock virtualization implementation successfully
completed 123 automated tests with 100% measured
statement and branch coverage.

The module is ready for code review and mock-stage
integration preparation.

Final production acceptance requires implementation
and verification on an authorized Linux KVM host.