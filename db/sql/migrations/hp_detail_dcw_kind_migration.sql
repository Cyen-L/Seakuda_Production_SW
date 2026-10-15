-- hp_detail_dcw_kind_migration.sql  (2026-10-15)
--
-- hp_detail.test_kind gains a third function: DCW, a DC withstand.
--
-- The withstand station (SkSB_HP) used to be AC-only by construction, because the app
-- carried the programme itself, so the column's CHECK listed ACW and GB. The step is now
-- configured per station in config.ini (apps/SkSB_HP/config.ini, [hipot] kind = ...), which
-- lets a station run a DC withstand instead, and the recorded kind has to be able to say
-- so. ACW and GB keep their meaning and their units.
--
-- Only the CHECK and the column notes change: no row is touched and every existing row
-- stays valid.
--
-- Rollback (a DCW row has to be dealt with first - the old CHECK would reject it):
--   UPDATE public.hp_detail SET test_kind = 'ACW' WHERE test_kind = 'DCW';
--   ALTER TABLE public.hp_detail DROP CONSTRAINT ck_hp_detail_test_kind;
--   ALTER TABLE public.hp_detail ADD CONSTRAINT ck_hp_detail_test_kind
--       CHECK (test_kind IN ('ACW', 'GB'));
--   (and put the old COMMENT statements back from hipot_tables_migration.sql)
--
-- Run as postgres on the server (tables are owned by postgres; seakuda cannot run DDL):
--   sudo -u postgres psql -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/hp_detail_dcw_kind_migration.sql

ALTER TABLE public.hp_detail DROP CONSTRAINT IF EXISTS ck_hp_detail_test_kind;
ALTER TABLE public.hp_detail ADD CONSTRAINT ck_hp_detail_test_kind
    CHECK (test_kind IN ('ACW', 'DCW', 'GB'));

COMMENT ON TABLE public.hp_detail IS
    'One row per HiPot step. ACW = AC withstand (high voltage), DCW = DC withstand, GB = '
    'ground bond (earth continuity); ck_hp_detail_test_kind holds the list. Units differ by '
    'kind, see the column notes.';
COMMENT ON COLUMN public.hp_detail.test_kind IS
    'ACW (AC withstand), DCW (DC withstand) or GB (ground bond).';
COMMENT ON COLUMN public.hp_detail.set_value IS
    'ACW/DCW: applied voltage in kV. GB: applied current in A.';
COMMENT ON COLUMN public.hp_detail.high_limit IS
    'ACW/DCW: leakage-current high limit in mA. GB: resistance high limit in mΩ.';
COMMENT ON COLUMN public.hp_detail.measured_value IS
    'ACW/DCW: measured leakage current in mA. GB: measured ground resistance in mΩ.';
