-- ops_metrics.sql
-- Lightweight metrics history for the Grafana ops dashboard (trend curves).
-- Grafana can read CURRENT values straight from pg_stat_* , but it has no history;
-- this table is filled periodically by collect_ops_metrics.sh so Grafana can plot
-- "connections over time", "table growth over time", etc. without Prometheus.
--
-- Run as postgres on the server:
--   sudo -u postgres psql -d production_db -f ops_metrics.sql

CREATE TABLE IF NOT EXISTS public.ops_metrics (
    ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
    connections     INTEGER,
    cache_hit_pct   NUMERIC(6,2),
    archived_count  BIGINT,
    failed_count    BIGINT,
    db_size_bytes   BIGINT,
    bs_rows         BIGINT,
    pc_rows         BIGINT,
    wd_rows         BIGINT,
    wd_detail_rows  BIGINT,
    fc_rows         BIGINT,
    PRIMARY KEY (ts)
);

-- dashboards read it via dash_ro
GRANT SELECT ON public.ops_metrics TO dash_ro;

-- Optional: keep only ~90 days (collect script also trims).
-- DELETE FROM public.ops_metrics WHERE ts < now() - interval '90 days';
