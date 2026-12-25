-- Baseline grants reproduced from the successful local PostgreSQL dev setup.
-- Execute only as an authorized DB owner/admin on the dedicated chmod777_dev DB,
-- after the two existing migrations and separate role creation. Not production policy.
BEGIN;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO chmod777_app, chmod777_worker;
GRANT SELECT, INSERT, UPDATE ON users, auth_sessions, resource_quotas, rate_buckets, resources, jobs, notifications, password_reset_tokens, remote_sessions TO chmod777_app;
GRANT SELECT, INSERT ON audit_logs, security_events, job_events TO chmod777_app;
GRANT SELECT ON usage_events TO chmod777_app;
GRANT SELECT ON users, resource_quotas, resources, jobs, remote_sessions, mock_runtime_state TO chmod777_worker;
GRANT UPDATE (last_login) ON users TO chmod777_worker;
GRANT UPDATE (state, engine_ref) ON resources TO chmod777_worker;
GRANT UPDATE (state, finished_at, error) ON jobs TO chmod777_worker;
GRANT UPDATE (revoked_at) ON remote_sessions TO chmod777_worker;
GRANT INSERT, UPDATE ON mock_runtime_state TO chmod777_worker;
GRANT SELECT, INSERT ON job_events, usage_events, notifications TO chmod777_worker;
COMMIT;
