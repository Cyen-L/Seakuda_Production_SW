-- drop_master_config_tables_migration.sql  (2026-10-20)
--
-- battery_spec and serial_rule have moved into the software, so the tables go away:
--
--   battery_spec -> shared/data/battery_spec.json   (BS's limits, PC's cell count)
--   serial_rule  -> shared/serials.py               (the shape of a serial, a constant)
--
-- Why: they are *how the station tests*, not *what the line produced*. Keeping them in the
-- database let a limit change without a revision, which quietly rewrote the meaning of every
-- earlier bs_result row. In the software they are part of the release, so the revision a
-- result row carries now explains the row. This is the same decision that kept the HP/FT test
-- programs in config.ini (see db/docs/test_settings_proposal.md) and the reason the revision
-- ledger snapshots settings at all (db/docs/revision_policy.md).
--
-- What stays in the database: the catalogue (model / bom_line / model_battery). The database
-- says which models exist and what is built from what; the software says what to do with a
-- battery once it exists. shared/battery_specs.py checks the two against each other at
-- start-up, and db/ops/check_specs.py does the same from outside.
--
-- RUN THIS ONLY AFTER EVERY STATION HAS BEEN UPGRADED. The previous builds read these two
-- tables on every scan (BS and HP even cache them offline); against a database without them
-- they fail, and HP/BS would stop dead at the first scan. Order: build, deploy to all six
-- station PCs, confirm each starts and runs, and only then drop.
--
-- Rollback: no SQL one. `git show <commit>:db/sql/seed_master_data.sql` still carries the
-- three serial_rule rows and the two battery_spec rows, and the CREATE TABLE statements are
-- in the migration history plus schema.sql of an older commit; a nightly dump also has them.
--
-- Run as postgres (the tables are owned by postgres):
--   sudo -u postgres psql -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/drop_master_config_tables_migration.sql
--
-- Safe to re-run: IF EXISTS makes the second run a no-op.

BEGIN;

DROP TABLE IF EXISTS
    public.battery_spec,
    public.serial_rule;

COMMIT;
