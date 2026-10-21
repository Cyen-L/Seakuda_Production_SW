#!/usr/bin/env bash
# collect_query_calls.sh - snapshot cumulative pg_stat_statements calls per station.
#
# PostgreSQL does not expose "rows read per station" directly. This is a proxy:
# query calls made by each station's database role, split into read (SELECT/WITH)
# and write (everything else). Grafana computes deltas between snapshots.
#
# Run as root via cron:
#   */5 * * * * /usr/local/bin/collect_query_calls.sh >> /var/log/ops_query_calls.log 2>&1
set -euo pipefail

DB="production_db"
KEEP_DAYS=90

sql=$(cat <<'SQL'
WITH stations(station_id, rolname) AS (
    VALUES
        ('BS', 'seakuda_bs'),
        ('PC', 'seakuda_pc'),
        ('WD', 'seakuda_wd'),
        ('BC', 'seakuda_bc'),
        ('FT', 'seakuda_ft'),
        ('HP', 'seakuda_hp')
),
s AS (
    SELECT r.rolname,
           CASE
             WHEN regexp_replace(st.query, '^\s*(/\*.*?\*/\s*)*', '') ~* '^(select|with)'
               THEN 'read'
             ELSE 'write'
           END AS kind,
           sum(st.calls) AS calls
      FROM pg_stat_statements st
      JOIN pg_roles r ON r.oid = st.userid
     WHERE r.rolname IN (SELECT rolname FROM stations)
     GROUP BY 1, 2
)
INSERT INTO public.ops_query_calls (station_id, calls_read, calls_write)
SELECT st.station_id,
       coalesce(sum(s.calls) FILTER (WHERE s.kind = 'read'), 0),
       coalesce(sum(s.calls) FILTER (WHERE s.kind = 'write'), 0)
  FROM stations st
  LEFT JOIN s ON s.rolname = st.rolname
 GROUP BY st.station_id;

DELETE FROM public.ops_query_calls
 WHERE ts < now() - interval '90 days';
SQL
)

sudo -u postgres psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -c "$sql"
