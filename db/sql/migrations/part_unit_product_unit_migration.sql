-- ============================================================================
-- part_unit: part instances anchor to product_unit.id instead of
-- bc_assembly.product_serial  (2026-10-06)
--
-- Reason: the bottom level of a multi-level assembly chain (the battery pack)
--         may have no bc_assembly/product_serial; product_unit.id exists at
--         every level and connects directly to battery_id.
--         part_unit is currently empty (0 rows), so this is a clean change.
-- Run as postgres (table owner).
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
