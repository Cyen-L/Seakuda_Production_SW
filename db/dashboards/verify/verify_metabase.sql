\set ON_ERROR_STOP on
\echo 5 product_chain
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
        SELECT c.component_item_id FROM composition c
         WHERE c.parent_item_id = p.id AND c.removed_at IS NULL
      UNION
        SELECT c.component_item_id FROM tree t
          JOIN composition c ON c.parent_item_id = t.component_item_id
         WHERE c.removed_at IS NULL
    )
    SELECT b.serial AS battery_serial
      FROM tree t JOIN item b ON b.id = t.component_item_id
      JOIN model m ON m.id = b.model_id AND m.kind = 'battery'
) bat ON TRUE
LEFT JOIN bs_result bs ON bs.battery_id = bat.battery_serial
LEFT JOIN pc_result pc ON pc.battery_id = bat.battery_serial
LEFT JOIN wd_result wd ON wd.battery_id = bat.battery_serial
LEFT JOIN LATERAL (
    SELECT h.produced_time, h.pass FROM hp_result h
     WHERE h.product_serial = p.serial
     ORDER BY h.produced_time DESC LIMIT 1
) hp ON TRUE
WHERE p.serial = '901050021102610001001';

\echo 9 daily_stations
WITH d AS (SELECT (now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date AS today)
SELECT 'BS' AS station, count(*) AS today FROM bs_result, d WHERE produced_on = d.today
UNION ALL SELECT 'PC', count(*) FROM pc_result, d WHERE produced_on = d.today
UNION ALL SELECT 'WD', count(*) FROM wd_result, d WHERE produced_on = d.today
UNION ALL SELECT 'FT', count(*) FROM ft_result, d WHERE produced_on = d.today
UNION ALL SELECT 'HP', count(*) FROM hp_result, d WHERE produced_on = d.today
UNION ALL SELECT 'BC', count(*) FROM item i JOIN model m ON m.id = i.model_id, d
 WHERE m.kind = 'product' AND i.registered_on = d.today;

\echo 10 hp_detail
SELECT r.produced_time AS hp_time, r.pass AS hp_pass, r.employee_id,
       d.step, d.test_kind, d.set_value, d.high_limit,
       d.measured_value, d.test_time, d.pass AS step_pass
FROM hp_result r LEFT JOIN hp_detail d ON d.hp_result_id = r.id
WHERE r.product_serial = '901050021102610001001'
ORDER BY r.produced_time DESC, d.step;

\echo 11 pass_rates
SELECT 'FT' AS station, test_type AS kind, produced_on AS day,
       count(*) AS total, count(*) FILTER (WHERE pass) AS passed,
       round(100.0 * count(*) FILTER (WHERE pass) / count(*), 2) AS pass_pct
FROM ft_result GROUP BY test_type, produced_on
UNION ALL
SELECT 'HP', 'ALL', produced_on, count(*), count(*) FILTER (WHERE pass),
       round(100.0 * count(*) FILTER (WHERE pass) / count(*), 2)
FROM hp_result GROUP BY produced_on
ORDER BY station, day;

\echo 12 ft_fail_top
SELECT coalesce(d.test_item, d.test_description, 'step ' || d.step) AS test_item,
       count(*) AS failures, max(d.tested_at) AS last_seen
FROM ft_detail d JOIN ft_result r ON r.id = d.ft_result_id
WHERE d.result = 'FAIL' GROUP BY 1 ORDER BY failures DESC LIMIT 5;

\echo 13 wd_ng_top
SELECT coalesce(d.welding_location, d.wd_num) AS location,
       count(*) AS ng, max(d.welding_time) AS last_seen
FROM wd_detail d WHERE d.result = 'NG' GROUP BY 1 ORDER BY ng DESC LIMIT 5;
