# Candidate permissions (v1, review required)

| Action | Normal user | Administrator |
|---|---|---|
| Own resources, jobs, sessions, notifications, billing views | Allowed if active, scoped to owner | Own only on ordinary endpoints |
| Another user's resources via ordinary API | 404 | 404 |
| Admin users list/details/preview | Denied | user.read |
| Admin create/activate/deactivate/force logout/soft delete/quotas | Denied | user.manage + password + fresh TOTP + reason |
| Platform inventory metadata | Denied | resource.manage_all |
| Admin audit/security events | Denied | security.read |
| Billing adjustment | Denied | billing.adjust + fresh password/TOTP + audit; synthetic fixtures only |
| Other user's console | Denied | Denied |

No client-provided owner or role is trusted. Admin targets and self-management are protected. Production is disabled. Authentication session and CSRF are required for authenticated mutations. Cross-tenant object lookup returns 404. Provider execution is mock-only.

Final batch: admin reset requires `user.manage`, password, fresh TOTP, explicit confirmation, active ordinary-user target and available verified delivery (test sink only; development returns 503). Mock cleanup requires `resource.manage_all`, password, fresh TOTP, confirmation and a soft-deleted ordinary-user target; never erases files/history. Offline admin recovery and verified-user reset are private operator tools, not HTTP endpoints.

## Review additions

| Operation | User | Admin | Worker/private consumer |
|---|---|---|---|
| OS catalog read | authenticated | authenticated | read metadata only |
| OS enable/disable | denied | resource.manage_all + fresh password/TOTP + audit | denied |
| VM resize/import/remote | owned + configured method; issue/consume bound to auth session | same ownership unless explicit audited capability | typed state recheck; no credential columns |
| Image list/search/detail/scan | own or granted | same scope | check authorized image dependency |
| Share/unshare image | owner only | same | read share relation |
| Network & volumes | own isolated network/managed volume | same | typed provider only |
| Billing user view/estimate | own | own | mock authorization only |
| Admin billing/credits/pricing | denied | billing.adjust; fresh MFA + audit on changes | private consumer ACK only after ledger commit (not API role) |
| Host capacity/cleanup status | denied | resource.manage_all | typed provider only |
| Rate pruning | denied | offline migration/operator only | denied |

Worker grant patch explicitly revokes table-wide SELECT on users, grants id/status SELECT and last_login UPDATE only for row lock; deny password_hash and mfa_encrypted. Verify actual denied queries on PostgreSQL, not merely ORM behavior. Audit and usage events remain append-only for runtime roles.

Completion: queued VM configuration uses an owned stopped VM, validated payload, CSRF and idempotency key; worker rechecks reservation, account and permissions. App has SELECT only on usage events and mock debit fixtures. All confirmed configuration events are worker-only. Worker has narrow VM config/disk/reservation permissions and cannot read password or MFA fields. `chmod777_billing_consumer` is a NOLOGIN group with SELECT on usage events and SELECT/INSERT on acknowledgements, no credentials, no event mutation and no public route.


## Final independent account and secret operations
| Operation | User | Admin | Mock worker / private billing consumer |
|---|---|---|---|
| Register with email | public, ordinary user only | offline bootstrap for admin | denied |
| Verify current email | own authenticated session + CSRF, single-use proof | own same contract | denied |
| Change email | own + password | own + password + fresh OTP | denied |
| Confirm ordinary recovery | valid verified-destination reset proof (generic public request) | offline admin recovery only | denied |
| Rotate administrator MFA | denied | own + fresh password/OTP then newly enrolled OTP, same session | denied |
| Allocation quote | own, non-billable | own, non-billable | receives sanitized authorization allocation only |
| Container secret input | authorized own create; encrypted write-only | same | mock does not decrypt; future authorized provider resolves only matched typed context |

Worker SQL role denied password hash, email, email verification hash, MFA credential
and pending enrollment secret. Public API may not load a real compute adapter. Dedicated
secret key is not an MFA key. Production guard unchanged.

0006: bounded history paging; restricted app read-only worker health and worker-only heartbeat writes; app may delete expired ephemeral reset/rate rows only, never audit/billing history; administrator anonymization after retention and local synthetic SMTP. See review-api.md and backend/admin/RETENTION_POLICY.md.
