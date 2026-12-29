-- metabase_queries.sql
-- Native-query examples for the Metabase (business) dashboard.
-- In Metabase: New > Question > Native query, paste the SQL; the {{...}} becomes a
-- Text variable the user fills in. Save each as a "Saved Question", then arrange
-- them on a dashboard.
--
-- Notes:
--   * BS has no pass/fail column: the verdict is DERIVED by comparing the measured
--     max/min against the limits the build carried (shared/data/battery_spec.json; the
--     battery_spec table was retired on 2026-10-20).
--     Keep this rule in sync with the application's logic.
--   * Results link to the item: bs/pc/wd_result.battery_id and hp_result.product_serial
--     are FKs to item.serial, while ft_result.item_id is an FK to item.id (the FT
--     tester's own serial is not always the one the item carries).
--   * image_bytes is BYTEA: Metabase can't render it inline; use a separate
--     viewer/API for the image itself.
--   * "per day" / "today" ALWAYS uses the STORED date columns
--     (produced_on / welding_on / registered_on), never produced_time::date.
--     The stored column pins the local production date (Asia/Kuala_Lumpur), so
--     the dashboard, a psql session and a cron script cannot disagree about
--     which day a row belongs to. See queries 7 and 9.

-- Dashboard mapping (Metabase business dashboards):
--   1) Unit trace       : 1, 2, 3, 4, 5, 6, 10
--   2) Work order/model : 7, 8, 9, 11
--   3) Station quality  : 11, 12, 13
--
-- ---------------------------------------------------------------------------
-- 1) One battery - context (which work order / product it belongs to,
--    and whether it already has a finished-product serial)
--    Variable: {{battery_id}}
-- ---------------------------------------------------------------------------
SELECT i.id                 AS item_id,
       i.serial             AS battery_id,
       i.work_order_id,
       wo.product_model_id,
       parent.serial        AS product_serial,
       parent.registered_at AS bc_time
FROM item i
LEFT JOIN work_order  wo     ON wo.id = i.work_order_id
LEFT JOIN composition c      ON c.component_item_id = i.id AND c.removed_at IS NULL
LEFT JOIN item        parent ON parent.id = c.parent_item_id
WHERE i.serial = {{battery_id}};

-- ---------------------------------------------------------------------------
-- 2) One battery - overview of every station's result
--    BS = Battery Sorting has no verdict (a row in the table is a pass);
--    PC uses force_pass (true = manually forced pass); WD uses pass.
--    Variable: {{battery_id}}
-- ---------------------------------------------------------------------------
SELECT 'BS' AS station, b.produced_time AS ts, b.employee_id,
       b.voltage_max, b.voltage_min, b.voltage_mean,
       b.resistance_max, b.resistance_min, b.resistance_mean,
       NULL::boolean AS pass            -- BS has no pass/fail column
FROM bs_result b
WHERE b.battery_id = {{battery_id}}

UNION ALL
SELECT 'PC', pc.produced_time, pc.employee_id,
       NULL, NULL, NULL, NULL, NULL, NULL,
       pc.force_pass                    -- PC has no Fail: true means a manually forced pass
FROM pc_result pc WHERE pc.battery_id = {{battery_id}}

UNION ALL
SELECT 'WD', wd.produced_time, wd.employee_id,
       NULL, NULL, NULL, NULL, NULL, NULL,
       wd.pass
FROM wd_result wd WHERE wd.battery_id = {{battery_id}}

ORDER BY ts;

-- ---------------------------------------------------------------------------
-- 3) One battery - WD weld-spot details
--    Variable: {{battery_id}}
-- ---------------------------------------------------------------------------
SELECT d.wd_num, d.welding_location, d.welding_time, d.result,
       d.peak_current_ka, d.average_current_ka, d.resistance_mo, d.pressure_1_n
FROM wd_detail d
JOIN wd_result w ON w.id = d.wd_result_id
WHERE w.battery_id = {{battery_id}}
ORDER BY d.wd_num;

-- ---------------------------------------------------------------------------
-- 4) One battery - PC images (metadata only; Metabase cannot show the image itself)
--    Variable: {{battery_id}}
-- ---------------------------------------------------------------------------
SELECT i.pc_result_id, octet_length(i.image_bytes) AS image_bytes
FROM pc_image i
JOIN pc_result pc ON pc.id = i.pc_result_id
WHERE pc.battery_id = {{battery_id}};

-- ---------------------------------------------------------------------------
-- 5) One finished product - the whole chain (product item -> its batteries ->
--    BS/PC/WD -> FT count)
--    A battery is not always fitted directly into the product: the UPS carries
--    its batteries inside the BUB, so this walks composition recursively (only
--    edges that were never removed). UNION deduplicates, so a part fitted via
--    two paths is counted once, and a BOM cycle cannot loop forever.
--    Variable: {{product_serial}}
-- ---------------------------------------------------------------------------
SELECT p.id AS product_item_id, bat.battery_serial AS battery_id,
       wo.id AS work_order_id, wo.product_model_id,
       p.serial AS product_serial, p.registered_at AS bc_time,
       bs.produced_time AS bs_time,
       pc.produced_time AS pc_time, pc.force_pass,
       wd.produced_time AS wd_time, wd.pass AS wd_pass,
       hp.produced_time AS hp_time, hp.pass AS hp_pass,
       (SELECT count(*) FROM ft_result f WHERE f.item_id = p.id) AS ft_tests,
       (SELECT count(*) FROM hp_result f WHERE f.product_serial = p.serial) AS hp_tests
FROM item p
LEFT JOIN work_order wo ON wo.id = p.work_order_id
LEFT JOIN LATERAL (
    WITH RECURSIVE tree(component_item_id) AS (
        SELECT c.component_item_id
          FROM composition c
         WHERE c.parent_item_id = p.id AND c.removed_at IS NULL
      UNION
        SELECT c.component_item_id
          FROM tree t
          JOIN composition c ON c.parent_item_id = t.component_item_id
         WHERE c.removed_at IS NULL
    )
    SELECT b.serial AS battery_serial
      FROM tree t
      JOIN item  b ON b.id = t.component_item_id
      JOIN model m ON m.id = b.model_id AND m.kind = 'battery'
) bat ON TRUE
LEFT JOIN bs_result bs ON bs.battery_id = bat.battery_serial
LEFT JOIN pc_result pc ON pc.battery_id = bat.battery_serial
LEFT JOIN wd_result wd ON wd.battery_id = bat.battery_serial
LEFT JOIN LATERAL (
    SELECT h.produced_time, h.pass
      FROM hp_result h
     WHERE h.product_serial = p.serial
     ORDER BY h.produced_time DESC
     LIMIT 1
) hp ON TRUE
WHERE p.serial = {{product_serial}};

-- ---------------------------------------------------------------------------
-- 6) One finished product - every FT run and its step details
--    Variable: {{product_serial}}
-- ---------------------------------------------------------------------------
SELECT r.produced_time AS ft_time, r.pass AS ft_pass, r.test_type, r.employee_id,
       d.step, d.device, d.action, d.result AS step_result
FROM item i
JOIN ft_result r ON r.item_id = i.id
LEFT JOIN ft_detail d ON d.ft_result_id = r.id
WHERE i.serial = {{product_serial}}
ORDER BY r.produced_time DESC, d.step;

-- ---------------------------------------------------------------------------
-- 7) Daily output and pass rate per station (WD shown; BS's verdict follows the
--    rule in query 2)
--    Used for: the management dashboard's output / yield trend
--    Group by produced_on (the stored local production date), never by
--    produced_time::date - the latter takes the date in the session's time zone,
--    so a dashboard, psql and a cron script in different zones would disagree on
--    which day a row belongs to. wd_detail uses welding_on for the weld date.
-- ---------------------------------------------------------------------------
SELECT produced_on AS day,
       count(*)                               AS total,
       count(*) FILTER (WHERE pass)           AS passed,
       round(100.0 * count(*) FILTER (WHERE pass) / count(*), 2) AS pass_pct
FROM wd_result
GROUP BY produced_on ORDER BY produced_on;

-- ---------------------------------------------------------------------------
-- 8) Work-order progress (registered items per work order)
-- ---------------------------------------------------------------------------
SELECT wo.id AS work_order_id, wo.product_model_id, wo.status,
       count(i.id) AS items
FROM work_order wo
LEFT JOIN item i ON i.work_order_id = wo.id
GROUP BY wo.id, wo.product_model_id, wo.status
ORDER BY wo.id;

-- ---------------------------------------------------------------------------
-- 9) Today's output at each station (all 6 side by side)
--    Filter "today" with the stored local date columns (produced_on /
--    registered_on), never produced_time::date - see query 7. Also never
--    current_date: the server session is UTC, so between 00:00 and 08:00 local
--    time it would count the previous day.
-- ---------------------------------------------------------------------------
WITH d AS (SELECT (now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date AS today)
SELECT 'BS' AS station, count(*) AS today FROM bs_result, d WHERE produced_on = d.today
UNION ALL SELECT 'PC', count(*) FROM pc_result, d WHERE produced_on = d.today
UNION ALL SELECT 'WD', count(*) FROM wd_result, d WHERE produced_on = d.today
UNION ALL SELECT 'FT', count(*) FROM ft_result, d WHERE produced_on = d.today
UNION ALL SELECT 'HP', count(*) FROM hp_result, d WHERE produced_on = d.today
UNION ALL SELECT 'BC', count(*)
  FROM item i JOIN model m ON m.id = i.model_id, d
 WHERE m.kind = 'product' AND i.registered_on = d.today;

-- ---------------------------------------------------------------------------
-- 10) One finished product - every HiPot run and its details
--     Variable: {{product_serial}}
-- ---------------------------------------------------------------------------
SELECT r.produced_time AS hp_time, r.pass AS hp_pass, r.employee_id,
       d.step, d.test_kind, d.set_value, d.high_limit,
       d.measured_value, d.test_time, d.pass AS step_pass
FROM hp_result r
LEFT JOIN hp_detail d ON d.hp_result_id = r.id
WHERE r.product_serial = {{product_serial}}
ORDER BY r.produced_time DESC, d.step;

-- ---------------------------------------------------------------------------
-- 11) Daily pass rate per station (FT by test_type, HP per whole run)
-- ---------------------------------------------------------------------------
SELECT 'FT' AS station, test_type AS kind, produced_on AS day,
       count(*) AS total,
       count(*) FILTER (WHERE pass) AS passed,
       round(100.0 * count(*) FILTER (WHERE pass) / count(*), 2) AS pass_pct
FROM ft_result
GROUP BY test_type, produced_on
UNION ALL
SELECT 'HP', 'ALL', produced_on, count(*),
       count(*) FILTER (WHERE pass),
       round(100.0 * count(*) FILTER (WHERE pass) / count(*), 2)
FROM hp_result
GROUP BY produced_on
ORDER BY station, day;

-- ---------------------------------------------------------------------------
-- 12) Top 20 failing FT steps
-- ---------------------------------------------------------------------------
SELECT coalesce(d.test_item, d.test_description, 'step ' || d.step) AS test_item,
       count(*) AS failures,
       max(d.tested_at) AS last_seen
FROM ft_detail d
JOIN ft_result r ON r.id = d.ft_result_id
WHERE d.result = 'FAIL'
GROUP BY 1
ORDER BY failures DESC
LIMIT 20;

-- ---------------------------------------------------------------------------
-- 13) Top 20 NG WD weld spots
-- ---------------------------------------------------------------------------
SELECT coalesce(d.welding_location, d.wd_num) AS location,
       count(*) AS ng,
       max(d.welding_time) AS last_seen
FROM wd_detail d
WHERE d.result = 'NG'
GROUP BY 1
ORDER BY ng DESC
LIMIT 20;
