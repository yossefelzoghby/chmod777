# Task 5 — final independent review response

Base: exact archived commit 3ef3a43, branch feature/backend, PR #1 → development.
New revision: 0005_final_independent. Real QEMU/Podman/networking/billing/email
providers are not integrated; production remains disabled. No direct merge.

| Final leader requirement | Independent implementation/evidence | Remaining team dependency |
|---|---|---|
| 1. PostgreSQL | Previous actual PostgreSQL 18 Windows 0004 evidence archived; latest migration, scratch downgrade/reapply, schema, ACL, concurrent reservation, worker recovery, event ACK and restore verified in separate PostgreSQL 16.2 synthetic environment; rerun supplied suite on target Windows PostgreSQL 18 before push. | Target machine rerun and leader review. |
| 2. Billing | 1,000 CT = 1,000,000 mCT initial synthetic wallet; existing balance delta migration; CPU/RAM/disk allocation, seconds/partial hour, state-dependent applicable rates, persistent current version, stale quote rejection, typed response, legacy flat compatibility. No real metering or ledger. | Member 4 confirms actual per-resource rates, paused/stopped policy, rounding, version and ledger contracts. |
| 3. Registration/account | Optional backwards-compatible email, case-normalized unique, confirmation token hashed/expiring/single-use, profile change password/OTP, verified reset only, revocation, offline proof-based bootstrap, authenticated MFA factor rotation with proof and session binding. | Frontend confirms email-required UI and routes; real mail service and operator enrollment deployment. |
| 4. Container secrets | Encrypted write-only environment, dedicated key, owner/resource binding, keyed job fingerprint, migration of old config, no public ciphertext/plaintext, scoped worker resolution, no mock decryption at runtime. | Real secret management/rotation and rootless injection/log scrubbing; historical secret rotation/backup retention. |
| 5. Worker architecture | Existing typed async VM configure preserved; legacy sync synthetic only; API rejects non-mock compute adapters; API/worker launchers enforce separate PostgreSQL identities; mock worker never needs MFA key; production remains blocked. | Authenticated real adapter transport/workers, external job leases/reconciliation, infrastructure sandboxing. |
| 6. Coordination | OpenAPI includes auth/cookie/CSRF/Origin/errors and typed account/quote/wallet/pricing responses; new account/estimate schemas, previous OS/VM/container/remote/event contracts, and final-independent-handoff.md ready for sharing. | Actual team acknowledgment is not claimed. Frontend/member 4 and provider owners must confirm. |

Earlier 11 review areas remain in REQUIREMENTS_TRACEABILITY.md; all prior 82 test
scenarios retained. Old expected initial credit assertions updated to leader's
1,000 CT policy; no test removed. Regression tests cover new security, pricing,
migration and OpenAPI cases. See backend/evidence and final-local-evidence.md for
actual verification. Independent acceptance remains exclusively with the leader.
