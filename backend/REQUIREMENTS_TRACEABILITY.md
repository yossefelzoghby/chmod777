# Task 5 — requirement-to-code evidence

This matrix is the consolidated source review, not a certification. All references are repository paths. Historical evidence is revision-specific; see backend/evidence and generated final-local-evidence.md.

| Requirement group | Implementation | Test evidence / gate |
|---|---|---|
| 13 OS configs, validation and administrator enable | services/catalog.py; api/platform.py; os_templates | test_review_improvements.py: all_required_os, template_toggle; actual template metadata remains provisional |
| SSH/VNC/both, single-use expiration, timestamps, duration | services/remote.py; platform.py; remote_sessions | test_review_improvements.py: remote_policy, remote_consumption_duration_expiration; real gateway pending |
| VM hostname/user/auth, import, config, metrics, disk | schemas/resources.py; platform.py; jobs/worker.py; VMDisk | test_review_improvements.py: vm_import_resize_metrics; test_completion.py: all hardware paths queued, rename-only synchronous, failure/cancel |
| Containerfile, argv/env/ports/volumes/networks, image ownership/search | schemas/resources.py; platform.py; services/providers.py; services/control.py | test_review_improvements.py: container_network_volume_and_sharing, image_reference_quota_and_search; test_completion.py: registry delegation, port conflict, canceled dependency |
| DB lengths, metadata, FK/checks, migrations | database/models.py; migrations/versions/0003_review*,0004_completion.py | test_review_migration.py; postgres review runner validates schema and scratch rollback; actual billing migrations belong to Member 4 |
| Auth/permissions, audit, reset and worker isolation | main.py; security/; admin/; services/reset_delivery.py; database/review-dev-grants.sql | test_auth.py; test_admin_hardening.py; test_final_security.py; test_completion.py: reset failure; PostgreSQL actual ACL checks |
| Storage quota, reservations and host capacity | services/control.py; platform.py; worker.py | test_review_improvements.py: host_capacity, failed_image; test_completion.py: cancellation, queued resize, quota restoration; actual host telemetry pending |
| Wallet, pricing, credits, usage, transactions, notifications | services/providers.py; platform.py; events/contract.py; events/delivery.py; mock_wallets/mock_credits/mock_pricing/mock_debits | test_review_improvements.py: billing/replay/delivery; test_completion.py: nonzero posted spend, ordered ACK, insufficient balance; postgres_completion.py; no metering engine |
| Admin dashboard | main.py; platform.py | admin/auth and billing tests; postgres_completion.py; cleanup status explicitly mock |
| Provider integration | services/providers.py: OperationContext, protocols; contracts/review-api.md; integration-notes.md; OpenAPI and JSON schema | worker tests and provider delegation; real authenticated transport/leases/idempotent reconciliation still required |
| PostgreSQL & backup, permissions and concurrency | tests/review_postgres.py; postgres_smoke.py; postgres_concurrency.py; postgres_recovery.py; postgres_review_features.py; postgres_completion.py; postgres_backup_restore.py | Run one-shot verifier on synthetic DB; 0004 actual Windows PostgreSQL evidence archived; 0005 developer Windows verification passed; 0006 author and target checks are separately identified |

## Original specification limits that must not be hidden
- Production guard remains enabled; real HTTPS/WSS reverse proxy, deployment identity, worker transport/leases, trusted gateway and provider reconciliation must be integrated and reviewed. No privileged Docker fallback.
- No real guest passwords or private keys are accepted; provisioned account or public SSH key choices are supported. Actual guest credential provisioning, image sizes, sandbox restrictions and network policies are integration work.
- Email verification and verified reset contracts are implemented; loopback-only SMTP test adapter is configured in development, external delivery remains out of scope. Admin recovery remains offline. Fixed-window rate limiting and periodic retention maintenance are documented.
- Mock debit fixtures represent externally posted synthetic records and are not automatic financial transactions. Real billing schema, durable ledger consumer and charging are Member 4 dependencies. Consumer group has NOLOGIN; deployment must assign reviewed service identity.
- OpenAPI is generated from route/input models; all public API success envelopes use explicit runtime-validated response models; contract regression tests validate OpenAPI. Exact external contract agreement and leader approval remain required.
- Account-profile anonymization, retention and restricted health are independently implemented and tested. Physical external storage release and real provider monitoring are out of scope. Do not claim real provider operation or final acceptance.


## Final independent review (0005)
- Credit policy: models.py, billing_quotes.py, providers.py, 0005 migration, quote schema/response; final regressions and PG checks.
- Account: main.py, resources.py, verified delivery adapter, offline bootstrap/recovery and MFA rotation; actual DB permissions tested.
- Container secrets: container_secrets.py, create_job, migration, owner/resource-scoped resolution and keyed idempotency; legacy data and PostgreSQL evidence.
- Worker restriction: entrypoint identity and production guard, API adapter restriction, typed async workflow stays unchanged; real provider authorization still team gate.
- Team contracts: contracts/final-independent-handoff.md, structured OpenAPI/JSON schemas; team agreement not yet confirmed.


## Leader's 0006 independent closeout requirements
| Requirement | Implementation | Test evidence / gate |
|---|---|---|
| All VM hardware mutations async | api/platform.py queue_configuration; jobs/worker.py; narrowed usage event grant | test_independent_closeout.py 9 path/outcome cases; PostgreSQL concurrent cross-alias replay, cancel/failure/success |
| History >100 | services/pagination.py; platform.py; SQL union-all mock ledger; indexed ordering | test_independent_closeout.py and postgres_independent_closeout.py, >123 same-timestamp records and tenant/admin checks |
| Independent expiry | jobs/maintenance.py, app role limited artifact deletion | expiry/timestamp/duration and idempotence without APIs on SQLite and PostgreSQL |
| Local mail | services/reset_delivery.py; dev_mail.py; normal app_factory | real loopback SMTP verification, self/admin reset, expiry/reuse, failure status/audit and no public token |
| Account retention | admin/RETENTION_POLICY.md; services/retention.py; 0006 migration | deleted synthetic user anonymization, reference preservation, admin protection, replay |
| Explicit API/health and evidence | schemas/closeout_responses.py; api/openapi_contract.py; services/health.py; admin/health.py | OpenAPI validation; restricted worker heartbeat and ACL tests, scratch migration/restore |
