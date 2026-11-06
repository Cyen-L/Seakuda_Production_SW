\set ON_ERROR_STOP on
\echo backup_stats
SELECT (SELECT dump_age_h FROM ops_backup_health WHERE dump_age_h IS NOT NULL ORDER BY ts DESC LIMIT 1) AS dump_age_h,
       (SELECT base_age_d FROM ops_backup_health WHERE base_age_d IS NOT NULL ORDER BY ts DESC LIMIT 1) AS base_age_d,
       (SELECT pending_wal FROM ops_backup_health WHERE pending_wal IS NOT NULL ORDER BY ts DESC LIMIT 1) AS pending_wal,
       (SELECT disk_free_pct FROM ops_os_metrics ORDER BY ts DESC LIMIT 1) AS disk_free_pct;
\echo restore
SELECT restore_result AS result, ts AS checked_at,
       round(extract(epoch FROM (now() - ts)) / 86400.0, 1) AS age_days
FROM ops_backup_health WHERE restore_result IS NOT NULL ORDER BY ts DESC LIMIT 1;
\echo writes_hour
WITH w AS (
  SELECT 'BS' AS station, produced_time AS ts FROM bs_result
  UNION ALL SELECT 'PC', produced_time FROM pc_result
  UNION ALL SELECT 'WD', produced_time FROM wd_result
  UNION ALL SELECT 'FT', produced_time FROM ft_result
  UNION ALL SELECT 'HP', produced_time FROM hp_result
  UNION ALL SELECT 'BC', i.registered_at FROM item i JOIN model m ON m.id=i.model_id WHERE m.kind='product'
)
SELECT date_trunc('hour', ts) AS time,
       count(*) FILTER (WHERE station='BS') AS bs,
       count(*) FILTER (WHERE station='PC') AS pc,
       count(*) FILTER (WHERE station='WD') AS wd,
       count(*) FILTER (WHERE station='BC') AS bc,
       count(*) FILTER (WHERE station='FT') AS ft,
       count(*) FILTER (WHERE station='HP') AS hp
FROM w WHERE ts >= now() - interval '7 days' GROUP BY 1 ORDER BY 1 DESC LIMIT 3;
\echo calls_hour
WITH x AS (
  SELECT ts, station_id, calls_read,
         lag(calls_read) OVER (PARTITION BY station_id ORDER BY ts) AS prev
  FROM ops_query_calls WHERE ts >= now() - interval '7 days'
),
d AS (
  SELECT ts, station_id, GREATEST(calls_read - coalesce(prev, calls_read), 0) AS reads FROM x
)
SELECT date_trunc('hour', ts) AS time,
       sum(reads) FILTER (WHERE station_id='BS') AS bs,
       sum(reads) FILTER (WHERE station_id='HP') AS hp
FROM d GROUP BY 1 ORDER BY 1 DESC LIMIT 3;
\echo writes_table
WITH s(station) AS (VALUES ('BS'),('PC'),('WD'),('BC'),('FT'),('HP')),
w AS (
  SELECT 'BS' AS station, produced_time AS ts FROM bs_result
  UNION ALL SELECT 'PC', produced_time FROM pc_result
  UNION ALL SELECT 'WD', produced_time FROM wd_result
  UNION ALL SELECT 'FT', produced_time FROM ft_result
  UNION ALL SELECT 'HP', produced_time FROM hp_result
  UNION ALL SELECT 'BC', i.registered_at FROM item i JOIN model m ON m.id=i.model_id WHERE m.kind='product'
)
SELECT s.station, count(w.ts) AS writes_24h, max(w.ts) AS last_write,
       round(extract(epoch FROM (now() - max(w.ts))) / 60) AS minutes_since
FROM s LEFT JOIN w ON w.station=s.station AND w.ts >= now() - interval '24 hours'
GROUP BY s.station ORDER BY s.station;
\echo calls_table
WITH s(station_id) AS (VALUES ('BS'),('PC'),('WD'),('BC'),('FT'),('HP')),
x AS (
  SELECT ts, station_id, calls_read,
         lag(calls_read) OVER (PARTITION BY station_id ORDER BY ts) AS prev
  FROM ops_query_calls WHERE ts >= now() - interval '24 hours'
),
d AS (
  SELECT ts, station_id, GREATEST(calls_read - coalesce(prev, calls_read), 0) AS reads FROM x
),
agg AS (SELECT station_id, sum(reads) AS reads_24h, max(ts) AS last_snapshot FROM d GROUP BY station_id)
SELECT s.station_id AS station, coalesce(a.reads_24h,0) AS query_calls_24h, a.last_snapshot
FROM s LEFT JOIN agg a ON a.station_id=s.station_id ORDER BY s.station_id;
\echo db_health
SELECT (SELECT count(*) FROM pg_stat_activity) AS connections,
       (SELECT round(100.0*blks_hit/NULLIF(blks_hit+blks_read,0),2) FROM pg_stat_database WHERE datname=current_database()) AS cache_hit_pct,
       (SELECT count(*) FROM pg_stat_activity WHERE state <> 'idle' AND now()-xact_start > interval '5 minutes') AS long_tx,
       (SELECT count(*) FROM pg_locks WHERE NOT granted) AS lock_waits,
       (SELECT count(*) FROM pg_stat_activity WHERE state='active') AS active_sessions;
\echo table_sizes
SELECT relname AS table_name, pg_size_pretty(pg_total_relation_size(oid)) AS size
FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r'
ORDER BY pg_total_relation_size(oid) DESC LIMIT 5;
\echo slow_queries
SELECT left(query,60) AS query, calls, round(mean_exec_time::numeric,2) AS mean_ms
FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 5;
\echo row_growth
SELECT ts AS time, bs_rows AS bs_result, wd_detail_rows AS wd_detail, ft_rows AS ft_result
FROM ops_metrics WHERE ts >= now() - interval '7 days' ORDER BY ts DESC LIMIT 3;
