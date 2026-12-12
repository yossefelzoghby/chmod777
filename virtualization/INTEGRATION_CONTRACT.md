# Virtualization Engine — Integration Contract

Contract Version: 1.0-draft

Implementation Mode: Mock

Status: Proposed for team integration review.

## 1. Purpose

This document defines the current internal interfaces
provided by the virtualization module.

It describes communication with the backend,
OS provisioning, networking, and billing modules.

This is not a public HTTP API specification.

## 2. Importing the Engine

```python
from virtualization.vm_manager import VMManager
from virtualization.validators import TrustedContext, VMError
```

## 3. Trusted Context

```python
context = TrustedContext(
    actor_id="11111111-1111-4111-8111-111111111111",
    active=True,
    permissions=frozenset(),
    audit_reason="",
)
```

Fields:

| Field | Type | Description |
|---|---|---|
| actor_id | str | Authenticated actor UUID |
| active | bool | Account activation status |
| permissions | frozenset | Trusted permission identifiers |
| audit_reason | str | Reason for authorized administrative access |

The backend or trusted worker must construct this context.

Never populate trusted permissions or account status
directly from browser input.

Queued operations must revalidate current account
status and permissions before execution.

## 4. Engine Initialization

```python
manager = VMManager(
    db_path="storage/virtualization.db",
    mode="mock",
    approved_networks={
        "22222222-2222-4222-8222-222222222222":
        "11111111-1111-4111-8111-111111111111"
    },
)
```

The approved network mapping associates network UUIDs
with trusted owner UUIDs.

This mapping is a development fixture.

Production network resolution must use the networking
module and trusted persistent inventory.

## 5. VM Creation

Method:

```python
create_vm(config, trusted_context)
```

Example:

```python
config = {
    "name": "Ubuntu-VM",
    "os_id": "ubuntu",
    "vcpu": 2,
    "ram_mib": 4096,
    "disk_gib": 30,
    "network_id": "22222222-2222-4222-8222-222222222222",
    "start": False,
    "ssh": True,
    "vnc": True,
}

vm = manager.create_vm(config, context)
```

Supported configuration fields:

| Field | Type | Required |
|---|---|---|
| vm_id | UUID string | Optional |
| name | string | Yes |
| os_id | string | Yes |
| vcpu | integer | Yes |
| ram_mib | integer | Yes |
| disk_gib | integer | Yes |
| network_id | UUID string | Yes |
| start | boolean | Optional |
| ssh | boolean | Optional |
| vnc | boolean | Optional |

Default behavior:

- start: False.
- ssh: True.
- vnc: True.

Owner identity is derived from TrustedContext.

The backend should generate or validate internal resource
identifiers and enforce request idempotency.

## 6. Operating System Identifiers

- freebsd
- arch-linux
- ubuntu
- linux-mint
- fedora
- debian
- bedrock-linux
- centos-stream
- rocky-linux
- windows-10
- windows-11
- windows-server-2022-desktop
- windows-server-2022-core

These identifiers must be aligned with the final
OS provisioning catalog.

## 7. Management Methods

| Method | Arguments |
|---|---|
| create_vm | config, context |
| start_vm | vm_id, context |
| shutdown_vm | vm_id, context |
| force_stop_vm | vm_id, context |
| restart_vm | vm_id, context |
| pause_vm | vm_id, context |
| resume_vm | vm_id, context |
| delete_vm | vm_id, context, retain_disk=False |
| release_storage | vm_id, context |
| list_vms | context |
| get_vm_details | vm_id, context |
| get_vm_status | vm_id, context |
| update_vm_resources | vm_id, config, context |
| get_vm_metrics | vm_id, context |
| get_host_metrics | context |
| health_check | None |

Internal event consumer methods:

```python
get_pending_events(limit=100)
acknowledge_event(event_id)
```

Event consumer methods must remain internal to
authorized worker services.

## 8. VM State Transitions

| Current State | Operation | Next State |
|---|---|---|
| stopped | start | running |
| running | shutdown | stopped |
| running | force_stop | stopped |
| paused | force_stop | stopped |
| running | restart | running |
| running | pause | paused |
| paused | resume | running |
| stopped | delete | deleted |

Unsupported state transitions raise VMError.

Deleted virtual machines cannot be restarted.

Repeated deletion and storage release are handled
without generating duplicate release events.

## 9. Resource Updates

Example:

```python
updated = manager.update_vm_resources(
    vm["vm_id"],
    {
        "vcpu": 4,
        "ram_mib": 8192,
        "disk_gib": 40,
    },
    context,
)
```

Allowed fields:

- name
- vcpu
- ram_mib
- disk_gib

The current engine requires a stopped VM before
configuration changes.

Disk shrinking is prohibited.

## 10. Error Handling

```python
try:
    manager.start_vm(vm["vm_id"], context)

except VMError as error:
    print(error.code)
    print(error.message)
```

Selected error codes:

| Error Code | Description |
|---|---|
| INVALID_ID | Invalid UUID |
| INVALID_CONFIG | Invalid configuration |
| INVALID_NAME | Invalid display name |
| INVALID_OS | Unknown or invalid OS |
| INVALID_PROFILE | Insufficient OS profile resources |
| INVALID_STATE | Unsupported state transition |
| INVALID_DOMAIN | Invalid domain input |
| INVALID_CAPACITY | Invalid host capacity |
| NOT_FOUND | VM does not exist |
| FORBIDDEN | Permission or ownership failure |
| ACCOUNT_DISABLED | Inactive account |
| NETWORK_FORBIDDEN | Unauthorized network |
| INSUFFICIENT_RESOURCES | Capacity exceeded |
| ALREADY_EXISTS | Duplicate VM identifier |
| MAC_CONFLICT | Network identity conflict |
| DISK_MISSING | Storage unavailable |
| DISK_SHRINK_FORBIDDEN | Disk shrinking denied |
| PROTECTED_TEMPLATE | Protected base image operation |
| MOCK_DISABLED | Mock execution prohibited |
| REAL_ENGINE_UNAVAILABLE | Real adapter unavailable |

The backend must translate provider errors into
the approved API error envelope.

The backend owns HTTP status mapping, request IDs,
job orchestration, and API response formatting.

## 11. Permission Identifiers

Current virtualization permission identifiers:

- resource.manage_all
- vm.force_stop
- host.metrics

Cross-tenant administrative access requires
resource.manage_all and a non-empty audit reason.

Force stop requires vm.force_stop.

Host metrics require host.metrics.

Permission names must be agreed with the backend
authorization system before final integration.

## 12. Billing Event Contract

Example simulated event:

```json
{
  "event_id": "33333333-3333-4333-8333-333333333333",
  "owner_id": "11111111-1111-4111-8111-111111111111",
  "resource_id": "44444444-4444-4444-8444-444444444444",
  "resource_type": "vm",
  "event_type": "started",
  "occurred_at": "2026-12-12T20:34:37+00:00",
  "state_before": "stopped",
  "state_after": "running",
  "allocation": {
    "vcpu": 2,
    "ram_mib": 4096,
    "disk_gib": 30
  },
  "source": "virtualization_mock",
  "simulated": true,
  "actor_id": "11111111-1111-4111-8111-111111111111",
  "audit_reason": "",
  "source_sequence": 2
}
```

Supported event types:

- storage_allocated
- started
- stopped
- force_stopped
- restarted
- paused
- resumed
- allocation_changed
- configuration_changed
- deleted
- storage_released

Events must be deduplicated using event_id.

The consumer must acknowledge an event only after
successful durable processing.

Source sequence is local to the development database.

Production source identity and ordering conventions
require integration agreement.

Mock events must not generate production charges.

The virtualization module does not deduct Cloud Tokens.

## 13. Monitoring Contract

Supported information includes:

- VM identifier.
- Current simulated state.
- UTC timestamp.
- CPU allocation.
- RAM allocation.
- Disk allocation.
- Runtime information.
- Host capacity.
- Host resource availability.
- VM state counts.

Actual CPU utilization, guest memory usage,
disk I/O, and network counters are unavailable
in mock mode and return null.

The frontend must not interpret null as zero.

## 14. OS Provisioning Integration

Member 2 is responsible for:

- Trusted OS template catalog.
- Template verification.
- Approved image references.
- Guest initialization.
- Guest authentication configuration.
- Unique guest identities.

The production VM engine must replace mock OS profiles
with verified provisioning information.

Guest passwords and private credentials must not
be added to VM lifecycle events.

## 15. Networking Integration

Member 3 is responsible for:

- Tenant network creation.
- Network assignment validation.
- Firewall policies.
- Network isolation.
- SSH and VNC gateways.
- Remote session authorization.

The current mock engine validates ownership using
an approved network mapping.

The XML preview configures VNC loopback listening.

This is not proof of actual network isolation.

## 16. Backend Integration Requirements

Member 5 must provide:

- Verified authenticated actor context.
- Account and permission revalidation.
- Persistent job management.
- Shared resource reservation.
- Tenant quota enforcement.
- Billing admission checks.
- Production persistence integration.
- API error translation.
- Restricted internal worker access.

The current VMManager methods are synchronous.

Long operations must be orchestrated through
the backend job system when integrated.

## 17. Outstanding Contract Decisions

Before production integration, agree on:

- Final provider interface and method signatures.
- Account revocation and service-worker authority.
- OS catalog identifier mapping.
- Network inventory references.
- Billing event schema.
- Resource reservation ownership.
- Database ownership and transaction boundaries.
- Production transport and worker permissions.
- Provisioning artifacts and secret handling.
- Real hypervisor error and recovery semantics.

## 18. Final Status

This contract documents the currently implemented
mock interface.

Production interoperability has not yet been verified.