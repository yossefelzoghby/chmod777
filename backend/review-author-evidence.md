# Author-side test evidence — 0005_final_independent

Executed 2026-12-18 on an isolated Linux environment using Python 3.12 and PostgreSQL 16.2,
with the project's pinned Python dependencies. Actual archive base: 3ef3a43.

- 96 automated tests passed in 45.41 seconds, all 82 existing scenarios retained
  (initial-credit policy expectations updated) plus 14 final regressions.
- Real PostgreSQL migration/ACL/concurrency/recovery/feature/backup restore suite passed.
- PostgreSQL 0004 legacy mock wallet delta and legacy environment encryption verified.
- OpenAPI: 93 paths, 106 operations; JSON schemas parsed and checked against Draft 2020-12.
- Actual 0004 Windows PostgreSQL 18 execution evidence is separately archived.
- 0005 Windows PostgreSQL 18 target developer rerun remains required before submission.

See evidence/0005-postgresql16-verification.txt and evidence/0004-developer-postgresql.txt.
Synthetic mock resources only; no actual VM/container provisioning, real billing or email sent.
