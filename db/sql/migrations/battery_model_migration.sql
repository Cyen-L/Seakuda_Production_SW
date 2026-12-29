-- battery_model_migration.sql
-- Split the battery model (specs / limits) out of product into battery_model;
-- product becomes the definition of a finished/semi-finished product.
-- Runs in one transaction, so a failure rolls everything back.
--
-- Run as postgres on the server:
--   sudo -u postgres psql -d production_db < battery_model_migration.sql
--   (use < redirection, not -f ~/xxx.sql - postgres cannot read the home dir)
--
-- WARNING: back up first - the database holds production data:
--   sudo /usr/local/bin/backup_production_db.sh
--
-- Pre-check (each query should return 0 rows):
--   SELECT id FROM product WHERE id NOT IN ('BAT360-8','BUB40-30');
--   SELECT id, product_id FROM work_order WHERE product_id NOT IN ('BAT360-8','BUB40-30');
--   SELECT count(*) FROM product_unit WHERE wo_id IS NULL;

BEGIN;

-- ---------------------------------------------------------------------------
-- 1) Battery model table
-- ---------------------------------------------------------------------------
CREATE TABLE "battery_model" (
    "id" VARCHAR(255) NOT NULL,
    "name" VARCHAR(255),
    "cell_count" INTEGER NOT NULL,
    "voltage_upper_limit" DECIMAL(10,4) NOT NULL,
    "voltage_lower_limit" DECIMAL(10,4) NOT NULL,
    "resistance_upper_limit" DECIMAL(10,4) NOT NULL,
    "resistance_lower_limit" DECIMAL(10,4) NOT NULL,
    "holding_duration" DECIMAL(10,4) NOT NULL,
    "voltage_range_threshold" DECIMAL(10,4) NOT NULL,
    "resistance_range_threshold" DECIMAL(10,4) NOT NULL,
    PRIMARY KEY ("id"),
    CONSTRAINT "ck_battery_model_cell_count" CHECK ("cell_count" > 0),
    CONSTRAINT "ck_battery_model_voltage"    CHECK ("voltage_upper_limit" > "voltage_lower_limit"),
    CONSTRAINT "ck_battery_model_resistance" CHECK ("resistance_upper_limit" > "resistance_lower_limit")
);

-- ---------------------------------------------------------------------------
-- 2) Seed one battery model per existing product row
--    (name = old product id, id = new model number)
-- ---------------------------------------------------------------------------
INSERT INTO "battery_model"
    ("id","name","cell_count",
     "voltage_upper_limit","voltage_lower_limit",
     "resistance_upper_limit","resistance_lower_limit",
     "holding_duration","voltage_range_threshold","resistance_range_threshold")
SELECT CASE "id" WHEN 'BAT360-8' THEN '170004'
                 WHEN 'BUB40-30' THEN '170000'
                 ELSE "id" END,
       "id",
       "cell_count","voltage_upper_limit","voltage_lower_limit",
       "resistance_upper_limit","resistance_lower_limit",
       "holding_duration","voltage_range_threshold","resistance_range_threshold"
FROM "product";

-- ---------------------------------------------------------------------------
-- 3) Turn product into the finished/semi-finished product definition
-- ---------------------------------------------------------------------------
ALTER TABLE "product" ADD COLUMN "battery_model_id" VARCHAR(255);

-- Drop the 8 spec columns first, otherwise the new product rows would hit the
-- NOT NULL constraints.
ALTER TABLE "product"
    DROP COLUMN "cell_count",
    DROP COLUMN "voltage_upper_limit",
    DROP COLUMN "voltage_lower_limit",
    DROP COLUMN "resistance_upper_limit",
    DROP COLUMN "resistance_lower_limit",
    DROP COLUMN "holding_duration",
    DROP COLUMN "voltage_range_threshold",
    DROP COLUMN "resistance_range_threshold";

-- Insert the 3 products (170000/170004 are intermediate products that share the
-- model number; 905021 is another finished product).
INSERT INTO "product" ("id","battery_model_id") VALUES
    ('905021','170004'),
    ('170000','170000'),
    ('170004','170004');

-- ---------------------------------------------------------------------------
-- 4) Point work orders at the new product ids (only possible after the new
--    product rows exist)
-- ---------------------------------------------------------------------------
UPDATE "work_order" SET "product_id" = '905021' WHERE "id" = '260004';
UPDATE "work_order" SET "product_id" = '170000' WHERE "id" = 'WO_BAT04';
UPDATE "work_order" SET "product_id" = '170004' WHERE "id" = 'WO_BAT28';

-- ---------------------------------------------------------------------------
-- 5) Delete the old product rows (BAT360-8 / BUB40-30), then add the FK
-- ---------------------------------------------------------------------------
DELETE FROM "product" WHERE "id" IN ('BAT360-8','BUB40-30');
ALTER TABLE "product" ADD CONSTRAINT "fk_product_battery_model"
    FOREIGN KEY ("battery_model_id") REFERENCES "battery_model"("id");

-- ---------------------------------------------------------------------------
-- 6) Grants (tables are owned by postgres; the app uses seakuda)
-- ---------------------------------------------------------------------------
GRANT SELECT, INSERT, UPDATE, DELETE ON "battery_model" TO "seakuda";

-- Note: this script once added bs_result.pass (snapshot verdict) and the view
--     v_bs_verdict; both were later removed after confirming that BS = Battery
--     Sorting needs no verdict - this script no longer creates them.

COMMIT;

-- If the dashboard read-only role dash_ro is created later, remember:
--   GRANT SELECT ON "battery_model" TO dash_ro;
