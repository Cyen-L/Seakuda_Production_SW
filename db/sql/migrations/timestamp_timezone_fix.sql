-- Correct the timestamps that were written before the stations knew their zone.
--
-- Every produced_time / welding_time / created_at in the database was sent as a
-- local wall-clock string ('2026-10-07 11:21:23') into a timestamptz column while
-- the server's TimeZone was Etc/UTC, so PostgreSQL stored 11:21 UTC instead of
-- 03:21 UTC. Each value sits one station offset away from the moment it was
-- actually taken. Nothing looks wrong inside the database - the labels are local
-- time - but the values are wrong as instants, which shows up the moment they are
-- compared with the database clock (backup times, cron, dashboards) or read in
-- another zone.
--
-- The apps now set `-c timezone=Asia/Kuala_Lumpur` when they connect, so new rows
-- are stored correctly. This brings the existing rows in line.
--
-- Malaysia has no daylight saving, so a fixed 8 hours is exact. If the station is
-- ever moved to another zone, change the interval here and in the apps.
--
-- Reversible: run the same statements with `+` instead of `-`.
--
-- Check it first (read only):
--   SELECT count(*), min(produced_time), max(produced_time) FROM bs_result;
--
-- Run as postgres (the table owner):
--   psql -h 192.168.100.2 -U postgres -d production_db -f db/sql/migrations/timestamp_timezone_fix.sql

BEGIN;

UPDATE bs_result  SET produced_time = produced_time - interval '8 hours'
 WHERE produced_time IS NOT NULL;
UPDATE pc_result  SET produced_time = produced_time - interval '8 hours'
 WHERE produced_time IS NOT NULL;
UPDATE wd_result  SET produced_time = produced_time - interval '8 hours'
 WHERE produced_time IS NOT NULL;
UPDATE wd_detail  SET welding_time  = welding_time  - interval '8 hours'
 WHERE welding_time IS NOT NULL;
UPDATE bc_assembly SET created_at   = created_at   - interval '8 hours'
 WHERE created_at IS NOT NULL;
UPDATE fc_result  SET produced_time = produced_time - interval '8 hours'
 WHERE produced_time IS NOT NULL;

COMMIT;
