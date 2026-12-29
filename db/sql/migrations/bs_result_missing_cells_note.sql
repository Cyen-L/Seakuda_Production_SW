-- bs_result_missing_cells_note.sql  (2026-10-07)
--
-- Twenty bs_result rows carry no per-cell values: voltage and resistance are NULL. They are
-- historical leftovers, not a schema problem - and they must NOT be deleted:
--
--   * bs_result is what records that a battery went through BS. BS has no verdict
--     (a row reaching the table counts as a pass), so the row itself is the evidence.
--   * four of those rows already have a pc_result on the same serial, and PC refuses a unit
--     with no BS row - deleting them would make those units un-processable.
--
-- Adding NOT NULL would have forced an empty array ('{}' = "zero cells measured"), which is
-- not what happened either. So the fix is to say in the database what NULL means here, and to
-- leave the data alone.
--
-- Comments only: no data is touched, and `COMMENT ON COLUMN ... IS NULL` undoes it.
--
-- Run as postgres:
--   psql -h 192.168.100.2 -U postgres -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/bs_result_missing_cells_note.sql

COMMENT ON COLUMN bs_result.voltage IS
    'Per-cell voltages, one per cell (see battery_spec.cell_count). NULL means this row
     carries no per-cell data - 20 historical rows as of 2026-10-07. The row still means the
     battery went through BS: BS has no verdict, the row itself is the evidence, and PC
     checks for its existence. Do not delete such a row.';

COMMENT ON COLUMN bs_result.resistance IS
    'Per-cell resistances. NULL exactly when voltage is NULL, and for the same reason: the
     row records that the battery passed BS without per-cell values.';
