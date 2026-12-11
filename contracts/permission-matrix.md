# Candidate permissions (v1, review required)

| Action | Normal user | Administrator |
|---|---|---|
| Own resources, jobs, sessions, notifications, billing views | Allowed if active, scoped to owner | Own only on ordinary endpoints |
| Another user's resources via ordinary API | 404 | 404 |
| Admin users list/details/preview | Denied | user.read |
| Admin create/activate/deactivate/force logout/soft delete/quotas | Denied | user.manage + password + fresh TOTP + reason |
| Platform inventory metadata | Denied | resource.manage_all |
| Admin audit/security events | Denied | security.read |
| Billing adjustment | Not implemented | Reserved billing.adjust permission; not implemented |
| Other user's console | Denied | Denied |

No client-provided owner or role is trusted. Admin targets and self-management are protected. Production is disabled. Authentication session and CSRF are required for authenticated mutations. Cross-tenant object lookup returns 404. Provider execution is mock-only.

Final batch: admin reset requires `user.manage`, password, fresh TOTP, explicit confirmation, active ordinary-user target and available verified delivery (test sink only; development returns 503). Mock cleanup requires `resource.manage_all`, password, fresh TOTP, confirmation and a soft-deleted ordinary-user target; never erases files/history. Offline admin recovery and verified-user reset are private operator tools, not HTTP endpoints.
