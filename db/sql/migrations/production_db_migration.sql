-- production_db migration
-- Applies the schema changes agreed in the 2026-10-05 design review to an
-- already-created database. The base schema uses CREATE TABLE IF NOT EXISTS,
-- so re-running the DDL file does NOT update existing tables -- use this script.
--
-- Run against production_db as the TABLE OWNER. On this deployment all tables
-- and sequences are owned by "postgres", and the app role "seakuda" has no
-- table privileges (SELECT is denied), so run it on the server as postgres
-- (peer auth, no password needed):
--   sudo -u postgres psql -d production_db -f production_db_migration.sql
--
-- The migration runs in a single transaction: if any step fails, nothing is
-- committed.

BEGIN;

-- 1. pc_result: rename check_time -> produced_time (unify time column naming)
ALTER TABLE "pc_result" RENAME COLUMN "check_time" TO "produced_time";

-- 2. product: guard against misconfigured limits / cell_count.
--    NULL still passes (these columns are intentionally nullable).
ALTER TABLE "product"
    ADD CONSTRAINT "ck_product_cell_count"
        CHECK ("cell_count" > 0),
    ADD CONSTRAINT "ck_product_voltage_limit"
        CHECK ("voltage_upper_limit" > "voltage_lower_limit"),
    ADD CONSTRAINT "ck_product_resistance_limit"
        CHECK ("resistance_upper_limit" > "resistance_lower_limit");

-- 3. part_unit: a physical part instance can only be mounted once.
ALTER TABLE "part_unit"
    ADD CONSTRAINT "uq_part_unit_part" UNIQUE ("part_id");

COMMIT;

-- ---------------------------------------------------------------------------
-- Optional pre-flight checks
-- Run these BEFORE the migration if you are not sure the current data already
-- satisfies the new constraints. Every query must return zero rows, otherwise
-- the corresponding ALTER ... will fail.
-- ---------------------------------------------------------------------------
--   SELECT * FROM "product" WHERE "cell_count" <= 0;
--   SELECT * FROM "product"
--    WHERE "voltage_upper_limit" <= "voltage_lower_limit"
--       OR "resistance_upper_limit" <= "resistance_lower_limit";
--   SELECT "part_id", count(*) FROM "part_unit"
--    GROUP BY "part_id" HAVING count(*) > 1;

-- ---------------------------------------------------------------------------
-- Rollback (reverses this migration)
-- ---------------------------------------------------------------------------
--   BEGIN;
--   ALTER TABLE "part_unit" DROP CONSTRAINT "uq_part_unit_part";
--   ALTER TABLE "product"
--       DROP CONSTRAINT "ck_product_resistance_limit",
--       DROP CONSTRAINT "ck_product_voltage_limit",
--       DROP CONSTRAINT "ck_product_cell_count";
--   ALTER TABLE "pc_result" RENAME COLUMN "produced_time" TO "check_time";
--   COMMIT;
