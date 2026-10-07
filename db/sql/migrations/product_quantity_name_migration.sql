-- ============================================================================
-- product_part.qty → quantity；product 增加 name  (2026-10-06)
--
-- 承接同日的 product_part_migration.sql：
--   1) product_part.qty 改名为 quantity（与库内其它列的全称命名风格一致）
--   2) product 增加 name：成品/半成品名称（可空，与 battery_model.name 一致）
--
-- 执行者：postgres（表 owner）。
-- ============================================================================

BEGIN;

ALTER TABLE product_part RENAME COLUMN qty TO quantity;
ALTER TABLE product ADD COLUMN name varchar(255);

COMMIT;
