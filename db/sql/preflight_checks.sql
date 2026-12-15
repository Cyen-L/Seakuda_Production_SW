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

-- 1) RETIRED 2026-10-20: "a model kind with no serial_rule row". The shape of a serial is a
--    constant in shared/serials.py now, so there is no table to compare against. Every kind
--    the apps know is defined there; nothing in the database can be out of step with it.
--
-- 2) A model that reaches more than one battery: model_battery is then ambiguous, and BS
--    reads a single row for the test parameters, so it would silently settle on one.
SELECT 'model reaches more than one battery' AS problem, mb.model_id,
       count(*) AS batteries
FROM model_battery mb
GROUP BY mb.model_id
HAVING count(*) > 1;

-- 3) RETIRED 2026-10-20: "a battery model with no battery_spec".
-- 4) RETIRED 2026-10-20: "a battery_spec hung on a non-battery".
--    The specs live in shared/data/battery_spec.json now, so SQL cannot see them. The same
--    two questions are answered by `python db/ops/check_specs.py`, which reads the file and
--    asks the database for the battery models: run it after adding a model, and before a
--    release. BS also refuses to start a test for a battery whose spec it does not carry.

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

-- 8) A revision a result row names, that the release ledger does not hold. The stations
--    do not check the ledger themselves - BS and HP queue results while the database is
--    unreachable, and a rejected insert would jam that queue for ever - so this is where
--    a missing registration surfaces. Zero rows means every revision in the tables was
--    released and recorded; a row here is either a ledger gap or someone editing a
--    station's config.ini without releasing anything. See db/docs/revision_policy.md.
--    The ledger is keyed by (station, ver): the station comes from which table the row is
--    in, and MUST be part of the join - BS rev 7 and HP rev 7 are different releases.
--    FT issues one number per program, so its station is 'ft-<test_type>-<model>'
--    (ft-pcba-905051). ft_result carries no program column, so the code is derived from
--    the row's test_type and the unit's model. Rows produced before the split
--    (2026-12-09) used the single 'ft' and are still checked against it.
SELECT 'revision_ver is not in the revision ledger' AS problem,
       r.station, r.revision_ver, count(*) AS result_rows
FROM (
        SELECT 'bs' AS station, revision_ver FROM bs_result
        UNION ALL SELECT 'pc', revision_ver FROM pc_result
        UNION ALL SELECT 'wd', revision_ver FROM wd_result
        UNION ALL SELECT CASE WHEN f.produced_on < DATE '2026-12-09' THEN 'ft'
                              ELSE 'ft-' || lower(f.test_type) || '-' || i.model_id END,
                                  f.revision_ver
                  FROM ft_result f JOIN item i ON i.id = f.item_id
        UNION ALL SELECT 'hp', revision_ver FROM hp_result
     ) r
WHERE r.revision_ver IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM revision v
                  WHERE v.station = r.station AND v.ver = r.revision_ver)
GROUP BY r.station, r.revision_ver;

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

