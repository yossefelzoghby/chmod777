# Task 5 — consolidated completion candidate

Branch `feature/backend`; base source was the user's final review ZIP, following commit `6bdcc11`. Revision `0004_completion`; production remains blocked. This is a mock independent-development candidate, not an accepted production release. The previous developer run proved 68 pytest tests and the revision-0003 PostgreSQL migration, smoke, concurrency, recovery, review features and backup/restore checks. Those results do not verify revision 0004. New author-side pytest evidence is in `review-author-evidence.md`; run the supplied one-shot PostgreSQL verifier before submission.

| Leader item | Candidate implementation | Remaining integration / verification |
|---|---|---|
| 1 OS | 13 persistent mock catalog entries, minima, TPM/boot and enabled flags, admin toggle | Member 2 confirms actual IDs, versions, images and requirements. |
| 2 Remote | Method-specific tickets, expiry, replay rejection, timestamps/duration/revocation and mock gateway | Member 3 authenticated gateway, real disconnect/idle reconciliation. |
| 3 VM | Validated create/import, stopped resize and expand, queued typed configure, quota reservation and usage events | Real guest provisioning and metrics, isolated provider execution. |
| 4 Container | Local authorized search, shared images, Podman registry/log/scan contracts, validated configuration, ports/volume/network and quota | Real rootless Podman, actual image size/scanning/port allocation, protected secret injection. |
| 5 DB | Four migrations, resource metadata, remote sessions, reservations, image shares, mock billing fixtures and event sequence | Run new PG upgrade/downgrade/reapply and backup drill; Member 4 owns actual ledger schema. |
| 6 Security | Worker credential denial grants, audit/404 events, rate retention, injectable verified reset delivery contract, fail-closed startup | PG ACL verification for new revision; actual verified delivery, trust proxy, deployment identity and retention schedule. |
| 7 Quotas | Mock host provider, confirmed canceled/failed allocation release, queued resize reservation with rollback, image and volume accounting | Actual host capacity and storage reconciliation; historical conservative allocations require provider reconciliation. |
| 8 Billing | Wallet/pricing/credits/estimates/history/posted synthetic debit summary, notifications and private ordered ACK handoff | Member 4 actual ledger, initial-credit policy, charging, pricing granularity, cursors, debit/arrears/stop policy and authenticated consumer. Mock debit fixture does not calculate charges. |
| 9 Admin | Per-user/global transactions, wallet/spending, pricing, capacity, template enable, cleanup status and failures | Physical resource cleanup/retention and actual financial/provider results. |
| 10 Contracts | Generated OpenAPI, request schemas, typed job context, provider registry/log methods, usage sequence and error/permissions docs | Reviewed shared field names, real adapter authentication, response schemas and remote transport/reconciliation. |
| 11 Testing | Original scenarios plus completion regression tests; expanded PG runner | New revision needs actual developer PG run; real infrastructure not exercised. |

Do not merge to development directly. No claim that every production requirement is implemented. Independent acceptance remains with leader after verification; the mock catalog and billing assumptions must be reviewed with their owners. See detailed traceability and contracts.
