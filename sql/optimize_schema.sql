-- optimize_schema.sql
-- Schema optimizations agreed on 2026-10-05:
--   1) correctness  : employee.fc_access / employee.active, product limits NOT NULL,
--                     fc_result UNIQUE(product_serial, produced_time) for retry idempotency
--   2) performance  : time-range indexes
--   3) normalization: id columns INTEGER -> BIGINT, wd_detail constraints
--
-- Run as postgres on the server (tables are owned by postgres; seakuda cannot DDL):
--   sudo -u postgres psql -d production_db -f optimize_schema.sql
--
-- Single transaction: all-or-nothing. Existing data was pre-checked and complies.
-- If any step fails, nothing is committed -- paste the error back for a fix.

BEGIN;

-- ===========================================================================
-- 1) Correctness
-- ===========================================================================

-- FC station access flag + soft-disable flag on employee
ALTER TABLE "employee" ADD COLUMN IF NOT EXISTS "fc_access" BOOLEAN;
ALTER TABLE "employee" ADD COLUMN IF NOT EXISTS "active" BOOLEAN NOT NULL DEFAULT true;

-- product BS parameters must not be NULL (a NULL silently disables a BS check)
ALTER TABLE "product"
    ALTER COLUMN "cell_count"                SET NOT NULL,
    ALTER COLUMN "voltage_upper_limit"       SET NOT NULL,
    ALTER COLUMN "voltage_lower_limit"       SET NOT NULL,
    ALTER COLUMN "resistance_upper_limit"    SET NOT NULL,
    ALTER COLUMN "resistance_lower_limit"    SET NOT NULL,
    ALTER COLUMN "holding_duration"          SET NOT NULL,
    ALTER COLUMN "voltage_range_threshold"   SET NOT NULL,
    ALTER COLUMN "resistance_range_threshold" SET NOT NULL;

-- FC retry idempotency. NOTE: the client MUST send produced_time (its own test
-- time), otherwise a retry gets a new server timestamp and is not deduplicated.
ALTER TABLE "fc_result"
    ADD CONSTRAINT "uq_fc_result_serial_time" UNIQUE ("product_serial", "produced_time");

-- ===========================================================================
-- 2) Performance: time-range indexes for daily reports / statistics
--    (a (battery_id, produced_time) composite is pointless: battery_id is UNIQUE)
-- ===========================================================================
CREATE INDEX IF NOT EXISTS "idx_bs_result_produced_time" ON "bs_result" ("produced_time");
CREATE INDEX IF NOT EXISTS "idx_pc_result_produced_time" ON "pc_result" ("produced_time");
CREATE INDEX IF NOT EXISTS "idx_wd_result_produced_time" ON "wd_result" ("produced_time");
-- superseded by uq_fc_result_serial_time (index on product_serial, produced_time)
DROP INDEX IF EXISTS "idx_fc_result_serial";

-- ===========================================================================
-- 3) Normalization
-- ===========================================================================

-- widen surrogate ids (identity sequences are re-typed automatically)
ALTER TABLE "bs_result"  ALTER COLUMN "id" TYPE BIGINT;
ALTER TABLE "pc_result"  ALTER COLUMN "id" TYPE BIGINT;
ALTER TABLE "wd_result"  ALTER COLUMN "id" TYPE BIGINT;
ALTER TABLE "wd_detail"  ALTER COLUMN "wd_result_id" TYPE BIGINT;
ALTER TABLE "fc_result"  ALTER COLUMN "id" TYPE BIGINT;
ALTER TABLE "fc_detail"  ALTER COLUMN "fc_result_id" TYPE BIGINT;

-- wd_detail: constrain result vocabulary + key columns NOT NULL
ALTER TABLE "wd_detail"
    ADD CONSTRAINT "ck_wd_detail_result" CHECK ("result" IN ('OK', 'NG'));
ALTER TABLE "wd_detail"
    ALTER COLUMN "welding_location" SET NOT NULL,
    ALTER COLUMN "welding_time"     SET NOT NULL,
    ALTER COLUMN "x_coordinate"     SET NOT NULL,
    ALTER COLUMN "y_coordinate"     SET NOT NULL,
    ALTER COLUMN "z_coordinate"     SET NOT NULL,
    ALTER COLUMN "r_coordinate"     SET NOT NULL;

COMMIT;
