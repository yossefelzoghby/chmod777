-- Dedicated synthetic chmod777_dev only. Run as DB owner/superuser after 0006_independent_closeout.
-- Baseline privileges remain; narrow worker user access before adding new grants.
REVOKE SELECT ON users FROM chmod777_worker;
REVOKE UPDATE ON users FROM chmod777_worker;
GRANT SELECT (id,status), UPDATE (last_login) ON users TO chmod777_worker;
-- PostgreSQL row lock requires UPDATE on at least one column; no credential access.
GRANT SELECT, INSERT, UPDATE ON os_templates, tenant_networks, tenant_runtime_identities, vm_disks, container_volumes, resource_reservations, mock_wallets, mock_pricing TO chmod777_app;
GRANT SELECT, INSERT, DELETE ON image_access TO chmod777_app;
GRANT SELECT, INSERT ON mock_credits TO chmod777_app;
GRANT SELECT ON os_templates, tenant_networks, image_access, resource_reservations, mock_wallets TO chmod777_worker;
GRANT UPDATE (released_at) ON resource_reservations TO chmod777_worker;
GRANT UPDATE (ended_at,disconnect_reason,duration_seconds) ON remote_sessions TO chmod777_worker;
-- billing_delivery is restricted to the private billing consumer group below.

-- Read-only mock runtime presence check for cancellation of never-created resources.
-- The app cannot create, change or delete runtime records; the worker remains the writer.
GRANT SELECT ON mock_runtime_state TO chmod777_app;

-- Configuration events are worker-only, including legacy resize URLs.
REVOKE INSERT ON usage_events FROM chmod777_app;
GRANT SELECT ON mock_debits TO chmod777_app;
GRANT UPDATE (config,name) ON resources TO chmod777_worker;
GRANT SELECT, INSERT, UPDATE ON vm_disks TO chmod777_worker;
GRANT UPDATE (allocation) ON resource_reservations TO chmod777_worker;

-- Group only: no default password or login, no membership granted automatically.
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='chmod777_billing_consumer') THEN
   CREATE ROLE chmod777_billing_consumer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
 ELSIF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='chmod777_billing_consumer' AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)) THEN
   RAISE EXCEPTION 'Existing billing group has unsafe attributes';
 END IF;
END $$;
GRANT CONNECT ON DATABASE chmod777_dev TO chmod777_billing_consumer;
GRANT USAGE ON SCHEMA public TO chmod777_billing_consumer;
GRANT SELECT ON usage_events TO chmod777_billing_consumer;
GRANT SELECT, INSERT ON billing_delivery TO chmod777_billing_consumer;

-- 0006 maintenance: allow retention cleanup of expired ephemeral rows only.
-- Audit, usage, account, notification history and wallet/ledger rows remain undeletable.
GRANT DELETE ON password_reset_tokens, rate_buckets TO chmod777_app;
-- Only the separately authenticated worker writes its heartbeat.
GRANT SELECT ON worker_heartbeats TO chmod777_app;
GRANT SELECT, INSERT, UPDATE ON worker_heartbeats TO chmod777_worker;
