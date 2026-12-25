# Task 5 — final independent API handoff (proposed v1)

Base commit 3ef3a43, feature/backend → development PR #1. New migration 0005_final_independent.
This contract is offered for team review; it is **not** a claim that other team members
have already agreed or that live providers are integrated. All mock responses identify
their status, and production remains blocked.

## Frontend (Member 1 / frontend owner)

Base /api/v1. Use HTTPS, same configured Origin, credentials: include.
Login issues the HttpOnly __Host-chmod777_session and readable __Host-chmod777_csrf
cookies. Send X-CSRF-Token with the latter cookie value on authenticated mutations.
All mutations including login/register require the exact Origin. Do not store session
tokens, passwords, enrollment secrets or container environment in localStorage or logs.
Success: data + request_id. Failure: error.code + error.message + request_id.
401 authentication, 403 CSRF/authorization, 404 absent or not owned, 409 conflict,
422 invalid fields, 429 rate limit, 503 adapter unavailable. Handle errors by code
rather than English text; no cross-tenant existence leaks.
Use Idempotency-Key (8–100 safe ASCII characters) on queued creates/actions and credits;
retry the same logical request with same key, different payload returns 409.

Account:
- POST /auth/register: {username,password,email}. Email normalized case-insensitively
  and unique; email optional at API for existing username-only clients, new registration
  form should require it. Never accepts role/status or verified flags.
- POST /auth/login: {username,password,otp?}; admin requires current TOTP. GET /auth/me
  and PATCH /account/profile return id, username, role, status, email, email_verified,
  mfa_enrolled, created_at, last_login. Username remains login identifier; email is recovery.
- PATCH /account/profile: {username? ,email?,password?,otp?}; changing email requires
  current password and fresh OTP for admins. No explicit null email removal. Clears
  verification and older reset tokens. A duplicate address is rejected generically.
- POST /account/email/verification while logged in, with CSRF. 202 accepted (or already
  verified); 503 if no delivery adapter. The real delivery service sends one opaque
  token to the account's current email, not a browser-supplied destination. No public token retrieval.
- POST /account/email/verification/confirm {token} with authenticated session and CSRF;
  proof expires after 900 seconds, is hashed, one-use, and invalidated on email change.
- POST /auth/password-reset {email} OR {username}, not both; always generic 202 even
  for unknown/unverified/inactive accounts. Verified active user only can receive via
  configured delivery service; ordinary email-less recovery remains offline. POST
  /auth/password-reset/confirm {token,new_password} consumes token and revokes sessions.
  Admin password recovery remains operator/out-of-band, not ordinary email reset.
- Admin bootstrap is offline and verifies first authenticator code before activating
  account. For authenticated admin factor rotation: POST /account/mfa/enrollment
  {password,otp}, returns pending secret, digits=6, period_seconds=30, algorithm=SHA1,
  expires_in_seconds=300. Present only in the secure enrollment UI. Confirm with
  POST /account/mfa/enrollment/confirm {password,new_otp} from same session. Success
  revokes all sessions; wait next TOTP interval and log in again. No enroll-as-admin route.
  Sensitive responses are no-store. Actual email delivery is a real deployment dependency.
  Tests use an explicit synthetic sink, development server defaults to no delivery.

Compute:
- GET /os/templates provides canonical provisional 13 IDs and validation minima.
  IDs: freebsd-14, arch-linux, ubuntu-24.04, linux-mint-22, fedora-42, debian-12,
  bedrock-linux, centos-stream-9, rocky-9, windows-10, windows-11,
  windows-server-2022, windows-server-2022-core. Member 2 confirms final mapping.
- VM creation/import: vm-create-v1.schema.json. Queue mutations via POST
  /vms/{id}/configure (vm-update-v1.schema.json, no name for configure) and lifecycle endpoints.
  Legacy PATCH /vms/{id} and /disk/expand only update synthetic metadata; real mutations
  must use worker route. 202 data.id/job_id/resource_id, poll GET /jobs/{id}.
- Resource states: creating, stopped, running, paused, failed, deleting, deleted.
  Job states: pending, running, succeeded, failed, cancelled; only succeeded confirms operation.
- Container: container-create-v1.schema.json; authorized local inventory vs registry
  search, container argv, restricted volumes, ports, net IDs, resource limits.
  environment is write-only. API responses, logs, jobs and billing never expose values
  or the encrypted envelope; never put secrets in commands, Dockerfiles or names.
- SSH/VNC ticket request validates configured method and ownership; same issuing auth
  session required for mock consume; single-use 60s ticket. Mock terminal endpoints
  don't connect to an actual guest. Gateway contract in review-api.md.

## Member 4 — billing compatibility (mock fixtures, not a second ledger)

The leader's initial-credit policy is implemented: 1 CT = 1,000 mCT; 1,000 CT =
1,000,000 mCT. Existing synthetic wallet balances are increased by 900,000 mCT
once at the migration, preserving previous posted credit/debit deltas. This is not
an actual ledger migration; Member 4 owns official initial-credit transaction semantics.

GET /billing/wallet:
```json
{"data":{"mock":true,"balance_milli":1000000,"initial_credit_milli":1000000,
"unit":"mCT","balance_ct":"1000","initial_credit_ct":1000,"mct_per_ct":1000},"request_id":"..."}
```
All balance, transaction and estimate money fields ending _milli are integer mCT.
CT display fields are decimal strings, never floating-point ledger fields.
GET /billing/pricing returns plans per resource_type with pricing_version and
rates_by_state. Legacy rate_milli is the flat compatibility fixture only.
POST /billing/estimate (no charge, not a reservation):
```json
{"resource_type":"vm","state":"running","duration_seconds":1800,
"allocation":{"vcpu":2,"ram_mib":2048,"disk_gib":20},
"pricing_version":"mock-allocation-v1:vm:1"}
```
Response with default synthetic rates (only an example):
```json
{"data":{"mock":true,"billable":false,"resource_type":"vm","state":"running",
"duration_seconds":1800,"hours":0.5,"allocation":{"vcpu":2.0,"ram_mib":2048,"disk_gib":20},
"estimated_milli":1350,"estimated_ct":"1.35","unit":"mCT",
"pricing_version":"mock-allocation-v1:vm:1","applicable_rates":{"cpu_milli_per_vcpu_hour":1000,
"ram_milli_per_gib_hour":250,"storage_milli_per_gib_hour":10},
"hourly_milli":"2700","rounding":"ceil_to_mCT_once","pricing_mode":"allocation_mock"},"request_id":"..."}
```
Use duration_seconds integer from 1 to 2,592,000; alternatively hours (including partial
hours resolving to exact whole seconds). Exactly one duration. VM vCPU integral,
container fractional CPU supported; RAM in MiB, disk in GiB (include managed volume
allocation in total). Image quote allocation CPU/RAM=0. State running uses CPU+RAM+disk,
paused RAM+disk, stopped disk; these are explicitly provisional rates and state rules.
Quote using Decimal and round **once** upwards to whole mCT. A stale pricing_version
returns 409 pricing_version_changed; refresh pricing and quote. Admin pricing updates
version atomically; no charge is made by calculator. Legacy hour-only request still
returns mocked flat estimate for older clients, not a real allocation quote.

Member 4 must confirm rates, state transitions, rounding policy, pricing version identifiers,
whether paused RAM is charged, storage reservation scope, unit conventions and
frontend field aliases if needed. The adapter's authorize input only contains
resource_type, allocation and operation; no tenant secrets, no computing host commands.
Member 4 owns the real charging, ledger, metering, cursor and enforcement policy.

Usage events: see usage-event-v1.schema.json and events/contract.py. Stable event_id,
owner/resource IDs, allocation, occurred_at, event type, prior/result state, job ID,
source sequence. Private billing consumer ACK only after durable ledger commit;
retry idempotently by event ID, never browser API. Group NOLOGIN; authenticated service
identity and final billing transaction/cursor migrations need team agreement.

## Worker and provider boundaries

- Mock API starts only as chmod777_app; mock worker CLI requires chmod777_worker and
  doesn't need MFA or container decryption key. No public route calls Libvirt, shell,
  Podman socket, arbitrary host files or a real compute adapter. The worker rechecks
  identity, owner, account status, allowed operation, idempotency, quotas, reservations,
  image/network authorization and balance before executing. Runtime mutations are
  worker-only; all hardware resize routes queue the same persistent worker job.
- Container environment is stored as owner/resource-bound Fernet envelope with a
  dedicated persistent container key, not the MFA key. Old configuration is encrypted
  by online migration; idempotency uses keyed HMAC. The mock worker doesn't decrypt.
  Future authorized execution worker can resolve just in time using OperationContext;
  keep decrypted values in memory only, don't log/pass to billing or attach to results.
  Real credential manager, key rotation/versioning, rootless injection and log scrubbing
  remain production integration dependencies. Old pre-migration WAL/backups may retain
  historical plaintext; rotate any real values previously stored and handle old backups
  using restricted retention. **Use synthetic test data only** for this phase.
- Member 2: provision catalog/template IDs, QEMU disks, guest auth, TPM/UEFI.
- Member 3: authenticated network gateway, tenant-scoped network/session IDs, remote
  ticket validation/consumption, activity/disconnect reconciliation and secure transport.
- Member 4: rootless Podman and billing; image refs/shares/volumes/quota, secrets,
  registry, scans, real metrics, charge/event acknowledgements.
- Frontend: account/email/MFA, catalog, resource and job state, errors, CSRF,
  quota/pricing calculator, retry semantics. Use openapi.yaml and JSON schemas.

## Acceptance checklist for the team

- [ ] Frontend confirms email-required UI (API retains legacy compatibility), verified recovery,
  TOTP rotation UI and all request/response field names.
- [ ] Member 4 confirms quote allocation/state pricing policy and billing units;
  replaces mock adapter with agreed module, no duplicate ledger.
- [ ] Members 2/3/4 confirm real provider request/response, authenticated worker/gateway
  identity, reconciliation and errors.
- [ ] Leader reviews evidence, PR and independent development acceptance.
No production guard removal or direct merge is authorized by this document.

0006: bounded history paging; restricted app read-only worker health and worker-only heartbeat writes; app may delete expired ephemeral reset/rate rows only, never audit/billing history; administrator anonymization after retention and local synthetic SMTP. See review-api.md and backend/admin/RETENTION_POLICY.md.
