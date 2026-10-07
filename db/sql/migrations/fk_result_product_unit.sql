-- fk_result_product_unit.sql
-- Adds the missing result -> product_unit foreign keys.
--
-- Context: this was deliberately left out earlier due to a MISUNDERSTANDING --
-- the "registered later" concern applies to bc_assembly.product_serial, NOT to
-- product_unit. product_unit is always created first, then BS/PC/WD results are
-- written, so these FKs are valid and should exist.
--
-- Run as postgres on the server:
--   sudo -u postgres psql -d production_db -f fk_result_product_unit.sql
--
-- Pre-checked (2026-10-05): 0 orphan rows -- every bs/pc/wd_result.battery_id
-- already exists in product_unit, so validation will pass.
--
-- ON DELETE NO ACTION: protects test data -- a unit that has results cannot be
-- deleted (bc_assembly still cascades; the results block the unit deletion).

BEGIN;

ALTER TABLE "bs_result" ADD CONSTRAINT "fk_bs_result_product_unit"
    FOREIGN KEY ("battery_id") REFERENCES "product_unit"("battery_id")
    ON UPDATE NO ACTION ON DELETE NO ACTION;

ALTER TABLE "pc_result" ADD CONSTRAINT "fk_pc_result_product_unit"
    FOREIGN KEY ("battery_id") REFERENCES "product_unit"("battery_id")
    ON UPDATE NO ACTION ON DELETE NO ACTION;

ALTER TABLE "wd_result" ADD CONSTRAINT "fk_wd_result_product_unit"
    FOREIGN KEY ("battery_id") REFERENCES "product_unit"("battery_id")
    ON UPDATE NO ACTION ON DELETE NO ACTION;

COMMIT;

-- Pre-flight (should return 0 rows before running):
--   SELECT b.battery_id FROM bs_result b
--    LEFT JOIN product_unit pu ON pu.battery_id=b.battery_id WHERE pu.id IS NULL
--   UNION ALL
--   SELECT p.battery_id FROM pc_result p
--    LEFT JOIN product_unit pu ON pu.battery_id=p.battery_id WHERE pu.id IS NULL
--   UNION ALL
--   SELECT w.battery_id FROM wd_result w
--    LEFT JOIN product_unit pu ON pu.battery_id=w.battery_id WHERE pu.id IS NULL;
