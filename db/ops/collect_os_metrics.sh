#!/usr/bin/env bash
# collect_os_metrics.sh - one row of OS metrics per minute for the ops dashboard.
# Run as root via cron:
#   * * * * * /usr/local/bin/collect_os_metrics.sh >> /var/log/ops_os_metrics.log 2>&1
set -euo pipefail

DB="production_db"
KEEP_DAYS=90

read -r load1 load5 load15 _ < /proc/loadavg
mem_available_mb=$(awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo)

df_line=$(df -P / | awk 'NR==2 {print $4, $5}')
used_pct=$(printf '%s\n' "$df_line" | awk '{gsub("%", "", $2); print $2}')
disk_free_pct=$((100 - used_pct))

sudo -u postgres psql -X -q -v ON_ERROR_STOP=1 -d "$DB" -c "
INSERT INTO public.ops_os_metrics
    (disk_free_pct, mem_available_mb, load1, load5, load15)
VALUES
    ($disk_free_pct, $mem_available_mb, $load1, $load5, $load15);

DELETE FROM public.ops_os_metrics
 WHERE ts < now() - interval '$KEEP_DAYS days';
"
