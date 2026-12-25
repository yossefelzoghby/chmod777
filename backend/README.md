# chmod777 — Task 5 final independent review response

Branch `feature/backend`; PR target `development`. Mock compute only. No Docker daemon, socket, or privileged runtime fallback. Production startup deliberately fails closed. Never merge your own PR.

## Setup and verification

Python 3.11 recommended, PostgreSQL 18 local synthetic database, existing `chmod777_app`, `chmod777_worker`, `chmod777_migration` and administrative `postgres` roles. Install pinned `backend/requirements-test.txt`; protect the environment variables in `backend/.env.example` (it is not loaded automatically). Do not commit real credentials, runtime databases, recovery keys, or authenticator material. Stop the API, worker and maintenance process before verification.

```powershell
.\.venv\Scripts\python.exe -m backend.security.local_dev_key verify
```

Confirm `YES`, then supply four existing passwords privately. The runner first runs pytest, creates and removes a uniquely named scratch database for PostgreSQL upgrade/downgrade/reapply, verifies existing dev migration revision and an idle queue, backs up synthetic `chmod777_dev` before migration, upgrades it in place to `0006_independent_closeout`, applies `database/review-dev-grants.sql`, checks actual denied credential queries as worker, and runs smoke, concurrency, crash recovery, restore, review-feature, completion, final independent and six closeout scenarios (including local SMTP, large histories and anonymization). It does **not** downgrade or delete the development database, commit, push, or merge. On success it replaces `final-local-evidence.md`; on failure it stops. Synthetic users/history remain. Long image names make a downgrade of populated dev data unsafe, so downgrade is explicitly blocked rather than truncating names. The new migration is online-only (data backfill). Use the scratch drill for destructive rollback checks. Revision 0004 Windows PostgreSQL 18 evidence is archived. Revision 0005 passed the developer's subsequent Windows run (96 tests and PostgreSQL checks per submitted output and leader review); the local runner preserves that prior evidence before writing a new 0006 result. See backend/evidence for separate author PostgreSQL verification; run again on the target Windows PostgreSQL 18 before push.

For an isolated test without PostgreSQL:

```powershell
.\.venv\Scripts\python.exe -m pytest -q backend/tests
```

All 96 prior scenarios are retained, with the legacy synchronous hardware-resize assertions updated to verify queued jobs and worker completion. Added 0006 regressions for all six independent review points. See backend/evidence for actual PostgreSQL and test execution.

## Mock API usage

Development app: set `DATABASE_URL` to a restricted app-role URL, `APP_MODE=development`, `APP_ORIGIN=https://localhost:8443`, a stable Fernet `MFA_ENCRYPTION_KEY` and a separate stable `CONTAINER_SECRET_KEY` in a private terminal. On Windows the development launcher `python -m backend.security.local_dev_key api` supplies the latter via DPAPI storage outside the repository. On other systems set it privately then use `python -m uvicorn backend.main:app_factory --factory --host 127.0.0.1 --port 8000`. Use a reviewed local TLS reverse proxy before browser access; Secure cookies, strict Origin and CSRF are intentional. Worker: set APP_MODE=development and the separate restricted worker-role DATABASE_URL only; `python -m backend.security.local_dev_key worker` or `python -m backend.jobs.worker`. Mock worker requires neither MFA key nor container decryption key. Never run this as the PostgreSQL superuser or expose its DB publicly. Do not disable TLS/authentication for convenience. Offline bootstrap/recovery/reset tools in `backend/admin` require authorized operator procedures, private secret handling and explicit identity verification. `python -m backend.admin.prune_rate_limits` deletes only buckets older than 24 hours using an authorized maintenance connection.

Use `/api/v1/auth/register`, `/auth/login`, and cookie + `X-CSRF-Token` for mutations. For asynchronous creates/actions supply `Idempotency-Key` (8–100 safe characters). Read `GET /jobs/{id}` to confirm success; `202` means queued, not provisioned. OpenAPI in `contracts/openapi.yaml`, input schemas and API response examples in `contracts/review-api.md`. JSON import is `POST /vms/import` with `Content-Type: application/json`; submit file contents as the body, e.g. `curl --data-binary @vm.json` with authenticated cookie, approved Origin, CSRF and idempotency headers. The same schema and validation pipeline is used for form and import; request cap 256 KiB.

## Review changes

- Provisional 13-configuration catalog with persistent enable/disable, required resource minimums, boot/TPM metadata and method allowlist. Actual OS images, version selection and template IDs await Member 2 agreement.
- SSH/VNC/both enforcement, test/mock consume and heartbeat endpoints scoped to the issuing authenticated session, hashed single-use tickets, expiry, start/activity/end, disconnect reason and duration. No actual WSS/guest connection.
- Validated VM hostname, username, guest public SSH key or provider-provisioned account; no plaintext guest passwords. All hardware changes through PATCH, configure and disk expansion use the same persistent job/reservation pipeline and require Idempotency-Key. Name-only PATCH is synchronous; combined name/hardware updates are atomic worker jobs. No shrink. Only successful worker completion changes config and emits usage.
- Authorized local image inventory vs mock DockerHub search, Dockerfile/Containerfile, command argv, encrypted write-only environment variables, port mapping requests, managed volumes, isolated tenant network selection, restart policy, image share/unshare and mock monitoring/scan status. No arbitrary mounts, host network, privileged field or socket; no actual build/registry execution. The mock scanner returns `unknown`, not a claim of security. Use synthetic values only. Protected storage and scoped resolution exist; real secret injection and rootless sandbox policies await Member 4.
- Persistent disk/volume/network/runtime identity, image access and reservations. Image pulls/builds reserve synthetic 2 GiB before work; volume sizes count toward disk allocation. Confirmed failed or canceled unprovisioned VM/container/image creations release reservations; existing or uncertain runtime remains reserved. Resize reserves the maximum of old/new resources until worker completion; cancellation/failure restores the prior allocation. Real actual image size, host capacity, and storage retention must be reconciled with providers.
- Credential column isolation for worker, audit 404 for authenticated denied/nonexistent lookups without revealing existence, periodic maintenance, verified email and configurable local SMTP delivery (test-only dictionary sink in unit tests). Real external mail and durable distributed gateway principal remain integration gates.
- Mock wallet/pricing and credit-adjustment contracts with audited MFA, idempotency, spending summary from explicitly posted synthetic debit fixtures (no automatic charge computation), estimates, notifications, usage history, event ACK/retry. These `mock_*` tables are synthetic fixtures, not a second billing engine. Member 4 owns final wallets, ledger, pricing, usage/cursors, actual metering, atomic reservations and real insufficient-balance stop/arrears policies. Replace fixture adapter and coordinate final migrations before production.
- Admin catalog, billing, infrastructure, cleanup status; all privileged mutations explicitly authorized. Provider contracts and state transitions in `contracts/review-api.md` and integration notes. See `REVIEW_STATUS.md` for the independent verification and real integration boundaries.

### Rate limiting policy and test clock

Login uses a durable fixed UTC-minute window of 10 attempts per client IP, including failed logins; the 11th attempt in that window returns 429. The next minute starts a new bucket. This is not a rolling 60-second limit: traffic can burst across a minute boundary. A stricter rolling policy and trusted reverse-proxy client identity are production hardening considerations. Tests freeze the clock for the threshold and separately exercise minute rollover; the runtime policy and retention are unchanged.

### Mock runtime read permission

The review development grants allow `chmod777_app` to SELECT `mock_runtime_state` solely to confirm absence when cancelling a never-created mock resource. It cannot insert usage events; all hardware mutations and confirmed usage events are worker-only. It must not have INSERT, UPDATE, DELETE or TRUNCATE access to this table. The isolated worker is the runtime writer. The PostgreSQL verifier checks this restriction as well as the existing worker credential-column denials. This is a synthetic development arrangement; real VM configuration must use the queued typed-worker route with authenticated transport and the mock table grant does not authorize any host or hypervisor access.

## Completion revision

`0004_completion` adds typed job payload, optional per-resource source sequence and a mock debit fixture table. The PostgreSQL verifier applies limited grants, creates a NOLOGIN billing consumer group (no credentials or memberships are issued), and tests read-only event/ACK privileges. It also verifies queued resize, cancellation release, container configuration and administrative billing using the limited roles. A randomly generated synthetic admin is disabled after its drill. Revision 0004 passed the actual Windows verification on 2026-12-12; see backend/evidence/0004-developer-postgresql.txt. No automatic charge engine is included.

See `REQUIREMENTS_TRACEABILITY.md` for requirement-by-requirement evidence and outstanding acceptance gates.

## Final independent migration and frontend contracts

- 0005_final_independent adds verified email/account recovery and pending MFA enrollment
  fields, current mock pricing versions, the 1,000 CT initial-credit delta and encrypted
  legacy container environment configurations. A data-bearing downgrade is blocked when
  it would lose security/pricing fields or expose protected configuration. Scratch-only
  downgrade and reapply are verified; never downgrade populated dev/production.
- The Windows local_dev_key launcher creates a DPAPI-protected container key at
  %LOCALAPPDATA%/chmod777/container-secret.dpapi if neither a key nor file exists; the
  key is bound to the Windows user profile and is never printed or committed. Back up
  the key securely and keep it separate from MFA. Do not delete/regenerate it while
  encrypted data exists. Supply an external stable key using CONTAINER_SECRET_KEY
  if your team uses a secret manager. The verifier checks existing envelopes; key
  loss/mismatch stops execution. The launcher is development-only.
- Confirm the environment is synthetic before migration. Old DB backups/WAL may
  contain historical plaintext; rotate any real secrets previously stored, restrict
  old backups and retain/delete according to authorized policy. No real credentials
  should be used in mock commands, Dockerfiles or environment during development.
- See contracts/final-independent-handoff.md and openapi.yaml for proposed registration,
  account recovery, administrator enrollment and versioned allocation quote contracts.
  Email remains optional for backwards compatibility; frontend new signup should
  require it. Local SMTP delivery is enabled in development for reserved example domains; no external delivery. Trusted offline enrollment/recovery remains available.
- Member 4's real billing is not duplicated. Quotes are non-billable with illustrative
  state rates; actual rates, rounding, integration identifiers and frontend agreement
  must be confirmed. See handoff and traceability for remaining gates.


## Revision 0006: independent operations and verification

- `PATCH /vms/{rid}`: rename only returns 200; hardware (with optional name) requires Idempotency-Key and returns 202. `POST /vms/{rid}/configure` and `POST /vms/{rid}/disk/expand` also return 202. The same semantic payload and key replay the same job across aliases; conflicting payload returns 409. The worker revalidates account ownership, job operation, stopped state, quota and reservation. Cancellation/failure restores prior capacity, configuration and disk. No public API compute mutation.
- History: `GET /sessions`, `/notifications`, `/activity`, `/vms/{rid}/usage`, `/billing/usage`, `/billing/transactions`, `/admin/security` support `offset=0&limit=25` (1–100), newest first with immutable ID tie-break; responses preserve `data` and include `pagination: {offset,limit,has_more,next_offset}`. Billing admin user histories also page; global admin billing returns transaction paging metadata. Offset pages can shift if concurrent inserts occur; use a stable history view/refresh during activity. Ownership and admin scope always applied before paging.
- Run independent maintenance in another terminal with the **application role** database URL, no MFA/container secrets needed: `python -m backend.jobs.maintenance`. It ticks every 30 seconds, finalizes expired auth and remote sessions with effective expiration timestamps, and removes expired proof/reset artifacts and stale rate windows. Session list is read-only with respect to remote history. Retry after a crash is idempotent. Stop it during verification.
- Install test requirements and start `python -m backend.dev_mail` in a private local terminal; it binds only 127.0.0.1 and uses an in-memory mailbox (100 newest synthetic messages). Set `DEV_EMAIL_MODE=local_smtp`, `DEV_SMTP_HOST=127.0.0.1`, `DEV_SMTP_PORT=1025` for the API (defaults). Reserved example.com/.org/.net recipients only. Mail commands: `list`, `read INDEX` (private explicit inspection, do not paste tokens), `clear`, `quit`. Tests create isolated mailboxes on ephemeral loopback ports. `DEV_EMAIL_MODE=disabled` intentionally disables delivery. Delivery failure invalidates issued token; public recovery stays generic. No external service required.
- `GET /admin/health` requires an authenticated admin with security.read. It returns DB query status and freshest separate worker heartbeat (unseen/stale/healthy; 60-second timeout). Mock worker writes heartbeat every 10 seconds while polling. A database outage prevents HTTP authentication; local restricted operator probe `python -m backend.admin.health` reports unavailable without disclosing credentials and exits nonzero for missing/stale worker.
- Account anonymization after 30 days, administrator protection, and lifetime of history/artifacts: see [admin/RETENTION_POLICY.md](admin/RETENTION_POLICY.md). No actual external storage deletion. All successful API payloads are explicitly validated/serialized by FastAPI; OpenAPI includes typed success/error envelopes and paging metadata.
- Use the full verifier above on the local synthetic target. No commit or push is performed by verification. Independent acceptance is the leader's decision, not inferred from a test count. Real provider integration remains excluded.
