-- preflight_checks.sql
-- Read-only data checks for production_db. Nothing here writes.
--
-- Run them before a migration (they list the rows that would make an ALTER fail) and
-- after a master-data edit (they list the rows that break an assumption the stations
-- are built on). Zero rows = clean. Check 7 was the one exception until
-- 2026-10-14: it used to report 21 pre-production practice rows, and those have since
-- been removed, so it reads zero now like the rest (see the note on it).
--
--   psql -h 192.168.100.2 -U postgres -d production_db -f db/sql/preflight_checks.sql
--
-- The first version of this file was written for production_db_migration.sql and queried
-- `product` and `part_unit`. Those tables became legacy_* at the item/composition
-- migration, so those three checks stopped meaning anything; the ones below are against
-- the current schema. See section 4 of README.md for what each table is.

-- 1) A model kind with no serial_rule row: BC could not tell how long its serial is.
SELECT 'model.kind has no serial_rule' AS problem, m.kind, count(*) AS models
FROM model m
WHERE NOT EXISTS (SELECT 1 FROM serial_rule r WHERE r.kind = m.kind)
GROUP BY m.kind;

-- 2) A model that reaches more than one battery: model_battery is then ambiguous, and BS
--    reads a single row for the test parameters, so it would silently settle on one.
SELECT 'model reaches more than one battery' AS problem, mb.model_id,
       count(*) AS batteries
FROM model_battery mb
GROUP BY mb.model_id
HAVING count(*) > 1;

-- 3) A battery model with no spec: BS has no cell count or limits to test it against.
SELECT 'battery model without a battery_spec' AS problem, m.id, m.name
FROM model m
WHERE m.kind = 'battery'
  AND NOT EXISTS (SELECT 1 FROM battery_spec s WHERE s.model_id = m.id);

-- 4) A spec hung on something that is not a battery (the composite foreign key already
--    forbids it - this is the readable version of that guarantee).
SELECT 'battery_spec on a model that is not a battery' AS problem,
       s.model_id, m.kind
FROM battery_spec s
JOIN model m ON m.id = s.model_id
WHERE m.kind <> 'battery';

-- 5) A cycle in the BOM. model_battery dedupes, so it still terminates, but the BOM is
--    wrong and the recursion in every reader would be walking nonsense.
WITH RECURSIVE walk(root, node, path, looped) AS (
    SELECT b.parent_model_id, b.component_model_id,
           ARRAY[b.parent_model_id, b.component_model_id]::varchar[],
           b.component_model_id = b.parent_model_id
      FROM bom_line b
    UNION ALL
    SELECT w.root, b.component_model_id, w.path || b.component_model_id,
           b.component_model_id = ANY(w.path)
      FROM walk w
      JOIN bom_line b ON b.parent_model_id = w.node
     WHERE NOT w.looped
)
SELECT DISTINCT 'BOM cycle' AS problem, root AS model_id, path
FROM walk
WHERE looped;

-- 6) A work order that builds something which is not a product.
SELECT 'work_order builds a model that is not a product' AS problem,
       w.id, w.product_model_id, m.kind
FROM work_order w
JOIN model m ON m.id = w.product_model_id
WHERE m.kind <> 'product';

-- 7) An item whose serial does not start with its own model id: the barcode and the row
--    disagree about what this thing is.
--    NOTE: this used to be the one check that did not read zero. production_db held 21
--    pre-production practice rows with hand-typed serials (Testing, Test001,
--    Testing0001..1204) - the evidence of testing BS's "the serial names no model, so use
--    the work order's battery" fallback. They were removed by 2026-10-14, so this now
--    reads zero too: an empty result set here is the healthy answer, not a broken check.
SELECT 'item.serial does not start with item.model_id' AS problem,
       i.serial, i.model_id, left(i.serial, 6) AS serial_prefix
FROM item i
WHERE left(i.serial, 6) <> i.model_id;

-- 9) A product with more than one open work order. Every station lists every open work order,
--    so the operator has to choose between rows that mean the same thing - and BC files the
--    unit under whichever they chose (item.work_order_id), with nothing to catch a wrong pick.
--    Nothing in the schema stops it (a partial unique index was considered on 2026-10-14 and
--    deliberately not added - see section 6 of production_flow.md): the convention is kept by
--    closing the spares by hand, and this is how you see whether that was done. Zero rows
--    means every product has at most one work order the stations will offer.
SELECT 'product with more than one open work order' AS problem,
       w.product_model_id, count(*) AS open_work_orders,
       string_agg(w.id, ' + ' ORDER BY w.id) AS work_orders
FROM work_order w
WHERE w.status IN ('PENDING', 'PROCESSING')
GROUP BY w.product_model_id
HAVING count(*) > 1;

