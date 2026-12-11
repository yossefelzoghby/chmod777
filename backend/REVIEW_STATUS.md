# Member 5 — independent review candidate

Branch: `feature/backend`, target `development`. Do not merge your own PR. No production deployment or integration claim.

## Evidence and scope

- Local author-side run: 39 pytest cases passed using SQLite and mock providers. See `test-evidence.txt` for the historical and new evidence. The final Windows verification command reruns the entire suite.
- Developer's Windows logs before the final batch: 32 pytest cases passed; PostgreSQL 18.6 migrated to `2c9dc95b4cdf`; restricted roles and three negative grant checks passed; smoke, concurrent reservations/duplicate job locking, and backup/restore passed. These are baseline observations, not results of the final batch.
- `python -m backend.tests.final_verification` reruns pip check, pytest, PostgreSQL identity/revision checks, smoke, concurrency, injected transaction interruption, and backup/restore. This writes `backend/final-local-evidence.md` only on complete success. Use only the local synthetic `chmod777_dev` database, no running API or workers. Synthetic users and history remain; the backup drill removes its own temporary dump/database. Passwords are prompted once and kept only in memory. If any check fails, stop and inspect; do not blindly retry if unfinished jobs remain.
- No migration changes in the final batch. The existing schema is a shared resource inventory, not separate tables for every suggested entity. `database/local-dev-grants.sql` records the tested baseline grants for reproduction; do not rerun unless setting up a fresh dedicated development DB. Worker reads whole user rows and has a restricted last_login update grant for row locking; narrowing this further is still required.

## Implemented with real DB foundation / mock compute

Authentication, Argon2id, strict role inputs, secure opaque sessions, CSRF, origin validation, idle/absolute session timeout, heartbeat and non-billed duration; admin normal-user management, TOTP reauthentication, known-target audit, quota update, explicit soft delete; scoped VM/container/image/Dockerfile/job APIs; mock providers and persistent transactional job/usage events; concurrent quota and idempotency checks; limited retry of system stop; backup/restore and permission checks. Final batch adds bounded requests, offline admin MFA recovery with proof of new factor, offline admin-authorized one-use ordinary-user reset, test-only admin reset delivery endpoint, staged mock cleanup after confirmed soft deletion, and versioned billing event serialization. The cleanup preserves user-authored Dockerfiles/history; does not erase disks or customer files. No Docker daemon in this backend.

## Operator security procedures (private local terminal only)

Use the documented protected `DATABASE_URL` (dedicated migration/operator account) and existing `MFA_ENCRYPTION_KEY` for `python -m backend.admin.recovery` and `python -m backend.admin.reset_user`. For recovery, verify identity and incident approval out of band; the recovered account is the audit FK, and reason explicitly marks offline operator action (not proof the old admin authenticated). Proof of new TOTP is required; wait a new interval before logging in. Keep key stable across all admins. Reset tool requires active admin password and fresh TOTP, a verified active ordinary user, and private delivery of a single-use token with 15-minute expiration. Never paste tokens, keys, passwords or authenticator secrets into chat/logs. The development public reset request has no live mail transport, and the admin reset API returns 503 without its test delivery sink. A real verified delivery adapter and identity-proofing policy remain required. These tools are not a replacement for an approved production recovery policy.

## Integration gates / explicit blockers

| Task area | Remaining gate |
|---|---|
| Production control plane | Separate trusted worker transport, independent worker principal, real startup configuration, reverse proxy/TLS/WSS, protected secrets, production role/permission policy. Production startup deliberately rejects candidate. |
| Identity | Real delivery, invitation workflow, operator recovery policy, persistent role/permission catalog if agreed, complete audit actor/target coverage, trusted proxy rate limiting and retention/pruning. |
| Resource ownership | Real catalog and host-capacity policy, image storage accounting, guest-auth and build isolation, scope-reviewed admin resource management. |
| Runtime | Member 1 QEMU/libvirt, provisioning, Member 3 networking and gateway, Member 4 rootless Podman adapters. Confirm typed methods, provider errors, actual operation confirmation, durable leases, timeouts, restart reconciliation, remote ticket consumption/disconnect. No real VM or container was created by these tests. |
| Admin lifecycle | Real cleanup/retention/anonymization approvals, verified disk release, gateway disconnect, alerts and remediation after stop failure. Mock cleanup is not physical deletion. |
| Billing | Member 4 owns real fixed-precision ledger, wallet, pricing, estimates, admin adjustments, atomic balance reservation, duplicate event consumption, cursor transactions, arrears and storage charges. Proposed event serializer/schema supplied; no second billing engine. |
| API contracts | Review names/payloads with frontend/providers; missing real catalog admin toggles, billing estimates/adjustments, host metrics, console/gateway, and other provider-dependent operations. |
| Release | Run restricted integration suite on dedicated Ubuntu host after team contracts and instructor Podman approval, confirm actual results, review PR. |

The independent mock implementation is a review candidate, not full Task 5 Definition of Done. Do not bypass the production startup guard or security controls to make a demo pass.
