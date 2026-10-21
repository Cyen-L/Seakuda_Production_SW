#!/usr/bin/env bash
# install_ops_metrics.sh - install the metrics collector and its 5-minute cron.
# Idempotent; does not restart PostgreSQL.
#
# Run on seakuda-production-server:
#   sudo bash install_ops_metrics.sh
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root: sudo bash $0" >&2; exit 1; }

HERE=$(cd "$(dirname "$0")" && pwd)
install -m 0755 "$HERE/collect_ops_metrics.sh" /usr/local/bin/collect_ops_metrics.sh

log=/var/log/pg_metrics.log
[ -e "$log" ] || install -m 0640 -o root -g adm /dev/null "$log"
chgrp adm "$log" 2>/dev/null || true
chmod 0640 "$log"

{
  crontab -l 2>/dev/null | grep -Fv 'collect_ops_metrics.sh' || true
  echo '*/5 * * * * /usr/local/bin/collect_ops_metrics.sh >> /var/log/pg_metrics.log 2>&1'
} | crontab -

/usr/local/bin/collect_ops_metrics.sh

echo "installed; current root crontab:"
crontab -l
