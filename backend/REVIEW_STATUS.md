# Task 5 — latest independent review

Base reviewed commit bdcfc11, branch feature/backend, PR #1 targeting development.
Leader reported 96% independent completion and 96 passing tests for the 0005 submission.
This revision (0006_independent_closeout) addresses the six additional independent gates.
Independent acceptance belongs to the leader after reviewing actual evidence. No direct merge.

| Remaining requirement | Implementation | Verification |
|---|---|---|
| Async VM configuration | PATCH hardware/configure/disk expansion canonical persistent job; rename only synchronous; reservations, owner lock, cross-path idempotency, worker checks, atomic combined rename, usage events worker-only | Regression 9 route/outcome combinations; PostgreSQL concurrent aliases/cancel/provider failure/success |
| Pagination | All seven listed history endpoints bounded offset/limit, deterministic timestamp/ID ordering, tenant authorization; merged credit/debit query; administrator billing pages | >100-record regressions; PostgreSQL tenant and admin histories |
| Automatic expiry | Independent 30-second maintenance, auth expiry and remote finalization, retention cleanup, idempotence | No HTTP request required; expiry, durations and artifact cleanup regression |
| Local email | Normal app_factory local loopback SMTP; isolated in-memory mailbox, synthetic recipients, no token logging; failure invalidation | SMTP verification/reset/admin reset, expiration/reuse, failure checks |
| Retention | 30-day deleted-account wait, privileged audited anonymization, preserved IDs/history, admin protection and documented storage limits | Synthetic anonymization repeat, retained references, rejection and administrator audit |
| Contracts and health | Explicit response schemas for every success operation, consistent OpenAPI; read-only admin health, worker-only heartbeat, restricted CLI probe | Runtime validation, OpenAPI schema regression, PostgreSQL ACL and migration/backup drills |

## Evidence
- 0004 developer PostgreSQL 18 evidence remains archived.
- 0005 author PostgreSQL 16.2 evidence remains archived. The subsequent developer
  Windows PostgreSQL 18 verification was reported successful in the submitted
  console transcript and confirmed by the leader. The verifier archives the prior
  generated evidence before replacing it with the successful 0006 target result.
- 0006 author run on 2026-12-21: 117 automated tests passed; complete PostgreSQL
  16.2 verifier including new migration, ACL, concurrency, recovery, local SMTP,
  anonymization, and backup/restore passed. 28 tables including Alembic; 95 API
  paths and 108 operations. See evidence/0006-postgresql16-verification.txt.
  Target Windows PostgreSQL 18 must be rerun for 0006; the supplied verifier writes
  its actual result to final-local-evidence.md. Do not label the author run as PG18.

## Excluded real integration
QEMU/Libvirt, rootless Podman, networking gateway, provisioning template sign-off,
Member 4 billing ledger/metering and frontend integration remain team dependencies,
not independent mock acceptance requirements. External email, legal retention
review, real service identity, TLS deployment and real storage deletion are not
implemented. Production startup guard remains enabled. See REQUIREMENTS_TRACEABILITY.md,
admin/RETENTION_POLICY.md and contracts for detailed code/test mapping.
