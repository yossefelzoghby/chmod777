# Mock worker recovery

- Mock runtime, job and usage-event changes share a database transaction. A process interruption before commit rolls back all of them; the job remains pending for another poll. The test simulates interruption after the mock provider flushes its changes, not an actual host crash.
- SQLAlchemy errors roll back the entire transaction rather than being recorded as provider failures. The worker polling loop retries OperationalError after two seconds without printing connection information.
- A failed system stop (account deactivation) is retried at most three attempts total using durable job-event counts. If attempts are exhausted, the job remains failed, a failure notification is recorded and the resource is not falsely reported stopped. An administrator must investigate and repeat the deactivation action to enqueue another stop if appropriate. No user can cancel a system stop.
- This is a mock-only transaction design. A real QEMU/Podman operation cannot be rolled back by PostgreSQL: external idempotency, durable leases, timeouts, actual runtime reconciliation, retry backoff, and operator alerts are mandatory before production use. Production remains blocked.
- No migration or database permission changes are required for this patch with the existing development grants. PostgreSQL re-verification is still required.

Local test run: `python -m pytest -q backend/tests` — 32 passed (SQLite, mock providers), including four parameterized recovery checks.
