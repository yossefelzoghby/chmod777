# Author-side test evidence — 0005_final_independent

Executed 2026-12-18 on an isolated Linux environment using Python 3.12 and PostgreSQL 16.2,
with the project's pinned Python dependencies. Actual archive base: 3ef3a43.

- 96 automated tests passed in 45.41 seconds, all 82 existing scenarios retained
  (initial-credit policy expectations updated) plus 14 final regressions.
- Real PostgreSQL migration/ACL/concurrency/recovery/feature/backup restore suite passed.
- PostgreSQL 0004 legacy mock wallet delta and legacy environment encryption verified.
- OpenAPI: 93 paths, 106 operations; JSON schemas parsed and checked against Draft 2020-12.
- Actual 0004 Windows PostgreSQL 18 execution evidence is separately archived.
- 0005 Windows PostgreSQL 18 developer run was subsequently reported successful (96 tests and complete PG suite, reviewed at bdcfc11). That developer-generated result is preserved by the 0006 verifier; separate author 0006 evidence is archived below.

See evidence/0005-postgresql16-verification.txt and evidence/0004-developer-postgresql.txt.
Synthetic mock resources only; no actual VM/container provisioning, real billing or email sent.

## 0006_independent_closeout — actual author execution 2026-12-21

- 117 tests passed in 64.86 seconds (96 prior tests preserved, legacy resize assertions
  updated for the required job contract, 21 additional regression cases).
- PostgreSQL 16.2 isolated synthetic instance: complete 0005 → 0006 upgrade, scratch
  downgrade/reapply and metadata comparison, app/worker/billing ACLs, smoke,
  concurrent reservation, injected recovery, and backup/restore passed.
- Actual restricted-role PostgreSQL closeout checks passed: concurrent alias replay,
  cancel and provider failure reservation release, altered payload rejection, histories
  >100 records, maintenance without requests, loopback SMTP verification/reset/admin
  reset, ephemeral token retention, health probe, anonymization preserving references.
- 28 tables including Alembic, six migrations, 95 OpenAPI paths and 108 operations.
  The checked-in OpenAPI matches the runtime schema; contract tests validate actual
  response bodies. No real compute/registry/gateway/billing/external mail involved.
- See evidence/0006-postgresql16-verification.txt (actual successful run).
  Target Windows PostgreSQL 18 execution is still required for this revision;
  the one-shot installer runs it and records the actual version/results.
