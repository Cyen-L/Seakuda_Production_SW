-- NOTE (2026-10-07): SUPERSEDED — do not run this against the migrated database.
--
-- Every column below belongs to the old shape: product_unit (id / battery_id)
-- and bc_assembly (product_serial / product_unit_id), with bs/pc/wd_result
-- .battery_id pointing at product_unit.battery_id. Those tables were replaced
-- by item / composition on 2026-10-07, and item_model_migration.sql now sets
-- the comments on the new columns (item.serial, composition.*, *_result.battery_id
-- -> item.serial). This file is kept only as history.
--
-- Column comments for the two identities of one unit.
--
-- A product_unit row is reached two ways: by id (part_unit, unit_subassembly,
-- bc_assembly hang off it) and, when the unit holds a battery, by battery_id
-- (bs/pc/wd_result reference it). Nothing in the schema said so, and the two
-- were read as if they meant the same thing.
--
-- Comments are metadata only: they change no data and can be dropped with
-- `COMMENT ON COLUMN x IS NULL`.
--
-- Run as postgres (the table owner):
--   psql -h 192.168.100.2 -U postgres -d production_db -f db/sql/migrations/comment_key_columns.sql

COMMENT ON COLUMN product_unit.id IS
    'Surrogate key of the unit. part_unit, unit_subassembly and bc_assembly reference this.';

COMMENT ON COLUMN product_unit.battery_id IS
    'The battery (a battery_model serial) this unit holds. BS creates the row and '
    'writes this column before the battery is built into anything; BC then attaches '
    'the printed product serial through bc_assembly. A battery belongs to exactly one '
    'unit (UNIQUE), so bs/pc/wd_result reach their unit through this column. NULL for '
    'a product that holds no battery (UPS, chargers, cradles, LCD) - such a unit has '
    'no battery test results of its own, its battery data is reached through the '
    'sub-assembly that does hold one.';

COMMENT ON COLUMN bc_assembly.product_serial IS
    'The serial printed on the assembled unit''s label. Maps to product_unit.id, which '
    'may already exist from BS (that row is found by product_unit.battery_id).';

COMMENT ON COLUMN bc_assembly.product_unit_id IS
    'The unit row the printed serial belongs to. One serial per unit (UNIQUE).';

COMMENT ON COLUMN bs_result.battery_id IS
    'The unit that holds this battery: product_unit.battery_id (unique - a battery is sorted once).';

COMMENT ON COLUMN pc_result.battery_id IS
    'The unit that holds this battery: product_unit.battery_id.';

COMMENT ON COLUMN wd_result.battery_id IS
    'The unit that holds this battery: product_unit.battery_id.';
