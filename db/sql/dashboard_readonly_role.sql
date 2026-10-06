-- dashboard_readonly_role.sql
-- Read-only database role for the Grafana (ops) and Metabase (business) dashboards.
-- Dashboards must NEVER have write access -> use this role, not seakuda.
--
-- Run as postgres on the server:
--   sudo -u postgres psql -d production_db -f dashboard_readonly_role.sql
--
-- Then point the dashboards at:  host 192.168.100.2  port 5432
--   database production_db   user dash_ro   password <the one you set below>

-- 1) create the login role (CHANGE the password)
CREATE ROLE dash_ro WITH LOGIN PASSWORD 'CHANGE_ME_strong_password';

-- 2) read-only access to everything now ...
GRANT USAGE ON SCHEMA public TO dash_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO dash_ro;

-- ... and to tables created later by postgres
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT SELECT ON TABLES TO dash_ro;

-- 3) hardening: dashboards can't write, and can't run runaway queries
ALTER ROLE dash_ro SET default_transaction_read_only = on;
ALTER ROLE dash_ro SET statement_timeout = '30s';
ALTER ROLE dash_ro SET idle_in_transaction_session_timeout = '60s';

-- Optional: cap how many connections the dashboards can consume
-- ALTER ROLE dash_ro CONNECTION LIMIT 5;

-- Verify (should print t for SELECT, f for INSERT/UPDATE/DELETE):
--   SELECT has_table_privilege('dash_ro','public.bs_result','SELECT')     AS can_read,
--          has_table_privilege('dash_ro','public.bs_result','INSERT')     AS can_insert,
--          has_table_privilege('dash_ro','public.bs_result','UPDATE')     AS can_update,
--          has_table_privilege('dash_ro','public.bs_result','DELETE')     AS can_delete;
