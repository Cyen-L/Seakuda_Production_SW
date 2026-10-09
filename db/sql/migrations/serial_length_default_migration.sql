-- serial_length_default_migration.sql  (2026-10-09)
--
-- The product serial is 20 digits, not 23 - and a length of 0 now means "use the default".
--
--   1. serial_rule said product = 23. The printed product code is 20 digits. Nothing has
--      to be re-labelled: there is no product item in the database yet (every row in item
--      is a battery), so no serial that exists disagrees with the new length.
--
--   2. A length of 0 now means "I do not pin this kind's length - use the default":
--      part 16, battery 16, product 20. The default lives in shared/serials.py, which every
--      station already reads its rules with, so BC, BS and HP resolve 0 the same way
--      without any of them being told about it. A value that is not 0 wins, as before.
--
-- Backup taken before applying: backups/backup_pre_serial_length_default.dump
--
-- Rollback: UPDATE serial_rule SET length = 23 WHERE kind = 'product'; and drop/re-add the
-- old CHECK - or restore the backup above.
--
-- Run as postgres (the table owner):
--   psql -h 192.168.100.2 -U postgres -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/serial_length_default_migration.sql

BEGIN;

-- 0 = "use the default"; any other value is the length itself.
ALTER TABLE serial_rule DROP CONSTRAINT serial_rule_check;
ALTER TABLE serial_rule ADD CONSTRAINT serial_rule_length_check
    CHECK (length = 0 OR (length >= prefix_length AND length <= 64));

COMMENT ON COLUMN serial_rule.length IS
    'How many digits a serial of this kind has. 0 means "use the default" - part 16, '
    'battery 16, product 20, as shared/serials.py resolves it; any other value is used as '
    'it stands.';

UPDATE serial_rule SET length = 20 WHERE kind = 'product' AND length = 23;

-- The HiPot tables describe the same code, so their comment follows it.
COMMENT ON COLUMN hp_result.product_serial IS
    'item.serial of the product under test (20 digits, assigned by BC).';

COMMIT;
