# chmod777 — Task 5 backend review candidate

Branch `feature/backend`; PR target `development`. Mock compute only. No Docker daemon, socket, or privileged runtime fallback. Production startup deliberately fails closed. Never merge your own PR.

## Setup and verification

Python 3.11 recommended, PostgreSQL 18 local synthetic database, existing `chmod777_app`, `chmod777_worker`, `chmod777_migration` and administrative `postgres` roles. Install pinned `backend/requirements-test.txt`; protect the environment variables in `backend/.env.example` (it is not loaded automatically). Do not commit real credentials, runtime databases, recovery keys, or authenticator material. Stop any API/worker before verification.

```powershell
.\.venv\Scripts\python.exe -m backend.tests.review_postgres
```

Confirm `YES`, then supply four existing passwords privately. The runner first runs pytest, creates and removes a uniquely named scratch database for PostgreSQL upgrade/downgrade/reapply, verifies existing dev migration revision and an idle queue, backs up synthetic `chmod777_dev` before migration, upgrades it in place to `0004_completion`, applies `database/review-dev-grants.sql`, checks actual denied credential queries as worker, and runs smoke, concurrency, crash recovery, restore, review-feature and completion tests. It does **not** downgrade or delete the development database, commit, push, or merge. On success it replaces `final-local-evidence.md`; on failure it stops. Synthetic users/history remain. Long image names make a downgrade of populated dev data unsafe, so downgrade is explicitly blocked rather than truncating names. The new migration is online-only (data backfill). Use the scratch drill for destructive rollback checks. Prior evidence is historical, not verification of the new migration.

For an isolated test without PostgreSQL:

```powershell
.\.venv\Scripts\python.exe -m pytest -q backend/tests
```

All 39 original scenarios are retained (the cancellation allocation expectation is corrected to count confirmed existing storage only). The expanded suite adds regression cases. See `review-author-evidence.md`. PostgreSQL verification for the new revision must be run on the developer machine before reporting it as passed.

## Mock API usage

Development app: set `DATABASE_URL` to a restricted app-role URL, `APP_MODE=development`, `APP_ORIGIN=https://localhost:8443`, and a stable Fernet `MFA_ENCRYPTION_KEY` in a private terminal. Run `python -m uvicorn backend.main:app_factory --factory --host 127.0.0.1 --port 8000`. Use a reviewed local TLS reverse proxy before browser access; Secure cookies, strict Origin and CSRF are intentional. Worker: same configuration except separate restricted worker-role URL; `python -m backend.jobs.worker`. Never run this as the PostgreSQL superuser or expose its DB publicly. Do not disable TLS/authentication for convenience. Offline bootstrap/recovery/reset tools in `backend/admin` require authorized operator procedures, private secret handling and explicit identity verification. `python -m backend.admin.prune_rate_limits` deletes only buckets older than 24 hours using an authorized maintenance connection.

Use `/api/v1/auth/register`, `/auth/login`, and cookie + `X-CSRF-Token` for mutations. For asynchronous creates/actions supply `Idempotency-Key` (8–100 safe characters). Read `GET /jobs/{id}` to confirm success; `202` means queued, not provisioned. OpenAPI in `contracts/openapi.yaml`, input schemas and API response examples in `contracts/review-api.md`. JSON import is `POST /vms/import` with `Content-Type: application/json`; submit file contents as the body, e.g. `curl --data-binary @vm.json` with authenticated cookie, approved Origin, CSRF and idempotency headers. The same schema and validation pipeline is used for form and import; request cap 256 KiB.

## Review changes

- Provisional 13-configuration catalog with persistent enable/disable, required resource minimums, boot/TPM metadata and method allowlist. Actual OS images, version selection and template IDs await Member 2 agreement.
- SSH/VNC/both enforcement, test/mock consume and heartbeat endpoints scoped to the issuing authenticated session, hashed single-use tickets, expiry, start/activity/end, disconnect reason and duration. No actual WSS/guest connection.
- Validated VM hostname, username, guest public SSH key or provider-provisioned account; no plaintext guest passwords. Stopped VM resource resize and disk expansion use mock confirmation; no shrink. Use `POST /vms/{id}/configure` with an idempotency key for queued typed worker reconfiguration. Legacy PATCH/expand are synchronous mock compatibility routes only. Both emit a confirmed usage event.
- Authorized local image inventory vs mock DockerHub search, Dockerfile/Containerfile, command argv, non-secret environment variables, port mapping requests, managed volumes, isolated tenant network selection, restart policy, image share/unshare and mock monitoring/scan status. No arbitrary mounts, host network, privileged field or socket; no actual build/registry execution. The mock scanner returns `unknown`, not a claim of security. Secret injection and real rootless sandbox policies await Member 4.
- Persistent disk/volume/network/runtime identity, image access and reservations. Image pulls/builds reserve synthetic 2 GiB before work; volume sizes count toward disk allocation. Confirmed failed or canceled unprovisioned VM/container/image creations release reservations; existing or uncertain runtime remains reserved. Resize reserves the maximum of old/new resources until worker completion; cancellation/failure restores the prior allocation. Real actual image size, host capacity, and storage retention must be reconciled with providers.
- Credential column isolation for worker, audit 404 for authenticated denied/nonexistent lookups without revealing existence, rate bucket pruning, injectable verified-destination reset delivery adapter (test-only sink by default). Actual verified reset delivery and durable distributed gateway principal remain integration gates.
- Mock wallet/pricing and credit-adjustment contracts with audited MFA, idempotency, spending summary from explicitly posted synthetic debit fixtures (no automatic charge computation), estimates, notifications, usage history, event ACK/retry. These `mock_*` tables are synthetic fixtures, not a second billing engine. Member 4 owns final wallets, ledger, pricing, usage/cursors, actual metering, atomic reservations and real insufficient-balance stop/arrears policies. Replace fixture adapter and coordinate final migrations before production.
- Admin catalog, billing, infrastructure, cleanup status; all privileged mutations explicitly authorized. Provider contracts and state transitions in `contracts/review-api.md` and integration notes. See `REVIEW_STATUS.md` for the remaining independent/real integration gaps.

### Rate limiting policy and test clock

Login uses a durable fixed UTC-minute window of 10 attempts per client IP, including failed logins; the 11th attempt in that window returns 429. The next minute starts a new bucket. This is not a rolling 60-second limit: traffic can burst across a minute boundary. A stricter rolling policy and trusted reverse-proxy client identity are production hardening considerations. Tests freeze the clock for the threshold and separately exercise minute rollover; the runtime policy and retention are unchanged.

### Mock runtime read permission

The review development grants allow `chmod777_app` to SELECT `mock_runtime_state` for stopped VM resize/expansion confirmation only. It must not have INSERT, UPDATE, DELETE or TRUNCATE access to this table. The isolated worker is the runtime writer. The PostgreSQL verifier checks this restriction as well as the existing worker credential-column denials. This is a synthetic development arrangement; real VM configuration must use the queued typed-worker route with authenticated transport and the mock table grant does not authorize any host or hypervisor access.

## Completion revision

`0004_completion` adds typed job payload, optional per-resource source sequence and a mock debit fixture table. The PostgreSQL verifier applies limited grants, creates a NOLOGIN billing consumer group (no credentials or memberships are issued), and tests read-only event/ACK privileges. It also verifies queued resize, cancellation release, container configuration and administrative billing using the limited roles. A randomly generated synthetic admin is disabled after its drill. Existing evidence from revision 0003 remains historical until the new run succeeds. No automatic charge engine is included.

See `REQUIREMENTS_TRACEABILITY.md` for requirement-by-requirement evidence and outstanding acceptance gates.
