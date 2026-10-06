#!/usr/bin/env bash
# collect_ops_metrics.sh - append one row of metrics to public.ops_metrics.
# Run as root (it sudo's to postgres) via cron, e.g. every 5 minutes:
#   */5 * * * * /usr/local/bin/collect_ops_metrics.sh >> /var/log/pg_metrics.log 2>&1
#
# Requires ops_metrics.sql to have been applied first.

set -euo pipefail
DB="production_db"
KEEP_DAYS=90

sudo -u postgres psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -c "
INSERT INTO public.ops_metrics
    (connections, cache_hit_pct, archived_count, failed_count, db_size_bytes,
     bs_rows, pc_rows, wd_rows, wd_detail_rows, fc_rows)
SELECT
    (SELECT count(*) FROM pg_stat_activity),
    (SELECT round(100.0*blks_hit/NULLIF(blks_hit+blks_read,0),2)
       FROM pg_stat_database WHERE datname = current_database()),
    (SELECT archived_count FROM pg_stat_archiver),
    (SELECT failed_count   FROM pg_stat_archiver),
    (SELECT pg_database_size(current_database())),
    (SELECT n_live_tup FROM pg_stat_user_tables WHERE relname='bs_result'),
    (SELECT n_live_tup FROM pg_stat_user_tables WHERE relname='pc_result'),
    (SELECT n_live_tup FROM pg_stat_user_tables WHERE relname='wd_result'),
    (SELECT n_live_tup FROM pg_stat_user_tables WHERE relname='wd_detail'),
    (SELECT n_live_tup FROM pg_stat_user_tables WHERE relname='fc_result');

DELETE FROM public.ops_metrics WHERE ts < now() - interval '$KEEP_DAYS days';
"

echo "[$(date -Is)] metrics collected"
