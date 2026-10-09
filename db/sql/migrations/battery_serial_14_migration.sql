-- battery_serial_14_migration.sql  (2026-10-09)
--
-- A battery serial is 14 digits, and ten rows that were entered with a stray 0 are fixed
-- to match.
--
--   1. serial_rule said battery = 16. The batteries the line actually carries are 14:
--      <6-digit model><9999><4-digit sequence>, e.g. 17000099990000. The rows registered
--      on 2026-10-01 and before already have that shape - it was the length that was wrong.
--
--   2. Ten rows (item.id 55..64, registered 2026-10-08/09) were entered with extra
--      characters: 1700000026100008 instead of 17000099990008. Replacing that run of
--      digits fixes them, and drops each one to the 14 digits a battery serial has.
--
-- ONE ROW IS DELIBERATELY LEFT ALONE: id 54 (1700040026100000). It carries the same
-- mistake, but it is the eleventh row of that batch and was not one of the ten asked for.
-- Its rewritten form (17000499990000) is free, so it can be done whenever that is
-- confirmed - until then it is the only item whose serial is not 14 digits.
--
-- The foreign keys onto item.serial are NO ACTION, i.e. checked row by row, so a parent and
-- its children cannot be rewritten in either order while they are enforced. They are made
-- deferrable for this transaction only, checked at COMMIT, and put back afterwards - the
-- schema is left exactly as it was.
--
-- Backup taken before applying: backups/backup_pre_battery_14.dump
--
-- Run as postgres (the table owner):
--   psql -h 192.168.100.2 -U postgres -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/battery_serial_14_migration.sql

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. The rows entered with a stray run of digits
-- ---------------------------------------------------------------------------
ALTER TABLE bs_result ALTER CONSTRAINT fk_bs_result_item DEFERRABLE;
ALTER TABLE pc_result ALTER CONSTRAINT fk_pc_result_item DEFERRABLE;
ALTER TABLE wd_result ALTER CONSTRAINT fk_wd_result_item DEFERRABLE;
ALTER TABLE fc_result ALTER CONSTRAINT fk_fc_result_item DEFERRABLE;
ALTER TABLE hp_result ALTER CONSTRAINT fk_hp_result_item DEFERRABLE;
SET CONSTRAINTS ALL DEFERRED;

-- The children first, while item still holds the old serials (the IN-list is the old
-- values, because this runs before the item update below).
UPDATE bs_result SET battery_id = replace(battery_id, '002610', '9999')
 WHERE battery_id IN (SELECT serial FROM item WHERE id BETWEEN 55 AND 64);
UPDATE pc_result SET battery_id = replace(battery_id, '002610', '9999')
 WHERE battery_id IN (SELECT serial FROM item WHERE id BETWEEN 55 AND 64);
UPDATE wd_result SET battery_id = replace(battery_id, '002610', '9999')
 WHERE battery_id IN (SELECT serial FROM item WHERE id BETWEEN 55 AND 64);
UPDATE hp_result SET product_serial = replace(product_serial, '002610', '9999')
 WHERE product_serial IN (SELECT serial FROM item WHERE id BETWEEN 55 AND 64);

UPDATE item SET serial = replace(serial, '002610', '9999') WHERE id BETWEEN 55 AND 64;

COMMIT;

-- Back to enforced row by row, as they were.
ALTER TABLE bs_result ALTER CONSTRAINT fk_bs_result_item NOT DEFERRABLE;
ALTER TABLE pc_result ALTER CONSTRAINT fk_pc_result_item NOT DEFERRABLE;
ALTER TABLE wd_result ALTER CONSTRAINT fk_wd_result_item NOT DEFERRABLE;
ALTER TABLE fc_result ALTER CONSTRAINT fk_fc_result_item NOT DEFERRABLE;
ALTER TABLE hp_result ALTER CONSTRAINT fk_hp_result_item NOT DEFERRABLE;

-- ---------------------------------------------------------------------------
-- 2. The rule: a battery serial has 14 digits, not 16
-- ---------------------------------------------------------------------------
BEGIN;

UPDATE serial_rule SET length = 14 WHERE kind = 'battery' AND length = 16;

COMMENT ON COLUMN serial_rule.length IS
    'How many digits a serial of this kind has. 0 means "use the default" - part 16, '
    'battery 14, product 20, as shared/serials.py resolves it; any other value is used as '
    'it stands.';

COMMIT;
