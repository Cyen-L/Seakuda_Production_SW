-- grant_app_privileges.sql
-- Grant the application role "seakuda" access to the existing production_db
-- objects. All tables and sequences are owned by "postgres", and "seakuda"
-- currently has no privileges at all (SELECT is denied), so this must be run
-- as postgres on the server:
--   sudo -u postgres psql -d production_db -f grant_app_privileges.sql
--
-- Least privilege: read/write data only -- no DDL, no TRUNCATE.
-- Drop DELETE if the application never removes rows.

GRANT USAGE ON SCHEMA "public" TO "seakuda";

GRANT SELECT, INSERT, UPDATE, DELETE
    ON ALL TABLES IN SCHEMA "public" TO "seakuda";

GRANT USAGE, SELECT
    ON ALL SEQUENCES IN SCHEMA "public" TO "seakuda";

-- Apply the same grants automatically to objects created later in this schema.
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public"
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "seakuda";
ALTER DEFAULT PRIVILEGES FOR ROLE "postgres" IN SCHEMA "public"
    GRANT USAGE, SELECT ON SEQUENCES TO "seakuda";
