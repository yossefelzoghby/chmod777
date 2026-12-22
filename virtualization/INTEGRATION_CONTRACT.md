# Task 1 — Virtualization Integration Contract

Version: 2.0-draft

Status: Real worker implemented; production integration pending.

## 1. Provider Interface

Development provider:

```python
from virtualization.vm_manager import VMManager
```

Real provider:

```python
from virtualization.real_vm_manager import RealVMManager
```

Shared types:

```python
from virtualization.validators import TrustedContext, VMError
```

The production execution path must use RealVMManager.

Mock records and real records must remain separate.

## 2. Trusted Context

```python
context = TrustedContext(
    actor_id="11111111-1111-4111-8111-111111111111",
    active=True,
    permissions=frozenset(),
    audit_reason="",
)
```

The backend must derive identity and permissions
from authenticated server-side account information.

Never trust browser-provided owner IDs,
permissions or account activation status.

The context provider must revalidate the
requested actor from a trusted account source.

## 3. Real Manager Initialization

```python
manager = RealVMManager(
    db_path=trusted_db_path,
    approved_templates=trusted_template_catalog,
    approved_networks=trusted_network_catalog,
    storage_root=trusted_storage_root,
    context_provider=trusted_account_provider,
)
```

The variables above must come from trusted
service configuration.

The standalone CLI uses synthetic contexts
only for authorized independent testing.

## 4. VM Creation

```python
config = {
    "name": "Ubuntu-VM",
    "os_id": "ubuntu",
    "vcpu": 2,
    "ram_mib": 2048,
    "disk_gib": 30,
    "network_id": "22222222-2222-4222-8222-222222222222",
    "start": False,
    "ssh": True,
    "vnc": True,
}

vm = manager.create_vm(config, context)
```

The optional vm_id field must be a valid UUID.

Owner identity is obtained from TrustedContext.

Firmware, disk and network device details
are resolved from approved profiles.

Arbitrary host paths, XML, QEMU arguments,
host devices and owner overrides are forbidden.

## 5. Management Methods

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

Internal worker-only event methods:

```python
manager.get_pending_events(limit=100)
manager.acknowledge_event(event_id)
```

These methods must not be exposed directly
to public clients.

## 6. Resource Updates

```python
manager.update_vm_resources(
    vm["vm_id"],
    {
        "vcpu": 4,
        "ram_mib": 4096,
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

A VM must be stopped before updating resources.

Disk shrinking is forbidden.

Capacity must be validated before
resource changes and activation.

## 7. States

Supported inventory and observed states include:

- creating
- stopped
- running
- paused
- stopping
- failed
- deleted
- unknown

Unknown is used when actual state
cannot be confirmed.

Pending operations and reconciliation
requirements are represented separately.

A successful requested transition must not
be inferred from an unconfirmed state.

## 8. Authorization

Permission identifiers:

- resource.manage_all
- vm.force_stop
- host.metrics

Cross-owner administrative operations require
resource.manage_all and an audit reason.

Force stop requires vm.force_stop.

Host metrics require host.metrics.

The backend must agree on these permissions
before production integration.

## 9. Error Contract

Worker errors are represented by VMError.

```python
try:
    manager.start_vm(vm["vm_id"], context)

except VMError as error:
    print(error.code)
    print(error.message)
```

Representative error codes:

- INVALID_ID
- INVALID_CONFIG
- INVALID_PROFILE
- INVALID_STATE
- FORBIDDEN
- ACCOUNT_DISABLED
- NOT_FOUND
- NETWORK_FORBIDDEN
- NETWORK_UNAVAILABLE
- TEMPLATE_NOT_APPROVED
- INSUFFICIENT_RESOURCES
- DISK_MISSING
- DISK_SHRINK_FORBIDDEN
- LIBVIRT_UNAVAILABLE
- PROVISIONING_FAILED
- OPERATION_FAILED
- RESIZE_FAILED
- RECOVERY_REQUIRED
- RECONCILIATION_REQUIRED
- METADATA_RECOVERY_REQUIRED

The backend owns HTTP error translation,
request IDs and asynchronous job handling.

Do not return internal stack traces to users.

## 10. Real Usage Event Envelope

The following is an illustrative schema fixture,
not measured execution evidence.

```json
{
  "event_id": "55555555-5555-4555-8555-555555555555",
  "owner_id": "11111111-1111-4111-8111-111111111111",
  "resource_id": "66666666-6666-4666-8666-666666666666",
  "resource_type": "vm",
  "event_type": "started",
  "occurred_at": "2026-12-21T12:00:00+00:00",
  "state_before": "stopped",
  "state_after": "running",
  "allocation": {
    "vcpu": 2,
    "ram_mib": 2048,
    "disk_gib": 30
  },
  "source": "virtualization_real",
  "simulated": false,
  "uncertain": false,
  "reconciliation": null,
  "actor_id": "11111111-1111-4111-8111-111111111111",
  "audit_reason": "",
  "source_sequence": 1
}
```

Actual events may include additional
reconciliation information.

## 11. Event Types

Normal operations:

- created
- storage_allocated
- started
- stopped
- restarted
- force_stopped
- paused
- resumed
- allocation_changed
- configuration_changed
- deleted
- storage_released

Observation and recovery:

- lifecycle_observed
- state_observed
- state_reconciled
- usage_checkpoint
- creation_aborted
- creation_recovered
- operation_reconciled
- deletion_reconciled
- deletion_interrupted
- allocation_reconciled
- release_interrupted

Consumers must handle new event types safely.

Unknown events must not trigger
automatic token deductions.

## 12. Usage Checkpoints

Confirmed periodic observations may produce
usage_checkpoint events.

The reconciliation payload contains:

- Observation reason.
- Accumulated observed usage.
- Interval start.
- Interval end.
- Observed running seconds.
- Observed paused seconds.

Illustrative interval:

```json
{
  "from": "2026-12-21T12:00:00+00:00",
  "to": "2026-12-21T12:00:05+00:00",
  "running_seconds": 5.0,
  "paused_seconds": 0.0
}
```

The interval must not be treated
as measured evidence merely because
it appears in documentation.

Uncertain observation gaps must not
be charged as confidently measured usage.

The billing consumer must avoid double
counting checkpoint usage and lifecycle
allocation transitions.

Final billing interpretation requires
agreement with the billing engineer.

## 13. Event Delivery

Requirements:

- Deduplicate by event_id.
- Persist consumer results before acknowledgment.
- Retry unacknowledged events.
- Preserve uncertainty metadata.
- Do not use simulated records for production usage.
- Do not infer storage release from VM deletion alone.

Source sequence is local to the worker database.

Global source identity and ordering require
integration agreement.

The virtualization engine never deducts tokens.

## 14. Monitoring Contract

VM metrics include:

- vm_id
- timestamp
- state
- simulated
- vcpu_allocated
- ram_allocated_mib
- cpu_usage_percent
- cpu_status
- guest_ram_used_mib
- guest_memory_status
- disk_read_bytes
- disk_write_bytes
- disk_read_operations
- disk_write_operations
- network_rx_bytes
- network_tx_bytes
- uptime_seconds
- uptime_status
- observed_uptime_seconds

CPU percentages depend on counter differences.

Guest memory information depends
on guest support and available data.

Unavailable values are represented by null.

Stale and unavailable data must not
be displayed as observed zero usage.

Host metrics include measured CPU,
RAM, storage, uptime and domain counts.

Host counts cover the relevant Libvirt inventory.

## 15. OS Provisioning Integration

Member 2 provides:

- Trusted image catalog.
- Approved image checksums.
- Firmware requirements.
- Device compatibility.
- Provisioning policy.
- Unique guest credentials and identity.

Task 1 retains the final validation
of allowed hypervisor resources.

Synthetic laboratory templates do not
replace the production OS catalog.

## 16. Networking Integration

Member 3 provides:

- Trusted network inventory.
- Tenant network ownership.
- Firewall enforcement.
- Packet isolation.
- SSH gateway.
- VNC gateway.
- Authorized remote sessions.

Task 1 resolves approved network references
and rejects unauthorized attachments.

Actual firewall isolation must be
verified on the authorized lab host.

## 17. Billing Integration

Member 4 consumes durable usage events.

Task 1 supplies observed allocation,
runtime and storage lifecycle facts.

Task 1 does not manage wallet balances,
token prices or token deductions.

## 18. Backend Integration

Member 5 provides:

- Authenticated account context.
- Account revocation and permission checks.
- Job orchestration.
- Tenant quotas.
- Admission policy.
- Shared host resource coordination.
- Safe response envelopes.

The current worker operations are synchronous.

The backend must coordinate all resource
providers before production deployment.

## 19. Frontend Integration

Member 6 receives authorized API responses
from the backend.

The frontend must distinguish:

- Requested operations.
- Confirmed VM state.
- Pending operations.
- Recovery-required states.
- Unavailable metrics.

The frontend must never connect directly
to Libvirt or the internal worker database.

## 20. Current Status

Real provider implementation exists.

Cross-module interoperability and production
deployment have not yet been verified.