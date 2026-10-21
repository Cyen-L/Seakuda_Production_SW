#!/usr/bin/env bash
# install_backup_checks.sh - install the backup health check and restore drill
# plus their cron entries. Idempotent; does not restart PostgreSQL.
#
# Run on seakuda-production-server:
#   sudo bash install_backup_checks.sh
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root: sudo bash $0" >&2; exit 1; }

HERE=$(cd "$(dirname "$0")" && pwd)
install -m 0755 "$HERE/check_backup_health.sh" /usr/local/bin/check_backup_health.sh
install -m 0755 "$HERE/restore_drill.sh" /usr/local/bin/restore_drill.sh
install -m 0755 "$HERE/sync_backup_offsite.sh" /usr/local/bin/sync_backup_offsite.sh

add_cron_line() {
  local line="$1" marker="$2"
  { crontab -l 2>/dev/null | grep -Fv "$marker" || true; echo "$line"; } | crontab -
}

add_cron_line '20 * * * * /usr/local/bin/check_backup_health.sh >> /var/log/pg_backup_health.log 2>&1' 'check_backup_health.sh'
add_cron_line '17 3 1 * * /usr/local/bin/restore_drill.sh >> /var/log/pg_restore_drill.log 2>&1' 'restore_drill.sh'

for log in /var/log/pg_backup_health.log /var/log/pg_restore_drill.log; do
  [ -e "$log" ] || install -m 0640 -o root -g adm /dev/null "$log"
  chgrp adm "$log" 2>/dev/null || true
  chmod 0640 "$log"
done

echo "installed; current root crontab:"
crontab -l
