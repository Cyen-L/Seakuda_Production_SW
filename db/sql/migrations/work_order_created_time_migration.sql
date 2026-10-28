-- work_order.created_time: when the order was opened, to the second, so a station can
-- offer the newest order first instead of whatever order the planner happened to return.
--
-- This replaces created_date (a `date`), which held the same thing for a few hours on
-- 2026-10-28. Nothing shipped read it - no station build, no cache, no result row - and a
-- day cannot order two orders opened the same day, which is the normal case on this line.
-- Existing rows are stamped with the moment this migration runs. They were backfilled the
-- same way when the column was a date, so no real creation time is being overwritten.
--
-- Applied to production_db on 2026-10-28. Idempotent: re-running it changes nothing.

BEGIN;

ALTER TABLE work_order DROP COLUMN IF EXISTS created_date;

ALTER TABLE work_order ADD COLUMN IF NOT EXISTS created_time timestamp with time zone;

UPDATE work_order SET created_time = now() WHERE created_time IS NULL;

-- New orders stamp themselves; no station and no wizard writes this column.
ALTER TABLE work_order ALTER COLUMN created_time SET DEFAULT now();
ALTER TABLE work_order ALTER COLUMN created_time SET NOT NULL;

COMMIT;

-- Verification: every existing row carries the migration moment, and the column is NOT NULL
-- defaulting to now().
--
--   SELECT id, product_model_id, status, created_time
--     FROM work_order ORDER BY created_time DESC, id DESC;
--
--   SELECT column_name, data_type, is_nullable, column_default
--     FROM information_schema.columns WHERE table_name = 'work_order';
