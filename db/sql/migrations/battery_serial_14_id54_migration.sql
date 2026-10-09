-- battery_serial_14_id54_migration.sql  (2026-10-09)
--
-- The eleventh row of that batch. battery_serial_14_migration.sql rewrote item.id 55..64 and
-- left id 54 (1700040026100000) alone because it was outside the ten it was asked for. That
-- is now confirmed, so it gets the same treatment: replace the stray run of digits and drop
-- to the 14 digits a battery serial has.
--
--   1700040026100000  ->  17000499990000
--
-- Same shape as the migration it follows, and for the same reason: the five foreign keys
-- onto item.serial are NO ACTION, so the parent and its children cannot be rewritten in
-- either order. They are made deferrable for this transaction, checked at COMMIT, and put
-- back - the schema is left as it was.
--
-- After this, every item in the database has a serial of the length its kind calls for
-- (14 for a battery), except the hand-typed pre-production rows from September.
--
-- Backup taken before applying: backups/backup_pre_battery_14_id54.dump
--
-- Run as postgres (the table owner):
--   psql -h 192.168.100.2 -U postgres -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/battery_serial_14_id54_migration.sql

BEGIN;

ALTER TABLE bs_result ALTER CONSTRAINT fk_bs_result_item DEFERRABLE;
ALTER TABLE pc_result ALTER CONSTRAINT fk_pc_result_item DEFERRABLE;
ALTER TABLE wd_result ALTER CONSTRAINT fk_wd_result_item DEFERRABLE;
ALTER TABLE fc_result ALTER CONSTRAINT fk_fc_result_item DEFERRABLE;
ALTER TABLE hp_result ALTER CONSTRAINT fk_hp_result_item DEFERRABLE;
SET CONSTRAINTS ALL DEFERRED;

-- Children first, while item still holds the old serial.
UPDATE bs_result SET battery_id = replace(battery_id, '002610', '9999')
 WHERE battery_id IN (SELECT serial FROM item WHERE id = 54);
UPDATE pc_result SET battery_id = replace(battery_id, '002610', '9999')
 WHERE battery_id IN (SELECT serial FROM item WHERE id = 54);
UPDATE wd_result SET battery_id = replace(battery_id, '002610', '9999')
 WHERE battery_id IN (SELECT serial FROM item WHERE id = 54);
UPDATE hp_result SET product_serial = replace(product_serial, '002610', '9999')
 WHERE product_serial IN (SELECT serial FROM item WHERE id = 54);

UPDATE item SET serial = replace(serial, '002610', '9999') WHERE id = 54;

COMMIT;

-- Back to enforced row by row, as they were.
ALTER TABLE bs_result ALTER CONSTRAINT fk_bs_result_item NOT DEFERRABLE;
ALTER TABLE pc_result ALTER CONSTRAINT fk_pc_result_item NOT DEFERRABLE;
ALTER TABLE wd_result ALTER CONSTRAINT fk_wd_result_item NOT DEFERRABLE;
ALTER TABLE fc_result ALTER CONSTRAINT fk_fc_result_item NOT DEFERRABLE;
ALTER TABLE hp_result ALTER CONSTRAINT fk_hp_result_item NOT DEFERRABLE;
