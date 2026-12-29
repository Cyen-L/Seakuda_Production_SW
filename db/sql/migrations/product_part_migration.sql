-- ============================================================================
-- product_part / part / part_unit refactor  (2026-10-06)
--
-- Meaning corrected:
--   part        = part "model" catalog (was treated as instances, now a model: id + name)
--   product_part= BOM: which part models a product contains, and how many
--   part_unit   = part "instance" (the scanned barcode), registered at the assembly
--                 station (BC) and attached to the assembly record bc_assembly(product_serial)
--
-- Precondition: part / part_unit / bc_assembly are all empty (0 rows), product has 3 rows.
--
-- Run as postgres (table owner); seakuda can only run DML.
--   sudo -u postgres psql -d production_db < product_part_migration.sql
-- ============================================================================

BEGIN;

-- 1) Make part a "model catalog": the old model_id really meant a category id,
--    so it is renamed to name (the part name).
ALTER TABLE part RENAME COLUMN model_id TO name;
ALTER TABLE part ALTER COLUMN name SET NOT NULL;

-- 2) product_part: the BOM (product -> part model) with a quantity.
CREATE TABLE product_part (
    product_id varchar(255) NOT NULL REFERENCES product(id) ON DELETE CASCADE,
    part_id    varchar(255) NOT NULL REFERENCES part(id),
    qty        integer      NOT NULL DEFAULT 1,
    PRIMARY KEY (product_id, part_id),
    CONSTRAINT ck_product_part_qty CHECK (qty > 0)
);
CREATE INDEX idx_product_part_part ON product_part(part_id);

-- 3) Make part_unit an "instance" table anchored to the assembly record
--    (product_serial) instead of product_unit.
--    Note: part is now a model and one model is used in many units, so the old
--    UNIQUE(part_id) has to go; "each instance is used once" is guaranteed by
--    the primary key part_unit.id (the part barcode).
ALTER TABLE part_unit DROP CONSTRAINT uq_part_unit_part;
ALTER TABLE part_unit DROP CONSTRAINT fk_part_unit_product_unit;
DROP INDEX idx_part_unit_product_unit;
ALTER TABLE part_unit DROP COLUMN product_unit_id;
ALTER TABLE part_unit ADD COLUMN product_serial varchar(255) NOT NULL
    REFERENCES bc_assembly(product_serial) ON DELETE CASCADE;
CREATE INDEX idx_part_unit_product_serial ON part_unit(product_serial);

COMMIT;
