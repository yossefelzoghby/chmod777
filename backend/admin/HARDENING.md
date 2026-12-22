# Administrator security policy

Current revision: 0006_independent_closeout. Scope: synthetic development only.
All administrator targets/self-management remain protected; admin recovery is an
authorized offline procedure. Fresh password and non-replayed TOTP with specific
permission, exact Origin, CSRF and reasons protect sensitive mutations. Known-target
failed actions are audited after rollback; MFA enrollment/rotation and admin reset
delivery failure now have explicit audit/security records. Malformed/anonymous
requests cannot be assigned fictitious actor/target references. See RETENTION_POLICY.md
for account anonymization, audit and session/billing retention. Production remains disabled.
