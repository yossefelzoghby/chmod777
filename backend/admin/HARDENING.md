# Admin hardening — incremental patch

No schema changes. Tested 28 passing SQLite/mock pytest tests (24 baseline + 4 new). The user previously verified PostgreSQL smoke, concurrency and backup/restore on the baseline; rerun PostgreSQL checks after this patch before release.

Changes: role filter, paginated per-user safe resource inventory, non-billed session duration in admin details, durable failed-action audit for authenticated admins with existing targets and validated action bodies, and invalidation of reset tokens on password change, reset completion, deactivation and soft deletion.

Audit coverage remains partial: malformed requests, unknown targets and failed account creation do not have complete actor/target audit records. Real reset delivery, admin MFA recovery, persistent permissions, real provider adapters and billing integration remain outstanding. Production remains blocked. No Docker daemon use.
