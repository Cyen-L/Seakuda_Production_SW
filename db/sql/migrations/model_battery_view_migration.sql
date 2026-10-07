-- model_battery_view_migration.sql  (2026-10-07)
--
-- "Which battery does this model use, however deep it sits?" - answered once, as a view.
--
-- The stations used to ask that with a single-level join on bom_line, which answers it
-- only for a product the battery is a *direct* part of. UPS is not one of those: its BOM
-- holds a PCBA and a BUB, and the battery is inside the BUB. So BS could not offer a UPS
-- work order at all - and, worse, a battery registered against one would have been refused
-- by PC and WD, whose gate asks the same question of the same work order.
--
-- The question is asked in six places across three applications (BS decides which work
-- orders it offers, PC and WD refuse the units whose work order cannot have a battery).
-- That is exactly the shape that drifts, so the rule lives here - the same move as
-- serial_rule: the database holds the rule, every reader asks it.
--
-- The recursion terminates on its own: UNION (not UNION ALL) dedupes, so a BOM cycle
-- repeats rows instead of looping for ever.
--
-- A model with no battery under it simply has no row - that is what the callers test with
-- EXISTS / NOT EXISTS.
--
-- Rollback: DROP VIEW public.model_battery;
--
-- Run as postgres (the table owner):
--   psql -h 192.168.100.2 -U postgres -d production_db -v ON_ERROR_STOP=1 \
--        -f db/sql/migrations/model_battery_view_migration.sql

BEGIN;

CREATE VIEW public.model_battery AS
WITH RECURSIVE reach(model_id, battery_model_id) AS (
    -- a model the battery is a BOM line of
    SELECT b.parent_model_id, b.component_model_id
      FROM bom_line b
      JOIN model c ON c.id = b.component_model_id
     WHERE c.kind = 'battery'
    UNION
    -- and, one level further up, every model that is built from one of those
    SELECT b.parent_model_id, r.battery_model_id
      FROM reach r
      JOIN bom_line b ON b.component_model_id = r.model_id
)
SELECT model_id, battery_model_id FROM reach;

COMMENT ON VIEW public.model_battery IS
    'Which battery model each model ends up holding, through its sub-assemblies: 901050 '
    'UPS -> 170000 BUB40-30 goes through 905051 BUB. A model with no battery under it has '
    'no row, and a model reaches at most one battery - a product is built from one.';

GRANT SELECT ON public.model_battery TO seakuda;

-- The stations take one row per model (BS reads the battery's spec with a single fetch),
-- so a product built from two batteries would silently settle on one of them. None does
-- today; this refuses to install the view if that ever stops being true.
DO $$
DECLARE offender text;
BEGIN
    SELECT string_agg(model_id || ' (' || n || ')', ', ') INTO offender
      FROM (SELECT model_id, count(*) AS n
              FROM public.model_battery
             GROUP BY model_id
            HAVING count(*) > 1) AS many;
    IF offender IS NOT NULL THEN
        RAISE EXCEPTION 'these models reach more than one battery: %', offender;
    END IF;
END
$$;

COMMIT;
