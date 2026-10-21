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
-- 1) 单颗电池 —— 上下文（属于哪个工单/产品，是否已有成品序列号）
--    变量：{{battery_id}}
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
-- 2) 单颗电池 —— 各工站结果一览
--    BS = Battery Sorting 无判定（进表即通过）；PC 用 force_pass（true=人工强制通过）；WD 用 pass
--    变量：{{battery_id}}
-- ---------------------------------------------------------------------------
SELECT 'BS' AS station, b.produced_time AS ts, b.employee_id,
       b.voltage_max, b.voltage_min, b.voltage_mean,
       b.resistance_max, b.resistance_min, b.resistance_mean,
       NULL::boolean AS pass            -- BS 无 pass/fail
FROM bs_result b
WHERE b.battery_id = {{battery_id}}

UNION ALL
SELECT 'PC', pc.produced_time, pc.employee_id,
       NULL, NULL, NULL, NULL, NULL, NULL,
       pc.force_pass                    -- PC 无 Fail：true 表示人工强制通过
FROM pc_result pc WHERE pc.battery_id = {{battery_id}}

UNION ALL
SELECT 'WD', wd.produced_time, wd.employee_id,
       NULL, NULL, NULL, NULL, NULL, NULL,
       wd.pass
FROM wd_result wd WHERE wd.battery_id = {{battery_id}}

ORDER BY ts;

-- ---------------------------------------------------------------------------
-- 3) 单颗电池 —— WD 焊点明细
--    变量：{{battery_id}}
-- ---------------------------------------------------------------------------
SELECT d.wd_num, d.welding_location, d.welding_time, d.result,
       d.peak_current_ka, d.average_current_ka, d.resistance_mo, d.pressure_1_n
FROM wd_detail d
JOIN wd_result w ON w.id = d.wd_result_id
WHERE w.battery_id = {{battery_id}}
ORDER BY d.wd_num;

-- ---------------------------------------------------------------------------
-- 4) 单颗电池 —— PC 图像（只取元数据；图像本身 Metabase 不显示）
--    变量：{{battery_id}}
-- ---------------------------------------------------------------------------
SELECT i.pc_result_id, octet_length(i.image_bytes) AS image_bytes
FROM pc_image i
JOIN pc_result pc ON pc.id = i.pc_result_id
WHERE pc.battery_id = {{battery_id}};

-- ---------------------------------------------------------------------------
-- 5) 单个成品 —— 整链一览（成品 item → 其中的电池 → BS/PC/WD → FT 次数）
--    电池不一定直接装在成品身上：UPS 的电池在它的 BUB 里面，所以这里顺着 composition
--    往下递归找（只走没拆的边）。UNION 去重，所以同一个件经两条路径装进来也只算一次，
--    BOM 有环也不会转不出来。
--    变量：{{product_serial}}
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
-- 6) 单个产品 —— FT 每次测试 + 步骤明细
--    变量：{{product_serial}}
-- ---------------------------------------------------------------------------
SELECT r.produced_time AS ft_time, r.pass AS ft_pass, r.test_type, r.employee_id,
       d.step, d.device, d.action, d.result AS step_result
FROM item i
JOIN ft_result r ON r.item_id = i.id
LEFT JOIN ft_detail d ON d.ft_result_id = r.id
WHERE i.serial = {{product_serial}}
ORDER BY r.produced_time DESC, d.step;

-- ---------------------------------------------------------------------------
-- 7) 工站每日产量与通过率（WD 为例；BS 的判定同 query 2 的规则）
--    用途：管理看板的"产量/良率"趋势
--    按日分组用 produced_on（存储的本地生产日），不要用 produced_time::date ——
--    后者取的是会话时区的日期，看板/psql/cron 各自身处不同时区会算出不同的
--    "哪一天"。wd_detail 按焊接日则用 welding_on。
-- ---------------------------------------------------------------------------
SELECT produced_on AS day,
       count(*)                               AS total,
       count(*) FILTER (WHERE pass)           AS passed,
       round(100.0 * count(*) FILTER (WHERE pass) / count(*), 2) AS pass_pct
FROM wd_result
GROUP BY produced_on ORDER BY produced_on;

-- ---------------------------------------------------------------------------
-- 8) 工单进度（按工单统计已登记 item 数）
-- ---------------------------------------------------------------------------
SELECT wo.id AS work_order_id, wo.product_model_id, wo.status,
       count(i.id) AS items
FROM work_order wo
LEFT JOIN item i ON i.work_order_id = wo.id
GROUP BY wo.id, wo.product_model_id, wo.status
ORDER BY wo.id;

-- ---------------------------------------------------------------------------
-- 9) 各工站当日产量（并排看 6 个工站）
--    当日过滤一律用存储的本地日期列（produced_on / registered_on），不要用
--    produced_time::date —— 理由见 query 7 的注释。current_date 也不能用：
--    服务器会话是 UTC，凌晨 0-8 点会算成前一天。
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
-- 10) 单个成品 —— HiPot 每次 run + 明细
--     变量：{{product_serial}}
-- ---------------------------------------------------------------------------
SELECT r.produced_time AS hp_time, r.pass AS hp_pass, r.employee_id,
       d.step, d.test_kind, d.set_value, d.high_limit,
       d.measured_value, d.test_time, d.pass AS step_pass
FROM hp_result r
LEFT JOIN hp_detail d ON d.hp_result_id = r.id
WHERE r.product_serial = {{product_serial}}
ORDER BY r.produced_time DESC, d.step;

-- ---------------------------------------------------------------------------
-- 11) 工站每日通过率（FT 按 test_type、HP 按整次 run）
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
-- 12) FT 失败步骤 Top 20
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
-- 13) WD 焊点 NG Top 20
-- ---------------------------------------------------------------------------
SELECT coalesce(d.welding_location, d.wd_num) AS location,
       count(*) AS ng,
       max(d.welding_time) AS last_seen
FROM wd_detail d
WHERE d.result = 'NG'
GROUP BY 1
ORDER BY ng DESC
LIMIT 20;
