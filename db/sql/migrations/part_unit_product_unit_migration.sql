-- ============================================================================
-- part_unit：零件实例改锚 product_unit.id（不再锚 bc_assembly.product_serial）(2026-10-06)
--
-- 理由：多级装配链的底层（电池包）可能没有 bc_assembly/product_serial；
--       用 product_unit.id 对每一级都成立，且能直接连到 battery_id。
--       part_unit 当前 0 行，属干净改动。
-- 执行者：postgres（表 owner）。
-- ============================================================================

BEGIN;

ALTER TABLE part_unit DROP CONSTRAINT part_unit_product_serial_fkey;
DROP INDEX idx_part_unit_product_serial;
ALTER TABLE part_unit DROP COLUMN product_serial;
ALTER TABLE part_unit ADD COLUMN product_unit_id bigint NOT NULL;
ALTER TABLE part_unit ADD CONSTRAINT fk_part_unit_product_unit
    FOREIGN KEY (product_unit_id) REFERENCES product_unit(id) ON DELETE CASCADE;
CREATE INDEX idx_part_unit_product_unit ON part_unit(product_unit_id);

COMMIT;
