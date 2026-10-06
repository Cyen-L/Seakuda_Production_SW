-- ============================================================================
-- product_part / part / part_unit 重构  (2026-10-06)
--
-- 语义修正：
--   part        = 零件"型号"目录（原被当实例，现为型号：id + name）
--   product_part= BOM：哪些产品(成品)包含哪些零件型号、各多少个
--   part_unit   = 零件"实例"（扫描到的条码），在装配站(BC)登记，
--                 挂在组装记录 bc_assembly(product_serial) 上
--
-- 前置事实：part / part_unit / bc_assembly 当前均为 0 行，product 3 行。
--
-- 执行者：postgres（表 owner）。seakuda 只能 DML。
--   sudo -u postgres psql -d production_db < product_part_migration.sql
-- ============================================================================

BEGIN;

-- 1) part 改为"型号目录"：原来的 model_id 本意是 category id，现改名为 name (零件名)。
ALTER TABLE part RENAME COLUMN model_id TO name;
ALTER TABLE part ALTER COLUMN name SET NOT NULL;

-- 2) product_part：BOM（product -> 零件型号），带数量。
CREATE TABLE product_part (
    product_id varchar(255) NOT NULL REFERENCES product(id) ON DELETE CASCADE,
    part_id    varchar(255) NOT NULL REFERENCES part(id),
    qty        integer      NOT NULL DEFAULT 1,
    PRIMARY KEY (product_id, part_id),
    CONSTRAINT ck_product_part_qty CHECK (qty > 0)
);
CREATE INDEX idx_product_part_part ON product_part(part_id);

-- 3) part_unit 改为"实例"表，锚定到装配记录（product_serial），而不是 product_unit。
--    注意：part 现在是型号，一个型号会用于很多台，因此旧的 UNIQUE(part_id) 必须去掉；
--    "实例只装一次"由主键 part_unit.id（零件条码）保证。
ALTER TABLE part_unit DROP CONSTRAINT uq_part_unit_part;
ALTER TABLE part_unit DROP CONSTRAINT fk_part_unit_product_unit;
DROP INDEX idx_part_unit_product_unit;
ALTER TABLE part_unit DROP COLUMN product_unit_id;
ALTER TABLE part_unit ADD COLUMN product_serial varchar(255) NOT NULL
    REFERENCES bc_assembly(product_serial) ON DELETE CASCADE;
CREATE INDEX idx_part_unit_product_serial ON part_unit(product_serial);

COMMIT;
