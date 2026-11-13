#!/usr/bin/env bash
# install_station_health.sh - install the station liveness collector and its
# 1-minute cron. Idempotent; does not restart PostgreSQL.
#
# Run on seakuda-production-server, after the table exists:
#   sudo bash install_station_health.sh
set -euo pipefail

DB="production_db"

[[ $EUID -eq 0 ]] || { echo "run as root: sudo bash $0" >&2; exit 1; }

sudo -u postgres psql -X -A -t -d "$DB" \
     -c "SELECT to_regclass('public.ops_station_state')" \
  | grep -q ops_station_state || {
        echo "table missing: run db/sql/ops_dashboard_tables.sql first" >&2
        exit 1
    }

HERE=$(cd "$(dirname "$0")" && pwd)
install -m 0755 "$HERE/collect_station_health.sh" /usr/local/bin/collect_station_health.sh

log=/var/log/ops_station_health.log
[ -e "$log" ] || install -m 0640 -o root -g adm /dev/null "$log"
chgrp adm "$log" 2>/dev/null || true
chmod 0640 "$log"

{
  crontab -l 2>/dev/null | grep -Fv 'collect_station_health.sh' || true
  echo '* * * * * /usr/local/bin/collect_station_health.sh >> /var/log/ops_station_health.log 2>&1'
} | crontab -

/usr/local/bin/collect_station_health.sh

echo "installed; current root crontab:"
crontab -l
