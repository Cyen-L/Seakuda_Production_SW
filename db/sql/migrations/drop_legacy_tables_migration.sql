-- drop_legacy_tables_migration.sql  (2026-10-20)
--
-- Retire the nine legacy_* tables kept as the rollback path for the
-- item/composition migration (2026-10-06). The migration is two weeks behind us, every
-- station has been writing the new shape since, and nothing reads them any more:
--
--   * no application code mentions legacy_* (grep over apps/ finds nothing)
--   * no view or rule depends on them; their only constraints are their own primary keys,
--     their foreign keys between themselves, and two pointing outward (legacy_product_unit
--     -> work_order, legacy_bc_assembly -> employee), which go with the tables
--
-- Row counts at the time of writing (2026-10-20), i.e. what this deletes:
--
--   legacy_product_unit           53      legacy_battery_model            2
--   legacy_product_part           13      legacy_product_subassembly      1
--   legacy_part                   11      legacy_bc_assembly              0
--   legacy_product                 7      legacy_part_unit                0
--                                         legacy_unit_subassembly         0
--
-- This is irreversible. Take a copy first - the nightly dump may be up to a day old:
--
--   sudo -u postgres pg_dump -d production_db -t 'legacy_*' \
--        -f /var/backups/postgresql/legacy_before_drop_20261020.dump -Fc
--
-- Then:
--
--   sudo -u postgres psql -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/drop_legacy_tables_migration.sql
--
-- Rollback: there is no SQL one. Restore the dump above (pg_restore -t 'legacy_*') into
-- this database, or rebuild them from the original migrations if they are ever needed
-- again - but the reason to drop them is that they are not.
--
-- schema.sql needs no change: these tables were deliberately left out of it from the
-- start, which is why a fresh database never had them.
--
-- After this, the planner still has no statistics for many tables (reltuples = -1). That
-- is a separate, safe follow-up, and it cannot live in this file because VACUUM is not
-- allowed inside a transaction block:
--
--   sudo -u postgres psql -d production_db -c "VACUUM (ANALYZE)"
--
-- Safe to re-run: IF EXISTS makes the second run a no-op.

BEGIN;

DROP TABLE IF EXISTS
    public.legacy_bc_assembly,
    public.legacy_part_unit,
    public.legacy_unit_subassembly,
    public.legacy_product_part,
    public.legacy_product_subassembly,
    public.legacy_product,
    public.legacy_battery_model,
    public.legacy_part,
    public.legacy_product_unit;

COMMIT;
