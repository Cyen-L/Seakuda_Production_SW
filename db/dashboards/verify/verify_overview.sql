\set ON_ERROR_STOP on
\echo 1 today_finished
SELECT count(*) AS value FROM item i JOIN model m ON m.id=i.model_id WHERE m.kind='product' AND i.registered_on=(now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date;
\echo 2 today_stations
SELECT (SELECT count(*) FROM bs_result WHERE produced_on=(now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date) AS bs,
       (SELECT count(*) FROM pc_result WHERE produced_on=(now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date) AS pc,
       (SELECT count(*) FROM wd_result WHERE produced_on=(now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date) AS wd,
       (SELECT count(*) FROM ft_result WHERE produced_on=(now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date) AS ft,
       (SELECT count(*) FROM hp_result WHERE produced_on=(now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date) AS hp;
\echo 3 today_defects
WITH d AS (SELECT (now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date AS today)
SELECT (SELECT count(*) FROM wd_result, d WHERE produced_on=d.today AND NOT pass) AS wd_ng,
       (SELECT count(*) FROM ft_result, d WHERE produced_on=d.today AND NOT pass) AS ft_ng,
       (SELECT count(*) FROM hp_result, d WHERE produced_on=d.today AND NOT pass) AS hp_ng;
\echo 4 pending_hipot
SELECT count(*) AS value FROM item i JOIN model m ON m.id=i.model_id WHERE m.kind='product' AND i.registered_on >= (now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date - 13 AND NOT EXISTS (SELECT 1 FROM hp_result h WHERE h.product_serial=i.serial);
\echo 5 daily_finished
SELECT registered_on AS time, count(*) AS products FROM item i JOIN model m ON m.id=i.model_id WHERE m.kind='product' AND i.registered_on >= (now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date - 13 GROUP BY registered_on ORDER BY 1;
\echo 6 daily_stations
SELECT d::date AS time,
       (SELECT count(*) FROM bs_result WHERE produced_on=d::date) AS bs,
       (SELECT count(*) FROM pc_result WHERE produced_on=d::date) AS pc,
       (SELECT count(*) FROM wd_result WHERE produced_on=d::date) AS wd,
       (SELECT count(*) FROM ft_result WHERE produced_on=d::date) AS ft,
       (SELECT count(*) FROM hp_result WHERE produced_on=d::date) AS hp
FROM generate_series((now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date - 13, (now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date, interval '1 day') d;
\echo 7 work_orders
SELECT wo.id AS work_order, m.name AS product, wo.status, count(i.id) AS produced, max(i.registered_at) AS last_registered
FROM work_order wo JOIN model m ON m.id=wo.product_model_id
LEFT JOIN item i ON i.work_order_id=wo.id AND i.model_id=wo.product_model_id
GROUP BY wo.id, m.name, wo.status ORDER BY wo.id;
\echo 8 recent_products
SELECT i.serial, m.name AS product, i.work_order_id AS work_order, i.registered_at,
       CASE WHEN EXISTS (SELECT 1 FROM hp_result h WHERE h.product_serial=i.serial AND h.pass) THEN 'PASS' ELSE 'PENDING' END AS hipot
FROM item i JOIN model m ON m.id=i.model_id WHERE m.kind='product' ORDER BY i.registered_at DESC LIMIT 3;
\echo 9 recent_defects
WITH x AS (
  SELECT 'WD' AS station, d.welding_time AS ts, i.serial, m.name AS model, 'Weld '||d.wd_num||' '||coalesce(d.welding_location,'') AS detail
  FROM wd_detail d JOIN wd_result r ON r.id=d.wd_result_id JOIN item i ON i.serial=r.battery_id JOIN model m ON m.id=i.model_id WHERE d.result='NG'
  UNION ALL
  SELECT 'FT', d.tested_at, i.serial, m.name, coalesce(d.test_item, d.test_description, 'step '||d.step)
  FROM ft_detail d JOIN ft_result r ON r.id=d.ft_result_id JOIN item i ON i.id=r.item_id JOIN model m ON m.id=i.model_id WHERE d.result='FAIL'
  UNION ALL
  SELECT 'HP', r.produced_time, r.product_serial, m.name, d.test_kind||' step '||d.step
  FROM hp_detail d JOIN hp_result r ON r.id=d.hp_result_id JOIN item i ON i.serial=r.product_serial JOIN model m ON m.id=i.model_id WHERE NOT d.pass
)
SELECT * FROM x ORDER BY ts DESC LIMIT 5;
