-- ============================================================================
-- product_part.qty → quantity; product gains name  (2026-10-06)
--
-- Follow-up to the same day's product_part_migration.sql:
--   1) Rename product_part.qty to quantity (matches the full-word column
--      naming used elsewhere in the database).
--   2) Add product.name: the finished/semi-finished product name (nullable,
--      consistent with battery_model.name).
--
-- Run as postgres (table owner).
-- ============================================================================

BEGIN;

ALTER TABLE product_part RENAME COLUMN qty TO quantity;
ALTER TABLE product ADD COLUMN name varchar(255);

COMMIT;
