#!/usr/bin/env bash
# install_ops_dashboard.sh - install the OS/query collectors and their cron.
# Idempotent; does not restart PostgreSQL.
#
# Run on seakuda-production-server:
#   sudo bash install_ops_dashboard.sh
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root: sudo bash $0" >&2; exit 1; }

HERE=$(cd "$(dirname "$0")" && pwd)
install -m 0755 "$HERE/collect_os_metrics.sh" /usr/local/bin/collect_os_metrics.sh
install -m 0755 "$HERE/collect_query_calls.sh" /usr/local/bin/collect_query_calls.sh

for log in /var/log/ops_os_metrics.log /var/log/ops_query_calls.log; do
  [ -e "$log" ] || install -m 0640 -o root -g adm /dev/null "$log"
  chgrp adm "$log" 2>/dev/null || true
  chmod 0640 "$log"
done

add_cron_line() {
  local line="$1" marker="$2"
  { crontab -l 2>/dev/null | grep -Fv "$marker" || true; echo "$line"; } | crontab -
}

add_cron_line '* * * * * /usr/local/bin/collect_os_metrics.sh >> /var/log/ops_os_metrics.log 2>&1' 'collect_os_metrics.sh'
add_cron_line '*/5 * * * * /usr/local/bin/collect_query_calls.sh >> /var/log/ops_query_calls.log 2>&1' 'collect_query_calls.sh'

/usr/local/bin/collect_os_metrics.sh
/usr/local/bin/collect_query_calls.sh

echo "installed; current root crontab:"
crontab -l
