# chmod777 — Member 5 / independent mock control plane

**Current status:** see [REVIEW_STATUS.md](REVIEW_STATUS.md) for final batch scope, evidence, offline recovery procedures and remaining integration gates. Older descriptions below document the initial foundation and are superseded where the status file records newer results.

**Review candidate, not production-ready or integrated.** The private repository is not available in the execution environment. Compare with `feature/backend` before copying. Do not overwrite other members' files. Production startup is deliberately blocked even when providers are injected; real adapter contracts must be reviewed first.

## Implemented and locally tested
- Secure password/session foundation, admin TOTP and sensitive-action reauthentication, CSRF, origin checks, static RBAC, rate limits, session revocation, heartbeat and non-billed sum-of-session duration.
- Admin user listing/search, details with allocated resources, create normal account, activation/deactivation, force logout, quota editing, soft deletion with preview and confirmation, successful admin audit trail and basic security events.
- Owner-scoped VM lifecycle, Dockerfile CRUD, mock image pull/build and search, container lifecycle, job status/cancel, notifications, allocated quota metrics, mock remote ticket issuance/revocation, mock network/metrics/log responses and synthetic billing read/authorization adapter. No actual engine operations or billing charges.
- SQLAlchemy inventory uses one typed resources table instead of separate VM/container/image tables. Pending and failed resources conservatively retain allocation until deletion. PostgreSQL user locks and a global advisory capacity lock serialize allocations by design; live concurrency remains untested. Host capacity is a synthetic configured-in-code ceiling, not measured host capacity.
- Worker rechecks owner status, quotas and mock billing permission. Mock runtime state, job result and usage event commit together. Real external side effects require durable leases, recovery and reconciliation before production.
- Password reset token hash, expiration and replay protection tested via a test-only delivery sink. Development has no real reset delivery, ; offline MFA recovery and private operator reset are supplied in the final batch.

## Install and test
Run from candidate root (the parent of `backend/`), Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements-test.txt
python -m pytest -q backend/tests
```

On Windows PowerShell, activate with `.\.venv\Scripts\Activate.ps1`.

## PostgreSQL development run (Ubuntu)
Use a local/private PostgreSQL instance; no Docker daemon required. Create a dedicated database and a migration owner and a restricted runtime role. Do not use the postgres superuser as the runtime role. Configure pg_hba.conf and local/private access; no LAN exposure. Set protected environment variables in the shell; `.env.example` is a template, not automatically loaded.

```bash
export DATABASE_URL='postgresql+psycopg://MIGRATION_USER:REPLACE@127.0.0.1:5432/chmod777'
alembic -c backend/alembic.ini upgrade head
export APP_MODE=development
export APP_ORIGIN=https://localhost:8443
export MFA_ENCRYPTION_KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
# Persist the encryption key securely before creating admins; never rotate it casually.
python -m backend.bootstrap_admin
# Switch to the separately granted app role before starting the web API.
export DATABASE_URL='postgresql+psycopg://APP_USER:REPLACE@127.0.0.1:5432/chmod777'
uvicorn backend.main:app_factory --factory --host 127.0.0.1 --port 8000
```

Grant runtime SELECT/INSERT/UPDATE as required on the documented application tables, and SELECT/INSERT only on audit_logs; do not grant DDL or audit UPDATE/DELETE. Configure trusted HTTPS reverse proxy on the exact APP_ORIGIN before browser or curl testing. Do not disable Secure cookies. For local development use a trusted local TLS certificate, not insecure browser flags. No reverse proxy config is supplied because networking belongs to another member. Keep the key and credentials in protected runtime settings.

## API examples
Use a trusted HTTPS proxy. `-c` / `-b` use a local protected cookie jar; delete it after testing. Example credentials are synthetic only.

```bash
BASE=https://localhost:8443/api/v1
ORIGIN=https://localhost:8443
curl -H "Origin: $ORIGIN" -H 'Content-Type: application/json' -d '{"username":"alice_test","password":"Synthetic-only-123!"}' "$BASE/auth/register"
curl -c cookies.txt -H "Origin: $ORIGIN" -H 'Content-Type: application/json' -d '{"username":"alice_test","password":"Synthetic-only-123!"}' "$BASE/auth/login"
curl -b cookies.txt "$BASE/auth/me"
CSRF=$(awk '$6=="__Host-chmod777_csrf" {print $7}' cookies.txt)
curl -b cookies.txt -H "Origin: $ORIGIN" -H "X-CSRF-Token: $CSRF" -X POST "$BASE/auth/logout"
rm -f cookies.txt
```

Admin login also requires `otp`. Admin state changes require a fresh non-replayed OTP, password, reason, and CSRF header. For soft delete use POST `/admin/users/{id}/soft-delete` with `confirm:true` after deactivation; or use DELETE `/admin/users/{id}` with the same body. No secret or password hash is returned. See `contracts/openapi.yaml` for the mock endpoints, and `test-evidence.txt` for actual results.

## Run the mock worker
With the same protected environment variables and migrated PostgreSQL development database, in a separate terminal run `python -m backend.jobs.worker`. The API process never executes a host command. `POST /api/v1/vms` with a valid `Idempotency-Key` header returns 202 and a job ID. The worker must be running for completion. The PostgreSQL development launch itself has not been verified in this environment. All mock results are synthetic; no VM/container is actually launched.

## Outstanding requirements and integration gates
- **Live PostgreSQL:** install dependencies and validate PostgreSQL migrations, separate app/worker/migration role grants, concurrent reservations, backup/restore, and rollback/recovery. SQLite tests do not demonstrate PostgreSQL concurrency.
- **Provider integration:** no real Libvirt/QEMU, rootless Podman, provisioning, networking, WSS/SSH/VNC gateway or host metrics adapter. Remote ticket creation is mock only; no ticket consumption, live disconnect or actual session enforcement. No Docker daemon dependency in this backend. Obtain instructor approval for Podman.
- **Billing:** Member 4 owns all ledger, wallet/pricing, fixed-precision charges, estimates, credit adjustments, duplicate-event consumption, cursor updates, and arrears behavior. The mock adapter returns synthetic authorization/read data; real billing contract and atomic reservation are not implemented. Usage events are durable but no billing consumer is supplied.
- **Security/lifecycle:** real password-reset delivery, admin invitation/reset and MFA recovery, persistent role/permission tables, complete failure audit actor/target context, admin cleanup job/retention policy, scoped resource administration, rate-limit pruning/proxy client IP, real ticket redemption, request-body limits, quota on image storage, full guest-auth validation, and production hardening remain open. Never expose this candidate to the LAN or disable secure cookies to make a demo work.
- **Contracts:** candidate route names and payloads, catalog and registry policies, resource/job/event schemas, timestamps, and error codes must be agreed with the team; OpenAPI is generated from code. JSON VM import currently accepts a JSON body, not multipart file upload. Metrics/logs are synthetic empty samples. Some endpoints remain absent (billing estimate/adjustments, admin cleanup, admin pricing, catalog admin toggles, live console, etc.).
- **Integration and final PR:** compare against existing private repo; verify frontend/API compatibility and all provider paths. Production is blocked on purpose. Do not merge your own PR. The task's full definition of done is not met yet.
