-- metabase_app_db.sql
-- Application database for Metabase itself (dashboard definitions, users, settings).
-- Using PostgreSQL instead of the default H2 file keeps Metabase's state inside the
-- existing backup chain and avoids H2 corruption.
--
-- Idempotent: safe to re-run to rotate the password or repair ownership.
--
-- Run as postgres (connect to a maintenance database, not the target):
--   psql -h 192.168.100.2 -U postgres -d postgres \
--        -v app_password='<password>' -f db/sql/metabase_app_db.sql
--
-- Metabase then connects with:
--   MB_DB_TYPE=postgres  MB_DB_HOST=192.168.100.2  MB_DB_PORT=5432
--   MB_DB_DBNAME=metabase_app  MB_DB_USER=metabase_app  MB_DB_PASS=<password>

\if :{?app_password}
\else
\echo 'Missing psql variable. Pass: -v app_password=<password>'
\quit
\endif

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'metabase_app') THEN
    CREATE ROLE metabase_app LOGIN;
  END IF;
END
$$;

ALTER ROLE metabase_app WITH LOGIN PASSWORD :'app_password';

SELECT 'CREATE DATABASE metabase_app OWNER metabase_app'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'metabase_app')
\gexec

ALTER DATABASE metabase_app OWNER TO metabase_app;
