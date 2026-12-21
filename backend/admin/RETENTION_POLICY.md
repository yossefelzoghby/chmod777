# Independent synthetic account retention and administrator protection

Scope: local PostgreSQL development database, synthetic accounts, mock providers.
This is a proposed project policy, not legal compliance or a real deletion service.
Production remains disabled until institutional and applicable privacy policies are approved.

| Record | Policy |
|---|---|
| Active/inactive user profile | Retain while account exists; users may change email/username with the existing checks. |
| Soft-deleted account | Record deletion time, immediately disable access, revoke sessions, cancel work and enqueue mock stops. Retain account profile for 30 days for review. Unknown legacy deletion times start at migration. Never reactivate a deleted account. |
| Anonymization | After 30 days, an authorized administrator with fresh password, unreplayed TOTP, CSRF, Origin, confirmation and reason may call POST /api/v1/admin/users/{user_id}/anonymize. Stable ID remains. Username becomes an invalid-registration pseudonym, email, verification/MFA data, last-login and password credential are removed/replaced. Auth/remote token hashes are randomized, open sessions closed and reset tokens removed. Replays preserve original anonymization timestamp and emit an audit attempt. |
| Session history | Retain session IDs, timestamps and final durations/reasons indefinitely for the synthetic course project; no account credential in public history. |
| Reset/verification artifacts | Expire in 15 minutes; reset rows and expired email proof hashes removed after another 24 hours. Pending MFA enrollment clears at 5-minute expiry. Rate buckets are deleted only after 24 hours. |
| Audit/security, usage/billing | Append-only history retained for the duration of the course project; immutable actor/target/account/resource/event references preserved. No automatic pruning/anonymization of these records. Use synthetic identifiers in free-text reason fields; never include credentials or PII. |
| Resource metadata and files | Inventory, user-authored Dockerfiles, job identities, allocation and billing refs retained; no physical storage deletion. Encrypted environment/public key removed from already-deleted mock resources at anonymization. Pending/live/stopped resource data is retained for controlled mock cleanup/status and accounting; do not claim this workflow erases all user content. |
| Backups | Old local backups may contain data prior to anonymization; operator must protect, rotate any accidentally stored secrets, and apply the separately agreed backup retention policy. Verification scratch backups are private and removed after drill. |

Admin protection: all admin targets and self-management are blocked in account
activation/deactivation/deletion, cleanup, anonymization and reset workflows. Admins
cannot use public password recovery. Admin factor rotation requires the existing
factor, password and a fresh proof of the new factor; revokes sessions. Bootstrap
and offline recovery remain authorized operator actions with audit. Admin writes
require scoped permission, CSRF, exact Origin, fresh password/TOTP where applicable,
and audited reason. Admin profile/password changes are reauthenticated and audited; credit adjustments cannot target administrator accounts. Authenticated known-target failed authorized attempts are audited
after rollback, including MFA enrollment/rotation and failed SMTP admin reset.
Malformed/unauthenticated/unknown-target requests use sanitized security-event
records where applicable; no fake target IDs are inserted. Repeated unsuccessful
requests are rate limited. No raw secrets or tokens in audit reason; use synthetic
reasons. Actual account-retention policy enforcement beyond this course, including
legal review, backup expiry and erasure of real external storage, is out of scope.
