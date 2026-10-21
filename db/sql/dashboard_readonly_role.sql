-- dashboard_readonly_role.sql
-- Read-only database role for the Grafana (ops) and Metabase (business) dashboards.
-- Dashboards must NEVER have write access -> use this role, not seakuda.
--
-- Idempotent: safe to re-run to rotate the password or repair grants.
--
-- Run as postgres on the server (or from a machine that can reach it):
--   psql -h 192.168.100.2 -U postgres -d production_db \
--        -v dash_password='<password>' -f db/sql/dashboard_readonly_role.sql
--
-- Then point the dashboards at:  host 192.168.100.2  port 5432
--   database production_db   user dash_ro   password <the one you passed in>

\if :{?dash_password}
\else
\echo 'Missing psql variable. Pass: -v dash_password=<password>'
\quit
\endif

-- 1) create the login role if it does not exist, then set its password
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dash_ro') THEN
    CREATE ROLE dash_ro LOGIN;
  END IF;
END
$$;

ALTER ROLE dash_ro WITH LOGIN PASSWORD :'dash_password';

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

-- Let the ops dashboard see query text for sessions/statements of other users.
-- Read-only monitoring privilege; it does not grant access to table data.
GRANT pg_read_all_stats TO dash_ro;

-- Optional: cap how many connections the dashboards can consume
-- ALTER ROLE dash_ro CONNECTION LIMIT 5;

-- Verify (should print t for SELECT, f for INSERT/UPDATE/DELETE):
--   SELECT has_table_privilege('dash_ro','public.bs_result','SELECT')     AS can_read,
--          has_table_privilege('dash_ro','public.bs_result','INSERT')     AS can_insert,
--          has_table_privilege('dash_ro','public.bs_result','UPDATE')     AS can_update,
--          has_table_privilege('dash_ro','public.bs_result','DELETE')     AS can_delete;
