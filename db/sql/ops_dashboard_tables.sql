-- ops_dashboard_tables.sql
-- Tables for the "recovery & data flow" ops dashboard.
--
-- Run as postgres:
--   psql -h 192.168.100.2 -U postgres -d production_db \
--        -f db/sql/ops_dashboard_tables.sql
--
-- Written by:
--   ops_backup_health  <- check_backup_health.sh (4x/day) + restore_drill.sh (monthly)
--   ops_query_calls    <- collect_query_calls.sh (every 5 min; cumulative pg_stat_statements calls)
--   ops_os_metrics     <- collect_os_metrics.sh (every minute; df / free / loadavg)
--   ops_station_state  <- collect_station_health.sh (every minute; one row per station machine)

CREATE TABLE IF NOT EXISTS public.ops_backup_health (
    ts              timestamptz PRIMARY KEY DEFAULT now(),
    dump_age_h      numeric(8,2),
    base_age_d      numeric(8,2),
    pending_wal     integer,
    disk_free_pct   numeric(5,2),
    restore_result  text CHECK (restore_result IN ('PASS', 'FAIL')),
    detail          text
);

CREATE TABLE IF NOT EXISTS public.ops_query_calls (
    ts          timestamptz NOT NULL DEFAULT now(),
    station_id  text NOT NULL,
    calls_read  bigint NOT NULL,
    calls_write bigint NOT NULL,
    PRIMARY KEY (ts, station_id)
);

CREATE INDEX IF NOT EXISTS idx_ops_query_calls_station_ts
    ON public.ops_query_calls (station_id, ts DESC);

CREATE TABLE IF NOT EXISTS public.ops_os_metrics (
    ts               timestamptz PRIMARY KEY DEFAULT now(),
    disk_free_pct    numeric(5,2),
    mem_available_mb bigint,
    load1            numeric(6,2),
    load5            numeric(6,2),
    load15           numeric(6,2)
);

-- One row per station MACHINE (FT and HP each run on more than one PC).
-- Liveness is ICMP only: the stations drop every inbound TCP port and NetBIOS
-- 137, so ping is the only protocol that gets an answer.
CREATE TABLE IF NOT EXISTS public.ops_station_state (
    station_id  text        NOT NULL,
    ip          inet        NOT NULL,
    ping_ok     boolean     NOT NULL,
    rtt_ms      integer,
    checked_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (station_id, ip)
);

GRANT SELECT ON public.ops_backup_health TO dash_ro;
GRANT SELECT ON public.ops_query_calls   TO dash_ro;
GRANT SELECT ON public.ops_os_metrics    TO dash_ro;
GRANT SELECT ON public.ops_station_state TO dash_ro;
